"""Deterministic generated-artifact conflict fast-path rebuild and re-lock gate (GH-506).

Persists pre-sync conflict snapshots in ``.workflow/state/artifact_sync_state.json``,
executes configured ``rebuildCmd`` entries safely during active artifact-only
merge or rebase conflicts (``rebuild-artifacts``), and verifies all four
cryptographic and runtime fast-path invariants before atomically re-locking
``.workflow/state/approved_tree.txt``, ``.workflow/state/approvals.json``, and
``.workflow/state/active_target.json`` in place (``relock-artifacts``).
"""

from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
import json
import os
import re
import subprocess
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from lib.active_state import ActiveStateStore, atomic_write_text
from lib.approval_state import ApprovalStateStore
from lib.config import sanitize_make_subprocess_env
from lib.gates.autopilot_gates import disarm_autopilot_if_armed
from lib.gates.main_sync import (
    DeterministicArtifactSpec,
    _parse_merge_tree_conflicts,
    classify_artifact_only_conflicts,
    load_configured_deterministic_artifacts,
)
from lib.git_index import ephemeral_git_index
from lib.reflex import GateFailure

ARTIFACT_SYNC_STATE_FILENAME = "artifact_sync_state.json"
APPROVED_TREE_FILENAME = "approved_tree.txt"
_HEX_SHA_RE = re.compile(r"^[0-9a-fA-F]{7,64}$")
_VALID_INTEGRATION_MODES = frozenset({"rebase", "merge"})
_OPEN_PR_TARGETS = frozenset({"T70", "T75", "T80"})
_UNMERGED_PORCELAIN_CODES = frozenset({"DD", "AU", "UD", "UA", "DU", "AA", "UU"})
_ACTIVE_GIT_OPERATION_PATHS = (
    "MERGE_HEAD",
    "rebase-merge",
    "rebase-apply",
)


@dataclass(frozen=True)
class ArtifactSyncSnapshot:
  """Immutable pre-sync conflict snapshot for deterministic artifact re-lock.

  Attributes:
    base_sha: Commit SHA of ``merge-base(HEAD, upstream_ref)`` captured before
      rebase or merge.
    approved_tree_sha: Locked Merkle tree SHA read from
      ``.workflow/state/approved_tree.txt`` before integration.
    upstream_ref: Upstream Git reference inspected (for example ``origin/main``).
    upstream_sha: Upstream commit SHA observed during pre-sync inspection.
    conflicting_files: Sorted tuple of conflicting deterministic artifact paths.
    integration_mode: Expected Git integration mode (``"rebase"`` or ``"merge"``).
    source_target: Workflow target active when the snapshot was captured.
    recorded_at: UTC ISO-8601 timestamp when the snapshot was written.
  """

  base_sha: str
  approved_tree_sha: str
  upstream_ref: str
  upstream_sha: str
  conflicting_files: Tuple[str, ...]
  integration_mode: str = "rebase"
  source_target: str = "T60"
  recorded_at: str = ""

  @classmethod
  def from_dict(cls, data: Any) -> Optional["ArtifactSyncSnapshot"]:
    """Deserializes and validates an ``ArtifactSyncSnapshot`` from a mapping.

    Args:
      data: Candidate JSON dictionary loaded from ``artifact_sync_state.json``.

    Returns:
      Validated ``ArtifactSyncSnapshot``, or ``None`` when malformed or missing
      required fields.
    """
    if not isinstance(data, Mapping):
      return None
    base_sha = str(data.get("baseSha") or "").strip()
    approved_tree_sha = str(data.get("approvedTreeSha") or "").strip()
    upstream_ref = str(data.get("upstreamRef") or "").strip()
    upstream_sha = str(data.get("upstreamSha") or "").strip()
    mode = str(data.get("integrationMode") or "rebase").strip().lower()
    source_target = str(data.get("sourceTarget") or "T60").strip() or "T60"
    recorded_at = str(data.get("recordedAt") or "").strip()
    raw_files = data.get("conflictingFiles")

    if (
        not _HEX_SHA_RE.match(base_sha)
        or not _HEX_SHA_RE.match(approved_tree_sha)
        or not upstream_ref
        or not _HEX_SHA_RE.match(upstream_sha)
        or mode not in _VALID_INTEGRATION_MODES
        or not isinstance(raw_files, list)
    ):
      return None

    files: List[str] = []
    for item in raw_files:
      if not isinstance(item, str) or not item.strip():
        return None
      norm = item.strip()
      if norm not in files:
        files.append(norm)
    if not files:
      return None

    return cls(
        base_sha=base_sha,
        approved_tree_sha=approved_tree_sha,
        upstream_ref=upstream_ref,
        upstream_sha=upstream_sha,
        conflicting_files=tuple(sorted(files)),
        integration_mode=mode,
        source_target=source_target,
        recorded_at=recorded_at,
    )

  def to_dict(self) -> Dict[str, Any]:
    """Serializes this snapshot into camelCase JSON fields.

    Returns:
      JSON-serializable dictionary for ``.workflow/state/artifact_sync_state.json``.
    """
    return {
        "approvedTreeSha": self.approved_tree_sha,
        "baseSha": self.base_sha,
        "conflictingFiles": list(self.conflicting_files),
        "integrationMode": self.integration_mode,
        "recordedAt": self.recorded_at,
        "sourceTarget": self.source_target,
        "upstreamRef": self.upstream_ref,
        "upstreamSha": self.upstream_sha,
    }


@dataclass(frozen=True)
class ArtifactRebuildRequest:
  """Typed request payload for ``run_rebuild_artifacts_gate``.

  Attributes:
    repo_root: Workspace Git repository root directory.
    timeout_seconds: Maximum wall-clock seconds allowed per ``rebuildCmd``.
  """

  repo_root: str
  timeout_seconds: int = 300


@dataclass(frozen=True)
class ArtifactRelockRequest:
  """Typed request payload for ``run_relock_artifacts_gate``.

  Attributes:
    repo_root: Workspace Git repository root directory.
    regression_cmd: Optional explicit regression command override.
    subproject: Optional subproject path for ``verify-regression``.
    timeout_seconds: Optional timeout override in seconds for verifiers and
      regression execution.
  """

  repo_root: str
  regression_cmd: str = ""
  subproject: str = ""
  timeout_seconds: Optional[float] = None


