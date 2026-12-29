"""Cross-platform audio alert notification engine for Makeflow hooks (GH-641).

Resolves bundled CC0 sounds, relative/tilde/absolute audio paths, and literal
``"bell"`` terminal fallback. Selects OS- and extension-safe audio players
(restricting Linux ``aplay`` strictly to ``.wav`` files), spawns playback
detached inside ``PreToolUse`` and ``Stop`` hooks without polluting stdout,
and exposes a synchronous ``PlayAlertScript`` CLI for ``--test`` diagnostics.
"""

from dataclasses import dataclass, field
from datetime import datetime, timezone
import json
import os
import re
import shutil
import subprocess
import sys
import time
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Set, TextIO, Tuple

from lib.active_state import (
    ActiveStateStore,
    FINISH_ALERT_PENDING_FILENAME,
    atomic_write_text,
)
from lib.base_script import BaseScript, SilentArgumentParser
from lib.config import (
    DISABLE_ALERTS_ENV_VAR,
    PLUGIN_ROOT,
    expand_user_path,
    find_state_dir,
    is_ticket_active,
    load_notifications_bundle,
)
from lib.config.agent_paths import safe_abspath, safe_getcwd
from lib.guards.turn_boundary import (
    _is_planner_response_step,
    _step_effective_index,
    _unwrap_json_val,
    is_human_user_input_step,
    is_subagent_wakeup_step,
    load_transcript_steps,
    read_active_subagent,
)
from lib.hook_io import extract_hook_workspace_context

BUNDLED_SOUNDS: Tuple[str, ...] = (
    "bell_hit",
    "horns_tada",
    "satisfy_fx",
    "synth_trumpet_reverb",
    "ui_interaction_bell",
    "victory_fanfare",
)

_BUNDLED_SOUND_LOOKUP: Dict[str, str] = {
    name.lower(): name for name in BUNDLED_SOUNDS
}

_DISABLED_TOKENS = frozenset({"", "off", "none"})
_SNDFILE_EXTENSIONS = frozenset({".wav", ".ogg", ".oga", ".flac", ".aiff"})
_ASK_QUESTION_TOOL_NAMES = frozenset({"ask_question", "question"})
_NORMAL_STOP_REASONS = frozenset({
    "NO_TOOL_CALL",
    "INJECTED_RESPONSE",
    "TERMINAL_CUSTOM_HOOK",
})
_ERROR_STOP_REASONS = frozenset({
    "ERROR",
    "MAX_INVOCATIONS",
    "MAX_FORCED_INVOCATIONS",
    "MAX_TOKEN_BUDGET_EXCEEDED",
})
_SOUND_PATH_ENV_VAR = "MAKEFLOW_ALERT_SOUND_PATH"
_DEV_TTY_PATH = "/dev/tty"
_DISABLE_TERMINAL_TITLE_ENV_VAR = "MAKEFLOW_DISABLE_TERMINAL_TITLE"
FLASH_REVERSE_ON = "\x1b[?5h"
FLASH_REVERSE_OFF = "\x1b[?5l"
DEFAULT_FLASH_DURATION_MS = 120
_FLASH_PTY_ENV_VAR = "MAKEFLOW_FLASH_PTY_PATH"
_FLASH_DURATION_ENV_VAR = "MAKEFLOW_FLASH_DURATION_MS"
ALERT_LOG_MAX_LINES = 500
ALERT_LOG_TRIM_TO_LINES = 400
ALERT_LOG_MAX_BYTES = 262_144
_HUMAN_USER_INPUT_SOURCES = frozenset({"", "USER", "USER_EXPLICIT", "HUMAN"})
_BACKGROUND_CAPABLE_TOOL_NAMES = frozenset({
    "run_command",
    "bash",
    "shell",
    "run_workflow",
    "schedule",
})
_SYNC_COMMAND_PREFIX = "command exited with code "
_TASK_ID_CHAR_CLASS = r"A-Za-z0-9_.:/-"
_BACKGROUND_TASK_ID_RE = re.compile(
    r"\A\s*Tool is running as a background task with task id:\s*"
    r"([" + _TASK_ID_CHAR_CLASS + r"]+)",
    re.IGNORECASE,
)
_FLASH_TERMINAL_SCRIPT = (
    "import os, signal, sys, time\n"
    "p = os.environ.get('MAKEFLOW_FLASH_PTY_PATH', '')\n"
    "raw_ms = os.environ.get('MAKEFLOW_FLASH_DURATION_MS', '120') or '120'\n"
    "try:\n"
    "  ms = max(10.0, min(float(raw_ms), 2000.0))\n"
    "except ValueError:\n"
    "  ms = 120.0\n"
    "signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))\n"
    "signal.signal(signal.SIGINT, lambda *_: sys.exit(0))\n"
    "flags = os.O_WRONLY | getattr(os, 'O_NOCTTY', 0) | getattr(os, 'O_NONBLOCK', 0)\n"
    "fd = -1\n"
    "try:\n"
    "  if p:\n"
    "    fd = os.open(p, flags)\n"
    "except OSError:\n"
    "  fd = -1\n"
    "if fd >= 0:\n"
    "  try:\n"
    "    if os.isatty(fd):\n"
    "      try:\n"
    "        os.write(fd, b'\\x1b[?5h')\n"
    "        time.sleep(ms / 1000.0)\n"
    "      finally:\n"
    "        signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
    "        signal.signal(signal.SIGINT, signal.SIG_IGN)\n"
    "        try:\n"
    "          os.write(fd, b'\\x1b[?5l')\n"
    "        except OSError:\n"
    "          pass\n"
    "  except OSError:\n"
    "    pass\n"
    "  finally:\n"
    "    try:\n"
    "      os.close(fd)\n"
    "    except OSError:\n"
    "      pass\n"
)

_PS_SOUNDPLAYER_SCRIPT = (
    "$p = $env:MAKEFLOW_ALERT_SOUND_PATH; "
    "if ($p) { (New-Object Media.SoundPlayer $p).PlaySync() }"
)
_PY_WINSOUND_SCRIPT = (
    "import os, winsound; "
    "p = os.environ.get('MAKEFLOW_ALERT_SOUND_PATH', ''); "
    "p and winsound.PlaySound(p, winsound.SND_FILENAME)"
)
_PS_MEDIAPLAYER_SCRIPT = (
    "Add-Type -AssemblyName PresentationCore; "
    "$p = $env:MAKEFLOW_ALERT_SOUND_PATH; "
    "if ($p) { "
    "$m = New-Object System.Windows.Media.MediaPlayer; "
    "$m.Open([Uri]::new($p)); "
    "$m.Play(); "
    "Start-Sleep -Milliseconds 300; "
    "$limit = (Get-Date).AddSeconds(30); "
    "while ($m.NaturalDuration.HasTimeSpan -and "
    "$m.Position -lt $m.NaturalDuration.TimeSpan -and "
    "(Get-Date) -lt $limit) { Start-Sleep -Milliseconds 100 }; "
    "$m.Close() }"
)


@dataclass(frozen=True)
class ResolvedSoundTarget:
  """Immutable resolved audio alert target.

  Attributes:
    kind: One of ``"disabled"``, ``"bell"``, or ``"file"``.
    path: Normalized absolute audio file path, ``"/dev/tty"`` for ``"bell"``,
      or ``""`` when disabled.
    raw_value: Original configured ``soundFile`` string before expansion.
  """

  kind: str
  path: str
  raw_value: str


@dataclass(frozen=True)
class PlayerCommand:
  """Immutable audio player command specification.

  Attributes:
    backend: Human-readable audio backend identifier (for example ``"pw-play"``).
    argv: Explicit non-empty argument tuple executed with ``shell=False``.
    extra_env: Additional environment variables merged into the child process.
  """

  backend: str
  argv: Tuple[str, ...]
  extra_env: Dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class PlaybackOutcome:
  """Immutable structured result of an alert playback attempt.

  Attributes:
    played: True when playback was spawned or completed successfully.
    backend: Selected backend name, or ``""`` when skipped or unavailable.
    resolved_path: Resolved audio file path or ``"/dev/tty"``.
    reason: Short diagnostic note explaining success or skip reason.
    flashed: True when an originating-terminal visual flash was triggered.
  """

  played: bool
  backend: str
  resolved_path: str
  reason: str = ""
  flashed: bool = False


