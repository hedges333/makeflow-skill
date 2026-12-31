"""Interactive Target 90 scar automation authoring, storage tiers, and Semgrep rule scaffolding (GH-534).

Provides immutable value objects, structured ``ask_question`` prompt builders
(``SCAR-HCI-0008``), containment-checked Semgrep rule path resolution across
project-local (``.workflow/rules/``), user-global (``<agent_plugin_data>/rules/``),
and custom (``semgrep.extraRuleDirs``) tiers, offline rule validation, and
atomic SQLite ``automated`` / ``hybrid`` lifecycle updates.
"""

from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import sqlite3
import tempfile
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple
import urllib.parse

from lib.active_state import atomic_write_text
from lib.config.agent_paths import AgentPathRegistry, safe_abspath
from lib.config.normalizers import expand_user_path
from lib.config.paths import expand_semgrep_rule_path
from lib.guards.semgrep_discovery import save_semgrep_rule_dirs
from lib.guards.semgrep_guard import validate_rules_with_semgrep
from lib.guards.semgrep_rules import (
    SEMGREP_LANGUAGE_ALIASES,
    VALID_SEMGREP_SEVERITIES,
    validate_single_semgrep_rule_file,
)
from lib.scars.db import (
    ENFORCED_SCAR_LIFECYCLES,
    LIFECYCLE_AUTOMATED,
    automate_scar_in_db,
    normalize_lifecycle,
)
from lib.reference_manuals import FRAMEWORK_PARENT_LANGUAGES
from lib.scars.metadata import parse_json_list
from lib.scars.ontology import (
    VALID_SCAR_FRAMEWORKS,
    VALID_SCAR_LANGUAGES,
    extract_id_namespace_prefix,
    is_framework_scar_id,
    parse_canonical_framework_namespace,
)

VALID_AUTOMATION_FORMATS: Tuple[str, ...] = (
    "semgrep",
    "native_linter",
    "project_test_or_script",
    "keep_prose",
)
VALID_PACK_AUTOMATION_FORMATS: Tuple[str, ...] = (
    "semgrep",
    "pack_gate",
    "tool_guard",
    "keep_prose",
)
VALID_RULE_STORAGE_TIERS: Tuple[str, ...] = (
    "project",
    "user",
    "custom",
    "framework",
    "pack",
)

_SCAR_ID_RE = re.compile(r"\ASCAR-(?:[A-Z0-9]+-)+\d+\Z")
_UPSTREAM_REPLACEABLE_SCAR_ID_RE = re.compile(
    r"\bSCAR-(?:(?:LOCAL|USER|CUSTOM)-(?:[A-Z0-9]+-)*\d+|PACK-(?:[A-Z0-9]+-)+\d{4,}|(?:(?:LANG|FW)-[A-Z0-9]+-)?[A-Z0-9]+-\d{4,})\b",
    re.IGNORECASE,
)
_TOP_LEVEL_RULES_RE = re.compile(r"(?m)^rules\s*:")
_RULE_ID_LINE_RE = re.compile(r"(?m)^\s*-\s*id\s*:\s*\S+")
_LICENSE_LINE_RE = re.compile(r"(?m)^\s*license\s*:\s*([^\r\n#]+)")


def _validate_zero_dep_semgrep_yaml(
    raw_yaml: str,
    *,
    require_mit_license: bool,
) -> None:
  """Fail-closed zero-dependency check used when no YAML parser library is installed."""
  if not _TOP_LEVEL_RULES_RE.search(raw_yaml):
    raise ValueError(
        "Semgrep rule YAML must declare a top-level 'rules:' list."
    )
  rule_count = len(_RULE_ID_LINE_RE.findall(raw_yaml))
  if rule_count == 0:
    raise ValueError(
        "Semgrep rule YAML must declare at least one rule entry with 'id:'."
    )
  if not require_mit_license:
    return
  raw_licenses = [
      m.group(1).strip().strip("'\"") for m in _LICENSE_LINE_RE.finditer(raw_yaml)
  ]
  if len(raw_licenses) < rule_count:
    raise ValueError(
        "Every Semgrep rule entry must declare 'license: MIT' in metadata."
    )
  non_mit = [lic for lic in raw_licenses if lic != "MIT"]
  if non_mit:
    raise ValueError(
        f"Every Semgrep rule entry must declare 'license: MIT'; found {non_mit[0]!r}."
    )

_LANGUAGE_INPUT_ALIASES: Dict[str, str] = {
    "c#": "csharp",
    "c++": "cpp",
    "generic": "universal",
    "golang": "go",
    "js": "javascript",
    "kt": "kotlin",
    "py": "python",
    "rb": "ruby",
    "regex": "universal",
    "sh": "bash",
    "shell": "bash",
    "ts": "typescript",
}


def _validate_authoring_scar_id(scar_id: Any) -> str:
  """Validates and normalizes a scar ID for rule authoring without traversal."""
  if not isinstance(scar_id, str) or not scar_id.strip():
    raise ValueError("Scar ID must be a non-empty string.")
  if "\n" in scar_id or "\r" in scar_id or "\x00" in scar_id:
    raise ValueError("Scar ID must be a single line without control characters.")
  normalized = scar_id.strip().upper()
  if not _SCAR_ID_RE.fullmatch(normalized):
    raise ValueError(
        f"Invalid scar ID '{scar_id}'. Expected format like 'SCAR-LOCAL-SEC-0001' "
        "or 'SCAR-LANG-PYTHON-SEC-0001'."
    )
  return normalized


def normalize_rule_language(language: Any) -> str:
  """Normalizes and validates a Semgrep rule language directory name.

  Args:
    language: Raw language identifier or common alias (such as ``py``, ``sh``,
      ``ts``, ``js``, ``generic``, or ``python``).

  Returns:
    Canonical lowercase Makeflow language directory name in
    ``VALID_SCAR_LANGUAGES``.

  Raises:
    ValueError: If ``language`` is empty or unsupported.
  """
  if not isinstance(language, str) or not language.strip():
    raise ValueError("Rule language must be a non-empty string.")
  raw = language.strip().lower()
  if "/" in raw or "\\" in raw or ".." in raw or "\x00" in raw:
    raise ValueError(
        f"Rule language '{language}' contains forbidden path characters."
    )
  normalized = _LANGUAGE_INPUT_ALIASES.get(raw, raw)
  if normalized not in VALID_SCAR_LANGUAGES:
    raise ValueError(
        f"Unsupported rule language '{language}'. "
        "Expected a supported Makeflow language (for example python, bash, go, "
        "typescript, rust, or universal)."
    )
  return normalized


@dataclass(frozen=True)
class SemgrepRuleTarget:
  """Immutable resolved filesystem destination and ``enforced_by`` pointer for a rule.

  Attributes:
    scar_id: Normalized uppercase scar identifier.
    language: Canonical Makeflow language directory name.
    rule_tier: Storage tier (``project``, ``user``, or ``custom``).
    rules_root: Absolute root directory for the selected storage tier.
    rule_path: Absolute path to ``<rules_root>/<language>/<scar_id>.yaml``.
    enforced_by: Portable ``semgrep:<path>`` pointer stored in SQLite.
  """

  scar_id: str
  language: str
  rule_tier: str
  rules_root: str
  rule_path: str
  enforced_by: str

  def to_dict(self) -> Dict[str, str]:
    """Serializes this rule target into a JSON-compatible dictionary.

    Returns:
      Dictionary with ``scarId``, ``language``, ``ruleTier``, ``rulesRoot``,
      ``rulePath``, and ``enforcedBy``.
    """
    return {
        "scarId": self.scar_id,
        "language": self.language,
        "ruleTier": self.rule_tier,
        "rulesRoot": self.rules_root,
        "rulePath": self.rule_path,
        "enforcedBy": self.enforced_by,
    }


