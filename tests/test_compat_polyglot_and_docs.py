#!/usr/bin/env python3
"""Cross-agent compatibility contracts for polyglot guides, documentation standards, and canonical paths (GH-502)."""

import glob
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
  sys.path.insert(0, _REPO_ROOT)

from lib.scars.candidate import ScarCandidateValidator, split_into_sentences  # noqa: E402
from tests.cross_agent_helpers import (  # noqa: E402
    CROSS_AGENT_ADAPTER_FILES,
    EXCLUDED_NON_CLI_POLYGLOT_GUIDES,
    POLYGLOT_SCRIPT_PATTERN_GUIDES,
    REPO_ROOT,
    _POLYGLOT_CONTRACTION_RE,
    _check_prose_punctuation,
    _extract_markdown_h2_section,
    check_polyglot_python_basescript_ast_lint_note,
    check_ref14_section4_polyglot_pointers,
    check_scar_catalog_routing,
    repo_path,
)


POLYGLOT_DIRECTORY_STRUCTURE_REQUIREMENTS = {
    "bash_shell.md": ("lib/", "bin/", ".bats"),
    "c.md": ("include/", "src/", "tests/"),
    "cpp.md": ("include/", "src/", "tests/"),
    "csharp.md": ("src/", "tests/", "Tests.cs"),
    "dart_flutter.md": ("lib/src/", "bin/", "_test.dart"),
    "dlang.md": ("source/", "app.d", "unittest"),
    "dotnet.md": ("src/", "Program.cs", ".Tests"),
    "elixir.md": ("lib/", "test/", "_test.exs"),
    "gdscript_godot.md": ("scripts/", "scenes/", "test_"),
    "go.md": ("internal/", "cmd/", "_test.go"),
    "haxe.md": ("src/", "Main.hx", "Test.hx"),
    "java.md": ("src/main/java/", "src/test/java/"),
    "javascript.md": ("src/", "index.js", ".test.js"),
    "julia.md": ("src/", "test/runtests.jl"),
    "kotlin.md": ("src/main/kotlin/", "src/test/kotlin/"),
    "lua.md": ("lua/", "_spec.lua"),
    "nim.md": ("src/", "isMainModule", "tests/t_"),
    "odin.md": ("package", "main :: proc()", "_test.odin"),
    "perl.md": ("lib/", ".pm", "t/"),
    "php.md": ("src/", "PSR-4", "Test.php"),
    "postgresql.md": ("schema/", "migrations/", "tests/"),
    "powershell.md": ("Public/", "Private/", ".Tests.ps1"),
    "python.md": ("lib/", "scripts/", "tests/test_", "BaseScript"),
    "r.md": ("R/", "tests/testthat/"),
    "ruby.md": ("lib/", "spec/", "_spec.rb"),
    "rust.md": ("src/lib.rs", "src/main.rs", "#[cfg(test)]", "tests/"),
    "scala.md": ("src/main/scala/", "src/test/scala/"),
    "sql.md": ("migrations/", "models/", "tests/"),
    "sqlite.md": ("schema/", "migrations/", "tests/"),
    "swift.md": ("Sources/", "Tests/", "Tests.swift"),
    "typescript.md": ("src/", "index.ts", ".test.ts"),
}


POLYGLOT_STRUCTURE_MARKERS = (
    "Library and Domain Layer",
    "Executable Entrypoints and Controllers",
    "Test Suite Placement and Naming",
    "Structural Anti-Patterns to Flag at Target 15",
)


def _check_polyglot_directory_structure_guides(
    guide_files: dict[str, str],
) -> list[str]:
  """Validates Idiomatic Directory and Module Structure sections across all polyglot guides (GH-174, GH-494, GH-499)."""
  if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)
  from lib.scars.candidate import (
      count_words_in_sentence,
      mask_code_and_math_spans,
      split_into_sentences,
  )

  errs = []
  base_rel = "skills/makeflow/references/polyglot"
  section_heading = "## Idiomatic Directory and Module Structure"

  for fname, req_tokens in POLYGLOT_DIRECTORY_STRUCTURE_REQUIREMENTS.items():
    rel_path = f"{base_rel}/{fname}"
    if fname not in guide_files:
      errs.append(f"Missing {rel_path}")
      continue
    text = guide_files[fname]
    section = _extract_markdown_h2_section(text, section_heading)
    if not section.strip():
      errs.append(
          f"{rel_path} missing required H2 section '{section_heading}'"
      )
      continue

    for marker in POLYGLOT_STRUCTURE_MARKERS:
      if marker not in section:
        errs.append(
            f"{rel_path} section '{section_heading}' missing required structural marker '{marker}'"
        )

    for tok in req_tokens:
      if tok not in section:
        errs.append(
            f"{rel_path} section '{section_heading}' missing required path/structure token '{tok}'"
        )

    errs.extend(_check_prose_punctuation(rel_path, section))

    in_fence = False
    for idx, raw_line in enumerate(section.splitlines(), start=1):
      stripped = raw_line.strip()
      if stripped.startswith("```"):
        in_fence = not in_fence
        continue
      if in_fence or not stripped or stripped.startswith("#"):
        continue
      no_code = re.sub(r"`[^`]*`", "", stripped)
      match = _POLYGLOT_CONTRACTION_RE.search(no_code)
      if match:
        errs.append(
            f"{rel_path}:{idx} contains prohibited contraction '{match.group(0)}' in prose"
        )
      prose_body = re.sub(r"^-\s+(?:\*\*[^*]+\*\*:\s*)?", "", stripped)
      masked = mask_code_and_math_spans(prose_body)
      for sent in split_into_sentences(masked):
        wc = count_words_in_sentence(sent)
        if wc > 20:
          errs.append(
              f"{rel_path}:{idx} sentence exceeds 20-word limit ({wc} words): {sent}"
          )

  return errs


def validate_polyglot_directory_and_module_structure() -> list[str]:
  """Validates Idiomatic Directory and Module Structure sections across all polyglot guides (GH-174, GH-494, GH-499)."""
  errors = []
  base_rel = "skills/makeflow/references/polyglot"
  guide_files = {}
  for fname in POLYGLOT_DIRECTORY_STRUCTURE_REQUIREMENTS:
    fpath = repo_path(f"{base_rel}/{fname}")
    if os.path.isfile(fpath):
      with open(fpath, "r", encoding="utf-8") as f:
        guide_files[fname] = f.read()

  errors.extend(_check_polyglot_directory_structure_guides(guide_files))

  # In-memory negative falsification checks (SCAR-TEST-0011)
  sample_guides = {}
  for fname, req_tokens in POLYGLOT_DIRECTORY_STRUCTURE_REQUIREMENTS.items():
    tok_spans = " ".join(f"`{t}`" for t in req_tokens)
    sample_guides[fname] = (
        f"# {fname}\n\n"
        "## Idiomatic Directory and Module Structure\n\n"
        f"- **Library and Domain Layer**: Place modules in {tok_spans}.\n"
        "- **Executable Entrypoints and Controllers**: Keep entrypoints thin.\n"
        "- **Test Suite Placement and Naming**: Isolate tests cleanly.\n"
        "- **Structural Anti-Patterns to Flag at Target 15**: Flag mixed layers.\n"
    )

  baseline_errs = _check_polyglot_directory_structure_guides(sample_guides)
  if baseline_errs:
    errors.append(
        f"Negative falsification baseline failed for polyglot guides: {baseline_errs}"
    )

  # 1. Missing guide file
  bad_missing = dict(sample_guides)
  del bad_missing["python.md"]
  if not any(
      "Missing skills/makeflow/references/polyglot/python.md" in e
      for e in _check_polyglot_directory_structure_guides(bad_missing)
  ):
    errors.append(
        "Negative falsification failed: missing python.md was not rejected"
    )

  # 2. Missing H2 heading
  bad_no_heading = dict(sample_guides)
  bad_no_heading["go.md"] = "# Go Guide\n\n## Core Idioms\n\n- Use Go.\n"
  if not any(
      "missing required H2 section '## Idiomatic Directory and Module Structure'"
      in e
      for e in _check_polyglot_directory_structure_guides(bad_no_heading)
  ):
    errors.append(
        "Negative falsification failed: missing H2 section in go.md was not rejected"
    )

  # 3. Missing one of the 4 structural rule markers
  bad_no_marker = dict(sample_guides)
  bad_no_marker["rust.md"] = bad_no_marker["rust.md"].replace(
      "Structural Anti-Patterns to Flag at Target 15", "Other Notes"
  )
  if not any(
      "Structural Anti-Patterns to Flag at Target 15" in e
      for e in _check_polyglot_directory_structure_guides(bad_no_marker)
  ):
    errors.append(
        "Negative falsification failed: missing structural marker in rust.md was not rejected"
    )

  # 4. Prose semicolon or em-dash in section
  bad_semi = dict(sample_guides)
  bad_semi["cpp.md"] += "- Extra note; with semicolon.\n"
  if not any(
      "semicolon" in e
      for e in _check_polyglot_directory_structure_guides(bad_semi)
  ):
    errors.append(
        "Negative falsification failed: prose semicolon in cpp.md was not rejected"
    )
  bad_emdash = dict(sample_guides)
  bad_emdash["cpp.md"] += "- Extra note \u2014 with em-dash.\n"
  if not any(
      "em-dash" in e
      for e in _check_polyglot_directory_structure_guides(bad_emdash)
  ):
    errors.append(
        "Negative falsification failed: prose em-dash in cpp.md was not rejected"
    )

  # 5. Prose contraction in section
  bad_contraction = dict(sample_guides)
  bad_contraction["elixir.md"] += "- You don't mix domain and web layers.\n"
  if not any(
      "prohibited contraction" in e
      for e in _check_polyglot_directory_structure_guides(bad_contraction)
  ):
    errors.append(
        "Negative falsification failed: prose contraction in elixir.md was not rejected"
    )

  # 6. Prose sentence exceeding 20 words in section
  bad_long = dict(sample_guides)
  bad_long["ruby.md"] += (
      "- Place every single domain model class inside the primary library directory "
      "whenever you build a new application service component for production deployment today.\n"
  )
  if not any(
      "exceeds 20-word limit" in e
      for e in _check_polyglot_directory_structure_guides(bad_long)
  ):
    errors.append(
        "Negative falsification failed: sentence exceeding 20 words in ruby.md was not rejected"
    )

  return errors