@dataclass(frozen=True)
class ArtifactGateOutcome:
  """Structured outcome returned by artifact rebuild and re-lock gates.

  Attributes:
    ok: True when the gate passed (exit 0); False on fail-closed rejection.
    json_payload: Structured dictionary emitted when ``--json`` is requested.
    text_output: Human-readable success summary emitted in text mode.
    failure: Populated ``GateFailure`` when ``ok`` is False; ``None`` otherwise.
  """

  ok: bool
  json_payload: Dict[str, Any] = field(default_factory=dict)
  text_output: str = ""
  failure: Optional[GateFailure] = None


class ArtifactSyncStateStore:
  """Atomic repository for ``.workflow/state/artifact_sync_state.json``.

  Attributes:
    state_dir: Path to the workflow state directory.
  """

  def __init__(self, state_dir: str) -> None:
    """Initializes the store for a workflow state directory.

    Args:
      state_dir: Path to ``.workflow/state``.
    """
    self.state_dir: str = state_dir

  @classmethod
  def from_repo_root(cls, repo_root: str) -> "ArtifactSyncStateStore":
    """Constructs a store anchored at ``<repo_root>/.workflow/state``.

    Args:
      repo_root: Git repository root directory path.

    Returns:
      ``ArtifactSyncStateStore`` bound to the repository state directory.
    """
    return cls(os.path.join(os.path.abspath(repo_root), ".workflow", "state"))

  @property
  def path(self) -> str:
    """Returns the full path to ``artifact_sync_state.json``.

    Returns:
      Full path to ``artifact_sync_state.json`` inside ``state_dir``.
    """
    return os.path.join(self.state_dir, ARTIFACT_SYNC_STATE_FILENAME)

  def exists(self) -> bool:
    """Returns True when ``artifact_sync_state.json`` exists as a regular file.

    Returns:
      True if ``artifact_sync_state.json`` exists on disk, otherwise False.
    """
    return bool(self.state_dir) and os.path.isfile(self.path)

  def load(self) -> Optional[ArtifactSyncSnapshot]:
    """Loads and validates ``ArtifactSyncSnapshot`` fail-closed.

    Returns:
      Valid ``ArtifactSyncSnapshot`` when present and well-formed, otherwise
      ``None``.
    """
    if not self.exists():
      return None
    try:
      with open(self.path, "r", encoding="utf-8") as fh:
        raw = json.load(fh)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError):
      return None
    return ArtifactSyncSnapshot.from_dict(raw)

  def save(self, snapshot: ArtifactSyncSnapshot) -> str:
    """Atomically writes ``artifact_sync_state.json`` via temp file and replace.

    Args:
      snapshot: Validated ``ArtifactSyncSnapshot`` to persist.

    Returns:
      Path to the persisted ``artifact_sync_state.json`` file.

    Raises:
      TypeError: If ``snapshot`` is not an ``ArtifactSyncSnapshot``.
      OSError: If atomic write fails.
    """
    if not isinstance(snapshot, ArtifactSyncSnapshot):
      raise TypeError(
          "ArtifactSyncStateStore.save expects ArtifactSyncSnapshot."
      )
    serialized = json.dumps(snapshot.to_dict(), indent=2, sort_keys=True) + "\n"
    return atomic_write_text(
        self.path,
        serialized,
        prefix=".tmp_artifact_sync_",
        suffix=".json",
    )

  def clear(self) -> bool:
    """Removes ``artifact_sync_state.json`` if present.

    Returns:
      True when a file was removed, False when already absent.
    """
    if not self.exists():
      return False
    try:
      os.unlink(self.path)
      return True
    except FileNotFoundError:
      return False


def _default_git_runner(
    repo_root: str,
    *git_args: str,
    timeout: int = 30,
    env: Optional[Dict[str, str]] = None,
) -> subprocess.CompletedProcess:
  """Runs a Git command inside ``repo_root`` without raising on error."""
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
        args=["git", *git_args], returncode=128, stdout="", stderr=str(exc)
    )


def _default_shell_runner(
    repo_root: str,
    cmd: str,
    *,
    timeout: Optional[float] = 300,
) -> subprocess.CompletedProcess:
  """Runs a configured single-line artifact command with sanitized Make env.

  Strips parent GNU Make flags and Makeflow variables (GH-258) and sets
  ``PYTHONDONTWRITEBYTECODE=1`` so Python verifiers do not write stray ``.pyc``
  files into the workspace.
  """
  env = sanitize_make_subprocess_env(os.environ)
  env.setdefault("PYTHONDONTWRITEBYTECODE", "1")
  try:
    # Configured sync.deterministicArtifacts rebuildCmd/verifyCmd strings
    # intentionally execute through the shell as operator-authored commands.
    return subprocess.run(  # nosemgrep: SCAR-LANG-PYTHON-SYS-0002
        cmd,
        cwd=repo_root,
        env=env,
        shell=True,
        capture_output=True,
        text=True,
        errors="replace",
        check=False,
        timeout=timeout,
    )
  except (subprocess.SubprocessError, OSError) as exc:
    return subprocess.CompletedProcess(
        args=cmd, returncode=128, stdout="", stderr=str(exc)
    )


def _resolve_state_dir(repo_root: str, state_dir: Optional[str] = None) -> str:
  """Returns the resolved ``.workflow/state`` directory path."""
  if state_dir:
    return os.path.abspath(state_dir)
  return os.path.join(os.path.abspath(repo_root), ".workflow", "state")


def _read_approved_tree_sha(state_dir: str) -> str:
  """Reads and validates ``approved_tree.txt`` inside ``state_dir``."""
  path = os.path.join(state_dir, APPROVED_TREE_FILENAME)
  if not os.path.isfile(path):
    return ""
  try:
    with open(path, "r", encoding="utf-8") as fh:
      token = fh.read().strip()
  except (OSError, UnicodeDecodeError):
    return ""
  return token if _HEX_SHA_RE.match(token) else ""


def _is_git_integration_in_progress(
    repo_root: str,
    git_runner: Callable[..., subprocess.CompletedProcess],
) -> bool:
  """Returns True when a Git rebase or merge operation is currently active."""
  for marker in _ACTIVE_GIT_OPERATION_PATHS:
    proc = git_runner(repo_root, "rev-parse", "--git-path", marker)
    if proc.returncode != 0:
      continue
    rel = (proc.stdout or "").strip()
    if not rel:
      continue
    full = rel if os.path.isabs(rel) else os.path.join(repo_root, rel)
    if os.path.exists(full):
      return True
  return False


