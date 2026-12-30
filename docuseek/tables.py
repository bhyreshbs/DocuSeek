"""Keep CSV and Excel data in an in-memory DuckDB database, and run safe, read-only SQL on it."""

import re
from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from pathlib import PurePath
from threading import Lock, Timer

import duckdb
import pandas as pd

from docuseek import config
from docuseek.columns import convert_column
from docuseek.loaders import Sheet
from docuseek.progress import OnProgress, ignore

# These settings are locked, so no query can turn file access back on.
SAFE_SETTINGS = {
    "enable_external_access": "false",  # no reading or writing files, no internet
    "autoinstall_known_extensions": "false",
    "autoload_known_extensions": "false",
    "python_enable_replacements": "false",  # SQL can't see Python variables
    "memory_limit": config.SQL_MEMORY_LIMIT,
    "temp_directory": "",
    "lock_configuration": "true",
}
BATCH_ROWS = 20_000
LISTED_VALUES = 12  # a text column with no more values than this is listed in full for the LLM


class SqlError(Exception):
    """A query that was refused or failed. The message is given to the LLM so it can correct the query."""


@dataclass(frozen=True)
class Column:
    name: str  # in SQL, such as unit_price_usd
    label: str  # in the file, such as Unit Price (USD)
    type: str
    unit: str = ""  # a symbol that was removed from the numbers, such as $ or %
    repeats: bool = False  # text that appears in many rows, such as a region

    @property
    def is_number(self) -> bool:
        return self.type in ("BIGINT", "DOUBLE")


@dataclass(frozen=True)
class Table:
    name: str
    file_name: str
    sheet: str  # empty for CSV
    sheet_number: int
    columns: list[Column]
    rows: int
    description: str  # what the LLM reads about this table
    values: frozenset[str]  # short text values in lowercase, used to recognise questions about this table

    @property
    def title(self) -> str:
        return f"{self.file_name}, {self.sheet}" if self.sheet else self.file_name


@dataclass(frozen=True)
class Result:
    sql: str
    tables: list[Table]
    columns: list[str]
    rows: list[list]  # text and numbers only, ready for JSON
    more: bool  # True when there were more rows than the limit


