"""Target 75 ephemeral detached worktree trial-merge verification (GH-343, GH-350, GH-448, GH-834).

Verifies semantic compatibility of BEHIND_CLEAN open pull requests against
upstream origin/main inside an ephemeral detached git worktree without mutating
the live workspace, PR branch, or .workflow/state/approved_tree.txt. Acquires
the per-host ``make-test`` lock outside ``testing.regressionTimeoutSeconds``
when ``testing.serializeHostTests`` is enabled, disables host Git hooks via
``-c core.hooksPath=/dev/null`` and GPG commit signing via
``-c commit.gpgsign=false``, prunes stale worktree metadata before checkout,
and supports opt-in ``testing.trialMergeSymlinkPaths`` and
``testing.trialMergeSetupCommand`` for gitignored consumer dependencies
(SCAR-GIT-0018, SCAR-GIT-0020, SCAR-GIT-0023, SCAR-GIT-0025, SCAR-SYS-0007,
SCAR-SYS-0008).
"""

import contextlib
from dataclasses import dataclass
from datetime import datetime, timezone
import json
import os
import shutil
import tempfile
import time
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from lib.active_state import REGRESSION_FAILURE_LOG_FILENAME
from lib.config import resolve_workflow_config
from lib.gates.artifact_relock import record_artifact_sync_snapshot
from lib.gates.main_sync import (
    _run_repo_git,
    classify_artifact_only_conflicts,
    fetch_and_inspect_main_sync,
    format_artifact_conflict_reflex,
    format_upstream_conflict_reflex,
    inspect_main_sync,
    load_configured_deterministic_artifacts,
)
from lib.reflex import GateFailure
from lib.guards.regression_gate import (
    DEFAULT_REGRESSION_FAILURE_LOG_REL,
    _resolve_host_test_lock_config,
    _resolve_timeout,
    _run_regression_shell,
    _single_line,
    _unlink_failure_log,
    _unlink_receipt,
    _write_receipt_atomic,
    extract_regression_failure_summary,
    resolve_regression_command,
    validate_subproject,
    write_regression_failure_log,
)
from lib.signal_trap import SignalTrap

DEFAULT_TRIAL_MERGE_RECEIPT_REL = os.path.join(
    ".workflow", "state", "75_trial_merge_receipt.json"
)
TRIAL_MERGE_RECEIPT_FILENAME = "75_trial_merge_receipt.json"
TRIAL_MERGE_SCHEMA_VERSION = 1
GIT_DISABLE_HOOKS_ARGS: Tuple[str, str] = ("-c", "core.hooksPath=/dev/null")
_RESERVED_SYMLINK_PREFIXES: Tuple[str, ...] = (".git", ".workflow/state")


@dataclass(frozen=True)
class TrialMergeDecision:
  """Structured decision produced by Target 75 trial-merge verification.

  Attributes:
    ok: True when trial-merge verification passed or was unnecessary.
    status: Machine-readable verification status (for example ``UP_TO_DATE``,
      ``PASSED``, ``CACHED``, ``SEMANTIC_CONFLICT``,
      ``MISSING_REGRESSION_COMMAND``, or ``WORKTREE_ERROR``).
    head_sha: Resolved Git HEAD SHA verified.
    upstream_main_sha: Resolved upstream main SHA verified.
    upstream_ref: Upstream remote tracking ref name (for example ``origin/main``).
    behind_count: Number of upstream commits ahead of HEAD.
    regression_cmd: Regression command executed against the combined tree.
    subproject: Normalized relative subproject path.
    exit_code: Regression subprocess exit code (0 on pass).
    upstream_delta: Output of ``git log --oneline --stat HEAD..<upstream_ref>``.
    receipt_path: Path to ``75_trial_merge_receipt.json`` when persisted.
    cached: True when satisfied by a fresh matching receipt without re-running.
    notice: Human-readable notice summary for stdout/transition messages.
    failure: Populated ``GateFailure`` when ``ok`` is False; ``None`` otherwise.
  """

  ok: bool
  status: str
  head_sha: Optional[str] = None
  upstream_main_sha: Optional[str] = None
  upstream_ref: Optional[str] = None
  behind_count: int = 0
  regression_cmd: str = ""
  subproject: str = "."
  exit_code: int = 0
  upstream_delta: str = ""
  receipt_path: str = ""
  cached: bool = False
  notice: str = ""
  failure: Optional[GateFailure] = None

  def to_dict(self) -> Dict[str, Any]:
    """Serialize the trial-merge decision into a JSON-compatible dictionary.

    Returns:
      Dictionary capturing verification status, SHAs, receipt metadata, delta
      summary, and optional structured failure details.
    """
    payload: Dict[str, Any] = {
        "ok": self.ok,
        "status": self.status,
        "head_sha": self.head_sha,
        "upstream_main_sha": self.upstream_main_sha,
        "upstream_ref": self.upstream_ref,
        "behind_count": self.behind_count,
        "regression_cmd": self.regression_cmd,
        "subproject": self.subproject,
        "exit_code": self.exit_code,
        "upstream_delta": self.upstream_delta,
        "receipt_path": self.receipt_path,
        "cached": self.cached,
        "notice": self.notice,
    }
    if self.failure is not None:
      payload["failure"] = {
          "scar_id": self.failure.scar_id,
          "code": self.failure.code,
          "trigger": self.failure.trigger,
          "rejected": self.failure.rejected,
          "reflex": self.failure.reflex,
      }
    return payload


def _resolve_receipt_path(
    repo_root: str, state_dir: Optional[str] = None
) -> str:
  """Resolve the canonical path for ``75_trial_merge_receipt.json``.

  Args:
    repo_root: Repository root directory.
    state_dir: Optional ``.workflow/state`` directory override.

  Returns:
    Absolute path to ``75_trial_merge_receipt.json``.
  """
  if state_dir:
    return os.path.join(os.path.abspath(state_dir), TRIAL_MERGE_RECEIPT_FILENAME)
  return os.path.join(os.path.abspath(repo_root), DEFAULT_TRIAL_MERGE_RECEIPT_REL)


def format_upstream_delta_summary(
    repo_root: str, upstream_ref: str = "origin/main"
) -> str:
  """Return ``git log --oneline --stat HEAD..<upstream_ref>`` summary text.

  Args:
    repo_root: Repository root directory.
    upstream_ref: Upstream remote tracking ref name.

  Returns:
    Trimmed commit log and diffstat string, or empty string when unavailable.
  """
  if not repo_root or not os.path.isdir(repo_root) or not upstream_ref:
    return ""
  proc = _run_repo_git(
      repo_root,
      "log",
      "--oneline",
      "--stat",
      f"HEAD..{upstream_ref}",
      timeout=15,
  )
  if proc.returncode != 0:
    return ""
  return (proc.stdout or "").strip()


