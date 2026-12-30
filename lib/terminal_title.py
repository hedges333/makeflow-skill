"""Dynamically detects terminal capabilities and updates terminal titles (GH-103, GH-113, GH-224).

Detects whether running in an interactive terminal supporting title changes (OSC 0,
tmux DCS passthrough, GNU screen), resolves directory name, active ticket ID, and issue tag,
and sets the terminal title to '{dir_name}/: {ticket_number} {issue_tag}'.
"""

import argparse
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
from typing import Any, Callable, Dict, List, Mapping, Optional, TextIO, Tuple

from lib.config.agent_paths import safe_abspath, safe_getcwd
from lib.base_script import BaseScript, SilentArgumentParser
from lib.ticket_state import TicketStateStore
from lib.trackers.registry import (
    parse_slug_from_branch,
    parse_ticket_from_branch,
)

_BRANCH_TICKET_RE = re.compile(
    r"^(?:feat|fix|ticket)/(?:local-([1-9][0-9]*)|([1-9][0-9]*))(?:-|$)"
)
_BRANCH_SLUG_RE = re.compile(
    r"^(?:feat|fix|ticket)/(?:local-[1-9][0-9]*|[1-9][0-9]*)-(.*)$"
)
_BRANCH_GENERIC_SLUG_RE = re.compile(
    r"^(?:feat|fix|ticket)/(.*)$"
)
_TEMP_PATTERN_RE = re.compile(
    r"^tmp(?:[a-z0-5]{8}|[a-z0-9_]{6,})$", re.IGNORECASE
)
_TEMP_IN_STRING_RE = re.compile(
    r"(?:^|[/\\]|\btmp)tmp(?:[a-z0-5]{8}|[a-z0-9_]{6,})\b", re.IGNORECASE
)
_PTY_DEVICE_RE = re.compile(
    r"^/dev/(?:pts/\d+|ttys\d+|pty[p-za-e][0-9a-f])$"
)


def _has_temp_segment_under_root(candidate: str, temp_root: str) -> bool:
  """Checks whether candidate lies beneath temp_root with a tmp-prefixed segment.

  Args:
    candidate: Normalized candidate path.
    temp_root: Normalized system temporary root path.

  Returns:
    True if any path component under temp_root begins with 'tmp', else False.
  """
  if not candidate or not temp_root:
    return False
  if not os.path.isabs(candidate) or not os.path.isabs(temp_root):
    return False
  norm_cand = os.path.normpath(candidate)
  norm_root = os.path.normpath(temp_root)
  try:
    if os.path.commonpath([norm_root, norm_cand]) != norm_root:
      return False
  except ValueError:
    return False
  if norm_cand == norm_root:
    return False
  rel = os.path.relpath(norm_cand, norm_root)
  parts = [p for p in rel.replace("\\", "/").split("/") if p and p != "."]
  return any(part.lower().startswith("tmp") for part in parts)


def is_temporary_directory_name(path_or_name: str) -> bool:
  """Detects whether a directory path or name matches temporary directory patterns.

  Args:
    path_or_name: Directory path or basename candidate.

  Returns:
    True when path_or_name points to or lives inside a temporary directory.
  """
  if not path_or_name:
    return False
  clean = str(path_or_name).strip()
  base = os.path.basename(clean.rstrip("/\\"))
  if _TEMP_PATTERN_RE.match(base):
    return True
  norm = os.path.normpath(clean)
  norm_fwd = norm.replace("\\", "/")
  if norm_fwd.startswith("/tmp/tmp") or "/tmp/tmp" in norm_fwd:
    return True
  temp_dir = tempfile.gettempdir()
  real_temp = os.path.realpath(temp_dir)
  candidates = [norm]
  if os.path.isabs(norm):
    candidates.append(os.path.realpath(norm))
  for cand in candidates:
    for t_root in (temp_dir, real_temp):
      if _has_temp_segment_under_root(cand, t_root):
        return True
  return False


_CONTROL_CHAR_RE = re.compile(r"[\x00-\x1f\x7f-\x9f]")


def sanitize_terminal_title(title: str) -> str:
  """Removes control characters, newlines, escapes, and backticks from title.

  Args:
    title: Raw terminal title or component string.

  Returns:
    Sanitized single-line string safe for terminal escape sequences.
  """
  if not title:
    return ""
  # Replace line breaks, carriage returns, and tabs with a single space
  cleaned = re.sub(r"[\r\n\t]+", " ", str(title))
  # Remove C0/C1 control characters and markdown backticks
  cleaned = _CONTROL_CHAR_RE.sub("", cleaned).replace("`", "")
  # Collapse multiple consecutive whitespace characters and strip
  return re.sub(r"\s+", " ", cleaned).strip()


class StreamProxy:
  """Proxy wrapper for text streams with optional isatty override."""

  def __init__(self, stream: TextIO, force_isatty: bool = False):
    """Initializes the stream proxy.

    Args:
      stream: Underlying text stream object.
      force_isatty: Force ``isatty()`` to return True when set.
    """
    self._stream = stream
    self._force_isatty = force_isatty

  def isatty(self) -> bool:
    """Reports whether the proxied stream is an interactive TTY.

    Returns:
      True when forced or when the underlying stream is a TTY.
    """
    if self._force_isatty:
      return True
    return getattr(self._stream, "isatty", lambda: False)()

  def write(self, s: str) -> int:
    """Writes text to the underlying stream.

    Args:
      s: Text string to write.

    Returns:
      Number of characters written.
    """
    return self._stream.write(s)

  def flush(self) -> None:
    """Flushes the underlying stream if supported."""
    if hasattr(self._stream, "flush"):
      self._stream.flush()

  def __getattr__(self, name: str) -> Any:
    """Delegates unknown attribute lookups to the wrapped stream.

    Args:
      name: Attribute identifier to resolve.

    Returns:
      Resolved attribute from the underlying stream.
    """
    return getattr(self._stream, name)


