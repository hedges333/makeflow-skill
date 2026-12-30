#!/usr/bin/env python3
"""Offline Semgrep automated-scar runner CLI wrapper (GH-525, SCAR-ARCH-0005)."""

import os
import sys

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
  sys.path.insert(0, _REPO_ROOT)

from lib.guards.semgrep_guard import (  # noqa: E402
    SemgrepCheckScript,
    detect_config_languages,
    detect_repo_frameworks,
    detect_repo_languages,
    is_remote_semgrep_config,
    main,
    resolve_default_rule_tiers,
    run_semgrep_scan,
    select_extra_rule_configs,
    select_framework_rule_packs,
    select_rule_packs,
    validate_rules_with_semgrep,
)
from lib.guards.semgrep_rules import (  # noqa: E402
    DEFAULT_RULES_DIR,
    allowed_semgrep_languages_for_framework,
    extract_rule_file_languages,
    validate_pack_semgrep_rules,
    validate_semgrep_rules,
)

__all__ = [
    "DEFAULT_RULES_DIR",
    "SemgrepCheckScript",
    "allowed_semgrep_languages_for_framework",
    "detect_config_languages",
    "detect_repo_frameworks",
    "detect_repo_languages",
    "extract_rule_file_languages",
    "is_remote_semgrep_config",
    "main",
    "resolve_default_rule_tiers",
    "run_semgrep_scan",
    "select_extra_rule_configs",
    "select_framework_rule_packs",
    "select_rule_packs",
    "validate_pack_semgrep_rules",
    "validate_rules_with_semgrep",
    "validate_semgrep_rules",
]

if __name__ == "__main__":
  sys.exit(SemgrepCheckScript().execute())