def load_trial_merge_receipt(
    repo_root: str, state_dir: Optional[str] = None
) -> Optional[Dict[str, Any]]:
  """Load ``75_trial_merge_receipt.json`` if present and valid JSON.

  Args:
    repo_root: Repository root directory.
    state_dir: Optional ``.workflow/state`` directory override.

  Returns:
    Parsed receipt dictionary, or ``None`` when absent or malformed.
  """
  receipt_path = _resolve_receipt_path(repo_root, state_dir=state_dir)
  if not os.path.isfile(receipt_path):
    return None
  try:
    with open(receipt_path, "r", encoding="utf-8") as fh:
      data = json.load(fh)
    return data if isinstance(data, dict) else None
  except (OSError, ValueError, TypeError):
    return None


def _resolve_shas(
    repo_root: str,
    sync: Dict[str, Any],
    upstream_ref: str,
) -> Tuple[Optional[str], Optional[str]]:
  """Resolve ``(head_sha, upstream_sha)`` from sync payload with git fallback.

  Args:
    repo_root: Repository root directory.
    sync: Sync dictionary from ``inspect_main_sync``.
    upstream_ref: Upstream tracking branch name.

  Returns:
    Tuple of ``(head_sha, upstream_sha)``.
  """
  head_sha = sync.get("head_sha")
  upstream_sha = sync.get("upstream_sha")
  if not head_sha:
    proc_head = _run_repo_git(repo_root, "rev-parse", "--verify", "-q", "HEAD")
    if proc_head.returncode == 0:
      head_sha = (proc_head.stdout or "").strip() or None
  if not upstream_sha and upstream_ref:
    proc_up = _run_repo_git(
        repo_root, "rev-parse", "--verify", "-q", upstream_ref
    )
    if proc_up.returncode == 0:
      upstream_sha = (proc_up.stdout or "").strip() or None
  return head_sha, upstream_sha


def _is_receipt_fresh(
    receipt: Optional[Dict[str, Any]],
    *,
    head_sha: Optional[str],
    upstream_main_sha: Optional[str],
    subproject: str,
    explicit_cmd: str = "",
    symlink_paths: Sequence[str] = (),
    setup_cmd: str = "",
) -> bool:
  """Check whether a persisted trial-merge receipt matches current SHAs and scope.

  Args:
    receipt: Loaded receipt dictionary or ``None``.
    head_sha: Current Git HEAD commit SHA.
    upstream_main_sha: Current upstream main commit SHA.
    subproject: Normalized relative subproject path.
    explicit_cmd: Optional explicit regression command override.
    symlink_paths: Active normalized ``testing.trialMergeSymlinkPaths`` list.
    setup_cmd: Active normalized ``testing.trialMergeSetupCommand`` string.

  Returns:
    True when the receipt is verified and matches all active coordinates.
  """
  if not isinstance(receipt, dict) or not head_sha or not upstream_main_sha:
    return False
  if receipt.get("verified") is not True or receipt.get("exit_code") != 0:
    return False
  if receipt.get("head_sha") != head_sha:
    return False
  if receipt.get("upstream_main_sha") != upstream_main_sha:
    return False
  if str(receipt.get("subproject") or ".") != subproject:
    return False
  cleaned_explicit = (explicit_cmd or "").strip()
  if cleaned_explicit and receipt.get("regression_cmd") != cleaned_explicit:
    return False
  raw_rec_links = receipt.get("trial_merge_symlink_paths")
  rec_links = list(raw_rec_links) if isinstance(raw_rec_links, list) else []
  if rec_links != list(symlink_paths):
    return False
  if str(receipt.get("trial_merge_setup_cmd") or "") != setup_cmd:
    return False
  return True


def _resolve_trial_merge_config(repo_root: str) -> Tuple[Tuple[str, ...], str]:
  """Resolve normalized trial-merge symlink paths and setup command from config."""
  cfg = resolve_workflow_config(workspace_dir=repo_root)
  testing_cfg = cfg.get("testing") if isinstance(cfg, dict) else None
  if not isinstance(testing_cfg, dict):
    return (), ""
  raw_paths = testing_cfg.get("trialMergeSymlinkPaths")
  symlink_paths = (
      tuple(
          item.strip()
          for item in raw_paths
          if isinstance(item, str) and item.strip()
      )
      if isinstance(raw_paths, list)
      else ()
  )
  raw_setup = testing_cfg.get("trialMergeSetupCommand")
  setup_cmd = raw_setup.strip() if isinstance(raw_setup, str) else ""
  return symlink_paths, setup_cmd


def _check_reserved_symlink_overlap(rel_path: str, raw_path: str) -> None:
  """Reject exact, descendant, or ancestor overlap with reserved Git/state paths."""
  norm = os.path.normpath(rel_path.replace("\\", "/")).replace("\\", "/")
  for reserved in _RESERVED_SYMLINK_PREFIXES:
    if (
        norm == reserved
        or norm.startswith(reserved + "/")
        or reserved.startswith(norm + "/")
    ):
      raise ValueError(
          f"Symlink path '{raw_path}' overlaps reserved directory '{reserved}'."
      )


def _validate_symlink_relpath(abs_repo: str, raw_path: str) -> Tuple[str, str]:
  """Validate one repo-relative symlink path inside ``abs_repo``.

  Args:
    abs_repo: Absolute repository root directory.
    raw_path: Configured relative path to link from ``abs_repo``.

  Returns:
    Tuple of ``(real_source_path, normalized_posix_relpath)``.

  Raises:
    ValueError: If the path is absolute, traverses ``..``, targets reserved
      Git/state internals, does not exist, or escapes ``abs_repo``.
  """
  cleaned = (raw_path or "").strip()
  if not cleaned or "\x00" in cleaned:
    raise ValueError("Symlink path must be a non-empty relative path.")
  drive, _ = os.path.splitdrive(cleaned)
  if drive or os.path.isabs(cleaned) or cleaned.startswith(("/", "\\")):
    raise ValueError(f"Symlink path '{raw_path}' must be repository-relative.")

  raw_parts = cleaned.replace("\\", "/").split("/")
  if any(part == ".." for part in raw_parts):
    raise ValueError(f"Symlink path '{raw_path}' cannot traverse parent directories.")

  norm_rel = os.path.normpath(cleaned.replace("\\", "/")).replace("\\", "/")
  if norm_rel in ("", ".", "..") or norm_rel.startswith("../"):
    raise ValueError(f"Symlink path '{raw_path}' must target a path inside the repository.")

  _check_reserved_symlink_overlap(norm_rel, raw_path)

  candidate = os.path.abspath(os.path.join(abs_repo, norm_rel))
  try:
    if os.path.commonpath([abs_repo, candidate]) != abs_repo or candidate == abs_repo:
      raise ValueError(f"Symlink path '{raw_path}' escapes repository root.")
  except ValueError as exc:
    raise ValueError(f"Symlink path '{raw_path}' escapes repository root.") from exc

  if not os.path.exists(candidate):
    raise ValueError(
        f"Configured trialMergeSymlinkPaths entry '{raw_path}' does not exist in host repository."
    )

  real_repo = os.path.realpath(abs_repo)
  real_candidate = os.path.realpath(candidate)
  try:
    if (
        os.path.commonpath([real_repo, real_candidate]) != real_repo
        or real_candidate == real_repo
    ):
      raise ValueError(
          f"Symlink path '{raw_path}' resolves outside repository root."
      )
  except ValueError as exc:
    raise ValueError(
        f"Symlink path '{raw_path}' resolves outside repository root."
    ) from exc

  real_rel = os.path.relpath(real_candidate, real_repo).replace(os.sep, "/")
  _check_reserved_symlink_overlap(real_rel, raw_path)

  return real_candidate, norm_rel