def _is_alerts_disabled(env: Optional[Mapping[str, str]] = None) -> bool:
  """Returns True when ``MAKEFLOW_DISABLE_ALERTS`` disables playback."""
  source = os.environ if env is None else env
  raw = str(source.get(DISABLE_ALERTS_ENV_VAR, "") or "").strip().lower()
  return raw in ("1", "true", "yes", "on")


def _is_terminal_flash_disabled(
    env: Optional[Mapping[str, str]] = None,
) -> bool:
  """Returns True when alerts or terminal title/flash env vars suppress flashing."""
  if _is_alerts_disabled(env):
    return True
  source = os.environ if env is None else env
  raw = (
      str(source.get(_DISABLE_TERMINAL_TITLE_ENV_VAR, "") or "").strip().lower()
  )
  return raw in ("1", "true", "yes", "on")


def resolve_alert_log_path(
    raw_log_file: str,
    *,
    base_dir: Optional[str] = None,
    home_dir: Optional[str] = None,
    workspace_dir: Optional[str] = None,
) -> str:
  """Resolves ``notifications.logFile`` into a normalized path or empty string.

  Args:
    raw_log_file: Configured ``notifications.logFile`` string.
    base_dir: Base directory for relative paths declared in config layers.
    home_dir: Optional home directory override for tilde expansion.
    workspace_dir: Optional workspace fallback when ``base_dir`` is omitted.

  Returns:
    Normalized absolute alert log path, or ``""`` when disabled.
  """
  cleaned = raw_log_file.strip() if isinstance(raw_log_file, str) else ""
  if cleaned.lower() in _DISABLED_TOKENS:
    return ""
  expanded = expand_user_path(cleaned, home_dir=home_dir)
  return safe_abspath(expanded, base_dir=base_dir or workspace_dir)


def append_alert_log_entry(
    log_path: str,
    record: Mapping[str, Any],
    *,
    env: Optional[Mapping[str, str]] = None,
    max_lines: int = ALERT_LOG_MAX_LINES,
    trim_to_lines: int = ALERT_LOG_TRIM_TO_LINES,
    max_bytes: int = ALERT_LOG_MAX_BYTES,
) -> bool:
  """Appends one JSONL audit record to ``log_path`` with bounded rolling trim.

  Never writes to ``stdout`` or ``stderr`` and fails open silently on any
  filesystem error. Skips writes when ``MAKEFLOW_DISABLE_ALERTS=1`` is active.

  Args:
    log_path: Target JSONL log file path.
    record: Serializable dictionary of alert diagnostic fields.
    env: Optional environment mapping override.
    max_lines: Maximum retained lines before rolling trim triggers.
    trim_to_lines: Target newest line count retained after a rolling trim.
    max_bytes: Maximum log file byte size before rolling trim triggers.

  Returns:
    True when the record was appended cleanly, else False.
  """
  if not log_path or not isinstance(log_path, str):
    return False
  if _is_alerts_disabled(env):
    return False
  try:
    if os.path.isdir(log_path):
      return False
    parent = os.path.dirname(log_path)
    if parent:
      os.makedirs(parent, exist_ok=True)
    line = (
        json.dumps(dict(record), separators=(",", ":"), ensure_ascii=False)
        + "\n"
    )
    with open(log_path, "a", encoding="utf-8") as fh:
      fh.write(line)
    needs_trim = False
    try:
      if max_bytes > 0 and os.path.getsize(log_path) > max_bytes:
        needs_trim = True
    except OSError:
      needs_trim = False
    lines: Optional[List[str]] = None
    if not needs_trim and max_lines > 0:
      with open(log_path, "r", encoding="utf-8", errors="replace") as fh:
        lines = fh.readlines()
      if len(lines) > max_lines:
        needs_trim = True
    if not needs_trim:
      return True
    if lines is None:
      with open(log_path, "r", encoding="utf-8", errors="replace") as fh:
        lines = fh.readlines()
    keep_n = (
        max(1, min(trim_to_lines, max_lines))
        if max_lines > 0
        else len(lines)
    )
    kept = lines[-keep_n:]
    if max_bytes > 0:
      while (
          len(kept) > 1
          and sum(len(x.encode("utf-8")) for x in kept) > max_bytes
      ):
        kept.pop(0)
    atomic_write_text(log_path, "".join(kept))
    return True
  except (OSError, TypeError, ValueError):
    return False


def _build_flash_child_env(
    pty_path: str,
    duration_ms: int,
    base_env: Optional[Mapping[str, str]] = None,
) -> Dict[str, str]:
  """Builds a minimal allowlisted env dict for the detached flash child (SCAR-LANG-PYTHON-SYS-0003)."""
  source = os.environ if base_env is None else base_env
  child_env: Dict[str, str] = {
      _FLASH_PTY_ENV_VAR: pty_path,
      _FLASH_DURATION_ENV_VAR: str(max(10, min(int(duration_ms), 2000))),
  }
  path_val = source.get("PATH")
  if isinstance(path_val, str) and path_val:
    child_env["PATH"] = path_val
  return child_env


def flash_terminal_detached(
    *,
    env: Optional[Mapping[str, str]] = None,
    duration_ms: int = DEFAULT_FLASH_DURATION_MS,
    pty_resolver: Optional[Callable[[], Optional[str]]] = None,
    popen_fn: Optional[Callable[..., Any]] = None,
    platform_name: Optional[str] = None,
) -> bool:
  """Emits a detached DEC reverse-video visual bell pulse on the originating PTY.

  Resolves the outer ancestor PTY or ``/dev/tty`` inside the caller process,
  then spawns a detached Python child with an allowlisted minimal environment
  that writes ``\\x1b[?5h``, sleeps ``duration_ms``, and restores ``\\x1b[?5l``
  inside a ``finally`` block. Never writes escape bytes to ``stdout`` or
  ``stderr`` and fails open silently when no PTY exists.

  Args:
    env: Optional environment mapping override.
    duration_ms: Reverse-video pulse duration in milliseconds (clamped 10..2000).
    pty_resolver: Optional callback replacing ``resolve_direct_pty_path``.
    popen_fn: Optional ``subprocess.Popen`` replacement for testing.
    platform_name: Optional platform string override for testing.

  Returns:
    True when the detached flash process was spawned, else False.
  """
  if _is_terminal_flash_disabled(env):
    return False
  try:
    if pty_resolver is not None:
      pty_path = pty_resolver()
    else:
      from lib.terminal_title import resolve_direct_pty_path

      pty_path = resolve_direct_pty_path(env=env)
    if not pty_path:
      return False
    launcher = subprocess.Popen if popen_fn is None else popen_fn
    child_env = _build_flash_child_env(pty_path, duration_ms, base_env=env)
    popen_kwargs: Dict[str, Any] = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "close_fds": True,
        "shell": False,
        "env": child_env,
    }
    plat = (platform_name or sys.platform).lower()
    if plat.startswith("win"):
      popen_kwargs["creationflags"] = getattr(
          subprocess, "CREATE_NEW_PROCESS_GROUP", 0
      ) | getattr(subprocess, "DETACHED_PROCESS", 0)
    else:
      popen_kwargs["start_new_session"] = True
    launcher([sys.executable, "-c", _FLASH_TERMINAL_SCRIPT], **popen_kwargs)
    return True
  except Exception:  # pylint: disable=broad-except
    return False


def flash_terminal_sync(
    *,
    env: Optional[Mapping[str, str]] = None,
    duration_ms: int = DEFAULT_FLASH_DURATION_MS,
    pty_resolver: Optional[Callable[[], Optional[str]]] = None,
    write_fn: Optional[Callable[[str, str], bool]] = None,
    sleep_fn: Optional[Callable[[float], None]] = None,
) -> bool:
  """Emits a synchronous DEC reverse-video pulse for interactive ``--test`` diagnostics.

  Always writes ``\\x1b[?5l`` inside a ``finally`` block after enabling reverse
  video so an interrupted flash never leaves the terminal inverted.

  Args:
    env: Optional environment mapping override.
    duration_ms: Reverse-video pulse duration in milliseconds (clamped 10..2000).
    pty_resolver: Optional callback replacing ``resolve_direct_pty_path``.
    write_fn: Optional direct-PTY writer replacing ``write_escape_to_pty``.
    sleep_fn: Optional sleep function replacing ``time.sleep``.

  Returns:
    True when the pulse started and completed on a valid PTY, else False.
  """
  if _is_terminal_flash_disabled(env):
    return False
  try:
    if pty_resolver is not None:
      pty_path = pty_resolver()
    else:
      from lib.terminal_title import resolve_direct_pty_path

      pty_path = resolve_direct_pty_path(env=env)
    if not pty_path:
      return False
    if write_fn is None:
      from lib.terminal_title import write_escape_to_pty

      writer = write_escape_to_pty
    else:
      writer = write_fn
    sleeper = time.sleep if sleep_fn is None else sleep_fn
    if not writer(pty_path, FLASH_REVERSE_ON):
      return False
    clamped_s = max(10.0, min(float(duration_ms), 2000.0)) / 1000.0
    try:
      sleeper(clamped_s)
    finally:
      writer(pty_path, FLASH_REVERSE_OFF)
    return True
  except OSError:
    return False