class Database:
    """All tables of one workspace. Every method opens its own cursor, so threads don't disturb each other."""

    def __init__(self) -> None:
        self._db = duckdb.connect(":memory:", config=SAFE_SETTINGS)
        self._reserved = {row[0] for row in self._db.execute(
            "SELECT keyword_name FROM duckdb_keywords() WHERE keyword_category = 'reserved'").fetchall()}
        self._names: set[str] = set()
        self._lock = Lock()

    def add(self, file_name: str, sheets: list[Sheet], on_progress: OnProgress = ignore) -> list[Table]:
        """Load each sheet as a table. Stages: splitting (finding column types), indexing (loading rows)."""
        total = sum(len(sheet.header) for sheet in sheets)
        done, prepared = 0, []
        for sheet in sheets:
            names = self._column_names(sheet.header)
            columns, data = [], {}
            for i, (name, label) in enumerate(zip(names, sheet.header)):
                converted = convert_column([row[i] for row in sheet.rows], sheet.decimal_comma)
                columns.append(Column(name, label, converted.type, converted.unit))
                data[name] = converted.values
                done += 1
                on_progress("splitting", done, total)
            prepared.append((sheet, columns, pd.DataFrame(data)))

        total, done, tables = sum(len(sheet.rows) for sheet in sheets), 0, []
        db = self._db.cursor()
        try:
            for number, (sheet, columns, frame) in enumerate(prepared):
                name = self._table_name(file_name, sheet.name if len(sheets) > 1 else "")
                tables.append(Table(name, file_name, sheet.name, number, columns, len(frame), "", frozenset()))
                db.execute(f"CREATE TABLE {name} ({', '.join(f'{quote(c.name)} {c.type}' for c in columns)})")
                for start in range(0, len(frame), BATCH_ROWS):
                    batch = frame.iloc[start : start + BATCH_ROWS]
                    db.register("batch", batch)
                    db.execute(f"INSERT INTO {name} SELECT * FROM batch")
                    db.unregister("batch")
                    done += len(batch)
                    on_progress("indexing", done, total)
                tables[-1] = self._described(db, tables[-1])
        except BaseException:
            self.drop(tables)
            raise
        return tables

    def drop(self, tables: list[Table]) -> None:
        for table in tables:
            self._db.cursor().execute(f"DROP TABLE IF EXISTS {table.name}")
            with self._lock:
                self._names.discard(table.name)

    def rows(self, table: Table, offset: int, count: int) -> list[list[str]]:
        """Return some rows as text, in file order, for the document viewer."""
        rows = self._db.cursor().execute(
            f"SELECT * FROM {table.name} ORDER BY rowid LIMIT ? OFFSET ?", [count, offset]).fetchall()
        return [["" if value is None else str(plain(value)) for value in row] for row in rows]

    def query(self, sql: str, tables: list[Table]) -> Result:
        """Run one read-only SELECT on the given tables, or raise SqlError."""
        sql = format_sql(sql)
        db = self._db.cursor()
        used = self._check(db, sql, tables)
        timer = Timer(config.SQL_TIMEOUT_SECONDS, db.interrupt)
        # Some statements that change data also count as a SELECT, for example WITH d AS (DELETE ...) SELECT ...
        # A read-only transaction refuses all of them.
        db.execute("BEGIN TRANSACTION READ ONLY")
        timer.start()
        try:
            cursor = db.execute(sql)
            columns = [column[0] for column in cursor.description]
            rows = cursor.fetchmany(config.SQL_MAX_ROWS + 1)
        except duckdb.InterruptException as error:
            raise SqlError("The query took too long.") from error
        except duckdb.Error as error:
            raise SqlError(str(error)) from error
        finally:
            timer.cancel()
            db.execute("ROLLBACK")
        shown = [[plain(value) for value in row] for row in rows[: config.SQL_MAX_ROWS]]
        return Result(sql, used, columns, shown, more=len(rows) > config.SQL_MAX_ROWS)

    @staticmethod
    def _check(db: duckdb.DuckDBPyConnection, sql: str, tables: list[Table]) -> list[Table]:
        """Allow a single SELECT that reads only the given tables. Returns the tables it reads."""
        try:
            statements = db.extract_statements(sql)
            if len(statements) != 1 or statements[0].type != duckdb.StatementType.SELECT:
                raise SqlError("Only a single SELECT statement is allowed.")
            names = {name.lower() for name in db.get_table_names(sql)}
        except duckdb.Error as error:
            raise SqlError(str(error)) from error
        known = {table.name: table for table in tables}
        if not names or not names <= known.keys():
            raise SqlError(f"Use only these tables: {', '.join(known)}")
        used = [table for name, table in known.items() if name in names]
        if hint := double_count_hint(sql, used):
            raise SqlError(hint)
        return used

    def _table_name(self, file_name: str, sheet: str) -> str:
        base = self._identifier(f"{PurePath(file_name).stem} {sheet}", "table")
        with self._lock:
            name, number = base, 2
            while name in self._names:
                name, number = f"{base}_{number}", number + 1
            self._names.add(name)
        return name

    def _column_names(self, header: list[str]) -> list[str]:
        names: list[str] = []
        for i, label in enumerate(header, start=1):
            base = self._identifier(label, f"column_{i}")
            name, number = base, 2
            while name in names:
                name, number = f"{base}_{number}", number + 1
            names.append(name)
        return names

    def _identifier(self, text: str, fallback: str) -> str:
        """Turn "Unit Price (USD)" into unit_price_usd, so that SQL never needs quotes around names."""
        name = re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")[:60] or fallback
        if name[0].isdigit():
            name = f"n_{name}"
        return f"{name}_" if name in self._reserved else name

    @staticmethod
    def _described(db: duckdb.DuckDBPyConnection, table: Table) -> Table:
        """Describe the columns with real values. Seeing them helps the LLM write filters that match."""
        lines, values, notes, columns = [], set(), [], []
        for column in table.columns:
            name = quote(column.name)
            if column.type == "VARCHAR":
                found = [row[0] for row in db.execute(
                    f"SELECT {name} FROM {table.name} WHERE {name} IS NOT NULL GROUP BY 1 ORDER BY min(rowid) LIMIT 1000").fetchall()]
                values.update(value.lower() for value in found if len(value) <= 40)
                few = len(found) <= LISTED_VALUES
                column = replace(column, repeats=0 < len(found) <= table.rows / 2)
                detail = ("repeats, " if column.repeats else "") + ("values: " if few else "for example: ") + ", ".join(v[:40] for v in found[: LISTED_VALUES if few else 3])
                if found and all(re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", value) for value in found):
                    detail += f". For a period, compare the text: {column.name} BETWEEN '{min(found)}' AND '{max(found)}'"
                if totals := [v for v in found if re.fullmatch(r"(grand |sub ?)?totals?", v.strip(), re.I)]:
                    notes.append(f"Some rows are totals. Leave them out: WHERE {column.name} <> '{totals[0]}'")
            else:
                [(low, high)] = db.execute(f"SELECT min({name}), max({name}) FROM {table.name}").fetchall()
                detail = f"from {plain(low)} to {plain(high)}" + (f", in {column.unit}" if column.unit else "")
            [(empty,)] = db.execute(f"SELECT COUNT(*) - COUNT({name}) FROM {table.name}").fetchall()
            detail += f", {empty} empty ({column.name} IS NULL)" if empty else ""
            label = "" if column.label.lower() == column.name else f' (in the file: "{column.label[:60]}")'
            lines.append(f"{column.name} {column.type}{label}, {detail}")
            columns.append(column)
        return replace(table, columns=columns, description="\n".join(lines + notes), values=frozenset(values))


def quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def plain(value: object) -> str | int | float | None:
    """Turn a database value into something JSON can hold."""
    if value is None or isinstance(value, bool):
        return None if value is None else str(value).lower()
    if isinstance(value, Decimal):
        value = float(value)
    if isinstance(value, float):
        if value != value or value in (float("inf"), float("-inf")):
            return None
        return int(value) if value.is_integer() and abs(value) < 2**53 else round(value, 4)
    if isinstance(value, int):
        return value if abs(value) < 2**53 else str(value)  # JavaScript can't hold larger whole numbers
    if isinstance(value, datetime):
        return value.isoformat(sep=" ", timespec="seconds").removesuffix(" 00:00:00")
    if isinstance(value, (date, time, timedelta)):
        return str(value)
    return str(value)


def double_count_hint(sql: str, tables: list[Table]) -> str:
    """Find a common mistake that gives wrong totals without any error: joining tables, then adding up both.

    With two employees in Sales, a join repeats the Sales budget twice, so SUM(budget) is double.
    Returns an explanation with a correct example for these tables, or "" if the query is fine.
    """
    if len(tables) < 2 or len(re.findall(r"\bSELECT\b", sql, re.I)) != 1:
        return ""
    added_up = " ".join(re.findall(r"\b(?:SUM|AVG)\s*\(([^()]*)\)", sql, re.I)).lower()
    found = set(re.findall(r"\w+", added_up))
    both = [(table, [c.name for c in table.columns if c.name in found]) for table in tables]
    both = [(table, columns) for table, columns in both if columns]
    if len(both) < 2:
        return ""
    keys = [c.name for c in both[0][0].columns if c.name in {other.name for other in both[1][0].columns}]
    key = keys[0] if keys else "key"
    subqueries = [
        f"(SELECT {key}, {', '.join(f'SUM({c}) AS {c}' for c in columns)} FROM {table.name} GROUP BY {key}) AS t{i}"
        for i, (table, columns) in enumerate(both[:2], start=1)
    ]
    return ("The join repeats rows, so the sums are too high. Add up each table before the join, and don't use SUM again "
            f"outside: SELECT {key}, ... FROM {subqueries[0]} JOIN {subqueries[1]} USING ({key})")


def format_sql(sql: str) -> str:
    """Remove a code fence and the last semicolon, and start each part of the query on its own line."""
    sql = re.sub(r"^\s*```\w*|```\s*$", "", sql).strip().rstrip(";").strip()
    if "--" in sql or "\n" in sql:
        return sql
    parts = r"'(?:[^']|'')*'|\"[^\"]*\"|\s+(FROM|WHERE|GROUP BY|HAVING|ORDER BY|LIMIT|(?:LEFT |INNER |FULL )?JOIN)\b"
    return re.sub(parts, lambda m: "\n" + m[1] if m[1] else m[0], sql, flags=re.I)
