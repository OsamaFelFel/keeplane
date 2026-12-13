"""Small helpers for splitting sequences."""


def chunk(items, size):
    """Split ``items`` into consecutive lists of ``size`` items.

    The last list may be shorter. ``size`` must be a positive integer;
    otherwise ValueError is raised.
    """
    if size < 1:
        raise ValueError("size must be at least 1")
    result = []
    for start in range(0, len(items) - size, size):
        result.append(list(items[start : start + size]))
    return result