def _is_wsl() -> bool:
  """Detects Windows Subsystem for Linux via environment or kernel release."""
  if os.environ.get("WSL_DISTRO_NAME") or os.environ.get("WSL_INTEROP"):
    return True
  try:
    with open("/proc/version", "r", encoding="utf-8") as handle:
      return "microsoft" in handle.read().lower()
  except OSError:
    return False


def _guard_cli_path(path: str) -> str:
  """Prefixes leading-hyphen relative paths with ``./`` to block option injection."""
  if path.startswith("-"):
    return f"./{path}"
  return path


def _convert_wsl_path(posix_path: str) -> Optional[str]:
  """Converts a POSIX path to a Windows path via ``wslpath -w`` when available."""
  wslpath_bin = shutil.which("wslpath")
  if not wslpath_bin:
    return None
  try:
    proc = subprocess.run(
        [wslpath_bin, "-w", _guard_cli_path(posix_path)],
        capture_output=True,
        text=True,
        check=False,
        timeout=5,
    )
    if proc.returncode == 0 and proc.stdout.strip():
      return proc.stdout.strip()
  except (OSError, subprocess.SubprocessError):
    pass
  return None


def _write_terminal_bell(data: bytes = b"\a") -> bool:
  """Writes ``data`` directly to ``/dev/tty`` without touching ``stdout``."""
  fd: Optional[int] = None
  open_flags = (
      os.O_WRONLY
      | getattr(os, "O_NOCTTY", 0)
      | getattr(os, "O_NONBLOCK", 0)
  )
  try:
    fd = os.open(_DEV_TTY_PATH, open_flags)
    os.write(fd, data)
    return True
  except OSError:
    return False
  finally:
    if fd is not None:
      try:
        os.close(fd)
      except OSError:
        pass


def resolve_sound_target(
    raw_sound_file: str,
    *,
    base_dir: Optional[str] = None,
    plugin_root: Optional[str] = None,
    home_dir: Optional[str] = None,
    workspace_dir: Optional[str] = None,
) -> ResolvedSoundTarget:
  """Resolves a configured ``soundFile`` setting into a concrete alert target.

  Supports disabled tokens (``""``, ``"off"``, ``"none"``), terminal bell
  (``"bell"``), bundled CC0 sound names in ``BUNDLED_SOUNDS``, leading ``~``,
  absolute paths, and relative paths anchored against ``base_dir``.

  Args:
    raw_sound_file: Raw ``notifications.soundFile`` value.
    base_dir: Base directory for anchoring relative paths.
    plugin_root: Optional Makeflow plugin root override.
    home_dir: Optional home directory override for tilde expansion.
    workspace_dir: Optional workspace fallback when ``base_dir`` is omitted.

  Returns:
    Immutable ``ResolvedSoundTarget`` describing the playback target.
  """
  cleaned = raw_sound_file.strip() if isinstance(raw_sound_file, str) else ""
  lowered = cleaned.lower()
  if lowered in _DISABLED_TOKENS:
    return ResolvedSoundTarget(kind="disabled", path="", raw_value=cleaned)
  if lowered == "bell":
    return ResolvedSoundTarget(
        kind="bell", path=_DEV_TTY_PATH, raw_value=cleaned
    )

  eff_plugin_root = (
      safe_abspath(expand_user_path(plugin_root, home_dir=home_dir))
      if plugin_root
      else PLUGIN_ROOT
  )

  # Match bare bundled CC0 sound names without path separators
  if "/" not in cleaned and "\\" not in cleaned:
    canonical_stem = _BUNDLED_SOUND_LOOKUP.get(lowered)
    if canonical_stem is not None:
      bundled_path = os.path.join(
          eff_plugin_root, "assets", "sounds", f"{canonical_stem}.mp3"
      )
      return ResolvedSoundTarget(
          kind="file", path=safe_abspath(bundled_path), raw_value=cleaned
      )

  expanded = expand_user_path(cleaned, home_dir=home_dir)
  resolved = safe_abspath(expanded, base_dir=base_dir or workspace_dir)
  return ResolvedSoundTarget(kind="file", path=resolved, raw_value=cleaned)


def _select_linux_command(
    sound_path: str,
    ext: str,
    which_fn: Callable[[str], Optional[str]],
) -> Optional[PlayerCommand]:
  """Selects an extension-safe Linux audio command without using aplay on compressed audio."""
  safe_path = _guard_cli_path(sound_path)
  if ext in _SNDFILE_EXTENSIONS:
    candidates: List[Tuple[str, Callable[[str], Tuple[str, ...]]]] = [
        ("pw-play", lambda b: (b, "--", safe_path)),
        ("paplay", lambda b: (b, "--", safe_path)),
        (
            "ffplay",
            lambda b: (
                b,
                "-nodisp",
                "-autoexit",
                "-loglevel",
                "quiet",
                "-i",
                safe_path,
            ),
        ),
        ("mpv", lambda b: (b, "--no-video", "--really-quiet", "--", safe_path)),
        ("play", lambda b: (b, "-q", safe_path)),
        ("canberra-gtk-play", lambda b: (b, "-f", safe_path)),
    ]
    if ext == ".wav":
      candidates.append(("aplay", lambda b: (b, "-q", "--", safe_path)))
  else:
    candidates = [
        (
            "ffplay",
            lambda b: (
                b,
                "-nodisp",
                "-autoexit",
                "-loglevel",
                "quiet",
                "-i",
                safe_path,
            ),
        ),
        ("mpv", lambda b: (b, "--no-video", "--really-quiet", "--", safe_path)),
        ("pw-play", lambda b: (b, "--", safe_path)),
        ("paplay", lambda b: (b, "--", safe_path)),
        ("play", lambda b: (b, "-q", safe_path)),
    ]

  for name, build_argv in candidates:
    binary = which_fn(name)
    if binary:
      return PlayerCommand(backend=name, argv=build_argv(binary))
  return None


def _build_powershell_command(
    ps_binary: str,
    win_sound_path: str,
    ext: str,
    backend_prefix: str = "powershell",
) -> PlayerCommand:
  """Builds a shell-injection-safe PowerShell playback command passing path via env."""
  if ext == ".wav":
    script = _PS_SOUNDPLAYER_SCRIPT
    backend = f"{backend_prefix}-soundplayer"
  else:
    script = _PS_MEDIAPLAYER_SCRIPT
    backend = f"{backend_prefix}-mediaplayer"
  extra_env = {_SOUND_PATH_ENV_VAR: win_sound_path}
  if backend_prefix == "wsl-powershell":
    extra_env["WSLENV"] = f"{_SOUND_PATH_ENV_VAR}/w"
  return PlayerCommand(
      backend=backend,
      argv=(
          ps_binary,
          "-NoProfile",
          "-NonInteractive",
          "-WindowStyle",
          "Hidden",
          "-Command",
          script,
      ),
      extra_env=extra_env,
  )


