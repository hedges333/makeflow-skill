"""Canonical Makeflow Semgrep rule discovery, YAML loading, and validation (GH-525, GH-883).

Validates Makeflow-owned MIT-licensed Semgrep rules stored under
``skills/makeflow/data/rules/<lang>/<SCAR-ID>.yaml`` and
``skills/makeflow/data/rules/frameworks/<fw>/<SCAR-FW-...>.yaml``. Reads YAML
rule metadata via ``ruamel.yaml`` (already installed by ``semgrep`` inside
``make setup-venv``) with ``PyYAML`` as a secondary library fallback, and skips
gracefully when neither YAML library is installed so end-user ``make install``
works without ``make setup-venv``.
"""

from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
from typing import Any, Dict, Iterable, List, Mapping, Optional, Set, Tuple

from lib.config.defaults import PLUGIN_ROOT
from lib.python_files import SKIP_SCAN_DIRS
from lib.reference_manuals import FRAMEWORK_PARENT_LANGUAGES
from lib.scars.ontology import VALID_SCAR_FRAMEWORKS, VALID_SCAR_LANGUAGES

DEFAULT_RULES_DIR = os.path.join(
    PLUGIN_ROOT, "skills", "makeflow", "data", "rules"
)
FRAMEWORKS_RULES_SUBDIR = "frameworks"
_DEFAULT_SCARS_DIR = os.path.join(
    PLUGIN_ROOT, "skills", "makeflow", "data", "scars"
)
_DEFAULT_UPSTREAM_SCARS_DIR = os.path.join(
    PLUGIN_ROOT, "skills", "makeflow", "data", "scars_upstream"
)

VALID_SEMGREP_SEVERITIES: Tuple[str, ...] = ("ERROR", "WARNING", "INFO")
SEMGREP_PATTERN_KEYS = frozenset({
    "pattern",
    "patterns",
    "pattern-either",
    "pattern-regex",
    "pattern-sinks",
    "r2c-internal-project-depends-on",
})

SEMGREP_LANGUAGE_ALIASES: Dict[str, Tuple[str, ...]] = {
    "bash": ("bash", "sh"),
    "c": ("c",),
    "clojure": ("clojure",),
    "cpp": ("cpp", "c++"),
    "csharp": ("csharp", "c#"),
    "dart": ("dart",),
    "elixir": ("elixir",),
    "generic": ("generic", "regex"),
    "go": ("go", "golang"),
    "java": ("java",),
    "javascript": ("javascript", "js"),
    "julia": ("julia",),
    "kotlin": ("kotlin", "kt"),
    "lua": ("lua",),
    "ocaml": ("ocaml",),
    "php": ("php",),
    "python": ("python", "py"),
    "r": ("r",),
    "ruby": ("ruby", "rb"),
    "rust": ("rust",),
    "scala": ("scala",),
    "sql": ("sql",),
    "swift": ("swift",),
    "typescript": ("typescript", "ts"),
    "universal": ("generic", "regex"),
}

GENERIC_SEMGREP_LANGUAGES = frozenset({"generic", "regex", "none"})

EXTERNAL_NON_RULE_DIRS = frozenset({"mappings", ".github", "stats"}) | SKIP_SCAN_DIRS
PACK_NON_RULE_DIRS = EXTERNAL_NON_RULE_DIRS | frozenset({"tests", "test", "fixtures"})

_INLINE_LANGS_RE = re.compile(r"(?m)^\s*languages\s*:\s*\[([^\]]*)\]")
_BLOCK_LANG_ITEM_RE = re.compile(r"^\s*-\s*['\"]?([A-Za-z0-9_+#-]+)['\"]?\s*(?:#.*)?$")

EXTERNAL_LANGUAGE_DIR_ALIASES: Dict[str, str] = {
    "bash": "bash",
    "sh": "bash",
    "shell": "bash",
    "c": "c",
    "clojure": "clojure",
    "cpp": "cpp",
    "c++": "cpp",
    "csharp": "csharp",
    "c#": "csharp",
    "dart": "dart",
    "dockerfile": "dockerfile",
    "docker": "dockerfile",
    "elixir": "elixir",
    "generic": "generic",
    "go": "go",
    "golang": "go",
    "hcl": "hcl",
    "html": "html",
    "java": "java",
    "javascript": "javascript",
    "js": "javascript",
    "json": "json",
    "julia": "julia",
    "kotlin": "kotlin",
    "kt": "kotlin",
    "lua": "lua",
    "ocaml": "ocaml",
    "php": "php",
    "python": "python",
    "py": "python",
    "r": "r",
    "regex": "generic",
    "ruby": "ruby",
    "rb": "ruby",
    "rust": "rust",
    "scala": "scala",
    "solidity": "solidity",
    "sql": "sql",
    "swift": "swift",
    "terraform": "terraform",
    "tf": "terraform",
    "toml": "toml",
    "typescript": "typescript",
    "ts": "typescript",
    "universal": "generic",
    "xml": "xml",
    "yaml": "yaml",
    "yml": "yaml",
}

