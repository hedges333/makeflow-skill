"""Shared GNU Make 3.81+ detection, gmake fallback, and install guidance (GH-401).

Provides stateless probing utilities for resolving a verified GNU Make 3.81+
executable from ``MAKE``, ``make``, or ``gmake`` across workflow gates,
regression verification, and session hooks.
"""

from dataclasses import dataclass
import os
import re
import shutil
import subprocess
from typing import List, Mapping, Optional, Set, Tuple

MIN_GNU_MAKE_VERSION: Tuple[int, int] = (3, 81)
GNU_MAKE_INSTALL_HINTS: str = (
    "Install GNU Make 3.81+ (Linux: apt install make, macOS:"
    " xcode-select --install, BSD: pkg install gmake) or set MAKE to a"
    " GNU Make binary."
)

_GNU_MAKE_VERSION_RE = re.compile(r"GNU Make\s+(\d+)\.(\d+)")


@dataclass(frozen=True)
class GnuMakeProbeResult:
  """Verified GNU Make executable metadata returned by ``is_gnu_make``.

  Attributes:
    executable: Resolved executable path passed to ``--version``.
    version: Parsed ``(major, minor)`` GNU Make version tuple.
    version_line: First non-empty line emitted by ``--version``.
  """

  executable: str
  version: Tuple[int, int]
  version_line: str


def parse_gnu_make_version(output: str) -> Optional[Tuple[int, int]]:
  """Parses a ``(major, minor)`` version tuple from ``--version`` output.

  Args:
    output: Raw stdout or stderr text produced by ``<make> --version``.

  Returns:
    ``(major, minor)`` tuple when ``GNU Make <major>.<minor>`` appears in
    ``output``, otherwise ``None``.
  """
  if not output:
    return None
  match = _GNU_MAKE_VERSION_RE.search(output)
  if not match:
    return None
  return int(match.group(1)), int(match.group(2))


def is_gnu_make(
    executable: str,
    *,
    min_version: Tuple[int, int] = MIN_GNU_MAKE_VERSION,
    timeout: float = 5.0,
) -> Optional[GnuMakeProbeResult]:
  """Probes an executable with ``--version`` to verify GNU Make compatibility.

  Args:
    executable: Absolute or relative path to a candidate make executable.
    min_version: Minimum required ``(major, minor)`` GNU Make version tuple.
    timeout: Subprocess timeout in seconds for the ``--version`` probe.

  Returns:
    ``GnuMakeProbeResult`` when ``executable`` exits ``0`` and reports GNU Make
    at or above ``min_version``, otherwise ``None``.
  """
  cleaned = (executable or "").strip()
  if not cleaned:
    return None
  try:
    proc = subprocess.run(
        [cleaned, "--version"],
        capture_output=True,
        text=True,
        errors="replace",
        check=False,
        timeout=timeout,
    )
  except (OSError, subprocess.SubprocessError):
    return None

  if proc.returncode != 0:
    return None
  stdout_text = proc.stdout or ""
  combined = stdout_text if "GNU Make" in stdout_text else (
      f"{stdout_text}\n{proc.stderr or ''}"
  )
  version = parse_gnu_make_version(combined)
  if version is None or version < min_version:
    return None

  first_line = next(
      (line.strip() for line in combined.splitlines() if line.strip()),
      f"GNU Make {version[0]}.{version[1]}",
  )
  return GnuMakeProbeResult(
      executable=cleaned,
      version=version,
      version_line=first_line,
  )


def resolve_gnu_make(
    env: Optional[Mapping[str, str]] = None,
    *,
    min_version: Tuple[int, int] = MIN_GNU_MAKE_VERSION,
    timeout: float = 5.0,
) -> Optional[str]:
  """Resolves a verified GNU Make 3.81+ executable from ``MAKE``, ``make``, or ``gmake``.

  Probes candidates in priority order:
  1. Explicit ``MAKE`` environment variable override when set.
  2. ``make`` on ``PATH`` (GNU Make on Linux and macOS Command Line Tools).
  3. ``gmake`` on ``PATH`` as a fallback when ``make`` is missing, non-GNU,
     or older than ``min_version`` (common on BSD and Solaris systems).

  Args:
    env: Optional environment mapping (defaults to ``os.environ``).
    min_version: Minimum required ``(major, minor)`` GNU Make version tuple.
    timeout: Subprocess timeout in seconds per ``--version`` probe.

  Returns:
    Resolved path to the first verified GNU Make executable, or ``None`` when
    no compatible GNU Make binary is found.
  """
  source_env = os.environ if env is None else env
  path_var = source_env.get("PATH", "")

  raw_candidates: List[str] = []
  explicit_make = (source_env.get("MAKE") or "").strip()
  if explicit_make:
    raw_candidates.append(explicit_make)
  raw_candidates.extend(["make", "gmake"])

  seen: Set[str] = set()
  for candidate in raw_candidates:
    resolved = shutil.which(candidate, path=path_var)
    if not resolved:
      continue
    norm = os.path.normpath(resolved)
    if norm in seen:
      continue
    seen.add(norm)
    if is_gnu_make(resolved, min_version=min_version, timeout=timeout) is not None:
      return resolved
  return None


def format_missing_gnu_make_guidance(context: str = "") -> str:
  """Formats an actionable error or warning message when GNU Make is missing.

  Args:
    context: Optional short phrase describing the blocked operation.

  Returns:
    Single-line message stating the GNU Make 3.81+ requirement and platform
    install hints.
  """
  cleaned = " ".join((context or "").split())
  if cleaned:
    return f"GNU Make 3.81+ is required for {cleaned}. {GNU_MAKE_INSTALL_HINTS}"
  return f"GNU Make 3.81+ is required. {GNU_MAKE_INSTALL_HINTS}"