TRACKED_CANONICAL_FILENAMES = (
    "hooks.json",
    "plugin.json",
    "mcp_config.json",
    "default_config.json",
    "pre_tool_guard.py",
    "workflow_gates.py",
    "tdd_guard.py",
    "emit_reflex.py",
    "ast_scrub.py",
    "workspace_mutex.py",
    "terminal_title.py",
    "session_start.py",
    "sync_synthetic_scars.py",
    "maintain_scars.py",
    "scar_maintenance.py",
    "scar_metadata.py",
    "shell_safety.py",
    "commit_msg.py",
    "base_script.py",
    "scars_db.py",
    "config.py",
    "env_preflight.py",
    "reflex.py",
    "safe_copy.py",
    "scar_candidate.py",
    "signal_trap.py",
    "static_check.py",
    "server.py",
)


_BARE_TRACKED_FILENAME_RE = re.compile(
    r"(?<![A-Za-z0-9_./-])("
    + "|".join(re.escape(name) for name in TRACKED_CANONICAL_FILENAMES)
    + r")\b"
)


_CANONICAL_PATH_MAP_REQUIRED_TOKENS = (
    "./hooks.json",
    "./plugin.json",
    "./mcp_config.json",
    "./default_config.json",
    "mcp/server.py",
    "scripts/pre_tool_guard.py",
    "scripts/workflow_gates.py",
    "lib/guards/shell_safety.py",
    "lib/config/__init__.py",
    "lib/gates/workflow_gates.py",
    "rules/AGENTS.md",
    "skills/makeflow/SKILL.md",
    "hooks/",
    "lib/guards/pre_tool_guard.py",
)


def check_canonical_repo_paths_and_qualified_refs(
    repo_files: dict[str, str],
) -> list[str]:
  """Validates canonical repo path map in rules/AGENTS.md and rejects bare filenames (GH-187)."""
  errs: list[str] = []

  agents_rel = "rules/AGENTS.md"
  if agents_rel not in repo_files:
    errs.append(f"Missing {agents_rel}")
  else:
    agents_text = repo_files[agents_rel]
    heading = "### 1.12 Canonical Plugin and Repository Path Map"
    if heading not in agents_text:
      errs.append(f"{agents_rel} missing '{heading}' section")
    else:
      sec_1_12 = re.split(
          r"\n#{2,3}\s+",
          agents_text.split(heading, 1)[1],
          maxsplit=1,
      )[0]
      for tok in _CANONICAL_PATH_MAP_REQUIRED_TOKENS:
        if tok not in sec_1_12:
          errs.append(
              f"{agents_rel} Section 1.12 missing canonical path '{tok}'"
          )
      for absent_path in ("hooks/",):
        matching_lines = [
            line for line in sec_1_12.splitlines() if absent_path in line
        ]
        if not any(
            re.search(
                r"(?i)\b(?:no|none|not exist|does not exist|do not exist)\b",
                line,
            )
            for line in matching_lines
        ):
          errs.append(
              f"{agents_rel} Section 1.12 must explicitly note that '{absent_path}' does not exist"
          )

      lib_guard_lines = [
          line
          for line in sec_1_12.splitlines()
          if "lib/guards/pre_tool_guard.py" in line
      ]
      if any(
          re.search(
              r"(?i)\b(?:no|none|not exist|does not exist|do not exist)\b",
              line,
          )
          for line in lib_guard_lines
      ):
        errs.append(
            f"{agents_rel} Section 1.12 must list 'lib/guards/pre_tool_guard.py' as an existing library module, not non-existent"
        )

  for rel_path, content in sorted(repo_files.items()):
    for line_no, line in enumerate(content.splitlines(), start=1):
      for match in _BARE_TRACKED_FILENAME_RE.finditer(line):
        errs.append(
            f"{rel_path}:{line_no}: bare/unqualified filename '{match.group(1)}' "
            "must use canonical repository path"
        )

  readme_rel = "README.md"
  if readme_rel in repo_files:
    readme_text = repo_files[readme_rel]
    if "(`hooks.json`)" in readme_text or "[`./hooks.json`](./hooks.json)" not in readme_text:
      errs.append(
          f"{readme_rel} must use qualified '[`./hooks.json`](./hooks.json)' instead of bare '(`hooks.json`)'"
      )

  return errs


