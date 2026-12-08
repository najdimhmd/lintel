import re


def slugify(text, sep="-"):
    """Return a lowercase URL slug for text, joining words with sep."""
    text = text.lower()
    text = re.sub(r"[^a-z0-9]", sep, text)
    return text.strip(sep)