def detect_terminal_capability(
    stream: Optional[TextIO] = None,
    env: Optional[Dict[str, str]] = None,
) -> Tuple[bool, str]:
  """Detects if terminal window or tab title can be changed and returns mechanism.

  Args:
    stream: Optional output stream to check for TTY status.
    env: Optional environment variable mapping override.

  Returns:
    Tuple of (can_change, mechanism). Possible mechanisms are 'xterm_osc',
    'tmux', 'screen', or rejection reasons ('non_tty', 'disabled',
    'dumb_term', 'unsupported_term', 'missing_term', 'unrecognized_term').
  """
  target_env = os.environ if env is None else env

  # Opt-out variable
  disabled = target_env.get("MAKEFLOW_DISABLE_TERMINAL_TITLE", "").strip().lower()
  if disabled in ("1", "true", "yes", "on"):
    return False, "disabled"

  # Stream interactive check
  if stream is not None:
    is_tty = getattr(stream, "isatty", lambda: False)()
    if not is_tty:
      return False, "non_tty"

  term = target_env.get("TERM", "").strip()
  if term in ("linux", "cons25"):
    return False, "unsupported_term"

  # Multiplexer detection (checked before TERM=dumb in case subshell clamps TERM)
  if target_env.get("TMUX") or term.startswith("tmux"):
    return True, "tmux"

  if target_env.get("STY") or term.startswith("screen"):
    return True, "screen"

  # Modern terminal emulators and IDEs
  term_prog = target_env.get("TERM_PROGRAM", "").strip()
  if term_prog in (
      "iTerm.app",
      "Apple_Terminal",
      "vscode",
      "WezTerm",
      "Hyper",
      "ghostty",
      "Tabby",
  ):
    return True, "xterm_osc"

  if (
      target_env.get("WT_SESSION")
      or target_env.get("KITTY_WINDOW_ID")
      or target_env.get("ALACRITTY_LOG")
      or target_env.get("KONSOLE_VERSION")
      or target_env.get("VTE_VERSION")
  ):
    return True, "xterm_osc"

  if not term:
    return False, "missing_term"

  if term == "dumb":
    return False, "dumb_term"

  # Known standard XTerm-compatible terminals
  if term.startswith((
      "xterm",
      "rxvt",
      "alacritty",
      "kitty",
      "foot",
      "contour",
      "st-",
      "st",
  )):
    return True, "xterm_osc"

  return False, "unrecognized_term"


def generate_escape_sequence(title: str, mechanism: str) -> str:
  """Generates escape sequence string for setting terminal window/tab title.

  Args:
    title: Display title string to sanitize and encode.
    mechanism: Terminal mechanism (``xterm_osc``, ``tmux``, or ``screen``).

  Returns:
    Formatted escape sequence string, or ``""`` when unsupported or empty.
  """
  if not title or not mechanism:
    return ""
  safe_title = sanitize_terminal_title(title)
  if not safe_title:
    return ""
  if mechanism == "xterm_osc":
    return f"\033]0;{safe_title}\007"
  if mechanism == "tmux":
    return f"\033Ptmux;\033\033]0;{safe_title}\007\033\\"
  if mechanism == "screen":
    return f"\033k{safe_title}\033\\"
  return ""


def detect_project_name(
    repo_root: Optional[str] = None,
    git_remote_url: Optional[str] = None,
    env: Optional[Dict[str, str]] = None,
) -> str:
  """Detects project name from Git remote origin, local package manifests, or directory name.

  Args:
    repo_root: Optional repository root directory path.
    git_remote_url: Optional pre-fetched Git remote URL override.
    env: Optional environment variable mapping.

  Returns:
    Detected project name string, or ``""`` for temporary directories.
  """
  root = safe_abspath(repo_root or safe_getcwd())

  # Check Git remote origin URL
  remote_url = git_remote_url
  if remote_url is None and root:
    try:
      proc = subprocess.run(
          ["git", "config", "--get", "remote.origin.url"],
          cwd=root,
          capture_output=True,
          text=True,
          check=False,
          timeout=5,
      )
      if proc.returncode == 0:
        remote_url = proc.stdout.strip()
    except (subprocess.SubprocessError, OSError):
      remote_url = None

  if remote_url:
    cleaned = remote_url.strip()
    if cleaned.endswith(".git"):
      cleaned = cleaned[:-4]
    if ":" in cleaned and not cleaned.startswith(("http://", "https://")):
      parts = cleaned.split(":")[-1].split("/")
      candidate = parts[-1].strip()
      if candidate and not is_temporary_directory_name(candidate):
        return candidate
    else:
      parts = cleaned.rstrip("/").split("/")
      candidate = parts[-1].strip()
      if candidate and not is_temporary_directory_name(candidate):
        return candidate

  if not root:
    return ""

  # Check local package manifests
  manifest_candidates = [
      ("plugin.json", "json", "name"),
      ("package.json", "json", "name"),
  ]
  for fname, ftype, key in manifest_candidates:
    fpath = os.path.join(root, fname)
    if os.path.isfile(fpath):
      try:
        with open(fpath, "r", encoding="utf-8") as f:
          if ftype == "json":
            data = json.load(f)
            if isinstance(data, dict) and isinstance(data.get(key), str):
              name_val = data[key].strip()
              if name_val and not is_temporary_directory_name(name_val):
                return name_val
      except (json.JSONDecodeError, OSError, UnicodeDecodeError):
        pass

  base = os.path.basename(root)
  if is_temporary_directory_name(base) or is_temporary_directory_name(root):
    return ""
  return base


def detect_directory_name(repo_root: Optional[str] = None) -> str:
  """Detects the bare unqualified directory name for a repository root.

  Args:
    repo_root: Optional repository path. Defaults to current working directory.

  Returns:
    Sanitized directory basename, or empty string for root or temporary paths.
  """
  root = safe_abspath(repo_root or safe_getcwd())
  if not root:
    return ""
  base = os.path.basename(root)
  cleaned = sanitize_terminal_title(base)
  if (
      not cleaned
      or is_temporary_directory_name(base)
      or is_temporary_directory_name(root)
      or is_temporary_directory_name(cleaned)
  ):
    return ""
  return cleaned