def validate_canonical_repo_paths_and_qualified_refs() -> list[str]:
  """Validates canonical repo path map and qualified filename references across docs (GH-187)."""
  errors: list[str] = []

  static_doc_paths = [
      "skills/makeflow/SKILL.md",
      "rules/AGENTS.md",
      *CROSS_AGENT_ADAPTER_FILES,
      "README.md",
  ]
  dynamic_globs = [
      "skills/makeflow/references/*.md",
      "skills/makeflow/references/scars/*.md",
  ]

  repo_files: dict[str, str] = {}
  for rel in static_doc_paths:
    fpath = repo_path(rel)
    if not os.path.isfile(fpath):
      errors.append(f"Missing {rel}")
    else:
      with open(fpath, "r", encoding="utf-8") as f:
        repo_files[rel] = f.read()

  for pattern in dynamic_globs:
    matches = sorted(glob.glob(repo_path(pattern)))
    if not matches:
      errors.append(f"No markdown files matched '{pattern}'")
    for abs_path in matches:
      rel = os.path.relpath(abs_path, REPO_ROOT).replace(os.sep, "/")
      with open(abs_path, "r", encoding="utf-8") as f:
        repo_files[rel] = f.read()

  errors.extend(check_canonical_repo_paths_and_qualified_refs(repo_files))

  # Hermetic in-memory negative falsification checks (SCAR-TEST-0011)
  sample_files = {
      "rules/AGENTS.md": (
          "### 1.12 Canonical Plugin and Repository Path Map\n\n"
          "1. Root manifests: `./hooks.json`, `./plugin.json`, `./mcp_config.json`, and `./default_config.json`.\n"
          "2. MCP server: `./mcp/server.py`.\n"
          "3. CLI wrappers: `scripts/pre_tool_guard.py` and `scripts/workflow_gates.py`.\n"
          "4. Shared libraries: `lib/guards/pre_tool_guard.py`, `lib/gates/workflow_gates.py`, `lib/guards/shell_safety.py`, and `lib/config/__init__.py`.\n"
          "5. Rules and docs: `./rules/AGENTS.md` and `./skills/makeflow/SKILL.md`.\n"
          "6. Non-existent paths: No `hooks/` directory exists.\n"
      ),
      "skills/makeflow/SKILL.md": (
          "Run `<plugin_root>/scripts/workflow_gates.py intake` and `.claude-plugin/plugin.json`.\n"
      ),
      "skills/makeflow/references/01_intake_and_branching.md": (
          "Pass `--allow-blocked` to `scripts/workflow_gates.py intake`.\n"
          "Unit tests live in `tests/test_workflow_gates.py` and `mcp/server.py`.\n"
      ),
      "skills/makeflow/references/03_tdd_and_code_quality.md": (
          "The `scripts/pre_tool_guard.py` hook guards governance files.\n"
      ),
      "README.md": (
          "| Google Antigravity | Lifecycle hooks ([`./hooks.json`](./hooks.json)) | Install |\n"
      ),
  }

  baseline_errs = check_canonical_repo_paths_and_qualified_refs(sample_files)
  if baseline_errs:
    errors.append(
        f"Negative falsification baseline failed for GH-187: {baseline_errs}"
    )

  # 1) Missing Section 1.12 path map in rules/AGENTS.md
  bad_missing_map = dict(sample_files)
  bad_missing_map["rules/AGENTS.md"] = "# Rules without path map\n"
  if not any(
      "Canonical Plugin and Repository Path Map" in e
      for e in check_canonical_repo_paths_and_qualified_refs(bad_missing_map)
  ):
    errors.append(
        "Negative falsification failed: missing path map in rules/AGENTS.md was not rejected"
    )

  # 2) Missing non-existent hooks/ note in rules/AGENTS.md
  bad_no_absent_note = dict(sample_files)
  bad_no_absent_note["rules/AGENTS.md"] = sample_files["rules/AGENTS.md"].replace(
      "No `hooks/` directory exists.",
      "See `scripts/pre_tool_guard.py`.",
  )
  if not any(
      "hooks/" in e
      for e in check_canonical_repo_paths_and_qualified_refs(bad_no_absent_note)
  ):
    errors.append(
        "Negative falsification failed: omitted hooks/ non-existence note in rules/AGENTS.md was not rejected"
    )

  # 2b) Falsely marking lib/guards/pre_tool_guard.py as non-existent (GH-204)
  bad_lib_guard_absent = dict(sample_files)
  bad_lib_guard_absent["rules/AGENTS.md"] = sample_files[
      "rules/AGENTS.md"
  ].replace(
      "No `hooks/` directory exists.",
      "No `hooks/` directory or `lib/guards/pre_tool_guard.py` file exists.",
  )
  if not any(
      "lib/guards/pre_tool_guard.py" in e
      for e in check_canonical_repo_paths_and_qualified_refs(
          bad_lib_guard_absent
      )
  ):
    errors.append(
        "Negative falsification failed: false lib/guards/pre_tool_guard.py non-existence note in rules/AGENTS.md was not rejected"
    )

  # 2c) Omitting individual required tokens from Section 1.12 when heading exists
  for omitted_tok in ("./default_config.json", "lib/config/__init__.py", "lib/guards/pre_tool_guard.py"):
    bad_omitted_tok = dict(sample_files)
    bad_omitted_tok["rules/AGENTS.md"] = sample_files["rules/AGENTS.md"].replace(
        omitted_tok,
        "./other_placeholder.txt",
    )
    if not any(
        omitted_tok in e
        for e in check_canonical_repo_paths_and_qualified_refs(bad_omitted_tok)
    ):
      errors.append(
          f"Negative falsification failed: omitted Section 1.12 token '{omitted_tok}' was not rejected"
      )

  # 3) Injecting bare pre_tool_guard.py into a reference doc
  bad_bare_guard = dict(sample_files)
  bad_bare_guard["skills/makeflow/references/03_tdd_and_code_quality.md"] = (
      "The `pre_tool_guard.py` hook guards governance files.\n"
  )
  if not any(
      "03_tdd_and_code_quality.md" in e and "pre_tool_guard.py" in e
      for e in check_canonical_repo_paths_and_qualified_refs(bad_bare_guard)
  ):
    errors.append(
        "Negative falsification failed: bare pre_tool_guard.py in reference doc was not rejected"
    )

  # 4) Injecting bare workflow_gates.py into a reference doc
  bad_bare_gates = dict(sample_files)
  bad_bare_gates["skills/makeflow/references/01_intake_and_branching.md"] = (
      "Pass `--allow-blocked` to `workflow_gates.py intake`.\n"
  )
  if not any(
      "01_intake_and_branching.md" in e and "workflow_gates.py" in e
      for e in check_canonical_repo_paths_and_qualified_refs(bad_bare_gates)
  ):
    errors.append(
        "Negative falsification failed: bare workflow_gates.py in reference doc was not rejected"
    )

  # 4b) Injecting bare default_config.json into a reference manual
  bad_bare_default_cfg = dict(sample_files)
  bad_bare_default_cfg[
      "skills/makeflow/references/13_configuration_and_user_preferences.md"
  ] = "4. Canonical defaults in `default_config.json`.\n"
  if not any(
      "13_configuration_and_user_preferences.md" in e
      and "default_config.json" in e
      for e in check_canonical_repo_paths_and_qualified_refs(
          bad_bare_default_cfg
      )
  ):
    errors.append(
        "Negative falsification failed: bare default_config.json in reference manual was not rejected"
    )

  # 5) Bare hooks.json in README.md
  bad_readme = dict(sample_files)
  bad_readme["README.md"] = (
      "| Google Antigravity | Lifecycle hooks (`hooks.json`) | Install |\n"
  )
  if not any(
      "README.md" in e and "hooks.json" in e
      for e in check_canonical_repo_paths_and_qualified_refs(bad_readme)
  ):
    errors.append(
        "Negative falsification failed: bare hooks.json in README.md was not rejected"
    )

  return errors


POLYGLOT_DOCUMENTATION_STANDARDS_REQUIREMENTS = {
    "bash_shell.md": ("shdoc", "@description", "@arg", "shellcheck"),
    "c.md": ("Doxyfile", "Doxygen", "@param", "@return", "doxygen"),
    "cpp.md": ("Doxyfile", "Doxygen", "@param", "@return", "doxygen"),
    "csharp.md": (
        "GenerateDocumentationFile",
        "<summary>",
        "<param",
        "<returns>",
        "CS1591",
    ),
    "dart_flutter.md": (
        "dartdoc_options.yaml",
        "public_member_api_docs",
        "///",
        "dart doc",
    ),
    "dlang.md": ("Ddoc", "Params:", "Returns:", "dub build --build=docs"),
    "dotnet.md": (
        "GenerateDocumentationFile",
        "<summary>",
        "<param",
        "<returns>",
        "CS1591",
    ),
    "elixir.md": ("ex_doc", "@moduledoc", "@doc", "@spec", "mix docs"),
    "gdscript_godot.md": ("project.godot", "##", "--doctool"),
    "go.md": ("Godoc", "go doc", "pkgsite"),
    "haxe.md": ("-xml", "dox", "haxelib run dox"),
    "java.md": ("Javadoc", "javadoc:javadoc"),
    "javascript.md": ("jsdoc.json", "JSDoc", "npx jsdoc"),
    "julia.md": ("Documenter.jl", "docs/make.jl"),
    "kotlin.md": ("KDoc", "dokkaHtml"),
    "lua.md": ("LDoc", "ldoc"),
    "nim.md": ("##", "runnableExamples", "nim doc"),
    "odin.md": ("ols.json", "//", "odin doc"),
    "perl.md": ("=head1", "=cut", "podchecker", "pod2html"),
    "php.md": ("phpdoc", "/** @param", "phpstan"),
    "postgresql.md": (
        "COMMENT ON TABLE",
        "COMMENT ON COLUMN",
        "COMMENT ON FUNCTION",
        "sqlfluff lint --dialect postgres",
        "squawk",
    ),
    "powershell.md": (".SYNOPSIS", ".PARAMETER", ".EXAMPLE", "platyPS"),
    "python.md": ("docs/conf.py", "mkdocs.yml", "PEP 257", "sphinx-build"),
    "r.md": ("roxygen2", "pkgdown"),
    "ruby.md": (".yardopts", "YARD", "@param", "yard doc"),
    "rust.md": ("rustdoc", "///", "//!", "RUSTDOCFLAGS", "cargo doc"),
    "scala.md": ("Scaladoc", "sbt doc"),
    "sql.md": (
        "dbt_project.yml",
        "COMMENT ON TABLE",
        "COMMENT ON COLUMN",
        "dbt docs generate",
    ),
    "sqlite.md": (
        ".sqlfluff",
        "sqlite_schema",
        "sqlfluff lint --dialect sqlite",
        "STRICT",
    ),
    "swift.md": ("swift-docc-plugin", "DocC", "///", "generate-documentation"),
    "typescript.md": ("typedoc.json", "TSDoc", "npx typedoc"),
}


POLYGLOT_DOCUMENTATION_MARKERS = (
    "Project Convention Detection",
    "Idiomatic Doc Comment Standard",
    "Documentation Tree Assembly Command",
    "Documentation Anti-Patterns to Flag at Target 40",
)


def _check_polyglot_documentation_standards_guides(
    guide_files: dict[str, str],
) -> list[str]:
  """Validates Code Documentation Standards and Tree Assembly sections across all polyglot guides (GH-44, GH-494, GH-499)."""
  if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)
  from lib.scars.candidate import (
      count_words_in_sentence,
      mask_code_and_math_spans,
      split_into_sentences,
  )

  errs: list[str] = []
  base_rel = "skills/makeflow/references/polyglot"
  section_heading = "## Code Documentation Standards and Tree Assembly"

  for fname, req_tokens in POLYGLOT_DOCUMENTATION_STANDARDS_REQUIREMENTS.items():
    rel_path = f"{base_rel}/{fname}"
    if fname not in guide_files:
      errs.append(f"Missing {rel_path}")
      continue
    text = guide_files[fname]
    section = _extract_markdown_h2_section(text, section_heading)
    if not section.strip():
      errs.append(
          f"{rel_path} missing required H2 section '{section_heading}'"
      )
      continue

    for marker in POLYGLOT_DOCUMENTATION_MARKERS:
      if marker not in section:
        errs.append(
            f"{rel_path} section '{section_heading}' missing required documentation marker '{marker}'"
        )

    for tok in req_tokens:
      if tok not in section:
        errs.append(
            f"{rel_path} section '{section_heading}' missing required documentation token '{tok}'"
        )

    errs.extend(_check_prose_punctuation(rel_path, section))

    in_fence = False
    for idx, raw_line in enumerate(section.splitlines(), start=1):
      stripped = raw_line.strip()
      if stripped.startswith("```"):
        in_fence = not in_fence
        continue
      if in_fence or not stripped or stripped.startswith("#"):
        continue
      no_code = re.sub(r"`[^`]*`", "", stripped)
      match = _POLYGLOT_CONTRACTION_RE.search(no_code)
      if match:
        errs.append(
            f"{rel_path}:{idx} contains prohibited contraction '{match.group(0)}' in prose"
        )
      prose_body = re.sub(r"^-\s+(?:\*\*[^*]+\*\*:\s*)?", "", stripped)
      masked = mask_code_and_math_spans(prose_body)
      for sent in split_into_sentences(masked):
        wc = count_words_in_sentence(sent)
        if wc > 20:
          errs.append(
              f"{rel_path}:{idx} sentence exceeds 20-word limit ({wc} words): {sent}"
          )

  return errs


