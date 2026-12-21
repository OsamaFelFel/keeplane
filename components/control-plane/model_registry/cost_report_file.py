"""The ``report-file`` cost source: question 3, a provider's cost report read from a file.

``read(text)`` turns the text of an uploaded file into ``ReportRow`` items, or refuses
with a plain reason. One reader exists for each file shape and is chosen by the file's
header line; adding the reader of another shape is one new function and one line in
``READERS``. Only Keeplane's own CSV shape has a reader.

Keeplane's CSV: a header of ``day``, ``model`` and ``cost_usd``, and optionally
``input_tokens``, ``output_tokens`` and ``requests``, in any order; then one row for each
day and model. ``day`` is ``YYYY-MM-DD``, a UTC day; ``cost_usd`` is a plain decimal in
US dollars. Money is ``Decimal``, never a float. A refusal names a line and a column
number or name from the closed list above, and never repeats what a cell held.

Nothing here contacts a provider or touches the database.
"""

import csv
import io
import re
from datetime import date, datetime, timezone
from decimal import Decimal

from common import cost_source

MAX_ROWS = 2000
EARLIEST = date(2020, 1, 1)
MAX_MODEL = 256
COLUMNS = ("day", "model", "cost_usd", "input_tokens", "output_tokens", "requests")
REQUIRED = ("day", "model", "cost_usd")
COUNTS = ("input_tokens", "output_tokens", "requests")
DAY = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", re.ASCII)
MONEY = re.compile(r"[0-9]{1,7}(?:\.[0-9]{1,8})?", re.ASCII)
COUNT = re.compile(r"[0-9]{1,15}", re.ASCII)
LIMIT = Decimal(10_000_000)
UNKNOWN_SHAPE = (
    "This is not a cost report Keeplane knows. Use a CSV file whose first line is "
    "day,model,cost_usd with the optional columns input_tokens, output_tokens and requests"
)


class ReportRefused(Exception):
    """The file was not read; ``reason`` is plain words with no text from the file."""

    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


def today():
    return datetime.now(timezone.utc).date()


def keeplane_csv_header(line):
    """The columns of a header line of Keeplane's CSV, or None when it is not one."""
    names = [cell.strip() for cell in line]
    if all(name in names for name in REQUIRED):
        return names
    return None


def read_keeplane_csv(rows, names, now):
    """``ReportRow`` items from the rows after the header; ``rows`` yields (line, cells)."""
    for number, name in enumerate(names, 1):
        if name not in COLUMNS:
            raise ReportRefused(
                f"Column {number} of the first line is not one Keeplane reads"
            )
    if len(set(names)) != len(names):
        raise ReportRefused("A column is named twice in the first line")
    found, seen = [], set()
    for line, cells in rows:
        if len(found) >= MAX_ROWS:
            raise ReportRefused(
                f"The file has more than {MAX_ROWS} rows; upload fewer days"
            )
        if len(cells) != len(names):
            raise ReportRefused(f"Line {line} has the wrong number of columns")
        cell = dict(zip(names, cells))
        day = parse_day(cell["day"], line, now)
        model = cell["model"].strip()
        if not 1 <= len(model) <= MAX_MODEL or not model.isprintable():
            raise ReportRefused(
                f"Line {line}: the model must be 1 to {MAX_MODEL} printable characters"
            )
        if (day, model) in seen:
            raise ReportRefused(
                f"Line {line} repeats the day and model of an earlier line"
            )
        seen.add((day, model))
        counts = {name: parse_count(cell.get(name), name, line) for name in COUNTS}
        found.append(
            cost_source.ReportRow(
                day=day,
                model=model,
                usd=parse_money(cell["cost_usd"], line),
                requests=counts["requests"],
                input_tokens=counts["input_tokens"],
                output_tokens=counts["output_tokens"],
                final=True,
            )
        )
    return found


def parse_day(text, line, now):
    if not DAY.fullmatch(text):
        raise ReportRefused(f"Line {line}: day must be written YYYY-MM-DD")
    try:
        day = date(int(text[:4]), int(text[5:7]), int(text[8:]))
    except ValueError:
        raise ReportRefused(f"Line {line}: day is not a real date") from None
    if day < EARLIEST:
        raise ReportRefused(f"Line {line}: day is before {EARLIEST.isoformat()}")
    if day > now:
        raise ReportRefused(f"Line {line}: day is in the future")
    return day


def parse_money(text, line):
    if not MONEY.fullmatch(text):
        raise ReportRefused(
            f"Line {line}: cost_usd must be a plain decimal such as 12.5, "
            "with at most 8 decimal places"
        )
    amount = Decimal(text)
    if amount >= LIMIT:
        raise ReportRefused(f"Line {line}: cost_usd is too large")
    return amount


def parse_count(text, name, line):
    if text is None or text == "":
        return None
    if not COUNT.fullmatch(text):
        raise ReportRefused(
            f"Line {line}: {name} must be a whole number of 0 or more, or empty"
        )
    return int(text)


# One reader for each file shape: (does this header line fit, the reader).
READERS = ((keeplane_csv_header, read_keeplane_csv),)


def read_text(text, now=None):
    """``list[ReportRow]`` from a file's text, or raise ``ReportRefused``."""
    if not isinstance(text, str):
        raise ReportRefused(UNKNOWN_SHAPE)
    if text.startswith("\ufeff"):
        text = text[1:]
    if not text.strip():
        raise ReportRefused("The file is empty")
    now = now or today()
    reader = csv.reader(io.StringIO(text, newline=""), strict=True)
    try:
        header = next(reader, None)
        for fits, parse in READERS:
            names = fits(header) if header else None
            if names is not None:
                body = ((reader.line_num, cells) for cells in reader if cells)
                found = parse(body, names, now)
                break
        else:
            raise ReportRefused(UNKNOWN_SHAPE)
    except (csv.Error, ValueError):
        raise ReportRefused("The file is not a CSV Keeplane can read") from None
    if not found:
        raise ReportRefused("The file has a header line but no rows")
    return found


class ReportFile(cost_source.Source):
    id = "report-file"
    answers = frozenset({cost_source.REPORT})

    def report(self, connection, start, end):
        """A file is given to ``read``; there is nothing to fetch for a date range."""
        return None

    def read(self, text, now=None):
        """``list[ReportRow]`` from the file's text; raises ``ReportRefused`` with a reason."""
        return read_text(text, now)