def _list_unmerged_paths(
    repo_root: str,
    git_runner: Callable[..., subprocess.CompletedProcess],
) -> List[str]:
  """Lists sorted repository-relative paths currently in unmerged conflict state."""
  found: List[str] = []
  diff_proc = git_runner(
      repo_root, "diff", "--name-only", "--diff-filter=U", "-z"
  )
  if diff_proc.returncode == 0 and diff_proc.stdout:
    for raw in diff_proc.stdout.split("\x00"):
      path = raw.strip()
      if path and path not in found:
        found.append(path)

  status_proc = git_runner(repo_root, "status", "--porcelain=v1", "-z")
  if status_proc.returncode == 0 and status_proc.stdout:
    entries = status_proc.stdout.split("\x00")
    idx = 0
    while idx < len(entries):
      entry = entries[idx]
      idx += 1
      if len(entry) < 4:
        continue
      code = entry[:2]
      path = entry[3:].strip()
      if code[0] in ("R", "C") or code[1] in ("R", "C"):
        idx += 1
      if code in _UNMERGED_PORCELAIN_CODES and path and path not in found:
        found.append(path)
  return sorted(found)


def _parse_diff_tree_raw_z(
    stdout: str,
) -> Dict[str, Tuple[str, str, str, str, str]]:
  """Parses ``git diff-tree -r --no-commit-id --raw --no-renames -z`` output.

  Preserves all five raw fields so both destination drift and upstream base-blob
  clobbering are detected fail-closed.

  Returns:
    Mapping from repository-relative path to
    ``(status, src_mode, dst_mode, src_sha, dst_sha)``.
  """
  result: Dict[str, Tuple[str, str, str, str, str]] = {}
  if not stdout:
    return result
  tokens = stdout.split("\x00")
  idx = 0
  while idx + 1 < len(tokens):
    header = tokens[idx]
    path = tokens[idx + 1]
    idx += 2
    if not header.startswith(":") or not path:
      continue
    parts = header[1:].split()
    if len(parts) < 5:
      continue
    src_mode = parts[0]
    dst_mode = parts[1]
    src_sha = parts[2]
    dst_sha = parts[3]
    status = parts[4]
    result[path] = (status, src_mode, dst_mode, src_sha, dst_sha)
  return result


def _compute_working_tree_sha(
    repo_root: str,
    git_runner: Callable[..., subprocess.CompletedProcess],
) -> Optional[str]:
  """Computes the exact live working-tree Merkle SHA via an ephemeral Git index.

  Passes ``-c core.splitIndex=false`` per GH-249 and catches
  ``(RuntimeError, OSError)`` so callers emit a structured ``GateFailure``.
  """
  try:
    with ephemeral_git_index(repo_root) as env:
      add_proc = git_runner(
          repo_root, "-c", "core.splitIndex=false", "add", "-A", env=env
      )
      if add_proc.returncode != 0:
        return None
      tree_proc = git_runner(
          repo_root, "-c", "core.splitIndex=false", "write-tree", env=env
      )
      if tree_proc.returncode != 0:
        return None
      sha = (tree_proc.stdout or "").strip()
      return sha if _HEX_SHA_RE.match(sha) else None
  except (RuntimeError, OSError):
    return None


def _fail_outcome(
    scar_id: str,
    code: str,
    trigger: str,
    rejected: str,
    reflex: str,
    *,
    target: str = "T40",
) -> ArtifactGateOutcome:
  """Builds a fail-closed ``ArtifactGateOutcome`` wrapping a ``GateFailure``."""
  return ArtifactGateOutcome(
      ok=False,
      failure=GateFailure(
          scar_id=scar_id,
          code=code,
          trigger=trigger,
          rejected=rejected,
          reflex=reflex,
          target=target,
      ),
  )


def infer_sync_integration_mode(
    repo_root: str,
    *,
    state_dir: Optional[str] = None,
) -> Tuple[str, str]:
  """Infers ``(integration_mode, source_target)`` from ``active_target.json``.

  Returns ``("merge", target)`` for open-PR targets (``T70``, ``T75``,
  ``T80``) per ``SCAR-GIT-0018``, and ``("rebase", target)`` for pre-PR targets
  or when ``active_target.json`` is absent (defaulting ``source_target`` to
  ``"T60"``).

  Args:
    repo_root: Workspace Git repository root directory.
    state_dir: Optional override for ``.workflow/state`` directory.

  Returns:
    Tuple ``(integration_mode, source_target)``.
  """
  resolved_state = _resolve_state_dir(repo_root, state_dir)
  active = ActiveStateStore(resolved_state).load()
  target = active.target.strip() if active is not None and active.target else "T60"
  mode = "merge" if target in _OPEN_PR_TARGETS else "rebase"
  return mode, target


def record_artifact_sync_snapshot(
    repo_root: str,
    sync: Mapping[str, Any],
    *,
    integration_mode: Optional[str] = None,
    source_target: Optional[str] = None,
    state_dir: Optional[str] = None,
    configured_artifacts: Optional[Sequence[Any]] = None,
) -> Optional[ArtifactSyncSnapshot]:
  """Persists or clears ``.workflow/state/artifact_sync_state.json`` for a sync result.

  Records a snapshot strictly when ``sync`` reports ``status == "CONFLICT"``,
  every conflicting path is a declared deterministic artifact with a verifier,
  and a valid ``approved_tree.txt`` lock already exists. Otherwise clears any
  stale snapshot file and returns ``None``. When ``source_target`` or
  ``integration_mode`` is omitted, infers them from ``active_target.json``
  (using ``"merge"`` for open-PR targets ``T70``, ``T75``, and ``T80``).

  Args:
    repo_root: Workspace Git repository root directory.
    sync: Upstream sync dictionary from ``inspect_main_sync``.
    integration_mode: Optional expected integration mode (``"rebase"`` or
      ``"merge"``).
    source_target: Optional active workflow target ID (for example ``"T60"`` or
      ``"T75"``).
    state_dir: Optional override for ``.workflow/state`` directory.
    configured_artifacts: Optional pre-loaded deterministic artifact specs.

  Returns:
    Persisted ``ArtifactSyncSnapshot`` on artifact-only conflict, or ``None``.
  """
  resolved_state = _resolve_state_dir(repo_root, state_dir)
  store = ArtifactSyncStateStore(resolved_state)

  if not isinstance(sync, Mapping) or sync.get("status") != "CONFLICT":
    store.clear()
    return None

  specs = (
      tuple(configured_artifacts)
      if configured_artifacts is not None
      else load_configured_deterministic_artifacts(repo_root)
  )
  classification = classify_artifact_only_conflicts(
      sync.get("conflicting_files") or (), specs
  )
  if not classification.artifact_only:
    store.clear()
    return None

  approved_tree_sha = _read_approved_tree_sha(resolved_state)
  if not approved_tree_sha:
    store.clear()
    return None

  upstream_ref = str(sync.get("upstream_ref") or "origin/main").strip()
  base_sha = str(sync.get("merge_base") or "").strip()
  if not _HEX_SHA_RE.match(base_sha):
    mb_proc = _default_git_runner(repo_root, "merge-base", "HEAD", upstream_ref)
    base_sha = (mb_proc.stdout or "").strip() if mb_proc.returncode == 0 else ""

  upstream_sha = str(sync.get("upstream_sha") or "").strip()
  if not _HEX_SHA_RE.match(upstream_sha):
    up_proc = _default_git_runner(repo_root, "rev-parse", upstream_ref)
    upstream_sha = (
        (up_proc.stdout or "").strip() if up_proc.returncode == 0 else ""
    )

  if (
      not _HEX_SHA_RE.match(base_sha)
      or not _HEX_SHA_RE.match(upstream_sha)
      or not upstream_ref
  ):
    store.clear()
    return None

  inferred_mode, inferred_target = infer_sync_integration_mode(
      repo_root, state_dir=resolved_state
  )
  resolved_target = (
      str(source_target).strip() if source_target else inferred_target
  ) or "T60"
  if integration_mode:
    mode = "merge" if str(integration_mode).strip().lower() == "merge" else "rebase"
  elif source_target:
    mode = "merge" if resolved_target in _OPEN_PR_TARGETS else "rebase"
  else:
    mode = inferred_mode

  snapshot = ArtifactSyncSnapshot(
      base_sha=base_sha,
      approved_tree_sha=approved_tree_sha,
      upstream_ref=upstream_ref,
      upstream_sha=upstream_sha,
      conflicting_files=tuple(s.path for s in classification.matched_artifacts),
      integration_mode=mode,
      source_target=resolved_target,
      recorded_at=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
  )
  store.save(snapshot)
  return snapshot