def select_audio_command(
    sound_path: str,
    *,
    platform_name: Optional[str] = None,
    is_wsl: Optional[bool] = None,
    which_fn: Optional[Callable[[str], Optional[str]]] = None,
    wslpath_fn: Optional[Callable[[str], Optional[str]]] = None,
) -> Optional[PlayerCommand]:
  """Selects an OS- and extension-appropriate audio player command.

  Enforces ``shell=False`` argument tuples, option-injection safe flags
  (SCAR-LANG-PYTHON-SYS-0002), and strict ``.wav``-only ``aplay`` guards on
  Linux.

  Args:
    sound_path: Normalized path to the target audio file.
    platform_name: Optional ``sys.platform`` override for testing.
    is_wsl: Optional WSL boolean override for testing.
    which_fn: Optional ``shutil.which`` replacement for testing.
    wslpath_fn: Optional POSIX-to-Windows path converter for WSL testing.

  Returns:
    ``PlayerCommand`` when a compatible player exists, otherwise ``None``.
  """
  if not sound_path or not isinstance(sound_path, str):
    return None
  plat = (platform_name or sys.platform).lower()
  which = shutil.which if which_fn is None else which_fn
  _, ext = os.path.splitext(sound_path)
  ext = ext.lower()
  safe_path = _guard_cli_path(sound_path)

  if plat == "darwin":
    mac_candidates: List[Tuple[str, Callable[[str], Tuple[str, ...]]]] = [
        ("afplay", lambda b: (b, "--", safe_path)),
        (
            "ffplay",
            lambda b: (
                b,
                "-nodisp",
                "-autoexit",
                "-loglevel",
                "quiet",
                "-i",
                safe_path,
            ),
        ),
        ("mpv", lambda b: (b, "--no-video", "--really-quiet", "--", safe_path)),
    ]
    for name, build_argv in mac_candidates:
      binary = which(name)
      if binary:
        return PlayerCommand(backend=name, argv=build_argv(binary))
    return None

  if plat.startswith("win"):
    ps_bin = which("powershell") or which("powershell.exe") or which("pwsh")
    if ps_bin:
      return _build_powershell_command(ps_bin, sound_path, ext)
    if ext == ".wav":
      return PlayerCommand(
          backend="python-winsound",
          argv=(sys.executable, "-c", _PY_WINSOUND_SCRIPT),
          extra_env={_SOUND_PATH_ENV_VAR: sound_path},
      )
    for name, build_argv in (
        (
            "ffplay",
            lambda b: (
                b,
                "-nodisp",
                "-autoexit",
                "-loglevel",
                "quiet",
                "-i",
                safe_path,
            ),
        ),
        ("mpv", lambda b: (b, "--no-video", "--really-quiet", "--", safe_path)),
    ):
      binary = which(name)
      if binary:
        return PlayerCommand(backend=name, argv=build_argv(binary))
    return None

  # Linux and WSL (prefer native Linux/WSLg players first)
  linux_cmd = _select_linux_command(sound_path, ext, which)
  if linux_cmd is not None:
    return linux_cmd

  wsl_active = _is_wsl() if is_wsl is None else bool(is_wsl)
  if wsl_active:
    ps_bin = which("powershell.exe")
    if ps_bin:
      converter = _convert_wsl_path if wslpath_fn is None else wslpath_fn
      win_path = converter(sound_path) or sound_path
      return _build_powershell_command(
          ps_bin, win_path, ext, backend_prefix="wsl-powershell"
      )

  return None


def _build_child_env(
    extra_env: Mapping[str, str],
    base_env: Optional[Mapping[str, str]] = None,
) -> Optional[Dict[str, str]]:
  """Merges ``extra_env`` onto ``base_env``, appending ``WSLENV`` entries safely."""
  if not extra_env:
    return None
  merged = dict(os.environ if base_env is None else base_env)
  for key, val in extra_env.items():
    if key == "WSLENV":
      existing = merged.get("WSLENV", "").strip()
      if existing:
        existing_entries = [entry for entry in existing.split(":") if entry]
        if val not in existing_entries:
          existing_entries.append(val)
        merged["WSLENV"] = ":".join(existing_entries)
      else:
        merged["WSLENV"] = val
    else:
      merged[key] = val
  return merged


def play_alert_detached(
    target: ResolvedSoundTarget,
    *,
    env: Optional[Mapping[str, str]] = None,
    platform_name: Optional[str] = None,
    is_wsl: Optional[bool] = None,
    which_fn: Optional[Callable[[str], Optional[str]]] = None,
    wslpath_fn: Optional[Callable[[str], Optional[str]]] = None,
    popen_fn: Optional[Callable[..., Any]] = None,
    tty_writer: Optional[Callable[[bytes], bool]] = None,
) -> PlaybackOutcome:
  """Triggers detached, non-blocking audio playback for synchronous hooks.

  Strictly fail-open: never raises exceptions and never writes to ``stdout``.

  Args:
    target: Resolved alert target from ``resolve_sound_target()``.
    env: Optional environment mapping override.
    platform_name: Optional platform string override for testing.
    is_wsl: Optional WSL detection override for testing.
    which_fn: Optional ``shutil.which`` replacement for testing.
    wslpath_fn: Optional WSL path conversion callback for testing.
    popen_fn: Optional ``subprocess.Popen`` replacement for testing.
    tty_writer: Optional ``/dev/tty`` writer replacement for testing.

  Returns:
    ``PlaybackOutcome`` reporting whether detached playback started.
  """
  if target.kind == "disabled" or _is_alerts_disabled(env):
    return PlaybackOutcome(
        played=False, backend="", resolved_path=target.path, reason="disabled"
    )

  if target.kind == "bell":
    writer = _write_terminal_bell if tty_writer is None else tty_writer
    try:
      ok = bool(writer(b"\a"))
      return PlaybackOutcome(
          played=ok,
          backend="tty-bell" if ok else "",
          resolved_path=target.path,
          reason="ok" if ok else "tty_unavailable",
      )
    except Exception:  # pylint: disable=broad-except
      return PlaybackOutcome(
          played=False,
          backend="",
          resolved_path=target.path,
          reason="tty_error",
      )

  if not target.path or not os.path.isfile(target.path):
    return PlaybackOutcome(
        played=False,
        backend="",
        resolved_path=target.path,
        reason="file_not_found",
    )

  cmd = select_audio_command(
      target.path,
      platform_name=platform_name,
      is_wsl=is_wsl,
      which_fn=which_fn,
      wslpath_fn=wslpath_fn,
  )
  if cmd is None:
    return PlaybackOutcome(
        played=False,
        backend="",
        resolved_path=target.path,
        reason="no_player_available",
    )

  launcher = subprocess.Popen if popen_fn is None else popen_fn
  child_env = _build_child_env(cmd.extra_env, base_env=env)
  popen_kwargs: Dict[str, Any] = {
      "stdin": subprocess.DEVNULL,
      "stdout": subprocess.DEVNULL,
      "stderr": subprocess.DEVNULL,
      "close_fds": True,
      "shell": False,
  }
  if child_env is not None:
    popen_kwargs["env"] = child_env
  plat = (platform_name or sys.platform).lower()
  if plat.startswith("win"):
    popen_kwargs["creationflags"] = getattr(
        subprocess, "CREATE_NEW_PROCESS_GROUP", 0
    ) | getattr(subprocess, "DETACHED_PROCESS", 0)
  else:
    popen_kwargs["start_new_session"] = True

  try:
    launcher(list(cmd.argv), **popen_kwargs)
    return PlaybackOutcome(
        played=True,
        backend=cmd.backend,
        resolved_path=target.path,
        reason="ok",
    )
  except Exception:  # pylint: disable=broad-except
    return PlaybackOutcome(
        played=False,
        backend=cmd.backend,
        resolved_path=target.path,
        reason="spawn_failed",
    )


