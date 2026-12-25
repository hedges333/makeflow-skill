#!/usr/bin/env python3
"""Thin CLI entrypoint for managing user-local and project-local SQLite scar databases (GH-191)."""

import os
import sys

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
  sys.path.insert(0, _REPO_ROOT)

from lib.scars.manager import (  # noqa: E402
    USER_SCAR_JSON_FIELDS,
    EditorLauncher,
    EditorSessionResult,
    ManageScarsScript,
    UserScarDatabaseManager,
    UserScarValidationError,
    build_new_scar_template,
    edit_scar_in_editor,
    format_user_scar_json,
    load_user_scar_json_file,
    parse_strict_json,
    resolve_user_category,
    serialize_pretty_json,
    validate_user_scar_payload,
)

__all__ = [
    "USER_SCAR_JSON_FIELDS",
    "EditorLauncher",
    "EditorSessionResult",
    "ManageScarsScript",
    "UserScarDatabaseManager",
    "UserScarValidationError",
    "build_new_scar_template",
    "edit_scar_in_editor",
    "format_user_scar_json",
    "load_user_scar_json_file",
    "parse_strict_json",
    "resolve_user_category",
    "serialize_pretty_json",
    "validate_user_scar_payload",
]

if __name__ == "__main__":
  sys.exit(ManageScarsScript().execute())
