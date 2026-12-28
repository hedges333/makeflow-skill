"""Polyglot ticket-scoped Scar Pack activation and Target 15 validation (GH-680).

Evaluates stacked Scar Packs strictly against a ticket's planned files
(Target 15 and Target 20) or changed Git diff files (Target 30, Target 40, and
Target 50) intersected with any per-pack ``includePaths`` globs. Untouched
repository languages never activate packs.
"""

from dataclasses import dataclass
import os
from pathlib import Path
import re
import subprocess
from types import MappingProxyType
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple, Union

from lib.config.agent_paths import PathContext, resolve_path_context, safe_abspath
from lib.config.normalizers import expand_user_path
from lib.gates.plan_validation import extract_planned_edit_paths
from lib.guards.semgrep_guard import (
    CONFIG_EXTENSION_TO_LANGUAGE,
    EXTENSION_TO_LANGUAGE,
)
from lib.packs.discovery import (
    DiscoveredPack,
    PackDiscoveryResult,
    resolve_stacked_packs,
)
from lib.packs.manifest import PackManifest

_EXTRA_POLYGLOT_EXTENSIONS: Dict[str, str] = {
    ".csproj": "dotnet",
    ".d": "dlang",
    ".erl": "erlang",
    ".fsproj": "dotnet",
    ".gd": "gdscript",
    ".hh": "cpp",
    ".hrl": "erlang",
    ".hs": "haskell",
    ".hx": "haxe",
    ".hxx": "cpp",
    ".nim": "nim",
    ".odin": "odin",
    ".pgsql": "postgresql",
    ".pl": "perl",
    ".pm": "perl",
    ".ps1": "powershell",
    ".psd1": "powershell",
    ".psm1": "powershell",
    ".psql": "postgresql",
    ".sln": "dotnet",
    ".sqlite": "sqlite",
    ".sqlite3": "sqlite",
    ".zig": "zig",
}

PACK_EXTENSION_TO_LANGUAGE: Mapping[str, str] = MappingProxyType({
    **CONFIG_EXTENSION_TO_LANGUAGE,
    **EXTENSION_TO_LANGUAGE,
    **_EXTRA_POLYGLOT_EXTENSIONS,
})

SKIP_REASON_DISABLED = "disabled"
SKIP_REASON_NO_TICKET_FILES = "no_ticket_files"
SKIP_REASON_INCLUDE_PATHS_UNMATCHED = "include_paths_unmatched"
SKIP_REASON_LANGUAGE_MISMATCH = "language_mismatch"


@dataclass(frozen=True)
class ActivePack:
  """Immutable record of a Scar Pack activated for the current ticket scope.

  Attributes:
    pack: Underlying ``DiscoveredPack`` with manifest, paths, and overrides.
    matched_files: Sorted tuple of ticket-scoped POSIX paths that triggered this pack.
    matched_languages: Sorted tuple of canonical language keys matching this pack.
  """

  pack: DiscoveredPack
  matched_files: Tuple[str, ...]
  matched_languages: Tuple[str, ...]

  @property
  def id(self) -> str:
    """Returns the canonical pack identifier.

    Returns:
      Canonical lowercase pack ID string.
    """
    return self.pack.manifest.id

  @property
  def manifest(self) -> PackManifest:
    """Returns the validated frozen ``PackManifest``.

    Returns:
      Immutable ``PackManifest`` instance.
    """
    return self.pack.manifest

  @property
  def manifest_sha256(self) -> str:
    """Returns the deterministic canonical-JSON SHA-256 manifest digest.

    Returns:
      64-character lowercase hexadecimal SHA-256 digest string.
    """
    return self.pack.manifest.manifest_sha256

  @property
  def pack_dir(self) -> str:
    """Returns the resolved absolute pack root directory.

    Returns:
      Absolute filesystem path string to the pack root directory.
    """
    return self.pack.pack_dir

  @property
  def source(self) -> str:
    """Returns the pack stacking source (``"ticket"``, ``"path"``, or ``"enabled"``).

    Returns:
      Stacking source label string.
    """
    return self.pack.source

  @property
  def enforcement(self) -> str:
    """Returns the effective enforcement mode (``"strict"`` or ``"advisory"``).

    Returns:
      Effective enforcement mode string.
    """
    return self.pack.enforcement

  @property
  def include_paths(self) -> Tuple[str, ...]:
    """Returns the effective ``includePaths`` glob tuple.

    Returns:
      Tuple of normalized POSIX glob pattern strings.
    """
    return self.pack.include_paths

  @property
  def gate_env_allowlist(self) -> Tuple[str, ...]:
    """Returns the effective operator-approved gate env passthrough allowlist.

    Returns:
      Tuple of validated ambient environment variable names permitted for this pack.
    """
    return self.pack.gate_env_allowlist

  def to_dict(self) -> Dict[str, Any]:
    """Serializes the active pack for downstream verification receipts and consumers.

    Returns:
      Dictionary containing identity, paths, SHA-256 digest, enforcement,
      ``matchedFiles``, and ``matchedLanguages``.
    """
    payload = self.pack.to_dict()
    payload["matchedFiles"] = list(self.matched_files)
    payload["matchedLanguages"] = list(self.matched_languages)
    return payload


