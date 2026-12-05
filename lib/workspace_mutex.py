"""Multi-Workspace Ticket Mutual Exclusion and Collision Detection (GH-100, SCAR-SYS-08).

Provides atomic directory locking across multiple checkouts of the same repository,
local session registry tracking, stale process ID recovery, and remote branch/issue
conflict checks.
"""

import argparse
from datetime import datetime, timezone
import errno
import hashlib
import json
import logging
import os
import re
import subprocess
import time
from typing import Any, Dict, List, Optional

from lib.active_state import ActiveStateStore
from lib.config.agent_paths import safe_abspath, safe_getcwd
from lib.base_script import BaseScript, SilentArgumentParser
from lib.signal_trap import SignalTrap
from lib.ticket_state import TicketStateStore

logger = logging.getLogger(__name__)

_DEFAULT_LOCK_DIR = os.path.expanduser("~/.workflow/locks")


class WorkspaceMutex:
  """Mutual exclusion and collision guard for multi-workspace Makeflow sessions."""

  def __init__(
      self,
      repo_root: Optional[str] = None,
      lock_dir: Optional[str] = None,
  ) -> None:
    """Initializes the workspace mutex for a repository.

    Args:
      repo_root: Optional repository root path (defaults to current directory).
      lock_dir: Optional lock directory override (defaults to ``~/.workflow/locks``).
    """
    self.repo_root: str = safe_abspath(repo_root or safe_getcwd())
    raw_lock_dir = (
        lock_dir
        or os.environ.get("WORKFLOW_LOCK_DIR")
        or _DEFAULT_LOCK_DIR
    )
    self.lock_dir: str = safe_abspath(os.path.expanduser(raw_lock_dir))
    self.last_remote_issue: Optional[Dict[str, Any]] = None

  def get_repo_hash(self) -> str:
    """Compute repository identity hash via initial git commit or repo path SHA-256.

    Returns:
      Hexadecimal repository identity hash string.
    """
    try:
      proc = subprocess.run(
          ["git", "rev-list", "--max-parents=0", "HEAD"],
          cwd=self.repo_root,
          capture_output=True,
          text=True,
          check=False,
          timeout=5,
      )
      if proc.returncode == 0 and proc.stdout.strip():
        return proc.stdout.strip().splitlines()[0]
    except (subprocess.SubprocessError, OSError):
      pass

    try:
      proc = subprocess.run(
          ["git", "rev-parse", "HEAD"],
          cwd=self.repo_root,
          capture_output=True,
          text=True,
          check=False,
          timeout=5,
      )
      if proc.returncode == 0 and proc.stdout.strip():
        return proc.stdout.strip()
    except (subprocess.SubprocessError, OSError):
      pass

    return hashlib.sha256(self.repo_root.encode("utf-8")).hexdigest()

  def lock_path(self, ticket_id: str) -> str:
    """Return the absolute path to the atomic directory lock.

    Args:
      ticket_id: Ticket identifier string.

    Returns:
      Absolute path to the ``<repo_hash>-<ticket_id>.lock`` directory.
    """
    clean_ticket = ticket_id.strip()
    repo_hash = self.get_repo_hash()
    return os.path.join(self.lock_dir, f"{repo_hash}-{clean_ticket}.lock")

  def is_pid_alive(self, pid: int) -> bool:
    """Check if process ID is actively running using POSIX signal 0.

    Args:
      pid: Operating system process ID.

    Returns:
      True when the process exists, otherwise False.
    """
    if pid <= 0:
      return False
    try:
      os.kill(pid, 0)
      return True
    except ProcessLookupError:
      return False
    except PermissionError:
      return True
    except OSError as exc:
      if exc.errno == errno.ESRCH:
        return False
      if exc.errno == errno.EPERM:
        return True
      return False

  def _read_session(self, lock_dir_path: str) -> Dict[str, Any]:
    session_file = os.path.join(lock_dir_path, "session.json")
    if os.path.isfile(session_file):
      try:
        with open(session_file, "r", encoding="utf-8") as f:
          return json.load(f)
      except (OSError, json.JSONDecodeError):
        pass
    return {}

  def _clean_lock_dir(self, lock_dir_path: str) -> None:
    """Remove contents of a lock directory and the directory itself."""
    try:
      if os.path.isdir(lock_dir_path):
        for fname in os.listdir(lock_dir_path):
          try:
            os.unlink(os.path.join(lock_dir_path, fname))
          except OSError:
            pass
        os.rmdir(lock_dir_path)
    except (FileNotFoundError, OSError):
      pass

  @staticmethod
  def _ticket_ids_match(ticket_id: str, active_id: str) -> bool:
    """Compare lock session ticket ID against active workspace ticket ID.

    Args:
      ticket_id: Ticket identifier recorded in lock session metadata.
      active_id: Active ticket identifier loaded from 10_ticket.json.

    Returns:
      True when both identifiers match case-insensitively or when bare ASCII
      digits match an active GH-<N> or LOCAL-<N> identifier; otherwise False.
    """
    clean_ticket = ticket_id.strip()
    clean_active = active_id.strip()
    if not clean_ticket or not clean_active:
      return False
    if clean_active.lower() == clean_ticket.lower():
      return True
    if re.fullmatch(r"[0-9]+", clean_ticket):
      return clean_active.upper() in (
          f"GH-{clean_ticket}",
          f"LOCAL-{clean_ticket}",
      )
    return False

  def is_session_active(self, session_data: Dict[str, Any]) -> bool:
    """Determine if a recorded workspace session is actively working or stale.

    Args:
      session_data: Parsed session.json dictionary from an atomic lock directory.

    Returns:
      True if the owning process is alive or the locked workspace still tracks
      the same non-completed ticket; otherwise False.
    """
    pid = session_data.get("pid")
    if pid is not None and self.is_pid_alive(int(pid)):
      return True

    ws = session_data.get("workspace_path")
    if not ws or not os.path.isdir(ws):
      return False

    state_dir = os.path.join(ws, ".workflow", "state")
    meta = TicketStateStore(state_dir).load()
    if meta is None or not meta.ticket_id:
      return False

    raw_ticket_id = session_data.get("ticket_id")
    ticket_id = "" if raw_ticket_id is None else str(raw_ticket_id).strip()
    active_id = meta.ticket_id.strip()
    if not self._ticket_ids_match(ticket_id, active_id):
      return False

    active_state = ActiveStateStore(state_dir).load()
    if active_state is not None:
      if active_state.is_complete():
        return False
      if active_state.has_explicit_status():
        return active_state.is_active()

    try:
      next_action = os.path.join(state_dir, "99_next_action.md")
      if os.path.isfile(next_action):
        with open(next_action, "r", encoding="utf-8", errors="replace") as f:
          na_content = f.read()
        if "COMPLETE" in na_content:
          return False

      return True
    except OSError:
      return False

  def acquire(
      self,
      ticket_id: str,
      workspace_path: Optional[str] = None,
      branch_name: Optional[str] = None,
      pid: Optional[int] = None,
  ) -> Dict[str, Any]:
    """Acquire atomic directory lock for a ticket.

    Args:
      ticket_id: Ticket identifier to lock.
      workspace_path: Optional workspace directory path (defaults to ``repo_root``).
      branch_name: Optional active Git branch name override.
      pid: Optional owning process ID (defaults to current PID).

    Returns:
      Dictionary with ``acquired`` boolean, ``lock_path``, and session or
      collision details.
    """
    os.makedirs(self.lock_dir, exist_ok=True)
    lp = self.lock_path(ticket_id)
    ws = safe_abspath(workspace_path or self.repo_root)
    p = os.getpid() if pid is None else int(pid)

    current_branch = branch_name
    if current_branch is None and ws:
      try:
        proc = subprocess.run(
            ["git", "branch", "--show-current"],
            cwd=ws,
            capture_output=True,
            text=True,
            check=False,
            timeout=5,
        )
        if proc.returncode == 0:
          current_branch = proc.stdout.strip()
      except (subprocess.SubprocessError, OSError):
        current_branch = ""

    for _ in range(5):
      try:
        os.mkdir(lp)
        # Lock acquired successfully
        session_data = {
            "repo_root": self.repo_root,
            "repo_hash": self.get_repo_hash(),
            "ticket_id": ticket_id,
            "workspace_path": ws,
            "branch_name": current_branch or "",
            "pid": p,
            "created_at_utc": datetime.now(timezone.utc).isoformat(),
        }
        session_file = os.path.join(lp, "session.json")
        try:
          with open(session_file, "w", encoding="utf-8") as f:
            json.dump(session_data, f, indent=2)
          return {
              "acquired": True,
              "lock_path": lp,
              "session": session_data,
          }
        except (FileNotFoundError, OSError):
          continue
      except FileExistsError:
        session_data = {}
        for _ in range(3):
          session_data = self._read_session(lp)
          if session_data:
            break
          time.sleep(0.05)

        if session_data:
          existing_ws = session_data.get("workspace_path")
          if existing_ws and safe_abspath(existing_ws) == ws:
            return {
                "acquired": True,
                "reentrant": True,
                "lock_path": lp,
                "session": session_data,
            }
          if self.is_session_active(session_data):
            return {
                "acquired": False,
                "reason": "COLLISION",
                "lock_path": lp,
                "session": session_data,
            }

        # Stale lock from dead process or uninitialized directory
        self._clean_lock_dir(lp)

    return {
        "acquired": False,
        "reason": "ACQUIRE_TIMEOUT",
        "lock_path": lp,
        "session": self._read_session(lp),
    }

  def release(self, ticket_id: str) -> bool:
    """Release atomic directory lock and remove session metadata.

    Args:
      ticket_id: Ticket identifier whose lock should be released.

    Returns:
      True when an existing lock was removed, otherwise False.
    """
    lp = self.lock_path(ticket_id)
    if not os.path.exists(lp):
      return False
    self._clean_lock_dir(lp)
    return not os.path.exists(lp)

  def release_workspace(self, workspace_path: Optional[str] = None) -> List[str]:
    """Release all locks owned by the given workspace path.

    Args:
      workspace_path: Optional workspace path (defaults to ``repo_root``).

    Returns:
      List of released ticket identifiers or lock directory basenames.
    """
    ws = safe_abspath(workspace_path or self.repo_root)
    released = []
    if not os.path.isdir(self.lock_dir):
      return released
    for fname in os.listdir(self.lock_dir):
      if fname.endswith(".lock"):
        lp = os.path.join(self.lock_dir, fname)
        if os.path.isdir(lp):
          sess = self._read_session(lp)
          sess_ws = sess.get("workspace_path")
          if sess_ws and safe_abspath(sess_ws) == ws:
            ticket = sess.get("ticket_id", "")
            self._clean_lock_dir(lp)
            released.append(ticket or fname)
    return released

  def register_signal_trap(self, ticket_id: str) -> None:
    """Register lock directory with ``SignalTrap`` for cleanup on termination.

    Args:
      ticket_id: Ticket identifier whose lock should be cleaned up on exit.
    """
    lp = self.lock_path(ticket_id)
    trap = SignalTrap.get_instance()
    trap.register_lock_dir(lp)
    trap.register_cleanup(self.release, ticket_id)

  def check_remote(
      self, ticket_id: str, hosting_mode: str = "GITHUB"
  ) -> Dict[str, Any]:
    """Check remote repository or tracker for concurrent work.

    Args:
      ticket_id: Ticket identifier to inspect.
      hosting_mode: Hosting mode (``"GITHUB"`` or ``"PURE_GIT"``).

    Returns:
      Dictionary with ``conflict`` boolean, ``hosting_mode``, and optional issue details.
    """
    self.last_remote_issue = None
    mode = hosting_mode.upper()
    if mode == "GITHUB":
      m = re.search(r"\d+", ticket_id)
      issue_num = m.group(0) if m else ticket_id
      try:
        proc = subprocess.run(
            [
                "gh",
                "issue",
                "view",
                issue_num,
                "--json",
                "number,title,url,assignees,labels",
            ],
            cwd=self.repo_root,
            capture_output=True,
            text=True,
            check=False,
            timeout=10,
        )
        if proc.returncode == 0:
          data = json.loads(proc.stdout)
          if not isinstance(data, dict):
            return {
                "conflict": False,
                "hosting_mode": "GITHUB",
                "error": "Unexpected non-object JSON payload from gh issue view",
            }
          self.last_remote_issue = data
          raw_assignees = data.get("assignees", [])
          assignees = [
              a.get("login") for a in raw_assignees if isinstance(a, dict) and a.get("login")
          ]
          raw_labels = data.get("labels", [])
          labels = [
              l.get("name") for l in raw_labels if isinstance(l, dict) and l.get("name")
          ]
          has_in_progress = any(
              "in-progress" in l.lower() or "in progress" in l.lower()
              for l in labels
          )
          if assignees or has_in_progress:
            return {
                "conflict": True,
                "hosting_mode": "GITHUB",
                "reason": "REMOTE_ASSIGNED_OR_IN_PROGRESS",
                "assignees": assignees,
                "labels": labels,
            }
          return {
              "conflict": False,
              "hosting_mode": "GITHUB",
              "assignees": assignees,
              "labels": labels,
          }
        return {
            "conflict": False,
            "hosting_mode": "GITHUB",
            "error": (proc.stderr or "").strip(),
        }
      except (subprocess.SubprocessError, OSError, json.JSONDecodeError) as exc:
        return {
            "conflict": False,
            "hosting_mode": "GITHUB",
            "error": str(exc),
        }

    if mode == "PURE_GIT":
      try:
        proc = subprocess.run(
            ["git", "ls-remote", "origin", f"*/{ticket_id}-*"],
            cwd=self.repo_root,
            capture_output=True,
            text=True,
            check=False,
            timeout=10,
        )
        refs = [
            ln.strip() for ln in proc.stdout.splitlines() if ln.strip()
        ]
        if refs:
          return {
              "conflict": True,
              "hosting_mode": "PURE_GIT",
              "reason": "REMOTE_BRANCH_EXISTS",
              "refs": refs,
          }
        return {
            "conflict": False,
            "hosting_mode": "PURE_GIT",
            "refs": [],
        }
      except (subprocess.SubprocessError, OSError) as exc:
        return {
            "conflict": False,
            "hosting_mode": "PURE_GIT",
            "error": str(exc),
        }

    return {"conflict": False, "hosting_mode": mode}

  def check_dependencies(
      self, ticket_id: str, hosting_mode: str = "GITHUB"
  ) -> Dict[str, Any]:
    """Check if a ticket is blocked by open upstream issues.

    Args:
      ticket_id: Ticket identifier to inspect.
      hosting_mode: Hosting mode (``"GITHUB"`` or ``"PURE_GIT"``).

    Returns:
      Dictionary with ``blocked``, ``blocking_count``, ``open_blockers``, and ``hosting_mode``.
    """
    mode = hosting_mode.upper()
    clean_ticket = (ticket_id or "").strip().upper()
    if mode != "GITHUB" or clean_ticket.startswith("LOCAL-"):
      from lib.local_tickets import LocalTicketStore

      store = LocalTicketStore(repo_root=self.repo_root, lock_dir=self.lock_dir)
      local_dep = store.check_local_dependencies(ticket_id)
      return {
          "blocked": bool(local_dep.get("blocked", False)),
          "blocking_count": int(local_dep.get("blocking_count", 0)),
          "open_blockers": list(local_dep.get("open_blockers", [])),
          "hosting_mode": hosting_mode,
      }

    m = re.search(r"\d+", ticket_id)
    if not m:
      return {
          "blocked": False,
          "blocking_count": 0,
          "open_blockers": [],
          "hosting_mode": hosting_mode,
      }

    issue_num = int(m.group(0))
    query = """
query($owner: String!, $repo: String!, $issue: Int!) {
  repository(owner: $owner, name: $repo) {
    issue(number: $issue) {
      issueDependenciesSummary {
        totalBlockedBy
      }
      blockedBy(first: 20) {
        totalCount
        nodes {
          number
          title
          state
        }
      }
    }
  }
}
"""
    try:
      proc = subprocess.run(
          [
              "gh",
              "api",
              "graphql",
              "-F",
              "owner=:owner",
              "-F",
              "repo=:repo",
              "-F",
              f"issue={issue_num}",
              "-f",
              f"query={query}",
          ],
          cwd=self.repo_root,
          capture_output=True,
          text=True,
          check=False,
          timeout=10,
      )
      if proc.returncode == 0:
        data = json.loads(proc.stdout)
        issue_data = (
            data.get("data", {}).get("repository", {}).get("issue") or {}
        )
        blocked_by = issue_data.get("blockedBy", {})
        nodes = blocked_by.get("nodes", []) if isinstance(blocked_by, dict) else []
        open_blockers = [
            n for n in nodes if isinstance(n, dict) and n.get("state") == "OPEN"
        ]
        return {
            "blocked": len(open_blockers) > 0,
            "blocking_count": len(open_blockers),
            "open_blockers": open_blockers,
            "hosting_mode": "GITHUB",
        }
      return {
          "blocked": False,
          "blocking_count": 0,
          "open_blockers": [],
          "hosting_mode": "GITHUB",
          "error": (proc.stderr or "").strip(),
      }
    except (subprocess.SubprocessError, OSError, json.JSONDecodeError) as exc:
      return {
          "blocked": False,
          "blocking_count": 0,
          "open_blockers": [],
          "hosting_mode": "GITHUB",
          "error": str(exc),
      }

  def claim_issue(self, ticket_id: str) -> Dict[str, Any]:
    """Claim a GitHub issue by assigning ``@me`` and adding ``in-progress`` label.

    Args:
      ticket_id: GitHub ticket identifier.

    Returns:
      Dictionary with ``claimed`` boolean, ``ticket_id``, ``issue_num``, and optional error.
    """
    m = re.search(r"\d+", ticket_id)
    issue_num = m.group(0) if m else ticket_id
    try:
      proc = subprocess.run(
          [
              "gh",
              "issue",
              "edit",
              issue_num,
              "--add-assignee",
              "@me",
              "--add-label",
              "in-progress",
          ],
          cwd=self.repo_root,
          capture_output=True,
          text=True,
          check=False,
          timeout=10,
      )
      if proc.returncode == 0:
        return {"claimed": True, "ticket_id": ticket_id, "issue_num": issue_num}
      return {
          "claimed": False,
          "ticket_id": ticket_id,
          "issue_num": issue_num,
          "error": (proc.stderr or "").strip(),
      }
    except (subprocess.SubprocessError, OSError) as exc:
      return {
          "claimed": False,
          "ticket_id": ticket_id,
          "issue_num": issue_num,
          "error": str(exc),
      }


