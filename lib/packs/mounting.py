"""Active Scar Pack database mounting, parity validation, and Semgrep rule resolution (GH-681).

Resolves compiled ``scars_registry.db`` files for active matching Scar Packs in
precedence order, verifies JSON-to-SQLite parity fail-fast during Target 15
validation, and prepares active pack Semgrep ``rules/`` targets for static
checks without circular imports across ``lib/config`` and ``lib/guards``.
"""

from dataclasses import dataclass
import os
import sqlite3
from typing import Any, Iterable, List, Mapping, Optional, Sequence, Set, Tuple, Union

from lib.config.agent_paths import PathContext, resolve_path_context, safe_abspath
from lib.config.normalizers import expand_user_path
from lib.guards.semgrep_rules import (
    EXTERNAL_LANGUAGE_DIR_ALIASES,
    GENERIC_SEMGREP_LANGUAGES,
    PACK_NON_RULE_DIRS,
    SEMGREP_LANGUAGE_ALIASES,
    discover_semgrep_rule_files,
    extract_rule_file_languages,
    validate_pack_semgrep_rules,
)
from lib.packs.discovery import (
    DiscoveredPack,
    PackDiscoveryResult,
    resolve_stacked_packs,
)
from lib.packs.manifest import PackValidationError
from lib.packs.scoping import (
    ActivePack,
    PackActivationResult,
    collect_ticket_scope_files,
    detect_language_for_file_path,
    detect_languages_from_file_paths,
    match_include_glob,
    resolve_active_packs,
)
from lib.packs.tool_guards import (
    CompiledToolGuard,
    compile_pack_tool_guards,
)
from lib.scars.builder import ScarParityReport, check_scars_db_parity
from lib.scars.ontology import expand_query_languages
from lib.scars.upstream_json import readonly_sqlite_uri

PACK_SCARS_DIRNAME = "scars"
PACK_SCARS_DB_FILENAME = "scars_registry.db"
PACK_RULES_DIRNAME = "rules"
PACK_CRITIC_RUBRIC_FILENAME = "critic_rubric.md"


@dataclass(frozen=True)
class MountedPackRules:
  """Immutable descriptor of Semgrep rule targets mounted from one active Scar Pack.

  Attributes:
    pack_id: Canonical lowercase pack identifier.
    enforcement: Effective enforcement mode (``"strict"`` or ``"advisory"``).
    rules_dir: Resolved absolute path to the pack's Semgrep rules directory.
    rule_paths: Deduplicated tuple of language-safe rule directories or YAML
      files selected from ``rules_dir``.
    target_files: Tuple of absolute target file paths matching the pack's
      language and ``includePaths`` scope.
    matched_languages: Sorted tuple of matched canonical language keys.
  """

  pack_id: str
  enforcement: str
  rules_dir: str
  rule_paths: Tuple[str, ...]
  target_files: Tuple[str, ...]
  matched_languages: Tuple[str, ...]


def resolve_pack_scars_db_path(pack_dir: Union[str, os.PathLike]) -> Optional[str]:
  """Returns the existing compiled ``scars_registry.db`` path inside ``pack_dir``.

  Args:
    pack_dir: Pack root directory path.

  Returns:
    Absolute path to ``<pack_dir>/scars_registry.db`` when the file exists, or
    ``None`` when absent.
  """
  if not pack_dir:
    return None
  candidate = os.path.abspath(os.path.join(os.fspath(pack_dir), PACK_SCARS_DB_FILENAME))
  return candidate if os.path.isfile(candidate) else None


def resolve_pack_rules_dir(
    pack: Union[DiscoveredPack, ActivePack],
) -> Optional[str]:
  """Returns the existing Semgrep rules directory path for a resolved Scar Pack.

  Honors ``pack.manifest.rules_dir`` when declared and falls back to the
  conventional ``<pack_dir>/rules`` directory when present on disk.

  Args:
    pack: Resolved ``DiscoveredPack`` or ``ActivePack`` instance.

  Returns:
    Absolute path to the pack's rules directory when present, or ``None``.
  """
  manifest = pack.manifest
  pack_dir = pack.pack_dir
  if manifest.rules_dir:
    candidate = os.path.abspath(os.path.join(pack_dir, manifest.rules_dir))
    return candidate if os.path.isdir(candidate) else None
  conventional = os.path.abspath(os.path.join(pack_dir, PACK_RULES_DIRNAME))
  return conventional if os.path.isdir(conventional) else None