def _unlink_symlinks(created_symlinks: List[str]) -> None:
  """Unlink created worktree symlinks in reverse order without following targets."""
  for link_path in reversed(created_symlinks):
    try:
      if os.path.islink(link_path):
        os.unlink(link_path)
    except OSError:
      pass
  created_symlinks.clear()


def _prepare_worktree_symlinks(
    abs_repo: str,
    worktree_dir: str,
    rel_paths: Sequence[str],
    created_symlinks: List[str],
) -> Optional[str]:
  """Create validated repo-relative symlinks inside ``worktree_dir``.

  Appends each created symlink path to ``created_symlinks`` immediately so
  cleanup and ``SignalTrap`` handlers unlink them before worktree removal.

  Returns:
    ``None`` on success, or a concise single-line error message on failure.
  """
  abs_wt = os.path.abspath(worktree_dir)
  for raw_path in rel_paths:
    try:
      src_path, norm_rel = _validate_symlink_relpath(abs_repo, raw_path)
    except ValueError as exc:
      return str(exc)

    parts = norm_rel.split("/")
    cursor = abs_wt
    for parent_part in parts[:-1]:
      cursor = os.path.join(cursor, parent_part)
      if os.path.islink(cursor):
        return (
            f"Symlink path '{raw_path}' cannot traverse existing symlink '{parent_part}' "
            "inside trial-merge worktree."
        )
      if os.path.exists(cursor) and not os.path.isdir(cursor):
        return (
            f"Symlink path '{raw_path}' collides with non-directory parent '{parent_part}' "
            "in trial-merge worktree."
        )

    dest = os.path.abspath(os.path.join(abs_wt, norm_rel))
    try:
      if os.path.commonpath([abs_wt, dest]) != abs_wt or dest == abs_wt:
        return f"Symlink destination '{raw_path}' escapes trial-merge worktree."
    except ValueError:
      return f"Symlink destination '{raw_path}' escapes trial-merge worktree."

    if os.path.lexists(dest):
      return (
          f"Symlink path '{raw_path}' collides with an existing tracked or linked "
          "path in the trial-merge worktree."
      )

    parent_dir = os.path.dirname(dest)
    try:
      if parent_dir and not os.path.isdir(parent_dir):
        os.makedirs(parent_dir, exist_ok=True)
      os.symlink(src_path, dest, target_is_directory=os.path.isdir(src_path))
      created_symlinks.append(dest)
    except OSError as exc:
      return f"Failed to link '{raw_path}' into trial-merge worktree: {exc}"
  return None


def _build_conflict_decision(
    *,
    upstream_ref: str,
    behind_count: int,
    head_sha: Optional[str],
    upstream_sha: Optional[str],
    conflicting_files: Any,
    upstream_delta: str,
    artifact_specs: Sequence[Any] = (),
) -> TrialMergeDecision:
  """Build a failing ``TrialMergeDecision`` for textual 3-way merge conflicts.

  Args:
    upstream_ref: Upstream tracking branch name.
    behind_count: Number of commits behind upstream.
    head_sha: Current HEAD commit SHA.
    upstream_sha: Current upstream commit SHA.
    conflicting_files: Iterable of conflicting file paths.
    upstream_delta: Output of ``git log --oneline --stat HEAD..<upstream_ref>``.
    artifact_specs: Matched deterministic artifact specs when every conflict is
      a declared deterministic artifact.

  Returns:
    Failing ``TrialMergeDecision`` with ``UPSTREAM_MAIN_CONFLICT``.
  """
  files_str = ", ".join(conflicting_files or []) or "unknown files"
  reflex = (
      format_artifact_conflict_reflex(
          upstream_ref,
          artifact_specs,
          integration_mode="merge",
      )
      if artifact_specs
      else format_upstream_conflict_reflex(
          upstream_ref,
          list(conflicting_files or ()),
          integration_mode="merge",
          conflict_kind="textual",
      )
  )
  return TrialMergeDecision(
      ok=False,
      status="TEXTUAL_CONFLICT",
      head_sha=head_sha,
      upstream_main_sha=upstream_sha,
      upstream_ref=upstream_ref,
      behind_count=behind_count,
      exit_code=1,
      upstream_delta=upstream_delta,
      failure=GateFailure(
          scar_id="GIT-0020",
          code="UPSTREAM_MAIN_CONFLICT",
          trigger=(
              f"Branch has textual merge conflicts with {upstream_ref} "
              f"(behind by {behind_count} commit(s); files: {files_str})."
          ),
          rejected=(
              "Landing a pull request with unresolved textual merge conflicts "
              "against upstream main."
          ),
          reflex=reflex,
      ),
  )


