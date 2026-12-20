#!/usr/bin/env python3
"""Stop hook CLI entrypoint for Antigravity (GH-479, SCAR-ARCH-0005)."""

import os
import sys

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
  sys.path.insert(0, _REPO_ROOT)

from lib.guards.stop_guard import (  # noqa: E402
    StopGuardScript,
    main,
)

__all__ = [
    "StopGuardScript",
    "main",
]

if __name__ == "__main__":
  sys.exit(StopGuardScript().execute())