def resolve_pack_critic_rubric_path(
    pack: Union[DiscoveredPack, ActivePack],
) -> Optional[str]:
  """Returns the existing Target 40 ``critic_rubric.md`` path inside ``pack``.

  Honors ``pack.manifest.critic_rubric`` when declared and falls back to the
  conventional ``<pack_dir>/critic_rubric.md`` file when present strictly
  inside ``pack.pack_dir`` without symlink escape.

  Args:
    pack: Resolved ``DiscoveredPack`` or ``ActivePack`` instance.

  Returns:
    Resolved absolute path to the critic rubric Markdown file, or ``None``.
  """
  root_real = os.path.realpath(pack.pack_dir)
  rel_candidate = pack.manifest.critic_rubric or PACK_CRITIC_RUBRIC_FILENAME
  joined = os.path.abspath(os.path.join(pack.pack_dir, rel_candidate))
  if not os.path.isfile(joined):
    return None
  real_candidate = os.path.realpath(joined)
  try:
    if os.path.commonpath([root_real, real_candidate]) != root_real:
      return None
  except ValueError:
    return None
  return real_candidate


def resolve_active_pack_critic_rubrics(
    *,
    ticket_files: Optional[Iterable[str]] = None,
    phase: str = "diff",
    config: Optional[Mapping[str, Any]] = None,
    state_dir: Optional[Union[str, os.PathLike]] = None,
    workspace_dir: Optional[str] = None,
    agent: Optional[str] = None,
    home_dir: Optional[str] = None,
    plugin_root: Optional[str] = None,
    context: Optional[PathContext] = None,
    env: Optional[Mapping[str, str]] = None,
) -> Tuple[str, ...]:
  """Resolves verbatim Target 40 ``critic_rubric.md`` paths for active matching packs.

  Short-circuits immediately when zero packs are configured. Never injects
  ``critic_rubric.md`` paths for skipped, disabled, language-mismatched, or
  ``includePaths``-unmatched packs (SCAR-PROC-0105).

  Args:
    ticket_files: Optional explicit ticket-scoped file paths.
    phase: Scope source when ``ticket_files`` is omitted (``"diff"`` or ``"plan"``).
    config: Optional pre-resolved workflow config dictionary.
    state_dir: Optional ``.workflow/state`` directory path.
    workspace_dir: Optional project repository root directory.
    agent: Optional active agent override.
    home_dir: Optional home directory override for hermetic testing.
    plugin_root: Optional Makeflow plugin root override.
    context: Optional bundled ``PathContext`` overriding legacy path kwargs.
    env: Optional environment mapping override.

  Returns:
    Deduplicated tuple of resolved absolute ``critic_rubric.md`` paths in
    active pack precedence order.
  """
  ctx = resolve_path_context(
      context,
      workspace_dir=workspace_dir,
      agent=agent,
      home_dir=home_dir,
      plugin_root=plugin_root,
  )
  activation: PackActivationResult = resolve_active_packs(
      ticket_files=ticket_files,
      phase=phase,
      config=config,
      state_dir=state_dir,
      context=ctx,
      env=env,
  )
  if activation.is_noop:
    return ()

  rubrics: List[str] = []
  seen_real: Set[str] = set()
  for active_pack in activation.active_packs:
    rubric_path = resolve_pack_critic_rubric_path(active_pack)
    if not rubric_path:
      continue
    if rubric_path not in seen_real:
      seen_real.add(rubric_path)
      rubrics.append(rubric_path)
  return tuple(rubrics)


