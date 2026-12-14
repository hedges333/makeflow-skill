#!/usr/bin/env python3
"""Thin CLI entrypoint for interactive synthetic scar maintenance over JSON and SQLite (GH-357, GH-507)."""

import os
import sys

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
  sys.path.insert(0, _REPO_ROOT)

from lib.scars.maintenance import MaintainScarsScript  # noqa: E402

if __name__ == "__main__":
  sys.exit(MaintainScarsScript().execute())
