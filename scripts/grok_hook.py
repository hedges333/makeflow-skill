#!/usr/bin/env python3
"""Grok Build lifecycle hook CLI entrypoint for Makeflow (GH-850, SCAR-ARCH-0005)."""

import os
import sys

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
  sys.path.insert(0, _REPO_ROOT)

from lib.grok_hook_bridge import (  # noqa: E402
    GrokHookScript,
    main,
)

__all__ = [
    "GrokHookScript",
    "main",
]

if __name__ == "__main__":
  sys.exit(GrokHookScript().execute())
