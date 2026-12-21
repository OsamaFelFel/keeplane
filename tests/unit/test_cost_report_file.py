"""The ``report-file`` cost source: Keeplane's CSV read into report rows.

Cases CRU-01 to CRU-12 in cost-report-upload-cases.md. No provider is contacted and no
database is used.
"""

import ast
import inspect
from datetime import date
from decimal import Decimal

import pytest
from common import cost_source, cost_sources
from components.cli import cost_source as cli_interface
from model_registry import cost_report_file as reader

NOW = date(2026, 12, 21)
HEAD = "day,model,cost_usd\n"


def read(text):
    return reader.read_text(text, NOW)


def refusal(text):
    with pytest.raises(reader.ReportRefused) as caught:
        read(text)
    return caught.value.reason


# CRU-01 A good file.
def test_cru_01_a_good_file_is_read():
    rows = read(
        "day,model,cost_usd,input_tokens,output_tokens,requests\n"
        "2026-12-01,claude-sonnet,12.50,1000,200,7\n"
        "2026-12-01,claude-haiku,0.00000001,,,\n"
        "2026-12-02,claude-sonnet,9999999.99999999,0,0,0\n"
    )
    assert [r.day for r in rows] == [date(2026, 12, 1)] * 2 + [date(2026, 12, 2)]
    assert rows[0] == cost_source.ReportRow(
        date(2026, 12, 1), "claude-sonnet", Decimal("12.50"), 7, 1000, 200, True
    )
    assert rows[1].usd == Decimal("0.00000001") and type(rows[1].usd) is Decimal
    assert rows[1].requests is rows[1].input_tokens is rows[1].output_tokens is None
    assert rows[2].usd == Decimal("9999999.99999999")


def test_cru_01_only_the_three_columns_and_any_order():
    rows = read("cost_usd,day,model\n3,2026-01-02, spaced model \n")
    assert rows[0].model == "spaced model" and rows[0].usd == Decimal(3)
    assert rows[0].requests is None


# CRU-02 A BOM and CRLF line ends.
def test_cru_02_bom_and_crlf():
    rows = read("\ufeffday,model,cost_usd\r\n2026-12-01,m,1\r\n2026-12-02,m,2\r\n\r\n")
    assert len(rows) == 2


# CRU-03 A file that is not a report Keeplane knows.
@pytest.mark.parametrize(
    "text,fragment",
    [
        ("", "empty"),
        ("   \n\n", "empty"),
        (HEAD, "no rows"),
        ("\ufeff" + HEAD, "no rows"),
        ("hello world\n", "not a cost report Keeplane knows"),
        ("date,model,cost\n2026-12-01,m,1\n", "not a cost report Keeplane knows"),
        ("day,model\n2026-12-01,m\n", "not a cost report Keeplane knows"),
        ('{"day": "2026-12-01"}', "not a cost report Keeplane knows"),
        ("day,model,cost_usd,extra\n2026-12-01,m,1,x\n", "Column 4"),
        ("day,model,cost_usd,day\n2026-12-01,m,1,x\n", "named twice"),
        ('day,model,cost_usd\n2026-12-01,"m,1\n', "not a CSV"),
        ("day,model,cost_usd\n2026-12-01,m\n", "Line 2 has the wrong number"),
        ("day,model,cost_usd\n2026-12-01,m,1,2\n", "Line 2 has the wrong number"),
    ],
)
def test_cru_03_unreadable_files(text, fragment):
    assert fragment in refusal(text)


def test_cru_03_not_text_is_refused():
    for junk in (None, 5, b"day,model,cost_usd\n", ["x"]):
        with pytest.raises(reader.ReportRefused):
            reader.read_text(junk, NOW)


# CRU-04 The row cap.
def test_cru_04_row_cap():
    def file(n):
        return HEAD + "".join(f"2026-01-01,m{i},1\n" for i in range(n))

    assert len(read(file(2000))) == 2000
    assert "more than 2000 rows" in refusal(file(2001))


# CRU-05 cost_usd is a plain decimal.
@pytest.mark.parametrize(
    "cell",
    ["NaN", "nan", "Infinity", "-Infinity", "inf", "1e5", "1E5", "1e-2", "-1", "+1",
     '"1,000"', "1 000", "", " ", " 1", "1 ", "1.", ".5", "0.123456789", "10000000",
     "10000000.00", "99999999", "0x10", "１２", "1_000", "$1", "1.5.2"],
)  # fmt: skip
def test_cru_05_bad_money(cell):
    reason = refusal(HEAD + f"2026-12-01,m,{cell}\n")
    assert "Line 2: cost_usd" in reason


@pytest.mark.parametrize("cell", ["0", "0.0", "00", "007.5", "9999999", "0.00000001"])
def test_cru_05_good_money(cell):
    assert read(HEAD + f"2026-12-01,m,{cell}\n")[0].usd == Decimal(cell)


def test_cru_05_no_float_in_the_reader():
    tree = ast.parse(inspect.getsource(reader))
    assert not [n for n in ast.walk(tree) if isinstance(n, ast.Name) and n.id == "float"]


# CRU-06 Counts.
@pytest.mark.parametrize("column", ["input_tokens", "output_tokens", "requests"])
@pytest.mark.parametrize(
    "cell", ["-1", "1.5", "1e3", "abc", "1000000000000000", " 5", '"1,000"', "NaN"]
)
def test_cru_06_bad_counts(column, cell):
    reason = refusal(f"day,model,cost_usd,{column}\n2026-12-01,m,1,{cell}\n")
    assert f"Line 2: {column}" in reason