class WorkspaceMutexScript(BaseScript):
  """BaseScript lifecycle runner for WorkspaceMutex CLI commands."""

  def __init__(self) -> None:
    """Initializes default workspace mutex CLI state."""
    super().__init__()
    self.repo_root: str = safe_getcwd("") or ""
    self.lock_dir: Optional[str] = None
    self.ticket: str = ""
    self.branch: Optional[str] = None
    self.pid: Optional[int] = None
    self.mode: str = "GITHUB"
    self.as_json: bool = False
    self.subcommand: str = ""

  def parse_args(self, args: Optional[List[str]] = None) -> None:
    """Parses workspace mutex CLI subcommands and options.

    Args:
      args: Optional CLI argument list.
    """
    super().parse_args(args)
    parser = SilentArgumentParser(
        prog="workspace_mutex.py",
        description="Multi-workspace ticket mutual exclusion and collision detection (SCAR-SYS-08).",
        epilog=(
            "Examples:\n"
            "  python3 scripts/workspace_mutex.py acquire --ticket GH-170 --json\n"
            "  python3 scripts/workspace_mutex.py status --ticket GH-170\n"
            "  python3 scripts/workspace_mutex.py release --ticket GH-170"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--repo-root",
        default=None,
        help="Repository root directory.",
    )
    parser.add_argument(
        "--lock-dir",
        default=None,
        help="Directory for workspace mutual exclusion locks (defaults to ~/.workflow/locks).",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Emit output as JSON.",
    )

    subparsers = parser.add_subparsers(
        dest="subcommand",
        parser_class=SilentArgumentParser,
        help="Workspace mutex subcommand to execute.",
    )

    p_acq = subparsers.add_parser(
        "acquire",
        help="Acquire an atomic directory lock for a ticket.",
        description="Acquire an atomic directory lock for a ticket in the current workspace.",
        epilog="Example:\n  python3 scripts/workspace_mutex.py acquire --ticket GH-170 --json",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p_acq.add_argument(
        "--ticket",
        required=True,
        help="Ticket identifier to lock (for example GH-170 or LOCAL-1).",
    )
    p_acq.add_argument(
        "--branch",
        default=None,
        help="Optional Git branch name associated with the session.",
    )
    p_acq.add_argument(
        "--pid",
        type=int,
        default=None,
        help="Optional process ID owning the session (defaults to current PID).",
    )

    p_rel = subparsers.add_parser(
        "release",
        help="Release the atomic directory lock for a ticket.",
        description="Release the atomic directory lock and session metadata for a ticket.",
        epilog="Example:\n  python3 scripts/workspace_mutex.py release --ticket GH-170",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p_rel.add_argument(
        "--ticket",
        required=True,
        help="Ticket identifier to unlock.",
    )

    p_stat = subparsers.add_parser(
        "status",
        help="Inspect lock status and session metadata for a ticket.",
        description="Check whether a ticket is currently locked and whether the owning PID is alive.",
        epilog="Example:\n  python3 scripts/workspace_mutex.py status --ticket GH-170 --json",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p_stat.add_argument(
        "--ticket",
        required=True,
        help="Ticket identifier to inspect.",
    )

    p_rem = subparsers.add_parser(
        "check-remote",
        help="Check remote issue tracker or Git origin for concurrent work on a ticket.",
        description="Check GitHub assignees/labels or remote Git branches for concurrent activity on a ticket.",
        epilog="Example:\n  python3 scripts/workspace_mutex.py check-remote --ticket GH-170 --mode GITHUB",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p_rem.add_argument(
        "--ticket",
        required=True,
        help="Ticket identifier to check.",
    )
    p_rem.add_argument(
        "--mode",
        default="GITHUB",
        help="Hosting mode: GITHUB or PURE_GIT (default GITHUB).",
    )

    p_dep = subparsers.add_parser(
        "check-dependencies",
        help="Check whether a ticket is blocked by open upstream issues.",
        description="Query GitHub GraphQL issue dependencies to check for open blocking issues.",
        epilog="Example:\n  python3 scripts/workspace_mutex.py check-dependencies --ticket GH-170 --json",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p_dep.add_argument(
        "--ticket",
        required=True,
        help="Ticket identifier to check.",
    )
    p_dep.add_argument(
        "--mode",
        default="GITHUB",
        help="Hosting mode: GITHUB or PURE_GIT (default GITHUB).",
    )

    p_claim = subparsers.add_parser(
        "claim-issue",
        help="Claim a GitHub issue by assigning @me and adding the in-progress label.",
        description="Assign @me and add the in-progress label to the remote GitHub issue.",
        epilog="Example:\n  python3 scripts/workspace_mutex.py claim-issue --ticket GH-170",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p_claim.add_argument(
        "--ticket",
        required=True,
        help="Ticket identifier to claim.",
    )

    for subparser, has_lock_dir, json_help in (
        (p_acq, True, "Emit lock acquisition result as JSON."),
        (p_rel, True, "Emit release result as JSON."),
        (p_stat, True, "Emit status output as JSON."),
        (p_rem, False, "Emit remote check result as JSON."),
        (p_dep, False, "Emit dependency check result as JSON."),
        (p_claim, False, "Emit claim result as JSON."),
    ):
      subparser.add_argument(
          "--repo-root",
          default=None,
          dest="sub_repo_root",
          help="Repository root directory.",
      )
      if has_lock_dir:
        subparser.add_argument(
            "--lock-dir",
            default=None,
            dest="sub_lock_dir",
            help="Directory for workspace mutual exclusion locks.",
        )
      subparser.add_argument(
          "--json",
          action="store_true",
          dest="sub_json",
          help=json_help,
      )

    ns = parser.parse_args(self.raw_args)
    if not ns.subcommand:
      parser.error(
          "Specify a subcommand: acquire, release, status, check-remote, check-dependencies, or claim-issue."
      )

    self.subcommand = ns.subcommand
    self.repo_root = safe_abspath(
        getattr(ns, "sub_repo_root", None)
        or getattr(ns, "repo_root", None)
        or safe_getcwd()
    )
    self.lock_dir = (
        getattr(ns, "sub_lock_dir", None)
        or getattr(ns, "lock_dir", None)
    )
    self.ticket = getattr(ns, "ticket", "")
    self.branch = getattr(ns, "branch", None)
    self.pid = getattr(ns, "pid", None)
    self.mode = getattr(ns, "mode", "GITHUB")
    self.as_json = bool(ns.as_json or getattr(ns, "sub_json", False))

  def run(self) -> int:
    """Executes the selected workspace mutex CLI subcommand.

    Returns:
      Process exit code (0 on success, 2 on collision or blocker, 1 on failure).
    """
    mutex = WorkspaceMutex(repo_root=self.repo_root, lock_dir=self.lock_dir)

    if self.subcommand == "acquire":
      res = mutex.acquire(
          ticket_id=self.ticket,
          workspace_path=self.repo_root,
          branch_name=self.branch,
          pid=self.pid,
      )
      if self.as_json:
        self.stdout.write(json.dumps(res, indent=2) + "\n")
      else:
        if res.get("acquired"):
          self.stdout.write(f"Acquired lock: {res.get('lock_path')}\n")
        else:
          self.stderr.write(
              f"Failed to acquire lock: {res.get('reason')} "
              f"held by PID {res.get('session', {}).get('pid')} "
              f"in {res.get('session', {}).get('workspace_path')}\n"
          )
      return 0 if res.get("acquired") else 2

    if self.subcommand == "release":
      released = mutex.release(self.ticket)
      if self.as_json:
        self.stdout.write(json.dumps({"released": released, "ticket": self.ticket}, indent=2) + "\n")
      else:
        self.stdout.write(f"Released lock for ticket {self.ticket}: {released}\n")
      return 0

    if self.subcommand == "status":
      lp = mutex.lock_path(self.ticket)
      locked = os.path.isdir(lp)
      session_data = mutex._read_session(lp) if locked else {}
      alive = mutex.is_pid_alive(session_data.get("pid", 0)) if locked else False
      data = {
          "ticket": self.ticket,
          "locked": locked,
          "lock_path": lp,
          "alive": alive,
          "session": session_data,
      }
      if self.as_json:
        self.stdout.write(json.dumps(data, indent=2) + "\n")
      else:
        self.stdout.write(f"Ticket {self.ticket} locked={locked} alive={alive}\n")
      return 0

    if self.subcommand == "check-remote":
      res = mutex.check_remote(self.ticket, hosting_mode=self.mode)
      if self.as_json:
        self.stdout.write(json.dumps(res, indent=2) + "\n")
      else:
        self.stdout.write(f"Remote check conflict: {res.get('conflict')}\n")
      return 2 if res.get("conflict") else 0

    if self.subcommand == "check-dependencies":
      res = mutex.check_dependencies(self.ticket, hosting_mode=self.mode)
      if self.as_json:
        self.stdout.write(json.dumps(res, indent=2) + "\n")
      else:
        self.stdout.write(f"Dependencies check blocked: {res.get('blocked')}\n")
      return 2 if res.get("blocked") else 0

    if self.subcommand == "claim-issue":
      res = mutex.claim_issue(self.ticket)
      if self.as_json:
        self.stdout.write(json.dumps(res, indent=2) + "\n")
      else:
        self.stdout.write(f"Claim issue {self.ticket}: {res.get('claimed')}\n")
      return 0 if res.get("claimed") else 1

    return 1
