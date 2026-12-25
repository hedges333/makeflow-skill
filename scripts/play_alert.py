#!/usr/bin/env python3
"""CLI wrapper for testing Makeflow audio alert notifications (GH-641, SCAR-ARCH-0005)."""

import os
import sys

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
  sys.path.insert(0, _REPO_ROOT)

from lib.alert_sound import (  # noqa: E402
    BUNDLED_SOUNDS,
    PlayAlertScript,
    main,
)

__all__ = [
    "BUNDLED_SOUNDS",
    "PlayAlertScript",
    "main",
]

if __name__ == "__main__":
  sys.exit(PlayAlertScript().execute())
