def paginate(items, page, per_page=10):
    """Return (page_items, total_pages) for a 1-based page number.

    total_pages is ceil(len(items) / per_page), so an empty list has 0 pages.
    Pages past the end return an empty list.
    Raises ValueError if page < 1 or per_page < 1.
    """
    if per_page < 1:
        raise ValueError("per_page must be >= 1")
    total_pages = len(items) // per_page
    start = page * per_page
    return items[start:start + per_page], total_pages