def detect_ticket_id(
    repo_root: Optional[str] = None,
    branch: Optional[str] = None,
    env: Optional[Dict[str, str]] = None,
) -> str:
  """Detects active ticket ID from ``10_ticket.json`` or Git branch name.

  Args:
    repo_root: Optional repository root directory path.
    branch: Optional active Git branch name override.
    env: Optional environment variable mapping.

  Returns:
    Normalized ticket identifier (for example ``GH-42`` or ``LOCAL-1``), or ``""``.
  """
  root = "" if (repo_root is None and branch) else safe_abspath(repo_root or safe_getcwd())

  # 1. Structured JSON state .workflow/state/10_ticket.json
  if root:
    meta = TicketStateStore.from_repo_root(root).load()
    if meta is not None and meta.ticket_id:
      return meta.ticket_id

  # 2. Git branch fallback
  current_branch = branch
  if current_branch is None and root:
    try:
      proc = subprocess.run(
          ["git", "branch", "--show-current"],
          cwd=root,
          capture_output=True,
          text=True,
          check=False,
          timeout=5,
      )
      if proc.returncode == 0:
        current_branch = proc.stdout.strip()
    except (subprocess.SubprocessError, OSError):
      current_branch = None

  if current_branch:
    parsed_ticket = parse_ticket_from_branch(current_branch)
    if parsed_ticket:
      if (
          parsed_ticket.startswith("GH-")
          and root
          and os.path.isdir(root)
          and re.match(r"^(?:feat|fix|ticket)/[1-9][0-9]*(?:-|$)", current_branch, re.IGNORECASE)
      ):
        try:
          from lib.config import resolve_workflow_config
          from lib.forges.registry import detect_forge_from_remote_url

          cfg = resolve_workflow_config(workspace_dir=root)
          t_prov = str((cfg.get("tracker") or {}).get("provider") or "auto").strip().lower()
          f_prov = str((cfg.get("forge") or {}).get("provider") or "auto").strip().lower()
          is_gitlab = t_prov == "gitlab" or (t_prov == "auto" and f_prov == "gitlab")
          if not is_gitlab and t_prov == "auto" and f_prov == "auto":
            r_proc = subprocess.run(
                ["git", "remote", "get-url", "origin"],
                cwd=root,
                capture_output=True,
                text=True,
                check=False,
                timeout=3,
            )
            if r_proc.returncode == 0:
              is_gitlab = detect_forge_from_remote_url(r_proc.stdout or "") == "gitlab"
          if is_gitlab:
            return f"GL-{parsed_ticket[3:]}"
        except (ImportError, OSError, subprocess.SubprocessError):
          pass
      return parsed_ticket
    bm = _BRANCH_TICKET_RE.match(current_branch)
    if bm:
      local_num, gh_num = bm.groups()
      if local_num:
        return f"LOCAL-{local_num}"
      if gh_num:
        return f"GH-{gh_num}"

  return ""


def detect_issue_tag(
    repo_root: Optional[str] = None,
    branch: Optional[str] = None,
    env: Optional[Dict[str, str]] = None,
) -> str:
  """Extracts active issue tag from ``10_ticket.json`` or Git branch slug.

  Args:
    repo_root: Optional repository root directory path.
    branch: Optional active Git branch name override.
    env: Optional environment variable mapping.

  Returns:
    Sanitized issue tag string, or ``""`` when unavailable.
  """
  root = "" if (repo_root is None and branch) else safe_abspath(repo_root or safe_getcwd())

  def _clean_tag(raw: str) -> str:
    if not raw:
      return ""
    tag = sanitize_terminal_title(raw)
    without_type = re.sub(r"^\s*\[[A-Za-z0-9_-]+\]\s*", "", tag).strip()
    if without_type:
      tag = without_type
    return tag.strip(" -_")

  # 1. Structured JSON state .workflow/state/10_ticket.json
  if root:
    meta = TicketStateStore.from_repo_root(root).load()
    if meta is not None and meta.has_distinct_title():
      candidate = _clean_tag(meta.title)
      if candidate and (
          not meta.ticket_id or candidate.lower() != meta.ticket_id.strip().lower()
      ):
        return candidate

  # 2. Git branch slug fallback
  current_branch = branch
  if current_branch is None and root:
    try:
      proc = subprocess.run(
          ["git", "branch", "--show-current"],
          cwd=root,
          capture_output=True,
          text=True,
          check=False,
          timeout=5,
      )
      if proc.returncode == 0:
        current_branch = proc.stdout.strip()
    except (subprocess.SubprocessError, OSError):
      current_branch = None

  if current_branch:
    parsed_slug = parse_slug_from_branch(current_branch)
    if parsed_slug is not None:
      slug = parsed_slug.replace("-", " ").replace("_", " ")
      candidate = _clean_tag(slug)
      if candidate:
        return candidate
    bm = _BRANCH_SLUG_RE.match(current_branch)
    if not bm:
      bm = _BRANCH_GENERIC_SLUG_RE.match(current_branch)
    if bm:
      slug = bm.group(1).replace("-", " ").replace("_", " ")
      candidate = _clean_tag(slug)
      if candidate:
        return candidate

  return ""


def format_terminal_title(
    ticket_id: str = "",
    dir_name: str = "",
    issue_tag: Optional[str] = None,
) -> str:
  """Formats title string using the simplified two-format contract.

  Args:
    ticket_id: Active ticket identifier (for example 'GH-224').
    dir_name: Unqualified directory name.
    issue_tag: Optional short issue description tag.

  Returns:
    '{dir_name}/: {ticket_id} {issue_tag}' (or without tag if empty or
    identical to ticket_id) when both dir_name and ticket_id are present,
    '{dir_name}/' when dir_name is present without ticket_id, or '' when
    dir_name is empty.
  """
  t = sanitize_terminal_title(ticket_id)
  d = sanitize_terminal_title(dir_name).rstrip("/\\").strip()
  if not d:
    return ""
  if not t:
    return f"{d}/"
  tag = sanitize_terminal_title(issue_tag) if issue_tag else ""
  if tag and tag.lower() != t.lower():
    return f"{d}/: {t} {tag}"
  return f"{d}/: {t}"


def _parse_proc_stat_entry(stat_text: str) -> Optional[Tuple[int, int]]:
  """Extracts (ppid, tty_nr) from a Linux /proc/<pid>/stat line.

  Args:
    stat_text: Raw contents of /proc/<pid>/stat.

  Returns:
    Tuple of (ppid, tty_nr) or None if malformed.
  """
  if not stat_text:
    return None
  rp = stat_text.rfind(")")
  if rp == -1:
    return None
  fields = stat_text[rp + 1 :].split()
  if len(fields) < 5:
    return None
  try:
    return int(fields[1]), int(fields[4])
  except ValueError:
    return None


