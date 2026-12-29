"""Table questions: load CSV and Excel into DuckDB and run safe SQL. (Build step 2)"""

import duckdb
import pandas as pd


def register_tables(tables: dict[str, pd.DataFrame]) -> duckdb.DuckDBPyConnection:
    """Load each table into an in-memory DuckDB with external file access off."""
    raise NotImplementedError("Build step 2")


def describe_tables(connection: duckdb.DuckDBPyConnection) -> str:
    """Return column names and a few sample rows, for the SQL-writing prompt."""
    raise NotImplementedError("Build step 2")


def check_sql(sql: str) -> str:
    """Return the SQL if it is a single SELECT, otherwise raise ValueError."""
    raise NotImplementedError("Build step 2")


def run_query(connection: duckdb.DuckDBPyConnection, sql: str) -> pd.DataFrame:
    """Check the SQL, then run it."""
    raise NotImplementedError("Build step 2")