def run_rebuild_artifacts_gate(
    req: ArtifactRebuildRequest,
    *,
    git_runner: Optional[Callable[..., subprocess.CompletedProcess]] = None,
    shell_runner: Optional[Callable[..., subprocess.CompletedProcess]] = None,
) -> ArtifactGateOutcome:
  """Executes configured ``rebuildCmd`` safely during an active artifact-only conflict.

  Refuses to run unless a Git rebase or merge is actively in progress and every
  unmerged conflict path in the working tree is a declared deterministic
  artifact in ``sync.deterministicArtifacts``.

  Args:
    req: ``ArtifactRebuildRequest`` targeting the workspace repository.
    git_runner: Optional injectable Git runner callable for testing.
    shell_runner: Optional injectable shell command runner for testing.

  Returns:
    ``ArtifactGateOutcome`` reporting rebuilt artifacts or a fail-closed
    ``GateFailure``.
  """
  run_git = git_runner or _default_git_runner
  run_shell = shell_runner or _default_shell_runner

  if not _is_git_integration_in_progress(req.repo_root, run_git):
    return _fail_outcome(
        "GIT-0025",
        "ARTIFACT_REBUILD_NO_ACTIVE_CONFLICT",
        "No active Git rebase or merge operation was detected.",
        "Running rebuild-artifacts outside an operator-approved rebase or merge conflict.",
        (
            "Obtain explicit operator approval (SCAR-GIT-0025), start "
            "`git rebase origin/main` or `git merge origin/main`, and run "
            "`make -f .workflow/state/Makefile rebuild-artifacts` only "
            "when Git stops on a declared deterministic artifact conflict."
        ),
        target="T60",
    )

  unmerged = _list_unmerged_paths(req.repo_root, run_git)
  if not unmerged:
    return _fail_outcome(
        "GIT-0025",
        "ARTIFACT_REBUILD_NO_ACTIVE_CONFLICT",
        "Git rebase or merge is active, but zero unmerged conflict paths remain.",
        "Executing configured rebuildCmd with no unmerged artifact conflicts.",
        (
            "Stage resolved files and finish the rebase or merge, then run "
            "`make -f .workflow/state/Makefile relock-artifacts`."
        ),
        target="T60",
    )

  specs = load_configured_deterministic_artifacts(req.repo_root)
  classification = classify_artifact_only_conflicts(unmerged, specs)
  if not classification.artifact_only:
    non_art = ", ".join(classification.non_artifact_conflicts) or ", ".join(unmerged)
    return _fail_outcome(
        "GIT-0020",
        "ARTIFACT_REBUILD_MIXED_CONFLICT",
        f"Unmerged non-artifact conflict(s) detected: {non_art}",
        "Running deterministic artifact fast-path rebuild when non-artifact files are conflicted.",
        (
            "Mixed conflicts require full SCAR-GIT-0020 and SCAR-GIT-0023 "
            "remediation: inspect conflicting hunks, resolve manually with "
            "operator direction, run `verify-regression`, re-lock "
            "`approved_tree.txt`, run `make test-static`, and run a fresh "
            "Target 40 `adversarial-critic` re-audit."
        ),
        target="T40",
    )

  missing_cmd = [s.path for s in classification.matched_artifacts if not s.rebuild_cmd]
  if missing_cmd:
    return _fail_outcome(
        "GIT-0020",
        "ARTIFACT_REBUILD_CMD_MISSING",
        f"Declared deterministic artifact(s) lack rebuildCmd: {', '.join(missing_cmd)}",
        "Running rebuild-artifacts without a configured rebuildCmd.",
        (
            "Add `rebuildCmd` under `sync.deterministicArtifacts` in "
            "`.workflow/config.json`, or rebuild the artifact manually and "
            "verify it with `make -f .workflow/state/Makefile relock-artifacts`."
        ),
        target="T60",
    )

  rebuilt: List[str] = []
  for spec in classification.matched_artifacts:
    proc = run_shell(
        req.repo_root, spec.rebuild_cmd, timeout=req.timeout_seconds
    )
    if proc.returncode != 0:
      detail = (proc.stderr or proc.stdout or "").strip()
      suffix = f": {detail[:300]}" if detail else ""
      return _fail_outcome(
          "GIT-0020",
          "ARTIFACT_REBUILD_FAILED",
          (
              f"rebuildCmd failed for {spec.path} "
              f"(exit {proc.returncode}): {spec.rebuild_cmd}{suffix}"
          ),
          "Continuing deterministic artifact fast path after a failed rebuildCmd.",
          (
              "Inspect the rebuild failure, abort or resolve the rebase or "
              "merge manually, and follow full SCAR-GIT-0020 and SCAR-GIT-0023 "
              "Target 40 `adversarial-critic` remediation if any source "
              "file must change."
          ),
          target="T40",
      )
    rebuilt.append(spec.path)

  payload = {"status": "REBUILT", "rebuiltArtifacts": rebuilt}
  return ArtifactGateOutcome(
      ok=True,
      json_payload=payload,
      text_output=(
          f"Rebuilt {len(rebuilt)} deterministic artifact(s): {', '.join(rebuilt)}. "
          "Stage rebuilt paths, finish the rebase or merge, then run "
          "`make -f .workflow/state/Makefile relock-artifacts`.\n"
      ),
  )


