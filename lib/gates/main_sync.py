"""Upstream origin/main divergence inspection and 3-way merge-tree gate (GH-274).

Provides non-destructive upstream sync inspection using an ephemeral Git index
(``lib.git_index.ephemeral_git_index``) and deterministic gate decision
evaluation for ``main-sync`` and state-machine transitions.
"""

from dataclasses import dataclass, field
import os
import re
import subprocess
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Set, Tuple

from lib.config import resolve_workflow_config
from lib.config.normalizers import (
    _normalize_repo_artifact_path,
    _normalize_single_line_cmd,
)
from lib.git_index import ephemeral_git_index
from lib.reflex import GateFailure

_MERGE_TREE_STAGE_RE = re.compile(
    r"^  (base|our|their)\s+(\d+)\s+([0-9a-f]+)\s+(.+)$"
)
_MERGE_TREE_HEADER_RE = re.compile(
    r"^(?:changed in both|added in both|removed in local|removed in remote|"
    r"merged|added in local|added in remote|removed in both)$"
)
_BINARY_MERGE_CONFLICT_RE = re.compile(
    r"Cannot merge binary files:\s*(.+?)(?:\s+\(\.our vs\. \.their\))?\s*$"
)


@dataclass(frozen=True)
class MainSyncDecision:
  """Structured decision produced by ``evaluate_main_sync_gate``.

  Attributes:
    ok: True when the gate passes (exit 0); False when a Vector 4 Reflex fails.
    sync: Raw upstream sync dictionary from ``inspect_main_sync``.
    notice: Optional human-readable stdout warning/notice line for text mode.
    failure: Populated ``GateFailure`` when ``ok`` is False; ``None`` otherwise.
  """

  ok: bool
  sync: Dict[str, Any]
  notice: str = ""
  failure: Optional[GateFailure] = None


@dataclass(frozen=True)
class DeterministicArtifactSpec:
  """Immutable specification for one declared deterministic generated artifact.

  Attributes:
    path: Normalized repository-relative POSIX path to the generated artifact.
    rebuild_cmd: Optional single-line command to rebuild the artifact during
      conflict resolution.
    verify_cmd: Required single-line command that exits 0 to prove artifact
      parity without mutating the workspace.
  """

  path: str
  rebuild_cmd: str = ""
  verify_cmd: str = ""

  @classmethod
  def from_dict(cls, data: Any) -> Optional["DeterministicArtifactSpec"]:
    """Constructs a validated ``DeterministicArtifactSpec`` from a mapping.

    Args:
      data: Candidate configuration mapping containing ``path``, optional
        ``rebuildCmd`` / ``rebuild_cmd``, and required ``verifyCmd`` /
        ``verify_cmd``.

    Returns:
      Immutable ``DeterministicArtifactSpec`` when valid, or ``None`` when
      malformed, escaping, or missing a non-empty verifier command.
    """
    if isinstance(data, cls):
      norm_path = _normalize_repo_artifact_path(data.path)
      verify_cmd = _normalize_single_line_cmd(data.verify_cmd)
      rebuild_cmd = _normalize_single_line_cmd(data.rebuild_cmd)
      if not norm_path or not verify_cmd or rebuild_cmd is None:
        return None
      return cls(path=norm_path, rebuild_cmd=rebuild_cmd, verify_cmd=verify_cmd)
    if not isinstance(data, Mapping):
      return None
    norm_path = _normalize_repo_artifact_path(data.get("path"))
    if not norm_path:
      return None
    raw_verify = data.get("verifyCmd", data.get("verify_cmd"))
    verify_cmd = _normalize_single_line_cmd(raw_verify)
    if not verify_cmd:
      return None
    raw_rebuild = data.get("rebuildCmd", data.get("rebuild_cmd"))
    rebuild_cmd = _normalize_single_line_cmd(raw_rebuild)
    if rebuild_cmd is None:
      return None
    return cls(path=norm_path, rebuild_cmd=rebuild_cmd, verify_cmd=verify_cmd)

  def to_dict(self) -> Dict[str, str]:
    """Serializes this artifact spec into camelCase config dictionary keys.

    Returns:
      Dictionary containing ``path``, ``rebuildCmd``, and ``verifyCmd``.
    """
    return {
        "path": self.path,
        "rebuildCmd": self.rebuild_cmd,
        "verifyCmd": self.verify_cmd,
    }


@dataclass(frozen=True)
class ArtifactConflictClassification:
  """Classification of conflicting paths against declared deterministic artifacts.

  Attributes:
    artifact_only: True only when at least one conflict exists and every
      conflicting path matches a declared deterministic artifact with a
      non-empty ``verify_cmd``.
    matched_artifacts: Sorted tuple of matched ``DeterministicArtifactSpec``
      entries.
    non_artifact_conflicts: Sorted tuple of conflicting paths not covered by
      declared deterministic artifacts.
  """

  artifact_only: bool
  matched_artifacts: Tuple[DeterministicArtifactSpec, ...] = ()
  non_artifact_conflicts: Tuple[str, ...] = ()


MECHANICAL_AUTOPILOT_CONFLICT_FILES = frozenset({
    "CHANGELOG.md",
    "changelog.md",
    ".workflow/history.json",
    ".workflow/history.md",
})