def run_trial_merge_verification(
    repo_root: str,
    *,
    explicit_cmd: str = "",
    subproject: str = ".",
    timeout_seconds: Optional[float] = None,
    no_fetch: bool = False,
    state_dir: Optional[str] = None,
    sync: Optional[Dict[str, Any]] = None,
) -> TrialMergeDecision:
  """Run ephemeral detached worktree trial-merge verification against origin/main.

  Acquires the per-host ``make-test`` lock outside ``eff_timeout`` when
  ``testing.serializeHostTests`` is enabled, forwards
  ``MAKEFLOW_TEST_LOCK_HELD=1`` (or ``MAKEFLOW_DISABLE_TEST_LOCK=1`` when
  disabled by config), prunes stale worktree metadata, creates an isolated
  detached worktree inside ``tempfile.TemporaryDirectory()`` with host Git
  hooks disabled, merges ``upstream_sha`` into ``head_sha`` with GPG commit
  signing disabled via ``-c commit.gpgsign=false``, applies optional
  ``testing.trialMergeSymlinkPaths`` and ``testing.trialMergeSetupCommand``,
  runs the subproject regression command, persists full failure output into
  the primary workspace state directory's ``30_regression_failure.log`` before
  worktree teardown on failure (or unlinks stale logs on pass), unlinks
  symlinks and removes the worktree via ``SignalTrap`` and ``try/finally``,
  releases the host lock, and persists ``75_trial_merge_receipt.json`` on
  success. Never mutates the live workspace, branch ref, or
  ``approved_tree.txt``.

  Args:
    repo_root: Repository root directory.
    explicit_cmd: Optional explicit regression command override.
    subproject: Relative subproject path inside ``repo_root``.
    timeout_seconds: Optional positive timeout in seconds.
    no_fetch: When True, inspect local refs without fetching ``origin``.
    state_dir: Optional ``.workflow/state`` directory override.
    sync: Optional pre-computed dictionary from ``inspect_main_sync``.

  Returns:
    ``TrialMergeDecision`` recording pass/fail status, SHAs, delta summary,
    receipt metadata, and optional ``GateFailure``.
  """
  abs_repo = os.path.abspath(repo_root)
  receipt_path = _resolve_receipt_path(abs_repo, state_dir=state_dir)

  eff_sync = (
      sync
      if sync is not None
      else (
          inspect_main_sync(abs_repo)
          if no_fetch
          else fetch_and_inspect_main_sync(abs_repo)
      )
  )
  status = str(eff_sync.get("status") or "NO_REMOTE")
  upstream_ref = str(eff_sync.get("upstream_ref") or "origin/main")
  behind_count = int(eff_sync.get("behind_count") or 0)
  head_sha, upstream_sha = _resolve_shas(abs_repo, eff_sync, upstream_ref)

  if status in ("NO_REMOTE", "UP_TO_DATE") or behind_count == 0:
    return TrialMergeDecision(
        ok=True,
        status=status,
        head_sha=head_sha,
        upstream_main_sha=upstream_sha,
        upstream_ref=eff_sync.get("upstream_ref"),
        behind_count=behind_count,
        notice=(
            f"TRIAL_MERGE_NOT_NEEDED: Branch is {status} against {upstream_ref}."
        ),
    )

  upstream_delta = format_upstream_delta_summary(abs_repo, upstream_ref)

  if status == "CONFLICT":
    _unlink_receipt(receipt_path)
    configured_artifacts = load_configured_deterministic_artifacts(abs_repo)
    classification = classify_artifact_only_conflicts(
        eff_sync.get("conflicting_files") or (), configured_artifacts
    )
    record_artifact_sync_snapshot(
        abs_repo,
        eff_sync,
        integration_mode="merge",
        source_target="T75",
        state_dir=state_dir,
        configured_artifacts=configured_artifacts,
    )
    return _build_conflict_decision(
        upstream_ref=upstream_ref,
        behind_count=behind_count,
        head_sha=head_sha,
        upstream_sha=upstream_sha,
        conflicting_files=eff_sync.get("conflicting_files"),
        upstream_delta=upstream_delta,
        artifact_specs=(
            classification.matched_artifacts
            if classification.artifact_only
            else ()
        ),
    )

  try:
    _, rel_sub, resolved_cmd = resolve_regression_command(
        abs_repo, subproject=subproject, explicit_cmd=explicit_cmd
    )
  except ValueError as exc:
    _unlink_receipt(receipt_path)
    return TrialMergeDecision(
        ok=False,
        status="INVALID_SUBPROJECT",
        head_sha=head_sha,
        upstream_main_sha=upstream_sha,
        upstream_ref=upstream_ref,
        behind_count=behind_count,
        upstream_delta=upstream_delta,
        exit_code=1,
        failure=GateFailure(
            scar_id="TEST-0012",
            code="INVALID_SUBPROJECT",
            trigger=str(exc),
            rejected="Running trial-merge tests outside a valid subproject inside the repository.",
            reflex="Pass a valid relative subproject path via SUBPROJECT or --subproject.",
        ),
    )

  if not resolved_cmd:
    _unlink_receipt(receipt_path)
    return TrialMergeDecision(
        ok=False,
        status="MISSING_REGRESSION_COMMAND",
        head_sha=head_sha,
        upstream_main_sha=upstream_sha,
        upstream_ref=upstream_ref,
        behind_count=behind_count,
        subproject=rel_sub,
        upstream_delta=upstream_delta,
        exit_code=1,
        failure=GateFailure(
            scar_id="GIT-0018",
            code="MISSING_REGRESSION_COMMAND",
            trigger=(
                f"Cannot verify BEHIND_CLEAN combined tree ({upstream_ref} "
                f"ahead by {behind_count} commit(s)): no regression command "
                f"configured for subproject '{rel_sub}'."
            ),
            rejected=(
                "Landing a BEHIND_CLEAN pull request without executing "
                "combined-tree regression tests in an ephemeral worktree."
            ),
            reflex=(
                "Configure testing.regressionCommand in .workflow/config.json, "
                "add a Makefile test: target, or pass REGRESSION_CMD='<cmd>' "
                "to verify-trial-merge."
            ),
        ),
    )

  eff_timeout, to_err = _resolve_timeout(abs_repo, timeout_seconds)
  if eff_timeout is None or not head_sha or not upstream_sha:
    _unlink_receipt(receipt_path)
    detail = to_err or "Could not resolve HEAD or upstream main commit SHA."
    return TrialMergeDecision(
        ok=False,
        status="WORKTREE_ERROR",
        head_sha=head_sha,
        upstream_main_sha=upstream_sha,
        upstream_ref=upstream_ref,
        behind_count=behind_count,
        regression_cmd=resolved_cmd,
        subproject=rel_sub,
        upstream_delta=upstream_delta,
        exit_code=1,
        failure=GateFailure(
            scar_id="GIT-0018",
            code="TRIAL_MERGE_WORKTREE_ERROR",
            trigger=detail,
            rejected="Proceeding with Target 75 landing without valid trial-merge inputs.",
            reflex="Verify Git refs and testing.regressionTimeoutSeconds, then re-run verify-trial-merge.",
        ),
    )

  symlink_paths, setup_cmd = _resolve_trial_merge_config(abs_repo)
  from lib.concurrency_gate import (
      ConcurrencyGateTimeoutError,
      acquire_host_test_lock,
      build_host_test_lock_child_env,
  )

  serialize_host_tests, lock_wait_seconds = _resolve_host_test_lock_config(
      abs_repo
  )
  with contextlib.ExitStack() as lock_stack:
    try:
      host_lease = lock_stack.enter_context(
          acquire_host_test_lock(
              workspace_path=abs_repo,
              wait_seconds=lock_wait_seconds,
              serialize_enabled=serialize_host_tests,
          )
      )
    except ConcurrencyGateTimeoutError as exc:
      _unlink_receipt(receipt_path)
      return TrialMergeDecision(
          ok=False,
          status="HOST_TEST_LOCK_TIMEOUT",
          head_sha=head_sha,
          upstream_main_sha=upstream_sha,
          upstream_ref=upstream_ref,
          behind_count=behind_count,
          regression_cmd=resolved_cmd,
          subproject=rel_sub,
          upstream_delta=upstream_delta,
          exit_code=124,
          failure=GateFailure(
              scar_id="SYS-0008",
              code="HOST_TEST_LOCK_TIMEOUT",
              trigger=str(exc),
              rejected=(
                  "Executing verify-trial-merge while another session holds the"
                  " host make-test lock past testing.testLockWaitSeconds."
              ),
              reflex=(
                  "Wait for the active test session to finish, raise"
                  " testing.testLockWaitSeconds in .workflow/config.json, or"
                  " set MAKEFLOW_DISABLE_TEST_LOCK=1 in isolated containers."
              ),
          ),
      )
    except PermissionError as exc:
      _unlink_receipt(receipt_path)
      return TrialMergeDecision(
          ok=False,
          status="HOST_TEST_LOCK_ERROR",
          head_sha=head_sha,
          upstream_main_sha=upstream_sha,
          upstream_ref=upstream_ref,
          behind_count=behind_count,
          regression_cmd=resolved_cmd,
          subproject=rel_sub,
          upstream_delta=upstream_delta,
          exit_code=1,
          failure=GateFailure(
              scar_id="SYS-0008",
              code="HOST_TEST_LOCK_ERROR",
              trigger=str(exc),
              rejected=(
                  "Acquiring the per-host make-test lock in an unsafe or"
                  " unowned lock directory."
              ),
              reflex=(
                  "Verify ownership and 0o700 permissions on"
                  " WORKFLOW_HOST_LOCK_DIR or /tmp/makeflow-locks-<uid>, remove"
                  " any symlink, and re-run verify-trial-merge."
              ),
          ),
      )

    child_extra_env = build_host_test_lock_child_env(
        host_lease, serialize_host_tests
    )
    decision = _execute_detached_trial_merge_worktree(
        abs_repo=abs_repo,
        base_commit_sha=head_sha,
        head_sha=head_sha,
        upstream_sha=upstream_sha,
        upstream_ref=upstream_ref,
        behind_count=behind_count,
        rel_sub=rel_sub,
        resolved_cmd=resolved_cmd,
        eff_timeout=eff_timeout,
        upstream_delta=upstream_delta,
        symlink_paths=symlink_paths,
        setup_cmd=setup_cmd,
        integration_mode="merge",
        scar_id="GIT-0018",
        include_delta_in_trigger=False,
        receipt_path=receipt_path,
        extra_env=child_extra_env,
    )
  if not decision.ok:
    return decision

  receipt: Dict[str, Any] = {
      "schema_version": TRIAL_MERGE_SCHEMA_VERSION,
      "verified": True,
      "exit_code": 0,
      "head_sha": head_sha,
      "upstream_main_sha": upstream_sha,
      "upstream_ref": upstream_ref,
      "behind_count": behind_count,
      "subproject": rel_sub,
      "regression_cmd": resolved_cmd,
      "trial_merge_symlink_paths": list(symlink_paths),
      "trial_merge_setup_cmd": setup_cmd,
      "verified_at": datetime.now(timezone.utc).isoformat(),
  }
  write_err = _write_receipt_atomic(receipt_path, receipt)
  if write_err is not None:
    return TrialMergeDecision(
        ok=False,
        status="WORKTREE_ERROR",
        head_sha=head_sha,
        upstream_main_sha=upstream_sha,
        upstream_ref=upstream_ref,
        behind_count=behind_count,
        regression_cmd=resolved_cmd,
        subproject=rel_sub,
        upstream_delta=upstream_delta,
        exit_code=1,
        failure=GateFailure(
            scar_id="GIT-0018",
            code="TRIAL_MERGE_WORKTREE_ERROR",
            trigger=f"Could not write trial-merge receipt to {receipt_path}: {write_err}",
            rejected="Proceeding without a persisted trial-merge verification receipt.",
            reflex="Check write permissions on .workflow/state/ and re-run verify-trial-merge.",
        ),
    )

  return TrialMergeDecision(
      ok=True,
      status="PASSED",
      head_sha=head_sha,
      upstream_main_sha=upstream_sha,
      upstream_ref=upstream_ref,
      behind_count=behind_count,
      regression_cmd=resolved_cmd,
      subproject=rel_sub,
      exit_code=0,
      upstream_delta=upstream_delta,
      receipt_path=receipt_path,
      cached=False,
      notice=decision.notice,
  )