def validate_polyglot_documentation_standards() -> list[str]:
  """Validates Code Documentation Standards and Tree Assembly sections across all polyglot guides (GH-44, GH-494, GH-499)."""
  errors: list[str] = []
  base_rel = "skills/makeflow/references/polyglot"
  guide_files: dict[str, str] = {}
  for fname in POLYGLOT_DOCUMENTATION_STANDARDS_REQUIREMENTS:
    fpath = repo_path(f"{base_rel}/{fname}")
    if os.path.isfile(fpath):
      with open(fpath, "r", encoding="utf-8") as f:
        guide_files[fname] = f.read()

  errors.extend(_check_polyglot_documentation_standards_guides(guide_files))

  # In-memory negative falsification checks (SCAR-TEST-0011)
  sample_guides: dict[str, str] = {}
  for fname, req_tokens in POLYGLOT_DOCUMENTATION_STANDARDS_REQUIREMENTS.items():
    tok_spans = " ".join(f"`{t}`" for t in req_tokens)
    sample_guides[fname] = (
        f"# {fname}\n\n"
        "## Code Documentation Standards and Tree Assembly\n\n"
        f"- **Project Convention Detection**: Inspect {tok_spans} before writing code.\n"
        "- **Idiomatic Doc Comment Standard**: Write clear doc comments on public symbols.\n"
        "- **Documentation Tree Assembly Command**: Build the documentation tree cleanly.\n"
        "- **Documentation Anti-Patterns to Flag at Target 40**: Flag missing parameter tags.\n"
    )

  baseline_errs = _check_polyglot_documentation_standards_guides(sample_guides)
  if baseline_errs:
    errors.append(
        f"Negative falsification baseline failed for polyglot doc guides: {baseline_errs}"
    )

  # 1. Missing H2 heading
  bad_no_heading = dict(sample_guides)
  bad_no_heading["python.md"] = "# Python Guide\n\n## Core Idioms\n\n- Use Python.\n"
  if not any(
      "missing required H2 section '## Code Documentation Standards and Tree Assembly'"
      in e
      for e in _check_polyglot_documentation_standards_guides(bad_no_heading)
  ):
    errors.append(
        "Negative falsification failed: missing doc H2 section in python.md was not rejected"
    )

  # 2. Missing marker
  bad_no_marker = dict(sample_guides)
  bad_no_marker["rust.md"] = bad_no_marker["rust.md"].replace(
      "Documentation Anti-Patterns to Flag at Target 40", "Other Notes"
  )
  if not any(
      "Documentation Anti-Patterns to Flag at Target 40" in e
      for e in _check_polyglot_documentation_standards_guides(bad_no_marker)
  ):
    errors.append(
        "Negative falsification failed: missing documentation marker in rust.md was not rejected"
    )

  # 3. Missing language token
  bad_no_tok = dict(sample_guides)
  bad_no_tok["cpp.md"] = bad_no_tok["cpp.md"].replace("Doxyfile", "OtherFile")
  if not any(
      "Doxyfile" in e
      for e in _check_polyglot_documentation_standards_guides(bad_no_tok)
  ):
    errors.append(
        "Negative falsification failed: missing Doxyfile token in cpp.md was not rejected"
    )

  return errors


SCAR_PROC_159_TARGET_FILES = (
    "skills/makeflow/references/scars/process.md",
    "skills/makeflow/references/scars/tooling_and_hci.md",
    "skills/makeflow/references/09_synthetic_scars_catalog.md",
    "skills/makeflow/references/03_tdd_and_code_quality.md",
    "skills/makeflow/references/04_six_pillars_adversarial_review.md",
    "agents/adversarial-critic.md",
    "skills/makeflow/references/02_archaeology_and_planning.md",
    "skills/makeflow/references/11_polyglot_monorepos.md",
    "agents/archaeology-worker.md",
)