@dataclass(frozen=True)
class AutopilotConflictClassification:
  """Classification of upstream rebase conflicts for Post-Commit Autopilot (GH-590).

  Attributes:
    is_mechanical: True only when at least one conflict exists and every
      conflicting path is either a declared deterministic artifact or a
      canonical mechanical metadata file (``CHANGELOG.md``,
      ``.workflow/history.json``, ``.workflow/history.md``).
    artifact_only: True when every conflicting path is a declared deterministic
      artifact with a valid verifier.
    mechanical_files: Sorted tuple of conflicting paths classified as mechanical.
    complex_files: Sorted tuple of conflicting paths requiring human review.
    matched_artifacts: Sorted tuple of matched ``DeterministicArtifactSpec``
      entries.
  """

  is_mechanical: bool
  artifact_only: bool = False
  mechanical_files: Tuple[str, ...] = ()
  complex_files: Tuple[str, ...] = ()
  matched_artifacts: Tuple[DeterministicArtifactSpec, ...] = ()


def classify_autopilot_rebase_conflicts(
    conflicting_files: Sequence[str],
    configured_artifacts: Sequence[Any] = (),
) -> AutopilotConflictClassification:
  """Classifies rebase conflict paths as mechanical or complex under autopilot.

  Args:
    conflicting_files: Repository-relative conflicting file paths reported by
      3-way ``git merge-tree`` or Git unmerged index state.
    configured_artifacts: Optional sequence of declared
      ``sync.deterministicArtifacts`` entries.

  Returns:
    Immutable ``AutopilotConflictClassification`` failing closed
    (``is_mechanical=False``) whenever any non-mechanical file conflicts or the
    conflict list is empty.
  """
  artifact_cls = classify_artifact_only_conflicts(
      conflicting_files, configured_artifacts
  )
  cleaned: List[str] = []
  seen = set()
  for raw_path in conflicting_files or ():
    if not isinstance(raw_path, str):
      continue
    stripped = raw_path.strip()
    if not stripped:
      continue
    norm = _normalize_repo_artifact_path(stripped) or stripped
    if norm not in seen:
      seen.add(norm)
      cleaned.append(norm)

  if not cleaned:
    return AutopilotConflictClassification(is_mechanical=False)

  artifact_paths = {spec.path for spec in artifact_cls.matched_artifacts}
  mechanical: List[str] = []
  complex_paths: List[str] = []
  for path in sorted(cleaned):
    if path in artifact_paths or path in MECHANICAL_AUTOPILOT_CONFLICT_FILES:
      mechanical.append(path)
    else:
      complex_paths.append(path)

  return AutopilotConflictClassification(
      is_mechanical=bool(mechanical) and not complex_paths,
      artifact_only=artifact_cls.artifact_only,
      mechanical_files=tuple(mechanical),
      complex_files=tuple(complex_paths),
      matched_artifacts=artifact_cls.matched_artifacts,
  )


def load_configured_deterministic_artifacts(
    repo_root: str,
) -> Tuple[DeterministicArtifactSpec, ...]:
  """Loads validated ``sync.deterministicArtifacts`` specs for ``repo_root``.

  Args:
    repo_root: Workspace Git repository root directory.

  Returns:
    Ordered tuple of validated ``DeterministicArtifactSpec`` objects.
  """
  if not repo_root or not os.path.isdir(repo_root):
    return ()
  cfg = resolve_workflow_config(workspace_dir=repo_root)
  sync_cfg = cfg.get("sync") if isinstance(cfg, dict) else None
  raw_list = (
      sync_cfg.get("deterministicArtifacts")
      if isinstance(sync_cfg, dict)
      else None
  )
  if not isinstance(raw_list, list):
    return ()
  order: List[str] = []
  by_path: Dict[str, DeterministicArtifactSpec] = {}
  for item in raw_list:
    spec = DeterministicArtifactSpec.from_dict(item)
    if spec is None:
      continue
    if spec.path not in by_path:
      order.append(spec.path)
    by_path[spec.path] = spec
  return tuple(by_path[p] for p in order)


def classify_artifact_only_conflicts(
    conflicting_files: Sequence[str],
    configured_artifacts: Sequence[Any],
) -> ArtifactConflictClassification:
  """Classifies conflicting file paths against declared deterministic artifacts.

  Args:
    conflicting_files: Repository-relative conflicting file paths reported by
      3-way ``git merge-tree``.
    configured_artifacts: Declared deterministic artifact dicts or
      ``DeterministicArtifactSpec`` instances.

  Returns:
    ``ArtifactConflictClassification`` with ``artifact_only=True`` strictly when
    ``conflicting_files`` is non-empty and every conflicting path matches a
    validated deterministic artifact.
  """
  cleaned_conflicts: List[str] = []
  seen_conflicts = set()
  for raw_path in conflicting_files or ():
    if not isinstance(raw_path, str):
      continue
    stripped = raw_path.strip()
    if not stripped:
      continue
    norm = _normalize_repo_artifact_path(stripped) or stripped
    if norm not in seen_conflicts:
      seen_conflicts.add(norm)
      cleaned_conflicts.append(norm)

  if not cleaned_conflicts:
    return ArtifactConflictClassification(artifact_only=False)

  artifact_map: Dict[str, DeterministicArtifactSpec] = {}
  for item in configured_artifacts or ():
    spec = DeterministicArtifactSpec.from_dict(item)
    if spec is not None:
      artifact_map[spec.path] = spec

  matched: List[DeterministicArtifactSpec] = []
  non_artifacts: List[str] = []
  for path in sorted(cleaned_conflicts):
    spec = artifact_map.get(path)
    if spec is not None:
      matched.append(spec)
    else:
      non_artifacts.append(path)

  return ArtifactConflictClassification(
      artifact_only=bool(matched) and not non_artifacts,
      matched_artifacts=tuple(matched),
      non_artifact_conflicts=tuple(non_artifacts),
  )


def _no_remote_sync_result() -> Dict[str, Any]:
  """Returns the default sync payload when no upstream origin/main ref exists."""
  return {
      "status": "NO_REMOTE",
      "upstream_ref": None,
      "head_sha": None,
      "upstream_sha": None,
      "merge_base": None,
      "ahead_count": 0,
      "behind_count": 0,
      "has_conflicts": False,
      "conflicting_files": [],
      "artifact_only_conflict": False,
      "conflicting_artifacts": [],
      "non_artifact_conflicts": [],
      "working_tree_dirty": False,
  }