def play_alert_sync(
    target: ResolvedSoundTarget,
    *,
    env: Optional[Mapping[str, str]] = None,
    platform_name: Optional[str] = None,
    is_wsl: Optional[bool] = None,
    which_fn: Optional[Callable[[str], Optional[str]]] = None,
    wslpath_fn: Optional[Callable[[str], Optional[str]]] = None,
    run_fn: Optional[Callable[..., Any]] = None,
    tty_writer: Optional[Callable[[bytes], bool]] = None,
    timeout_seconds: float = 30.0,
) -> PlaybackOutcome:
  """Plays an alert sound synchronously for interactive ``--test`` diagnostics.

  Args:
    target: Resolved alert target from ``resolve_sound_target()``.
    env: Optional environment mapping override.
    platform_name: Optional platform string override for testing.
    is_wsl: Optional WSL detection override for testing.
    which_fn: Optional ``shutil.which`` replacement for testing.
    wslpath_fn: Optional WSL path conversion callback for testing.
    run_fn: Optional ``subprocess.run`` replacement for testing.
    tty_writer: Optional ``/dev/tty`` writer replacement for testing.
    timeout_seconds: Maximum playback wait time in seconds.

  Returns:
    ``PlaybackOutcome`` describing execution result and selected backend.
  """
  if target.kind == "disabled":
    return PlaybackOutcome(
        played=False, backend="", resolved_path=target.path, reason="disabled"
    )
  if _is_alerts_disabled(env):
    return PlaybackOutcome(
        played=False,
        backend="",
        resolved_path=target.path,
        reason="disabled_by_env",
    )

  if target.kind == "bell":
    writer = _write_terminal_bell if tty_writer is None else tty_writer
    try:
      ok = bool(writer(b"\a"))
      return PlaybackOutcome(
          played=ok,
          backend="tty-bell" if ok else "",
          resolved_path=target.path,
          reason="ok" if ok else "tty_unavailable",
      )
    except Exception:  # pylint: disable=broad-except
      return PlaybackOutcome(
          played=False,
          backend="",
          resolved_path=target.path,
          reason="tty_error",
      )

  if not target.path or not os.path.isfile(target.path):
    return PlaybackOutcome(
        played=False,
        backend="",
        resolved_path=target.path,
        reason="file_not_found",
    )

  cmd = select_audio_command(
      target.path,
      platform_name=platform_name,
      is_wsl=is_wsl,
      which_fn=which_fn,
      wslpath_fn=wslpath_fn,
  )
  if cmd is None:
    return PlaybackOutcome(
        played=False,
        backend="",
        resolved_path=target.path,
        reason="no_player_available",
    )

  runner = subprocess.run if run_fn is None else run_fn
  child_env = _build_child_env(cmd.extra_env, base_env=env)
  run_kwargs: Dict[str, Any] = {
      "stdin": subprocess.DEVNULL,
      "stdout": subprocess.DEVNULL,
      "stderr": subprocess.DEVNULL,
      "check": False,
      "timeout": timeout_seconds,
      "shell": False,
  }
  if child_env is not None:
    run_kwargs["env"] = child_env

  try:
    proc = runner(list(cmd.argv), **run_kwargs)
    ok = getattr(proc, "returncode", 1) == 0
    return PlaybackOutcome(
        played=ok,
        backend=cmd.backend,
        resolved_path=target.path,
        reason="ok" if ok else f"exit_{getattr(proc, 'returncode', 1)}",
    )
  except Exception:  # pylint: disable=broad-except
    return PlaybackOutcome(
        played=False,
        backend=cmd.backend,
        resolved_path=target.path,
        reason="playback_failed",
    )


def write_finish_alert_marker(state_dir: str, ticket_id: str = "") -> bool:
  """Atomically writes the one-shot Target 90 completion alert marker.

  Records ``.workflow/state/.finish_alert_pending`` so the closing Target 90
  ``Stop`` hook plays ``notifications.finishSoundFile`` once even after
  ``active_target.json`` transitions to ``COMPLETE``.

  Args:
    state_dir: Path to the ``.workflow/state`` directory.
    ticket_id: Optional completed ticket identifier.

  Returns:
    True when the marker file was written, else False.
  """
  if not state_dir or not isinstance(state_dir, str):
    return False
  marker_path = os.path.join(state_dir, FINISH_ALERT_PENDING_FILENAME)
  payload = {
      "ticketId": str(ticket_id or "").strip(),
      "createdAt": datetime.now(timezone.utc).isoformat(),
  }
  try:
    atomic_write_text(marker_path, json.dumps(payload, sort_keys=True) + "\n")
    return True
  except OSError:
    return False


def consume_finish_alert_marker(state_dir: str) -> Optional[Dict[str, Any]]:
  """Atomically consumes the one-shot Target 90 completion alert marker.

  Reads marker metadata and unlinks ``.finish_alert_pending`` so only the
  single hook process that wins the unlink plays the completion sound.

  Args:
    state_dir: Path to the ``.workflow/state`` directory.

  Returns:
    Parsed marker dictionary when this caller consumed the marker, else ``None``.
  """
  if not state_dir or not isinstance(state_dir, str):
    return None
  marker_path = os.path.join(state_dir, FINISH_ALERT_PENDING_FILENAME)
  if not os.path.isfile(marker_path):
    return None
  data: Dict[str, Any] = {}
  try:
    with open(marker_path, "r", encoding="utf-8") as fh:
      parsed = json.load(fh)
    if isinstance(parsed, dict):
      data = parsed
  except (OSError, ValueError, TypeError):
    data = {}
  try:
    os.unlink(marker_path)
  except FileNotFoundError:
    return None
  except OSError:
    return None
  return data


def _resolve_hook_state_dir(payload: Mapping[str, Any]) -> Tuple[List[str], str]:
  """Extracts workspace paths and existing state directory from a hook payload."""
  workspace_paths, artifact_dir = extract_hook_workspace_context(payload)
  if not workspace_paths:
    raw_cwd = payload.get("cwd")
    if isinstance(raw_cwd, str) and raw_cwd.strip():
      workspace_paths = [raw_cwd.strip()]
  state_dir = find_state_dir(workspace_paths, artifact_dir)
  return workspace_paths, state_dir


def _is_subagent_stop_payload(payload: Mapping[str, Any]) -> bool:
  """Returns True when Stop payload metadata explicitly identifies a child subagent."""
  if payload.get("isSubagent") is True:
    return True
  for key in ("parentConversationId", "subagentType", "parentId"):
    val = payload.get(key)
    if isinstance(val, str) and val.strip():
      return True
  return False


def _is_human_operator_input_step(step: Any) -> bool:
  """Returns True when a transcript step represents explicit human operator input."""
  if not is_human_user_input_step(step):
    return False
  source = str(step.get("source") or "").strip().upper()
  return source in _HUMAN_USER_INPUT_SOURCES


def _strip_tool_result_headers(content: str) -> str:
  """Strips leading Antigravity timestamp headers from tool response text."""
  lines = content.splitlines()
  idx = 0
  while idx < len(lines):
    line = lines[idx].strip()
    if not line or line.startswith(("Created At:", "Completed At:")):
      idx += 1
      continue
    break
  return "\n".join(lines[idx:]).strip()


def _task_id_mentioned_in_text(task_id: str, text: str) -> bool:
  """Returns True when ``task_id`` appears as a bounded identifier token in ``text``."""
  if not task_id or not text:
    return False
  pattern = (
      r"(?<!["
      + _TASK_ID_CHAR_CLASS
      + r"])"
      + re.escape(task_id)
      + r"(?!["
      + _TASK_ID_CHAR_CLASS
      + r"])"
  )
  return bool(re.search(pattern, text))


def _has_pending_background_task(
    steps: Sequence[Dict[str, Any]], last_human_idx: int
) -> bool:
  """Returns True when the current turn has an unresolved background run_command task."""
  seen_tool_batch = False
  batch_has_bg_capable = False
  pending_bg_tasks: Set[str] = set()

  for step in steps[last_human_idx + 1 :]:
    if not isinstance(step, dict):
      continue
    step_type = str(step.get("type") or "").strip()

    if _is_planner_response_step(step):
      tool_calls = step.get("tool_calls")
      if isinstance(tool_calls, list) and tool_calls:
        seen_tool_batch = True
        batch_has_bg_capable = False
        for tc in tool_calls:
          if not isinstance(tc, dict):
            continue
          t_name = str(_unwrap_json_val(tc.get("name") or "")).strip()
          if t_name.lower() in _BACKGROUND_CAPABLE_TOOL_NAMES:
            batch_has_bg_capable = True
          if t_name == "manage_task":
            raw_args = _unwrap_json_val(tc.get("args"))
            if isinstance(raw_args, dict):
              action = str(
                  _unwrap_json_val(
                      raw_args.get("Action") or raw_args.get("action") or ""
                  )
              ).strip().lower()
              task_id = str(
                  _unwrap_json_val(
                      raw_args.get("TaskId") or raw_args.get("taskId") or ""
                  )
              ).strip()
              if action == "kill" and task_id:
                pending_bg_tasks.discard(task_id)
      continue

    if is_subagent_wakeup_step(step):
      raw_content = _unwrap_json_val(step.get("content"))
      text = (
          raw_content
          if isinstance(raw_content, str)
          else str(raw_content or "")
      )
      for tid in list(pending_bg_tasks):
        if _task_id_mentioned_in_text(tid, text):
          pending_bg_tasks.discard(tid)
      continue

    if step_type in ("USER_INPUT", "SYSTEM_MESSAGE"):
      continue

    if seen_tool_batch and not batch_has_bg_capable:
      continue
    raw_content = _unwrap_json_val(step.get("content"))
    text = (
        raw_content if isinstance(raw_content, str) else str(raw_content or "")
    )
    body = _strip_tool_result_headers(text)
    if not body or body.lower().startswith(_SYNC_COMMAND_PREFIX):
      continue
    match = _BACKGROUND_TASK_ID_RE.match(body)
    if match:
      pending_bg_tasks.add(match.group(1))

  return bool(pending_bg_tasks)


