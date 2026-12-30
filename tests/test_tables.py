"""CSV and Excel: reading messy files, column types, and the limits on SQL."""

import io
import time
from datetime import datetime

import openpyxl
import pytest

from docuseek import config
from docuseek.columns import convert_column
from docuseek.loaders import DocumentError, load_sheets
from docuseek.tables import Database, SqlError, format_sql
from tests.conftest import SAMPLE_PDF

SALES = "bluepeak_sales_2025.csv"
STAFF = "bluepeak_staff.xlsx"


def sample(name: str) -> bytes:
    return (SAMPLE_PDF.parent / name).read_bytes()


def excel(*sheets: tuple[str, list[list]]) -> bytes:
    book = openpyxl.Workbook()
    book.remove(book.active)
    for title, rows in sheets:
        sheet = book.create_sheet(title)
        for row in rows:
            sheet.append(row)
    file = io.BytesIO()
    book.save(file)
    return file.getvalue()


@pytest.fixture
def staff():
    database = Database()
    return database, database.add(STAFF, load_sheets(sample(STAFF), STAFF))


# Safety

@pytest.mark.parametrize("sql", [
    "DELETE FROM bluepeak_staff_employees",
    "DROP TABLE bluepeak_staff_employees",
    "UPDATE bluepeak_staff_employees SET salary_usd = 0",
    "INSERT INTO bluepeak_staff_employees VALUES ('x','x','x',1,1)",
    "CREATE TABLE copy AS SELECT * FROM bluepeak_staff_employees",
    "SELECT 1 FROM bluepeak_staff_employees; DELETE FROM bluepeak_staff_employees",
    "WITH d AS (DELETE FROM bluepeak_staff_employees RETURNING *) SELECT * FROM d",  # DuckDB calls this a SELECT
    "COPY bluepeak_staff_employees TO 'stolen.csv'",
    "ATTACH 'other.db'",
    "SET enable_external_access = true",
    "INSTALL httpfs",
    "EXPLAIN SELECT * FROM bluepeak_staff_employees",
    "SELECT * FROM read_csv('sample_data/bluepeak_sales_2025.csv')",
    "SELECT * FROM 'sample_data/bluepeak_sales_2025.csv'",
    "SELECT * FROM read_text('.env')",
    "SELECT e.name, f.content FROM bluepeak_staff_employees e, read_text('README.md') f",
    "SELECT e.name, f.file FROM bluepeak_staff_employees e, glob('*') f",
    "SELECT * FROM read_csv('https://example.com/x.csv')",
    "SELECT * FROM duckdb_settings()",
    "SELECT * FROM information_schema.tables",
    "SELECT 1",
    "not sql at all",
])
def test_everything_except_a_plain_select_is_refused(staff, sql):
    database, tables = staff
    with pytest.raises(SqlError):
        database.query(sql, tables)
    assert database.query("SELECT count(*), sum(salary_usd) FROM bluepeak_staff_employees", tables).rows == [[8, 569000]]


def test_tables_of_a_deleted_document_cant_be_read(staff):
    database, tables = staff
    with pytest.raises(SqlError, match="Use only these tables"):
        database.query("SELECT * FROM bluepeak_staff_budgets", tables[:1])


def test_slow_query_is_stopped(staff, monkeypatch):
    monkeypatch.setattr(config, "SQL_TIMEOUT_SECONDS", 0.5)
    database, tables = staff
    start = time.time()
    with pytest.raises(SqlError, match="too long"):
        database.query("SELECT sum(a.range * b.range) FROM bluepeak_staff_budgets, range(3000000) a, range(3000000) b", tables)
    assert time.time() - start < 5
    assert database.query("SELECT count(*) FROM bluepeak_staff_budgets", tables).rows == [[5]]  # still works


def test_long_results_are_cut(staff):
    database, tables = staff
    result = database.query("SELECT e.name FROM bluepeak_staff_employees e, range(100)", tables)
    assert len(result.rows) == config.SQL_MAX_ROWS and result.more


def test_joining_before_adding_up_is_refused_with_a_correct_example(staff):
    database, tables = staff
    wrong = ("SELECT b.department, SUM(e.salary_usd) / SUM(b.budget_2026_usd) FROM bluepeak_staff_budgets b "
             "JOIN bluepeak_staff_employees e ON b.department = e.department GROUP BY 1")
    with pytest.raises(SqlError, match="repeats rows") as error:
        database.query(wrong, tables)
    example = str(error.value).split("outside: ")[1].replace("...", "salary_usd / budget_2026_usd AS share")
    shares = dict(database.query(example, tables).rows)
    assert shares["Design"] == round(138000 / 310000, 4)


# Reading files