def _decode_tty_nr(tty_nr: int) -> Optional[str]:
  """Decodes a Linux /proc tty_nr device number into a device path.

  Args:
    tty_nr: Raw tty_nr integer from /proc/<pid>/stat.

  Returns:
    Decoded device path (such as '/dev/pts/8' or '/dev/tty2'), or None.
  """
  if tty_nr <= 0 or not hasattr(os, "major") or not hasattr(os, "minor"):
    return None
  major = os.major(tty_nr)
  minor = os.minor(tty_nr)
  if 136 <= major <= 143:
    return f"/dev/pts/{(major - 136) * 256 + minor}"
  if major == 4 and 0 <= minor < 64:
    return f"/dev/tty{minor}"
  return None


def _parse_ps_entry(ps_text: str) -> Optional[Tuple[int, Optional[str]]]:
  """Extracts (ppid, tty_path) from `ps -p <pid> -o ppid=,tty=` output.

  Args:
    ps_text: Standard output from POSIX ps command.

  Returns:
    Tuple of (ppid, device_path_or_none) or None if unparseable.
  """
  if not ps_text:
    return None
  parts = ps_text.strip().split()
  if len(parts) < 2:
    return None
  try:
    ppid = int(parts[0])
  except ValueError:
    return None
  tty = parts[1].strip()
  if tty in ("", "?", "??", "-"):
    return ppid, None
  dev_path = tty if tty.startswith("/dev/") else f"/dev/{tty}"
  return ppid, dev_path


def _is_safe_pty_device(
    path: str,
    uid: int,
    lstat_fn: Callable[[str], os.stat_result],
) -> bool:
  """Validates pseudo-terminal path regex, character device mode, and UID ownership.

  Args:
    path: Candidate device path.
    uid: Required owning UID.
    lstat_fn: Stat lookup function (os.lstat in production).

  Returns:
    True if path is a safe same-UID pseudo-terminal character device.
  """
  if not path or not _PTY_DEVICE_RE.match(path):
    return False
  try:
    st = lstat_fn(path)
  except OSError:
    return False
  return stat.S_ISCHR(st.st_mode) and st.st_uid == uid


def _read_process_tty_entry(
    target_pid: int,
    *,
    proc_dir: str,
    use_proc: bool,
    stat_reader: Optional[Callable[[int], Optional[str]]],
    ps_runner: Optional[Callable[[int], Optional[str]]],
) -> Optional[Tuple[int, Optional[str]]]:
  """Reads (ppid, tty_device_path) for a PID via Linux /proc or POSIX ps.

  Args:
    target_pid: Process ID to inspect.
    proc_dir: Root procfs directory path.
    use_proc: When True, read /proc/<pid>/stat instead of running ps.
    stat_reader: Optional callback returning /proc/<pid>/stat text for tests.
    ps_runner: Optional callback returning ps output text for tests.

  Returns:
    Tuple of (ppid, device_path_or_none), or None if unavailable or unparseable.
  """
  if use_proc:
    raw_stat: Optional[str] = None
    if stat_reader is not None:
      raw_stat = stat_reader(target_pid)
    else:
      stat_path = os.path.join(proc_dir, str(target_pid), "stat")
      try:
        with open(stat_path, "r", encoding="utf-8") as f:
          raw_stat = f.read()
      except (OSError, UnicodeDecodeError):
        return None
    parsed = _parse_proc_stat_entry(raw_stat or "")
    if parsed is None:
      return None
    ppid, tty_nr = parsed
    return ppid, _decode_tty_nr(tty_nr)

  raw_ps: Optional[str] = None
  if ps_runner is not None:
    raw_ps = ps_runner(target_pid)
  else:
    try:
      proc = subprocess.run(
          ["ps", "-p", str(target_pid), "-o", "ppid=,tty="],
          capture_output=True,
          text=True,
          check=False,
          timeout=2,
      )
      if proc.returncode == 0:
        raw_ps = proc.stdout
    except (OSError, subprocess.SubprocessError):
      return None
  return _parse_ps_entry(raw_ps or "")


def _resolve_dev_tty_concrete_path(
    *,
    uid: int,
    lstat_fn: Callable[[str], os.stat_result],
    path: Optional[str] = None,
    ttyname_fn: Optional[Callable[[int], str]] = None,
) -> Optional[str]:
  """Opens /dev/tty non-blockingly and validates a concrete os.ttyname() path.

  Args:
    uid: Required owning UID for device validation.
    lstat_fn: Stat lookup function (os.lstat in production).
    path: Optional device path override. Defaults to ``_DEV_TTY_PATH``.
    ttyname_fn: Optional callback replacing ``os.ttyname`` for tests.

  Returns:
    Validated concrete pseudo-terminal device path, or None when unavailable or
    not a safe concrete PTY.
  """
  target = _DEV_TTY_PATH if path is None else path
  if not target:
    return None
  if ttyname_fn is None and not hasattr(os, "ttyname"):
    return None
  ttyname_cb = os.ttyname if ttyname_fn is None else ttyname_fn
  open_flags = (
      os.O_WRONLY
      | getattr(os, "O_NOCTTY", 0)
      | getattr(os, "O_NONBLOCK", 0)
  )
  fd: Optional[int] = None
  try:
    fd = os.open(target, open_flags)
    if not os.isatty(fd):
      return None
    candidate = ttyname_cb(fd)
  except OSError:
    return None
  finally:
    if fd is not None:
      try:
        os.close(fd)
      except OSError:
        pass
  if candidate and _is_safe_pty_device(candidate, uid, lstat_fn):
    return candidate
  return None