def _is_subagent_active_for_stop(
    payload: Mapping[str, Any], state_dir: str
) -> bool:
  """Returns True when ``Stop`` belongs to an active subagent or pending subagent wait.

  Suppresses both:
  1. Child subagent ``Stop`` events where ``conversationId`` or
     ``transcriptPath`` differs from ``active_subagent.json`` supervisor fields.
  2. Supervisor ``Stop`` yields while ``active_subagent.json`` exists and no
     subsequent subagent wakeup step has appeared in the supervisor transcript.

  Args:
    payload: Antigravity ``Stop`` hook JSON dictionary.
    state_dir: Resolved ``.workflow/state`` directory path.

  Returns:
    True when audio alerts must stay silent due to an active subagent.
  """
  if not state_dir:
    return False
  active = read_active_subagent(state_dir)
  if active is None:
    return False

  caller_cid = str(payload.get("conversationId") or "").strip()
  sup_cid = str(active.get("supervisorConversationId") or "").strip()
  if caller_cid and sup_cid and caller_cid != sup_cid:
    return True

  payload_tr = str(payload.get("transcriptPath") or "").strip()
  sup_tr = str(active.get("transcriptPath") or "").strip()
  if payload_tr and sup_tr:
    if os.path.normpath(safe_abspath(payload_tr)) != os.path.normpath(
        safe_abspath(sup_tr)
    ):
      return True

  transcript_path = sup_tr or payload_tr
  raw_disp = active.get("dispatchedStepIdx", -1)
  dispatched_idx = (
      raw_disp
      if isinstance(raw_disp, int) and not isinstance(raw_disp, bool)
      else -1
  )
  if transcript_path and os.path.isfile(transcript_path):
    for idx, step in enumerate(load_transcript_steps(transcript_path)):
      if not isinstance(step, dict):
        continue
      if _step_effective_index(step, idx) <= dispatched_idx:
        continue
      if is_subagent_wakeup_step(step):
        return False
  return True


def _transcript_stop_suppression_reason(payload: Mapping[str, Any]) -> str:
  """Returns a suppression reason when the Stop transcript must remain silent.

  Inspects ``payload["transcriptPath"]`` when it points to a readable,
  non-empty JSONL transcript file:
  1. Suppresses with ``"non_human_transcript"`` when the transcript contains
     zero human operator ``USER_INPUT`` steps (silencing post-wakeup subagent
     Stop races and untracked non-phase subagents).
  2. Suppresses with ``"workflow_finish_step"`` when the final
     ``PLANNER_RESPONSE`` step invoked the ``finish`` tool (silencing
     ``run_workflow`` child workers regardless of ``terminationReason``).
  3. Suppresses with ``"pending_background_task"`` when any background
     ``run_command`` task ID emitted in the current turn lacks a subsequent
     completion ``SYSTEM_MESSAGE`` or explicit ``manage_task`` kill.

  Args:
    payload: Antigravity ``Stop`` hook JSON dictionary.

  Returns:
    Non-empty skip reason string when playback must be suppressed, else ``""``.
  """
  raw_path = payload.get("transcriptPath")
  transcript_path = raw_path.strip() if isinstance(raw_path, str) else ""
  if not transcript_path or not os.path.isfile(transcript_path):
    return ""

  steps = load_transcript_steps(transcript_path)
  if not steps:
    return ""

  last_human_idx = -1
  for idx, step in enumerate(steps):
    if _is_human_operator_input_step(step):
      last_human_idx = idx
  if last_human_idx < 0:
    return "non_human_transcript"

  for step in reversed(steps[last_human_idx + 1 :]):
    if not _is_planner_response_step(step):
      continue
    tool_calls = step.get("tool_calls")
    if isinstance(tool_calls, list):
      for tc in tool_calls:
        if not isinstance(tc, dict):
          continue
        name = str(_unwrap_json_val(tc.get("name") or "")).strip()
        if name == "finish":
          return "workflow_finish_step"
    break

  if _has_pending_background_task(steps, last_human_idx):
    return "pending_background_task"

  return ""


def _load_state_ticket_and_target(
    state_dir: str, fallback_ticket_id: str = ""
) -> Tuple[str, str]:
  """Reads canonical ticketId and target from active_target.json fail-open."""
  ticket_id = str(fallback_ticket_id or "").strip()
  target = ""
  if state_dir and os.path.isdir(state_dir):
    try:
      active_state = ActiveStateStore(state_dir).load()
      if active_state is not None:
        if not ticket_id:
          ticket_id = active_state.ticket_id
        target = active_state.target
    except (OSError, ValueError, TypeError):
      pass
  return ticket_id, target


def _log_alert_evaluation(
    *,
    hook: str,
    payload: Mapping[str, Any],
    result: Mapping[str, Any],
    outcome: PlaybackOutcome,
    workspace_paths: Sequence[str],
    state_dir: str,
    log_path: str,
    tool_name: str = "",
    ticket_id_override: str = "",
    env: Optional[Mapping[str, str]] = None,
) -> None:
  """Appends one structured JSONL alert evaluation record fail-open."""
  if not log_path or _is_alerts_disabled(env):
    return
  ticket_id, target = _load_state_ticket_and_target(
      state_dir, fallback_ticket_id=ticket_id_override
  )
  record = {
      "timestamp": datetime.now(timezone.utc).isoformat(),
      "hook": hook,
      "ticketId": ticket_id,
      "workspace": workspace_paths[0] if workspace_paths else "",
      "conversationId": str(payload.get("conversationId") or "").strip(),
      "target": target,
      "toolName": tool_name,
      "decision": str(result.get("decision") or "").strip().lower(),
      "terminationReason": str(payload.get("terminationReason") or "").strip(),
      "fullyIdle": payload.get("fullyIdle"),
      "played": bool(outcome.played),
      "backend": outcome.backend,
      "flashed": bool(outcome.flashed),
      "reason": outcome.reason,
  }
  append_alert_log_entry(log_path, record, env=env)


