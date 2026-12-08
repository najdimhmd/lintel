from .reader import read_rows


def totals_by_region(path):
    """Sum the amount column per region."""
    totals = {}
    for row in read_rows(path):
        region = row["region"]
        totals[region] = totals.get(region, 0.0) + float(row["amount"])
    return totals


def format_totals(totals):
    return "\n".join("%s\t%.2f" % (k, v) for k, v in sorted(totals.items()))