def check_scar_proc_159_documentation_standards(
    files_map: dict[str, str] | None = None,
) -> list[str]:
  """Validates SCAR-PROC-0159, SCAR-DOC-0016 progressive disclosure tree, and Six Pillars doc rules (GH-44)."""
  if files_map is None:
    files_map = {}
    for rel in SCAR_PROC_159_TARGET_FILES:
      fpath = repo_path(rel)
      if os.path.isfile(fpath):
        with open(fpath, "r", encoding="utf-8") as f:
          files_map[rel] = f.read()

  errs: list[str] = []
  for rel in SCAR_PROC_159_TARGET_FILES:
    if rel not in files_map:
      errs.append(f"Missing {rel}")
  if errs:
    return errs

  # 1. skills/makeflow/references/scars/process.md (SCAR-PROC-0159)
  proc_rel = "skills/makeflow/references/scars/process.md"
  proc_text = files_map[proc_rel]
  table_match = re.search(
      r"## Scars in this Category.*?(?=\n###|\Z)", proc_text, re.DOTALL
  )
  table_sec = table_match.group(0) if table_match else ""
  t158 = re.search(r"(?m)^\|\s*`SCAR-PROC-0158`\s*\|", table_sec)
  t159 = re.search(r"(?m)^\|\s*`SCAR-PROC-0159`\s*\|", table_sec)
  if (
      not t159
      or "Project-Adaptive Code Documentation Standards and Tree Verification"
      not in table_sec
  ):
    errs.append(
        f"{proc_rel} category table must list SCAR-PROC-0159 (Project-Adaptive Code Documentation Standards and Tree Verification)"
    )
  elif not (t158 and t158.start() < t159.start()):
    errs.append(
        f"{proc_rel} category table must place SCAR-PROC-0159 monotonically after SCAR-PROC-0158"
    )

  m158 = re.search(r"(?m)^###\s+SCAR-PROC-0158\b", proc_text)
  m159 = re.search(
      r"(?m)^###\s+SCAR-PROC-0159:\s+Project-Adaptive Code Documentation Standards and Tree Verification\b",
      proc_text,
  )
  if not (m158 and m159 and m158.start() < m159.start()):
    errs.append(
        f"{proc_rel} must define '### SCAR-PROC-0159: Project-Adaptive Code Documentation Standards and Tree Verification' monotonically after SCAR-PROC-0158"
    )
  else:
    sec159 = proc_text[m159.start() :].split("\n### SCAR-")[0]
    extracted: dict[str, str] = {}
    req_fields = ("Wound", "Trap", "Permanent Reflex", "Socratic Probe")
    for field in req_fields:
      fm = re.search(rf"\*\*{re.escape(field)}\*\*:[ \t]*([^\n\r]+)", sec159)
      val = fm.group(1).strip() if fm else ""
      extracted[field] = val
      if not val:
        errs.append(f"{proc_rel} SCAR-PROC-0159 missing non-empty '**{field}**:'")

    cb_match = re.search(r"\*\*Circuit Breaker\*\*:[ \t]*([^\n\r]+)", sec159)
    cb_val = cb_match.group(1).strip() if cb_match else ""

    for tok in (
        "skills/makeflow/references/polyglot/<lang>.md",
        "15_archaeology_receipt.md",
        "20_plan.md",
        "Target 15",
        "Target 40",
    ):
      if tok not in sec159:
        errs.append(f"{proc_rel} SCAR-PROC-0159 missing required token '{tok}'")

    if all(extracted[f] for f in req_fields):
      candidate = {
          "id": "SCAR-PROC-0159",
          "raw_wound": extracted["Wound"],
          "wound": extracted["Wound"],
          "raw_trap": extracted["Trap"],
          "trap": extracted["Trap"],
          "raw_circuit_breaker": cb_val,
          "circuit_breaker": cb_val,
          "raw_reflex": extracted["Permanent Reflex"],
          "reflex": extracted["Permanent Reflex"],
          "socratic_probe": extracted["Socratic Probe"],
      }
      errs.extend(ScarCandidateValidator().validate(candidate))
      probe_sents = split_into_sentences(extracted["Socratic Probe"])
      if not (1 <= len(probe_sents) <= 3):
        errs.append(
            f"{proc_rel} SCAR-PROC-0159 Socratic Probe must contain 1-3 '?' sentences, found {len(probe_sents)}"
        )
    errs.extend(_check_prose_punctuation(f"{proc_rel}#SCAR-PROC-0159", sec159))

  # 2. skills/makeflow/references/scars/tooling_and_hci.md (SCAR-DOC-0016)
  hci_rel = "skills/makeflow/references/scars/tooling_and_hci.md"
  hci_text = files_map[hci_rel]
  if "concentric documentation rings" in hci_text.lower() or "concentric rings" in hci_text.lower():
    errs.append(
        f"{hci_rel} must not contain legacy 'Concentric Documentation Rings' or 'concentric rings'"
    )
  hci_table_match = re.search(
      r"## Scars in this Category.*?(?=\n###|\Z)", hci_text, re.DOTALL
  )
  hci_table = hci_table_match.group(0) if hci_table_match else ""
  if (
      "SCAR-DOC-0016" not in hci_table
      or "Documentation Tree (Progressive Disclosure)" not in hci_table
  ):
    errs.append(
        f"{hci_rel} category table must list SCAR-DOC-0016 titled 'Documentation Tree (Progressive Disclosure)'"
    )
  mdoc16 = re.search(
      r"(?m)^###\s+SCAR-DOC-0016:\s+Documentation Tree \(Progressive Disclosure\)\s*$",
      hci_text,
  )
  if not mdoc16:
    errs.append(
        f"{hci_rel} must define '### SCAR-DOC-0016: Documentation Tree (Progressive Disclosure)'"
    )
  else:
    sec_doc16 = hci_text[mdoc16.start() :].split("\n### SCAR-")[0]
    doc16_fields: dict[str, str] = {}
    for field in ("Wound", "Trap", "Permanent Reflex", "Socratic Probe"):
      fm = re.search(rf"\*\*{re.escape(field)}\*\*:[ \t]*([^\n\r]+)", sec_doc16)
      val = fm.group(1).strip() if fm else ""
      doc16_fields[field] = val
      if not val:
        errs.append(f"{hci_rel} SCAR-DOC-0016 missing non-empty '**{field}**:'")
    if all(doc16_fields[f] for f in ("Wound", "Trap", "Permanent Reflex", "Socratic Probe")):
      doc16_candidate = {
          "id": "SCAR-DOC-0016",
          "raw_wound": doc16_fields["Wound"],
          "wound": doc16_fields["Wound"],
          "raw_trap": doc16_fields["Trap"],
          "trap": doc16_fields["Trap"],
          "raw_circuit_breaker": "",
          "circuit_breaker": "",
          "raw_reflex": doc16_fields["Permanent Reflex"],
          "reflex": doc16_fields["Permanent Reflex"],
          "socratic_probe": doc16_fields["Socratic Probe"],
      }
      errs.extend(ScarCandidateValidator().validate(doc16_candidate))
    errs.extend(_check_prose_punctuation(f"{hci_rel}#SCAR-DOC-0016", sec_doc16))

  # 3. skills/makeflow/references/09_synthetic_scars_catalog.md
  cat_rel = "skills/makeflow/references/09_synthetic_scars_catalog.md"
  cat_text = files_map[cat_rel]
  if "concentric documentation rings" in cat_text.lower() or "concentric rings" in cat_text.lower():
    errs.append(
        f"{cat_rel} must not contain legacy 'Concentric Documentation Rings'"
    )
  if not check_scar_catalog_routing(cat_text, "SCAR-PROC-0159", "process.md"):
    errs.append(
        f"{cat_rel} Master Routing Table must strictly route SCAR-PROC-0159 to scars/process.md"
    )
  c158 = re.search(r"(?m)^\|\s*`SCAR-PROC-0158`\s*\|", cat_text)
  c159 = re.search(r"(?m)^\|\s*`SCAR-PROC-0159`\s*\|", cat_text)
  if not (c158 and c159 and c158.start() < c159.start()):
    errs.append(
        f"{cat_rel} must place SCAR-PROC-0159 monotonically after SCAR-PROC-0158"
    )
  if (
      not check_scar_catalog_routing(cat_text, "SCAR-DOC-0016", "tooling_and_hci.md")
      or "Documentation Tree (Progressive Disclosure)" not in cat_text
  ):
    errs.append(
        f"{cat_rel} must route SCAR-DOC-0016 titled 'Documentation Tree (Progressive Disclosure)' to scars/tooling_and_hci.md"
    )

  # 4. skills/makeflow/references/03_tdd_and_code_quality.md
  r03_rel = "skills/makeflow/references/03_tdd_and_code_quality.md"
  r03_text = files_map[r03_rel]
  if "concentric documentation rings" in r03_text.lower() or "concentric rings" in r03_text.lower():
    errs.append(
        f"{r03_rel} must not contain legacy 'Concentric Documentation Rings'"
    )
  if "## 4. Documentation Tree (Progressive Disclosure) (`SCAR-DOC-0016`)" not in r03_text:
    errs.append(
        f"{r03_rel} must contain '## 4. Documentation Tree (Progressive Disclosure) (`SCAR-DOC-0016`)'"
    )

  # 5. Six Pillars Manual & Critic Agent (Pillars 1, 5, 6)
  from lib.scars.candidate import (
      count_words_in_sentence,
      mask_code_and_math_spans,
  )

  for t40_rel in (
      "skills/makeflow/references/04_six_pillars_adversarial_review.md",
      "agents/adversarial-critic.md",
  ):
    t40_text = files_map[t40_rel]
    p1_match = re.search(
        r"(?m)^###\s+1\.\s+Intent\b.*?(?=^###\s+2\b|\Z)",
        t40_text,
        re.DOTALL,
    )
    p1_sec = p1_match.group(0) if p1_match else ""
    for req_p1 in (
        "SCAR-PROC-0159",
        "SCAR-DOC-0016",
        "Documentation Tree (Progressive Disclosure)",
    ):
      if req_p1 not in p1_sec:
        errs.append(f"{t40_rel} Pillar 1 must reference '{req_p1}'")

    p5_match = re.search(
        r"(?m)^###\s+5\.\s+Reviewer Defense\b.*?(?=^###\s+6\b|\Z)",
        t40_text,
        re.DOTALL,
    )
    p5_sec = p5_match.group(0) if p5_match else ""
    p5_lower = p5_sec.lower()
    for req_p5 in ("parameter", "return", "exception", "example", "simple english"):
      if req_p5 not in p5_lower:
        errs.append(
            f"{t40_rel} Pillar 5 must check documentation accuracy and Simple English token '{req_p5}'"
        )

    p6_match = re.search(
        r"(?m)^###\s+6\.\s+Immune Defenses & Crash Antibodies\b.*?(?=^---|\n##\s+|\n4\.\s+End your report|\Z)",
        t40_text,
        re.DOTALL,
    )
    p6_sec = p6_match.group(0) if p6_match else ""
    p6_lower = p6_sec.lower()
    if "SCAR-PROC-0159" not in p6_sec:
      errs.append(f"{t40_rel} Pillar 6 must reference 'SCAR-PROC-0159'")
    if "documentation tree" not in p6_lower or "doc comment" not in p6_lower:
      errs.append(
          f"{t40_rel} Pillar 6 must check doc comment formatting and documentation tree buildability"
      )
    if "warning" not in p6_lower or "broken link" not in p6_lower:
      errs.append(
          f"{t40_rel} Pillar 6 must check for clean builds without warnings or broken links"
      )

    for pillar_label, pillar_sec in (
        ("Pillar 1", p1_sec),
        ("Pillar 5", p5_sec),
        ("Pillar 6", p6_sec),
    ):
      errs.extend(
          _check_prose_punctuation(f"{t40_rel}#{pillar_label}", pillar_sec)
      )
      in_fence = False
      for idx, raw_line in enumerate(pillar_sec.splitlines(), start=1):
        stripped = raw_line.strip()
        if stripped.startswith("```"):
          in_fence = not in_fence
          continue
        if in_fence or not stripped or stripped.startswith("#"):
          continue
        no_code = re.sub(r"`[^`]*`", "", stripped)
        cmatch = _POLYGLOT_CONTRACTION_RE.search(no_code)
        if cmatch:
          errs.append(
              f"{t40_rel} {pillar_label}:{idx} contains prohibited contraction '{cmatch.group(0)}' in prose"
          )
        prose_body = re.sub(
            r"^(?:-\s+|\d+\.\s+)(?:\*\*[^*]+\*\*:\s*)?", "", stripped
        )
        masked = mask_code_and_math_spans(prose_body)
        for sent in split_into_sentences(masked):
          wc = count_words_in_sentence(sent)
          if wc > 25:
            errs.append(
                f"{t40_rel} {pillar_label}:{idx} sentence exceeds 25-word descriptive limit ({wc} words): {sent}"
            )

  # 6. Target 15 & Target 20 Archaeology and Planning Manuals
  for arch_rel in (
      "skills/makeflow/references/02_archaeology_and_planning.md",
      "skills/makeflow/references/11_polyglot_monorepos.md",
      "agents/archaeology-worker.md",
  ):
    arch_text = files_map[arch_rel]
    if "SCAR-PROC-0159" not in arch_text:
      errs.append(f"{arch_rel} must reference 'SCAR-PROC-0159'")
    if "skills/makeflow/references/polyglot/<lang>.md" not in arch_text:
      errs.append(
          f"{arch_rel} must reference 'skills/makeflow/references/polyglot/<lang>.md'"
      )
    if "documentation" not in arch_text.lower():
      errs.append(
          f"{arch_rel} must mandate discovering project documentation standards"
      )
    for idx, raw_line in enumerate(arch_text.splitlines(), start=1):
      if "SCAR-PROC-0159" not in raw_line:
        continue
      stripped = raw_line.strip()
      errs.extend(_check_prose_punctuation(f"{arch_rel}:{idx}", stripped))
      prose_body = re.sub(
          r"^(?:-\s+|\d+\.\s+)(?:\*\*[^*]+\*\*:\s*|[A-Za-z0-9_ ()`-]+:\s*)?",
          "",
          stripped,
      )
      masked = mask_code_and_math_spans(prose_body)
      for sent in split_into_sentences(masked):
        wc = count_words_in_sentence(sent)
        if wc > 25:
          errs.append(
              f"{arch_rel}:{idx} sentence exceeds 25-word descriptive limit ({wc} words): {sent}"
          )

  r02_rel = "skills/makeflow/references/02_archaeology_and_planning.md"
  r02_text = files_map[r02_rel]
  r02_sec1 = _extract_markdown_h2_section(r02_text, "## 1. Target 15")
  r02_sec2 = _extract_markdown_h2_section(r02_text, "## 2. Target 20")
  if "SCAR-PROC-0159" not in r02_sec1:
    errs.append(f"{r02_rel} Section 1 (Target 15) must reference SCAR-PROC-0159")
  if "SCAR-PROC-0159" not in r02_sec2:
    errs.append(f"{r02_rel} Section 2 (Target 20) must reference SCAR-PROC-0159")

  return errs