def maybe_play_pre_tool_alert(
    payload: Any,
    result: Any,
    *,
    env: Optional[Mapping[str, str]] = None,
    agent: Optional[str] = None,
    home_dir: Optional[str] = None,
    plugin_root: Optional[str] = None,
    which_fn: Optional[Callable[[str], Optional[str]]] = None,
    popen_fn: Optional[Callable[..., Any]] = None,
    tty_writer: Optional[Callable[[bytes], bool]] = None,
    pty_resolver: Optional[Callable[[], Optional[str]]] = None,
    flash_fn: Optional[Callable[[], bool]] = None,
) -> PlaybackOutcome:
  """Evaluates ``PreToolUse`` alert gates and spawns detached playback when warranted.

  Plays only when ``notifications.onAskQuestion`` is True and either:
  - The tool is ``ask_question`` (or ``question``) with final decision ``"allow"``.
  - Any guarded tool returns final decision ``"ask"`` or ``"force_ask"``.
  Never plays on ``"deny"``, speculative ``readOnly``/``checkOnly`` checks, or
  inactive tickets when ``activeTicketOnly`` is True. Triggers a detached
  terminal flash when ``played`` and ``notifications.flashTerminal`` are True,
  and appends a rolling JSONL log entry when ``notifications.logFile`` is set.

  Args:
    payload: Decoded Antigravity ``PreToolUse`` hook payload dictionary.
    result: Final hook decision dictionary emitted by ``evaluate_tool_call()``.
    env: Optional environment mapping override.
    agent: Optional agent profile name override.
    home_dir: Optional home directory override.
    plugin_root: Optional Makeflow plugin root override.
    which_fn: Optional ``shutil.which`` override for testing.
    popen_fn: Optional ``subprocess.Popen`` override for testing.
    tty_writer: Optional ``/dev/tty`` writer override for testing.
    pty_resolver: Optional direct PTY resolver override for testing.
    flash_fn: Optional terminal flash callback override for testing.

  Returns:
    ``PlaybackOutcome`` indicating whether detached playback and flash started.
  """
  if not isinstance(payload, dict) or not isinstance(result, dict):
    return PlaybackOutcome(
        played=False, backend="", resolved_path="", reason="invalid_payload"
    )
  if bool(payload.get("readOnly") or payload.get("checkOnly")):
    return PlaybackOutcome(
        played=False, backend="", resolved_path="", reason="read_only"
    )
  if _is_alerts_disabled(env):
    return PlaybackOutcome(
        played=False, backend="", resolved_path="", reason="disabled_by_env"
    )

  decision = str(result.get("decision") or "").strip().lower()
  raw_tc = payload.get("toolCall")
  tool_name = (
      str(raw_tc.get("name") or "").strip() if isinstance(raw_tc, dict) else ""
  )
  is_ask_tool = tool_name in _ASK_QUESTION_TOOL_NAMES
  is_confirmation_gate = decision in ("ask", "force_ask")

  if decision == "deny":
    outcome = PlaybackOutcome(
        played=False, backend="", resolved_path="", reason="denied"
    )
    if is_ask_tool:
      workspace_paths, state_dir = _resolve_hook_state_dir(payload)
      bundle = load_notifications_bundle(
          {"workspacePaths": workspace_paths},
          agent=agent,
          home_dir=home_dir,
          plugin_root=plugin_root,
          env=env,
      )
      log_path = resolve_alert_log_path(
          bundle.config.get("logFile", ""),
          base_dir=bundle.log_base_dir,
          home_dir=home_dir,
          workspace_dir=workspace_paths[0] if workspace_paths else None,
      )
      _log_alert_evaluation(
          hook="PreToolUse",
          payload=payload,
          result=result,
          outcome=outcome,
          workspace_paths=workspace_paths,
          state_dir=state_dir,
          log_path=log_path,
          tool_name=tool_name,
          env=env,
      )
    return outcome

  is_allowed_ask_question = is_ask_tool and decision == "allow"
  if not (is_allowed_ask_question or is_confirmation_gate):
    return PlaybackOutcome(
        played=False, backend="", resolved_path="", reason="not_prompting_user"
    )

  workspace_paths, state_dir = _resolve_hook_state_dir(payload)
  bundle = load_notifications_bundle(
      {"workspacePaths": workspace_paths},
      agent=agent,
      home_dir=home_dir,
      plugin_root=plugin_root,
      env=env,
  )
  notif_cfg = bundle.config
  log_path = resolve_alert_log_path(
      notif_cfg.get("logFile", ""),
      base_dir=bundle.log_base_dir,
      home_dir=home_dir,
      workspace_dir=workspace_paths[0] if workspace_paths else None,
  )

  def _finish(out: PlaybackOutcome) -> PlaybackOutcome:
    _log_alert_evaluation(
        hook="PreToolUse",
        payload=payload,
        result=result,
        outcome=out,
        workspace_paths=workspace_paths,
        state_dir=state_dir,
        log_path=log_path,
        tool_name=tool_name,
        env=env,
    )
    return out

  if not notif_cfg.get("onAskQuestion", True):
    return _finish(
        PlaybackOutcome(
            played=False, backend="", resolved_path="", reason="on_ask_disabled"
        )
    )
  if notif_cfg.get("activeTicketOnly", True) and not is_ticket_active(state_dir):
    return _finish(
        PlaybackOutcome(
            played=False,
            backend="",
            resolved_path="",
            reason="no_active_ticket",
        )
    )

  target = resolve_sound_target(
      notif_cfg.get("soundFile", ""),
      base_dir=bundle.sound_base_dir,
      plugin_root=plugin_root,
      home_dir=home_dir,
      workspace_dir=workspace_paths[0] if workspace_paths else None,
  )
  outcome = play_alert_detached(
      target,
      env=env,
      which_fn=which_fn,
      popen_fn=popen_fn,
      tty_writer=tty_writer,
  )
  flashed = False
  if outcome.played and notif_cfg.get("flashTerminal", True):
    try:
      flashed = (
          bool(flash_fn())
          if flash_fn is not None
          else flash_terminal_detached(
              env=env,
              pty_resolver=pty_resolver,
              popen_fn=popen_fn,
          )
      )
    except Exception:  # pylint: disable=broad-except
      flashed = False
  if flashed:
    outcome = PlaybackOutcome(
        played=outcome.played,
        backend=outcome.backend,
        resolved_path=outcome.resolved_path,
        reason=outcome.reason,
        flashed=True,
    )
  return _finish(outcome)


def maybe_play_stop_alert(
    payload: Any,
    result: Any,
    *,
    env: Optional[Mapping[str, str]] = None,
    agent: Optional[str] = None,
    home_dir: Optional[str] = None,
    plugin_root: Optional[str] = None,
    which_fn: Optional[Callable[[str], Optional[str]]] = None,
    popen_fn: Optional[Callable[..., Any]] = None,
    tty_writer: Optional[Callable[[bytes], bool]] = None,
    pty_resolver: Optional[Callable[[], Optional[str]]] = None,
    flash_fn: Optional[Callable[[], bool]] = None,
) -> PlaybackOutcome:
  """Evaluates ``Stop`` hook alert gates and spawns detached playback when warranted.

  Requires every precondition:
  1. Final hook decision is ``"allow"`` (never ``"continue"``).
  2. ``fullyIdle`` is ``True``.
  3. ``terminationReason`` is a normal human-facing stop (excluding
     ``"USER_CANCELED"`` and ``"TERMINAL_STEP_TYPE"``) or an error/limit stop.
  4. No subagent payload markers or active subagent wait exist.
  5. When ``transcriptPath`` is readable and non-empty, it contains at least one
     human operator ``USER_INPUT`` step, the final ``PLANNER_RESPONSE`` step in
     the current turn did not invoke ``finish``, and no background
     ``run_command`` task ID in the current turn remains unresolved.
  6. Matching ``onStop`` (normal stop reasons) or ``onError`` (error/limit
     stop reasons) toggle is True.
  7. Either a one-shot Target 90 ``.finish_alert_pending`` marker is consumed
     (playing ``notifications.finishSoundFile``) or an active ticket exists when
     ``activeTicketOnly`` is True (playing ``notifications.soundFile``).

  Args:
    payload: Decoded Antigravity ``Stop`` hook payload dictionary.
    result: Final hook decision dictionary emitted by ``evaluate_stop_hook()``.
    env: Optional environment mapping override.
    agent: Optional agent profile name override.
    home_dir: Optional home directory override.
    plugin_root: Optional Makeflow plugin root override.
    which_fn: Optional ``shutil.which`` override for testing.
    popen_fn: Optional ``subprocess.Popen`` override for testing.
    tty_writer: Optional ``/dev/tty`` writer override for testing.
    pty_resolver: Optional direct PTY resolver override for testing.
    flash_fn: Optional terminal flash callback override for testing.

  Returns:
    ``PlaybackOutcome`` indicating whether detached playback and flash started.
  """
  if not isinstance(payload, dict) or not isinstance(result, dict):
    return PlaybackOutcome(
        played=False, backend="", resolved_path="", reason="invalid_payload"
    )
  if _is_alerts_disabled(env):
    return PlaybackOutcome(
        played=False, backend="", resolved_path="", reason="disabled_by_env"
    )

  workspace_paths, state_dir = _resolve_hook_state_dir(payload)
  bundle = load_notifications_bundle(
      {"workspacePaths": workspace_paths},
      agent=agent,
      home_dir=home_dir,
      plugin_root=plugin_root,
      env=env,
  )
  notif_cfg = bundle.config
  log_path = resolve_alert_log_path(
      notif_cfg.get("logFile", ""),
      base_dir=bundle.log_base_dir,
      home_dir=home_dir,
      workspace_dir=workspace_paths[0] if workspace_paths else None,
  )

  def _finish(
      out: PlaybackOutcome, *, ticket_id_override: str = ""
  ) -> PlaybackOutcome:
    _log_alert_evaluation(
        hook="Stop",
        payload=payload,
        result=result,
        outcome=out,
        workspace_paths=workspace_paths,
        state_dir=state_dir,
        log_path=log_path,
        ticket_id_override=ticket_id_override,
        env=env,
    )
    return out

  if str(result.get("decision") or "").strip().lower() != "allow":
    return _finish(
        PlaybackOutcome(
            played=False,
            backend="",
            resolved_path="",
            reason="decision_not_allow",
        )
    )
  if payload.get("fullyIdle") is not True:
    return _finish(
        PlaybackOutcome(
            played=False, backend="", resolved_path="", reason="not_fully_idle"
        )
    )

  term_reason = str(payload.get("terminationReason") or "").strip()
  if term_reason == "USER_CANCELED":
    return _finish(
        PlaybackOutcome(
            played=False, backend="", resolved_path="", reason="user_canceled"
        )
    )
  if term_reason in _NORMAL_STOP_REASONS:
    toggle_key = "onStop"
  elif term_reason in _ERROR_STOP_REASONS:
    toggle_key = "onError"
  else:
    return _finish(
        PlaybackOutcome(
            played=False,
            backend="",
            resolved_path="",
            reason="unrecognized_termination_reason",
        )
    )

  if _is_subagent_stop_payload(payload):
    return _finish(
        PlaybackOutcome(
            played=False,
            backend="",
            resolved_path="",
            reason="subagent_payload",
        )
    )
  if _is_subagent_active_for_stop(payload, state_dir):
    return _finish(
        PlaybackOutcome(
            played=False, backend="", resolved_path="", reason="subagent_active"
        )
    )
  transcript_skip = _transcript_stop_suppression_reason(payload)
  if transcript_skip:
    return _finish(
        PlaybackOutcome(
            played=False, backend="", resolved_path="", reason=transcript_skip
        )
    )

  if not notif_cfg.get(toggle_key, True):
    return _finish(
        PlaybackOutcome(
            played=False,
            backend="",
            resolved_path="",
            reason=f"{toggle_key}_disabled",
        )
    )

  finish_marker = (
      consume_finish_alert_marker(state_dir)
      if toggle_key == "onStop"
      else None
  )
  marker_ticket_id = ""
  if finish_marker is not None:
    marker_ticket_id = str(finish_marker.get("ticketId") or "").strip()
    raw_sound = notif_cfg.get("finishSoundFile", "")
    effective_base_dir = bundle.finish_sound_base_dir
  else:
    if notif_cfg.get("activeTicketOnly", True) and not is_ticket_active(
        state_dir
    ):
      return _finish(
          PlaybackOutcome(
              played=False,
              backend="",
              resolved_path="",
              reason="no_active_ticket",
          )
      )
    raw_sound = notif_cfg.get("soundFile", "")
    effective_base_dir = bundle.sound_base_dir

  target = resolve_sound_target(
      raw_sound,
      base_dir=effective_base_dir,
      plugin_root=plugin_root,
      home_dir=home_dir,
      workspace_dir=workspace_paths[0] if workspace_paths else None,
  )
  outcome = play_alert_detached(
      target,
      env=env,
      which_fn=which_fn,
      popen_fn=popen_fn,
      tty_writer=tty_writer,
  )
  flashed = False
  if outcome.played and notif_cfg.get("flashTerminal", True):
    try:
      flashed = (
          bool(flash_fn())
          if flash_fn is not None
          else flash_terminal_detached(
              env=env,
              pty_resolver=pty_resolver,
              popen_fn=popen_fn,
          )
      )
    except Exception:  # pylint: disable=broad-except
      flashed = False
  if flashed:
    outcome = PlaybackOutcome(
        played=outcome.played,
        backend=outcome.backend,
        resolved_path=outcome.resolved_path,
        reason=outcome.reason,
        flashed=True,
    )
  return _finish(outcome, ticket_id_override=marker_ticket_id)


