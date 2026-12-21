#!/usr/bin/env python3
"""Background pull-request CI and bot quiescence watcher CLI entrypoint (GH-593, SCAR-ARCH-0005)."""

import os
import sys

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
  sys.path.insert(0, _REPO_ROOT)

from lib.ci_polling import (  # noqa: E402
    WaitCiScript,
    main,
    poll_ci_status,
)

__all__ = [
    "WaitCiScript",
    "main",
    "poll_ci_status",
]

if __name__ == "__main__":
  sys.exit(WaitCiScript().execute())
