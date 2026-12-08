def deep_merge(base, override):
    """Recursively merge override into a copy of base and return the result.

    Nested dicts are merged; any other value in override replaces the one in base.
    Neither input is modified.
    """
    result = base
    for key, value in override.items():
        if key in result and isinstance(result[key], dict) and isinstance(value, dict):
            result[key] = deep_merge(result[key], value)
        else:
            result[key] = value
    return result
