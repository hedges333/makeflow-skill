"""Deterministic NIST SSDF (SP 800-218) lockfile and security policy gate.

Verifies presence of a non-empty security disclosure policy (``SECURITY.md``,
NIST SSDF RV.1) and committed non-empty pinned lockfiles for detected package
ecosystems (NIST SSDF PW.4, PS.3). Uses only the Python standard library.
"""

import os
from pathlib import Path
import sys
from typing import List, Optional, Sequence, Tuple

SECURITY_POLICY_CANDIDATES: Tuple[str, ...] = (
    "SECURITY.md",
    ".github/SECURITY.md",
    "docs/SECURITY.md",
)

MANIFEST_LOCKFILE_MAP: Tuple[Tuple[str, Tuple[str, ...]], ...] = (
    (
        "package.json",
        (
            "package-lock.json",
            "npm-shrinkwrap.json",
            "yarn.lock",
            "pnpm-lock.yaml",
            "bun.lock",
            "bun.lockb",
        ),
    ),
    ("Cargo.toml", ("Cargo.lock",)),
    ("go.mod", ("go.sum",)),
    ("Gemfile", ("Gemfile.lock",)),
    ("composer.json", ("composer.lock",)),
    ("pubspec.yaml", ("pubspec.lock",)),
    ("Pipfile", ("Pipfile.lock",)),
)

PYTHON_MANIFEST_FILES: Tuple[str, ...] = (
    "pyproject.toml",
    "requirements.in",
)

PYTHON_LOCKFILES: Tuple[str, ...] = (
    "poetry.lock",
    "uv.lock",
    "pdm.lock",
    "Pipfile.lock",
)


def _safe_repo_file(repo_root: Path, rel_path: str) -> Optional[Path]:
  """Resolves ``rel_path`` strictly inside resolved ``repo_root`` when it is a regular file."""
  try:
    resolved_root = repo_root.resolve()
    candidate = (resolved_root / rel_path).resolve()
  except (OSError, RuntimeError):
    return None
  if not candidate.is_relative_to(resolved_root) or not candidate.is_file():
    return None
  return candidate


def _is_non_empty_file(path: Path) -> bool:
  """Returns True when ``path`` has a strictly positive byte size."""
  try:
    return path.stat().st_size > 0
  except OSError:
    return False


def _fold_logical_requirement_lines(raw_text: str) -> List[str]:
  """Folds physical backslash-continued lines into logical requirement lines."""
  logical_lines: List[str] = []
  buffer_parts: List[str] = []
  for physical in raw_text.splitlines():
    stripped_right = physical.rstrip(" \t\r")
    if stripped_right.endswith("\\"):
      buffer_parts.append(stripped_right[:-1])
      continue
    buffer_parts.append(physical)
    logical_lines.append(" ".join(buffer_parts))
    buffer_parts = []
  if buffer_parts:
    logical_lines.append(" ".join(buffer_parts))
  return logical_lines


def _has_pinned_requirements(req_path: Path) -> bool:
  """Returns True when a requirements file has at least one pinned entry and zero unpinned specs."""
  try:
    raw_text = req_path.read_text(encoding="utf-8", errors="replace")
  except OSError:
    return False

  pinned_count = 0
  for logical_line in _fold_logical_requirement_lines(raw_text):
    line = logical_line.split("#", 1)[0].strip()
    if not line or line.startswith("-"):
      continue
    spec = line.split(" --", 1)[0].strip()
    if "==" in spec or " @ " in spec:
      pinned_count += 1
    else:
      return False
  return pinned_count > 0


def check_security_policy(repo_root: Path) -> List[str]:
  """Checks that a non-empty ``SECURITY.md`` disclosure policy exists (NIST SSDF RV.1).

  Args:
    repo_root: Repository root directory.

  Returns:
    List of violation strings (empty when compliant).
  """
  for rel_path in SECURITY_POLICY_CANDIDATES:
    found = _safe_repo_file(repo_root, rel_path)
    if found is None:
      continue
    try:
      if found.read_text(encoding="utf-8", errors="replace").strip():
        return []
    except OSError:
      continue
  locations = ", ".join(SECURITY_POLICY_CANDIDATES)
  return [
      f"NIST SSDF RV.1: Missing non-empty security disclosure policy (expected one of: {locations})."
  ]