def _run_repo_git(
    repo_root: str,
    *git_args: str,
    timeout: int = 10,
    env: Optional[Dict[str, str]] = None,
) -> subprocess.CompletedProcess:
  """Runs a Git subprocess inside ``repo_root`` without raising on failure."""
  try:
    return subprocess.run(
        ["git", *git_args],
        cwd=repo_root,
        env=env,
        capture_output=True,
        text=True,
        errors="replace",
        check=False,
        timeout=timeout,
    )
  except (subprocess.SubprocessError, OSError) as exc:
    return subprocess.CompletedProcess(
        args=["git", *git_args],
        returncode=128,
        stdout="",
        stderr=str(exc),
    )


def _resolve_upstream_main_branch(repo_root: str) -> Optional[str]:
  """Resolves the default upstream branch name ('main' or 'master') on origin."""
  sym_proc = _run_repo_git(
      repo_root, "symbolic-ref", "-q", "--short", "refs/remotes/origin/HEAD"
  )
  if sym_proc.returncode == 0:
    sym_ref = (sym_proc.stdout or "").strip()
    if sym_ref.startswith("origin/"):
      branch = sym_ref.split("/", 1)[1].strip()
      if branch:
        return branch

  for candidate in ("main", "master"):
    ver_proc = _run_repo_git(
        repo_root, "rev-parse", "--verify", "-q", f"refs/remotes/origin/{candidate}"
    )
    if ver_proc.returncode == 0:
      return candidate
  return None


def _parse_merge_tree_conflicts(
    merge_tree_stdout: str, merge_tree_stderr: str = ""
) -> List[str]:
  """Extracts sorted conflicting file paths from 3-way git merge-tree output."""
  conflicts: List[str] = []
  current_header = ""
  current_paths: List[str] = []
  current_stages: Dict[str, Tuple[str, str]] = {}
  current_has_conflict_marker = False

  def _flush_block() -> None:
    if not current_header or not current_paths:
      return
    base_entry = current_stages.get("base")
    our_entry = current_stages.get("our")
    their_entry = current_stages.get("their")
    is_delete_conflict = False
    if current_header == "removed in remote":
      is_delete_conflict = (
          base_entry is None or our_entry is None or our_entry != base_entry
      )
    elif current_header == "removed in local":
      is_delete_conflict = (
          base_entry is None or their_entry is None or their_entry != base_entry
      )
    elif current_header == "added in both":
      is_delete_conflict = (
          our_entry is None or their_entry is None or our_entry != their_entry
      )
    if current_has_conflict_marker or is_delete_conflict:
      for path in current_paths:
        if path not in conflicts:
          conflicts.append(path)

  for line in (merge_tree_stdout or "").splitlines():
    if _MERGE_TREE_HEADER_RE.match(line):
      _flush_block()
      current_header = line.strip()
      current_paths = []
      current_stages = {}
      current_has_conflict_marker = False
      continue

    m_stage = _MERGE_TREE_STAGE_RE.match(line)
    if m_stage:
      stage_role = m_stage.group(1)
      mode = m_stage.group(2)
      sha = m_stage.group(3)
      path = m_stage.group(4).strip()
      current_stages[stage_role] = (mode, sha)
      if path and path not in current_paths:
        current_paths.append(path)
      continue

    if line.startswith("+<<<<<<<") or "Cannot merge binary files" in line:
      current_has_conflict_marker = True

  _flush_block()
  for line in (merge_tree_stderr or "").splitlines():
    m_bin = _BINARY_MERGE_CONFLICT_RE.search(line)
    if m_bin:
      path = m_bin.group(1).strip()
      if path and path not in conflicts:
        conflicts.append(path)
  return sorted(conflicts)