class TestScarProc159DocumentationStandards(unittest.TestCase):
  """Hermetic unit and negative mutation falsification tests for GH-44 (SCAR-PROC-0159, SCAR-DOC-0016)."""

  def test_live_repository_polyglot_documentation_standards(self):
    """Verifies all polyglot guides satisfy Code Documentation Standards and Tree Assembly rules."""
    self.assertEqual(validate_polyglot_documentation_standards(), [])

  def test_live_repository_scar_proc_159_and_doc_16(self):
    """Verifies SCAR-PROC-0159, SCAR-DOC-0016, Six Pillars 1/5/6, and Target 15/20 documentation rules."""
    self.assertEqual(check_scar_proc_159_documentation_standards(), [])

  def test_negative_falsification_polyglot_guides_in_tempdir(self):
    """Verifies mutations to polyglot documentation sections in a temporary directory fail validation."""
    with tempfile.TemporaryDirectory() as tmpdir:
      guide_files: dict[str, str] = {}
      for fname, req_tokens in POLYGLOT_DOCUMENTATION_STANDARDS_REQUIREMENTS.items():
        tok_spans = " ".join(f"`{t}`" for t in req_tokens)
        content = (
            f"# {fname}\n\n"
            "## Code Documentation Standards and Tree Assembly\n\n"
            f"- **Project Convention Detection**: Inspect {tok_spans} before writing code.\n"
            "- **Idiomatic Doc Comment Standard**: Write clear doc comments on public symbols.\n"
            "- **Documentation Tree Assembly Command**: Build the documentation tree cleanly.\n"
            "- **Documentation Anti-Patterns to Flag at Target 40**: Flag missing parameter tags.\n"
        )
        fpath = os.path.join(tmpdir, fname)
        with open(fpath, "w", encoding="utf-8") as f:
          f.write(content)
        with open(fpath, "r", encoding="utf-8") as f:
          guide_files[fname] = f.read()

      self.assertEqual(
          _check_polyglot_documentation_standards_guides(guide_files), []
      )

      # 1. Removing ## Code Documentation Standards and Tree Assembly fails validation
      mut_no_section = dict(guide_files)
      mut_no_section["python.md"] = "# Python Guide\n\n## 1. Detection Markers\n"
      errs_no_section = _check_polyglot_documentation_standards_guides(
          mut_no_section
      )
      self.assertTrue(
          any(
              "missing required H2 section '## Code Documentation Standards and Tree Assembly'"
              in e
              for e in errs_no_section
          ),
          f"Expected missing H2 section error, got: {errs_no_section}",
      )

      # 2. Removing any of the 4 POLYGLOT_DOCUMENTATION_MARKERS or language tokens fails validation
      for marker in POLYGLOT_DOCUMENTATION_MARKERS:
        mut_no_marker = dict(guide_files)
        mut_no_marker["rust.md"] = mut_no_marker["rust.md"].replace(
            marker, "Omitted Marker"
        )
        errs_marker = _check_polyglot_documentation_standards_guides(
            mut_no_marker
        )
        self.assertTrue(
            any(marker in e for e in errs_marker),
            f"Expected missing marker '{marker}' error, got: {errs_marker}",
        )

      mut_no_token = dict(guide_files)
      mut_no_token["typescript.md"] = mut_no_token[
          "typescript.md"
      ].replace("typedoc.json", "omitted_config.json")
      errs_token = _check_polyglot_documentation_standards_guides(mut_no_token)
      self.assertTrue(
          any("typedoc.json" in e for e in errs_token),
          f"Expected missing token 'typedoc.json' error, got: {errs_token}",
      )

      # 3. Injecting >20-word sentence, contraction, semicolon, or em-dash fails validation
      mut_long = dict(guide_files)
      mut_long["go.md"] += (
          "- Document every single exported package symbol with a complete sentence "
          "whenever you build a new microservice handler for production deployment today.\n"
      )
      self.assertTrue(
          any(
              "exceeds 20-word limit" in e
              for e in _check_polyglot_documentation_standards_guides(mut_long)
          )
      )

      mut_contraction = dict(guide_files)
      mut_contraction["elixir.md"] += "- You don't skip module documentation.\n"
      self.assertTrue(
          any(
              "prohibited contraction" in e
              for e in _check_polyglot_documentation_standards_guides(
                  mut_contraction
              )
          )
      )

      mut_semi = dict(guide_files)
      mut_semi["cpp.md"] += "- Document headers; build Doxygen.\n"
      self.assertTrue(
          any(
              "semicolon" in e
              for e in _check_polyglot_documentation_standards_guides(mut_semi)
          )
      )

      mut_emdash = dict(guide_files)
      mut_emdash["cpp.md"] += "- Document headers \u2014 build Doxygen.\n"
      self.assertTrue(
          any(
              "em-dash" in e
              for e in _check_polyglot_documentation_standards_guides(mut_emdash)
          )
      )

  def test_negative_falsification_scar_proc_159_and_doc_16_in_tempdir(self):
    """Verifies mutations to SCAR-PROC-0159, SCAR-DOC-0016, and Six Pillars files fail validation."""
    with tempfile.TemporaryDirectory() as tmpdir:
      base_files: dict[str, str] = {}
      for rel in SCAR_PROC_159_TARGET_FILES:
        src_path = repo_path(rel)
        dst_path = os.path.join(tmpdir, rel)
        os.makedirs(os.path.dirname(dst_path), exist_ok=True)
        with open(src_path, "r", encoding="utf-8") as f:
          text = f.read()
        with open(dst_path, "w", encoding="utf-8") as f:
          f.write(text)
        base_files[rel] = text

      # Verify live baseline passes once implemented
      self.assertEqual(
          check_scar_proc_159_documentation_standards(base_files), []
      )

      # 4. Reintroducing "Concentric Documentation Rings" or removing "Documentation Tree (Progressive Disclosure)"
      for rel_doc16 in (
          "skills/makeflow/references/scars/tooling_and_hci.md",
          "skills/makeflow/references/09_synthetic_scars_catalog.md",
          "skills/makeflow/references/03_tdd_and_code_quality.md",
      ):
        mut_concentric = dict(base_files)
        mut_concentric[rel_doc16] += "\nConcentric Documentation Rings\n"
        errs_conc = check_scar_proc_159_documentation_standards(mut_concentric)
        self.assertTrue(
            any(rel_doc16 in e and "Concentric" in e for e in errs_conc),
            f"Expected Concentric rejection in {rel_doc16}, got: {errs_conc}",
        )

        mut_no_tree = dict(base_files)
        mut_no_tree[rel_doc16] = mut_no_tree[rel_doc16].replace(
            "Documentation Tree (Progressive Disclosure)",
            "Flat Documentation Manual",
        )
        errs_tree = check_scar_proc_159_documentation_standards(mut_no_tree)
        self.assertTrue(
            any(rel_doc16 in e for e in errs_tree),
            f"Expected missing Documentation Tree rejection in {rel_doc16}, got: {errs_tree}",
        )

      # 5. Removing SCAR-PROC-0159 from process.md, 09_synthetic_scars_catalog.md, 04_six_pillars, or 02_archaeology
      for rel_159 in (
          "skills/makeflow/references/scars/process.md",
          "skills/makeflow/references/09_synthetic_scars_catalog.md",
          "skills/makeflow/references/04_six_pillars_adversarial_review.md",
          "skills/makeflow/references/02_archaeology_and_planning.md",
      ):
        mut_no_159 = dict(base_files)
        mut_no_159[rel_159] = mut_no_159[rel_159].replace(
            "SCAR-PROC-0159", "SCAR-PROC-000"
        )
        errs_159 = check_scar_proc_159_documentation_standards(mut_no_159)
        self.assertTrue(
            any(rel_159 in e and "SCAR-PROC-0159" in e for e in errs_159),
            f"Expected missing SCAR-PROC-0159 error for {rel_159}, got: {errs_159}",
        )

      # 6. Removing ONLY "documentation tree" (keeping "doc comment") or ONLY "broken link" (keeping "warning") in Pillar 6
      r04_rel = "skills/makeflow/references/04_six_pillars_adversarial_review.md"
      mut_no_doc_tree_p6 = dict(base_files)
      p6_start = mut_no_doc_tree_p6[r04_rel].index("### 6. Immune Defenses")
      mut_no_doc_tree_p6[r04_rel] = (
          mut_no_doc_tree_p6[r04_rel][:p6_start]
          + re.sub(
              r"(?i)documentation tree",
              "reference manual",
              mut_no_doc_tree_p6[r04_rel][p6_start:],
          )
      )
      errs_no_p6_tree = check_scar_proc_159_documentation_standards(
          mut_no_doc_tree_p6
      )
      self.assertTrue(
          any("Pillar 6" in e and r04_rel in e for e in errs_no_p6_tree),
          f"Expected Pillar 6 error when 'documentation tree' removed, got: {errs_no_p6_tree}",
      )

      mut_no_broken_link_p6 = dict(base_files)
      mut_no_broken_link_p6[r04_rel] = (
          mut_no_broken_link_p6[r04_rel][:p6_start]
          + re.sub(
              r"(?i)broken links?",
              "bad refs",
              mut_no_broken_link_p6[r04_rel][p6_start:],
          )
      )
      errs_no_p6_link = check_scar_proc_159_documentation_standards(
          mut_no_broken_link_p6
      )
      self.assertTrue(
          any("Pillar 6" in e and r04_rel in e for e in errs_no_p6_link),
          f"Expected Pillar 6 error when 'broken link' removed, got: {errs_no_p6_link}",
      )

      # 7. Injecting a >25-word descriptive sentence into Pillar 1/5/6 of 04_six_pillars or adversarial-critic.md
      for target_p_rel in (
          "skills/makeflow/references/04_six_pillars_adversarial_review.md",
          "agents/adversarial-critic.md",
      ):
        mut_long_pillar = dict(base_files)
        mut_long_pillar[target_p_rel] = mut_long_pillar[target_p_rel].replace(
            "### 1. Intent\n",
            "### 1. Intent\n"
            "- Does this overly verbose and meandering review question contain far more than twenty five descriptive words in a single sentence to test the Simple English word ceiling accurately?\n",
        )
        errs_long_pillar = check_scar_proc_159_documentation_standards(
            mut_long_pillar
        )
        self.assertTrue(
            any(
                target_p_rel in e and "exceeds 25-word descriptive limit" in e
                for e in errs_long_pillar
            ),
            f"Expected >25-word sentence rejection in {target_p_rel}, got: {errs_long_pillar}",
        )


