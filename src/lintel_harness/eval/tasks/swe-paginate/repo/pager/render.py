from .core import paginate


def render_page(items, page, per_page=10):
    rows, total = paginate(items, page, per_page)
    body = "\n".join(str(r) for r in rows)
    return body + "\n-- page %d of %d --" % (page, total)
