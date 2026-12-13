import report

ROWS = [
    {"name": "pear", "kind": "sale", "amount": 2.5},
    {"name": "apple", "kind": "sale", "amount": 10},
    {"name": "apple", "kind": "refund", "amount": 3.25},
    {"name": "fig", "kind": "stock", "amount": 7},
    {"name": "cherry", "kind": "stock", "amount": 12},
    {"name": "apple", "kind": "sale", "amount": 0.125},
    {"name": "plum", "kind": "refund", "amount": 1},
]


def test_sales_report_output_is_unchanged():
    assert report.sales_report(ROWS) == (
        "SALES REPORT\napple: 10.00\napple: 0.12\npear: 2.50\nTOTAL: 12.62"
    )


def test_refund_report_output_is_unchanged():
    assert report.refund_report(ROWS) == (
        "REFUND REPORT\napple: -3.25\nplum: -1.00\nTOTAL: -4.25"
    )


def test_stock_report_output_is_unchanged():
    assert report.stock_report(ROWS) == (
        "STOCK REPORT\ncherry: 12 units\nfig: 7 units\nTOTAL: 19 units"
    )


def test_empty_input_gives_only_title_and_total():
    assert report.sales_report([]) == "SALES REPORT\nTOTAL: 0.00"
    assert report.refund_report([]) == "REFUND REPORT\nTOTAL: -0.00"
    assert report.stock_report([]) == "STOCK REPORT\nTOTAL: 0 units"


def test_rows_of_other_kinds_are_ignored_and_the_input_is_not_changed():
    rows = [dict(row) for row in ROWS]
    before = [dict(row) for row in rows]
    report.stock_report(rows)
    report.sales_report(rows)
    assert rows == before
    only_refunds = [row for row in ROWS if row["kind"] == "refund"]
    assert report.sales_report(only_refunds) == "SALES REPORT\nTOTAL: 0.00"


def test_the_public_functions_are_still_there():
    for name in ("sales_report", "refund_report", "stock_report"):
        assert callable(getattr(report, name))


def test_the_shared_logic_now_lives_in_one_place():
    from pathlib import Path

    source = Path(report.__file__).read_text()
    assert source.count("sorted(") == 1