def find_controlling_pty(
    start_pid: Optional[int] = None,
    *,
    proc_dir: str = "/proc",
    stat_reader: Optional[Callable[[int], Optional[str]]] = None,
    ps_runner: Optional[Callable[[int], Optional[str]]] = None,
    lstat_fn: Optional[Callable[[str], os.stat_result]] = None,
    uid: Optional[int] = None,
    dev_tty_path: Optional[str] = None,
    ttyname_fn: Optional[Callable[[int], str]] = None,
) -> Optional[str]:
  """Resolves a safe same-UID concrete controlling PTY for a process.

  Inspects the process controlling terminal via Linux ``/proc/<pid>/stat`` (or
  POSIX ``ps`` when ``/proc`` is absent) and validates the decoded device path
  with ``_is_safe_pty_device()``. When inspecting the current process and no
  concrete PTY is found in process metadata, falls back to opening ``/dev/tty``
  and validating ``os.ttyname()``. Never returns literal ``"/dev/tty"``.

  Args:
    start_pid: Target process ID (defaults to ``os.getpid()``).
    proc_dir: Root procfs directory path (defaults to ``"/proc"``).
    stat_reader: Optional callback returning ``/proc/<pid>/stat`` text for tests.
    ps_runner: Optional callback returning ``ps`` output text for tests.
    lstat_fn: Optional stat callback replacing ``os.lstat`` for tests.
    uid: Optional expected owning UID (defaults to ``os.getuid()``).
    dev_tty_path: Optional device path override replacing ``"/dev/tty"``.
    ttyname_fn: Optional callback replacing ``os.ttyname`` for tests.

  Returns:
    Validated concrete pseudo-terminal path (such as ``"/dev/pts/6"`` or
    ``"/dev/ttys001"``), or ``None`` when unavailable or unsafe.
  """
  if os.name != "posix":
    return None
  if uid is None and not hasattr(os, "getuid"):
    return None
  current_uid = os.getuid() if uid is None else uid
  lstat_cb = os.lstat if lstat_fn is None else lstat_fn
  self_pid = os.getpid()
  pid = self_pid if start_pid is None else start_pid
  if pid <= 0:
    return None

  use_proc = stat_reader is not None or os.path.isdir(proc_dir)
  start_info = _read_process_tty_entry(
      pid,
      proc_dir=proc_dir,
      use_proc=use_proc,
      stat_reader=stat_reader,
      ps_runner=ps_runner,
  )
  if start_info is not None:
    _, own_tty_path = start_info
    if own_tty_path and _is_safe_pty_device(
        own_tty_path, current_uid, lstat_cb
    ):
      return own_tty_path

  if (
      start_pid is None
      or start_pid == self_pid
      or dev_tty_path is not None
      or ttyname_fn is not None
  ):
    return _resolve_dev_tty_concrete_path(
        uid=current_uid,
        lstat_fn=lstat_cb,
        path=dev_tty_path,
        ttyname_fn=ttyname_fn,
    )
  return None


def find_ancestor_pty(
    start_pid: Optional[int] = None,
    *,
    max_depth: int = 32,
    proc_dir: str = "/proc",
    stat_reader: Optional[Callable[[int], Optional[str]]] = None,
    ps_runner: Optional[Callable[[int], Optional[str]]] = None,
    lstat_fn: Optional[Callable[[str], os.stat_result]] = None,
    uid: Optional[int] = None,
) -> Optional[str]:
  """Finds a safe same-UID outer ancestor pseudo-terminal device path.

  Args:
    start_pid: Starting process ID (defaults to os.getpid()).
    max_depth: Maximum number of ancestor hops to inspect.
    proc_dir: Root procfs directory path (defaults to '/proc').
    stat_reader: Optional callback returning /proc/<pid>/stat text for tests.
    ps_runner: Optional callback returning `ps` output text for tests.
    lstat_fn: Optional stat callback replacing os.lstat for tests.
    uid: Optional expected owning UID (defaults to os.getuid()).

  Returns:
    Validated outer pseudo-terminal path (for example '/dev/pts/8'), or None.
  """
  if os.name != "posix":
    return None
  if uid is None and not hasattr(os, "getuid"):
    return None
  current_uid = os.getuid() if uid is None else uid
  lstat_cb = os.lstat if lstat_fn is None else lstat_fn
  pid = os.getpid() if start_pid is None else start_pid
  if pid <= 0 or max_depth <= 0:
    return None

  use_proc = stat_reader is not None or os.path.isdir(proc_dir)

  def _read_entry(target_pid: int) -> Optional[Tuple[int, Optional[str]]]:
    return _read_process_tty_entry(
        target_pid,
        proc_dir=proc_dir,
        use_proc=use_proc,
        stat_reader=stat_reader,
        ps_runner=ps_runner,
    )

  start_info = _read_entry(pid)
  if start_info is None:
    return None
  next_pid, own_tty_path = start_info
  visited = {pid}

  for _ in range(max_depth):
    if next_pid <= 1 or next_pid in visited:
      break
    visited.add(next_pid)
    info = _read_entry(next_pid)
    if info is None:
      break
    ppid, dev_path = info
    if (
        dev_path
        and dev_path != own_tty_path
        and _is_safe_pty_device(dev_path, current_uid, lstat_cb)
    ):
      return dev_path
    next_pid = ppid

  return None


def _is_unmocked_os_stream(stream: Optional[TextIO]) -> bool:
  """Returns True when stream targets unmocked OS stdio rather than test doubles.

  Args:
    stream: Stream passed by caller or wrapped inside StreamProxy.

  Returns:
    True if stream is None (with unmocked OS TTYs) or wraps sys.__stderr__ /
    sys.__stdout__ without forced TTY mocking.
  """
  if stream is None:
    if (
        sys.stderr is not sys.__stderr__
        and getattr(sys.stderr, "isatty", lambda: False)()
    ):
      return False
    if (
        sys.stdout is not sys.__stdout__
        and getattr(sys.stdout, "isatty", lambda: False)()
    ):
      return False
    return True
  raw = stream
  if isinstance(stream, StreamProxy):
    if stream._force_isatty:
      return False
    raw = stream._stream
  if raw is None:
    return True
  return raw is sys.__stderr__ or raw is sys.__stdout__


_DEV_TTY_PATH = "/dev/tty"