def resolve_active_pack_critic_rubrics_safe(
    workspace_dir: Optional[str],
    *,
    state_dir: Optional[Union[str, os.PathLike]] = None,
    config: Optional[Mapping[str, Any]] = None,
    plugin_root: Optional[str] = None,
) -> Tuple[str, ...]:
  """Resolves active pack ``critic_rubric.md`` paths without raising on invalid config.

  Args:
    workspace_dir: Optional project repository root directory.
    state_dir: Optional ``.workflow/state`` directory path.
    config: Optional pre-resolved workflow config dictionary.
    plugin_root: Optional Makeflow plugin root override.

  Returns:
    Tuple of resolved absolute active pack rubric paths, or ``()`` on empty or
    unreadable config.
  """
  if not workspace_dir or not os.path.isdir(workspace_dir):
    return ()
  try:
    return resolve_active_pack_critic_rubrics(
        workspace_dir=workspace_dir,
        state_dir=state_dir,
        config=config,
        plugin_root=plugin_root,
        phase="diff",
    )
  except (PackValidationError, OSError, ValueError):
    return ()


def _pack_scars_json_files(scars_dir: str) -> List[str]:
  """Returns sorted ``*.json`` scar source file paths under ``scars_dir``."""
  if not os.path.isdir(scars_dir):
    return []
  found: List[str] = []
  for current_root, dirs, files in os.walk(scars_dir, followlinks=False):
    dirs.sort()
    files.sort()
    for fname in files:
      if fname.endswith(".json"):
        found.append(os.path.join(current_root, fname))
  return found


def validate_pack_scars_parity(
    pack_dir: Union[str, os.PathLike],
    *,
    pack_id: str = "",
) -> Optional[ScarParityReport]:
  """Verifies read-only JSON-to-SQLite parity for one Scar Pack fail-fast.

  When ``<pack_dir>/scars/`` contains ``*.json`` scar source files, requires
  ``<pack_dir>/scars_registry.db`` to exist and match the compiled JSON rows
  and ``scars_fts`` index 1-to-1. Raises ``PackValidationError`` on missing
  compiled databases, JSON validation errors, or row/FTS drift.

  Args:
    pack_dir: Absolute or relative path to the pack root directory.
    pack_id: Optional pack identifier used in error messages.

  Returns:
    ``ScarParityReport`` when ``scars/*.json`` files exist and pass parity, or
    ``None`` when the pack defines zero JSON scar sources.

  Raises:
    PackValidationError: If the pack has uncompiled JSON-to-SQLite drift,
      invalid scar JSON records, or a corrupt SQLite database.
  """
  abs_pack_dir = os.path.abspath(os.fspath(pack_dir))
  label = f"Pack '{pack_id}'" if pack_id else f"Pack at '{abs_pack_dir}'"
  scars_dir = os.path.join(abs_pack_dir, PACK_SCARS_DIRNAME)
  db_path = os.path.join(abs_pack_dir, PACK_SCARS_DB_FILENAME)
  json_files = _pack_scars_json_files(scars_dir)

  if not json_files:
    if os.path.isfile(db_path):
      conn = None
      try:
        conn = sqlite3.connect(readonly_sqlite_uri(db_path), uri=True)
        cur = conn.cursor()
        cur.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='scars'"
        )
        if cur.fetchone() is None:
          raise PackValidationError(
              f"{label} database '{db_path}' is missing the 'scars' table."
          )
      except sqlite3.Error as exc:
        raise PackValidationError(
            f"{label} database '{db_path}' is unreadable: {exc}"
        ) from exc
      finally:
        if conn is not None:
          conn.close()
    return None

  if not os.path.isfile(db_path):
    raise PackValidationError(
        f"{label} has uncompiled JSON-to-SQLite drift: found {len(json_files)} "
        f"scar JSON file(s) in '{scars_dir}' but compiled '{PACK_SCARS_DB_FILENAME}' "
        f"is missing at '{db_path}'."
    )

  try:
    report = check_scars_db_parity(db_path, scars_dir, pack_mode=True)
  except sqlite3.Error as exc:
    raise PackValidationError(
        f"{label} database '{db_path}' is unreadable: {exc}"
    ) from exc
  if not report.in_sync:
    details: List[str] = []
    if report.validation_errors:
      details.append(f"validation={list(report.validation_errors)}")
    if report.missing_in_db:
      details.append(f"missing_in_db={list(report.missing_in_db)}")
    if report.stale_in_db:
      details.append(f"stale_in_db={list(report.stale_in_db)}")
    if report.mismatched:
      details.append(
          "mismatched="
          + str({sid: list(cols) for sid, cols in report.mismatched})
      )
    if report.fts_drift:
      details.append(f"fts_drift={list(report.fts_drift)}")
    summary = "; ".join(details) if details else "SQLite rows diverge from scars/*.json"
    raise PackValidationError(
        f"{label} has uncompiled JSON-to-SQLite drift between '{scars_dir}' "
        f"and '{db_path}': {summary}."
    )
  return report