_CANONICAL_SCAR_ID_RE = re.compile(
    r"\ASCAR-(?:LANG-[A-Z0-9]+-)?[A-Z0-9]+-\d{4}\Z"
)
_CANONICAL_FRAMEWORK_SCAR_ID_RE = re.compile(
    r"\ASCAR-FW-([A-Z0-9]+)-[A-Z0-9]+-\d{4}\Z"
)
_CANONICAL_ANY_SCAR_ID_RE = re.compile(
    r"\ASCAR-(?:(?:LANG|FW)-[A-Z0-9]+-)?[A-Z0-9]+-\d{4}\Z"
)
_USER_OR_CANONICAL_SCAR_ID_RE = re.compile(
    r"\ASCAR-(?:[A-Z0-9]+-)+\d+\Z"
)


class YamlParseError(ValueError):
  """Raised when a Semgrep rule YAML document contains syntax errors."""


class YamlParserUnavailableError(RuntimeError):
  """Raised when neither ``ruamel.yaml`` nor ``PyYAML`` is installed."""


@dataclass(frozen=True)
class SemgrepRuleSummary:
  """Immutable summary of one validated Makeflow Semgrep rule entry.

  Attributes:
    rule_id: Semgrep rule ``id`` string.
    scar_id: Canonical Makeflow synthetic scar ID from ``metadata.scar_id``.
    language_dir: Primary rule directory under ``skills/makeflow/data/rules``
      (for example ``"python"`` or ``"frameworks/react"``).
    languages: Tuple of Semgrep language tokens declared on the rule.
    severity: Rule severity (``ERROR``, ``WARNING``, or ``INFO``).
    license: SPDX license string from ``metadata.license`` (must be ``MIT``).
    rel_path: Repository-relative POSIX path to the YAML rule file.
    framework: Canonical lowercase framework key when stored under
      ``frameworks/<fw>/``, or empty string for language rules.
  """

  rule_id: str
  scar_id: str
  language_dir: str
  languages: Tuple[str, ...]
  severity: str
  license: str
  rel_path: str
  framework: str = ""


@dataclass(frozen=True)
class SemgrepValidationResult:
  """Immutable result returned by ``validate_semgrep_rules``.

  Attributes:
    rules_dir: Absolute path to the validated rules directory.
    rules: Tuple of validated ``SemgrepRuleSummary`` entries.
    errors: Tuple of actionable validation error strings (empty when valid).
    skipped_reason: Non-empty explanation when validation skipped because no
      YAML parser library is installed.
    parser_backend: Active YAML parser backend (``"ruamel.yaml"`` or
      ``"pyyaml"``), or empty string when skipped.
  """

  rules_dir: str
  rules: Tuple[SemgrepRuleSummary, ...] = ()
  errors: Tuple[str, ...] = ()
  skipped_reason: str = ""
  parser_backend: str = ""

  @property
  def ok(self) -> bool:
    """Returns True when zero validation errors occurred.

    Returns:
      True when ``errors`` is empty, else False.
    """
    return len(self.errors) == 0

  @property
  def skipped(self) -> bool:
    """Returns True when validation skipped due to missing YAML parser library.

    Returns:
      True when ``skipped_reason`` is non-empty, else False.
    """
    return bool(self.skipped_reason)


def detect_yaml_parser() -> Optional[str]:
  """Detects the highest-precedence installed YAML library.

  Prefers ``ruamel.yaml`` (the YAML 1.2 parser installed with ``semgrep``) and
  falls back to ``PyYAML`` when present.

  Returns:
    ``"ruamel.yaml"``, ``"pyyaml"``, or ``None`` when neither library is
    available in the active Python environment.
  """
  try:
    from ruamel.yaml import YAML  # type: ignore  # noqa: F401

    return "ruamel.yaml"
  except ImportError:
    pass
  try:
    import yaml  # type: ignore  # noqa: F401

    return "pyyaml"
  except ImportError:
    return None


def load_yaml_document(text: str) -> Dict[str, Any]:
  """Parses a Semgrep rule YAML document into a dictionary.

  Prefers ``ruamel.yaml`` (``YAML(typ="safe")``) for YAML 1.2 parity with
  ``semgrep`` itself, falling back to ``PyYAML`` (``yaml.safe_load``) when
  ``ruamel.yaml`` is unavailable.

  Args:
    text: Raw UTF-8 YAML source text.

  Returns:
    Top-level YAML mapping dictionary.

  Raises:
    YamlParserUnavailableError: When neither ``ruamel.yaml`` nor ``PyYAML`` is
      installed in the active Python interpreter.
    YamlParseError: When the YAML text is syntactically invalid or does not
      decode to a mapping object.
  """
  parsed: Any = None
  loaded = False

  try:
    from ruamel.yaml import YAML  # type: ignore
    from ruamel.yaml.error import YAMLError as RuamelYAMLError  # type: ignore

    loaded = True
    try:
      loader = YAML(typ="safe")
      parsed = loader.load(text)
    except RuamelYAMLError as exc:
      raise YamlParseError(f"YAML syntax error: {exc}") from exc
  except ImportError:
    loaded = False

  if not loaded:
    try:
      import yaml  # type: ignore

      loaded = True
      try:
        parsed = yaml.safe_load(text)
      except yaml.YAMLError as exc:
        raise YamlParseError(f"YAML syntax error: {exc}") from exc
    except ImportError:
      loaded = False

  if not loaded:
    raise YamlParserUnavailableError(
        "No YAML parser library (ruamel.yaml or PyYAML) is installed. "
        "Run 'make setup-venv' to install ruff and semgrep (which includes ruamel.yaml)."
    )

  if not isinstance(parsed, dict):
    raise YamlParseError(
        f"Expected top-level YAML mapping, got {type(parsed).__name__}."
    )
  return parsed