@dataclass(frozen=True)
class SemgrepRuleContribution:
  """Immutable MIT Semgrep rule and synthetic example bundle for upstream submission.

  Attributes:
    rule_yaml: Raw Semgrep rule YAML text declaring ``metadata.license: MIT``.
    language: Optional language fence label for positive and negative examples.
    positive_example: Optional synthetic code snippet that should match the rule.
    negative_example: Optional synthetic code snippet that should not match the rule.
  """

  rule_yaml: str
  language: str = ""
  positive_example: str = ""
  negative_example: str = ""


@dataclass(frozen=True)
class SemgrepRuleAuthoringResult:
  """Immutable receipt returned by ``SemgrepRuleAuthor.author_and_automate``.

  Attributes:
    scar_id: Normalized uppercase scar identifier.
    db_path: Absolute path to the updated SQLite scar database.
    scar_tier: Storage tier of the updated scar database (``project``, ``user``,
      or ``custom``).
    rule_tier: Storage tier of the authored Semgrep rule file (``project``,
      ``user``, or ``custom``).
    language: Canonical Makeflow language directory name.
    rule_path: Absolute path to the written ``<SCAR-ID>.yaml`` file.
    enforced_by: ``semgrep:<path>`` value saved into SQLite.
    lifecycle: Final SQLite lifecycle state (``automated`` or ``hybrid``).
    yaml_validation: Structural YAML validation status (``PASSED`` or
      ``SKIPPED_MISSING_YAML_PARSER``).
    semgrep_validation: Offline ``semgrep scan`` validation status (``PASSED``
      or ``SKIPPED_MISSING_SEMGREP``).
    registered_config_files: Tuple of config files updated with
      ``semgrep.extraRuleDirs`` (empty unless requested for ``custom`` tier).
    warnings: Tuple of non-fatal warning messages.
  """

  scar_id: str
  db_path: str
  scar_tier: str
  rule_tier: str
  language: str
  rule_path: str
  enforced_by: str
  lifecycle: str
  yaml_validation: str
  semgrep_validation: str
  registered_config_files: Tuple[str, ...] = ()
  warnings: Tuple[str, ...] = ()

  def to_dict(self) -> Dict[str, Any]:
    """Serializes this authoring receipt to a JSON-ready dictionary.

    Returns:
      Dictionary containing paths, lifecycle, validation statuses, registered
      config files, and warnings.
    """
    return {
        "scarId": self.scar_id,
        "dbPath": self.db_path,
        "scarTier": self.scar_tier,
        "ruleTier": self.rule_tier,
        "language": self.language,
        "rulePath": self.rule_path,
        "enforcedBy": self.enforced_by,
        "lifecycle": self.lifecycle,
        "yamlValidation": self.yaml_validation,
        "semgrepValidation": self.semgrep_validation,
        "registeredConfigFiles": list(self.registered_config_files),
        "warnings": list(self.warnings),
    }


def _is_makeflow_checkout_workspace(
    workspace_dir: Optional[str],
    *,
    home_dir: Optional[str] = None,
) -> bool:
  """Returns True when ``workspace_dir`` is a verified Makeflow repository checkout."""
  if not isinstance(workspace_dir, str) or not workspace_dir.strip():
    return False
  ws_abs = safe_abspath(
      expand_user_path(workspace_dir.strip(), home_dir=home_dir)
  )
  return (
      os.path.isfile(os.path.join(ws_abs, "plugin.json"))
      and os.path.isdir(os.path.join(ws_abs, "skills", "makeflow", "data", "rules"))
      and os.path.isdir(os.path.join(ws_abs, "skills", "makeflow", "data", "scars"))
  )


def _resolve_framework_for_authoring(
    scar_id: str,
    framework: Optional[str] = None,
) -> Optional[str]:
  """Resolves and validates optional framework scope for ``SCAR-FW-*`` rule authoring."""
  explicit_fw: Optional[str] = None
  if framework is not None:
    if not isinstance(framework, str) or not framework.strip():
      raise ValueError("Framework name must not be blank when explicitly provided.")
    if "\n" in framework or "\r" in framework or "\x00" in framework:
      raise ValueError("Framework name must not contain control characters.")
    clean_fw = framework.strip().lower()
    if clean_fw not in VALID_SCAR_FRAMEWORKS:
      raise ValueError(
          f"Unsupported framework '{framework}'. Expected one of: "
          f"{', '.join(sorted(VALID_SCAR_FRAMEWORKS))}."
      )
    explicit_fw = clean_fw

  id_fw: Optional[str] = None
  norm_id = str(scar_id or "").strip().upper()
  if is_framework_scar_id(norm_id):
    id_fw, _ = parse_canonical_framework_namespace(
        extract_id_namespace_prefix(norm_id)
    )

  if explicit_fw and id_fw and explicit_fw != id_fw:
    raise ValueError(
        f"Explicit framework '{explicit_fw}' does not match scar ID '{norm_id}' "
        f"(expected '{id_fw}')."
    )
  return explicit_fw or id_fw


def build_automation_format_prompt(
    scar_id: str,
    *,
    title: str = "",
    languages: Sequence[str] = (),
    source_tier: str = "project",
    pack_id: Optional[str] = None,
) -> Dict[str, Any]:
  """Builds an ``ask_question`` specification for Target 90 enforcement format selection.

  Pairs concise option labels with plain-English ``optionDetails`` so agents
  print full context in chat content alongside ``ask_question`` (``SCAR-HCI-0008``).

  Args:
    scar_id: Candidate scar identifier being evaluated for automation.
    title: Optional short descriptive scar title.
    languages: Optional sequence of normalized language tags for the scar.
    source_tier: Effective scar storage tier (``project``, ``user``, ``custom``,
      ``pack``, ``pack-local``, ``pack-bundled``, or ``bundled``).
    pack_id: Optional canonical Scar Pack ID slug for pack-specific format options.

  Returns:
    Dictionary containing ``question``, ``options``, ``formats``, and
    ``optionDetails``.
  """
  norm_id = _validate_authoring_scar_id(scar_id)
  clean_title = str(title or "").strip()
  lang_note = ", ".join(str(x).strip() for x in languages if str(x).strip())
  subject = f"{norm_id} ({clean_title})" if clean_title else norm_id
  if lang_note:
    subject = f"{subject} [{lang_note}]"

  clean_tier = str(source_tier or "project").strip().lower()
  clean_pack = str(pack_id or "").strip().lower()
  if clean_pack or clean_tier in ("pack", "pack-local", "pack-bundled"):
    pack_slug = clean_pack or "<id>"
    options = [
        f"(Recommended) Pack Semgrep YAML rule (packs/{pack_slug}/rules/)",
        f"Pack custom gate script (packs/{pack_slug}/gates/)",
        f"Declarative pack toolGuards (packs/{pack_slug}/pack.json)",
        "Keep as prose (active or hybrid)",
    ]
    option_details = [
        {
            "format": "semgrep",
            "label": options[0],
            "description": (
                f"Portable AST pattern stored under packs/{pack_slug}/rules/ "
                "and linked via enforced_by 'semgrep:rules/<lang>/<SCAR-ID>.yaml'."
            ),
        },
        {
            "format": "pack_gate",
            "label": options[1],
            "description": (
                f"Deterministic compliance gate under packs/{pack_slug}/gates/ "
                "linked via enforced_by 'gate:<gate-id>'."
            ),
        },
        {
            "format": "tool_guard",
            "label": options[2],
            "description": (
                f"Data-only PreToolUse regex guard declared in packs/{pack_slug}/pack.json "
                f"toolGuards and linked via 'tool-guard:{pack_slug}:<rule-id>'."
            ),
        },
        {
            "format": "keep_prose",
            "label": options[3],
            "description": (
                "Keep the pack scar active as prose guidance (or set hybrid "
                "when a partial deterministic check exists)."
            ),
        },
    ]
    return {
        "scarId": norm_id,
        "sourceTier": clean_tier,
        "packId": clean_pack,
        "question": f"How would you like to enforce {subject}?",
        "options": options,
        "formats": list(VALID_PACK_AUTOMATION_FORMATS),
        "optionDetails": option_details,
    }

  options = [
      "(Recommended) Semgrep YAML rule",
      "Native language linter rule",
      "Project test or guard script",
      "Keep as prose (active or hybrid)",
  ]
  option_details = [
      {
          "format": "semgrep",
          "label": options[0],
          "description": (
              "Portable cross-language AST pattern run automatically by "
              "semgrep-check, with automatic prose fallback in "
              "workflow_query_scars when semgrep is missing."
          ),
      },
      {
          "format": "native_linter",
          "label": options[1],
          "description": (
              "Configure a native linter rule such as ruff, eslint, clippy, or "
              "dart analyze in this project's linter configuration."
          ),
      },
      {
          "format": "project_test_or_script",
          "label": options[2],
          "description": (
              "Add a behavioral, architectural, or multi-file unit test or "
              "guard script in the repository."
          ),
      },
      {
          "format": "keep_prose",
          "label": options[3],
          "description": (
              "Keep the scar active as prose guidance (or set hybrid if a "
              "partial check exists)."
          ),
      },
  ]
  return {
      "scarId": norm_id,
      "sourceTier": clean_tier,
      "question": f"How would you like to enforce {subject}?",
      "options": options,
      "formats": list(VALID_AUTOMATION_FORMATS),
      "optionDetails": option_details,
  }


