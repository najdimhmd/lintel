from .merge import deep_merge

DEFAULTS = {
    "server": {"host": "127.0.0.1", "port": 8000},
    "features": {"beta": False},
    "tags": ["base"],
}


def load(*layers):
    """Merge config layers over DEFAULTS; later layers win."""
    result = DEFAULTS
    for layer in layers:
        result = deep_merge(result, layer)
    return result