def _collect_auto_scope_files(
    *,
    workspace_dir: Optional[str],
    state_dir: Optional[Union[str, os.PathLike]],
    scope_phase: str,
) -> Tuple[str, ...]:
  """Collects ticket-scoped files for ``auto``, ``plan``, or ``diff`` phases."""
  cleaned = str(scope_phase or "auto").strip().lower()
  if cleaned not in ("auto", "plan", "diff"):
    raise ValueError(
        f"Unsupported pack scope phase '{scope_phase}'. Expected 'auto', 'plan', or 'diff'."
    )
  if cleaned == "plan":
    planned = collect_ticket_scope_files(
        workspace_dir=workspace_dir,
        state_dir=state_dir,
        phase="plan",
    )
    if planned:
      return planned
    return collect_ticket_scope_files(
        workspace_dir=workspace_dir,
        state_dir=state_dir,
        phase="diff",
    )
  if cleaned == "diff":
    return collect_ticket_scope_files(
        workspace_dir=workspace_dir,
        state_dir=state_dir,
        phase="diff",
    )
  diff_files = collect_ticket_scope_files(
      workspace_dir=workspace_dir,
      state_dir=state_dir,
      phase="diff",
  )
  if diff_files:
    return diff_files
  return collect_ticket_scope_files(
      workspace_dir=workspace_dir,
      state_dir=state_dir,
      phase="plan",
  )


def _match_packs_by_target_languages(
    stacked_packs: Sequence[DiscoveredPack],
    target_languages: Iterable[str],
) -> Tuple[DiscoveredPack, ...]:
  """Filters stacked packs by explicit query language(s) when no ticket files exist yet."""
  requested_raw = [
      str(lang).strip().lower()
      for lang in target_languages
      if isinstance(lang, str) and str(lang).strip()
  ]
  if not requested_raw:
    return ()
  expanded: Set[str] = set()
  for lang in requested_raw:
    if lang == "universal":
      expanded.add("universal")
    else:
      expanded.update(expand_query_languages(lang))

  matched: List[DiscoveredPack] = []
  for pack in stacked_packs:
    if pack.include_paths:
      continue
    pack_langs = set(pack.manifest.languages)
    if "universal" in pack_langs:
      matched.append(pack)
      continue
    if pack_langs & expanded:
      matched.append(pack)
  return tuple(matched)


def _match_packs_by_target_applications(
    stacked_packs: Sequence[DiscoveredPack],
    target_applications: Iterable[str],
) -> Tuple[DiscoveredPack, ...]:
  """Filters stacked packs by explicit target application slug(s)."""
  requested: Set[str] = {
      str(app).strip().lower()
      for app in target_applications
      if isinstance(app, str) and str(app).strip()
  }
  if not requested:
    return ()
  matched: List[DiscoveredPack] = []
  for pack in stacked_packs:
    pack_apps = set(pack.manifest.applications)
    if pack_apps & requested:
      matched.append(pack)
  return tuple(matched)


def _select_standalone_application_mcp_packs(
    stacked_packs: Sequence[DiscoveredPack],
) -> Tuple[DiscoveredPack, ...]:
  """Selects configured ``application_mcp`` packs for standalone queries without ticket scope."""
  return tuple(
      pack
      for pack in stacked_packs
      if pack.manifest.kind == "application_mcp" and not pack.include_paths
  )