def _execute_detached_trial_merge_worktree(
    *,
    abs_repo: str,
    base_commit_sha: str,
    head_sha: str,
    upstream_sha: str,
    upstream_ref: str,
    behind_count: int,
    rel_sub: str,
    resolved_cmd: str,
    eff_timeout: float,
    upstream_delta: str,
    symlink_paths: Sequence[str],
    setup_cmd: str,
    integration_mode: str = "merge",
    scar_id: str = "GIT-0018",
    include_delta_in_trigger: bool = False,
    receipt_path: Optional[str] = None,
    extra_env: Optional[Mapping[str, str]] = None,
) -> TrialMergeDecision:
  """Executes a trial-merge regression command inside an ephemeral detached worktree."""

  def _clear_stale() -> None:
    if receipt_path:
      _unlink_receipt(receipt_path)

  default_failure_log_path = os.path.join(
      abs_repo, DEFAULT_REGRESSION_FAILURE_LOG_REL
  )
  failure_log_path = (
      os.path.join(
          os.path.dirname(os.path.abspath(receipt_path)),
          REGRESSION_FAILURE_LOG_FILENAME,
      )
      if receipt_path
      else default_failure_log_path
  )
  failure_log_display = (
      DEFAULT_REGRESSION_FAILURE_LOG_REL
      if os.path.abspath(failure_log_path) == os.path.abspath(default_failure_log_path)
      else failure_log_path
  )
  log_err: Optional[str] = None

  with tempfile.TemporaryDirectory(prefix="makeflow-trial-merge-") as tmp_root:
    worktree_dir = os.path.join(tmp_root, "wt")
    worktree_added = False
    cleaned_up = False
    created_symlinks: List[str] = []

    def _cleanup_worktree() -> None:
      nonlocal cleaned_up
      if cleaned_up:
        return
      cleaned_up = True
      _unlink_symlinks(created_symlinks)
      if worktree_added:
        _run_repo_git(
            abs_repo, "worktree", "remove", "--force", worktree_dir, timeout=30
        )
        _run_repo_git(abs_repo, "worktree", "prune", timeout=15)
      if os.path.isdir(worktree_dir):
        shutil.rmtree(worktree_dir, ignore_errors=True)

    # exit_on_signal=True makes SIGINT/SIGTERM raise SystemExit so the regression
    # process tree is killed and no verified receipt is written after an interrupt.
    with SignalTrap(exit_on_signal=True, cleanup_on_exit=True) as trap:
      trap.register_cleanup(_cleanup_worktree)
      try:
        # Clear stale .git/worktrees metadata left by prior SIGKILL interruptions.
        _run_repo_git(abs_repo, "worktree", "prune", timeout=15)

        add_proc = _run_repo_git(
            abs_repo,
            *GIT_DISABLE_HOOKS_ARGS,
            "worktree",
            "add",
            "--detach",
            worktree_dir,
            base_commit_sha,
            timeout=30,
        )
        if add_proc.returncode != 0:
          _clear_stale()
          err = _single_line(
              add_proc.stderr or add_proc.stdout or "git worktree add failed"
          )
          return TrialMergeDecision(
              ok=False,
              status="WORKTREE_ERROR",
              head_sha=head_sha,
              upstream_main_sha=upstream_sha,
              upstream_ref=upstream_ref,
              behind_count=behind_count,
              regression_cmd=resolved_cmd,
              subproject=rel_sub,
              upstream_delta=upstream_delta,
              exit_code=add_proc.returncode,
              failure=GateFailure(
                  scar_id=scar_id,
                  code="TRIAL_MERGE_WORKTREE_ERROR",
                  trigger=f"Failed to create ephemeral detached worktree: {err}",
                  rejected="Verifying a BEHIND_CLEAN branch when trial-merge worktree setup failed.",
                  reflex="Inspect git worktree state and permissions, then re-run verification.",
              ),
          )
        worktree_added = True

        merge_proc = _run_repo_git(
            worktree_dir,
            *GIT_DISABLE_HOOKS_ARGS,
            "-c",
            "commit.gpgsign=false",
            "-c",
            "user.name=Makeflow Trial Merge",
            "-c",
            "user.email=trial-merge@makeflow.local",
            "merge",
            "--no-edit",
            upstream_sha,
            timeout=30,
        )
        if merge_proc.returncode != 0:
          _run_repo_git(
              worktree_dir, *GIT_DISABLE_HOOKS_ARGS, "merge", "--abort", timeout=15
          )
          _clear_stale()
          err = _single_line(
              merge_proc.stderr or merge_proc.stdout or "git merge failed"
          )
          return TrialMergeDecision(
              ok=False,
              status="WORKTREE_ERROR",
              head_sha=head_sha,
              upstream_main_sha=upstream_sha,
              upstream_ref=upstream_ref,
              behind_count=behind_count,
              regression_cmd=resolved_cmd,
              subproject=rel_sub,
              upstream_delta=upstream_delta,
              exit_code=merge_proc.returncode,
              failure=GateFailure(
                  scar_id=scar_id,
                  code="TRIAL_MERGE_WORKTREE_ERROR",
                  trigger=f"Ephemeral trial-merge with {upstream_ref} failed: {err}",
                  rejected="Proceeding when the combined working tree + origin/main merge failed.",
                  reflex=format_upstream_conflict_reflex(
                      upstream_ref,
                      (),
                      integration_mode=integration_mode,
                      conflict_kind="textual",
                  ),
              ),
          )

        wt_sub_dir = (
            worktree_dir
            if rel_sub == "."
            else os.path.join(worktree_dir, rel_sub)
        )
        if not os.path.isdir(wt_sub_dir):
          _clear_stale()
          return TrialMergeDecision(
              ok=False,
              status="WORKTREE_ERROR",
              head_sha=head_sha,
              upstream_main_sha=upstream_sha,
              upstream_ref=upstream_ref,
              behind_count=behind_count,
              regression_cmd=resolved_cmd,
              subproject=rel_sub,
              upstream_delta=upstream_delta,
              exit_code=1,
              failure=GateFailure(
                  scar_id=scar_id,
                  code="TRIAL_MERGE_WORKTREE_ERROR",
                  trigger=(
                      f"Subproject '{rel_sub}' does not exist in combined "
                      f"HEAD + {upstream_ref} trial-merge worktree."
                  ),
                  rejected="Proceeding when subproject layout diverged against upstream main.",
                  reflex=format_upstream_conflict_reflex(
                      upstream_ref,
                      (),
                      integration_mode=integration_mode,
                      conflict_kind="semantic",
                  ),
              ),
          )

        if symlink_paths:
          symlink_err = _prepare_worktree_symlinks(
              abs_repo, worktree_dir, symlink_paths, created_symlinks
          )
          if symlink_err is not None:
            _clear_stale()
            return TrialMergeDecision(
                ok=False,
                status="WORKTREE_ERROR",
                head_sha=head_sha,
                upstream_main_sha=upstream_sha,
                upstream_ref=upstream_ref,
                behind_count=behind_count,
                regression_cmd=resolved_cmd,
                subproject=rel_sub,
                upstream_delta=upstream_delta,
                exit_code=1,
                failure=GateFailure(
                    scar_id=scar_id,
                    code="TRIAL_MERGE_WORKTREE_ERROR",
                    trigger=_single_line(symlink_err),
                    rejected=(
                        "Running trial-merge verification with invalid, missing, "
                        "or colliding testing.trialMergeSymlinkPaths entries."
                    ),
                    reflex=(
                        "Fix testing.trialMergeSymlinkPaths in .workflow/config.json "
                        "to reference existing gitignored repo-relative paths, then "
                        "re-run verification."
                    ),
                ),
            )

        remaining_timeout = eff_timeout
        if setup_cmd:
          budget_start = time.monotonic()
          if extra_env is not None:
            setup_proc, setup_exec_err = _run_regression_shell(
                setup_cmd, wt_sub_dir, remaining_timeout, extra_env=extra_env
            )
          else:
            setup_proc, setup_exec_err = _run_regression_shell(
                setup_cmd, wt_sub_dir, remaining_timeout
            )
          if setup_proc is None or setup_proc.returncode != 0:
            _clear_stale()
            setup_exit = (
                setup_proc.returncode if setup_proc is not None else 124
            )
            raw_setup_tail = (
                setup_exec_err
                if setup_proc is None
                else ((setup_proc.stderr or setup_proc.stdout or "")[-280:])
            )
            setup_tail = _single_line(raw_setup_tail)
            setup_detail = f" Output tail: {setup_tail}" if setup_tail else ""
            return TrialMergeDecision(
                ok=False,
                status="WORKTREE_ERROR",
                head_sha=head_sha,
                upstream_main_sha=upstream_sha,
                upstream_ref=upstream_ref,
                behind_count=behind_count,
                regression_cmd=resolved_cmd,
                subproject=rel_sub,
                upstream_delta=upstream_delta,
                exit_code=setup_exit,
                failure=GateFailure(
                    scar_id=scar_id,
                    code="TRIAL_MERGE_WORKTREE_ERROR",
                    trigger=(
                        f"Ephemeral trial-merge setup command '{setup_cmd}' "
                        f"failed (exit {setup_exit}).{setup_detail}"
                    ),
                    rejected=(
                        "Running trial-merge regression tests after worktree "
                        "dependency setup failed."
                    ),
                    reflex=(
                        "Fix testing.trialMergeSetupCommand in "
                        ".workflow/config.json or local dependency caches, "
                        "then re-run verification."
                    ),
                ),
            )
          remaining_timeout = eff_timeout - (time.monotonic() - budget_start)
          if remaining_timeout <= 0:
            _clear_stale()
            return TrialMergeDecision(
                ok=False,
                status="WORKTREE_ERROR",
                head_sha=head_sha,
                upstream_main_sha=upstream_sha,
                upstream_ref=upstream_ref,
                behind_count=behind_count,
                regression_cmd=resolved_cmd,
                subproject=rel_sub,
                upstream_delta=upstream_delta,
                exit_code=124,
                failure=GateFailure(
                    scar_id=scar_id,
                    code="TRIAL_MERGE_WORKTREE_ERROR",
                    trigger=(
                        f"Ephemeral trial-merge setup command '{setup_cmd}' "
                        f"exhausted the {eff_timeout}s timeout budget before "
                        f"running '{resolved_cmd}'."
                    ),
                    rejected=(
                        "Exceeding testing.regressionTimeoutSeconds across "
                        "trial-merge setup and regression commands."
                    ),
                    reflex=(
                        "Optimize testing.trialMergeSetupCommand or raise "
                        "testing.regressionTimeoutSeconds in .workflow/config.json, "
                        "then re-run verification."
                    ),
                ),
            )

        if extra_env is not None:
          proc, exec_err = _run_regression_shell(
              resolved_cmd, wt_sub_dir, remaining_timeout, extra_env=extra_env
          )
        else:
          proc, exec_err = _run_regression_shell(
              resolved_cmd, wt_sub_dir, remaining_timeout
          )
        if proc is None or proc.returncode != 0:
          # Persist full output to primary workspace before worktree teardown (GH-905).
          log_err = write_regression_failure_log(
              failure_log_path,
              command=resolved_cmd,
              subproject=rel_sub,
              exit_code=proc.returncode if proc is not None else 124,
              stdout="" if proc is None else (proc.stdout or ""),
              stderr=exec_err if proc is None else (proc.stderr or ""),
              mode="trial-merge",
          )
        else:
          _unlink_failure_log(failure_log_path)
      finally:
        _cleanup_worktree()

  if proc is None or proc.returncode != 0:
    _clear_stale()
    exit_code = proc.returncode if proc is not None else 124
    summary = (
        _single_line(exec_err)
        if proc is None
        else extract_regression_failure_summary(
            proc.stdout or "", proc.stderr or ""
        )
    )
    summary_part = f" Failing summary: {summary}." if summary else ""
    log_part = (
        f" Full log: {failure_log_display}."
        if log_err is None
        else (
            f" (Failed to persist {failure_log_display}:"
            f" {_single_line(log_err)})"
        )
    )
    delta_clause = (
        f" Upstream commits: {_single_line(upstream_delta)}"
        if include_delta_in_trigger and upstream_delta
        else ""
    )
    base_reflex = format_upstream_conflict_reflex(
        upstream_ref,
        (),
        integration_mode=integration_mode,
        conflict_kind="semantic",
    )
    reflex_text = (
        f"Inspect {failure_log_display} for full test output. {base_reflex}"
        if log_err is None
        else base_reflex
    )
    return TrialMergeDecision(
        ok=False,
        status="SEMANTIC_CONFLICT",
        head_sha=head_sha,
        upstream_main_sha=upstream_sha,
        upstream_ref=upstream_ref,
        behind_count=behind_count,
        regression_cmd=resolved_cmd,
        subproject=rel_sub,
        upstream_delta=upstream_delta,
        exit_code=exit_code,
        failure=GateFailure(
            scar_id=scar_id,
            code="TRIAL_MERGE_SEMANTIC_CONFLICT",
            trigger=(
                f"Ephemeral trial-merge regression command '{resolved_cmd}' "
                f"failed (exit {exit_code}) on combined HEAD ({head_sha[:8]}) "
                f"+ {upstream_ref} ({upstream_sha[:8]}).{summary_part}{log_part}{delta_clause}"
            ),
            rejected=(
                "Proceeding with a BEHIND_CLEAN branch whose combined tree with "
                "origin/main fails regression tests (semantic conflict)."
            ),
            reflex=reflex_text,
        ),
    )

  return TrialMergeDecision(
      ok=True,
      status="PASSED",
      head_sha=head_sha,
      upstream_main_sha=upstream_sha,
      upstream_ref=upstream_ref,
      behind_count=behind_count,
      regression_cmd=resolved_cmd,
      subproject=rel_sub,
      exit_code=0,
      upstream_delta=upstream_delta,
      notice=(
          f"TRIAL_MERGE_VERIFIED: Ephemeral worktree merge of HEAD ({head_sha[:8]}) "
          f"+ {upstream_ref} ({upstream_sha[:8]}) passed '{resolved_cmd}'."
      ),
  )