def inspect_main_sync(
    repo_root: str,
    ephemeral_index_fn: Optional[Callable[..., Any]] = None,
) -> Dict[str, Any]:
  """Inspects local upstream origin/main divergence and 3-way merge-tree conflicts without fetching.

  Uses an ephemeral ``GIT_INDEX_FILE`` seeded via native Git plumbing when
  unstaged or staged tracked changes exist so ``.git/index``,
  ``.git/sharedindex.*``, ``HEAD``, and ``.workflow/state/approved_tree.txt``
  are never mutated.

  Args:
    repo_root: Workspace Git repository root directory.
    ephemeral_index_fn: Optional context-manager factory overriding
      ``ephemeral_git_index`` for dependency injection and monkeypatch parity.

  Returns:
    Dictionary describing upstream sync status, ahead/behind counts, conflict
    state, conflicting file paths, and working tree cleanliness.
  """
  if not repo_root or not os.path.isdir(repo_root):
    return _no_remote_sync_result()

  origin_proc = _run_repo_git(repo_root, "remote", "get-url", "origin")
  if origin_proc.returncode != 0 or not (origin_proc.stdout or "").strip():
    return _no_remote_sync_result()

  branch = _resolve_upstream_main_branch(repo_root)
  if not branch:
    return _no_remote_sync_result()

  upstream_ref = f"origin/{branch}"
  ver_upstream = _run_repo_git(
      repo_root, "rev-parse", "--verify", "-q", f"refs/remotes/{upstream_ref}"
  )
  if ver_upstream.returncode != 0:
    return _no_remote_sync_result()
  upstream_sha = (ver_upstream.stdout or "").strip() or None

  ver_head = _run_repo_git(repo_root, "rev-parse", "--verify", "-q", "HEAD")
  if ver_head.returncode != 0:
    return _no_remote_sync_result()
  head_sha = (ver_head.stdout or "").strip() or None

  status_proc = _run_repo_git(
      repo_root, "--no-optional-locks", "status", "--porcelain"
  )
  status_lines = [
      ln for ln in (status_proc.stdout or "").splitlines() if ln.strip()
  ]
  working_tree_dirty = bool(status_lines)
  has_tracked_changes = any(not ln.startswith("??") for ln in status_lines)

  rev_proc = _run_repo_git(
      repo_root, "rev-list", "--left-right", "--count", f"HEAD...{upstream_ref}"
  )
  ahead_count = 0
  behind_count = 0
  if rev_proc.returncode == 0:
    parts = (rev_proc.stdout or "").strip().split()
    if len(parts) == 2:
      try:
        ahead_count = int(parts[0])
        behind_count = int(parts[1])
      except ValueError:
        ahead_count = 0
        behind_count = 0

  if behind_count == 0:
    return {
        "status": "UP_TO_DATE",
        "upstream_ref": upstream_ref,
        "head_sha": head_sha,
        "upstream_sha": upstream_sha,
        "merge_base": upstream_sha,
        "ahead_count": ahead_count,
        "behind_count": 0,
        "has_conflicts": False,
        "conflicting_files": [],
        "artifact_only_conflict": False,
        "conflicting_artifacts": [],
        "non_artifact_conflicts": [],
        "working_tree_dirty": working_tree_dirty,
    }

  mb_proc = _run_repo_git(repo_root, "merge-base", "HEAD", upstream_ref)
  merge_base = (mb_proc.stdout or "").strip() if mb_proc.returncode == 0 else ""
  if not merge_base:
    return {
        "status": "BEHIND_CLEAN",
        "upstream_ref": upstream_ref,
        "head_sha": head_sha,
        "upstream_sha": upstream_sha,
        "merge_base": None,
        "ahead_count": ahead_count,
        "behind_count": behind_count,
        "has_conflicts": False,
        "conflicting_files": [],
        "artifact_only_conflict": False,
        "conflicting_artifacts": [],
        "non_artifact_conflicts": [],
        "working_tree_dirty": working_tree_dirty,
    }

  index_ctx_factory = (
      ephemeral_index_fn if ephemeral_index_fn is not None else ephemeral_git_index
  )
  local_tree = "HEAD"
  if has_tracked_changes:
    try:
      with index_ctx_factory(repo_root, timeout=10) as env:
        add_proc = _run_repo_git(
            repo_root, "-c", "core.splitIndex=false", "add", "-u", env=env
        )
        if add_proc.returncode == 0:
          wt_proc = _run_repo_git(
              repo_root, "-c", "core.splitIndex=false", "write-tree", env=env
          )
          wt_sha = (wt_proc.stdout or "").strip()
          if wt_proc.returncode == 0 and wt_sha:
            local_tree = wt_sha
    except (RuntimeError, OSError):
      local_tree = "HEAD"

  mt_proc = _run_repo_git(
      repo_root, "merge-tree", merge_base, local_tree, upstream_ref
  )
  conflicting_files = _parse_merge_tree_conflicts(
      mt_proc.stdout or "", mt_proc.stderr or ""
  )
  has_conflicts = bool(conflicting_files)
  classification = (
      classify_artifact_only_conflicts(
          conflicting_files, load_configured_deterministic_artifacts(repo_root)
      )
      if has_conflicts
      else ArtifactConflictClassification(artifact_only=False)
  )
  return {
      "status": "CONFLICT" if has_conflicts else "BEHIND_CLEAN",
      "upstream_ref": upstream_ref,
      "head_sha": head_sha,
      "upstream_sha": upstream_sha,
      "merge_base": merge_base,
      "ahead_count": ahead_count,
      "behind_count": behind_count,
      "has_conflicts": has_conflicts,
      "conflicting_files": conflicting_files,
      "artifact_only_conflict": classification.artifact_only,
      "conflicting_artifacts": [
          spec.to_dict() for spec in classification.matched_artifacts
      ],
      "non_artifact_conflicts": list(classification.non_artifact_conflicts),
      "working_tree_dirty": working_tree_dirty,
  }


def fetch_and_inspect_main_sync(
    repo_root: str,
    inspect_fn: Optional[Callable[[str], Dict[str, Any]]] = None,
) -> Dict[str, Any]:
  """Fetches origin's default branch and inspects upstream divergence and 3-way merge conflicts.

  Args:
    repo_root: Workspace Git repository root directory.
    inspect_fn: Optional inspection callable overriding ``inspect_main_sync``.

  Returns:
    Dictionary returned by ``inspect_fn`` (or ``inspect_main_sync``) after
    refreshing the remote-tracking ref.
  """
  if not repo_root or not os.path.isdir(repo_root):
    return _no_remote_sync_result()

  origin_proc = _run_repo_git(repo_root, "remote", "get-url", "origin")
  if origin_proc.returncode != 0 or not (origin_proc.stdout or "").strip():
    return _no_remote_sync_result()

  branch = _resolve_upstream_main_branch(repo_root)
  if branch:
    _run_repo_git(repo_root, "fetch", "-q", "origin", branch, timeout=10)
  else:
    for candidate in ("main", "master"):
      fetch_proc = _run_repo_git(
          repo_root, "fetch", "-q", "origin", candidate, timeout=10
      )
      if fetch_proc.returncode == 0:
        break

  runner = inspect_fn if inspect_fn is not None else inspect_main_sync
  return runner(repo_root)


_VALID_INTEGRATION_MODES = frozenset({"rebase", "merge"})
_VALID_CONFLICT_KINDS = frozenset({"textual", "semantic"})