def build_semgrep_storage_scope_prompt(
    scar_id: str,
    language: str,
    *,
    workspace_dir: Optional[str] = None,
    agent: Optional[str] = None,
    home_dir: Optional[str] = None,
    configured_extra_dirs: Sequence[str] = (),
    framework: Optional[str] = None,
    pack_dir: Optional[str] = None,
) -> Dict[str, Any]:
  """Builds an ``ask_question`` specification for Semgrep rule storage scope selection.

  Resolves exact project-local, user-global, framework, or pack target paths
  alongside any configured ``semgrep.extraRuleDirs`` entries so agents disclose
  concrete destinations before writing rule files (``SCAR-HCI-0008``).

  Args:
    scar_id: Candidate scar identifier.
    language: Target rule language directory name or alias.
    workspace_dir: Optional active workspace root for project-local path resolution.
    agent: Optional active agent profile override for user-global path resolution.
    home_dir: Optional home directory override for hermetic testing.
    configured_extra_dirs: Optional sequence of currently configured
      ``semgrep.extraRuleDirs`` paths.
    framework: Optional framework slug for ``SCAR-FW-*`` framework rule paths.
    pack_dir: Optional Scar Pack directory path for ``--pack`` workflows.

  Returns:
    Dictionary containing ``question``, ``options``, ``tiers``,
    ``resolvedPaths``, ``configuredExtraRuleDirs``, and ``optionDetails``.
  """
  norm_id = _validate_authoring_scar_id(scar_id)
  norm_lang = normalize_rule_language(language)

  if pack_dir is not None and str(pack_dir).strip():
    pack_target = resolve_semgrep_rule_target(
        norm_id,
        norm_lang,
        rule_tier="pack",
        pack_dir=pack_dir,
        workspace_dir=workspace_dir,
        home_dir=home_dir,
    )
    opt_label = f"(Recommended) Scar Pack rules ({pack_target.enforced_by})"
    return {
        "scarId": norm_id,
        "language": norm_lang,
        "question": f"Where should Makeflow store the Semgrep rule for {norm_id}?",
        "options": [opt_label],
        "tiers": ["pack"],
        "resolvedPaths": {"pack": pack_target.rule_path},
        "configuredExtraRuleDirs": [],
        "optionDetails": [
            {
                "tier": "pack",
                "label": opt_label,
                "path": pack_target.rule_path,
                "description": (
                    "Stored inside the Scar Pack rules directory and linked via "
                    f"{pack_target.enforced_by} after rebuilding scars_registry.db."
                ),
            }
        ],
    }

  eff_fw = _resolve_framework_for_authoring(norm_id, framework)
  user_target = resolve_semgrep_rule_target(
      norm_id,
      norm_lang,
      rule_tier="user",
      agent=agent,
      home_dir=home_dir,
      framework=eff_fw,
  )
  resolved_paths: Dict[str, str] = {"user": user_target.rule_path}
  rel_suffix = (
      f"frameworks/{eff_fw}/{norm_id}.yaml"
      if eff_fw
      else f"{norm_lang}/{norm_id}.yaml"
  )
  project_display = f"<workspace>/.workflow/rules/{rel_suffix}"
  if workspace_dir and str(workspace_dir).strip():
    proj_target = resolve_semgrep_rule_target(
        norm_id,
        norm_lang,
        rule_tier="project",
        workspace_dir=workspace_dir,
        home_dir=home_dir,
        framework=eff_fw,
    )
    resolved_paths["project"] = proj_target.rule_path
    project_display = proj_target.rule_path
    if eff_fw and _is_makeflow_checkout_workspace(workspace_dir, home_dir=home_dir):
      fw_target = resolve_semgrep_rule_target(
          norm_id,
          norm_lang,
          rule_tier="framework",
          workspace_dir=workspace_dir,
          home_dir=home_dir,
          framework=eff_fw,
      )
      resolved_paths["framework"] = fw_target.rule_path

  extra_dirs = [str(d).strip() for d in configured_extra_dirs if str(d).strip()]
  options = [
      "(Recommended) Project-local (.workflow/rules/)",
      "User-global (<agent_plugin_data>/rules/)",
      "Custom configured directory (semgrep.extraRuleDirs)",
  ]
  tiers_out: List[str] = ["project", "user", "custom"]
  option_details = [
      {
          "tier": "project",
          "label": options[0],
          "path": project_display,
          "description": (
              "Shared with this repository and auto-discovered by semgrep-check."
          ),
      },
      {
          "tier": "user",
          "label": options[1],
          "path": user_target.rule_path,
          "description": (
              "Shared across all of your repositories and auto-discovered by "
              "semgrep-check."
          ),
      },
      {
          "tier": "custom",
          "label": options[2],
          "path": extra_dirs[0] if extra_dirs else "<custom_rule_dir>",
          "description": (
              "Stored in a custom team or shared directory registered via "
              "semgrep.extraRuleDirs in .workflow/config.json or user-global config.json."
          ),
      },
  ]
  if eff_fw and "framework" in resolved_paths:
    fw_label = f"Bundled framework rules (skills/makeflow/data/rules/frameworks/{eff_fw}/)"
    options.append(fw_label)
    tiers_out.append("framework")
    option_details.append({
        "tier": "framework",
        "label": fw_label,
        "path": resolved_paths["framework"],
        "description": (
            f"Bundled Layer 2 framework rule scoped to detected '{eff_fw}' manifests."
        ),
    })

  result_payload: Dict[str, Any] = {
      "scarId": norm_id,
      "language": norm_lang,
      "question": f"Where should Makeflow store the Semgrep rule for {norm_id}?",
      "options": options,
      "tiers": tiers_out,
      "resolvedPaths": resolved_paths,
      "configuredExtraRuleDirs": extra_dirs,
      "optionDetails": option_details,
  }
  if eff_fw:
    result_payload["framework"] = eff_fw
  return result_payload