def test_samples_load_with_real_types(staff):
    _, (employees, budgets) = staff
    assert [t.title for t in (employees, budgets)] == [f"{STAFF}, Employees", f"{STAFF}, Budgets"]
    assert [c.type for c in employees.columns] == ["VARCHAR", "VARCHAR", "VARCHAR", "BIGINT", "BIGINT"]


def test_messy_excel_with_title_blank_rows_and_awkward_names():
    data = excel(("Q1 Orders", [
        ["Orders report 2025"], [], [None, "Order", "Order", "Unit Price (USD)", "Shipped on", None],
        [None, "A-1", "x", 12.5, datetime(2025, 3, 1), None], [None, "A-2", "y", 8, None, "late"], [],
    ]), ("Empty", []))
    database = Database()
    tables = database.add("My report (final).xlsx", load_sheets(data, "a.xlsx"))
    assert len(tables) == 1 and tables[0].name == "my_report_final"
    assert [(c.name, c.type) for c in tables[0].columns] == [
        ("order_", "VARCHAR"), ("order__2", "VARCHAR"), ("unit_price_usd", "DOUBLE"), ("shipped_on", "DATE"), ("column_5", "VARCHAR")]
    assert database.rows(tables[0], 0, 10) == [["A-1", "x", "12.5", "2025-03-01", ""], ["A-2", "y", "8", "", "late"]]


@pytest.mark.parametrize("data, expected", [
    ("name;amount\nJosé;1.234,50\nAna;10\n".encode("cp1252"), [["José", "1234.5"], ["Ana", "10"]]),
    ("name\tamount\nA\t1,200\nB\t$3\n".encode("utf-16"), [["A", "1200"], ["B", "3"]]),
    ('\ufeffname,amount\n"Smith, J","₹5,86,500"\nLee,₹40\n'.encode(), [["Smith, J", "586500"], ["Lee", "40"]]),
])
def test_csv_from_other_programs(data, expected):
    database = Database()
    [table] = database.add("x.csv", load_sheets(data, "x.csv"))
    assert database.rows(table, 0, 10) == expected


@pytest.mark.parametrize("data, name, message", [
    (b"", "x.csv", "No rows"), (b"only,a,header\n", "x.csv", "No rows"), (b"\0\1\2", "x.csv", "be opened"),
    (b"not a workbook", "x.xlsx", "be opened"), (b"\xd0\xcf\x11\xe0" + b"0" * 50, "x.xlsx", "without a password"),
])
def test_bad_files_get_a_clear_message(data, name, message):
    with pytest.raises(DocumentError, match=message):
        load_sheets(data, name)


@pytest.mark.parametrize("values, type_, unit, first", [
    (["1", "2", ""], "BIGINT", "", 1), (["$1,200.50", "$3"], "DOUBLE", "$", 1200.5), (["12%", "3.5%"], "DOUBLE", "%", 12),
    (["(120)", "50"], "BIGINT", "", -120), (["n/a", "-", "7"], "BIGINT", "", None),
    (["00123", "456"], "VARCHAR", "", "00123"),  # a code, not a number
    (["$5", "€5"], "VARCHAR", "", "$5"),  # different currencies can't be added up
    (["12", "Total"], "VARCHAR", "", "12"), ([5, "x"], "VARCHAR", "", "5"),
    (["2025-01-31", "2025-02-01"], "DATE", "", None), (["31/01/2025", "01/02/2025"], "DATE", "", None),
    (["03/04/2025", "05/06/2025"], "VARCHAR", "", "03/04/2025"),  # day or month first? Don't guess
    (["2025-02-31"], "VARCHAR", "", "2025-02-31"), ([None, ""], "VARCHAR", "", None),
])
def test_column_types(values, type_, unit, first):
    column = convert_column(values)
    assert (column.type, column.unit, len(column.values)) == (type_, unit, len(values))
    if first is not None:
        assert column.values[0] == first


def test_sql_is_laid_out_without_touching_text_in_quotes():
    assert format_sql("```sql\nSELECT a FROM t WHERE b = 'from where' LIMIT 5;\n```") == "SELECT a\nFROM t\nWHERE b = 'from where'\nLIMIT 5"


def test_description_warns_about_total_rows_and_shows_values():
    database = Database()
    [table] = database.add("x.csv", load_sheets(b"region,amount\nNorth,5\nSouth,7\nTotal,12\n", "x.csv"))
    assert "values: North, South, Total" in table.description
    assert "WHERE region <> 'Total'" in table.description


def test_description_counts_empty_cells():
    [table] = Database().add("birds.csv", load_sheets(b"species,sex,mass\nAdelie,male,3750\nAdelie,NA,NA\nGentoo,,5000\n", "birds.csv"))
    assert "2 empty (sex IS NULL)" in table.description and "1 empty (mass IS NULL)" in table.description
    assert "species VARCHAR" in table.description and "species IS NULL" not in table.description