@dataclass(frozen=True)
class SkippedPack:
  """Immutable record of a configured Scar Pack skipped for the current ticket scope.

  Attributes:
    id: Canonical pack identifier.
    reason_code: Machine-readable skip classification constant.
    reason: Human-readable Simple English explanation of why the pack was skipped.
    name: Pack display name when loaded, or empty string for suppressed IDs.
    kind: Pack kind when loaded, or empty string for suppressed IDs.
    version: Pack version when loaded, or empty string for suppressed IDs.
    pack_dir: Resolved pack directory when loaded, or empty string.
    manifest_sha256: Manifest SHA-256 digest when loaded, or empty string.
    source: Stacking source when loaded, or ``"disabled"``.
    pack_languages: Declared pack languages when loaded.
    ticket_languages: Detected languages across candidate ticket files.
    include_paths: Configured ``includePaths`` globs for this pack.
  """

  id: str
  reason_code: str
  reason: str
  name: str = ""
  kind: str = ""
  version: str = ""
  pack_dir: str = ""
  manifest_sha256: str = ""
  source: str = ""
  pack_languages: Tuple[str, ...] = ()
  ticket_languages: Tuple[str, ...] = ()
  include_paths: Tuple[str, ...] = ()

  def to_dict(self) -> Dict[str, Any]:
    """Serializes the skipped pack record for downstream audit receipts.

    Returns:
      Dictionary containing pack identity, ``reasonCode``, ``reason``, and
      language/glob diagnostics.
    """
    payload: Dict[str, Any] = {
        "id": self.id,
        "reasonCode": self.reason_code,
        "reason": self.reason,
        "source": self.source,
        "packLanguages": list(self.pack_languages),
        "ticketLanguages": list(self.ticket_languages),
        "includePaths": list(self.include_paths),
    }
    if self.name:
      payload["name"] = self.name
    if self.kind:
      payload["kind"] = self.kind
    if self.version:
      payload["version"] = self.version
    if self.pack_dir:
      payload["packDir"] = self.pack_dir
    if self.manifest_sha256:
      payload["manifestSha256"] = self.manifest_sha256
    return payload


@dataclass(frozen=True)
class PackActivationResult:
  """Immutable structured output of polyglot ticket-scoped pack activation.

  Attributes:
    active_packs: Ordered tuple of activated packs matching ticket scope.
    skipped_packs: Ordered tuple of skipped or suppressed packs with reasons.
    ticket_files: Sorted tuple of normalized POSIX ticket-scoped file paths.
    ticket_languages: Sorted tuple of canonical languages detected in ``ticket_files``.
    is_noop: True when zero packs were configured and activation short-circuited.
  """

  active_packs: Tuple[ActivePack, ...] = ()
  skipped_packs: Tuple[SkippedPack, ...] = ()
  ticket_files: Tuple[str, ...] = ()
  ticket_languages: Tuple[str, ...] = ()
  is_noop: bool = False

  def to_dict(self) -> Dict[str, Any]:
    """Serializes the activation result using canonical camelCase receipt keys.

    Returns:
      Dictionary containing ``isNoop``, ``ticketFiles``, ``ticketLanguages``,
      ``activePacks``, and ``skippedPacks``.
    """
    return {
        "isNoop": self.is_noop,
        "ticketFiles": list(self.ticket_files),
        "ticketLanguages": list(self.ticket_languages),
        "activePacks": [item.to_dict() for item in self.active_packs],
        "skippedPacks": [item.to_dict() for item in self.skipped_packs],
    }


