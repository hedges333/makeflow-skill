"""Verified-tree stamp recorder for Makeflow pre-push deduplication (GH-924).

Computes the exact working-tree Git Merkle hash after a passing full
``make test`` run without mutating ``.git/index`` and writes a short-lived
``<tree_sha> <unix_epoch>`` stamp atomically inside ``$(git rev-parse --git-dir)``.
Worktrees stay isolated because each linked worktree owns its own Git directory.
"""

import argparse
from dataclasses import dataclass
import json
import os
import re
import subprocess
import time
from typing import List, Optional

from lib.active_state import atomic_write_text
from lib.base_script import BaseScript
from lib.guards.regression_gate import compute_working_tree_hash

VERIFIED_TREE_STAMP_FILENAME = "makeflow_verified_tree"
DEFAULT_VERIFIED_TREE_TTL_SECONDS = 900
_HEX_SHA_RE = re.compile(r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$")


@dataclass(frozen=True)
class VerifiedTreeResult:
  """Structured outcome of a verified-tree stamp recording attempt.

  Attributes:
    status: Outcome status, either ``"recorded"`` or ``"skipped"``.
    reason: Short machine-readable reason code describing the outcome.
    tree_sha: Hexadecimal Git tree SHA when recorded, otherwise empty string.
    epoch: Unix timestamp in integer seconds written to the stamp, or ``0``.
    stamp_path: Absolute path to the stamp file when written, otherwise empty.
  """

  status: str
  reason: str
  tree_sha: str = ""
  epoch: int = 0
  stamp_path: str = ""


def resolve_git_dir(repo_root: str, *, timeout: int = 15) -> Optional[str]:
  """Resolves the active Git metadata directory for ``repo_root``.

  Uses ``git rev-parse --git-dir`` so linked Git worktrees resolve to their
  isolated worktree metadata directory rather than the shared primary ``.git``
  directory.

  Args:
    repo_root: Path to a candidate Git repository or worktree root.
    timeout: Subprocess timeout in seconds for ``git rev-parse``.

  Returns:
    Absolute path to the Git metadata directory, or ``None`` when ``repo_root``
    is missing or not inside a Git work tree.
  """
  abs_repo = os.path.abspath(repo_root)
  if not os.path.isdir(abs_repo):
    return None
  try:
    inside = subprocess.run(
        ["git", "-C", abs_repo, "rev-parse", "--is-inside-work-tree"],
        capture_output=True,
        text=True,
        check=False,
        timeout=timeout,
    )
    if inside.returncode != 0 or (inside.stdout or "").strip() != "true":
      return None
    proc = subprocess.run(
        ["git", "-C", abs_repo, "rev-parse", "--git-dir"],
        capture_output=True,
        text=True,
        check=False,
        timeout=timeout,
    )
  except (subprocess.SubprocessError, OSError):
    return None

  raw_dir = (proc.stdout or "").strip()
  if proc.returncode != 0 or not raw_dir:
    return None
  if os.path.isabs(raw_dir):
    return os.path.normpath(raw_dir)
  return os.path.normpath(os.path.join(abs_repo, raw_dir))


def record_verified_tree(
    repo_root: str,
    *,
    shard: str = "",
    now_epoch: Optional[int] = None,
) -> VerifiedTreeResult:
  """Records a verified-tree stamp inside the active Git directory.

  Skips stamping when ``shard`` is non-empty (partial shard runs must never
  certify the full tree) or when ``repo_root`` is outside a Git repository.
  Computes the working-tree hash via ``compute_working_tree_hash`` using an
  ephemeral index so ``.git/index`` stays untouched, then atomically writes
  ``<tree_sha> <unix_epoch>`` to ``<git_dir>/makeflow_verified_tree``.

  Args:
    repo_root: Path to the repository or linked worktree root directory.
    shard: Optional ``SHARD`` specifier from ``Makefile`` (empty for full runs).
    now_epoch: Optional Unix epoch integer override for deterministic testing.

  Returns:
    Frozen ``VerifiedTreeResult`` describing whether the stamp was recorded or
    skipped.

  Raises:
    RuntimeError: If Git tree hashing returns a malformed SHA or fails inside a
      valid Git repository.
    ValueError: If ``now_epoch`` is negative.
    OSError: If atomically writing the stamp file inside ``git_dir`` fails.
  """
  if (shard or "").strip():
    return VerifiedTreeResult(status="skipped", reason="sharded_run")

  git_dir = resolve_git_dir(repo_root)
  if git_dir is None or not os.path.isdir(git_dir):
    return VerifiedTreeResult(status="skipped", reason="not_git_repo")

  tree_sha = compute_working_tree_hash(repo_root).strip().lower()
  if not _HEX_SHA_RE.match(tree_sha):
    raise RuntimeError(f"Unexpected Git tree SHA format: {tree_sha!r}")

  epoch = int(time.time()) if now_epoch is None else int(now_epoch)
  if epoch < 0:
    raise ValueError(f"now_epoch must be non-negative, got {epoch!r}")

  stamp_path = os.path.join(git_dir, VERIFIED_TREE_STAMP_FILENAME)
  atomic_write_text(
      stamp_path,
      f"{tree_sha} {epoch}\n",
      prefix=".tmp_verified_tree_",
      suffix=".stamp",
  )
  return VerifiedTreeResult(
      status="recorded",
      reason="verified_full_suite",
      tree_sha=tree_sha,
      epoch=epoch,
      stamp_path=stamp_path,
  )


class RecordVerifiedTreeScript(BaseScript):
  """BaseScript CLI runner that writes a verified-tree stamp after ``make test``."""

  def __init__(self) -> None:
    """Initializes default CLI argument fields."""
    super().__init__()
    self.repo_root: str = "."
    self.shard: str = ""
    self.emit_json: bool = False

  def parse_args(self, args: Optional[List[str]] = None) -> None:
    """Parses CLI options for ``scripts/record_verified_tree.py``.

    Args:
      args: Optional CLI argument list; defaults to ``sys.argv[1:]``.
    """
    parser = argparse.ArgumentParser(
        prog="record_verified_tree.py",
        description=(
            "Record an atomic verified-tree stamp after a passing full make"
            " test run."
        ),
    )
    parser.add_argument(
        "--repo-root",
        default=".",
        help="Git repository or linked worktree root directory.",
    )
    parser.add_argument(
        "--shard",
        default="",
        help="Makefile SHARD value; non-empty values skip stamping.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="emit_json",
        help="Print structured JSON output to stdout.",
    )
    parsed = parser.parse_args(args)
    self.repo_root = parsed.repo_root
    self.shard = parsed.shard
    self.emit_json = bool(parsed.emit_json)

  def run(self) -> int:
    """Records the verified-tree stamp and emits optional JSON status.

    Returns:
      Zero on recorded or cleanly skipped runs; ``1`` on unexpected errors.
    """
    try:
      result = record_verified_tree(self.repo_root, shard=self.shard)
    except (RuntimeError, ValueError, OSError) as exc:
      self.stderr.write(f"record_verified_tree: {exc}\n")
      return 1

    if self.emit_json:
      payload = {
          "status": result.status,
          "reason": result.reason,
          "treeSha": result.tree_sha,
          "epoch": result.epoch,
          "stampPath": result.stamp_path,
      }
      self.stdout.write(json.dumps(payload, sort_keys=True) + "\n")
    return 0