def _has_non_empty_dedicated_python_lock(repo_root: Path) -> bool:
  """Returns True when any non-empty dedicated Python lockfile exists."""
  for lock_rel in PYTHON_LOCKFILES:
    found = _safe_repo_file(repo_root, lock_rel)
    if found is not None and _is_non_empty_file(found):
      return True
  return False


def check_pinned_lockfiles(repo_root: Path) -> List[str]:
  """Checks that detected package ecosystem manifests have non-empty committed lockfiles (NIST SSDF PW.4).

  Args:
    repo_root: Repository root directory.

  Returns:
    List of violation strings (empty when compliant).
  """
  violations: List[str] = []

  for manifest_rel, lock_candidates in MANIFEST_LOCKFILE_MAP:
    if _safe_repo_file(repo_root, manifest_rel) is None:
      continue
    has_valid_lock = any(
        (lock_file := _safe_repo_file(repo_root, lock_rel)) is not None
        and _is_non_empty_file(lock_file)
        for lock_rel in lock_candidates
    )
    if not has_valid_lock:
      expected = ", ".join(lock_candidates)
      violations.append(
          f"NIST SSDF PW.4: Manifest '{manifest_rel}' is missing a non-empty pinned lockfile (expected one of: {expected})."
      )

  has_dedicated_py_lock = _has_non_empty_dedicated_python_lock(repo_root)
  req_txt = _safe_repo_file(repo_root, "requirements.txt")
  req_dev = _safe_repo_file(repo_root, "requirements-dev.txt")
  present_py_manifests = [
      m for m in PYTHON_MANIFEST_FILES if _safe_repo_file(repo_root, m) is not None
  ]

  if present_py_manifests:
    for py_manifest in present_py_manifests:
      if has_dedicated_py_lock:
        continue
      if req_txt is not None:
        if not _has_pinned_requirements(req_txt):
          violations.append(
              f"NIST SSDF PW.4: Python manifest '{py_manifest}' has unpinned 'requirements.txt' (pin versions with '==')."
          )
      elif req_dev is not None and _has_pinned_requirements(req_dev):
        continue
      else:
        expected = ", ".join((*PYTHON_LOCKFILES, "pinned requirements.txt (==)"))
        violations.append(
            f"NIST SSDF PW.4: Python manifest '{py_manifest}' is missing a pinned lockfile (expected one of: {expected})."
        )
  elif req_txt is not None and not has_dedicated_py_lock:
    if not _has_pinned_requirements(req_txt):
      violations.append(
          "NIST SSDF PW.4: Standalone 'requirements.txt' contains unpinned dependencies (pin versions with '==')."
      )

  return violations


def evaluate_ssdf_hygiene(repo_root: Path) -> List[str]:
  """Evaluates both security policy and lockfile hygiene checks on ``repo_root``.

  Args:
    repo_root: Repository root directory.

  Returns:
    Combined list of violation strings.
  """
  violations: List[str] = []
  violations.extend(check_security_policy(repo_root))
  violations.extend(check_pinned_lockfiles(repo_root))
  return violations


def main(argv: Optional[Sequence[str]] = None) -> int:
  """Entrypoint for the ``ssdf-lockfile-and-security-policy`` Makeflow pack gate.

  Args:
    argv: Unused CLI argument sequence (reserved for test compatibility).

  Returns:
    ``0`` when compliant, ``1`` when one or more SSDF hygiene violations exist.
  """
  _ = argv
  repo_root = Path(os.environ.get("MAKEFLOW_REPO_ROOT") or os.getcwd()).resolve()
  violations = evaluate_ssdf_hygiene(repo_root)
  if violations:
    for item in violations:
      sys.stderr.write(f"GATE VIOLATION: {item}\n")
    return 1
  return 0


if __name__ == "__main__":
  sys.exit(main())