def _normalize_rel_posix_path(raw_path: str) -> str:
  """Normalizes a candidate ticket file path into clean POSIX relative form."""
  cleaned = str(raw_path or "").strip().replace("\\", "/")
  while cleaned.startswith("./"):
    cleaned = cleaned[2:]
  return cleaned.lstrip("/")


def detect_language_for_file_path(file_path: str) -> Optional[str]:
  """Maps one file path to a canonical language key without reading the filesystem.

  Args:
    file_path: Repository-relative or absolute file path string.

  Returns:
    Canonical lowercase language key, or ``None`` if the filename/extension is
    not a recognized code or config language.
  """
  norm = _normalize_rel_posix_path(file_path)
  if not norm:
    return None
  base = os.path.basename(norm).lower()
  if base == "dockerfile" or base.startswith("dockerfile."):
    return "dockerfile"
  ext = os.path.splitext(base)[1]
  if not ext:
    return None
  return PACK_EXTENSION_TO_LANGUAGE.get(ext)


def detect_languages_from_file_paths(
    file_paths: Iterable[str],
) -> Tuple[str, ...]:
  """Detects sorted unique canonical languages across an iterable of file paths.

  Inspects only the provided path strings and never scans untouched repository
  directories on disk.

  Args:
    file_paths: Iterable of ticket-scoped file path strings.

  Returns:
    Sorted tuple of unique canonical lowercase language keys.
  """
  detected = set()
  for raw in file_paths:
    if not isinstance(raw, str):
      continue
    lang = detect_language_for_file_path(raw)
    if lang:
      detected.add(lang)
  return tuple(sorted(detected))


def _compile_posix_glob(pattern: str) -> re.Pattern[str]:
  """Compiles a POSIX path glob (supporting ``**``, ``*``, ``?``, ``[...]``) to regex."""
  norm_pat = _normalize_rel_posix_path(pattern)
  i = 0
  n = len(norm_pat)
  parts: List[str] = [r"\A"]
  while i < n:
    ch = norm_pat[i]
    if ch == "*":
      if i + 1 < n and norm_pat[i + 1] == "*":
        if i + 2 < n and norm_pat[i + 2] == "/":
          parts.append("(?:.*/)?")
          i += 3
          continue
        parts.append(".*")
        i += 2
        continue
      parts.append("[^/]*")
      i += 1
    elif ch == "?":
      parts.append("[^/]")
      i += 1
    elif ch == "[":
      j = i + 1
      if j < n and norm_pat[j] in ("!", "^"):
        j += 1
      if j < n and norm_pat[j] == "]":
        j += 1
      while j < n and norm_pat[j] != "]":
        j += 1
      if j >= n:
        parts.append(re.escape("["))
        i += 1
      else:
        raw_body = norm_pat[i + 1 : j]
        body = raw_body
        if body.startswith("!"):
          body = "^" + body[1:]
        char_class = "[" + body + "]"
        try:
          re.compile(char_class)
        except re.error:
          parts.append(re.escape("[" + raw_body + "]"))
        else:
          parts.append("(?!/)" + char_class)
        i = j + 1
    else:
      parts.append(re.escape(ch))
      i += 1
  parts.append(r"\Z")
  return re.compile("".join(parts))


def match_include_glob(rel_path: str, pattern: str) -> bool:
  """Matches a repository-relative POSIX path against an ``includePaths`` glob.

  Supports recursive ``**`` directory wildcards (for example ``firmware/**``
  matching both ``firmware/main.c`` and ``firmware/a/b/c.c``), ``*``, ``?``,
  and ``[...]`` character classes consistently across Python versions.

  Args:
    rel_path: Candidate ticket file path.
    pattern: POSIX glob pattern string.

  Returns:
    True when ``rel_path`` matches ``pattern``, otherwise False.
  """
  norm_path = _normalize_rel_posix_path(rel_path)
  norm_pat = _normalize_rel_posix_path(pattern)
  if not norm_path or not norm_pat:
    return False
  return bool(_compile_posix_glob(norm_pat).fullmatch(norm_path))