def discover_semgrep_rule_files(
    rules_dir: str = DEFAULT_RULES_DIR,
    *,
    exclude_dirs: Optional[Iterable[str]] = None,
) -> List[str]:
  """Returns sorted absolute paths to all ``*.yaml`` / ``*.yml`` rule files.

  Args:
    rules_dir: Root directory containing Semgrep YAML rule files.
    exclude_dirs: Optional iterable of directory names to prune recursively
      during discovery (for example ``PACK_NON_RULE_DIRS``).

  Returns:
    Sorted list of absolute rule file paths (empty when directory is absent).
  """
  if not rules_dir or not os.path.isdir(rules_dir):
    return []
  excluded_lower = (
      {str(d).strip().lower() for d in exclude_dirs if str(d).strip()}
      if exclude_dirs is not None
      else set()
  )
  found: List[str] = []
  for current_root, dirs, files in os.walk(rules_dir, followlinks=False):
    if excluded_lower:
      dirs[:] = sorted(
          d for d in dirs if d.lower() not in excluded_lower
      )
    else:
      dirs.sort()
    files.sort()
    for fname in files:
      if fname.endswith((".yaml", ".yml")):
        found.append(os.path.abspath(os.path.join(current_root, fname)))
  return sorted(found)


def _extract_languages_zero_dep(raw_text: str) -> Optional[Tuple[str, ...]]:
  """Zero-dependency Semgrep rule language extractor used when YAML libs are absent."""
  if not re.search(r"(?m)^rules\s*:", raw_text):
    return None
  if not re.search(r"(?m)^\s*-?\s*id\s*:\s*\S+", raw_text):
    return None
  if not re.search(r"(?m)^\s*languages\s*:", raw_text):
    return None

  langs: Set[str] = set()
  for match in _INLINE_LANGS_RE.finditer(raw_text):
    for tok in match.group(1).split(","):
      cleaned = tok.strip().strip("'\"").lower()
      if cleaned:
        langs.add(cleaned)

  in_langs_block = False
  for line in raw_text.splitlines():
    if re.match(r"^\s*languages\s*:\s*(?:#.*)?$", line):
      in_langs_block = True
      continue
    if in_langs_block:
      stripped = line.strip()
      if not stripped or stripped.startswith("#"):
        continue
      item_match = _BLOCK_LANG_ITEM_RE.match(line)
      if item_match:
        tok = item_match.group(1).strip().lower()
        if tok:
          langs.add(tok)
      else:
        in_langs_block = False

  if not langs:
    return None
  return tuple(sorted(langs))


def extract_rule_file_languages(file_path: str) -> Optional[Tuple[str, ...]]:
  """Extracts declared Semgrep language tokens from a candidate YAML rule file.

  Distinguishes genuine Semgrep rule files (top-level ``rules:`` list of rule
  mappings declaring ``id`` and non-empty ``languages``) from non-rule YAML
  files such as CI workflows, GitLab ``mappings/`` files, or test fixtures.
  Uses ``ruamel.yaml`` or ``PyYAML`` when installed and falls back to a
  zero-dependency full-file text parser when neither YAML library is available.

  Args:
    file_path: Filesystem path to a candidate ``*.yaml`` or ``*.yml`` file.

  Returns:
    Sorted deduplicated tuple of lowercase Semgrep language tokens declared in
    the file, or ``None`` if the file is not a valid Semgrep rule document.
  """
  if not file_path or not os.path.isfile(file_path):
    return None
  try:
    with open(file_path, "r", encoding="utf-8") as handle:
      raw_text = handle.read()
  except (OSError, UnicodeDecodeError):
    return None

  if detect_yaml_parser() is None:
    return _extract_languages_zero_dep(raw_text)

  try:
    doc = load_yaml_document(raw_text)
  except YamlParserUnavailableError:
    return _extract_languages_zero_dep(raw_text)
  except YamlParseError:
    return None

  raw_rules = doc.get("rules")
  if not isinstance(raw_rules, list) or not raw_rules:
    return None

  langs: Set[str] = set()
  has_valid_rule = False
  for entry in raw_rules:
    if not isinstance(entry, dict):
      continue
    rule_id = str(entry.get("id") or "").strip()
    raw_langs = entry.get("languages")
    if not rule_id or not isinstance(raw_langs, list) or not raw_langs:
      continue
    entry_langs = [
        str(tok or "").strip().lower()
        for tok in raw_langs
        if str(tok or "").strip()
    ]
    if entry_langs:
      has_valid_rule = True
      langs.update(entry_langs)

  if not has_valid_rule:
    return None
  return tuple(sorted(langs))


