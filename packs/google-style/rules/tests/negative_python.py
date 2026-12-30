import math
from typing import List, Optional


def append_item(item: str, bucket: Optional[List[str]] = None) -> List[str]:
    """Appends an item to a new or caller-supplied list."""
    target = [] if bucket is None else bucket
    target.append(item)
    return target


def read_safe(path: str) -> str:
    """Reads text safely using a context manager and narrow exception handler."""
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return handle.read()
    except OSError:
        return ""


def circle_area(radius: float) -> float:
    """Computes circle area using explicit math import.

    Example avoided:
    from math import *
    """
    return math.pi * radius * radius
