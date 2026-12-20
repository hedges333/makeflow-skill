#!/usr/bin/env python3
"""PostToolUse hook CLI entrypoint for Antigravity (GH-565, SCAR-ARCH-0005)."""

import os
import sys

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
  sys.path.insert(0, _REPO_ROOT)

from lib.post_tool_use import (  # noqa: E402
    PostToolUseScript,
    main,
)

__all__ = [
    "PostToolUseScript",
    "main",
]

if __name__ == "__main__":
  sys.exit(PostToolUseScript().execute())