def _probe_dev_tty(path: Optional[str] = None) -> bool:
  """Checks whether the controlling terminal opens non-blockingly as a TTY.

  Args:
    path: Optional device path override. Defaults to ``_DEV_TTY_PATH``.

  Returns:
    True when ``path`` opens with ``O_WRONLY | O_NOCTTY | O_NONBLOCK`` and
    refers to an interactive TTY descriptor, else False.
  """
  target = _DEV_TTY_PATH if path is None else path
  if not target:
    return False
  fd: Optional[int] = None
  try:
    fd = os.open(target, os.O_WRONLY | os.O_NOCTTY | os.O_NONBLOCK)
    return os.isatty(fd)
  except OSError:
    return False
  finally:
    if fd is not None:
      try:
        os.close(fd)
      except OSError:
        pass


def _resolve_capability_and_ancestor_pty(
    stream: Optional[TextIO],
    env: Dict[str, str],
    *,
    direct_tty_only: bool = False,
) -> Tuple[bool, str, Optional[str]]:
  """Resolves terminal capability and direct PTY device path when applicable.

  Args:
    stream: Optional output stream or StreamProxy.
    env: Environment variable mapping.
    direct_tty_only: When True, resolve only an outer ancestor PTY or POSIX
      ``/dev/tty`` device and never allow fallback to ``stdout`` or ``stderr``.

  Returns:
    Tuple of (can_change, mechanism, direct_pty_path_or_none).
  """
  can_change, mechanism = detect_terminal_capability(stream=stream, env=env)
  if mechanism in ("disabled", "unsupported_term"):
    return can_change, mechanism, None
  if not direct_tty_only and not _is_unmocked_os_stream(stream):
    return can_change, mechanism, None
  if (
      direct_tty_only
      and stream is not None
      and not _is_unmocked_os_stream(stream)
  ):
    return False, "non_tty", None

  target_pty = find_ancestor_pty()
  if not target_pty and direct_tty_only and os.name == "posix":
    if _probe_dev_tty():
      target_pty = _DEV_TTY_PATH
  if not target_pty:
    if direct_tty_only:
      return False, "non_tty", None
    return can_change, mechanism, None

  if not can_change and mechanism == "non_tty":
    can_change, mechanism = detect_terminal_capability(stream=None, env=env)
  if not can_change and mechanism in ("dumb_term", "missing_term"):
    if env.get("TMUX"):
      mechanism = "tmux"
    elif env.get("STY"):
      mechanism = "screen"
    else:
      mechanism = "xterm_osc"
    can_change = True
  return can_change, mechanism, target_pty


def _write_escape_to_pty(path: str, seq: str) -> bool:
  """Opens an ancestor PTY non-blockingly, checks isatty, and writes seq.

  Args:
    path: Validated pseudo-terminal device path.
    seq: Escape sequence text to encode and write.

  Returns:
    True if the complete sequence was written to a TTY descriptor, else False.
  """
  fd: Optional[int] = None
  try:
    fd = os.open(path, os.O_WRONLY | os.O_NOCTTY | os.O_NONBLOCK)
    if not os.isatty(fd):
      return False
    payload = seq.encode("utf-8")
    view = memoryview(payload)
    total_written = 0
    while total_written < len(payload):
      written = os.write(fd, view[total_written:])
      if written <= 0:
        return False
      total_written += written
    return True
  except (OSError, UnicodeEncodeError):
    return False
  finally:
    if fd is not None:
      try:
        os.close(fd)
      except OSError:
        pass


def resolve_direct_pty_path(
    env: Optional[Mapping[str, str]] = None,
    *,
    require_concrete: bool = False,
) -> Optional[str]:
  """Resolves an outer ancestor PTY, concrete controlling PTY, or ``/dev/tty``.

  Respects ``MAKEFLOW_DISABLE_TERMINAL_TITLE`` opt-out and never falls back to
  ``stdout`` or ``stderr``. Prefers an outer ancestor PTY when present, then
  resolves the current process controlling PTY to a validated concrete device
  path. Falls back to session-relative ``"/dev/tty"`` only when
  ``require_concrete`` is False.

  Args:
    env: Optional environment variable mapping override. Defaults to
      ``os.environ``.
    require_concrete: When True, never fall back to session-relative
      ``"/dev/tty"`` and return ``None`` if no concrete PTY device path exists.

  Returns:
    Validated pseudo-terminal device path (such as ``"/dev/pts/8"``, or
    ``"/dev/tty"`` when ``require_concrete`` is False), or ``None`` when
    disabled or unavailable.
  """
  target_env = os.environ if env is None else env
  disabled = (
      str(target_env.get("MAKEFLOW_DISABLE_TERMINAL_TITLE", "") or "")
      .strip()
      .lower()
  )
  if disabled in ("1", "true", "yes", "on"):
    return None
  target_pty = find_ancestor_pty()
  if target_pty:
    return target_pty
  own_pty = find_controlling_pty()
  if own_pty:
    return own_pty
  if not require_concrete and os.name == "posix" and _probe_dev_tty():
    return _DEV_TTY_PATH
  return None


def write_escape_to_pty(path: str, seq: str) -> bool:
  """Writes an escape sequence directly to a validated TTY device non-blockingly.

  Args:
    path: Target pseudo-terminal device path.
    seq: Escape sequence text to encode as UTF-8 and write.

  Returns:
    True if the complete sequence was written to an interactive TTY descriptor,
    else False.
  """
  return _write_escape_to_pty(path, seq)


