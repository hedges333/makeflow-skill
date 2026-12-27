#!/usr/bin/env python3
"""Thin CLI entrypoint for Makeflow Scar Pack management and freshness checks (GH-683)."""

import os
import sys

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
  sys.path.insert(0, _REPO_ROOT)

from lib.packs.cli import ScarPackScript  # noqa: E402

__all__ = ["ScarPackScript"]

if __name__ == "__main__":
  sys.exit(ScarPackScript().execute())
