#!/usr/bin/env python3
"""System Semgrep rule library discovery and config updater CLI wrapper (GH-528, SCAR-ARCH-0005)."""

import os
import sys

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
  sys.path.insert(0, _REPO_ROOT)

from lib.guards.semgrep_discovery import (  # noqa: E402
    DiscoveredSemgrepLibrary,
    DiscoverSemgrepRulesScript,
    discover_semgrep_libraries,
    main,
    save_semgrep_rule_dirs,
)

__all__ = [
    "DiscoveredSemgrepLibrary",
    "DiscoverSemgrepRulesScript",
    "discover_semgrep_libraries",
    "main",
    "save_semgrep_rule_dirs",
]

if __name__ == "__main__":
  sys.exit(DiscoverSemgrepRulesScript().execute())
