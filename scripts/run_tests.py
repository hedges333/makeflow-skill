#!/usr/bin/env python3
"""Zero-dependency stdlib parallel unittest runner CLI entrypoint (GH-548, SCAR-ARCH-0005)."""

import os
import sys

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
  sys.path.insert(0, _REPO_ROOT)

from lib.test_runner import RunTestsScript  # noqa: E402

__all__ = ["RunTestsScript"]

if __name__ == "__main__":
  sys.exit(RunTestsScript().execute())