def _check_relock_preconditions(
    repo_root: str,
    state_dir: str,
    store: ArtifactSyncStateStore,
    run_git: Callable[..., subprocess.CompletedProcess],
) -> Tuple[
    Optional[ArtifactGateOutcome],
    Optional[ArtifactSyncSnapshot],
    Tuple[DeterministicArtifactSpec, ...],
]:
  """Validates clean tree, snapshot presence, approved_tree lock, and config."""
  if _is_git_integration_in_progress(repo_root, run_git) or _list_unmerged_paths(
      repo_root, run_git
  ):
    return (
        _fail_outcome(
            "GIT-0023",
            "ARTIFACT_RELOCK_INTEGRATION_IN_PROGRESS",
            "A Git rebase or merge is still in progress or unmerged conflicts remain.",
            "Re-locking approved_tree.txt before completing rebase or merge.",
            (
                "Finish staging resolved artifacts and complete `git rebase --continue` "
                "or `git merge --continue` before running `relock-artifacts`."
            ),
            target="T60",
        ),
        None,
        (),
    )

  status_proc = run_git(repo_root, "status", "--porcelain=v1")
  if status_proc.returncode != 0 or (status_proc.stdout or "").strip():
    return (
        _fail_outcome(
            "GIT-0023",
            "ARTIFACT_RELOCK_DIRTY_TREE",
            "Working tree or index contains uncommitted changes.",
            "Re-locking approved_tree.txt against a dirty working tree.",
            (
                "Commit or revert uncommitted changes cleanly. If any non-artifact "
                "file changed, run full SCAR-GIT-0020 and SCAR-GIT-0023 Target 40 "
                "`adversarial-critic` re-audit."
            ),
            target="T40",
        ),
        None,
        (),
    )

  snapshot = store.load()
  if snapshot is None:
    return (
        _fail_outcome(
            "GIT-0023",
            "ARTIFACT_RELOCK_MISSING_SNAPSHOT",
            "Missing or invalid .workflow/state/artifact_sync_state.json snapshot.",
            "Re-locking approved_tree.txt without a verified pre-sync artifact-only conflict snapshot.",
            (
                "No valid pre-sync artifact-only snapshot exists. Follow full "
                "SCAR-GIT-0020 and SCAR-GIT-0023 remediation: run `verify-regression`, "
                "re-lock `approved_tree.txt`, run `make test-static`, and run "
                "a fresh Target 40 `adversarial-critic` re-audit."
            ),
            target="T40",
        ),
        None,
        (),
    )

  current_locked = _read_approved_tree_sha(state_dir)
  if not current_locked or current_locked != snapshot.approved_tree_sha:
    return (
        _fail_outcome(
            "GIT-0023",
            "ARTIFACT_RELOCK_TREE_MISMATCH",
            (
                f"approved_tree.txt ({current_locked or 'missing'}) does not match "
                f"snapshot approvedTreeSha ({snapshot.approved_tree_sha})."
            ),
            "Re-locking approved_tree.txt after approved tree state diverged from pre-sync snapshot.",
            (
                "Follow full SCAR-GIT-0020 and SCAR-GIT-0023 remediation: run "
                "`verify-regression`, re-lock `approved_tree.txt`, run "
                "`make test-static`, and run a fresh Target 40 `adversarial-critic` re-audit."
            ),
            target="T40",
        ),
        None,
        (),
    )

  specs = load_configured_deterministic_artifacts(repo_root)
  if not specs:
    return (
        _fail_outcome(
            "GIT-0023",
            "ARTIFACT_RELOCK_NO_ARTIFACTS_CONFIGURED",
            "sync.deterministicArtifacts is empty in workspace configuration.",
            "Re-locking approved_tree.txt with zero configured deterministic artifacts.",
            (
                "Declare deterministic artifacts under `sync.deterministicArtifacts` "
                "or run a fresh Target 40 `adversarial-critic` re-audit."
            ),
            target="T40",
        ),
        None,
        (),
    )
  return None, snapshot, specs


def _check_upstream_advancement(
    repo_root: str,
    snapshot: ArtifactSyncSnapshot,
    run_git: Callable[..., subprocess.CompletedProcess],
) -> Tuple[Optional[ArtifactGateOutcome], str, str]:
  """Verifies HEAD advanced its merge-base cleanly past ``snapshot.base_sha``."""
  new_tree_proc = run_git(repo_root, "rev-parse", "HEAD^{tree}")
  new_tree_sha = (
      (new_tree_proc.stdout or "").strip() if new_tree_proc.returncode == 0 else ""
  )
  mb_proc = run_git(repo_root, "merge-base", "HEAD", snapshot.upstream_ref)
  current_merge_base = (
      (mb_proc.stdout or "").strip() if mb_proc.returncode == 0 else ""
  )
  anc_proc = (
      run_git(
          repo_root,
          "merge-base",
          "--is-ancestor",
          snapshot.base_sha,
          current_merge_base,
      )
      if _HEX_SHA_RE.match(current_merge_base)
      else subprocess.CompletedProcess(args=[], returncode=1, stdout="", stderr="")
  )

  if (
      not _HEX_SHA_RE.match(new_tree_sha)
      or not _HEX_SHA_RE.match(current_merge_base)
      or current_merge_base == snapshot.base_sha
      or anc_proc.returncode != 0
  ):
    return (
        _fail_outcome(
            "GIT-0020",
            "ARTIFACT_RELOCK_NO_UPSTREAM_INTEGRATION",
            (
                f"HEAD has not integrated upstream commits beyond pre-sync base "
                f"{snapshot.base_sha[:12]} on {snapshot.upstream_ref}."
            ),
            "Re-locking approved_tree.txt before an operator-approved rebase or merge advanced the merge-base.",
            (
                "Complete operator-approved `git rebase origin/main` (or "
                "`git merge origin/main` on open PRs per SCAR-GIT-0018), rebuild "
                "affected artifacts, finish the rebase or merge, then re-run "
                "`make -f .workflow/state/Makefile relock-artifacts`."
            ),
            target="T60",
        ),
        "",
        "",
    )
  return None, new_tree_sha, current_merge_base


