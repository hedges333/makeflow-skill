"""Shared cross-agent adapter constants and pure test helper utilities (GH-502).

Centralizes canonical adapter file lists, repository path resolution, synthetic
scar catalog routing checks, Makefile test discovery validation, frontmatter and
Markdown section parsers, Simple English checks, and Reference 14 polyglot
pointer validators for reuse across domain-scoped compatibility test suites.
"""

import os
import re
import sys

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
  sys.path.insert(0, REPO_ROOT)

from lib.scars.candidate import split_into_sentences  # noqa: E402


def repo_path(*parts):
  """Resolves path relative to REPO_ROOT."""
  return os.path.normpath(os.path.join(REPO_ROOT, *parts))


# Canonical cross-agent adapter files (GH-484, GH-850).
CROSS_AGENT_ADAPTER_FILES: tuple[str, ...] = (
    "CLAUDE.md",
    ".cursorrules",
    ".cursor/rules/makeflow.mdc",
    ".github/copilot-instructions.md",
    "adapters/chatgpt/instructions.md",
    "adapters/opencode/AGENTS.md",
    "adapters/grok/AGENTS.md",
)


# Adapters that include an explicit Target 90 CHANGELOG.md summary section.
TARGET_90_SUMMARY_ADAPTER_FILES: tuple[str, ...] = (
    "CLAUDE.md",
    "adapters/chatgpt/instructions.md",
    "adapters/opencode/AGENTS.md",
    "adapters/grok/AGENTS.md",
)


def check_scar_catalog_routing(catalog_text, scar_id, spoke_filename):
  """Verifies strict table row routing for a synthetic scar entry (SCAR-TOOL-0015)."""
  pattern = rf"(?m)^\|\s*`{re.escape(scar_id)}`\s*\|.*\|\s*\[`scars/{re.escape(spoke_filename)}`\]"
  return bool(re.search(pattern, catalog_text))


def check_makefile_test_discovery(
    mk_text: str, required_targets: tuple[str, ...] = ()
) -> list[str]:
  """Verifies Makefile wires test-static, parallel run_tests.py across TESTS_DIR, and convenience targets."""
  errors = []
  mk_rel = "Makefile"
  if "test-static:" not in mk_text:
    errors.append(f"{mk_rel} must define 'test-static:' target")

  lines = mk_text.splitlines()
  test_idx = next(
      (i for i, ln in enumerate(lines) if ln.startswith("test:")), None
  )
  if test_idx is None:
    errors.append(f"{mk_rel} must define 'test:' target")
  else:
    prereqs = lines[test_idx][len("test:") :].strip().split()
    body_idx = test_idx
    body_prereqs = prereqs
    if prereqs == ["_test-body"]:
      delegated_idx = next(
          (i for i, ln in enumerate(lines) if ln.startswith("_test-body:")),
          None,
      )
      if delegated_idx is not None:
        body_idx = delegated_idx
        body_prereqs = lines[delegated_idx][len("_test-body:") :].strip().split()
    if body_prereqs != ["test-static"]:
      errors.append(
          f"{mk_rel} 'test:' target must list 'test-static' as its sole prerequisite"
      )
    recipe_lines = []
    for ln in lines[body_idx + 1 :]:
      if ln.startswith("\t") or not ln.strip() or ln.lstrip().startswith("#"):
        recipe_lines.append(ln)
      else:
        break
    active_cmds = []
    cur_parts = []
    for ln in recipe_lines:
      if not ln.startswith("\t"):
        continue
      stripped = ln.lstrip()
      if stripped.startswith("#"):
        continue
      cur_parts.append(stripped.rstrip("\\").strip())
      if not ln.rstrip().endswith("\\"):
        active_cmds.append(" ".join(cur_parts))
        cur_parts = []
    if cur_parts:
      active_cmds.append(" ".join(cur_parts))

    has_discovery_cmd = any(
        "$(PYTHON)" in seg
        and (
            "$(SCRIPTS_DIR)/run_tests.py" in seg
            or "scripts/run_tests.py" in seg
        )
        and "$(TESTS_DIR)" in seg
        for cmd in active_cmds
        for seg in re.split(r"\s*(?:\|\||&&|;)\s*", cmd)
    )
    if not has_discovery_cmd:
      errors.append(
          f"{mk_rel} 'test:' recipe must run '$(PYTHON) \"$(SCRIPTS_DIR)/run_tests.py\"' across '$(TESTS_DIR)'"
      )

  if "PYTHON ?=" not in mk_text:
    errors.append(
        f"{mk_rel} must declare 'PYTHON ?= python3' configurable interpreter macro"
    )
  if "@python3 " in mk_text:
    errors.append(
        f"{mk_rel} test recipes must use $(PYTHON) instead of hardcoded python3"
    )

  for target in required_targets:
    if not re.search(rf"(?m)^{re.escape(target)}:", mk_text):
      errors.append(f"{mk_rel} must define '{target}:' target")

  return errors