class PlayAlertScript(BaseScript):
  """CLI runner for testing and inspecting Makeflow audio alerts (GH-641, SCAR-ARCH-0005)."""

  def __init__(self) -> None:
    """Initializes parsed argument storage."""
    super().__init__()
    self.parsed: Any = None

  def parse_args(self, args: Optional[List[str]] = None) -> None:
    """Parses CLI flags for ``scripts/play_alert.py``.

    Args:
      args: Optional list of CLI argument strings.

    Raises:
      HelpExit: When ``--help`` or ``-h`` is requested.
      ReflexArgumentError: When unknown flags are passed.
    """
    super().parse_args(args)
    parser = SilentArgumentParser(
        prog="play_alert.py",
        description=(
            "Test Makeflow audio alert configuration, sound resolution, and"
            " platform playback backends."
        ),
    )
    parser.add_argument(
        "--test",
        action="store_true",
        help="Play the resolved sound synchronously and print diagnostic info.",
    )
    parser.add_argument(
        "--finish",
        action="store_true",
        help=(
            "Test notifications.finishSoundFile (Target 90 completion sound)"
            " instead of notifications.soundFile."
        ),
    )
    parser.add_argument(
        "--sound-file",
        dest="sound_file",
        default=None,
        help="Override configured soundFile/finishSoundFile (name, path, or 'bell').",
    )
    parser.add_argument(
        "--workspace",
        dest="workspace",
        default=None,
        help="Target workspace directory for config and relative path resolution.",
    )
    parser.add_argument(
        "--list-sounds",
        dest="list_sounds",
        action="store_true",
        help="List all bundled CC0 sound names and exit.",
    )
    self.parsed = parser.parse_args(self.raw_args)

  def run(self) -> int:
    """Executes ``--list-sounds`` or synchronous/detached alert playback.

    Returns:
      Exit code ``0`` on success or clean diagnostic report, ``1`` when
      ``--test`` playback fails to play.
    """
    if self.parsed.list_sounds:
      self.stdout.write("Bundled CC0 alert sounds (assets/sounds/):\n")
      for name in BUNDLED_SOUNDS:
        suffix = " (default)" if name == "ui_interaction_bell" else ""
        self.stdout.write(f"  - {name}{suffix}\n")
      return 0

    ws_dir = self.parsed.workspace
    payload = {"workspacePaths": [ws_dir]} if ws_dir else {}
    bundle = load_notifications_bundle(payload, workspace_dir=ws_dir)
    notif_cfg = bundle.config
    config_source = bundle.source

    if self.parsed.sound_file is not None:
      raw_sound = self.parsed.sound_file
      effective_base = ws_dir or safe_getcwd()
      effective_source = f"--sound-file ({config_source})"
    elif self.parsed.finish:
      raw_sound = notif_cfg.get("finishSoundFile", "")
      effective_base = bundle.finish_sound_base_dir
      effective_source = config_source
    else:
      raw_sound = notif_cfg.get("soundFile", "")
      effective_base = bundle.sound_base_dir
      effective_source = config_source

    target = resolve_sound_target(
        raw_sound,
        base_dir=effective_base,
        workspace_dir=ws_dir,
    )
    flash_enabled = bool(notif_cfg.get("flashTerminal", True))

    if self.parsed.test:
      outcome = play_alert_sync(target)
      flashed = False
      if outcome.played and flash_enabled:
        flashed = flash_terminal_sync()
      sound_display = notif_cfg.get("soundFile", "") or "(disabled)"
      finish_display = notif_cfg.get("finishSoundFile", "") or "(disabled)"
      log_display = notif_cfg.get("logFile", "") or "(disabled)"
      target_label = "finishSoundFile" if self.parsed.finish else "soundFile"
      self.stdout.write(f"Config source: {effective_source}\n")
      self.stdout.write(f"Configured soundFile: {sound_display}\n")
      self.stdout.write(f"Configured finishSoundFile: {finish_display}\n")
      self.stdout.write(f"Configured logFile: {log_display}\n")
      self.stdout.write(f"Configured flashTerminal: {flash_enabled}\n")
      self.stdout.write(
          f"Active test target ({target_label}):"
          f" {raw_sound or '(disabled)'}\n"
      )
      self.stdout.write(
          f"Resolved target: {target.path or '(disabled)'} ({target.kind})\n"
      )
      self.stdout.write(
          f"Player backend: {outcome.backend or '(none)'}\n"
      )
      flash_status = (
          "flashed"
          if flashed
          else ("disabled" if not flash_enabled else "skipped")
      )
      self.stdout.write(f"Terminal flash: {flash_status}\n")
      self.stdout.write(
          f"Status: {'played' if outcome.played else 'not played'}"
          f" ({outcome.reason})\n"
      )
      return 0 if outcome.played else 1

    outcome = play_alert_detached(target)
    if outcome.played and flash_enabled:
      flash_terminal_detached()
    return 0 if outcome.played or target.kind == "disabled" else 1


def main(
    args: Optional[Sequence[str]] = None,
    stdout: Optional[TextIO] = None,
    stderr: Optional[TextIO] = None,
    stdin: Optional[TextIO] = None,
) -> int:
  """Executes ``PlayAlertScript`` with explicit or default streams.

  Args:
    args: Optional CLI arguments sequence. Defaults to ``[]``.
    stdout: Optional output stream. Defaults to ``sys.stdout``.
    stderr: Optional error stream. Defaults to ``sys.stderr``.
    stdin: Optional input stream. Defaults to ``sys.stdin``.

  Returns:
    Integer exit code returned by ``PlayAlertScript.execute()``.
  """
  return PlayAlertScript().execute(
      args=[] if args is None else list(args),
      stdout=stdout,
      stderr=stderr,
      stdin=stdin,
  )
