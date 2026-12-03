#!/usr/bin/env python3
"""Documentation generator and verifier CLI entrypoint (GH-344)."""

import os
import sys

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
  sys.path.insert(0, _REPO_ROOT)

from lib.docgen import GenerateDocsScript  # noqa: E402

if __name__ == "__main__":
  sys.exit(GenerateDocsScript().execute())
