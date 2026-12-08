from .parsing import parse_duration


def next_run(start_seconds, every):
    """Seconds of the next run given a start time and an interval like '15m'."""
    return start_seconds + parse_duration(every)
