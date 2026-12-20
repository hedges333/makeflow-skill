#!/usr/bin/env python3
"""OpenCode native Makeflow installer CLI wrapper (GH-480, SCAR-ARCH-0005)."""

import os
import sys

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
  sys.path.insert(0, _REPO_ROOT)

from lib.opencode_installer import InstallOpenCodeScript, main  # noqa: E402

__all__ = ["InstallOpenCodeScript", "main"]

if __name__ == "__main__":
  sys.exit(InstallOpenCodeScript().execute())