_POLYGLOT_CONTRACTION_RE = re.compile(
    r"\b(?:don't|doesn't|isn't|aren't|wasn't|weren't|can't|cannot't|won't|"
    r"wouldn't|shouldn't|couldn't|hasn't|haven't|hadn't|it's|that's|there's|"
    r"we're|they're|you're|I'm|let's)\b",
    re.IGNORECASE,
)


_MD_FENCE_OPEN_RE = re.compile(r"^[ \t]*(`{3,}|~{3,})[ \t]*(.*)$")


_MD_FENCE_CLOSE_RE = re.compile(r"^[ \t]*(`{3,}|~{3,})[ \t]*$")


def _scan_markdown_fences(text: str) -> tuple[list[str], list[str], bool]:
  """Scans CommonMark fenced code blocks line-by-line (backticks or tildes, >= 3 chars)."""
  prose_lines: list[str] = []
  tags: set[str] = set()
  has_any_fence = False
  fence_char: str | None = None
  fence_len = 0

  for line in text.splitlines():
    if fence_char is None:
      m_open = _MD_FENCE_OPEN_RE.match(line)
      if m_open:
        marker = m_open.group(1)
        rest = m_open.group(2).strip()
        if not (marker[0] == "`" and "`" in rest):
          fence_char = marker[0]
          fence_len = len(marker)
          has_any_fence = True
          if rest:
            tags.add(rest.split()[0])
          continue
      stripped = line.strip()
      if stripped and not stripped.startswith("#"):
        prose_lines.append(stripped)
    else:
      m_close = _MD_FENCE_CLOSE_RE.match(line)
      if (
          m_close
          and m_close.group(1)[0] == fence_char
          and len(m_close.group(1)) >= fence_len
      ):
        fence_char = None
        fence_len = 0

  return prose_lines, sorted(tags), has_any_fence


def _check_prose_outside_fences_simple_english(
    label: str, section_text: str, max_words: int = 25
) -> list[str]:
  """Checks Simple English punctuation, contractions, and sentence length outside code fences."""
  if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)
  from lib.scars.candidate import count_words_in_sentence, split_into_sentences

  prose_lines, _, _ = _scan_markdown_fences(section_text)
  prose_text = "\n".join(prose_lines)
  if not prose_text:
    return [f"{label} missing Simple English prose"]

  errs = _check_section_simple_english(label, prose_text)
  for sent in split_into_sentences(prose_text):
    wc = count_words_in_sentence(sent)
    if wc > max_words:
      errs.append(
          f"{label} exceeds {max_words}-word Simple English sentence ceiling ({wc} words): {sent}"
      )
  return errs


def parse_frontmatter(content):
  """Parses YAML frontmatter from markdown file content."""
  if not content.startswith("---"):
    return {}
  parts = content.split("---", 2)
  if len(parts) < 3:
    return {}
  frontmatter_str = parts[1]
  result = {}
  current_dict = None
  current_list = None
  current_section = None
  for line in frontmatter_str.splitlines():
    raw = line
    s = line.strip()
    if not s or s.startswith("#"):
      continue
    if raw.startswith("  ") or raw.startswith("\t"):
      if current_section:
        if s.startswith("- "):
          if current_list is None:
            current_list = []
            result[current_section] = current_list
          current_list.append(s[2:].strip())
        elif ":" in s:
          if current_dict is None:
            current_dict = {}
            result[current_section] = current_dict
          k, v = s.split(":", 1)
          k = k.strip()
          vl = v.strip().lower()
          if vl == "true":
            current_dict[k] = True
          elif vl == "false":
            current_dict[k] = False
          else:
            current_dict[k] = v.strip()
      continue
    current_dict = None
    current_list = None
    current_section = None
    if ":" in s:
      k, v = s.split(":", 1)
      k = k.strip()
      v = v.strip()
      if not v:
        current_section = k
      else:
        vl = v.lower()
        if vl == "true":
          result[k] = True
        elif vl == "false":
          result[k] = False
        else:
          result[k] = v
  return result


