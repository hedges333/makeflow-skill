#!/usr/bin/env python3
"""Verified-tree stamp recorder CLI wrapper entrypoint (GH-924, SCAR-ARCH-0005)."""

import os
import sys

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
  sys.path.insert(0, _REPO_ROOT)

from lib.verified_tree import RecordVerifiedTreeScript  # noqa: E402

__all__ = ["RecordVerifiedTreeScript"]

if __name__ == "__main__":
  sys.exit(RecordVerifiedTreeScript().execute())