def run_working_tree_trial_merge(
    repo_root: str,
    *,
    head_sha: str,
    tree_hash: str,
    upstream_sha: str,
    upstream_ref: str,
    behind_count: int,
    rel_sub: str,
    resolved_cmd: str,
    timeout_seconds: float,
    extra_env: Optional[Mapping[str, str]] = None,
) -> TrialMergeDecision:
  """Verifies the live working tree merged with ``upstream_sha`` in a detached worktree (GH-702).

  Creates an unreferenced snapshot commit via ``git commit-tree`` over
  ``tree_hash`` (which captures tracked edits, deletions, and untracked files
  from ``ephemeral_git_index``) when the working tree differs from
  ``HEAD^{tree}``, merges ``upstream_sha`` inside an ephemeral detached
  worktree with hooks and GPG signing disabled, runs ``resolved_cmd`` once,
  persists full failure output into the primary workspace
  ``.workflow/state/30_regression_failure.log`` before temporary worktree
  teardown when tests fail (or unlinks stale failure logs on pass), and
  guarantees worktree and symlink teardown via ``SignalTrap`` and
  ``try/finally``. Never mutates live Git refs, ``HEAD``, ``.git/index``, or
  working-tree files (``SCAR-GIT-0025``).

  Args:
    repo_root: Repository root directory.
    head_sha: Live Git ``HEAD`` commit SHA.
    tree_hash: Live working-tree Merkle hash computed via ``ephemeral_git_index``.
    upstream_sha: Resolved upstream commit SHA (for example ``origin/main``).
    upstream_ref: Upstream remote tracking branch ref name.
    behind_count: Number of upstream commits ahead of ``HEAD``.
    rel_sub: Normalized relative subproject path inside ``repo_root``.
    resolved_cmd: Resolved regression command string to execute.
    timeout_seconds: Positive finite timeout budget in seconds.
    extra_env: Optional extra environment variables forwarded to the regression
      subprocess (for example ``MAKEFLOW_TEST_LOCK_HELD=1``).

  Returns:
    ``TrialMergeDecision`` indicating pass or structured semantic/worktree
    ``GateFailure`` with upstream commit summary and ``prepare-sync`` guidance.
  """
  abs_repo = os.path.abspath(repo_root)
  upstream_delta = format_upstream_delta_summary(abs_repo, upstream_ref)

  head_tree_proc = _run_repo_git(
      abs_repo, "rev-parse", "--verify", "-q", f"{head_sha}^{{tree}}"
  )
  head_tree_sha = (
      (head_tree_proc.stdout or "").strip()
      if head_tree_proc.returncode == 0
      else ""
  )

  if head_tree_sha and head_tree_sha == tree_hash:
    base_commit_sha = head_sha
  else:
    snap_proc = _run_repo_git(
        abs_repo,
        "-c",
        "commit.gpgsign=false",
        "-c",
        "user.name=Makeflow Trial Merge",
        "-c",
        "user.email=trial-merge@makeflow.local",
        "commit-tree",
        tree_hash,
        "-p",
        head_sha,
        "-m",
        "Makeflow ephemeral working-tree snapshot",
        timeout=15,
    )
    snap_sha = (snap_proc.stdout or "").strip()
    if snap_proc.returncode != 0 or not snap_sha:
      err = _single_line(
          snap_proc.stderr or snap_proc.stdout or "git commit-tree failed"
      )
      return TrialMergeDecision(
          ok=False,
          status="WORKTREE_ERROR",
          head_sha=head_sha,
          upstream_main_sha=upstream_sha,
          upstream_ref=upstream_ref,
          behind_count=behind_count,
          regression_cmd=resolved_cmd,
          subproject=rel_sub,
          upstream_delta=upstream_delta,
          exit_code=snap_proc.returncode or 1,
          failure=GateFailure(
              scar_id="GIT-0020",
              code="TRIAL_MERGE_WORKTREE_ERROR",
              trigger=f"Failed to snapshot working tree for trial-merge: {err}",
              rejected="Proceeding when ephemeral working-tree snapshot failed.",
              reflex=format_upstream_conflict_reflex(
                  upstream_ref,
                  (),
                  integration_mode="rebase",
                  conflict_kind="semantic",
              ),
          ),
      )
    base_commit_sha = snap_sha

  symlink_paths, setup_cmd = _resolve_trial_merge_config(abs_repo)
  return _execute_detached_trial_merge_worktree(
      abs_repo=abs_repo,
      base_commit_sha=base_commit_sha,
      head_sha=head_sha,
      upstream_sha=upstream_sha,
      upstream_ref=upstream_ref,
      behind_count=behind_count,
      rel_sub=rel_sub,
      resolved_cmd=resolved_cmd,
      eff_timeout=timeout_seconds,
      upstream_delta=upstream_delta,
      symlink_paths=symlink_paths,
      setup_cmd=setup_cmd,
      integration_mode="rebase",
      scar_id="GIT-0020",
      include_delta_in_trigger=True,
      receipt_path=None,
      extra_env=extra_env,
  )