def parse_opencode_permissions_frontmatter(
    content: str,
) -> list[tuple[str, str, str]]:
  """Parses OpenCode v2 YAML `permissions:` rule blocks into (action, resource, effect) tuples."""
  if not content.startswith("---"):
    return []
  parts = content.split("---", 2)
  if len(parts) < 3:
    return []
  frontmatter_str = parts[1]
  rules: list[tuple[str, str, str]] = []
  in_permissions = False
  current: dict[str, str] | None = None

  def _flush() -> None:
    if current and {"action", "resource", "effect"} <= set(current):
      rules.append((current["action"], current["resource"], current["effect"]))

  for raw_line in frontmatter_str.splitlines():
    stripped = raw_line.strip()
    if not stripped or stripped.startswith("#"):
      continue
    if not raw_line.startswith((" ", "\t")):
      if in_permissions:
        _flush()
        current = None
      in_permissions = stripped == "permissions:"
      continue
    if not in_permissions:
      continue
    if stripped.startswith("- "):
      _flush()
      current = {}
      rest = stripped[2:].strip()
      if ":" in rest:
        k, v = rest.split(":", 1)
        current[k.strip()] = v.strip().strip('"').strip("'")
    elif current is not None and ":" in stripped:
      k, v = stripped.split(":", 1)
      current[k.strip()] = v.strip().strip('"').strip("'")
  if in_permissions:
    _flush()
  return rules


def _check_prose_punctuation(fname: str, text: str) -> list[str]:
  """Verifies prose lines outside code blocks, inline code, tables, and headings have zero ';' or '—'."""
  errs = []
  in_fence = False
  for idx, raw_line in enumerate(text.splitlines(), start=1):
    stripped = raw_line.strip()
    if stripped.startswith("```"):
      in_fence = not in_fence
      continue
    if in_fence or not stripped:
      continue
    if stripped.startswith("#") or stripped.startswith("|"):
      continue
    scrubbed = re.sub(r"`[^`]*`", "", stripped)
    if ";" in scrubbed:
      errs.append(f"{fname}:{idx} contains forbidden semicolon (';') in prose")
    if "\u2014" in scrubbed:
      errs.append(f"{fname}:{idx} contains forbidden em-dash ('—') in prose")
  return errs


def _count_markdown_table_data_rows(text: str) -> int:
  """Counts Markdown table data rows (excluding header and separator lines)."""
  in_table = False
  header_seen = False
  sep_seen = False
  data_rows = 0
  for raw_line in text.splitlines():
    stripped = raw_line.strip()
    if stripped.startswith("|") and stripped.endswith("|"):
      if not in_table:
        in_table = True
        header_seen = True
        sep_seen = False
      elif header_seen and not sep_seen and re.match(r"^\|[\s:\-\|]+\|$", stripped):
        sep_seen = True
      elif sep_seen:
        data_rows += 1
    else:
      in_table = False
      header_seen = False
      sep_seen = False
  return data_rows


def _extract_markdown_h2_section(text: str, heading_substring: str) -> str:
  """Extracts the Markdown content belonging to the H2 section matching heading_substring."""
  captured = []
  in_section = False
  in_fence = False
  target_lower = heading_substring.lower()
  for raw_line in text.splitlines():
    stripped = raw_line.strip()
    if stripped.startswith("```"):
      in_fence = not in_fence
    if (
        not in_fence
        and stripped.startswith("## ")
        and not stripped.startswith("###")
    ):
      if in_section:
        break
      if target_lower in stripped.lower():
        in_section = True
        captured.append(raw_line)
        continue
    if in_section:
      captured.append(raw_line)
  return "\n".join(captured)


