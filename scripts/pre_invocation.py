#!/usr/bin/env python3
"""PreInvocation hook CLI entrypoint for Antigravity (GH-392, SCAR-ARCH-0005)."""

import os
import sys

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
  sys.path.insert(0, _REPO_ROOT)

from lib.pre_invocation import (  # noqa: E402
    PreInvocationScript,
    main,
)

__all__ = [
    "PreInvocationScript",
    "main",
]

if __name__ == "__main__":
  sys.exit(PreInvocationScript().execute())