def resolve_active_pack_scar_databases(
    *,
    ticket_files: Optional[Iterable[str]] = None,
    scope_phase: str = "auto",
    target_languages: Optional[Iterable[str]] = None,
    target_applications: Optional[Iterable[str]] = None,
    config: Optional[Mapping[str, Any]] = None,
    state_dir: Optional[Union[str, os.PathLike]] = None,
    workspace_dir: Optional[str] = None,
    agent: Optional[str] = None,
    home_dir: Optional[str] = None,
    plugin_root: Optional[str] = None,
    context: Optional[PathContext] = None,
    env: Optional[Mapping[str, str]] = None,
) -> Tuple[str, ...]:
  """Resolves existing ``scars_registry.db`` paths for active matching Scar Packs.

  Short-circuits immediately when zero packs are configured. When ticket files
  are present (explicitly, in Git diff, or in ``20_plan.md``), evaluates strict
  polyglot ticket scoping via ``resolve_active_packs()``. During Target 15
  before ticket files exist, falls back to ``target_languages`` when supplied
  so matching language packs still participate without cross-language noise.

  Args:
    ticket_files: Optional explicit ticket-scoped file paths.
    scope_phase: Automatic file collection strategy (``"auto"``, ``"plan"``,
      or ``"diff"``) when ``ticket_files`` is None.
    target_languages: Optional queried language filter(s) used only when zero
      ticket files exist yet.
    target_applications: Optional queried application slug(s) (for example
      ``("blender",)``) used to mount matching ``application_mcp`` packs
      directly during interactive or scoped queries.
    config: Optional pre-resolved workflow configuration dictionary.
    state_dir: Optional ``.workflow/state`` directory path.
    workspace_dir: Optional project repository root directory.
    agent: Optional active agent override.
    home_dir: Optional home directory override for hermetic testing.
    plugin_root: Optional Makeflow plugin root override.
    context: Optional bundled ``PathContext`` overriding legacy path kwargs.
    env: Optional environment mapping for config resolution.

  Returns:
    Deduplicated tuple of existing absolute ``scars_registry.db`` paths in
    active pack precedence order (highest first).
  """
  ctx = resolve_path_context(
      context,
      workspace_dir=workspace_dir,
      agent=agent,
      home_dir=home_dir,
      plugin_root=plugin_root,
  )
  discovery: PackDiscoveryResult = resolve_stacked_packs(
      config=config,
      state_dir=state_dir,
      context=ctx,
      env=env,
  )
  if discovery.is_noop:
    return ()

  eff_ws = (
      safe_abspath(expand_user_path(ctx.workspace_dir, home_dir=ctx.home_dir))
      if ctx.workspace_dir
      else None
  )

  normalized_apps: Tuple[str, ...] = tuple(
      str(app).strip().lower()
      for app in (target_applications or ())
      if isinstance(app, str) and str(app).strip()
  )
  selected_packs: List[Union[ActivePack, DiscoveredPack]] = []
  if normalized_apps:
    selected_packs.extend(
        _match_packs_by_target_applications(
            discovery.stacked_packs, normalized_apps
        )
    )
  elif ticket_files is not None:
    activation: PackActivationResult = resolve_active_packs(
        ticket_files=ticket_files,
        config=config,
        state_dir=state_dir,
        context=ctx,
        env=env,
    )
    selected_packs.extend(activation.active_packs)
  else:
    scoped_files = _collect_auto_scope_files(
        workspace_dir=eff_ws,
        state_dir=state_dir,
        scope_phase=scope_phase,
    )
    if scoped_files:
      activation = resolve_active_packs(
          ticket_files=scoped_files,
          config=config,
          state_dir=state_dir,
          context=ctx,
          env=env,
      )
      selected_packs.extend(activation.active_packs)
    elif target_languages:
      selected_packs.extend(
          _match_packs_by_target_languages(
              discovery.stacked_packs, target_languages
          )
      )
    else:
      selected_packs.extend(
          _select_standalone_application_mcp_packs(discovery.stacked_packs)
      )

  resolved: List[str] = []
  seen_real: Set[str] = set()
  for pack in selected_packs:
    db_path = resolve_pack_scars_db_path(pack.pack_dir)
    if not db_path:
      continue
    real_key = os.path.realpath(db_path)
    if real_key not in seen_real:
      seen_real.add(real_key)
      resolved.append(db_path)
  return tuple(resolved)


