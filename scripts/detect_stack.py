#!/usr/bin/env python3
"""Deterministic Target 15 project stack detector CLI wrapper (GH-785, SCAR-ARCH-0005)."""

import os
import sys

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
  sys.path.insert(0, _REPO_ROOT)

from lib.stack_detect import (  # noqa: E402
    CatalogFramework,
    CatalogLanguage,
    CatalogPack,
    DetectStackScript,
    McpConfigDetector,
    McpConfigScanResult,
    StackCatalogBuilder,
    StackCatalogResult,
    StackDetectionResult,
    StackDetector,
    SuggestedPack,
    build_stack_catalog,
    collapse_subdirectories,
    detect_stack,
    main,
)

__all__ = [
    "CatalogFramework",
    "CatalogLanguage",
    "CatalogPack",
    "DetectStackScript",
    "McpConfigDetector",
    "McpConfigScanResult",
    "StackCatalogBuilder",
    "StackCatalogResult",
    "StackDetectionResult",
    "StackDetector",
    "SuggestedPack",
    "build_stack_catalog",
    "collapse_subdirectories",
    "detect_stack",
    "main",
]

if __name__ == "__main__":
  sys.exit(DetectStackScript().execute())