def set_terminal_title(
    title: Optional[str] = None,
    repo_root: Optional[str] = None,
    ticket_id: Optional[str] = None,
    dir_name: Optional[str] = None,
    issue_tag: Optional[str] = None,
    stream: Optional[TextIO] = None,
    env: Optional[Dict[str, str]] = None,
    *,
    direct_tty_only: bool = False,
) -> Tuple[bool, str]:
  """Detects capability, formats title, and applies terminal escape sequence.

  Args:
    title: Optional explicit full title override.
    repo_root: Optional repository root path.
    ticket_id: Optional ticket identifier override.
    dir_name: Optional directory name override.
    issue_tag: Optional short issue description tag override.
    stream: Optional output stream for TTY detection and escape emission.
    env: Optional environment variable mapping override.
    direct_tty_only: When True, emit escape bytes only to an outer ancestor
      PTY or controlling ``/dev/tty`` device without writing to ``stdout`` or
      ``stderr``.

  Returns:
    Tuple of (success: bool, applied_title: str).
  """
  target_env = os.environ if env is None else env
  root = safe_abspath(repo_root or safe_getcwd())

  if title:
    final_title = sanitize_terminal_title(title)
  else:
    t_id = (
        ticket_id
        if ticket_id is not None
        else detect_ticket_id(repo_root=root, env=target_env)
    )
    d_name = (
        dir_name
        if dir_name is not None
        else detect_directory_name(repo_root=root)
    )
    i_tag = issue_tag
    if i_tag is None and ticket_id is None:
      i_tag = detect_issue_tag(repo_root=root, env=target_env)
    final_title = format_terminal_title(t_id, d_name, i_tag)

  if not final_title:
    return False, ""

  # Refuse temporary directory patterns in title
  if is_temporary_directory_name(final_title) or _TEMP_IN_STRING_RE.search(final_title):
    return False, ""

  can_change, mechanism, ancestor_pty = _resolve_capability_and_ancestor_pty(
      stream=stream, env=target_env, direct_tty_only=direct_tty_only
  )
  if not can_change:
    return False, ""

  seq = generate_escape_sequence(final_title, mechanism)
  if not seq:
    return False, ""

  if ancestor_pty is not None:
    if _write_escape_to_pty(ancestor_pty, seq):
      return True, final_title
    return False, ""

  if direct_tty_only:
    return False, ""

  opened_file = None
  target_stream = stream
  if target_stream is None:
    if getattr(sys.stderr, "isatty", lambda: False)():
      target_stream = sys.stderr
    elif getattr(sys.stdout, "isatty", lambda: False)():
      target_stream = sys.stdout
    elif os.name == "posix":
      try:
        opened_file = open("/dev/tty", "w", encoding="utf-8")
        target_stream = opened_file
      except OSError:
        target_stream = None

  try:
    if target_stream is None:
      return False, ""

    target_stream.write(seq)
    if hasattr(target_stream, "flush"):
      target_stream.flush()
    return True, final_title
  except (OSError, UnicodeEncodeError):
    return False, ""
  finally:
    if opened_file is not None:
      try:
        opened_file.close()
      except OSError:
        pass


def _workspace_root_from_state_dir(state_dir: str) -> str:
  """Derives the workspace root from a ``<root>/.workflow/state`` path.

  Args:
    state_dir: Path to a Makeflow state directory.

  Returns:
    Absolute workspace root, or ``""`` when ``state_dir`` is not in the
    ``<root>/.workflow/state`` form.
  """
  if not state_dir:
    return ""
  abs_state = safe_abspath(state_dir)
  if not abs_state:
    return ""
  parent = os.path.dirname(abs_state)
  if (
      os.path.basename(abs_state) != "state"
      or os.path.basename(parent) != ".workflow"
  ):
    return ""
  return os.path.dirname(parent)


def restore_hook_terminal_title(
    state_dir: str,
    env: Optional[Dict[str, str]] = None,
) -> Tuple[bool, str]:
  """Restores the Makeflow terminal title for an active hook state directory.

  Derives the repository root from ``<root>/.workflow/state``, skips temporary
  workspace directory names (GH-411), and writes escape bytes directly to an
  outer ancestor PTY or ``/dev/tty`` without writing to ``stdout`` or
  ``stderr`` (GH-565).

  Args:
    state_dir: Path to a Makeflow ``.workflow/state`` directory.
    env: Optional environment variable mapping override.

  Returns:
    Tuple of ``(success, applied_title)``, or ``(False, "")`` when
    ``state_dir`` does not resolve to a non-temporary workspace root.
  """
  root = _workspace_root_from_state_dir(state_dir)
  if not root or is_temporary_directory_name(root):
    return False, ""
  return set_terminal_title(repo_root=root, env=env, direct_tty_only=True)