def resolve_semgrep_rule_target(
    scar_id: str,
    language: str,
    *,
    rule_tier: str,
    workspace_dir: Optional[str] = None,
    custom_rule_dir: Optional[str] = None,
    agent: Optional[str] = None,
    home_dir: Optional[str] = None,
    framework: Optional[str] = None,
    pack_dir: Optional[str] = None,
) -> SemgrepRuleTarget:
  """Resolves the destination Semgrep rule file path and ``enforced_by`` pointer.

  Enforces canonical path containment (``SCAR-LANG-PYTHON-STORAGE-0001``) so
  resolved rule files never escape their tier root directory. Supports standard
  language rules, Layer 2 framework rules (``frameworks/<fw>/<SCAR-FW-...>.yaml``),
  and Layer 3 Scar Pack rules (``<pack_dir>/rules/<lang>/<SCAR-PACK-...>.yaml``).

  Args:
    scar_id: Canonical or tier-scoped scar identifier.
    language: Target language name or alias.
    rule_tier: Storage tier (``project``, ``user``, ``custom``, ``framework``,
      or ``pack``).
    workspace_dir: Project root directory (required when ``rule_tier`` is
      ``project`` or ``framework``, or when expanding relative custom paths).
    custom_rule_dir: Custom Semgrep rules root directory (required when
      ``rule_tier == "custom"``).
    agent: Optional active agent override for user-global paths.
    home_dir: Optional home directory override for hermetic testing.
    framework: Optional canonical framework slug (auto-detected from
      ``SCAR-FW-*`` when omitted).
    pack_dir: Scar Pack root directory (required when ``rule_tier == "pack"``).

  Returns:
    Frozen ``SemgrepRuleTarget`` instance.

  Raises:
    ValueError: If inputs are invalid, parent language checks fail, required
      paths are missing, or the resolved rule path escapes its root directory.
  """
  norm_id = _validate_authoring_scar_id(scar_id)
  norm_lang = normalize_rule_language(language)
  clean_tier = str(rule_tier or "").strip().lower()
  if clean_tier not in VALID_RULE_STORAGE_TIERS:
    valid = ", ".join(VALID_RULE_STORAGE_TIERS)
    raise ValueError(
        f"Unsupported rule storage tier '{rule_tier}'. Expected one of: {valid}."
    )

  ws_abs: Optional[str] = None
  if workspace_dir and isinstance(workspace_dir, str) and workspace_dir.strip():
    ws_abs = safe_abspath(
        expand_user_path(workspace_dir.strip(), home_dir=home_dir)
    )

  if clean_tier == "pack":
    if not isinstance(pack_dir, str) or not pack_dir.strip() or "\x00" in pack_dir:
      raise ValueError("pack_dir is required when rule_tier is 'pack'.")
    from lib.packs.manifest import load_pack_manifest

    pack_root = Path(
        safe_abspath(expand_user_path(pack_dir.strip(), home_dir=home_dir))
    ).resolve()
    manifest = load_pack_manifest(pack_root)
    rules_rel = (manifest.rules_dir or "rules").strip().strip("/")
    rules_root = os.path.abspath(str(pack_root / rules_rel))
    base_resolved = Path(rules_root).resolve()
    target_path = (base_resolved / norm_lang / f"{norm_id}.yaml").resolve()
    if not target_path.is_relative_to(base_resolved):
      raise ValueError(
          f"Resolved rule path '{target_path}' escapes root directory '{base_resolved}'."
      )
    return SemgrepRuleTarget(
        scar_id=norm_id,
        language=norm_lang,
        rule_tier="pack",
        rules_root=rules_root,
        rule_path=os.path.join(rules_root, norm_lang, f"{norm_id}.yaml"),
        enforced_by=f"semgrep:{rules_rel}/{norm_lang}/{norm_id}.yaml",
    )

  eff_fw = _resolve_framework_for_authoring(norm_id, framework)
  if eff_fw is not None:
    allowed_parents = FRAMEWORK_PARENT_LANGUAGES.get(eff_fw, ())
    if norm_lang not in allowed_parents:
      allowed_str = ", ".join(allowed_parents)
      raise ValueError(
          f"Language '{norm_lang}' is not a valid parent language for framework "
          f"'{eff_fw}'. Expected one of: {allowed_str}."
      )

  if clean_tier == "framework":
    if not eff_fw:
      raise ValueError(
          "rule_tier 'framework' requires a SCAR-FW-* scar ID or explicit framework."
      )
    if not ws_abs:
      raise ValueError(
          "workspace_dir is required when rule_tier is 'framework'."
      )
    if not _is_makeflow_checkout_workspace(ws_abs, home_dir=home_dir):
      raise ValueError(
          "rule_tier 'framework' is only valid inside a Makeflow repository checkout "
          "(requires plugin.json, skills/makeflow/data/rules/, and skills/makeflow/data/scars/). "
          "Use 'project', 'user', or 'custom' in external repositories."
      )
    rules_root = os.path.abspath(
        os.path.join(ws_abs, "skills", "makeflow", "data", "rules")
    )
    rel_parts = ("frameworks", eff_fw, f"{norm_id}.yaml")
    enforced_by = (
        f"semgrep:skills/makeflow/data/rules/frameworks/{eff_fw}/{norm_id}.yaml"
    )
  elif clean_tier == "project":
    if not ws_abs:
      raise ValueError(
          "workspace_dir is required when rule_tier is 'project'."
      )
    rules_root = os.path.abspath(os.path.join(ws_abs, ".workflow", "rules"))
    if eff_fw:
      rel_parts = ("frameworks", eff_fw, f"{norm_id}.yaml")
      enforced_by = f"semgrep:.workflow/rules/frameworks/{eff_fw}/{norm_id}.yaml"
    else:
      rel_parts = (norm_lang, f"{norm_id}.yaml")
      enforced_by = f"semgrep:.workflow/rules/{norm_lang}/{norm_id}.yaml"
  elif clean_tier == "user":
    profile = AgentPathRegistry(home_dir=home_dir).get_profile(agent)
    rules_root = os.path.abspath(os.path.join(profile.plugin_data_dir, "rules"))
    if eff_fw:
      rel_parts = ("frameworks", eff_fw, f"{norm_id}.yaml")
      enforced_by = (
          f"semgrep:{{agent_data}}/rules/frameworks/{eff_fw}/{norm_id}.yaml"
      )
    else:
      rel_parts = (norm_lang, f"{norm_id}.yaml")
      enforced_by = f"semgrep:{{agent_data}}/rules/{norm_lang}/{norm_id}.yaml"
  else:
    if (
        not isinstance(custom_rule_dir, str)
        or not custom_rule_dir.strip()
        or "\x00" in custom_rule_dir
    ):
      raise ValueError(
          "custom_rule_dir is required when rule_tier is 'custom'."
      )
    expanded = expand_semgrep_rule_path(
        custom_rule_dir.strip(),
        workspace_dir=ws_abs,
        agent=agent,
        home_dir=home_dir,
    )
    if not expanded:
      raise ValueError(
          f"Could not resolve custom_rule_dir '{custom_rule_dir}'."
      )
    rules_root = os.path.abspath(expanded)
    rel_parts = (
        ("frameworks", eff_fw, f"{norm_id}.yaml")
        if eff_fw
        else (norm_lang, f"{norm_id}.yaml")
    )
    enforced_by = ""

  base_resolved = Path(rules_root).resolve()
  target_path = base_resolved.joinpath(*rel_parts).resolve()
  if not target_path.is_relative_to(base_resolved):
    raise ValueError(
        f"Resolved rule path '{target_path}' escapes root directory '{base_resolved}'."
    )

  rule_path_str = os.path.join(rules_root, *rel_parts)
  if clean_tier == "custom":
    if ws_abs:
      ws_resolved = Path(ws_abs).resolve()
      if target_path.is_relative_to(ws_resolved):
        rel_posix = target_path.relative_to(ws_resolved).as_posix()
        enforced_by = f"semgrep:{rel_posix}"
      else:
        enforced_by = f"semgrep:{Path(rule_path_str).as_posix()}"
    else:
      enforced_by = f"semgrep:{Path(rule_path_str).as_posix()}"

  return SemgrepRuleTarget(
      scar_id=norm_id,
      language=norm_lang,
      rule_tier=clean_tier,
      rules_root=rules_root,
      rule_path=rule_path_str,
      enforced_by=enforced_by,
  )