def _select_pack_rule_files(
    rules_dir: str,
    matched_languages: Sequence[str],
) -> Tuple[str, ...]:
  """Selects language-safe Semgrep rule files from one active pack's ``rules/`` directory."""
  all_files = discover_semgrep_rule_files(
      rules_dir, exclude_dirs=PACK_NON_RULE_DIRS
  )
  if not all_files:
    return ()

  canonical_langs: Set[str] = set()
  for lang in matched_languages:
    cleaned = str(lang or "").strip().lower()
    if cleaned == "universal":
      canonical_langs.add("universal")
    elif cleaned:
      canonical_langs.update(expand_query_languages(cleaned))

  semgrep_tokens: Set[str] = set(canonical_langs)
  for lang in list(canonical_langs):
    semgrep_tokens.update(SEMGREP_LANGUAGE_ALIASES.get(lang, ()))
  for alias, canonical in EXTERNAL_LANGUAGE_DIR_ALIASES.items():
    if canonical in canonical_langs:
      semgrep_tokens.add(alias)

  selected: List[str] = []
  seen_real: Set[str] = set()
  for rule_file in all_files:
    file_langs = extract_rule_file_languages(rule_file)
    if file_langs is None:
      continue
    matched = False
    for tok in file_langs:
      if tok in GENERIC_SEMGREP_LANGUAGES:
        matched = True
        break
      canonical = EXTERNAL_LANGUAGE_DIR_ALIASES.get(tok, tok)
      if tok in semgrep_tokens or canonical in semgrep_tokens:
        matched = True
        break
    if matched:
      real_key = os.path.realpath(rule_file)
      if real_key not in seen_real:
        seen_real.add(real_key)
        selected.append(rule_file)
  return tuple(selected)


def resolve_active_pack_semgrep_rules(
    *,
    ticket_files: Optional[Iterable[str]] = None,
    phase: str = "diff",
    config: Optional[Mapping[str, Any]] = None,
    state_dir: Optional[Union[str, os.PathLike]] = None,
    workspace_dir: Optional[str] = None,
    agent: Optional[str] = None,
    home_dir: Optional[str] = None,
    plugin_root: Optional[str] = None,
    context: Optional[PathContext] = None,
    env: Optional[Mapping[str, str]] = None,
) -> Tuple[Tuple[MountedPackRules, ...], Tuple[str, ...]]:
  """Resolves mounted Semgrep rule targets for active matching Scar Packs.

  Short-circuits immediately when zero packs are configured. Skips inactive,
  language-mismatched, and ``includePaths``-unmatched packs cleanly so excluded
  packs contribute zero rules.

  Args:
    ticket_files: Optional explicit ticket-scoped repository-relative paths.
    phase: Scope source when ``ticket_files`` is omitted (``"diff"`` or ``"plan"``).
    config: Optional pre-resolved workflow configuration dictionary.
    state_dir: Optional ``.workflow/state`` directory path.
    workspace_dir: Optional project repository root directory.
    agent: Optional active agent override.
    home_dir: Optional home directory override for hermetic testing.
    plugin_root: Optional Makeflow plugin root override.
    context: Optional bundled ``PathContext`` overriding legacy path kwargs.
    env: Optional environment mapping for config resolution.

  Returns:
    Tuple ``(mounted_packs, skipped_pack_ids)`` where ``mounted_packs`` lists
    ``MountedPackRules`` entries in precedence order and ``skipped_pack_ids``
    lists all skipped or disabled pack IDs.
  """
  ctx = resolve_path_context(
      context,
      workspace_dir=workspace_dir,
      agent=agent,
      home_dir=home_dir,
      plugin_root=plugin_root,
  )
  activation: PackActivationResult = resolve_active_packs(
      ticket_files=ticket_files,
      phase=phase,
      config=config,
      state_dir=state_dir,
      context=ctx,
      env=env,
  )
  if activation.is_noop:
    return (), ()

  eff_ws = (
      safe_abspath(expand_user_path(ctx.workspace_dir, home_dir=ctx.home_dir))
      if ctx.workspace_dir
      else ""
  )

  mounted: List[MountedPackRules] = []
  for active_pack in activation.active_packs:
    rules_dir = resolve_pack_rules_dir(active_pack)
    if not rules_dir:
      continue
    if "universal" in active_pack.matched_languages:
      effective_langs = tuple(
          sorted({
              *active_pack.matched_languages,
              *detect_languages_from_file_paths(active_pack.matched_files),
          })
      )
    else:
      effective_langs = active_pack.matched_languages
    rule_paths = _select_pack_rule_files(rules_dir, effective_langs)
    if not rule_paths:
      continue

    target_files: List[str] = []
    seen_targets: Set[str] = set()
    for rel_path in active_pack.matched_files:
      candidate = (
          os.path.abspath(os.path.join(eff_ws, rel_path))
          if eff_ws and not os.path.isabs(rel_path)
          else os.path.abspath(rel_path)
      )
      if os.path.exists(candidate):
        real_key = os.path.realpath(candidate)
        if real_key not in seen_targets:
          seen_targets.add(real_key)
          target_files.append(candidate)

    if not target_files:
      continue

    mounted.append(
        MountedPackRules(
            pack_id=active_pack.id,
            enforcement=active_pack.enforcement,
            rules_dir=rules_dir,
            rule_paths=rule_paths,
            target_files=tuple(target_files),
            matched_languages=active_pack.matched_languages,
        )
    )

  skipped_ids = tuple(item.id for item in activation.skipped_packs)
  return tuple(mounted), skipped_ids