class TerminalTitleScript(BaseScript):
  """CLI runner for terminal title detection, inspection, and update (SCAR-ARCH-0005)."""

  def __init__(self) -> None:
    """Initializes default terminal title CLI state."""
    super().__init__()
    self.command: str = ""
    self.repo_root: str = safe_getcwd("") or ""
    self.ticket: Optional[str] = None
    self.directory: Optional[str] = None
    self.issue_tag: Optional[str] = None
    self.title: Optional[str] = None
    self.as_json: bool = False
    self.env_override: Optional[Dict[str, str]] = None
    self.mock_tty: bool = False

  def execute(
      self,
      args: Optional[List[str]] = None,
      stdout: Optional[TextIO] = None,
      stderr: Optional[TextIO] = None,
      env_override: Optional[Dict[str, str]] = None,
      mock_tty: bool = False,
  ) -> int:
    """Runs the script lifecycle with optional environment and TTY overrides.

    Args:
      args: Optional CLI argument list.
      stdout: Optional standard output stream override.
      stderr: Optional standard error stream override.
      env_override: Optional environment dictionary override for tests.
      mock_tty: Force interactive TTY behavior when True.

    Returns:
      Integer process exit code.
    """
    self.env_override = env_override
    self.mock_tty = mock_tty
    target_out = stdout if stdout is not None else self.stdout
    target_err = stderr if stderr is not None else self.stderr
    return super().execute(args=args, stdout=target_out, stderr=target_err)

  def parse_args(self, args: Optional[List[str]] = None) -> None:
    """Parses CLI subcommands and options for terminal title control.

    Args:
      args: Optional CLI argument list.
    """
    super().parse_args(args)
    parser = SilentArgumentParser(
        prog="terminal_title.py",
        description="Detect terminal capabilities and update terminal window titles (GH-103, GH-113).",
        epilog=(
            "Examples:\n"
            "  python3 scripts/terminal_title.py detect --json\n"
            "  python3 scripts/terminal_title.py info --repo-root .\n"
            "  python3 scripts/terminal_title.py set --ticket GH-170 --issue-tag 'cli help output'\n"
            "  python3 scripts/terminal_title.py reset"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--repo-root",
        default=None,
        help="Repository root directory.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Emit output as JSON.",
    )

    subparsers = parser.add_subparsers(
        dest="command",
        parser_class=SilentArgumentParser,
        help="Terminal title subcommand to execute.",
    )

    p_detect = subparsers.add_parser(
        "detect",
        help="Detect whether the current terminal supports title updates.",
        description="Detect whether the active terminal supports window/tab title changes and report the mechanism.",
        epilog="Example:\n  python3 scripts/terminal_title.py detect --json",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p_detect.add_argument(
        "--json",
        action="store_true",
        dest="sub_json",
        help="Emit detection result as JSON.",
    )

    p_info = subparsers.add_parser(
        "info",
        help="Inspect resolved ticket ID, directory name, issue tag, and formatted title.",
        description="Display the detected ticket ID, directory name, issue tag, formatted title, and capability.",
        epilog="Example:\n  python3 scripts/terminal_title.py info --repo-root . --json",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p_info.add_argument(
        "--ticket",
        default=None,
        help="Override ticket identifier.",
    )
    p_info.add_argument(
        "--directory",
        default=None,
        help="Override directory name.",
    )
    p_info.add_argument(
        "--issue-tag",
        default=None,
        help="Override short issue description tag.",
    )

    p_set = subparsers.add_parser(
        "set",
        help="Format and apply the terminal window/tab title for the active ticket.",
        description="Format and write the escape sequence to set the terminal window or tab title.",
        epilog="Example:\n  python3 scripts/terminal_title.py set --ticket GH-170 --directory makeflow",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p_set.add_argument(
        "--ticket",
        default=None,
        help="Ticket identifier (for example GH-170 or LOCAL-1).",
    )
    p_set.add_argument(
        "--directory",
        default=None,
        help="Directory name.",
    )
    p_set.add_argument(
        "--issue-tag",
        default=None,
        help="Short issue description tag.",
    )
    p_set.add_argument(
        "--title",
        default=None,
        help="Explicit full title string override.",
    )

    p_reset = subparsers.add_parser(
        "reset",
        help="Reset the terminal title to the directory name.",
        description="Reset the terminal window or tab title to the directory name with trailing slash.",
        epilog="Example:\n  python3 scripts/terminal_title.py reset --repo-root .",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p_reset.add_argument(
        "--directory",
        default=None,
        help="Explicit directory name override.",
    )

    for subparser, json_help in (
        (p_info, "Emit info result as JSON."),
        (p_set, "Emit set result as JSON."),
        (p_reset, "Emit reset result as JSON."),
    ):
      subparser.add_argument(
          "--repo-root",
          default=None,
          dest="sub_repo_root",
          help="Repository root directory.",
      )
      subparser.add_argument(
          "--json",
          action="store_true",
          dest="sub_json",
          help=json_help,
      )

    ns = parser.parse_args(self.raw_args)
    if not ns.command:
      parser.error("Specify a subcommand: detect, info, set, or reset.")

    self.command = ns.command
    self.as_json = bool(ns.as_json or getattr(ns, "sub_json", False))
    self.repo_root = safe_abspath(
        getattr(ns, "sub_repo_root", None)
        or getattr(ns, "repo_root", None)
        or safe_getcwd()
    )
    self.ticket = getattr(ns, "ticket", None)
    self.directory = getattr(ns, "directory", None)
    self.issue_tag = getattr(ns, "issue_tag", None)
    self.title = getattr(ns, "title", None)

  def run(self) -> int:
    """Executes the selected terminal title subcommand.

    Returns:
      Process exit code (0 on handled subcommands, 1 on unknown command).
    """
    env = self.env_override if self.env_override is not None else os.environ
    stream_to_check = StreamProxy(self.stderr, force_isatty=self.mock_tty)

    can_change, mechanism, _ = _resolve_capability_and_ancestor_pty(
        stream=stream_to_check, env=env
    )

    if self.command == "detect":
      if self.as_json:
        self.stdout.write(
            json.dumps({"can_change": can_change, "mechanism": mechanism}) + "\n"
        )
      else:
        self.stdout.write(
            f"can_change={can_change} mechanism={mechanism}\n"
        )
      return 0

    dir_name = (
        self.directory
        if self.directory is not None
        else detect_directory_name(repo_root=self.repo_root)
    )

    if self.command == "reset":
      ok = False
      applied = ""
      reset_title = (
          format_terminal_title("", dir_name)
          if dir_name and not is_temporary_directory_name(dir_name)
          else ""
      )
      if reset_title:
        ok, applied = set_terminal_title(
            title=reset_title,
            repo_root=self.repo_root,
            stream=stream_to_check,
            env=env,
        )
      if self.as_json:
        self.stdout.write(
            json.dumps(
                {
                    "success": ok,
                    "title": applied,
                    "mechanism": mechanism,
                }
            )
            + "\n"
        )
      else:
        if ok:
          self.stdout.write(f"Reset terminal title to: {applied}\n")
        else:
          self.stdout.write(
              f"Could not reset terminal title (mechanism: {mechanism})\n"
          )
      return 0

    ticket_id = self.ticket or detect_ticket_id(repo_root=self.repo_root, env=env)
    issue_tag = self.issue_tag
    if issue_tag is None and self.ticket is None:
      issue_tag = detect_issue_tag(repo_root=self.repo_root, env=env)
    title = (
        sanitize_terminal_title(self.title)
        if self.title is not None
        else format_terminal_title(ticket_id, dir_name, issue_tag)
    )

    if self.command == "info":
      data = {
          "ticket_id": ticket_id,
          "directory_name": dir_name,
          "issue_tag": issue_tag,
          "title": title,
          "can_change": can_change,
          "mechanism": mechanism,
      }
      if self.as_json:
        self.stdout.write(json.dumps(data) + "\n")
      else:
        self.stdout.write(
            f"Ticket: {ticket_id}\n"
            f"Directory: {dir_name}\n"
            f"Issue Tag: {issue_tag}\n"
            f"Title: {title}\n"
            f"Supported: {can_change} ({mechanism})\n"
        )
      return 0

    if self.command == "set":
      ok = False
      applied = ""
      if title:
        ok, applied = set_terminal_title(
            title=title,
            repo_root=self.repo_root,
            stream=stream_to_check,
            env=env,
        )
      if self.as_json:
        self.stdout.write(
            json.dumps(
                {
                    "success": ok,
                    "title": applied,
                    "mechanism": mechanism,
                }
            )
            + "\n"
        )
      else:
        if ok:
          self.stdout.write(f"Updated terminal title to: {applied}\n")
        else:
          self.stdout.write(
              f"Could not update terminal title (mechanism: {mechanism})\n"
          )
      return 0

    return 1