def format_upstream_conflict_reflex(
    upstream_ref: str,
    conflicting_files: Sequence[str] = (),
    *,
    integration_mode: str = "rebase",
    conflict_kind: str = "textual",
) -> str:
  """Formats the uniform workflow-wide upstream merge-conflict reflex (GH-326).

  Applies the same supervisor conflict-inspection, complexity-gating,
  operator planning-prompt, regression verification, Merkle tree re-lock, and
  Target 40 critic re-audit sequence across all workflow targets while
  preserving target-appropriate Git integration commands (rebase before PR,
  forward merge on open PR per SCAR-GIT-0018).

  Args:
    upstream_ref: Upstream tracking branch reference (for example
      ``origin/main``).
    conflicting_files: Optional sequence of conflicting repository-relative
      file paths.
    integration_mode: Target integration mode, either ``"rebase"`` (pre-PR
      targets) or ``"merge"`` (open-PR targets T70, T75, T80).
    conflict_kind: Conflict classification, either ``"textual"`` (3-way merge
      conflict markers) or ``"semantic"`` (trial-merge test failure).

  Returns:
    Deterministic Vector 4 Reflex instruction string.

  Raises:
    ValueError: When ``integration_mode`` or ``conflict_kind`` is unsupported.
  """
  if integration_mode not in _VALID_INTEGRATION_MODES:
    raise ValueError(
        f"Unsupported integration_mode '{integration_mode}'; expected one of"
        f" {sorted(_VALID_INTEGRATION_MODES)}."
    )
  if conflict_kind not in _VALID_CONFLICT_KINDS:
    raise ValueError(
        f"Unsupported conflict_kind '{conflict_kind}'; expected one of"
        f" {sorted(_VALID_CONFLICT_KINDS)}."
    )

  upstream = (upstream_ref or "").strip() or "origin/main"
  cleaned_files = [
      str(path).strip() for path in (conflicting_files or ()) if str(path).strip()
  ]
  files_clause = f" ({', '.join(cleaned_files)})" if cleaned_files else ""

  if conflict_kind == "semantic":
    inspect_step = (
        f"Inspect the upstream commit summary (git log --oneline --stat"
        f" HEAD..{upstream}), failing trial-merge test output, and conflicting"
        f" hunks{files_clause} before dispatching tdd-worker."
    )
  else:
    inspect_step = (
        f"Inspect the upstream commit summary (git log --oneline --stat"
        f" HEAD..{upstream}) and conflicting hunks{files_clause} before"
        " dispatching tdd-worker."
    )

  if integration_mode == "rebase":
    integration_step = (
        f"For uncommitted pre-Target-50 edits, run 'make -f"
        f" .workflow/state/Makefile prepare-sync' to persist pending review"
        f" actions, create an operator-approved 'wip(sync):' checkpoint"
        f" commit, request explicit operator approval for 'git rebase"
        f" {upstream}', and run 'make -f .workflow/state/Makefile"
        f" complete-sync' to route back to Target 20 or Target 30."
        f" Otherwise request explicit operator approval for 'git rebase"
        f" {upstream}'."
    )
  else:
    if upstream.startswith("origin/") and len(upstream) > len("origin/"):
      fetch_branch = upstream.split("/", 1)[1]
      merge_cmd = f"git fetch origin {fetch_branch} && git merge {upstream}"
    else:
      merge_cmd = f"git fetch origin && git merge {upstream}"
    integration_step = f"Request explicit operator approval for '{merge_cmd}'."

  return (
      "Stop tool calls without altering Git state (SCAR-GIT-0025)."
      f" {inspect_step}"
      " Classify conflicts as trivial/mechanical or complex/semantic and"
      " report affected hunks and trade-offs to the operator."
      " For complex conflicts, prompt the operator whether to draft and"
      " approve a conflict-resolution plan or revise 20_plan.md at Target 20"
      " before dispatching tdd-worker."
      f" {integration_step}"
      " After resolving conflicts, run verify-regression, re-lock"
      " .workflow/state/approved_tree.txt (SCAR-GIT-0023), run make test-static,"
      " and re-run Target 40 adversarial review via adversarial-critic with"
      " skills/makeflow/references/04_six_pillars_adversarial_review.md"
      " (SCAR-PROC-0105)."
  )


