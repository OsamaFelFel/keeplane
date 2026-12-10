"""Plain-text reports over a list of rows.

Each row is a dict with "name", "kind" and "amount".
"""


def sales_report(rows):
    lines = ["SALES REPORT"]
    total = 0
    for row in sorted(rows, key=lambda r: r["name"]):
        if row["kind"] != "sale":
            continue
        amount = row["amount"]
        total += amount
        lines.append("{}: {:.2f}".format(row["name"], amount))
    lines.append(f"TOTAL: {total:.2f}")
    return "\n".join(lines)


def refund_report(rows):
    lines = ["REFUND REPORT"]
    total = 0
    for row in sorted(rows, key=lambda r: r["name"]):
        if row["kind"] != "refund":
            continue
        amount = row["amount"]
        total += amount
        lines.append("{}: -{:.2f}".format(row["name"], amount))
    lines.append(f"TOTAL: -{total:.2f}")
    return "\n".join(lines)


def stock_report(rows):
    lines = ["STOCK REPORT"]
    total = 0
    for row in sorted(rows, key=lambda r: r["name"]):
        if row["kind"] != "stock":
            continue
        amount = row["amount"]
        total += amount
        lines.append("{}: {:d} units".format(row["name"], amount))
    lines.append(f"TOTAL: {total:d} units")
    return "\n".join(lines)