def _extract_markdown_h3_section(text: str, heading_prefix: str) -> str:
  """Extracts an H3 section up to the next H2/H3 heading or horizontal rule."""
  captured: list[str] = []
  in_section = False
  in_fence = False
  target_lower = heading_prefix.lower()
  for raw_line in text.splitlines():
    stripped = raw_line.strip()
    if stripped.startswith("```"):
      in_fence = not in_fence
    if not in_fence:
      if in_section and (
          stripped.startswith("## ")
          or stripped.startswith("### ")
          or stripped == "---"
      ):
        break
      if (
          not in_section
          and stripped.startswith("### ")
          and stripped.lower().startswith(target_lower)
      ):
        in_section = True
        captured.append(raw_line)
        continue
    if in_section:
      captured.append(raw_line)
  return "\n".join(captured)


def _extract_agent_frontmatter_tools(text: str) -> tuple[str, str]:
  """Splits YAML frontmatter from agent markdown body."""
  match = re.match(r"^---\n([\s\S]*?)\n---\n([\s\S]*)$", text)
  if not match:
    return "", text
  return match.group(1), match.group(2)


def _check_section_simple_english(label: str, text: str) -> list[str]:
  """Checks zero contractions, semicolons, and em-dashes in prose outside code spans."""
  from lib.scars.candidate import _CONTRACTION_RE

  errs = _check_prose_punctuation(label, text)
  in_fence = False
  for idx, raw_line in enumerate(text.splitlines(), start=1):
    stripped = raw_line.strip()
    if stripped.startswith("```"):
      in_fence = not in_fence
      continue
    if in_fence or not stripped or stripped.startswith("#"):
      continue
    scrubbed = re.sub(r"`[^`]*`", "", stripped)
    contraction = _CONTRACTION_RE.search(scrubbed)
    if contraction:
      errs.append(
          f"{label}:{idx} contains forbidden contraction '{contraction.group(0)}' in prose"
      )
    if stripped.startswith("|"):
      if ";" in scrubbed:
        errs.append(f"{label}:{idx} contains forbidden semicolon (';') in table prose")
      if "\u2014" in scrubbed:
        errs.append(f"{label}:{idx} contains forbidden em-dash ('—') in table prose")
  return errs


def _extract_scar_block(spoke_text: str, scar_id: str) -> str:
  """Extracts a single scar section from a Tier 1 markdown spoke file.

  Args:
    spoke_text: Full markdown text of a Tier 1 scar spoke file.
    scar_id: Canonical scar identifier such as 'SCAR-PROC-0089'.

  Returns:
    The extracted scar section text, or an empty string if missing.
  """
  match = re.search(
      rf"(?ms)^###\s+{re.escape(scar_id)}:.*?(?=^###\s+SCAR-|\Z)",
      spoke_text,
  )
  return match.group(0) if match else ""


def _parse_scar_markdown_fields(scar_block: str, scar_id: str) -> dict[str, str]:
  """Parses markdown scar fields into a ScarCandidateValidator dictionary.

  Args:
    scar_block: Extracted markdown block for one scar.
    scar_id: Canonical scar identifier.

  Returns:
    Dictionary formatted for ScarCandidateValidator.validate().
  """
  field_map = {
      "Wound": "wound",
      "Trap": "trap",
      "Circuit Breaker": "circuit_breaker",
      "Permanent Reflex": "reflex",
      "Socratic Probe": "socratic_probe",
  }
  parsed: dict[str, str] = {"id": scar_id}
  for md_label, key in field_map.items():
    match = re.search(rf"(?m)^-\s+\*\*{re.escape(md_label)}\*\*:\s*(.+)$", scar_block)
    parsed[key] = match.group(1).strip() if match else ""
  if parsed.get("circuit_breaker"):
    parsed["raw_circuit_breaker"] = parsed["circuit_breaker"]
  return parsed


