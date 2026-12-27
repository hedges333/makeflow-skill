"""Deterministic template custom gate checking C function line counts (MIT).

# [PRODUCTION CONSIDERATION]: In production embedded C pipelines, replace this
# brace-depth line heuristic with clang-tidy readability-function-size,
# libclang AST traversal, or compiler warning flags (-Wall -Wextra -Werror)
# because string literals, macros, and conditional compilation can skew naive
# brace counting.
"""

import os
from pathlib import Path
import sys
from typing import List, Tuple

MAX_FUNCTION_LINES = 60


def find_oversized_functions(source_text: str, max_lines: int = MAX_FUNCTION_LINES) -> List[Tuple[int, int]]:
  """Finds top-level brace-delimited C blocks exceeding ``max_lines``.

  Args:
    source_text: UTF-8 C source code text.
    max_lines: Maximum permitted inclusive line count per top-level block.

  Returns:
    List of ``(start_line, line_span)`` tuples violating ``max_lines``.
  """
  violations: List[Tuple[int, int]] = []
  depth = 0
  start_line = 0
  for lineno, line in enumerate(source_text.splitlines(), start=1):
    opens = line.count("{")
    closes = line.count("}")
    if depth == 0 and opens > 0:
      start_line = lineno
    depth = max(0, depth + opens - closes)
    if depth == 0 and start_line > 0 and closes > 0:
      span = lineno - start_line + 1
      if span > max_lines:
        violations.append((start_line, span))
      start_line = 0
  return violations


def main() -> int:
  """Checks matched C files from ``MAKEFLOW_PACK_MATCHED_FILES`` for bounded function lengths.

  Returns:
    ``0`` when all matched C files stay within ``MAX_FUNCTION_LINES``, else ``1``.
  """
  repo_root = Path(os.environ.get("MAKEFLOW_REPO_ROOT") or os.getcwd()).resolve()
  raw_files = os.environ.get("MAKEFLOW_PACK_MATCHED_FILES", "")
  matched = [line.strip() for line in raw_files.splitlines() if line.strip()]

  failures: List[str] = []
  for rel_path in matched:
    if not rel_path.lower().endswith((".c", ".h")):
      continue
    candidate = (repo_root / rel_path).resolve()
    if not candidate.is_relative_to(repo_root) or not candidate.is_file():
      continue
    text = candidate.read_text(encoding="utf-8", errors="replace")
    for start_line, span in find_oversized_functions(text):
      failures.append(
          f"{rel_path}:{start_line}: block spans {span} lines (limit is {MAX_FUNCTION_LINES})."
      )

  if failures:
    for item in failures:
      sys.stderr.write(f"GATE VIOLATION: {item}\n")
    return 1
  return 0


if __name__ == "__main__":
  sys.exit(main())