def format_artifact_conflict_reflex(
    upstream_ref: str,
    matched_artifacts: Sequence[DeterministicArtifactSpec],
    *,
    integration_mode: str = "rebase",
) -> str:
  """Formats the deterministic generated-artifact conflict fast-path reflex (GH-506).

  Preserves ``SCAR-GIT-0025`` non-destructive halt and ``SCAR-GIT-0018`` open-PR
  forward merge rules while guiding operators through rebuilding declared
  deterministic artifacts and running ``relock-artifacts`` for verified in-place
  ``approved_tree.txt`` re-lock without Target 40 critic re-audit.

  Args:
    upstream_ref: Upstream tracking branch reference (for example
      ``origin/main``).
    matched_artifacts: Non-empty sequence of matched
      ``DeterministicArtifactSpec`` objects.
    integration_mode: Target integration mode, either ``"rebase"`` (pre-PR
      targets) or ``"merge"`` (open-PR targets T70, T75, T80).

  Returns:
    Deterministic Vector 4 Reflex instruction string for artifact-only conflicts.

  Raises:
    ValueError: When ``integration_mode`` is unsupported.
  """
  if integration_mode not in _VALID_INTEGRATION_MODES:
    raise ValueError(
        f"Unsupported integration_mode '{integration_mode}'; expected one of"
        f" {sorted(_VALID_INTEGRATION_MODES)}."
    )
  upstream = (upstream_ref or "").strip() or "origin/main"
  paths_str = ", ".join(spec.path for spec in matched_artifacts) or "declared artifacts"
  verify_cmds = ", ".join(
      f"'{spec.verify_cmd}'" for spec in matched_artifacts if spec.verify_cmd
  )
  rebuild_cmds = [
      f"'{spec.rebuild_cmd}'" for spec in matched_artifacts if spec.rebuild_cmd
  ]
  rebuild_clause = (
      "run 'make -f .workflow/state/Makefile rebuild-artifacts'"
      f" (configured rebuildCmd: {', '.join(rebuild_cmds)})"
      if rebuild_cmds
      else "rebuild the conflicting generated artifact(s)"
  )
  if integration_mode == "rebase":
    integration_step = (
        f"Request explicit operator approval for 'git rebase {upstream}'."
    )
    finish_step = (
        "stage the rebuilt artifact(s) with 'git add', finish with"
        " operator-approved 'git rebase --continue'"
    )
  else:
    if upstream.startswith("origin/") and len(upstream) > len("origin/"):
      fetch_branch = upstream.split("/", 1)[1]
      merge_cmd = f"git fetch origin {fetch_branch} && git merge {upstream}"
    else:
      merge_cmd = f"git fetch origin && git merge {upstream}"
    integration_step = (
        f"Request explicit operator approval for '{merge_cmd}' (SCAR-GIT-0018)."
    )
    finish_step = (
        "stage the rebuilt artifact(s) with 'git add', finish the merge with"
        " 'GIT_EDITOR=true git merge --continue'"
    )

  return (
      "Stop tool calls without altering Git state (SCAR-GIT-0025)."
      f" Deterministic generated-artifact conflict fast path detected for [{paths_str}]."
      f" {integration_step}"
      f" During conflict resolution, {rebuild_clause}, {finish_step}, and run"
      " 'make -f .workflow/state/Makefile relock-artifacts' to verify"
      " artifact-only conflicts, zero non-artifact blob drift, passing"
      f" verifyCmd ({verify_cmds}), and verify-regression, then re-lock"
      " .workflow/state/approved_tree.txt in place without Target 40"
      " adversarial-critic re-audit."
      " If any non-artifact file conflicts, any non-artifact blob drifts, or"
      " any verifier fails, fall back to full SCAR-GIT-0020 and SCAR-GIT-0023"
      " Target 40 adversarial-critic re-audit."
  )


def evaluate_main_sync_gate(
    sync: Dict[str, Any],
    *,
    fail_on_behind: bool = False,
    allow_conflict: bool = False,
    deterministic_artifacts: Optional[Sequence[Any]] = None,
    integration_mode: str = "rebase",
) -> MainSyncDecision:
  """Evaluates an upstream main sync payload against gate policy flags.

  Args:
    sync: Sync dictionary returned by ``inspect_main_sync`` or
      ``fetch_and_inspect_main_sync``.
    fail_on_behind: When True, fail with ``UPSTREAM_MAIN_BEHIND`` if the branch
      is behind upstream main even without merge conflicts.
    allow_conflict: When True, permit ``CONFLICT`` status with a warning line
      instead of failing.
    deterministic_artifacts: Optional sequence of declared deterministic
      artifact specs used to classify artifact-only conflicts.
    integration_mode: Target Git integration mode, either ``"rebase"`` (pre-PR
      targets) or ``"merge"`` (open-PR targets T70, T75, T80 per SCAR-GIT-0018).

  Returns:
    A ``MainSyncDecision`` capturing pass/fail state, optional stdout notice,
    and a populated ``GateFailure`` when ``ok`` is False.
  """
  status = sync.get("status", "NO_REMOTE")
  upstream_ref = sync.get("upstream_ref") or "origin/main"
  behind_count = sync.get("behind_count", 0)
  conflicting_files = sync.get("conflicting_files") or []

  if status == "CONFLICT":
    files_str = ", ".join(conflicting_files) or "unknown files"
    if allow_conflict:
      return MainSyncDecision(
          ok=True,
          sync=sync,
          notice=(
              f"MAIN_SYNC_WARNING: Proceeding with operator conflict override "
              f"against {upstream_ref} ({files_str})."
          ),
      )
    effective_artifacts: Sequence[Any] = (
        deterministic_artifacts
        if deterministic_artifacts is not None
        else (
            sync.get("conflicting_artifacts") or ()
            if sync.get("artifact_only_conflict") is True
            else ()
        )
    )
    classification = classify_artifact_only_conflicts(
        conflicting_files, effective_artifacts
    )
    reflex = (
        format_artifact_conflict_reflex(
            upstream_ref,
            classification.matched_artifacts,
            integration_mode=integration_mode,
        )
        if classification.artifact_only
        else format_upstream_conflict_reflex(
            upstream_ref,
            conflicting_files,
            integration_mode=integration_mode,
            conflict_kind="textual",
        )
    )
    return MainSyncDecision(
        ok=False,
        sync=sync,
        failure=GateFailure(
            scar_id="GIT-0020",
            code="UPSTREAM_MAIN_CONFLICT",
            trigger=(
                f"Branch conflicts with {upstream_ref} (behind by {behind_count} commit(s); "
                f"conflicting files: {files_str})."
            ),
            rejected=(
                "Advancing or pushing a branch with unresolved 3-way merge conflicts "
                "against upstream main."
            ),
            reflex=reflex,
        ),
    )

  if status == "BEHIND_CLEAN":
    if fail_on_behind:
      return MainSyncDecision(
          ok=False,
          sync=sync,
          failure=GateFailure(
              scar_id="GIT-0020",
              code="UPSTREAM_MAIN_BEHIND",
              trigger=(
                  f"Branch is behind {upstream_ref} by {behind_count} commit(s) "
                  "with 0 merge conflicts."
              ),
              rejected="Proceeding on a stale branch base when strict upstream sync is required.",
              reflex=(
                  "Ask the human operator whether to rebase onto origin/main (SCAR-GIT-0025) "
                  "before continuing."
              ),
          ),
      )
    return MainSyncDecision(
        ok=True,
        sync=sync,
        notice=(
            f"MAIN_SYNC_NOTICE: Branch is behind {upstream_ref} by {behind_count} "
            "commit(s) with 0 conflicts (BEHIND_CLEAN). For dirty overlapping"
            " trees, run 'make -f .workflow/state/Makefile prepare-sync' instead"
            " of blocked 'git stash push' (SCAR-GIT-0031)."
        ),
    )

  return MainSyncDecision(ok=True, sync=sync)