def _format_yaml_pattern_value(value: str, indent: int) -> List[str]:
  """Formats a single-line or multi-line Semgrep pattern value safely in YAML 1.2."""
  cleaned = str(value or "").strip("\r\n")
  if not cleaned.strip():
    raise ValueError("Semgrep pattern expression must be non-empty.")
  if "\n" not in cleaned:
    return [json.dumps(cleaned)]
  pad = " " * indent
  lines = ["|"]
  for part in cleaned.splitlines():
    lines.append(f"{pad}{part}" if part else "")
  return lines


def scaffold_semgrep_rule_yaml(
    scar_id: str,
    *,
    language: str,
    message: str,
    severity: str = "ERROR",
    pattern: Optional[str] = None,
    pattern_either: Optional[Sequence[str]] = None,
    pattern_regex: Optional[str] = None,
    category: str = "",
    author: str = "user",
    license_id: str = "MIT",
) -> str:
  """Generates a canonical Makeflow-compatible Semgrep rule YAML document.

  Args:
    scar_id: Canonical or tier-scoped scar identifier.
    language: Target language name or alias.
    message: Concise rule violation message shown when Semgrep matches code.
    severity: Diagnostic severity (``ERROR``, ``WARNING``, or ``INFO``).
    pattern: Optional single Semgrep ``pattern`` expression.
    pattern_either: Optional sequence of expressions for ``pattern-either``.
    pattern_regex: Optional ``pattern-regex`` regular expression string.
    category: Optional canonical domain category code (for example ``SEC``).
    author: Author attribution stored in ``metadata.author``.
    license_id: SPDX license string stored in ``metadata.license`` (default ``MIT``).

  Returns:
    UTF-8 Semgrep YAML rule text ending with a trailing newline.

  Raises:
    ValueError: If required fields are invalid or zero pattern expressions are provided.
  """
  norm_id = _validate_authoring_scar_id(scar_id)
  norm_lang = normalize_rule_language(language)
  semgrep_lang = SEMGREP_LANGUAGE_ALIASES.get(norm_lang, (norm_lang,))[0]

  norm_sev = str(severity or "ERROR").strip().upper()
  if norm_sev not in VALID_SEMGREP_SEVERITIES:
    valid_sev = ", ".join(VALID_SEMGREP_SEVERITIES)
    raise ValueError(
        f"Invalid Semgrep severity '{severity}'. Expected one of: {valid_sev}."
    )

  clean_msg = str(message or "").strip()
  if not clean_msg:
    raise ValueError("Semgrep rule message must be non-empty.")
  if not clean_msg.upper().startswith(norm_id):
    clean_msg = f"{norm_id}: {clean_msg}"

  clean_pattern = str(pattern).strip("\r\n") if pattern is not None else ""
  clean_either = [
      str(item).strip("\r\n")
      for item in (pattern_either or ())
      if isinstance(item, str) and item.strip()
  ]
  clean_regex = str(pattern_regex).strip("\r\n") if pattern_regex is not None else ""

  provided_modes = sum(
      1
      for flag in (bool(clean_pattern.strip()), bool(clean_either), bool(clean_regex.strip()))
      if flag
  )
  if provided_modes == 0:
    raise ValueError(
        "Provide at least one Semgrep pattern (--pattern, --pattern-either, or --pattern-regex), "
        "or supply a complete rule file via --rule-yaml."
    )
  if provided_modes > 1:
    raise ValueError(
        "Specify only one of --pattern, --pattern-either, or --pattern-regex; "
        "use --rule-yaml for combined multi-clause Semgrep rules."
    )

  clean_license = str(license_id or "MIT").strip()
  if not clean_license:
    raise ValueError("Semgrep rule license must be non-empty.")
  clean_author = str(author or "user").strip() or "user"
  clean_cat = str(category or "").strip().upper()

  lines: List[str] = [
      "rules:",
      f"  - id: {norm_id}",
      f"    languages: [{semgrep_lang}]",
      f"    severity: {norm_sev}",
      f"    message: {json.dumps(clean_msg)}",
  ]

  if clean_pattern.strip():
    pat_lines = _format_yaml_pattern_value(clean_pattern, indent=6)
    lines.append(f"    pattern: {pat_lines[0]}")
    lines.extend(pat_lines[1:])
  elif clean_either:
    lines.append("    pattern-either:")
    for item in clean_either:
      item_lines = _format_yaml_pattern_value(item, indent=10)
      lines.append(f"      - pattern: {item_lines[0]}")
      lines.extend(item_lines[1:])
  else:
    rx_lines = _format_yaml_pattern_value(clean_regex, indent=6)
    lines.append(f"    pattern-regex: {rx_lines[0]}")
    lines.extend(rx_lines[1:])

  lines.extend([
      "    metadata:",
      f"      scar_id: {norm_id}",
      f"      license: {json.dumps(clean_license)}",
      f"      author: {json.dumps(clean_author)}",
  ])
  if clean_cat:
    lines.append(f"      category: {json.dumps(clean_cat)}")

  return "\n".join(lines) + "\n"


def _read_scar_row_for_authoring(db_path: str, scar_id: str) -> Dict[str, Any]:
  """Reads title, category, languages, and reflex for ``scar_id`` strictly read-only."""
  if not os.path.isfile(db_path):
    raise ValueError(f"Scar database not found: '{db_path}'.")
  ro_uri = f"file:{urllib.parse.quote(os.path.abspath(db_path), safe='/')}?mode=ro"
  conn: Optional[sqlite3.Connection] = None
  try:
    conn = sqlite3.connect(ro_uri, uri=True)
    cur = conn.cursor()
    cur.execute(
        "SELECT id, title, category, languages, reflex, lifecycle, enforced_by "
        "FROM scars WHERE UPPER(id) = ?",
        (scar_id.upper(),),
    )
    row = cur.fetchone()
    if row is None:
      raise ValueError(
          f"Scar '{scar_id}' not found in database '{db_path}'."
      )
    return {
        "id": str(row[0] or "").strip().upper(),
        "title": str(row[1] or "").strip(),
        "category": str(row[2] or "").strip().upper(),
        "languages": tuple(
            str(x).strip().lower()
            for x in parse_json_list(row[3] or "[]")
            if str(x).strip()
        ),
        "reflex": str(row[4] or "").strip(),
        "lifecycle": str(row[5] or "active").strip().lower(),
        "enforced_by": row[6],
    }
  except sqlite3.Error as exc:
    raise ValueError(f"Failed to read scar database '{db_path}': {exc}") from exc
  finally:
    if conn is not None:
      conn.close()


