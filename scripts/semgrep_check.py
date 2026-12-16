#!/usr/bin/env python3
"""Offline Semgrep automated-scar runner CLI wrapper (GH-525, SCAR-ARCH-05)."""

import os
import sys

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
  sys.path.insert(0, _REPO_ROOT)

from lib.guards.semgrep_guard import (  # noqa: E402
    SemgrepCheckScript,
    detect_repo_languages,
    main,
    run_semgrep_scan,
    select_rule_packs,
)
from lib.guards.semgrep_rules import (  # noqa: E402
    DEFAULT_RULES_DIR,
    validate_semgrep_rules,
)

__all__ = [
    "DEFAULT_RULES_DIR",
    "SemgrepCheckScript",
    "detect_repo_languages",
    "main",
    "run_semgrep_scan",
    "select_rule_packs",
    "validate_semgrep_rules",
]

if __name__ == "__main__":
  sys.exit(SemgrepCheckScript().execute())