def validate_pack_semgrep_rules_for_target15(
    pack: DiscoveredPack,
    *,
    repo_root: Optional[str] = None,
    env: Optional[Mapping[str, str]] = None,
) -> None:
  """Validates a configured Scar Pack's non-empty ``rules/`` directory fail-fast.

  Treats absent or empty ``rules/`` directories as valid. When YAML rule files
  exist (excluding ``PACK_NON_RULE_DIRS``), validates YAML syntax and schema
  via ``validate_pack_semgrep_rules()`` and compiles rules offline via
  ``validate_rules_with_semgrep()`` when ``semgrep`` is installed.

  Args:
    pack: Resolved ``DiscoveredPack`` to validate.
    repo_root: Optional repository root checked for ``.venv/bin/semgrep``.
    env: Optional environment mapping override.

  Raises:
    PackValidationError: If any pack Semgrep YAML rule is invalid or fails
      offline compilation.
  """
  rules_dir = resolve_pack_rules_dir(pack)
  if not rules_dir:
    return
  rule_files = discover_semgrep_rule_files(
      rules_dir, exclude_dirs=PACK_NON_RULE_DIRS
  )
  if not rule_files:
    return

  yaml_result = validate_pack_semgrep_rules(rules_dir, allow_empty=True)
  if not yaml_result.skipped and not yaml_result.ok:
    detail = "; ".join(yaml_result.errors)
    raise PackValidationError(
        f"Pack '{pack.manifest.id}' Semgrep rules validation failed: {detail}"
    )

  from lib.guards.semgrep_guard import validate_rules_with_semgrep

  status, semgrep_errors = validate_rules_with_semgrep(
      rules_dir,
      repo_root=repo_root,
      env=env,
      exclude_non_rule_dirs=True,
  )
  if status == "ERROR":
    detail = "; ".join(semgrep_errors)
    raise PackValidationError(
        f"Pack '{pack.manifest.id}' offline Semgrep rule compilation failed: {detail}"
    )


def _normalize_scope_paths(raw_files: Iterable[str]) -> Tuple[str, ...]:
  """Normalizes relative POSIX paths for pack toolGuard scope checks."""
  cleaned: List[str] = []
  for item in raw_files:
    if not isinstance(item, str):
      continue
    norm = item.strip().replace("\\", "/")
    while norm.startswith("./"):
      norm = norm[2:]
    norm = norm.lstrip("/")
    if norm:
      cleaned.append(norm)
  return tuple(sorted(set(cleaned)))