@pytest.mark.parametrize("cell,value", [("", None), ("0", 0), ("999999999999999", 10**15 - 1)])
def test_cru_06_good_counts(cell, value):
    rows = read(f"day,model,cost_usd,requests\n2026-12-01,m,1,{cell}\n")
    assert rows[0].requests == value


# CRU-07 The day.
@pytest.mark.parametrize(
    "cell",
    ["2026-13-01", "2026-02-30", "2026-12-22", "2019-12-31", "1999-01-01", "2026-1-1",
     "20261201", "2026/12/01", "01-12-2026", "", "tomorrow", "2026-12-01T00:00:00",
     "２０２６-１２-０１", "2026-12-01 "],
)  # fmt: skip
def test_cru_07_bad_days(cell):
    assert "Line 2: day" in refusal(HEAD + f"{cell},m,1\n")


@pytest.mark.parametrize("cell", ["2020-01-01", "2024-02-29", "2026-12-21"])
def test_cru_07_good_days(cell):
    assert read(HEAD + f"{cell},m,1\n")[0].day == date.fromisoformat(cell)


def test_cru_07_today_is_the_utc_day():
    assert reader.today().isoformat() == __import__("datetime").datetime.now(
        __import__("datetime").timezone.utc
    ).date().isoformat()


# CRU-08 The model name.
@pytest.mark.parametrize(
    "cell",
    ["", "   ", "a" * 257, '"a\tb"', '"a\nb"', '"a\x00b"', '"a\x1bb"', '"a\x7fb"'],
)
def test_cru_08_bad_models(cell):
    assert "the model must be" in refusal(HEAD + f"2026-12-01,{cell},1\n")


def test_cru_08_models():
    assert read(HEAD + "2026-12-01," + "a" * 256 + ",1\n")[0].model == "a" * 256
    assert read(HEAD + '2026-12-01,"vendor/model, v2:free",1\n')[0].model == (
        "vendor/model, v2:free"
    )


# CRU-09 A repeated day and model.
def test_cru_09_duplicates_name_the_line():
    reason = refusal(HEAD + "2026-12-01,a,1\n2026-12-01,b,1\n2026-12-01,a,2\n")
    assert "Line 4 repeats" in reason
    assert read(HEAD + "2026-12-01,a,1\n2026-12-02,a,1\n2026-12-01,A,1\n")


# CRU-10 A reason never repeats a cell.
@pytest.mark.parametrize(
    "text",
    [
        "SECRETWORD,model,cost_usd\n",
        "day,model,cost_usd,SECRETWORD\n2026-12-01,m,1,x\n",
        HEAD + "SECRETWORD,m,1\n",
        HEAD + "2026-12-01,m,SECRETWORD\n",
        HEAD + "2026-12-01,\"SECRETWORD\x01\",1\n",
        HEAD + "2026-12-01,m,1,SECRETWORD\n",
        "day,model,cost_usd,requests\n2026-12-01,SECRETWORD,1,SECRETWORD\n",
        HEAD + "2026-12-01,SECRETWORD,1\n2026-12-01,SECRETWORD,1\n",
        'day,model,cost_usd\n2026-12-01,"SECRETWORD\n',
        "SECRETWORD",
    ],
)
def test_cru_10_no_cell_is_echoed(text):
    assert "SECRETWORD" not in refusal(text)


# CRU-11 The source and its interface.
def test_cru_11_the_source_is_built_in_and_answers_question_3():
    cost_sources.reset()
    try:
        source = cost_sources.get("report-file")
        assert source is not None and source.answers == {cost_source.REPORT}
        assert source.report(None, NOW, NOW) is None
        assert source.read("day,model,cost_usd\n2020-01-01,m,1\n")[0].model == "m"
    finally:
        cost_sources.reset()
    for module in (cost_source, cli_interface):
        assert "report-file" in module.RESERVED


def test_cru_11_old_report_rows_still_build():
    row = cost_source.ReportRow(NOW, None, Decimal(1), None)
    assert (row.input_tokens, row.output_tokens, row.final) == (None, None, True)
    assert cli_interface.ReportRow(NOW, "m", Decimal(1), 2).final is True
    assert cost_source.ReportRow(NOW, "m", Decimal(1), 2, 3, 4, False).final is False


def test_cru_11_the_two_interface_copies_are_identical():
    from pathlib import Path

    root = Path(__file__).resolve().parents[2] / "components"
    assert (root / "cli" / "cost_source.py").read_bytes() == (
        root / "control-plane" / "common" / "cost_source.py"
    ).read_bytes()


# CRU-12 One reader for each shape, chosen by the header.
def test_cru_12_a_new_shape_is_one_reader_function(monkeypatch):
    def fits(header):
        return header if header[:1] == ["when"] else None

    def parse(rows, names, now):
        return [cost_source.ReportRow(NOW, "x", Decimal(1), None) for _ in rows]

    monkeypatch.setattr(reader, "READERS", ((fits, parse),) + reader.READERS)
    assert len(read("when,what\n1,2\n3,4\n")) == 2
    assert read(HEAD + "2026-12-01,m,1\n")[0].model == "m"


# CRU-13a The reason for a csv error is fixed words.
def test_cru_03_a_csv_error_gives_fixed_words(monkeypatch):
    def broken(*args, **kwargs):
        raise reader.csv.Error("SECRETWORD from the csv module")

    monkeypatch.setattr(reader.csv, "reader", broken)
    assert refusal(HEAD + "2026-12-01,m,1\n") == "The file is not a CSV Keeplane can read"
