#!/usr/bin/env python3
"""Issue Tracker Management CLI entrypoint (GH-305)."""

import os
import sys

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
  sys.path.insert(0, _REPO_ROOT)

from lib.trackers.cli import TrackerScript  # noqa: E402

__all__ = [
    "TrackerScript",
]

if __name__ == "__main__":
  sys.exit(TrackerScript().execute())