def _check_lines_procedural_word_limit(
    label: str, lines: list[str], max_words: int = 20
) -> list[str]:
  """Verifies every sentence in procedural lines stays at or below max_words (GH-397)."""
  from lib.scars.candidate import count_words_in_sentence, mask_code_and_math_spans

  errs: list[str] = []
  for idx, raw_line in enumerate(lines, start=1):
    cleaned = re.sub(r"^\s*(?:\d+\.|[-*])\s+", "", raw_line).strip()
    if not cleaned or cleaned.startswith("#"):
      continue
    masked = mask_code_and_math_spans(cleaned)
    for sentence in split_into_sentences(masked):
      wcount = count_words_in_sentence(sentence)
      if wcount > max_words:
        errs.append(
            f"{label}:{idx} procedural sentence exceeds {max_words} words"
            f" ({wcount} words): '{sentence}'"
        )
  return errs


def _unfenced_section_lines(section_text: str) -> list[str]:
  """Returns unfenced non-heading lines from a Markdown section."""
  lines: list[str] = []
  in_fence = False
  for raw in section_text.splitlines():
    stripped = raw.strip()
    if stripped.startswith("```") or stripped.startswith("~~~"):
      in_fence = not in_fence
      continue
    if in_fence or not stripped or stripped.startswith("#"):
      continue
    lines.append(raw)
  return lines


POLYGLOT_SCRIPT_PATTERN_GUIDES = (
    (
        "bash_shell.md",
        "## Testable Script Pattern (Runner)",
        "bash",
        "script_runner_execute()",
    ),
    (
        "c.md",
        "## Testable Script Pattern (Runner)",
        "c",
        "script_runner_execute(",
    ),
    (
        "cpp.md",
        "## Testable Script Pattern (BaseScript)",
        "cpp",
        "class BaseScript",
    ),
    (
        "csharp.md",
        "## Testable Script Pattern (BaseScript)",
        "csharp",
        "public abstract class BaseScript",
    ),
    (
        "dart_flutter.md",
        "## Testable Script Pattern (BaseScript)",
        "dart",
        "abstract class BaseScript",
    ),
    (
        "dlang.md",
        "## Testable Script Pattern (BaseScript)",
        "d",
        "abstract class BaseScript",
    ),
    (
        "dotnet.md",
        "## Testable Script Pattern (BaseScript)",
        "csharp",
        "public abstract class BaseScript",
    ),
    (
        "elixir.md",
        "## Testable Script Pattern (Runner)",
        "elixir",
        "defmodule MyApp.CLI.Runner",
    ),
    (
        "go.md",
        "## Testable Script Pattern (Runner)",
        "go",
        "type Script interface",
    ),
    (
        "haxe.md",
        "## Testable Script Pattern (BaseScript)",
        "haxe",
        "abstract class BaseScript",
    ),
    (
        "java.md",
        "## Testable Script Pattern (BaseScript)",
        "java",
        "public abstract class BaseScript",
    ),
    (
        "javascript.md",
        "## Testable Script Pattern (BaseScript)",
        "javascript",
        "class BaseScript",
    ),
    (
        "julia.md",
        "## Testable Script Pattern (Runner)",
        "julia",
        "abstract type AbstractScript end",
    ),
    (
        "kotlin.md",
        "## Testable Script Pattern (BaseScript)",
        "kotlin",
        "abstract class BaseScript",
    ),
    (
        "lua.md",
        "## Testable Script Pattern (Runner)",
        "lua",
        "function Runner.execute(",
    ),
    (
        "nim.md",
        "## Testable Script Pattern (Runner)",
        "nim",
        "ScriptRunner*[Cfg, State] = object",
    ),
    (
        "odin.md",
        "## Testable Script Pattern (Runner)",
        "odin",
        "Runner :: struct",
    ),
    (
        "perl.md",
        "## Testable Script Pattern (BaseScript)",
        "perl",
        "package BaseScript;",
    ),
    (
        "php.md",
        "## Testable Script Pattern (BaseScript)",
        "php",
        "abstract class BaseScript",
    ),
    (
        "powershell.md",
        "## Testable Script Pattern (Runner)",
        "powershell",
        "function Invoke-ScriptRunner",
    ),
    (
        "python.md",
        "## Testable Script Pattern (BaseScript)",
        "python",
        "class BaseScript:",
    ),
    (
        "r.md",
        "## Testable Script Pattern (Runner)",
        "R",
        "cli_runner <- function(",
    ),
    (
        "ruby.md",
        "## Testable Script Pattern (BaseScript)",
        "ruby",
        "class BaseScript",
    ),
    (
        "rust.md",
        "## Testable Script Pattern (Runner)",
        "rust",
        "pub trait Script",
    ),
    (
        "scala.md",
        "## Testable Script Pattern (BaseScript)",
        "scala",
        "trait BaseScript[Config]",
    ),
    (
        "swift.md",
        "## Testable Script Pattern (Runner)",
        "swift",
        "public protocol ScriptRunner",
    ),
    (
        "typescript.md",
        "## Testable Script Pattern (BaseScript)",
        "typescript",
        "class BaseScript",
    ),
)