def _verify_live_artifact_only_conflict(
    repo_root: str,
    snapshot: ArtifactSyncSnapshot,
    current_merge_base: str,
    specs: Tuple[DeterministicArtifactSpec, ...],
    run_git: Callable[..., subprocess.CompletedProcess],
) -> Tuple[Optional[ArtifactGateOutcome], Tuple[DeterministicArtifactSpec, ...]]:
  """Check 1: Live 3-way ``git merge-tree`` proves strictly artifact-only conflict."""
  mt_proc = run_git(
      repo_root,
      "merge-tree",
      snapshot.base_sha,
      snapshot.approved_tree_sha,
      current_merge_base,
  )
  if mt_proc.returncode != 0:
    return (
        _fail_outcome(
            "GIT-0020",
            "ARTIFACT_RELOCK_MERGE_TREE_FAILED",
            f"git merge-tree failed (exit {mt_proc.returncode}): {(mt_proc.stderr or '').strip()}",
            "Re-locking approved_tree.txt when live conflict proof failed.",
            (
                "Follow full SCAR-GIT-0020 and SCAR-GIT-0023 remediation and run "
                "a fresh Target 40 `adversarial-critic` re-audit."
            ),
            target="T40",
        ),
        (),
    )
  live_conflicts = _parse_merge_tree_conflicts(
      mt_proc.stdout or "", mt_proc.stderr or ""
  )
  classification = classify_artifact_only_conflicts(live_conflicts, specs)
  if not classification.artifact_only:
    non_art = ", ".join(classification.non_artifact_conflicts) or "none"
    return (
        _fail_outcome(
            "GIT-0020",
            "ARTIFACT_RELOCK_NON_ARTIFACT_CONFLICT",
            (
                f"Live merge-tree between {snapshot.base_sha[:12]} and "
                f"{current_merge_base[:12]} did not prove artifact-only conflict "
                f"(non-artifact conflicts: {non_art})."
            ),
            "Re-locking approved_tree.txt when non-artifact conflicts exist or no artifact conflict occurred.",
            (
                "Follow full SCAR-GIT-0020 and SCAR-GIT-0023 remediation: run "
                "`verify-regression`, re-lock `approved_tree.txt`, run "
                "`make test-static`, and run a fresh Target 40 `adversarial-critic` re-audit."
            ),
            target="T40",
        ),
        (),
    )
  return None, classification.matched_artifacts


def _verify_zero_non_artifact_drift(
    repo_root: str,
    snapshot: ArtifactSyncSnapshot,
    current_merge_base: str,
    new_tree_sha: str,
    spec_by_path: Mapping[str, DeterministicArtifactSpec],
    run_git: Callable[..., subprocess.CompletedProcess],
) -> Tuple[Optional[ArtifactGateOutcome], List[str]]:
  """Check 2: ``git diff-tree`` proves zero non-artifact blob or base-blob drift."""
  old_diff_proc = run_git(
      repo_root,
      "diff-tree",
      "-r",
      "--no-commit-id",
      "--raw",
      "--no-renames",
      "-z",
      snapshot.base_sha,
      snapshot.approved_tree_sha,
  )
  new_diff_proc = run_git(
      repo_root,
      "diff-tree",
      "-r",
      "--no-commit-id",
      "--raw",
      "--no-renames",
      "-z",
      current_merge_base,
      new_tree_sha,
  )
  if old_diff_proc.returncode != 0 or new_diff_proc.returncode != 0:
    return (
        _fail_outcome(
            "GIT-0023",
            "ARTIFACT_RELOCK_DIFF_TREE_FAILED",
            "git diff-tree comparison against approved tree failed.",
            "Re-locking approved_tree.txt without cryptographic non-artifact diff proof.",
            (
                "Follow full SCAR-GIT-0020 and SCAR-GIT-0023 remediation and run "
                "a fresh Target 40 `adversarial-critic` re-audit."
            ),
            target="T40",
        ),
        [],
    )

  old_diff = _parse_diff_tree_raw_z(old_diff_proc.stdout or "")
  new_diff = _parse_diff_tree_raw_z(new_diff_proc.stdout or "")

  drifted_paths: List[str] = []
  changed_artifact_paths: List[str] = []
  for path in sorted(set(old_diff.keys()) | set(new_diff.keys())):
    if old_diff.get(path) == new_diff.get(path):
      continue
    if path in spec_by_path:
      changed_artifact_paths.append(path)
    else:
      drifted_paths.append(path)

  if drifted_paths:
    return (
        _fail_outcome(
            "GIT-0023",
            "ARTIFACT_RELOCK_NON_ARTIFACT_DRIFT",
            (
                "Non-artifact file blob(s) drifted relative to the approved "
                f"branch diff: {', '.join(drifted_paths)}"
            ),
            "Re-locking approved_tree.txt in place when non-artifact files changed or auto-merged.",
            (
                "Non-artifact files changed during rebase or merge. Follow full "
                "SCAR-GIT-0020 and SCAR-GIT-0023 remediation: run `verify-regression`, "
                "re-lock `approved_tree.txt` with `git write-tree`, run "
                "`make test-static`, and run a fresh Target 40 `adversarial-critic` re-audit."
            ),
            target="T40",
        ),
        [],
    )
  return None, changed_artifact_paths