class SemgrepRuleAuthor:
  """Facade orchestrating Semgrep rule scaffolding, offline validation, and SQLite updates."""

  def __init__(self, *, env: Optional[Mapping[str, str]] = None) -> None:
    """Initializes ``SemgrepRuleAuthor`` with an optional environment mapping.

    Args:
      env: Optional environment variable mapping forwarded to offline Semgrep
        rule compilation. Defaults to live ``os.environ``.
    """
    self.env = env

  def load_scar_context(self, db_path: str, scar_id: str) -> Dict[str, Any]:
    """Loads existing scar metadata from ``db_path`` for authoring prompts and defaults.

    Args:
      db_path: Path to the SQLite scar registry database.
      scar_id: Canonical or tier-scoped scar identifier.

    Returns:
      Dictionary containing ``id``, ``title``, ``category``, ``languages``,
      ``reflex``, ``lifecycle``, and ``enforced_by``.

    Raises:
      ValueError: If ``scar_id`` is invalid or the database or scar row is missing.
    """
    norm_id = _validate_authoring_scar_id(scar_id)
    abs_db = os.path.abspath(os.path.expanduser(str(db_path or "").strip()))
    return _read_scar_row_for_authoring(abs_db, norm_id)

  def load_framework_scar_context(
      self,
      workspace_dir: str,
      scar_id: str,
      *,
      home_dir: Optional[str] = None,
  ) -> Dict[str, Any]:
    """Loads existing bundled ``SCAR-FW-*`` metadata from Makeflow JSON source files.

    Args:
      workspace_dir: Verified Makeflow repository root directory.
      scar_id: Canonical ``SCAR-FW-*`` identifier.
      home_dir: Optional home directory override for path expansion.

    Returns:
      Dictionary containing ``id``, ``title``, ``category``, ``languages``,
      ``reflex``, ``lifecycle``, ``enforced_by``, ``record``, and ``json_path``.

    Raises:
      ValueError: If ``workspace_dir`` is not a Makeflow checkout or the scar
        JSON file is missing or invalid.
    """
    from lib.scars.builder import load_scar_json_files

    norm_id = _validate_authoring_scar_id(scar_id)
    if not _is_makeflow_checkout_workspace(workspace_dir, home_dir=home_dir):
      raise ValueError(
          "Bundled framework scar authoring requires a verified Makeflow repository checkout."
      )
    ws_abs = safe_abspath(
        expand_user_path(workspace_dir.strip(), home_dir=home_dir)
    )
    scars_dir = os.path.join(ws_abs, "skills", "makeflow", "data", "scars")
    loaded, errs = load_scar_json_files(scars_dir)
    if errs:
      raise ValueError("; ".join(errs))
    for rel_path, rec in loaded:
      if str(rec.get("id") or "").strip().upper() == norm_id:
        return {
            "id": str(rec.get("id") or "").strip().upper(),
            "title": str(rec.get("title") or "").strip(),
            "category": str(rec.get("category") or "").strip().upper(),
            "languages": tuple(
                str(x).strip().lower()
                for x in (rec.get("languages") or ())
                if str(x).strip()
            ),
            "reflex": str(rec.get("reflex") or "").strip(),
            "lifecycle": str(rec.get("lifecycle") or "active").strip().lower(),
            "enforced_by": rec.get("enforced_by"),
            "record": dict(rec),
            "rel_path": rel_path,
            "json_path": os.path.abspath(os.path.join(scars_dir, rel_path)),
            "scars_dir": scars_dir,
            "upstream_dir": os.path.join(
                ws_abs, "skills", "makeflow", "data", "scars_upstream"
            ),
            "db_path": os.path.join(
                ws_abs, "skills", "makeflow", "data", "scars_registry.db"
            ),
        }
    raise ValueError(
        f"Framework scar '{norm_id}' not found under '{scars_dir}'."
    )

  def load_pack_scar_context(self, pack_dir: str, scar_id: str) -> Dict[str, Any]:
    """Loads existing scar metadata from ``<pack_dir>/scars/*.json`` read-only.

    Args:
      pack_dir: Path to the Scar Pack root directory.
      scar_id: Canonical pack scar identifier.

    Returns:
      Dictionary containing ``id``, ``title``, ``category``, ``languages``,
      ``reflex``, ``lifecycle``, and ``enforced_by``.

    Raises:
      ValueError: If ``scar_id`` is invalid or not found under ``<pack_dir>/scars/``.
    """
    from lib.scars.builder import load_scar_json_files

    norm_id = _validate_authoring_scar_id(scar_id)
    abs_pack = os.path.abspath(os.path.expanduser(str(pack_dir or "").strip()))
    scars_dir = os.path.join(abs_pack, "scars")
    if not os.path.isdir(scars_dir):
      raise ValueError(f"Pack scars directory not found: '{scars_dir}'.")
    loaded, errs = load_scar_json_files(scars_dir, pack_mode=True)
    if errs:
      raise ValueError("; ".join(errs))
    for _, rec in loaded:
      if str(rec.get("id") or "").strip().upper() == norm_id:
        return {
            "id": str(rec.get("id") or "").strip().upper(),
            "title": str(rec.get("title") or "").strip(),
            "category": str(rec.get("category") or "").strip().upper(),
            "languages": tuple(
                str(x).strip().lower()
                for x in (rec.get("languages") or ())
                if str(x).strip()
            ),
            "reflex": str(rec.get("reflex") or "").strip(),
            "lifecycle": str(rec.get("lifecycle") or "active").strip().lower(),
            "enforced_by": rec.get("enforced_by"),
        }
    raise ValueError(f"Scar '{norm_id}' not found in pack directory '{abs_pack}'.")

  def author_and_automate(
      self,
      *,
      db_path: str,
      scar_id: str,
      scar_tier: str,
      rule_tier: str,
      language: str,
      pattern: Optional[str] = None,
      pattern_either: Optional[Sequence[str]] = None,
      pattern_regex: Optional[str] = None,
      rule_yaml: Optional[str] = None,
      message: str = "",
      severity: str = "ERROR",
      lifecycle: str = LIFECYCLE_AUTOMATED,
      workspace_dir: Optional[str] = None,
      custom_rule_dir: Optional[str] = None,
      register_config_scope: Optional[str] = None,
      require_mit_license: bool = True,
      require_semgrep: bool = False,
      agent: Optional[str] = None,
      home_dir: Optional[str] = None,
      semgrep_path: Optional[str] = None,
      framework: Optional[str] = None,
      pack_dir: Optional[str] = None,
  ) -> SemgrepRuleAuthoringResult:
    """Validates, writes, optionally registers, and links a Semgrep rule to a SQLite scar.

    Validates candidate YAML syntax, metadata, MIT licensing (by default), and
    offline ``semgrep scan`` compilation inside an ephemeral temporary directory
    before touching the destination rule file or SQLite database. Fails closed
    with ``ValueError`` if any check fails.

    Args:
      db_path: Target SQLite scar database file path.
      scar_id: Existing scar identifier to automate.
      scar_tier: SQLite scar storage tier (``project``, ``user``, or ``custom``).
      rule_tier: Semgrep rule storage tier (``project``, ``user``, or ``custom``).
      language: Target language directory name or alias.
      pattern: Optional Semgrep ``pattern`` expression when scaffolding YAML.
      pattern_either: Optional sequence of ``pattern-either`` expressions.
      pattern_regex: Optional ``pattern-regex`` expression.
      rule_yaml: Optional complete custom Semgrep rule YAML text overriding
        scaffolding.
      message: Optional custom rule violation message (defaults to scar reflex
        or title).
      severity: Rule severity (``ERROR``, ``WARNING``, or ``INFO``).
      lifecycle: Target enforced lifecycle (``automated`` or ``hybrid``).
      workspace_dir: Optional project root directory.
      custom_rule_dir: Custom rules root directory when ``rule_tier == "custom"``.
      register_config_scope: Optional config scope (``project-local``,
        ``user-global``, or ``both``) to persist ``custom_rule_dir`` into
        ``semgrep.extraRuleDirs``.
      require_mit_license: When True (default), requires ``metadata.license == "MIT"``.
      require_semgrep: When True, fails closed if ``semgrep`` is not installed.
      agent: Optional active agent override.
      home_dir: Optional home directory override for hermetic testing.
      semgrep_path: Optional explicit ``semgrep`` executable path override.
      framework: Optional canonical framework slug for ``SCAR-FW-*`` rules.
      pack_dir: Optional Scar Pack root directory for ``--pack`` workflows.

    Returns:
      Frozen ``SemgrepRuleAuthoringResult`` summarizing paths, validation
      statuses, config updates, and updated SQLite lifecycle.

    Raises:
      ValueError: If validation fails, the scar does not exist, or Semgrep
        compilation fails.
    """
    norm_lifecycle = normalize_lifecycle(lifecycle)
    if norm_lifecycle not in ENFORCED_SCAR_LIFECYCLES:
      valid = ", ".join(ENFORCED_SCAR_LIFECYCLES)
      raise ValueError(
          f"Invalid target lifecycle '{lifecycle}'. Expected one of: {valid}."
      )

    is_pack_workflow = bool(pack_dir and str(pack_dir).strip()) or (
        str(rule_tier or "").strip().lower() == "pack"
    )
    is_bundled_framework_workflow = (
        not is_pack_workflow
        and str(rule_tier or "").strip().lower() == "framework"
    )
    abs_db = ""
    fw_json_path: Optional[str] = None
    if is_pack_workflow:
      if not pack_dir or not str(pack_dir).strip():
        raise ValueError("pack_dir is required for pack Semgrep rule authoring.")
      scar_row = self.load_pack_scar_context(pack_dir, scar_id)
      target = resolve_semgrep_rule_target(
          scar_row["id"],
          language,
          rule_tier="pack",
          workspace_dir=workspace_dir,
          home_dir=home_dir,
          pack_dir=pack_dir,
      )
    elif is_bundled_framework_workflow:
      if not workspace_dir or not str(workspace_dir).strip():
        raise ValueError(
            "workspace_dir is required when rule_tier is 'framework'."
        )
      scar_row = self.load_framework_scar_context(
          workspace_dir, scar_id, home_dir=home_dir
      )
      fw_json_path = scar_row["json_path"]
      abs_db = scar_row["db_path"]
      target = resolve_semgrep_rule_target(
          scar_row["id"],
          language,
          rule_tier="framework",
          workspace_dir=workspace_dir,
          home_dir=home_dir,
          framework=framework,
      )
    else:
      abs_db = os.path.abspath(os.path.expanduser(str(db_path or "").strip()))
      scar_row = self.load_scar_context(abs_db, scar_id)
      target = resolve_semgrep_rule_target(
          scar_row["id"],
          language,
          rule_tier=rule_tier,
          workspace_dir=workspace_dir,
          custom_rule_dir=custom_rule_dir,
          agent=agent,
          home_dir=home_dir,
          framework=framework,
      )
    if register_config_scope:
      if target.rule_tier != "custom":
        raise ValueError(
            "--register-config-scope is only valid when --rule-tier is 'custom'. "
            "Project (.workflow/rules/) and user (<agent_plugin_data>/rules/) tiers "
            "are auto-discovered without config edits."
        )
      clean_reg_scope = str(register_config_scope).strip().lower()
      if clean_reg_scope not in ("project-local", "user-global", "both"):
        raise ValueError(
            f"Unsupported config scope '{register_config_scope}'. "
            "Expected user-global, project-local, or both."
        )
      if clean_reg_scope in ("project-local", "both") and not (
          workspace_dir and isinstance(workspace_dir, str) and workspace_dir.strip()
      ):
        raise ValueError(
            "workspace_dir is required when register_config_scope is 'project-local' or 'both'."
        )

    if rule_yaml is not None and str(rule_yaml).strip():
      candidate_yaml = str(rule_yaml)
      if not candidate_yaml.endswith("\n"):
        candidate_yaml += "\n"
    else:
      eff_message = (
          str(message or "").strip()
          or scar_row["reflex"]
          or scar_row["title"]
          or f"Enforce {target.scar_id}."
      )
      candidate_yaml = scaffold_semgrep_rule_yaml(
          target.scar_id,
          language=target.language,
          message=eff_message,
          severity=severity,
          pattern=pattern,
          pattern_either=pattern_either,
          pattern_regex=pattern_regex,
          category=scar_row["category"],
      )

    warnings: List[str] = []
    with tempfile.TemporaryDirectory() as tmp_dir:
      tmp_rule_path = os.path.join(
          tmp_dir, target.language, f"{target.scar_id}.yaml"
      )
      os.makedirs(os.path.dirname(tmp_rule_path), exist_ok=True)
      with open(tmp_rule_path, "w", encoding="utf-8") as fh:
        fh.write(candidate_yaml)

      yaml_res = validate_single_semgrep_rule_file(
          tmp_rule_path,
          expected_scar_id=target.scar_id,
          expected_language=target.language,
          require_mit_license=require_mit_license,
          allow_tier_scar_ids=True,
      )
      if yaml_res.skipped:
        _validate_zero_dep_semgrep_yaml(
            candidate_yaml,
            require_mit_license=require_mit_license,
        )
        yaml_status = "SKIPPED_MISSING_YAML_PARSER"
        warnings.append(yaml_res.skipped_reason)
      elif not yaml_res.ok:
        raise ValueError(
            "Semgrep rule validation failed: " + "; ".join(yaml_res.errors)
        )
      else:
        yaml_status = "PASSED"

      semgrep_status, semgrep_errors = validate_rules_with_semgrep(
          tmp_rule_path,
          repo_root=workspace_dir,
          semgrep_path=semgrep_path,
          env=self.env,
      )
      if semgrep_status == "ERROR":
        raise ValueError(
            "Offline Semgrep rule compilation failed: "
            + "; ".join(semgrep_errors)
        )
      if semgrep_status == "SKIPPED_MISSING_SEMGREP":
        if require_semgrep:
          raise ValueError(
              "semgrep is required (--require-semgrep) to validate authored rules "
              "offline, but semgrep was not found on PATH or in .venv/bin/semgrep."
          )
        warnings.append(
            "semgrep is not installed; skipped offline compilation. "
            "workflow_query_scars keeps semgrep: automated scars active as prose "
            "until semgrep is installed."
        )

    config_targets: List[str] = []
    if register_config_scope:
      clean_reg = str(register_config_scope).strip().lower()
      if clean_reg in ("user-global", "both"):
        profile = AgentPathRegistry(home_dir=home_dir).get_profile(agent)
        config_targets.append(
            os.path.abspath(
                expand_user_path(profile.global_config_path, home_dir=home_dir)
            )
        )
      if clean_reg in ("project-local", "both"):
        assert workspace_dir is not None
        ws_abs_cfg = safe_abspath(
            expand_user_path(workspace_dir.strip(), home_dir=home_dir)
        )
        config_targets.append(os.path.join(ws_abs_cfg, ".workflow", "config.json"))

    snapshots: List[Tuple[str, Optional[bytes]]] = []
    tracked_paths = [target.rule_path] + config_targets
    if fw_json_path:
      tracked_paths.append(fw_json_path)
    for tracked_path in tracked_paths:
      if os.path.isfile(tracked_path):
        with open(tracked_path, "rb") as orig_fh:
          snapshots.append((tracked_path, orig_fh.read()))
      else:
        snapshots.append((tracked_path, None))

    registered_files: Tuple[str, ...] = ()
    try:
      atomic_write_text(
          target.rule_path,
          candidate_yaml,
          prefix=".tmp_semgrep_rule_",
          suffix=".yaml",
      )

      if register_config_scope:
        saved_cfg = save_semgrep_rule_dirs(
            [target.rules_root],
            scope=register_config_scope,
            workspace_dir=workspace_dir,
            agent=agent,
            home_dir=home_dir,
        )
        registered_files = tuple(saved_cfg.get("updatedFiles") or ())

      if is_pack_workflow:
        from lib.packs.management import automate_pack_scar

        assert pack_dir is not None
        pack_res = automate_pack_scar(
            pack_dir,
            target.scar_id,
            target.enforced_by,
            lifecycle=norm_lifecycle,
        )
        updated = {
            "id": pack_res["id"],
            "db_path": pack_res["dbPath"],
            "enforced_by": pack_res["enforcedBy"],
            "lifecycle": pack_res["lifecycle"],
        }
      elif is_bundled_framework_workflow:
        from lib.scars.builder import (
            build_scars_db,
            format_canonical_scar_json,
            validate_scar_json_record,
            write_makeflow_scar_json,
        )

        updated_rec = dict(scar_row["record"])
        updated_rec["lifecycle"] = norm_lifecycle
        updated_rec["enforced_by"] = target.enforced_by
        updated_rec["vetted"] = 1
        canonical_fw = format_canonical_scar_json(updated_rec)
        fw_val_errs = validate_scar_json_record(
            canonical_fw, file_path=scar_row["rel_path"]
        )
        if fw_val_errs:
          raise ValueError("; ".join(fw_val_errs))
        write_makeflow_scar_json(scar_row["scars_dir"], canonical_fw)
        upstream_arg = (
            scar_row["upstream_dir"]
            if os.path.isdir(scar_row["upstream_dir"])
            else None
        )
        build_res = build_scars_db(
            scar_row["db_path"],
            scar_row["scars_dir"],
            upstream_dir=upstream_arg,
            allow_empty_upstream=True,
        )
        updated = {
            "id": canonical_fw["id"],
            "db_path": build_res.db_path,
            "enforced_by": target.enforced_by,
            "lifecycle": norm_lifecycle,
        }
      else:
        updated = automate_scar_in_db(
            abs_db,
            target.scar_id,
            target.enforced_by,
            lifecycle=norm_lifecycle,
        )
    except Exception:
      for tracked_path, prev_bytes in reversed(snapshots):
        try:
          if prev_bytes is None:
            if os.path.isfile(tracked_path):
              os.unlink(tracked_path)
          else:
            parent_dir = os.path.dirname(os.path.abspath(tracked_path))
            os.makedirs(parent_dir, exist_ok=True)
            fd, tmp_rb = tempfile.mkstemp(
                dir=parent_dir, prefix=".tmp_rollback_", suffix=".tmp"
            )
            try:
              with os.fdopen(fd, "wb") as rb_fh:
                rb_fh.write(prev_bytes)
              os.replace(tmp_rb, tracked_path)
            except Exception:
              if os.path.exists(tmp_rb):
                os.unlink(tmp_rb)
              raise
        except OSError:
          pass
      raise

    return SemgrepRuleAuthoringResult(
        scar_id=updated["id"],
        db_path=updated["db_path"],
        scar_tier=str(scar_tier).strip().lower(),
        rule_tier=target.rule_tier,
        language=target.language,
        rule_path=target.rule_path,
        enforced_by=updated["enforced_by"],
        lifecycle=updated["lifecycle"],
        yaml_validation=yaml_status,
        semgrep_validation=semgrep_status,
        registered_config_files=registered_files,
        warnings=tuple(warnings),
    )


