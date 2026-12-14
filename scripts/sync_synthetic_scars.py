#!/usr/bin/env python3
"""Thin CLI entrypoint for syncing upstream synthetic scars into per-scar JSON and SQLite (GH-209, GH-507)."""

import os
import sys

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
  sys.path.insert(0, _REPO_ROOT)

from lib.scars.sync import SyncSyntheticScarsScript  # noqa: E402

if __name__ == "__main__":
  sys.exit(SyncSyntheticScarsScript().execute())
