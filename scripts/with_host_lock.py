#!/usr/bin/env python3
"""Host-wide atomic test lock CLI wrapper entrypoint (GH-705, SCAR-ARCH-0005)."""

import os
import sys

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
  sys.path.insert(0, _REPO_ROOT)

from lib.host_lock import WithHostLockScript  # noqa: E402

__all__ = ["WithHostLockScript"]

if __name__ == "__main__":
  sys.exit(WithHostLockScript().execute())