_GIT_OPERATION_MARKERS: Tuple[Tuple[str, str], ...] = (
    ("MERGE_HEAD", "merge"),
    ("rebase-merge", "rebase"),
    ("rebase-apply", "rebase"),
    ("CHERRY_PICK_HEAD", "cherry-pick"),
    ("REVERT_HEAD", "revert"),
)


@dataclass(frozen=True)
class PreRegressionSyncResult:
  """Structured outcome of pre-regression fast-forward evaluation (GH-702).

  Attributes:
    status: Upstream sync status (``NO_REMOTE``, ``UP_TO_DATE``,
      ``BEHIND_CLEAN``, or ``CONFLICT``).
    upstream_ref: Upstream remote tracking ref name (for example
      ``origin/main``) or ``None``.
    previous_head_sha: Git ``HEAD`` SHA before fast-forward (when applicable).
    synced_head_sha: Git ``HEAD`` SHA after fast-forward (when synced).
    upstream_sha: Resolved upstream commit SHA (when available).
    fast_forward_synced: True when ``git merge --ff-only`` advanced ``HEAD``.
    fast_forward_skip_reason: Machine-readable reason fast-forward was skipped,
      or ``None`` when synced or not needed.
    behind_count: Number of upstream commits ahead of ``HEAD``.
    ahead_count: Number of local commits ahead of upstream merge-base.
    overlapping_paths: Sorted tuple of dirty working-tree paths overlapping
      upstream changes.
    sync: Raw upstream sync dictionary from ``inspect_main_sync`` or
      ``fetch_and_inspect_main_sync``.
  """

  status: str
  upstream_ref: Optional[str] = None
  previous_head_sha: Optional[str] = None
  synced_head_sha: Optional[str] = None
  upstream_sha: Optional[str] = None
  fast_forward_synced: bool = False
  fast_forward_skip_reason: Optional[str] = None
  behind_count: int = 0
  ahead_count: int = 0
  overlapping_paths: Tuple[str, ...] = ()
  sync: Dict[str, Any] = field(default_factory=dict)


def _check_git_operation_in_progress(repo_root: str) -> Optional[str]:
  """Returns the active Git operation label if merge, rebase, cherry-pick, or revert is in progress."""
  for git_subpath, label in _GIT_OPERATION_MARKERS:
    proc = _run_repo_git(repo_root, "rev-parse", "--git-path", git_subpath)
    if proc.returncode != 0:
      continue
    raw_path = (proc.stdout or "").strip()
    if not raw_path:
      continue
    abs_path = (
        raw_path
        if os.path.isabs(raw_path)
        else os.path.join(repo_root, raw_path)
    )
    if os.path.exists(abs_path):
      return label
  return None


def _normalize_git_relpath(raw_path: str) -> str:
  """Normalizes a Git-reported repository-relative path to POSIX form."""
  return raw_path.replace("\\", "/").strip().strip("/")


def _list_dirty_working_tree_paths(
    repo_root: str,
) -> Tuple[Optional[Set[str]], Optional[str]]:
  """Lists modified, staged, renamed, and untracked paths via porcelain ``-z -uall``."""
  proc = _run_repo_git(
      repo_root,
      "--no-optional-locks",
      "status",
      "--porcelain=v1",
      "-z",
      "-uall",
  )
  if proc.returncode != 0:
    err = (proc.stderr or proc.stdout or f"exit {proc.returncode}").strip()
    return None, f"git status --porcelain failed: {err}"
  raw = proc.stdout or ""
  if not raw:
    return set(), None
  tokens = raw.split("\0")
  paths: Set[str] = set()
  idx = 0
  while idx < len(tokens):
    entry = tokens[idx]
    idx += 1
    if not entry:
      continue
    if len(entry) < 4:
      continue
    code = entry[:2]
    path_str = _normalize_git_relpath(entry[3:])
    if path_str:
      paths.add(path_str)
    if ("R" in code or "C" in code) and idx < len(tokens):
      orig_str = _normalize_git_relpath(tokens[idx])
      idx += 1
      if orig_str:
        paths.add(orig_str)
  return paths, None


def _list_upstream_changed_paths(
    repo_root: str, head_sha: str, upstream_sha: str
) -> Tuple[Optional[Set[str]], Optional[str]]:
  """Lists repository-relative paths changed between ``head_sha`` and ``upstream_sha``."""
  proc = _run_repo_git(
      repo_root,
      "diff",
      "--name-only",
      "-z",
      "--no-renames",
      f"{head_sha}..{upstream_sha}",
      "--",
  )
  if proc.returncode != 0:
    err = (proc.stderr or proc.stdout or f"exit {proc.returncode}").strip()
    return None, f"git diff --name-only failed: {err}"
  paths: Set[str] = set()
  for token in (proc.stdout or "").split("\0"):
    cleaned = _normalize_git_relpath(token)
    if cleaned:
      paths.add(cleaned)
  return paths, None