def _pack_tool_guards_in_scope(
    pack: DiscoveredPack, scoped_files: Tuple[str, ...]
) -> bool:
  """Returns True when ``pack`` matches active ticket scope for ``toolGuards``."""
  pack_langs = set(pack.manifest.languages)
  is_universal = "universal" in pack_langs
  is_app_mcp = pack.manifest.kind == "application_mcp"

  if pack.include_paths:
    if not scoped_files:
      return False
    glob_matched = tuple(
        path
        for path in scoped_files
        if any(match_include_glob(path, pat) for pat in pack.include_paths)
    )
    if not glob_matched:
      return False
    if is_app_mcp or is_universal:
      return True
    return any(
        (lang := detect_language_for_file_path(path)) and lang in pack_langs
        for path in glob_matched
    )

  if is_app_mcp or is_universal:
    return True
  if not scoped_files:
    return False
  return any(
      (lang := detect_language_for_file_path(path)) and lang in pack_langs
      for path in scoped_files
  )


def resolve_active_pack_tool_guards(
    *,
    ticket_files: Optional[Iterable[str]] = None,
    scope_phase: str = "auto",
    config: Optional[Mapping[str, Any]] = None,
    state_dir: Optional[Union[str, os.PathLike]] = None,
    workspace_dir: Optional[str] = None,
    agent: Optional[str] = None,
    home_dir: Optional[str] = None,
    plugin_root: Optional[str] = None,
    context: Optional[PathContext] = None,
    env: Optional[Mapping[str, str]] = None,
) -> Tuple[CompiledToolGuard, ...]:
  """Resolves compiled declarative ``toolGuards`` from enabled, scope-matched packs.

  Short-circuits immediately without inspecting Git diffs or ticket scope when
  zero packs are configured or when zero enabled packs declare ``toolGuards``.
  Disabled packs are excluded by ``resolve_stacked_packs()`` and out-of-scope
  language or ``includePaths`` packs never mount.

  Args:
    ticket_files: Optional explicit ticket-scoped file paths.
    scope_phase: Automatic file collection strategy (``"auto"``, ``"plan"``,
      or ``"diff"``) when ``ticket_files`` is None.
    config: Optional pre-resolved workflow configuration dictionary.
    state_dir: Optional ``.workflow/state`` directory path.
    workspace_dir: Optional project repository root directory.
    agent: Optional active agent override.
    home_dir: Optional home directory override for hermetic testing.
    plugin_root: Optional Makeflow plugin root override.
    context: Optional bundled ``PathContext`` overriding legacy path kwargs.
    env: Optional environment mapping for config resolution.

  Returns:
    Tuple of ``CompiledToolGuard`` records in active pack precedence order.
  """
  ctx = resolve_path_context(
      context,
      workspace_dir=workspace_dir,
      agent=agent,
      home_dir=home_dir,
      plugin_root=plugin_root,
  )
  discovery: PackDiscoveryResult = resolve_stacked_packs(
      config=config,
      state_dir=state_dir,
      context=ctx,
      env=env,
  )
  if discovery.is_noop:
    return ()

  packs_with_guards = [
      pack for pack in discovery.stacked_packs if pack.manifest.tool_guards
  ]
  if not packs_with_guards:
    return ()

  needs_scope_files = any(
      bool(pack.include_paths)
      or (
          pack.manifest.kind != "application_mcp"
          and "universal" not in pack.manifest.languages
      )
      for pack in packs_with_guards
  )
  scoped_files: Tuple[str, ...] = ()
  if needs_scope_files:
    if ticket_files is not None:
      scoped_files = _normalize_scope_paths(ticket_files)
    else:
      eff_ws = (
          safe_abspath(expand_user_path(ctx.workspace_dir, home_dir=ctx.home_dir))
          if ctx.workspace_dir
          else None
      )
      scoped_files = _collect_auto_scope_files(
          workspace_dir=eff_ws,
          state_dir=state_dir,
          scope_phase=scope_phase,
      )

  compiled: List[CompiledToolGuard] = []
  for pack in packs_with_guards:
    if not _pack_tool_guards_in_scope(pack, scoped_files):
      continue
    compiled.extend(
        compile_pack_tool_guards(pack.manifest.id, pack.manifest.tool_guards)
    )
  return tuple(compiled)
