def read_rows(path):
    """Read a CSV file with a header row into a list of dicts."""
    rows = []
    with open(path, encoding="utf-8") as f:
        header = f.readline().strip().split(",")
        for line in f:
            line = line.strip()
            if not line:
                continue
            rows.append(dict(zip(header, line.split(","))))
    return rows