class TestPolyglotAndDocsContracts(unittest.TestCase):
  """Unittest wrappers for polyglot guide structure, canonical paths, and Reference 14 pointers."""

  def test_polyglot_directory_and_module_structure(self) -> None:
    """Verifies polyglot directory and module structure sections across all guides (GH-174)."""
    errors = validate_polyglot_directory_and_module_structure()
    self.assertEqual(errors, [], "\n".join(errors))

  def test_canonical_repo_paths_and_qualified_refs(self) -> None:
    """Verifies canonical repository path map and qualified filename references (GH-187)."""
    errors = validate_canonical_repo_paths_and_qualified_refs()
    self.assertEqual(errors, [], "\n".join(errors))

  def test_polyglot_python_basescript_ast_lint_note_and_ref14_pointers(self):
    """Verifies relocated polyglot BaseScript/Runner examples, Reference 14 pointers, exclusions, Simple English, and negative falsifications (GH-245, GH-447, GH-579)."""
    py_guide_path = repo_path("skills/makeflow/references/polyglot/python.md")
    with open(py_guide_path, "r", encoding="utf-8") as f:
      py_guide_text = f.read()
    self.assertEqual(check_polyglot_python_basescript_ast_lint_note(py_guide_text), [])

    for missing_tok in (
        "SCAR-AST-0001",
        "make -f .workflow/state/Makefile ast-lint",
        "scripts/ast_scrub.py",
    ):
      mut = py_guide_text.replace(missing_tok, "REMOVED")
      self.assertTrue(
          check_polyglot_python_basescript_ast_lint_note(mut),
          f"Expected error when '{missing_tok}' is removed from polyglot/python.md",
      )

    # Contraction, semicolon, em-dash, and >25 word sentence in python.md must fail
    anchor = "## Testable Script Pattern (BaseScript)\n"
    for bad_note in (
        "Don't inspect `ast_scrub.py` when running `make -f .workflow/state/Makefile ast-lint` for `SCAR-AST-0001`.\n",
        "Check `SCAR-AST-0001`; run `make -f .workflow/state/Makefile ast-lint` without reading `ast_scrub.py`.\n",
        "Check `SCAR-AST-0001` \u2014 run `make -f .workflow/state/Makefile ast-lint` without reading `ast_scrub.py`.\n",
        (
            "This intentionally verbose sentence uses way too many words when explaining how "
            "workers should execute the ast-lint target directly without inspecting ast_scrub.py "
            "or violating Simple English word ceilings for SCAR-AST-0001 compliance today.\n"
        ),
    ):
      mut_bad = py_guide_text.replace(anchor, anchor + bad_note, 1)
      self.assertTrue(
          check_polyglot_python_basescript_ast_lint_note(mut_bad),
          f"Expected Simple English rejection for: {bad_note!r}",
      )

    # Verify live Reference 14 Section 4 pointers and all 27 qualifying plus 4 excluded polyglot guides
    self.assertEqual(len(POLYGLOT_SCRIPT_PATTERN_GUIDES), 27)
    self.assertEqual(
        EXCLUDED_NON_CLI_POLYGLOT_GUIDES,
        ("gdscript_godot.md", "postgresql.md", "sql.md", "sqlite.md"),
    )
    ref14_path = repo_path("skills/makeflow/references/14_design_patterns_and_architecture.md")
    with open(ref14_path, "r", encoding="utf-8") as f:
      ref14_text = f.read()
    guides_map = {}
    for fname, _, _, _ in POLYGLOT_SCRIPT_PATTERN_GUIDES:
      with open(
          repo_path(f"skills/makeflow/references/polyglot/{fname}"),
          "r",
          encoding="utf-8",
      ) as f:
        guides_map[fname] = f.read()
    for excluded_fname in EXCLUDED_NON_CLI_POLYGLOT_GUIDES:
      with open(
          repo_path(f"skills/makeflow/references/polyglot/{excluded_fname}"),
          "r",
          encoding="utf-8",
      ) as f:
        guides_map[excluded_fname] = f.read()

    self.assertEqual(
        check_ref14_section4_polyglot_pointers(ref14_text, guides_map), []
    )
    self.assertEqual(check_ref14_section4_polyglot_pointers(ref14_text), [])

    # Positive preservation: ordinary prose immediately following the untagged ASCII lifecycle diagram must pass
    mut_diagram_prose = ref14_text.replace(
        "### Polyglot Implementations\n",
        "Each lifecycle stage runs in deterministic order.\n\n### Polyglot Implementations\n",
        1,
    )
    self.assertEqual(
        check_ref14_section4_polyglot_pointers(mut_diagram_prose, guides_map), []
    )

    ref14_rel = "skills/makeflow/references/14_design_patterns_and_architecture.md"
    # Negative falsification: any inline language or untagged code block in Section 4 Polyglot Implementations must fail with exact errors (no spurious tag matches)
    for fence_open, fence_close, expected_tag in (
        ("```python", "```", "python"),
        ("```js", "```", "js"),
        ("```py", "```", "py"),
        ("```elixir", "```", "elixir"),
        ("```c++", "```", "c++"),
        ("```c#", "```", "c#"),
        ("````python", "````", "python"),
        ("~~~ts", "~~~", "ts"),
        ("~~~~c#", "~~~~", "c#"),
        ("```", "```", None),
        ("````", "````", None),
        ("~~~", "~~~", None),
        ("~~~~", "~~~~", None),
    ):
      mut_inline = ref14_text.replace(
          "### Polyglot Implementations\n",
          f"### Polyglot Implementations\n\n{fence_open}\ninline_leak()\n{fence_close}\n",
          1,
      )
      expected_errors = []
      if expected_tag is not None:
        expected_errors.append(
            f"{ref14_rel} Section 4 must not embed inline language code block '{expected_tag}'"
        )
      expected_errors.append(
          f"{ref14_rel} Section 4 '### Polyglot Implementations' must not embed fenced code blocks"
      )
      self.assertEqual(
          check_ref14_section4_polyglot_pointers(mut_inline, guides_map),
          expected_errors,
          f"Unexpected errors when {fence_open!r} is injected into Reference 14 Section 4",
      )

    # Negative falsification: language-tagged fence outside Polyglot Implementations (under Execution Lifecycle Stages) must fail with exact error
    for fence_open, fence_close, expected_tag in (
        ("```c++", "```", "c++"),
        ("````python", "````", "python"),
    ):
      mut_stage_fence = ref14_text.replace(
          "### Polyglot Implementations\n",
          f"{fence_open}\nint main() {{ return 0; }}\n{fence_close}\n\n### Polyglot Implementations\n",
          1,
      )
      self.assertEqual(
          check_ref14_section4_polyglot_pointers(mut_stage_fence, guides_map),
          [f"{ref14_rel} Section 4 must not embed inline language code block '{expected_tag}'"],
      )

    # Negative falsification: removing a polyglot pointer link must fail
    mut_missing_link = ref14_text.replace("./polyglot/rust.md", "./polyglot/removed.md")
    self.assertTrue(
        any(
            "./polyglot/rust.md" in e
            for e in check_ref14_section4_polyglot_pointers(mut_missing_link, guides_map)
        ),
        "Expected rejection when './polyglot/rust.md' pointer is missing from Reference 14 Section 4",
    )

    # Negative falsification: removing Testable Script Pattern section from a polyglot guide must fail
    mut_guides = dict(guides_map)
    mut_guides["rust.md"] = "# Polyglot Stack Guide: Rust\n\n## 1. Detection Markers\n"
    self.assertTrue(
        any(
            "polyglot/rust.md" in e
            for e in check_ref14_section4_polyglot_pointers(ref14_text, mut_guides)
        ),
        "Expected rejection when polyglot/rust.md omits Testable Script Pattern section",
    )

    # Negative falsification: Simple English violation in Reference 14 Section 4 pointers must fail
    mut_ref14_se = ref14_text.replace(
        "### Polyglot Implementations\n",
        "### Polyglot Implementations\n\nDon't skip the guides; read them carefully.\n",
        1,
    )
    self.assertTrue(
        check_ref14_section4_polyglot_pointers(mut_ref14_se, guides_map),
        "Expected Simple English rejection in Reference 14 Section 4 Polyglot Implementations",
    )

    # Negative falsification: omitting SCAR-ARCH-0005 or Reference 14 back-link in a qualifying guide must fail
    mut_no_scar = dict(guides_map)
    mut_no_scar["julia.md"] = mut_no_scar["julia.md"].replace("SCAR-ARCH-0005", "REMOVED")
    self.assertTrue(
        any(
            "polyglot/julia.md" in e and "SCAR-ARCH-0005" in e
            for e in check_ref14_section4_polyglot_pointers(ref14_text, mut_no_scar)
        ),
        "Expected rejection when polyglot/julia.md omits SCAR-ARCH-0005",
    )

    mut_no_backlink = dict(guides_map)
    mut_no_backlink["kotlin.md"] = mut_no_backlink["kotlin.md"].replace(
        "../14_design_patterns_and_architecture.md", "../other.md"
    )
    self.assertTrue(
        any(
            "polyglot/kotlin.md" in e and "../14_design_patterns_and_architecture.md" in e
            for e in check_ref14_section4_polyglot_pointers(ref14_text, mut_no_backlink)
        ),
        "Expected rejection when polyglot/kotlin.md omits Reference 14 back-link",
    )

    # Negative falsification: linking an excluded non-CLI guide (including relative or anchored forms) must fail
    for bad_link in (
        "./polyglot/sql.md",
        "polyglot/sql.md",
        "./polyglot/sql.md#section",
        "polyglot/sql.md#section",
    ):
      mut_excluded_link = ref14_text.replace(
          "### Polyglot Implementations\n",
          f"### Polyglot Implementations\n\n- **SQL**: Read [`polyglot/sql.md`]({bad_link}).\n",
          1,
      )
      self.assertTrue(
          any(
              "./polyglot/sql.md" in e and "excluded non-CLI guide" in e
              for e in check_ref14_section4_polyglot_pointers(mut_excluded_link, guides_map)
          ),
          f"Expected rejection when excluded non-CLI guide link '{bad_link}' is in Reference 14",
      )

    # Positive preservation (SCAR-TEST-0007): prose mentioning sql.md without a Markdown link must pass
    mut_excluded_prose = ref14_text.replace(
        "### Polyglot Implementations\n",
        "### Polyglot Implementations\n\nNon-CLI guides such as `sql.md` are excluded.\n",
        1,
    )
    self.assertEqual(
        check_ref14_section4_polyglot_pointers(mut_excluded_prose, guides_map), []
    )

    # Negative falsification: excluded non-CLI guide defining Testable Script Pattern must fail
    mut_excluded_sec = dict(guides_map)
    mut_excluded_sec["sql.md"] = (
        mut_excluded_sec["sql.md"] + "\n## Testable Script Pattern (Runner)\n\nUnexpected.\n"
    )
    self.assertTrue(
        any(
            "polyglot/sql.md" in e and "must not define" in e
            for e in check_ref14_section4_polyglot_pointers(ref14_text, mut_excluded_sec)
        ),
        "Expected rejection when excluded non-CLI guide defines Testable Script Pattern",
    )

    # Negative falsification: unclassified polyglot guide on disk must fail (SCAR-TEST-0045)
    with tempfile.TemporaryDirectory() as tmp_root:
      tmp_polyglot = os.path.join(
          tmp_root, "skills", "makeflow", "references", "polyglot"
      )
      os.makedirs(tmp_polyglot, exist_ok=True)
      for fname, content in guides_map.items():
        with open(os.path.join(tmp_polyglot, fname), "w", encoding="utf-8") as fh:
          fh.write(content)
      with open(
          os.path.join(tmp_polyglot, "unclassified.md"), "w", encoding="utf-8"
      ) as fh:
        fh.write("# Unclassified Guide\n")
      self.assertTrue(
          any(
              "Unclassified polyglot guide on disk" in e and "unclassified.md" in e
              for e in check_ref14_section4_polyglot_pointers(
                  ref14_text, repo_root=tmp_root
              )
          ),
          "Expected rejection when an unclassified polyglot/*.md file exists on disk",
      )

  def test_backfilled_bash_c_and_julia_runner_invariants(self) -> None:
    """Verifies Bash exit-code preservation, C struct tag parity, and Julia setup fallback (GH-579)."""
    with open(
        repo_path("skills/makeflow/references/polyglot/c.md"),
        "r",
        encoding="utf-8",
    ) as fh:
      c_sec = _extract_markdown_h2_section(fh.read(), "## Testable Script Pattern (Runner)")
    self.assertIn("typedef struct script_runner {", c_sec)

    with open(
        repo_path("skills/makeflow/references/polyglot/julia.md"),
        "r",
        encoding="utf-8",
    ) as fh:
      julia_sec = _extract_markdown_h2_section(fh.read(), "## Testable Script Pattern (Runner)")
    self.assertIn("setup(::AbstractScript, parsed) = parsed", julia_sec)

    bash_bin = shutil.which("bash")
    if bash_bin is None:
      self.skipTest("bash not available on PATH")

    with open(
        repo_path("skills/makeflow/references/polyglot/bash_shell.md"),
        "r",
        encoding="utf-8",
    ) as fh:
      bash_sec = _extract_markdown_h2_section(fh.read(), "## Testable Script Pattern (Runner)")
    code_match = re.search(r"```bash\n(.*?)\n```", bash_sec, re.DOTALL)
    self.assertIsNotNone(code_match, "Missing bash code fence in bash_shell.md")
    snippet = code_match.group(1)

    with tempfile.TemporaryDirectory() as tmpdir:
      lib_path = os.path.join(tmpdir, "script_runner.sh")
      out_path = os.path.join(tmpdir, "out.txt")
      err_path = os.path.join(tmpdir, "err.txt")
      cleanup_rc_path = os.path.join(tmpdir, "cleanup_rc.txt")
      with open(lib_path, "w", encoding="utf-8") as fh:
        fh.write(snippet + "\n")

      harness = (
          "set -euo pipefail\n"
          f"source {lib_path!r}\n"
          "fail_task_parse_args() { return 0; }\n"
          "fail_task_setup() { return 0; }\n"
          "fail_task_run() { return 42; }\n"
          f"fail_task_cleanup() {{ printf '%s' \"$1\" > {cleanup_rc_path!r}; }}\n"
          f"exec 3>{out_path!r} 4>{err_path!r}\n"
          "rc=0\n"
          "script_runner_execute fail_task 3 4 || rc=$?\n"
          "exec 3>&- 4>&-\n"
          "exit \"$rc\"\n"
      )
      proc = subprocess.run(
          [bash_bin, "-c", harness],
          capture_output=True,
          text=True,
          check=False,
      )
      self.assertEqual(
          proc.returncode,
          42,
          f"script_runner_execute must preserve non-zero hook exit code 42 (stderr={proc.stderr!r})",
      )
      with open(cleanup_rc_path, "r", encoding="utf-8") as fh:
        self.assertEqual(fh.read(), "42")

      ok_harness = (
          "set -euo pipefail\n"
          f"source {lib_path!r}\n"
          f"exec 3>{out_path!r} 4>{err_path!r}\n"
          "script_runner_execute sync_task 3 4 --dry-run\n"
          "exec 3>&- 4>&-\n"
      )
      ok_proc = subprocess.run(
          [bash_bin, "-c", ok_harness],
          capture_output=True,
          text=True,
          check=False,
      )
      self.assertEqual(ok_proc.returncode, 0, ok_proc.stderr)
      with open(out_path, "r", encoding="utf-8") as fh:
        self.assertIn("Sync complete (dry_run=1).", fh.read())


if __name__ == "__main__":
  unittest.main()
