"""Find out what a column holds: numbers, dates or text.

A column is converted only when every value fits. Otherwise it stays text, so no value is ever lost or guessed.
"""

import re
from dataclasses import dataclass
from datetime import date, datetime

import pandas as pd

EMPTY = {"", "-", "–", "na", "n/a", "#n/a", "nan", "null", "none"}
UNITS = "$€£¥₹%"
NUMBER = re.compile(r"[-+]?(\d+|\d{1,3}(,\d{2,3})+)(\.\d+)?([eE][-+]?\d+)?")  # 1234.5, 1,234.5 and 5,86,500
NUMBER_COMMA = re.compile(r"[-+]?(\d+|\d{1,3}(\.\d{3})+)(,\d+)?")  # 1234,5 and 1.234,5
ISO_DATE = re.compile(r"\d{4}-\d{1,2}-\d{1,2}([T ]\d{1,2}:\d{2}(:\d{2}(\.\d+)?)?)?")
SLASH_DATE = re.compile(r"(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})")


@dataclass(frozen=True)
class Converted:
    values: pd.Series
    type: str  # the DuckDB type
    unit: str = ""


def convert_column(values: list, decimal_comma: bool = False) -> Converted:
    """Return the values as the best matching type. decimal_comma is True for files that write 1.234,5."""
    values = [_clean(value) for value in values]
    filled = [value for value in values if value is not None]
    if filled and all(isinstance(value, str) for value in filled):
        converted = _numbers_from_text(values, decimal_comma) or _dates_from_text(values)
        if converted:
            return converted
    elif filled and all(isinstance(value, bool) for value in filled):
        return Converted(pd.Series(values, dtype="boolean"), "BOOLEAN")
    elif filled and all(isinstance(value, (int, float)) and not isinstance(value, bool) for value in filled):
        return _number_column(values)
    elif filled and all(isinstance(value, (datetime, date)) for value in filled):
        return _date_column(values)
    return Converted(pd.Series([None if v is None else _text(v) for v in values], dtype="object"), "VARCHAR")


def _clean(value: object) -> object:
    if isinstance(value, str):
        value = value.strip()
        return None if value.lower() in EMPTY else value
    return None if value is None or value != value else value  # NaN is the only value that differs from itself


def _text(value: object) -> str:
    if isinstance(value, datetime):
        return value.isoformat(sep=" ").removesuffix(" 00:00:00")
    return str(int(value)) if isinstance(value, float) and value.is_integer() else str(value)


def _number_column(values: list, unit: str = "") -> Converted:
    whole = all(v is None or (float(v).is_integer() and abs(v) < 2**63) for v in values)
    if whole:
        return Converted(pd.Series([None if v is None else int(v) for v in values], dtype="Int64"), "BIGINT", unit)
    return Converted(pd.Series([None if v is None else float(v) for v in values], dtype="Float64"), "DOUBLE", unit)


def _numbers_from_text(values: list, decimal_comma: bool) -> Converted | None:
    filled = [value for value in values if value is not None]
    if any(re.fullmatch(r"\+?0\d+|\+\d{7,}", value) for value in filled):
        return None  # codes and phone numbers, such as 00123, would lose their zeros
    symbols = {symbol for value in filled for symbol in value if symbol in UNITS}
    if len(symbols) > 1:
        return None  # mixed currencies can't be added up
    unit = symbols.pop() if symbols else ""

    def parse(text: str, pattern: re.Pattern, thousands: str, point: str) -> float | int | None:
        text = text.replace(unit, "").strip() if unit else text
        negative = re.fullmatch(r"\((.+)\)", text)  # (120) means -120 in accounting
        text = re.sub(r"^([-+])\s+", r"\1", negative[1] if negative else text)
        if not pattern.fullmatch(text):
            return None
        text = text.replace(thousands, "").replace(point, ".")
        number = float(text) if re.search(r"[.eE]", text) else int(text)
        return -number if negative else number

    styles = [(NUMBER_COMMA, ".", ",")] if decimal_comma else []
    for style in [*styles, (NUMBER, ",", ".")]:
        numbers = []
        for value in values:
            number = None if value is None else parse(value, *style)
            if value is not None and number is None:
                break  # not a number: try the next style
            numbers.append(number)
        else:
            return _number_column(numbers, unit)
    return None


def _date_column(values: list) -> Converted:
    days_only = all(v is None or not isinstance(v, datetime) or v.time() == datetime.min.time() for v in values)
    series = pd.Series([None if v is None else pd.Timestamp(v) for v in values], dtype="datetime64[us]")
    return Converted(series, "DATE" if days_only else "TIMESTAMP")


def _dates_from_text(values: list) -> Converted | None:
    filled = [value for value in values if value is not None]
    try:
        if all(ISO_DATE.fullmatch(value) for value in filled):
            return _date_column([None if v is None else pd.Timestamp(v).to_pydatetime() for v in values])
        parts = [SLASH_DATE.fullmatch(value) for value in filled]
        if all(parts):
            day_first = any(int(part[1]) > 12 for part in parts)
            month_first = any(int(part[2]) > 12 for part in parts)
            if day_first != month_first:  # otherwise 03/04/2025 could be March or April, so keep the text
                order = (3, 2, 1) if day_first else (3, 1, 2)
                dates = iter(date(*(int(part[i]) for i in order)) for part in parts)
                return _date_column([None if v is None else next(dates) for v in values])
    except ValueError:  # an impossible date, such as 31 February
        pass
    return None
