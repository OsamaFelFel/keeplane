"""Plain-text reports over a list of rows.

Each row is a dict with "name", "kind" and "amount".
"""


def _report(title, kind, rows, line_format):
    lines = [title]
    total = 0
    for row in sorted(rows, key=lambda r: r["name"]):
        if row["kind"] != kind:
            continue
        total += row["amount"]
        lines.append(row["name"] + ": " + line_format.format(row["amount"]))
    lines.append("TOTAL: " + line_format.format(total))
    return "\n".join(lines)


def sales_report(rows):
    return _report("SALES REPORT", "sale", rows, "{:.2f}")


def refund_report(rows):
    return _report("REFUND REPORT", "refund", rows, "-{:.2f}")


def stock_report(rows):
    return _report("STOCK REPORT", "stock", rows, "{:d} units")