def _verify_affected_artifacts(
    req: ArtifactRelockRequest,
    affected_paths: Sequence[str],
    spec_by_path: Mapping[str, DeterministicArtifactSpec],
    run_git: Callable[..., subprocess.CompletedProcess],
    run_shell: Callable[..., subprocess.CompletedProcess],
) -> Optional[ArtifactGateOutcome]:
  """Check 3: Every affected artifact ``verifyCmd`` exits 0 without tree mutation."""
  pre_verify_tree = _compute_working_tree_sha(req.repo_root, run_git)
  if not pre_verify_tree:
    return _fail_outcome(
        "GIT-0023",
        "ARTIFACT_VERIFIER_TREE_HASH_FAILED",
        "Could not hash working tree before running artifact verifiers.",
        "Re-locking approved_tree.txt without verifier mutation protection.",
        (
            "Follow full SCAR-GIT-0020 and SCAR-GIT-0023 Target 40 "
            "`adversarial-critic` remediation."
        ),
        target="T40",
    )

  verify_timeout = req.timeout_seconds if req.timeout_seconds is not None else 300
  for path in affected_paths:
    spec = spec_by_path.get(path)
    if spec is None or not spec.verify_cmd:
      return _fail_outcome(
          "GIT-0023",
          "ARTIFACT_VERIFIER_FAILED",
          f"Missing verifyCmd for affected deterministic artifact: {path}",
          "Re-locking approved_tree.txt without a configured verifier.",
          (
              "Configure `verifyCmd` under `sync.deterministicArtifacts` "
              "or run a fresh Target 40 `adversarial-critic` re-audit."
          ),
          target="T40",
      )
    v_proc = run_shell(req.repo_root, spec.verify_cmd, timeout=verify_timeout)
    if v_proc.returncode != 0:
      detail = (v_proc.stderr or v_proc.stdout or "").strip()
      suffix = f": {detail[:300]}" if detail else ""
      return _fail_outcome(
          "GIT-0023",
          "ARTIFACT_VERIFIER_FAILED",
          (
              f"Artifact verifyCmd failed for {spec.path} "
              f"(exit {v_proc.returncode}): {spec.verify_cmd}{suffix}"
          ),
          "Re-locking approved_tree.txt when an affected deterministic artifact failed verification.",
          (
              "Rebuild the artifact deterministically or fall back to full "
              "SCAR-GIT-0020 and SCAR-GIT-0023 Target 40 `adversarial-critic` re-audit."
          ),
          target="T40",
      )
    post_verify_tree = _compute_working_tree_sha(req.repo_root, run_git)
    if post_verify_tree != pre_verify_tree:
      return _fail_outcome(
          "GIT-0023",
          "ARTIFACT_VERIFIER_MUTATED_TREE",
          (
              f"Artifact verifyCmd mutated workspace files for {spec.path}: "
              f"{spec.verify_cmd}"
          ),
          "Re-locking approved_tree.txt when verifyCmd was not read-only.",
          (
              "Use a read-only parity verifier in `verifyCmd` and fall back "
              "to Target 40 `adversarial-critic` re-audit if workspace files changed."
          ),
          target="T40",
      )
  return None


def _verify_relock_regression(
    req: ArtifactRelockRequest,
    regression_runner: Optional[
        Callable[[ArtifactRelockRequest], Tuple[bool, Dict[str, Any]]]
    ],
) -> Optional[ArtifactGateOutcome]:
  """Check 4: ``verify-regression`` passes on the integrated tree."""
  if regression_runner is not None:
    ok_reg, reg_payload = regression_runner(req)
  else:
    from lib.guards.regression_gate import run_verify_regression

    ok_reg, reg_payload = run_verify_regression(
        req.repo_root,
        explicit_cmd=req.regression_cmd,
        subproject=req.subproject or ".",
        timeout_seconds=req.timeout_seconds,
    )
  if ok_reg:
    return None
  payload = reg_payload if isinstance(reg_payload, dict) else {}
  return _fail_outcome(
      str(payload.get("scar_id") or "TEST-0012"),
      str(payload.get("code") or "ARTIFACT_RELOCK_REGRESSION_FAILED"),
      str(
          payload.get("trigger")
          or "verify-regression failed on the integrated tree."
      ),
      "Re-locking approved_tree.txt when verify-regression failed.",
      (
          str(payload.get("reflex") or "").strip()
          or "Fix the regression failure and run a fresh Target 40 `adversarial-critic` re-audit."
      ),
      target="T40",
  )


def _apply_atomic_relock(
    state_dir: str,
    store: ArtifactSyncStateStore,
    snapshot: ArtifactSyncSnapshot,
    new_tree_sha: str,
) -> None:
  """Atomically updates ``approved_tree.txt``, ``approvals.json``, and ``active_target.json``."""
  approved_tree_path = os.path.join(state_dir, APPROVED_TREE_FILENAME)
  atomic_write_text(
      approved_tree_path,
      new_tree_sha + "\n",
      prefix=".tmp_approved_tree_",
      suffix=".txt",
  )

  approval_store = ApprovalStateStore(state_dir)
  approval_state = approval_store.load()
  if (
      approval_state is not None
      and approval_state.review is not None
      and approval_state.review.locked_tree_sha == snapshot.approved_tree_sha
  ):
    approval_store.record_review_approval(
        approval_state.review.review_round, new_tree_sha
    )

  active_store = ActiveStateStore(state_dir)
  active_state = active_store.load()
  if (
      active_state is not None
      and active_state.review_tree_sha == snapshot.approved_tree_sha
  ):
    active_store.save(replace(active_state, review_tree_sha=new_tree_sha))

  store.clear()