def ensure_trial_merge_verified(
    repo_root: str,
    *,
    explicit_cmd: str = "",
    subproject: str = ".",
    timeout_seconds: Optional[float] = None,
    no_fetch: bool = False,
    state_dir: Optional[str] = None,
    sync: Optional[Dict[str, Any]] = None,
) -> TrialMergeDecision:
  """Verify a BEHIND_CLEAN branch using a fresh cached receipt or a new trial-merge.

  Args:
    repo_root: Repository root directory.
    explicit_cmd: Optional explicit regression command override.
    subproject: Relative subproject path inside ``repo_root``.
    timeout_seconds: Optional positive timeout in seconds.
    no_fetch: When True, inspect local refs without fetching ``origin``.
    state_dir: Optional ``.workflow/state`` directory override.
    sync: Optional pre-computed dictionary from ``inspect_main_sync``.

  Returns:
    ``TrialMergeDecision`` indicating cached pass, fresh pass, not-needed pass,
    or fail-closed error.
  """
  abs_repo = os.path.abspath(repo_root)
  eff_sync = (
      sync
      if sync is not None
      else (
          inspect_main_sync(abs_repo)
          if no_fetch
          else fetch_and_inspect_main_sync(abs_repo)
      )
  )
  status = str(eff_sync.get("status") or "NO_REMOTE")
  upstream_ref = str(eff_sync.get("upstream_ref") or "origin/main")
  behind_count = int(eff_sync.get("behind_count") or 0)
  head_sha, upstream_sha = _resolve_shas(abs_repo, eff_sync, upstream_ref)

  if status in ("NO_REMOTE", "UP_TO_DATE") or behind_count == 0:
    return TrialMergeDecision(
        ok=True,
        status=status,
        head_sha=head_sha,
        upstream_main_sha=upstream_sha,
        upstream_ref=eff_sync.get("upstream_ref"),
        behind_count=behind_count,
        notice=(
            f"TRIAL_MERGE_NOT_NEEDED: Branch is {status} against {upstream_ref}."
        ),
    )

  if status == "BEHIND_CLEAN":
    try:
      _, rel_sub = validate_subproject(abs_repo, subproject)
    except ValueError:
      rel_sub = "."
    receipt_path = _resolve_receipt_path(abs_repo, state_dir=state_dir)
    existing = load_trial_merge_receipt(abs_repo, state_dir=state_dir)
    symlink_paths, setup_cmd = _resolve_trial_merge_config(abs_repo)
    if _is_receipt_fresh(
        existing,
        head_sha=head_sha,
        upstream_main_sha=upstream_sha,
        subproject=rel_sub,
        explicit_cmd=explicit_cmd,
        symlink_paths=symlink_paths,
        setup_cmd=setup_cmd,
    ):
      upstream_delta = format_upstream_delta_summary(abs_repo, upstream_ref)
      rec_cmd = str((existing or {}).get("regression_cmd") or "")
      return TrialMergeDecision(
          ok=True,
          status="CACHED",
          head_sha=head_sha,
          upstream_main_sha=upstream_sha,
          upstream_ref=upstream_ref,
          behind_count=behind_count,
          regression_cmd=rec_cmd,
          subproject=rel_sub,
          exit_code=0,
          upstream_delta=upstream_delta,
          receipt_path=receipt_path,
          cached=True,
          notice=(
              f"TRIAL_MERGE_VERIFIED (cached): HEAD ({head_sha[:8]}) + "
              f"{upstream_ref} ({upstream_sha[:8]}) already passed '{rec_cmd}'."
          ),
      )

  return run_trial_merge_verification(
      abs_repo,
      explicit_cmd=explicit_cmd,
      subproject=subproject,
      timeout_seconds=timeout_seconds,
      no_fetch=no_fetch,
      state_dir=state_dir,
      sync=eff_sync,
  )


def verify_trial_merge_gate(script: Any) -> Optional[GateFailure]:
  """Run the ``verify-trial-merge`` gate for the CLI facade and print its notice.

  Args:
    script: ``WorkflowGatesScript`` supplying ``repo_root``, ``regression_cmd``,
      ``subproject``, ``regression_timeout``, ``as_json``, and ``stdout``.

  Returns:
    The structured ``GateFailure`` when verification blocks, else ``None``.
  """
  decision = ensure_trial_merge_verified(
      script.repo_root,
      explicit_cmd=script.regression_cmd,
      subproject=script.subproject or ".",
      timeout_seconds=script.regression_timeout,
  )
  if decision.failure is not None:
    return decision.failure
  text = json.dumps(decision.to_dict()) if script.as_json else decision.notice
  script.stdout.write(text + "\n")
  return None