def _find_overlapping_paths(
    dirty_paths: Set[str], upstream_paths: Set[str]
) -> Tuple[str, ...]:
  """Returns sorted dirty paths that match or collide by prefix with upstream paths."""
  if not dirty_paths or not upstream_paths:
    return ()
  overlaps: Set[str] = set()
  for dirty in dirty_paths:
    if dirty in upstream_paths:
      overlaps.add(dirty)
      continue
    dirty_prefix = dirty + "/"
    for up in upstream_paths:
      if up.startswith(dirty_prefix) or dirty.startswith(up + "/"):
        overlaps.add(dirty)
        break
  return tuple(sorted(overlaps))


def try_fast_forward_before_regression(
    repo_root: str,
    *,
    auto_fast_forward: bool = True,
    no_fetch: bool = False,
    sync: Optional[Dict[str, Any]] = None,
) -> PreRegressionSyncResult:
  """Inspects upstream sync and safely fast-forwards disjoint ``BEHIND_CLEAN`` trees.

  Runs ``git -c core.hooksPath=/dev/null merge --ff-only <upstream_ref>`` only
  when every precondition holds: ``auto_fast_forward`` is True, sync status is
  ``BEHIND_CLEAN`` with ``behind_count > 0``, ``ahead_count == 0``, no Git
  merge/rebase/cherry-pick/revert operation is in progress, and zero paths in
  ``git diff --name-only HEAD..<upstream_ref>`` overlap with dirty or untracked
  paths from ``git status --porcelain``. Never passes ``--autostash``, never
  rebases, and never creates a merge commit (``SCAR-GIT-0025``).

  Args:
    repo_root: Workspace Git repository root directory.
    auto_fast_forward: True when ``sync.autoFastForwardBeforeRegression`` is
      enabled.
    no_fetch: When True, inspects local remote-tracking refs without running
      ``git fetch``.
    sync: Optional pre-computed sync dictionary from ``inspect_main_sync`` or
      ``fetch_and_inspect_main_sync``.

  Returns:
    ``PreRegressionSyncResult`` capturing status, SHAs, fast-forward outcome,
    skip reason, and overlapping paths.
  """
  eff_sync = (
      sync
      if sync is not None
      else (
          inspect_main_sync(repo_root)
          if no_fetch
          else fetch_and_inspect_main_sync(repo_root)
      )
  )
  status = str(eff_sync.get("status") or "NO_REMOTE")
  upstream_ref = eff_sync.get("upstream_ref")
  head_sha = eff_sync.get("head_sha")
  upstream_sha = eff_sync.get("upstream_sha")
  behind_count = int(eff_sync.get("behind_count") or 0)
  ahead_count = int(eff_sync.get("ahead_count") or 0)

  if status in ("NO_REMOTE", "UP_TO_DATE") or behind_count <= 0:
    return PreRegressionSyncResult(
        status=status,
        upstream_ref=upstream_ref,
        upstream_sha=upstream_sha,
        behind_count=behind_count,
        ahead_count=ahead_count,
        sync=eff_sync,
    )

  if status == "CONFLICT":
    return PreRegressionSyncResult(
        status="CONFLICT",
        upstream_ref=upstream_ref,
        previous_head_sha=head_sha,
        upstream_sha=upstream_sha,
        behind_count=behind_count,
        ahead_count=ahead_count,
        sync=eff_sync,
    )

  def _skipped(
      reason: str, overlaps: Tuple[str, ...] = ()
  ) -> PreRegressionSyncResult:
    return PreRegressionSyncResult(
        status=status,
        upstream_ref=upstream_ref,
        previous_head_sha=head_sha,
        upstream_sha=upstream_sha,
        fast_forward_synced=False,
        fast_forward_skip_reason=reason,
        behind_count=behind_count,
        ahead_count=ahead_count,
        overlapping_paths=overlaps,
        sync=eff_sync,
    )

  if not auto_fast_forward:
    return _skipped("disabled_by_config")
  if ahead_count > 0:
    return _skipped("ahead_of_upstream")
  active_op = _check_git_operation_in_progress(repo_root)
  if active_op is not None:
    return _skipped(f"git_operation_in_progress:{active_op}")
  if (
      not head_sha
      or not upstream_sha
      or not isinstance(upstream_ref, str)
      or not upstream_ref.strip()
      or upstream_ref.strip().startswith("-")
  ):
    return _skipped("missing_git_refs")

  dirty_paths, dirty_err = _list_dirty_working_tree_paths(repo_root)
  if dirty_err is not None or dirty_paths is None:
    return _skipped("git_status_failed")

  upstream_paths, diff_err = _list_upstream_changed_paths(
      repo_root, head_sha, upstream_sha
  )
  if diff_err is not None or upstream_paths is None:
    return _skipped("git_diff_failed")

  overlaps = _find_overlapping_paths(dirty_paths, upstream_paths)
  if overlaps:
    return _skipped("dirty_overlap", overlaps=overlaps)

  ff_proc = _run_repo_git(
      repo_root,
      "-c",
      "core.hooksPath=/dev/null",
      "merge",
      "--ff-only",
      upstream_ref.strip(),
      timeout=30,
  )
  if ff_proc.returncode != 0:
    return _skipped("ff_merge_failed")

  new_head_proc = _run_repo_git(repo_root, "rev-parse", "--verify", "-q", "HEAD")
  synced_head_sha = (
      (new_head_proc.stdout or "").strip()
      if new_head_proc.returncode == 0
      else ""
  ) or upstream_sha
  return PreRegressionSyncResult(
      status=status,
      upstream_ref=upstream_ref,
      previous_head_sha=head_sha,
      synced_head_sha=synced_head_sha,
      upstream_sha=upstream_sha,
      fast_forward_synced=True,
      fast_forward_skip_reason=None,
      behind_count=behind_count,
      ahead_count=0,
      sync=eff_sync,
  )
