def title_case(text):
    """Capitalize each whitespace-separated word."""
    return " ".join(w[:1].upper() + w[1:] for w in text.split())