EXCLUDED_NON_CLI_POLYGLOT_GUIDES = (
    "gdscript_godot.md",
    "postgresql.md",
    "sql.md",
    "sqlite.md",
)


def check_polyglot_python_basescript_ast_lint_note(py_guide_text: str) -> list[str]:
  """Verifies polyglot/python.md documents ast-lint (SCAR-AST-0001) compatibility in Simple English (GH-245, GH-447)."""
  rel = "skills/makeflow/references/polyglot/python.md"
  errs: list[str] = []
  sec = _extract_markdown_h2_section(
      py_guide_text, "## Testable Script Pattern (BaseScript)"
  )
  if not sec:
    return [f"{rel} missing '## Testable Script Pattern (BaseScript)' section"]

  for tok in (
      "self.stderr.write",
      "except Exception as exc:",
      "SCAR-AST-0001",
      "make -f .workflow/state/Makefile ast-lint",
      "scripts/ast_scrub.py",
  ):
    if tok not in sec:
      errs.append(f"{rel} Python BaseScript section must document '{tok}'")

  errs.extend(
      _check_prose_outside_fences_simple_english(
          f"{rel} [Testable Script Pattern]", sec, max_words=25
      )
  )
  return errs


def check_ref14_section4_polyglot_pointers(
    ref14_text: str,
    polyglot_guides: dict[str, str] | None = None,
    repo_root: str | None = None,
) -> list[str]:
  """Verifies Reference 14 Section 4 delegates inline polyglot code to all qualifying polyglot/*.md guides (GH-447, GH-579)."""
  base_dir = repo_root or REPO_ROOT
  ref14_rel = "skills/makeflow/references/14_design_patterns_and_architecture.md"
  errs: list[str] = []

  qualifying_names = {fname for fname, _, _, _ in POLYGLOT_SCRIPT_PATTERN_GUIDES}
  excluded_names = set(EXCLUDED_NON_CLI_POLYGLOT_GUIDES)
  overlap = sorted(qualifying_names & excluded_names)
  if overlap:
    errs.append(
        f"POLYGLOT_SCRIPT_PATTERN_GUIDES and EXCLUDED_NON_CLI_POLYGLOT_GUIDES overlap: {overlap}"
    )

  sec4 = _extract_markdown_h2_section(
      ref14_text, "## 4. Testable Object-Oriented Script Pattern"
  )
  if not sec4:
    return [f"{ref14_rel} missing Section 4 'Testable Object-Oriented Script Pattern'"]

  _, tagged_fences, _ = _scan_markdown_fences(sec4)
  for lang_tag in tagged_fences:
    errs.append(
        f"{ref14_rel} Section 4 must not embed inline language code block '{lang_tag}'"
    )

  poly_h3 = _extract_markdown_h3_section(sec4, "### Polyglot Implementations")
  if not poly_h3:
    errs.append(f"{ref14_rel} Section 4 missing '### Polyglot Implementations'")
  else:
    _, _, poly_has_fence = _scan_markdown_fences(poly_h3)
    if poly_has_fence:
      errs.append(
          f"{ref14_rel} Section 4 '### Polyglot Implementations' must not embed fenced code blocks"
      )
    errs.extend(
        _check_prose_outside_fences_simple_english(
            f"{ref14_rel} [Section 4 Polyglot Implementations]",
            poly_h3,
            max_words=25,
        )
    )
    linked_targets = set(
        re.findall(r"\[[^\]]+\]\((\./polyglot/[^)\s#]+)\)", poly_h3)
    )
    linked_basenames = set(
        re.findall(
            r"\[[^\]]+\]\((?:\./)?polyglot/([^)\s#]+)(?:#[^)\s]*)?\)", poly_h3
        )
    )
    for fname, _, _, _ in POLYGLOT_SCRIPT_PATTERN_GUIDES:
      rel_link = f"./polyglot/{fname}"
      if rel_link not in linked_targets:
        errs.append(
            f"{ref14_rel} Section 4 must link to '{rel_link}'"
        )
      target_abs = os.path.normpath(
          os.path.join(base_dir, "skills", "makeflow", "references", "polyglot", fname)
      )
      if polyglot_guides is None and not os.path.isfile(target_abs):
        errs.append(
            f"{ref14_rel} Section 4 pointer target missing on disk: skills/makeflow/references/polyglot/{fname}"
        )
    for excluded_fname in EXCLUDED_NON_CLI_POLYGLOT_GUIDES:
      if excluded_fname in linked_basenames:
        excluded_link = f"./polyglot/{excluded_fname}"
        errs.append(
            f"{ref14_rel} Section 4 must not link excluded non-CLI guide '{excluded_link}'"
        )

  polyglot_dir = os.path.normpath(
      os.path.join(base_dir, "skills", "makeflow", "references", "polyglot")
  )
  if os.path.isdir(polyglot_dir):
    disk_guides = sorted(
        name for name in os.listdir(polyglot_dir) if name.endswith(".md")
    )
    unclassified = sorted(set(disk_guides) - qualifying_names - excluded_names)
    for extra in unclassified:
      errs.append(
          f"Unclassified polyglot guide on disk: skills/makeflow/references/polyglot/{extra}"
      )

  guides_map: dict[str, str] = {}
  if polyglot_guides is not None:
    guides_map = dict(polyglot_guides)
  else:
    for fname in sorted(qualifying_names | excluded_names):
      fpath = os.path.join(polyglot_dir, fname)
      if os.path.isfile(fpath):
        with open(fpath, "r", encoding="utf-8") as f:
          guides_map[fname] = f.read()

  for fname, heading, fence_lang, required_symbol in POLYGLOT_SCRIPT_PATTERN_GUIDES:
    guide_rel = f"skills/makeflow/references/polyglot/{fname}"
    if fname not in guides_map:
      errs.append(f"Missing {guide_rel}")
      continue
    sec = _extract_markdown_h2_section(guides_map[fname], heading)
    if not sec:
      errs.append(f"{guide_rel} missing required section '{heading}'")
      continue
    if "SCAR-ARCH-0005" not in sec:
      errs.append(
          f"{guide_rel} '{heading}' must reference 'SCAR-ARCH-0005'"
      )
    if "../14_design_patterns_and_architecture.md" not in sec:
      errs.append(
          f"{guide_rel} '{heading}' must link back to '../14_design_patterns_and_architecture.md'"
      )
    code_match = re.search(
        rf"```{re.escape(fence_lang)}\n(.*?)\n```", sec, re.DOTALL
    )
    if not code_match:
      errs.append(
          f"{guide_rel} '{heading}' missing ```{fence_lang} code block"
      )
    elif required_symbol not in code_match.group(1):
      errs.append(
          f"{guide_rel} '{heading}' code block missing '{required_symbol}'"
      )
    errs.extend(
        _check_prose_outside_fences_simple_english(
            f"{guide_rel} [{heading}]", sec, max_words=25
        )
    )

  for excluded_fname in EXCLUDED_NON_CLI_POLYGLOT_GUIDES:
    guide_rel = f"skills/makeflow/references/polyglot/{excluded_fname}"
    if excluded_fname in guides_map:
      if re.search(r"(?m)^##\s+Testable Script Pattern\b", guides_map[excluded_fname]):
        errs.append(
            f"Excluded non-CLI guide {guide_rel} must not define '## Testable Script Pattern'"
        )
    elif polyglot_guides is None:
      errs.append(f"Missing excluded non-CLI guide {guide_rel}")

  return errs