def _load_known_scars_from_json(repo_root: str) -> Dict[str, Dict[str, Any]]:
  """Loads bundled Makeflow and upstream scar metadata from JSON trees."""
  scars: Dict[str, Dict[str, Any]] = {}
  for rel_dir in (
      os.path.join("skills", "makeflow", "data", "scars"),
      os.path.join("skills", "makeflow", "data", "scars_upstream"),
  ):
    abs_dir = os.path.join(repo_root, rel_dir)
    if not os.path.isdir(abs_dir):
      continue
    for current_root, dirs, files in os.walk(abs_dir, followlinks=False):
      dirs.sort()
      files.sort()
      for fname in files:
        if not fname.endswith(".json") or fname.startswith("_"):
          continue
        fpath = os.path.join(current_root, fname)
        try:
          with open(fpath, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        except (OSError, ValueError):
          continue
        if isinstance(data, dict) and isinstance(data.get("id"), str):
          scar_id = data["id"].strip()
          if scar_id:
            scars[scar_id] = data
  return scars


def allowed_semgrep_languages_for_framework(framework: str) -> Tuple[str, ...]:
  """Returns allowed Semgrep language tokens for a canonical Layer 2 framework.

  Expands each parent language in ``FRAMEWORK_PARENT_LANGUAGES[framework]``
  using ``SEMGREP_LANGUAGE_ALIASES`` so framework rules can declare only
  Semgrep parsers matching their parent languages.

  Args:
    framework: Canonical lowercase framework key from ``VALID_SCAR_FRAMEWORKS``.

  Returns:
    Sorted deduplicated tuple of allowed lowercase Semgrep language tokens.

  Raises:
    ValueError: When ``framework`` is not registered in both
      ``VALID_SCAR_FRAMEWORKS`` and ``FRAMEWORK_PARENT_LANGUAGES``.
  """
  norm_fw = str(framework or "").strip().lower()
  if norm_fw not in VALID_SCAR_FRAMEWORKS or norm_fw not in FRAMEWORK_PARENT_LANGUAGES:
    raise ValueError(f"Unsupported framework '{norm_fw}'.")
  allowed: Set[str] = set()
  for parent_lang in FRAMEWORK_PARENT_LANGUAGES[norm_fw]:
    norm_parent = str(parent_lang).strip().lower()
    if not norm_parent:
      continue
    allowed.add(norm_parent)
    allowed.update(SEMGREP_LANGUAGE_ALIASES.get(norm_parent, (norm_parent,)))
  return tuple(sorted(allowed))


def _validate_rule_entry(
    rule: Any,
    *,
    loc: str,
    rel_path: str,
    lang_dir: str,
    seen_rule_ids: Dict[str, str],
    file_label: str,
    expected_scar_id: Optional[str],
    allowed_semgrep_langs: Optional[Tuple[str, ...]],
    lang_mismatch_label: str,
    require_mit_license: bool,
    mit_license_context: str,
    id_pattern: Optional[re.Pattern] = None,
    uppercase_meta_scar_id: bool = False,
    require_metadata: bool = True,
    framework: str = "",
    require_all_languages_allowed: bool = False,
) -> Tuple[Optional[SemgrepRuleSummary], List[str]]:
  """Validates one Semgrep rule mapping entry shared by directory and single-file checks."""
  errors: List[str] = []
  if not isinstance(rule, dict):
    return None, [f"{loc} must be a mapping object."]

  rule_id = str(rule.get("id") or "").strip()
  if not rule_id:
    errors.append(f"{loc} missing required non-empty 'id'.")
  else:
    if rule_id in seen_rule_ids:
      prev = seen_rule_ids[rule_id]
      dup_detail = f" (already defined in '{prev}')" if prev != file_label else ""
      errors.append(f"{loc} duplicate rule id '{rule_id}'{dup_detail}.")
    else:
      seen_rule_ids[rule_id] = file_label
    if expected_scar_id is not None and not (
        rule_id == expected_scar_id
        or rule_id.startswith(f"{expected_scar_id}.")
        or rule_id.startswith(f"{expected_scar_id}-")
    ):
      errors.append(
          f"{loc} rule id mismatch: expected '{expected_scar_id}' "
          f"(or '{expected_scar_id}.<slug>'), got '{rule_id}'."
      )

  raw_langs = rule.get("languages")
  norm_langs: List[str] = []
  if not isinstance(raw_langs, list) or not raw_langs:
    errors.append(f"{loc} missing required non-empty 'languages' list.")
  else:
    for item in raw_langs:
      tok = str(item or "").strip().lower()
      if not tok:
        errors.append(f"{loc} contains empty language token.")
      else:
        norm_langs.append(tok)
    if allowed_semgrep_langs is not None and norm_langs:
      if require_all_languages_allowed:
        disallowed = [tok for tok in norm_langs if tok not in allowed_semgrep_langs]
        if disallowed:
          errors.append(
              f"{loc} languages {disallowed!r} are not permitted for {lang_mismatch_label} "
              f"(allowed: {allowed_semgrep_langs!r})."
          )
      elif not any(tok in allowed_semgrep_langs for tok in norm_langs):
        errors.append(
            f"{loc} languages {norm_langs!r} do not match {lang_mismatch_label} "
            f"(expected one of {allowed_semgrep_langs!r})."
        )

  severity = str(rule.get("severity") or "").strip().upper()
  if severity not in VALID_SEMGREP_SEVERITIES:
    errors.append(
        f"{loc} invalid 'severity' {rule.get('severity')!r}; "
        f"expected one of {', '.join(VALID_SEMGREP_SEVERITIES)}."
    )

  message = rule.get("message")
  if not isinstance(message, str) or not message.strip():
    errors.append(f"{loc} missing required non-empty 'message'.")

  if not any(key in rule and rule.get(key) for key in SEMGREP_PATTERN_KEYS):
    errors.append(
        f"{loc} missing Semgrep pattern definition (pattern, patterns, pattern-either, or pattern-regex)."
    )

  metadata = rule.get("metadata")
  if metadata is None and not require_metadata:
    metadata = {}
  if not isinstance(metadata, dict):
    errors.append(f"{loc} missing required 'metadata' mapping.")
    return None, errors

  raw_meta_scar_id = str(metadata.get("scar_id") or "").strip()
  meta_scar_id = (
      raw_meta_scar_id.upper() if uppercase_meta_scar_id else raw_meta_scar_id
  )
  if expected_scar_id is not None:
    if meta_scar_id != expected_scar_id:
      errors.append(
          f"{loc} metadata.scar_id mismatch: expected '{expected_scar_id}', got {meta_scar_id!r}."
      )
  elif id_pattern is not None and (
      not meta_scar_id or not id_pattern.fullmatch(meta_scar_id)
  ):
    errors.append(
        f"{loc} metadata.scar_id '{meta_scar_id}' is not a valid scar ID."
    )

  meta_license = str(metadata.get("license") or "").strip()
  if require_mit_license and meta_license != "MIT":
    errors.append(
        f"{loc} metadata.license must be 'MIT' for {mit_license_context}, "
        f"got {meta_license!r}."
    )

  summary = SemgrepRuleSummary(
      rule_id=rule_id,
      scar_id=meta_scar_id,
      language_dir=lang_dir,
      languages=tuple(norm_langs),
      severity=severity,
      license=meta_license,
      rel_path=rel_path,
      framework=framework,
  )
  return summary, errors


def validate_semgrep_rules(
    *,
    rules_dir: str = DEFAULT_RULES_DIR,
    repo_root: Optional[str] = None,
    known_scars: Optional[Mapping[str, Mapping[str, Any]]] = None,
) -> SemgrepValidationResult:
  """Validates canonical Semgrep rule YAML files, MIT licensing, and scar mapping.

  Checks YAML syntax (via ``ruamel.yaml`` or ``PyYAML``), both
  ``<lang>/<SCAR-ID>.yaml`` and ``frameworks/<fw>/<SCAR-FW-...>.yaml`` layouts,
  required Semgrep rule fields, strict ``MIT`` license attribution in
  ``metadata.license``, duplicate rule IDs, framework parent languages, and
  bidirectional parity with ``semgrep:`` automated or hybrid scars. Excludes
  non-rule fixture directories (``PACK_NON_RULE_DIRS``) and returns a skipped
  result when neither YAML library is installed.

  Args:
    rules_dir: Root directory containing ``<lang>/<SCAR-ID>.yaml`` and
      ``frameworks/<fw>/<SCAR-FW-...>.yaml`` files.
    repo_root: Optional repository root directory used to resolve relative paths
      and load bundled scar JSON files when ``known_scars`` is omitted.
    known_scars: Optional mapping of ``scar_id -> scar_record`` overriding
      automatic JSON tree loading for hermetic unit tests.

  Returns:
    Immutable ``SemgrepValidationResult`` containing validated rule summaries,
    any error diagnostics, or a skip reason when no YAML parser is available.
  """
  abs_rules_dir = os.path.abspath(rules_dir)
  active_repo = os.path.abspath(repo_root) if repo_root else PLUGIN_ROOT
  errors: List[str] = []
  summaries: List[SemgrepRuleSummary] = []

  if not os.path.isdir(abs_rules_dir):
    return SemgrepValidationResult(
        rules_dir=abs_rules_dir,
        errors=(f"Semgrep rules directory not found: '{abs_rules_dir}'.",),
    )

  rule_files = discover_semgrep_rule_files(
      abs_rules_dir, exclude_dirs=PACK_NON_RULE_DIRS
  )
  if not rule_files:
    return SemgrepValidationResult(
        rules_dir=abs_rules_dir,
        errors=(f"No Semgrep *.yaml rule files found in '{abs_rules_dir}'.",),
    )

  parser_backend = detect_yaml_parser()
  if parser_backend is None:
    return SemgrepValidationResult(
        rules_dir=abs_rules_dir,
        skipped_reason=(
            "No YAML parser (ruamel.yaml or PyYAML) is installed. "
            "Run 'make setup-venv' to enable local Semgrep rule validation."
        ),
    )

  scars_map: Mapping[str, Mapping[str, Any]] = (
      known_scars
      if known_scars is not None
      else _load_known_scars_from_json(active_repo)
  )

  seen_rule_ids: Dict[str, str] = {}
  valid_rule_paths: Dict[str, Set[str]] = {}

  for abs_path in rule_files:
    rel_to_rules = os.path.relpath(abs_path, abs_rules_dir).replace(os.sep, "/")
    try:
      rel_to_repo = os.path.relpath(abs_path, active_repo).replace(os.sep, "/")
    except ValueError:
      rel_to_repo = rel_to_rules

    parts = rel_to_rules.split("/")
    framework_key = ""
    require_all_langs = False
    allowed_semgrep_langs: Optional[Tuple[str, ...]] = None

    if len(parts) == 3 and parts[0] == FRAMEWORKS_RULES_SUBDIR:
      _, fw_dir, filename = parts
      framework_key = fw_dir
      lang_dir = f"{FRAMEWORKS_RULES_SUBDIR}/{fw_dir}"
      require_all_langs = True
      if fw_dir not in VALID_SCAR_FRAMEWORKS or fw_dir not in FRAMEWORK_PARENT_LANGUAGES:
        errors.append(
            f"Rule '{rel_to_rules}' uses unsupported framework directory '{fw_dir}'."
        )
        lang_mismatch_label = f"framework '{fw_dir}'"
      else:
        allowed_semgrep_langs = allowed_semgrep_languages_for_framework(fw_dir)
        lang_mismatch_label = (
            f"framework '{fw_dir}' parent languages "
            f"{FRAMEWORK_PARENT_LANGUAGES[fw_dir]!r}"
        )

      stem = (
          filename.removesuffix(".yaml")
          if filename.endswith(".yaml")
          else filename.removesuffix(".yml")
      )
      if not filename.endswith(".yaml"):
        errors.append(
            f"Rule '{rel_to_rules}' must use canonical '.yaml' file extension."
        )
      fw_match = _CANONICAL_FRAMEWORK_SCAR_ID_RE.fullmatch(stem)
      if fw_match is None:
        errors.append(
            f"Rule '{rel_to_rules}' filename stem '{stem}' is not a canonical "
            "framework scar ID ('SCAR-FW-<FRAMEWORK>-<DOMAIN>-<NNNN>')."
        )
      elif fw_match.group(1).lower() != fw_dir:
        errors.append(
            f"Rule '{rel_to_rules}' filename framework '{fw_match.group(1).lower()}' "
            f"does not match directory '{fw_dir}'."
        )
    elif len(parts) == 2:
      lang_dir, filename = parts
      if lang_dir == FRAMEWORKS_RULES_SUBDIR:
        errors.append(
            f"Rule '{rel_to_rules}' must use canonical 'frameworks/<fw>/<SCAR-FW-...>.yaml' layout."
        )
        continue
      if lang_dir not in VALID_SCAR_LANGUAGES:
        errors.append(
            f"Rule '{rel_to_rules}' uses unsupported language directory '{lang_dir}'."
        )
      allowed_semgrep_langs = SEMGREP_LANGUAGE_ALIASES.get(lang_dir, (lang_dir,))
      lang_mismatch_label = f"directory '{lang_dir}'"

      stem = (
          filename.removesuffix(".yaml")
          if filename.endswith(".yaml")
          else filename.removesuffix(".yml")
      )
      if not filename.endswith(".yaml"):
        errors.append(
            f"Rule '{rel_to_rules}' must use canonical '.yaml' file extension."
        )
      if not _CANONICAL_SCAR_ID_RE.fullmatch(stem):
        errors.append(
            f"Rule '{rel_to_rules}' filename stem '{stem}' is not a canonical scar ID."
        )
    else:
      errors.append(
          f"Rule '{rel_to_rules}' must use canonical '<lang>/<SCAR-ID>.yaml' "
          "or 'frameworks/<fw>/<SCAR-FW-...>.yaml' layout."
      )
      continue

    try:
      with open(abs_path, "r", encoding="utf-8") as handle:
        raw_text = handle.read()
    except OSError as exc:
      errors.append(f"Failed to read rule file '{rel_to_rules}': {exc}")
      continue

    try:
      doc = load_yaml_document(raw_text)
    except YamlParseError as exc:
      errors.append(f"Rule '{rel_to_rules}' YAML parse error: {exc}")
      continue

    raw_rules = doc.get("rules")
    if not isinstance(raw_rules, list) or not raw_rules:
      errors.append(
          f"Rule '{rel_to_rules}' must declare a non-empty top-level 'rules' list."
      )
      continue

    file_scar_ids: Set[str] = set()
    for idx, rule in enumerate(raw_rules):
      loc = f"{rel_to_rules}[rules[{idx}]]"
      summary, entry_errors = _validate_rule_entry(
          rule,
          loc=loc,
          rel_path=rel_to_repo,
          lang_dir=lang_dir,
          seen_rule_ids=seen_rule_ids,
          file_label=rel_to_rules,
          expected_scar_id=stem,
          allowed_semgrep_langs=allowed_semgrep_langs,
          lang_mismatch_label=lang_mismatch_label,
          require_mit_license=True,
          mit_license_context="Makeflow-owned Semgrep rules",
          framework=framework_key,
          require_all_languages_allowed=require_all_langs,
      )
      errors.extend(entry_errors)
      if summary is None:
        continue
      if summary.scar_id == stem:
        file_scar_ids.add(summary.scar_id)
      if scars_map is not None and summary.scar_id:
        if summary.scar_id not in scars_map:
          errors.append(
              f"{loc} scar_id '{summary.scar_id}' not found in bundled scars registry."
          )
        elif framework_key:
          rec_fws = {
              str(fw).strip().lower()
              for fw in (scars_map[summary.scar_id].get("frameworks") or ())
              if str(fw).strip()
          }
          if framework_key not in rec_fws:
            errors.append(
                f"{loc} scar '{summary.scar_id}' declares frameworks {sorted(rec_fws)!r}, "
                f"which does not include directory framework '{framework_key}'."
            )
      summaries.append(summary)

    if file_scar_ids:
      valid_rule_paths[os.path.realpath(abs_path)] = file_scar_ids

  # Bidirectional check: every semgrep:-enforced scar (automated or hybrid) must point inside rules_dir.
  resolved_rules_root = Path(abs_rules_dir).resolve()
  for scar_id, rec in sorted(scars_map.items()):
    lifecycle = str(rec.get("lifecycle") or "active").strip().lower()
    enforced_by = str(rec.get("enforced_by") or "").strip()
    if (
        lifecycle not in ("automated", "hybrid")
        or not enforced_by.lower().startswith("semgrep:")
    ):
      continue
    rel_target = enforced_by.split(":", 1)[1].strip()
    if not rel_target:
      errors.append(
          f"Scar '{scar_id}' has empty path in enforced_by='{enforced_by}'."
      )
      continue
    if os.path.isabs(rel_target):
      errors.append(
          f"Scar '{scar_id}' enforced_by path '{rel_target}' must be repository-relative, not absolute."
      )
      continue
    candidate_path = (Path(active_repo) / rel_target).resolve()
    if not candidate_path.is_relative_to(resolved_rules_root):
      errors.append(
          f"Scar '{scar_id}' enforced_by path '{rel_target}' resolves outside rules directory."
      )
      continue
    if not candidate_path.is_file():
      errors.append(
          f"Scar '{scar_id}' enforced_by rule file not found: '{rel_target}'."
      )
      continue
    real_candidate = os.path.realpath(str(candidate_path))
    if scar_id not in valid_rule_paths.get(real_candidate, set()):
      errors.append(
          f"Scar '{scar_id}' enforced_by rule '{rel_target}' does not declare metadata.scar_id '{scar_id}'."
      )

  return SemgrepValidationResult(
      rules_dir=abs_rules_dir,
      rules=tuple(summaries),
      errors=tuple(errors),
      parser_backend=parser_backend,
  )


def validate_single_semgrep_rule_file(
    rule_path: str,
    *,
    expected_scar_id: Optional[str] = None,
    expected_language: Optional[str] = None,
    require_mit_license: bool = True,
    allow_tier_scar_ids: bool = True,
) -> SemgrepValidationResult:
  """Validates one standalone Semgrep YAML rule file for user or upstream authoring.

  Supports both bundled canonical IDs (``SCAR-LANG-PYTHON-SEC-0001``) and
  external project tier-scoped IDs (``SCAR-LOCAL-*``, ``SCAR-USER-*``,
  ``SCAR-CUSTOM-*``) without requiring bundled JSON tree membership. Skips
  gracefully when neither ``ruamel.yaml`` nor ``PyYAML`` is installed.

  Args:
    rule_path: Filesystem path to a single ``*.yaml`` or ``*.yml`` Semgrep rule file.
    expected_scar_id: Optional expected scar identifier enforced against rule
      ``id`` and ``metadata.scar_id``.
    expected_language: Optional canonical Makeflow language directory name
      enforced against rule ``languages`` tokens.
    require_mit_license: When True (default), requires ``metadata.license`` to
      equal ``"MIT"``.
    allow_tier_scar_ids: When True (default), accepts tier-scoped scar IDs such
      as ``SCAR-LOCAL-SEC-0001`` in addition to 4-digit canonical IDs.

  Returns:
    Immutable ``SemgrepValidationResult`` containing validated rule summaries,
    actionable error diagnostics, or a skip reason when no YAML parser is installed.
  """
  if not isinstance(rule_path, str) or not rule_path.strip():
    return SemgrepValidationResult(
        rules_dir="",
        errors=("Semgrep rule file path must be a non-empty string.",),
    )

  abs_path = os.path.abspath(rule_path)
  parent_dir = os.path.dirname(abs_path)
  if not os.path.isfile(abs_path):
    return SemgrepValidationResult(
        rules_dir=parent_dir,
        errors=(f"Semgrep rule file not found: '{abs_path}'.",),
    )

  parser_backend = detect_yaml_parser()
  if parser_backend is None:
    return SemgrepValidationResult(
        rules_dir=parent_dir,
        skipped_reason=(
            "No YAML parser (ruamel.yaml or PyYAML) is installed. "
            "Run 'make setup-venv' to enable local Semgrep rule validation."
        ),
    )

  errors: List[str] = []
  summaries: List[SemgrepRuleSummary] = []

  norm_expected_id = (
      str(expected_scar_id).strip().upper()
      if expected_scar_id is not None and str(expected_scar_id).strip()
      else None
  )
  norm_expected_lang = (
      str(expected_language).strip().lower()
      if expected_language is not None and str(expected_language).strip()
      else None
  )
  allowed_semgrep_langs: Optional[Tuple[str, ...]] = None
  if norm_expected_lang is not None:
    if norm_expected_lang not in VALID_SCAR_LANGUAGES:
      errors.append(
          f"Unsupported expected language '{norm_expected_lang}' for rule '{os.path.basename(abs_path)}'."
      )
    else:
      allowed_semgrep_langs = SEMGREP_LANGUAGE_ALIASES.get(
          norm_expected_lang, (norm_expected_lang,)
      )

  try:
    with open(abs_path, "r", encoding="utf-8") as handle:
      raw_text = handle.read()
  except (OSError, UnicodeDecodeError) as exc:
    return SemgrepValidationResult(
        rules_dir=parent_dir,
        errors=(f"Failed to read rule file '{abs_path}': {exc}",),
        parser_backend=parser_backend,
    )

  try:
    doc = load_yaml_document(raw_text)
  except YamlParseError as exc:
    return SemgrepValidationResult(
        rules_dir=parent_dir,
        errors=(f"Rule '{os.path.basename(abs_path)}' YAML parse error: {exc}",),
        parser_backend=parser_backend,
    )

  raw_rules = doc.get("rules")
  if not isinstance(raw_rules, list) or not raw_rules:
    return SemgrepValidationResult(
        rules_dir=parent_dir,
        errors=(
            f"Rule '{os.path.basename(abs_path)}' must declare a non-empty top-level 'rules' list.",
        ),
        parser_backend=parser_backend,
    )

  id_pattern = (
      _USER_OR_CANONICAL_SCAR_ID_RE
      if allow_tier_scar_ids
      else _CANONICAL_ANY_SCAR_ID_RE
  )
  seen_rule_ids: Dict[str, str] = {}
  base_name = os.path.basename(abs_path)
  lang_dir_label = norm_expected_lang or os.path.basename(parent_dir)

  for idx, rule in enumerate(raw_rules):
    loc = f"{base_name}[rules[{idx}]]"
    summary, entry_errors = _validate_rule_entry(
        rule,
        loc=loc,
        rel_path=abs_path,
        lang_dir=lang_dir_label,
        seen_rule_ids=seen_rule_ids,
        file_label=base_name,
        expected_scar_id=norm_expected_id,
        allowed_semgrep_langs=allowed_semgrep_langs,
        lang_mismatch_label=f"expected language '{norm_expected_lang}'",
        require_mit_license=require_mit_license,
        mit_license_context="contributed or Makeflow Semgrep rules",
        id_pattern=id_pattern,
        uppercase_meta_scar_id=True,
    )
    errors.extend(entry_errors)
    if summary is not None:
      summaries.append(summary)

  return SemgrepValidationResult(
      rules_dir=parent_dir,
      rules=tuple(summaries),
      errors=tuple(errors),
      parser_backend=parser_backend,
  )


def validate_pack_semgrep_rules(
    rules_dir: str,
    *,
    allow_empty: bool = False,
) -> SemgrepValidationResult:
  """Validates Scar Pack Semgrep YAML rule files across flexible pack layouts.

  Supports ``rules/<lang>/*.yaml``, ``rules/common/*.yaml``, and flat
  ``rules/*.yaml`` layouts while skipping non-rule fixture directories
  (``PACK_NON_RULE_DIRS``). Allows custom rule IDs and non-MIT pack licenses
  while enforcing YAML syntax, non-empty ``rules`` lists, unique rule IDs,
  valid ``languages``, ``severity``, ``message``, and pattern clauses.

  Args:
    rules_dir: Path to a Scar Pack ``rules/`` directory.
    allow_empty: When True, returns a valid empty result if ``rules_dir``
      contains zero ``*.yaml`` / ``*.yml`` rule files.

  Returns:
    Immutable ``SemgrepValidationResult`` containing validated rule summaries,
    errors, or a skip reason when no YAML parser is installed.
  """
  abs_rules_dir = os.path.abspath(rules_dir)
  if not os.path.isdir(abs_rules_dir):
    return SemgrepValidationResult(
        rules_dir=abs_rules_dir,
        errors=(f"Pack Semgrep rules directory not found: '{abs_rules_dir}'.",),
    )

  rule_files = discover_semgrep_rule_files(
      abs_rules_dir, exclude_dirs=PACK_NON_RULE_DIRS
  )
  if not rule_files:
    if allow_empty:
      return SemgrepValidationResult(
          rules_dir=abs_rules_dir,
          rules=(),
          errors=(),
      )
    return SemgrepValidationResult(
        rules_dir=abs_rules_dir,
        errors=(f"No Semgrep *.yaml rule files found in '{abs_rules_dir}'.",),
    )

  parser_backend = detect_yaml_parser()
  if parser_backend is None:
    return SemgrepValidationResult(
        rules_dir=abs_rules_dir,
        skipped_reason=(
            "No YAML parser (ruamel.yaml or PyYAML) is installed. "
            "Run 'make setup-venv' to enable local Semgrep rule validation."
        ),
    )

  errors: List[str] = []
  summaries: List[SemgrepRuleSummary] = []
  seen_rule_ids: Dict[str, str] = {}

  for abs_path in rule_files:
    rel_to_rules = os.path.relpath(abs_path, abs_rules_dir).replace(os.sep, "/")
    parts = rel_to_rules.split("/")
    lang_dir = parts[0] if len(parts) > 1 else "root"

    try:
      with open(abs_path, "r", encoding="utf-8") as handle:
        raw_text = handle.read()
    except (OSError, UnicodeDecodeError) as exc:
      errors.append(f"Failed to read pack rule file '{rel_to_rules}': {exc}")
      continue

    try:
      doc = load_yaml_document(raw_text)
    except YamlParseError as exc:
      errors.append(f"Pack rule '{rel_to_rules}' YAML parse error: {exc}")
      continue

    raw_rules = doc.get("rules")
    if not isinstance(raw_rules, list) or not raw_rules:
      errors.append(
          f"Pack rule '{rel_to_rules}' must declare a non-empty top-level 'rules' list."
      )
      continue

    for idx, rule in enumerate(raw_rules):
      loc = f"{rel_to_rules}[rules[{idx}]]"
      summary, entry_errors = _validate_rule_entry(
          rule,
          loc=loc,
          rel_path=abs_path,
          lang_dir=lang_dir,
          seen_rule_ids=seen_rule_ids,
          file_label=rel_to_rules,
          expected_scar_id=None,
          allowed_semgrep_langs=None,
          lang_mismatch_label="",
          require_mit_license=False,
          mit_license_context="Scar Pack Semgrep rules",
          id_pattern=None,
          require_metadata=False,
      )
      errors.extend(entry_errors)
      if summary is not None:
        summaries.append(summary)

  return SemgrepValidationResult(
      rules_dir=abs_rules_dir,
      rules=tuple(summaries),
      errors=tuple(errors),
      parser_backend=parser_backend,
  )