def run_relock_artifacts_gate(
    req: ArtifactRelockRequest,
    *,
    git_runner: Optional[Callable[..., subprocess.CompletedProcess]] = None,
    shell_runner: Optional[Callable[..., subprocess.CompletedProcess]] = None,
    regression_runner: Optional[
        Callable[[ArtifactRelockRequest], Tuple[bool, Dict[str, Any]]]
    ] = None,
) -> ArtifactGateOutcome:
  """Verifies all four fast-path invariants and atomically re-locks tree state.

  Proves all four checks before touching ``approved_tree.txt``,
  ``approvals.json``, or ``active_target.json``:
  1. Live 3-way ``git merge-tree`` proves only declared deterministic artifacts
     conflicted between the pre-sync base and integrated upstream base.
  2. ``git diff-tree`` proves every non-artifact file blob in the branch diff
     matches the previously approved tree (zero source, test, JSON, or
     auto-merged/clobbered non-artifact drift).
  3. Every affected deterministic artifact ``verifyCmd`` exits 0 without
     mutating the working tree.
  4. ``verify-regression`` passes on the integrated tree.

  Args:
    req: ``ArtifactRelockRequest`` targeting the workspace repository.
    git_runner: Optional injectable Git runner callable for testing.
    shell_runner: Optional injectable shell command runner callable for testing.
    regression_runner: Optional injectable regression runner callable returning
      ``(ok, payload)`` for testing.

  Returns:
    ``ArtifactGateOutcome`` reporting atomic re-lock details or a fail-closed
    ``GateFailure`` requiring Target 40 ``adversarial-critic`` re-audit.
  """
  run_git = git_runner or _default_git_runner
  run_shell = shell_runner or _default_shell_runner
  state_dir = _resolve_state_dir(req.repo_root)
  store = ArtifactSyncStateStore(state_dir)

  pre_err, snapshot, specs = _check_relock_preconditions(
      req.repo_root, state_dir, store, run_git
  )
  if pre_err is not None or snapshot is None:
    err_out = pre_err or _fail_outcome(
        "GIT-0023",
        "ARTIFACT_RELOCK_MISSING_SNAPSHOT",
        "Precondition check failed without a snapshot.",
        "Re-locking approved_tree.txt without validated preconditions.",
        "Follow full SCAR-GIT-0020 and SCAR-GIT-0023 Target 40 `adversarial-critic` remediation.",
    )
    disarm_autopilot_if_armed(
        state_dir,
        f"relock-artifacts failed: {err_out.failure.trigger if err_out.failure else 'precondition failed'}",
    )
    return err_out

  adv_err, new_tree_sha, current_merge_base = _check_upstream_advancement(
      req.repo_root, snapshot, run_git
  )
  if adv_err is not None:
    disarm_autopilot_if_armed(
        state_dir,
        f"relock-artifacts failed: {adv_err.failure.trigger if adv_err.failure else 'upstream check failed'}",
    )
    return adv_err

  chk1_err, matched_artifacts = _verify_live_artifact_only_conflict(
      req.repo_root, snapshot, current_merge_base, specs, run_git
  )
  if chk1_err is not None:
    disarm_autopilot_if_armed(
        state_dir,
        f"relock-artifacts failed: {chk1_err.failure.trigger if chk1_err.failure else 'non-artifact conflict'}",
    )
    return chk1_err

  spec_by_path: Dict[str, DeterministicArtifactSpec] = {
      spec.path: spec for spec in specs
  }
  chk2_err, changed_artifact_paths = _verify_zero_non_artifact_drift(
      req.repo_root,
      snapshot,
      current_merge_base,
      new_tree_sha,
      spec_by_path,
      run_git,
  )
  if chk2_err is not None:
    disarm_autopilot_if_armed(
        state_dir,
        f"relock-artifacts failed: {chk2_err.failure.trigger if chk2_err.failure else 'non-artifact blob drift'}",
    )
    return chk2_err

  affected_paths = sorted(
      {s.path for s in matched_artifacts} | set(changed_artifact_paths)
  )
  chk3_err = _verify_affected_artifacts(
      req, affected_paths, spec_by_path, run_git, run_shell
  )
  if chk3_err is not None:
    disarm_autopilot_if_armed(
        state_dir,
        f"relock-artifacts failed: {chk3_err.failure.trigger if chk3_err.failure else 'artifact verifier failed'}",
    )
    return chk3_err

  chk4_err = _verify_relock_regression(req, regression_runner)
  if chk4_err is not None:
    disarm_autopilot_if_armed(
        state_dir,
        f"relock-artifacts failed: {chk4_err.failure.trigger if chk4_err.failure else 'regression failed'}",
    )
    return chk4_err

  _apply_atomic_relock(state_dir, store, snapshot, new_tree_sha)

  result_payload: Dict[str, Any] = {
      "status": "RELOCKED",
      "previousTreeSha": snapshot.approved_tree_sha,
      "newTreeSha": new_tree_sha,
      "baseSha": snapshot.base_sha,
      "currentMergeBase": current_merge_base,
      "upstreamRef": snapshot.upstream_ref,
      "integrationMode": snapshot.integration_mode,
      "verifiedArtifacts": affected_paths,
  }
  return ArtifactGateOutcome(
      ok=True,
      json_payload=result_payload,
      text_output=(
          f"Re-locked approved_tree.txt in place ({snapshot.approved_tree_sha[:12]} -> "
          f"{new_tree_sha[:12]}) after verifying {len(affected_paths)} deterministic "
          f"artifact(s) ({', '.join(affected_paths)}), zero non-artifact drift, and "
          "passing verify-regression. No Target 40 critic re-audit is required.\n"
      ),
  )


def emit_artifact_gate_outcome(
    script: Any,
    outcome: ArtifactGateOutcome,
    *,
    gate_name: str,
    default_target: str = "T60",
) -> int:
  """Emits CLI text/JSON or Vector 4 Reflex output for an artifact gate outcome.

  Args:
    script: Active ``WorkflowGatesScript`` instance owning stdout/stderr.
    outcome: ``ArtifactGateOutcome`` produced by ``run_rebuild_artifacts_gate``
      or ``run_relock_artifacts_gate``.
    gate_name: Gate subcommand name for breadcrumb resolution.
    default_target: Default workflow target ID for Vector 4 Reflex errors.

  Returns:
    Process exit code (``0`` on success, ``2`` on fail-closed rejection).
  """
  if not outcome.ok:
    if outcome.failure is not None:
      return script._fail_from(outcome.failure, default_target=default_target)
    return script._fail(
        "GIT-0023",
        "ARTIFACT_GATE_FAILED",
        f"Artifact gate {gate_name} failed without a structured GateFailure.",
        "Returning exit 0 when an artifact gate reported ok=False.",
        "Follow full SCAR-GIT-0020 and SCAR-GIT-0023 Target 40 `adversarial-critic` remediation.",
        target="T40",
    )
  if script.as_json:
    script.stdout.write(json.dumps(outcome.json_payload) + "\n")
  elif outcome.text_output:
    script.stdout.write(outcome.text_output)
  return 0


def dispatch_artifact_gate(script: Any) -> int:
  """Dispatches ``rebuild-artifacts`` and ``relock-artifacts`` for ``WorkflowGatesScript``.

  Args:
    script: Active ``WorkflowGatesScript`` instance.

  Returns:
    Process exit code (``0`` on success, ``2`` on fail-closed rejection).

  Raises:
    ValueError: If ``script.gate`` is not an artifact fast-path subcommand.
  """
  if script.gate == "rebuild-artifacts":
    req = ArtifactRebuildRequest(repo_root=script.repo_root)
    outcome = run_rebuild_artifacts_gate(req)
    return emit_artifact_gate_outcome(
        script, outcome, gate_name="rebuild-artifacts", default_target="T60"
    )
  if script.gate == "relock-artifacts":
    req = ArtifactRelockRequest(
        repo_root=script.repo_root,
        regression_cmd=script.regression_cmd,
        subproject=script.subproject,
        timeout_seconds=script.regression_timeout,
    )
    outcome = run_relock_artifacts_gate(req)
    return emit_artifact_gate_outcome(
        script, outcome, gate_name="relock-artifacts", default_target="T60"
    )
  raise ValueError(f"Unsupported artifact gate: {script.gate}")