def _run_git_lines(workspace_dir: str, args: Sequence[str]) -> Tuple[int, List[str]]:
  """Runs a bounded read-only Git command and returns ``(exit_code, non_empty_lines)``."""
  try:
    proc = subprocess.run(
        ["git", "-c", "core.quotepath=false", *args],
        cwd=workspace_dir,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=15,
        check=False,
    )
  except (OSError, subprocess.SubprocessError):
    return 1, []
  if proc.returncode != 0:
    return proc.returncode, []
  lines = [
      _normalize_rel_posix_path(line)
      for line in proc.stdout.splitlines()
      if line.strip()
  ]
  return 0, [line for line in lines if line]


def _collect_git_diff_files(
    workspace_dir: str, base_ref: Optional[str] = None
) -> Tuple[str, ...]:
  """Collects changed and untracked ticket files from a Git workspace read-only."""
  if not workspace_dir or not os.path.isdir(workspace_dir):
    return ()
  collected = set()

  rc_head, head_diff = _run_git_lines(workspace_dir, ("diff", "--name-only", "HEAD"))
  if rc_head == 0:
    collected.update(head_diff)
  else:
    _, staged = _run_git_lines(workspace_dir, ("diff", "--cached", "--name-only"))
    _, unstaged = _run_git_lines(workspace_dir, ("diff", "--name-only"))
    collected.update(staged)
    collected.update(unstaged)

  _, untracked = _run_git_lines(
      workspace_dir, ("ls-files", "--others", "--exclude-standard")
  )
  collected.update(untracked)

  candidate_bases = [base_ref] if base_ref else ["origin/main", "main", "master"]
  for candidate in candidate_bases:
    if not candidate:
      continue
    rc_mb, mb_lines = _run_git_lines(workspace_dir, ("merge-base", "HEAD", candidate))
    if rc_mb == 0 and mb_lines:
      _, branch_diff = _run_git_lines(
          workspace_dir, ("diff", "--name-only", f"{mb_lines[0]}...HEAD")
      )
      collected.update(branch_diff)
      break

  filtered = [
      path
      for path in collected
      if path != ".workflow/state" and not path.startswith(".workflow/state/")
  ]
  return tuple(sorted(set(filtered)))


def collect_ticket_scope_files(
    *,
    workspace_dir: Optional[str] = None,
    state_dir: Optional[Union[str, os.PathLike]] = None,
    phase: str = "diff",
    base_ref: Optional[str] = None,
) -> Tuple[str, ...]:
  """Collects ticket-scoped POSIX file paths for Target 15/20 planning or Target 30/40/50 diffs.

  Args:
    workspace_dir: Optional project repository root directory.
    state_dir: Optional ``.workflow/state`` directory containing ``20_plan.md``.
    phase: Scope collection mode: ``"plan"`` reads Section 3 planned paths from
      ``20_plan.md``; ``"diff"`` reads changed and untracked Git diff files.
    base_ref: Optional Git base reference override for feature branch diffing.

  Returns:
    Sorted deduplicated tuple of repository-relative POSIX file paths.

  Raises:
    ValueError: If ``phase`` is not ``"plan"`` or ``"diff"``.
  """
  cleaned_phase = str(phase or "").strip().lower()
  if cleaned_phase not in ("plan", "diff"):
    raise ValueError(
        f"Unsupported ticket scope phase '{phase}'. Expected 'plan' or 'diff'."
    )

  eff_state_dir = (
      os.fspath(state_dir)
      if state_dir is not None
      else (os.path.join(workspace_dir, ".workflow", "state") if workspace_dir else "")
  )
  if cleaned_phase == "plan":
    if not eff_state_dir:
      return ()
    plan_file = Path(eff_state_dir) / "20_plan.md"
    if not plan_file.is_file():
      return ()
    try:
      plan_text = plan_file.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
      return ()
    return extract_planned_edit_paths(plan_text, plugin_root=workspace_dir)

  if not workspace_dir:
    return ()
  return _collect_git_diff_files(workspace_dir, base_ref=base_ref)


