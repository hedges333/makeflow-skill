#!/usr/bin/env python3
"""Thin CLI entrypoint for compiling Makeflow and upstream per-scar JSON files into SQLite (GH-477, GH-507)."""

import os
import sys

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
  sys.path.insert(0, _REPO_ROOT)

from lib.scars.builder import BuildScarsDbScript  # noqa: E402

if __name__ == "__main__":
  sys.exit(BuildScarsDbScript().execute())
