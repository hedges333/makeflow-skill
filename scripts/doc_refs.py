#!/usr/bin/env python3
"""Thin CLI entrypoint for the documentation reference freshness tracker (GH-830)."""

import os
import sys

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
  sys.path.insert(0, _REPO_ROOT)

from lib.doc_refs.cli import DocRefsScript  # noqa: E402

__all__ = ["DocRefsScript"]

if __name__ == "__main__":
  sys.exit(DocRefsScript().execute())