def resolve_active_packs(
    *,
    ticket_files: Optional[Iterable[str]] = None,
    phase: str = "diff",
    base_ref: Optional[str] = None,
    config: Optional[Mapping[str, Any]] = None,
    state_dir: Optional[Union[str, os.PathLike]] = None,
    workspace_dir: Optional[str] = None,
    agent: Optional[str] = None,
    home_dir: Optional[str] = None,
    plugin_root: Optional[str] = None,
    context: Optional[PathContext] = None,
    env: Optional[Mapping[str, str]] = None,
) -> PackActivationResult:
  """Resolves active and skipped Scar Packs scoped strictly to the ticket's files.

  Short-circuits immediately with ``is_noop=True`` when zero packs are
  configured. Otherwise evaluates each stacked pack against ``ticket_files``
  (or files collected for ``phase``), intersecting any per-pack ``includePaths``
  globs before checking language overlap or ``"universal"`` scope.

  Args:
    ticket_files: Optional explicit iterable of ticket-scoped repository-relative
      file paths. When omitted, collects files using ``phase``.
    phase: Scope source when ``ticket_files`` is ``None`` (``"plan"`` or ``"diff"``).
    base_ref: Optional Git base ref override when ``phase="diff"``.
    config: Optional pre-resolved workflow config or ``packs`` subsection.
    state_dir: Optional ``.workflow/state`` directory path.
    workspace_dir: Optional project repository root directory.
    agent: Optional active agent override.
    home_dir: Optional home directory override for hermetic testing.
    plugin_root: Optional Makeflow plugin root override.
    context: Optional bundled ``PathContext`` overriding legacy path kwargs.
    env: Optional environment mapping for config resolution.

  Returns:
    Immutable ``PackActivationResult`` separating ``active_packs`` and
    ``skipped_packs`` with explicit skip reasons.

  Raises:
    PackValidationError: If any configured pack manifest, ID, or path is invalid.
    TypeError: If ``context`` is not ``None`` and not a ``PathContext``.
    ValueError: If ``context`` is mixed with legacy path kwargs or ``phase`` is invalid.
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
    return PackActivationResult(
        active_packs=(),
        skipped_packs=(),
        ticket_files=(),
        ticket_languages=(),
        is_noop=True,
    )

  if ticket_files is None:
    eff_ws = (
        safe_abspath(expand_user_path(ctx.workspace_dir, home_dir=ctx.home_dir))
        if ctx.workspace_dir
        else None
    )
    norm_files = collect_ticket_scope_files(
        workspace_dir=eff_ws,
        state_dir=state_dir,
        phase=phase,
        base_ref=base_ref,
    )
  else:
    cleaned = [
        _normalize_rel_posix_path(item)
        for item in ticket_files
        if isinstance(item, str) and _normalize_rel_posix_path(item)
    ]
    norm_files = tuple(sorted(set(cleaned)))

  ticket_langs = detect_languages_from_file_paths(norm_files)
  active: List[ActivePack] = []
  skipped: List[SkippedPack] = []

  for pack in discovery.stacked_packs:
    pack_langs = pack.manifest.languages
    pack_lang_set = set(pack_langs)
    is_universal = "universal" in pack_lang_set

    if not norm_files:
      skipped.append(
          SkippedPack(
              id=pack.manifest.id,
              reason_code=SKIP_REASON_NO_TICKET_FILES,
              reason=(
                  f"Pack '{pack.manifest.id}' skipped because no ticket files"
                  " are in scope."
              ),
              name=pack.manifest.name,
              kind=pack.manifest.kind,
              version=pack.manifest.version,
              pack_dir=pack.pack_dir,
              manifest_sha256=pack.manifest.manifest_sha256,
              source=pack.source,
              pack_languages=pack_langs,
              ticket_languages=ticket_langs,
              include_paths=pack.include_paths,
          )
      )
      continue

    if pack.include_paths:
      glob_matched = tuple(
          path
          for path in norm_files
          if any(match_include_glob(path, pat) for pat in pack.include_paths)
      )
      if not glob_matched:
        patterns_str = ", ".join(pack.include_paths)
        skipped.append(
            SkippedPack(
                id=pack.manifest.id,
                reason_code=SKIP_REASON_INCLUDE_PATHS_UNMATCHED,
                reason=(
                    f"Pack '{pack.manifest.id}' skipped because no ticket files"
                    f" matched includePaths [{patterns_str}]."
                ),
                name=pack.manifest.name,
                kind=pack.manifest.kind,
                version=pack.manifest.version,
                pack_dir=pack.pack_dir,
                manifest_sha256=pack.manifest.manifest_sha256,
                source=pack.source,
                pack_languages=pack_langs,
                ticket_languages=ticket_langs,
                include_paths=pack.include_paths,
            )
        )
        continue
    else:
      glob_matched = norm_files

    if is_universal:
      matched_files = glob_matched
      matched_langs = ("universal",)
      active.append(
          ActivePack(
              pack=pack,
              matched_files=matched_files,
              matched_languages=matched_langs,
          )
      )
      continue

    lang_matched_files: List[str] = []
    lang_matched_set = set()
    for path in glob_matched:
      file_lang = detect_language_for_file_path(path)
      if file_lang and file_lang in pack_lang_set:
        lang_matched_files.append(path)
        lang_matched_set.add(file_lang)

    if not lang_matched_files:
      scoped_langs = detect_languages_from_file_paths(glob_matched)
      scoped_str = ", ".join(scoped_langs) if scoped_langs else "none"
      pack_str = ", ".join(pack_langs)
      skipped.append(
          SkippedPack(
              id=pack.manifest.id,
              reason_code=SKIP_REASON_LANGUAGE_MISMATCH,
              reason=(
                  f"Pack '{pack.manifest.id}' skipped because ticket scope"
                  f" languages [{scoped_str}] do not match pack languages"
                  f" [{pack_str}]."
              ),
              name=pack.manifest.name,
              kind=pack.manifest.kind,
              version=pack.manifest.version,
              pack_dir=pack.pack_dir,
              manifest_sha256=pack.manifest.manifest_sha256,
              source=pack.source,
              pack_languages=pack_langs,
              ticket_languages=scoped_langs,
              include_paths=pack.include_paths,
          )
      )
      continue

    active.append(
        ActivePack(
            pack=pack,
            matched_files=tuple(lang_matched_files),
            matched_languages=tuple(sorted(lang_matched_set)),
        )
    )

  for suppressed_id in discovery.disabled_packs:
    skipped.append(
        SkippedPack(
            id=suppressed_id,
            reason_code=SKIP_REASON_DISABLED,
            reason=f"Pack '{suppressed_id}' is suppressed by packs.disabled.",
            source="disabled",
            ticket_languages=ticket_langs,
        )
    )

  return PackActivationResult(
      active_packs=tuple(active),
      skipped_packs=tuple(skipped),
      ticket_files=norm_files,
      ticket_languages=ticket_langs,
      is_noop=False,
  )


def validate_configured_packs_for_target15(
    *,
    workspace_dir: Optional[str] = None,
    state_dir: Optional[Union[str, os.PathLike]] = None,
    context: Optional[PathContext] = None,
    env: Optional[Mapping[str, str]] = None,
) -> PackDiscoveryResult:
  """Validates all configured Scar Pack manifests fail-fast during Target 15.

  Executes the fast no-op path when zero packs are configured, and raises
  ``PackValidationError`` on missing files, unknown pack IDs, invalid schema
  fields, or invalid ``watchlist`` entries.

  Args:
    workspace_dir: Optional project repository root directory.
    state_dir: Optional ``.workflow/state`` directory containing
      ``ticket_packs.json``.
    context: Optional bundled ``PathContext`` overriding ``workspace_dir``.
    env: Optional environment mapping override for config resolution.

  Returns:
    Validated ``PackDiscoveryResult`` (with ``is_noop=True`` when unconfigured).

  Raises:
    PackValidationError: If any configured pack fails validation.
  """
  ctx = resolve_path_context(context, workspace_dir=workspace_dir)
  discovery = resolve_stacked_packs(state_dir=state_dir, context=ctx, env=env)
  if discovery.is_noop:
    return discovery

  from lib.packs.mounting import (
      validate_pack_scars_parity,
      validate_pack_semgrep_rules_for_target15,
  )

  eff_ws = (
      safe_abspath(expand_user_path(ctx.workspace_dir, home_dir=ctx.home_dir))
      if ctx.workspace_dir
      else None
  )
  for pack in discovery.stacked_packs:
    validate_pack_scars_parity(pack.pack_dir, pack_id=pack.manifest.id)
    validate_pack_semgrep_rules_for_target15(
        pack, repo_root=eff_ws, env=env
    )
  return discovery