def prepare_upstream_semgrep_rule(
    contribution: SemgrepRuleContribution,
) -> Dict[str, str]:
  """Validates an MIT-licensed Semgrep rule and strips private scar IDs for upstreaming.

  Enforces strict ``metadata.license == "MIT"`` verification (failing closed on
  missing, non-MIT, or syntactically invalid rules), rewrites tier-scoped and
  4-digit assigned scar IDs to ``SCAR-TBD``, and returns normalized text ready
  for ``PrivacySanitizer`` scrubbing inside ``UpstreamIssuePublisher``.

  Args:
    contribution: Frozen ``SemgrepRuleContribution`` containing raw YAML text
      and optional synthetic positive and negative code examples.

  Returns:
    Dictionary with ``ruleYaml``, ``language``, ``positiveExample``,
    ``negativeExample``, and ``license`` (always ``"MIT"``).

  Raises:
    ValueError: If the YAML is empty, syntactically invalid, lacks required
      Semgrep fields, or does not declare ``metadata.license: MIT``.
  """
  if not isinstance(contribution, SemgrepRuleContribution):
    raise ValueError(
        "rule_contribution must be a SemgrepRuleContribution instance."
    )
  raw_yaml = str(contribution.rule_yaml or "").strip()
  if not raw_yaml:
    raise ValueError("Attached Semgrep rule YAML must be non-empty.")

  inferred_lang = ""
  with tempfile.TemporaryDirectory() as tmp_dir:
    tmp_rule_path = os.path.join(tmp_dir, "contribution.yaml")
    with open(tmp_rule_path, "w", encoding="utf-8") as fh:
      fh.write(raw_yaml + "\n")
    val_res = validate_single_semgrep_rule_file(
        tmp_rule_path,
        require_mit_license=True,
        allow_tier_scar_ids=True,
    )
    if val_res.skipped:
      _validate_zero_dep_semgrep_yaml(raw_yaml, require_mit_license=True)
    elif not val_res.ok:
      raise ValueError(
          "Attached Semgrep rule validation failed: "
          + "; ".join(val_res.errors)
      )
    elif val_res.rules and val_res.rules[0].languages:
      inferred_lang = val_res.rules[0].languages[0]

  rewritten_yaml = _UPSTREAM_REPLACEABLE_SCAR_ID_RE.sub("SCAR-TBD", raw_yaml)
  clean_lang = str(contribution.language or "").strip().lower() or inferred_lang
  clean_lang = re.sub(r"[^a-z0-9_+#-]", "", clean_lang)
  clean_pos = _UPSTREAM_REPLACEABLE_SCAR_ID_RE.sub(
      "SCAR-TBD", str(contribution.positive_example or "").strip("\r\n")
  )
  clean_neg = _UPSTREAM_REPLACEABLE_SCAR_ID_RE.sub(
      "SCAR-TBD", str(contribution.negative_example or "").strip("\r\n")
  )

  return {
      "ruleYaml": rewritten_yaml,
      "language": clean_lang,
      "positiveExample": clean_pos,
      "negativeExample": clean_neg,
      "license": "MIT",
  }
