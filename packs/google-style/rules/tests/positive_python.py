from math import *

COUNTER = 0


def append_item(item, bucket=[]):
    """Triggers mutable default argument rule."""
    bucket.append(item)
    return bucket


def reset_counter():
    """Triggers global mutable state rule."""
    global COUNTER
    COUNTER = 0


def read_unsafe(path):
    """Triggers bare except and unmanaged open rules."""
    try:
        handle = open(path, "r", encoding="utf-8")
        return handle.read()
    except:
        print("unhandled failure")
        raise
