#!/usr/bin/env python3
"""Hermetic unit tests for shared Simple English prose validation (GH-878).

Covers lib/simple_english.py protected-span masking, Markdown fence/table/list
and Gherkin handling, contraction/semicolon/em-dash/word-limit enforcement,
lib/changelog.py delegation parity, and all four enforced Makeflow surfaces.
"""

from dataclasses import FrozenInstanceError
import os
import sys
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
  sys.path.insert(0, REPO_ROOT)


class TestSimpleEnglishCore(unittest.TestCase):
  """Pure in-memory unit tests for lib/simple_english.py (GH-878)."""

  def test_module_has_no_shebang_and_stdlib_only_imports(self) -> None:
    """Verifies SCAR-ARCH-0005 no-shebang and pure leaf dependency boundary."""
    lib_path = os.path.join(REPO_ROOT, "lib", "simple_english.py")
    with open(lib_path, "r", encoding="utf-8") as fh:
      first_line = fh.readline()
      rest = fh.read()
    self.assertFalse(first_line.startswith("#!"))
    self.assertNotIn("from lib.", rest)
    self.assertNotIn("import lib.", rest)

  def test_accepts_clean_simple_english_and_possessives(self) -> None:
    """Valid short active sentences and possessives pass with zero errors."""
    from lib.simple_english import validate_simple_english_prose

    text = (
        "Makeflow's validator checks Chesterton's Fence before edits.\n"
        "The critic's report uses short sentences under 25 words.\n"
        "Each sentence states one clear concept."
    )
    self.assertEqual(
        validate_simple_english_prose(text, context_label="sample"), []
    )

  def test_rejects_contractions_semicolons_em_dashes_and_long_sentences(self) -> None:
    """Rejects all four Simple English violations with actionable diagnostics."""
    from lib.simple_english import (
        SimpleEnglishViolation,
        check_simple_english_prose,
        validate_simple_english_prose,
    )

    cases = (
        (
            "contraction",
            "The parser doesn't validate wrapped prose lines.",
            "doesn't",
        ),
        (
            "contraction",
            "The parser won\u2019t allow curly apostrophe contractions.",
            "won\u2019t",
        ),
        (
            "semicolon",
            "First clause passes; second clause fails.",
            "semicolon",
        ),
        (
            "em_dash",
            "This clause fails \u2014 an em-dash appears in prose.",
            "em-dash",
        ),
        (
            "word_limit",
            " ".join(f"word{i}" for i in range(1, 27)) + ".",
            "26 > 25",
        ),
    )
    for expected_rule, prose, expected_token in cases:
      with self.subTest(rule=expected_rule, prose=prose):
        violations = check_simple_english_prose(
            prose, context_label="pillars.intent"
        )
        self.assertEqual(len(violations), 1, violations)
        violation = violations[0]
        self.assertIsInstance(violation, SimpleEnglishViolation)
        self.assertEqual(violation.rule, expected_rule)
        self.assertIn("pillars.intent", violation.message)
        self.assertIn(expected_token, violation.message)
        with self.assertRaises(FrozenInstanceError):
          violation.rule = "other"  # type: ignore[misc]

        messages = validate_simple_english_prose(
            prose, context_label="pillars.intent"
        )
        self.assertEqual(messages, [violation.message])

  def test_exact_25_word_boundary_passes_and_26_words_fails(self) -> None:
    """Boundary check: exactly 25 words passes while 26 words fails."""
    from lib.simple_english import validate_simple_english_prose

    words_25 = " ".join(f"term{i}" for i in range(1, 26)) + "."
    words_26 = " ".join(f"term{i}" for i in range(1, 27)) + "."
    self.assertEqual(
        validate_simple_english_prose(words_25, context_label="boundary"), []
    )
    errors = validate_simple_english_prose(words_26, context_label="boundary")
    self.assertEqual(len(errors), 1)
    self.assertIn("26 > 25", errors[0])

  def test_splits_sentences_ending_inside_quotes_and_parentheses(self) -> None:
    """Terminal punctuation inside closing quotes, parentheses, or brackets splits sentences."""
    from lib.simple_english import split_prose_sentences, validate_simple_english_prose

    quoted = (
        'The guide states "Run the fast unit test suite first and verify every output cleanly." '
        "Then check all remaining gate scripts before locking the final working tree for review."
    )
    parenthesized = (
        "Inspect every modified guard module carefully (verify all boundary cases before continuing!) "
        "Next run the full regression suite and confirm every hermetic check passes cleanly here."
    )
    bracketed = (
        "Inspect every modified guard module carefully [verify all boundary cases before continuing.] "
        "Next run the full regression suite and confirm every hermetic check passes cleanly here."
    )
    nested = (
        'The reviewer noted (see "Check every edge case cleanly before locking the tree.") '
        "Each sentence stays short and stays well under twenty five words in total here."
    )
    for label, sample in (
        ("quoted", quoted),
        ("parenthesized", parenthesized),
        ("bracketed", bracketed),
        ("nested", nested),
    ):
      with self.subTest(case=label):
        sents = split_prose_sentences(sample)
        self.assertEqual(len(sents), 2, sents)
        self.assertEqual(
            validate_simple_english_prose(sample, context_label=label), []
        )

    long_quoted = '"' + " ".join(f"qword{i}" for i in range(1, 27)) + '." Short.'
    errs = validate_simple_english_prose(long_quoted, context_label="long_quote")
    self.assertEqual(len(errs), 1)
    self.assertIn("26 > 25", errs[0])

  def test_wrapped_multiline_paragraph_cannot_evade_word_limit(self) -> None:
    """Wrapped continuation lines join into one sentence before word counting."""
    from lib.simple_english import validate_simple_english_prose

    wrapped = (
        "one two three four five six seven eight nine ten\n"
        "eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen\n"
        "nineteen twenty twentyone twentytwo twentythree twentyfour twentyfive twentysix."
    )
    errors = validate_simple_english_prose(wrapped, context_label="Section 1")
    self.assertEqual(len(errors), 1)
    self.assertIn("Section 1", errors[0])
    self.assertIn("26 > 25", errors[0])

  def test_protected_spans_do_not_trigger_false_positives(self) -> None:
    """Code fences, inline code, URLs, links, paths, math, headings, tables, and Gherkin pass."""
    from lib.simple_english import validate_simple_english_prose

    markdown = (
        "# Heading — With Em-Dash; And Don't Care\n\n"
        "Inspect [40_critic_review.md](file:///repo/.workflow/state/40_critic_review.md?a=1;b=2) "
        "and https://example.com/path?x=1;y=2. "
        "Check `don't; — very long inline code with many tokens inside backticks` "
        "and lib/gates/plan_validation.py:42.\n\n"
        "Inline math $a; b \\text{—} c$ stays protected.\n\n"
        "$$\n"
        "x = 1; y = 2\n"
        "$$\n\n"
        "```python\n"
        "# don't fail; em-dash — inside backtick fence\n"
        "x = 'one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen twenty twentyone twentytwo twentythree twentyfour twentyfive twentysix'\n"
        "```\n\n"
        "~~~bash\n"
        "echo \"don't fail; em-dash — inside tilde fence\"\n"
        "~~~\n\n"
        "| Column A; Header | Column B — Header | Column C |\n"
        "| :--- | :--- | :--- |\n"
        "| Short cell one. | Short cell two. | Short cell three with ten words total in this cell. |\n\n"
        "### Scenario 1: Gherkin Clauses Without Trailing Periods\n"
        "- **Given** a repository with valid configuration files and clean state\n"
        "- **When** the validator checks every unfenced prose section in the document\n"
        "- **Then** protected spans pass without merging separate bullet items together\n"
        "- **And** each bullet stays under the twenty five word ceiling.\n"
    )
    self.assertEqual(
        validate_simple_english_prose(markdown, context_label="doc"), []
    )

  def test_contraction_cannot_hide_in_slash_token_or_link_label(self) -> None:
    """Contractions in link labels or slash-joined words are still rejected."""
    from lib.simple_english import validate_simple_english_prose

    link_errs = validate_simple_english_prose(
        "Read [it's broken](https://example.com/docs).",
        context_label="link",
    )
    self.assertTrue(
        any("it's" in err for err in link_errs),
        f"Expected contraction in link label to fail, got: {link_errs}",
    )

    slash_errs = validate_simple_english_prose(
        "Use don't/won't carefully.",
        context_label="slash",
    )
    self.assertTrue(
        any("don't" in err or "won't" in err for err in slash_errs),
        f"Expected contraction in slash token to fail, got: {slash_errs}",
    )

  def test_table_cell_violation_is_caught_without_cross_column_merging(self) -> None:
    """Table cells validate individually so violations inside a cell fail closed."""
    from lib.simple_english import validate_simple_english_prose

    table = (
        "| # | Observation | Disposition |\n"
        "| :--- | :--- | :--- |\n"
        "| `NBO-1` | This cell doesn't follow Simple English. | Skip |\n"
    )
    errors = validate_simple_english_prose(table, context_label="NBO table")
    self.assertEqual(len(errors), 1)
    self.assertIn("doesn't", errors[0])
    self.assertIn("NBO table", errors[0])

  def test_changelog_validate_simple_english_line_preserves_contract(self) -> None:
    """lib/changelog.py::validate_simple_english_line preserves table row exemption and errors."""
    from lib.changelog import validate_simple_english_line

    validate_simple_english_line("- GH-878: Add shared Simple English validator.")
    validate_simple_english_line("| col1; col2 | col3 \u2014 col4 |", allow_table_row=True)
    with self.assertRaises(ValueError) as ctx:
      validate_simple_english_line("- GH-878: Don't ship contractions.")
    self.assertIn("contraction", str(ctx.exception).lower())


def _sample_archaeology_payload() -> dict:
  """Builds a valid Simple English Target 15 archaeology payload."""
  return {
      "ticket_id": "GH-878",
      "hosting_mode": "GITHUB",
      "subprojects": ["."],
      "belnap_facts": [
          {
              "claim": "The report validator lives in lib/state_reports.py.",
              "truth_state": "ESTABLISHED",
              "evidence": "lib/state_reports.py:343",
          }
      ],
      "testing_strategy": {
          "failure_mechanism": "Validators skipped Simple English prose checks.",
          "burden_balance": "Hermetic tests run in memory under 100 ms.",
          "scenarios": [
              "Protected spans pass while contractions fail deterministically."
          ],
      },
      "consulted_references": [
          "skills/makeflow/references/02_archaeology_and_planning.md",
      ],
      "applicable_scars": [
          {
              "id": "SCAR-DATA-0014",
              "probe": "Does the parser track open code fences before matching prose?",
          }
      ],
      "historical_precedents": [
          {
              "path": "lib/state_reports.py",
              "commits": [
                  "4c912c0 feat(packs): upstream commit message; with semicolon — and more than twenty five words here so external git history subjects never cause false positives in archaeology receipts"
              ],
              "purpose_contract": "Validates structured JSON reports atomically before writing files.",
              "disposition": "preserve",
          }
      ],
      "notes": "No production databases are touched. Inspect `lib/state_reports.py`.",
  }


def _sample_critic_payload() -> dict:
  """Builds a valid Simple English Target 40 critic review payload."""
  return {
      "round": 1,
      "verdict": "APPROVED",
      "pillars": {
          "intent": "The diff resolves GH-878 cleanly inside planned files.",
          "verification": "Red tests failed first. Green hermetic suites pass.",
          "architecture": "Pure leaf `lib/simple_english.py` keeps imports acyclic.",
          "blast_radius": "Sibling modules stay stable with `make test` green.",
          "reviewer_defense": "Possessives like Makeflow's work while contractions fail.",
          "immune_defenses": "Fence tracking protects `code; — don't` blocks.",
      },
      "pillar_summaries": {
          "intent": "Scope matches GH-878 cleanly.",
          "verification": "Hermetic positive and negative tests pass.",
      },
      "blockers": [],
      "non_blocking_observations": [
          {
              "id": "NBO-1",
              "pillar": "Architecture",
              "location": "lib/simple_english.py:10",
              "relationship": "Somewhat related",
              "disposition": "Skip",
              "summary": "Regex constants could move to a helper tuple.",
              "recommended_action": "Skip because current readability stays clear.",
          }
      ],
  }


class TestStateReportsSimpleEnglish(unittest.TestCase):
  """Tests Simple English enforcement in lib/state_reports.py (GH-878)."""

  def test_valid_archaeology_payload_with_protected_spans_and_raw_commits_passes(
      self,
  ) -> None:
    """Clean archaeology prose plus raw git commit subjects pass validation."""
    from lib.state_reports import validate_archaeology_payload

    res = validate_archaeology_payload(_sample_archaeology_payload())
    self.assertTrue(res.valid, res.errors)

  def test_archaeology_rejects_simple_english_violations_per_field(self) -> None:
    """Rejects contractions, semicolons, em-dashes, and >25 words in archaeology fields."""
    from lib.state_reports import validate_archaeology_payload

    long_sent = " ".join(f"tok{i}" for i in range(1, 27)) + "."

    mutations = (
        (
            "belnap_facts[0].claim",
            lambda p: p["belnap_facts"][0].__setitem__("claim", "It's missing checks."),
            "belnap_facts[0].claim",
        ),
        (
            "belnap_facts[0].evidence",
            lambda p: p["belnap_facts"][0].__setitem__("evidence", "Read file; saw bug."),
            "belnap_facts[0].evidence",
        ),
        (
            "testing_strategy.failure_mechanism",
            lambda p: p["testing_strategy"].__setitem__(
                "failure_mechanism", "Checks failed \u2014 no guard ran."
            ),
            "testing_strategy.failure_mechanism",
        ),
        (
            "testing_strategy.burden_balance",
            lambda p: p["testing_strategy"].__setitem__("burden_balance", long_sent),
            "testing_strategy.burden_balance",
        ),
        (
            "testing_strategy.scenarios[0]",
            lambda p: p["testing_strategy"]["scenarios"].__setitem__(
                0, "Tests won't run against live databases."
            ),
            "testing_strategy.scenarios[0]",
        ),
        (
            "applicable_scars[0].probe",
            lambda p: p["applicable_scars"][0].__setitem__(
                "probe", "Does it check fences; does it mask URLs?"
            ),
            "applicable_scars[0].probe",
        ),
        (
            "historical_precedents[0].purpose_contract",
            lambda p: p["historical_precedents"][0].__setitem__(
                "purpose_contract", "Module doesn't scrape Markdown."
            ),
            "historical_precedents[0].purpose_contract",
        ),
        (
            "notes",
            lambda p: p.__setitem__("notes", "Notes \u2014 include em-dash."),
            "notes",
        ),
    )
    for label, mutator, expected_field in mutations:
      with self.subTest(field=label):
        payload = _sample_archaeology_payload()
        mutator(payload)
        res = validate_archaeology_payload(payload)
        self.assertFalse(res.valid, f"Expected failure for {label}")
        self.assertTrue(
            any(expected_field in err for err in res.errors),
            f"Expected '{expected_field}' in errors, got: {res.errors}",
        )

  def test_valid_critic_payload_passes_and_invalid_prose_fails(self) -> None:
    """Critic review JSON enforces Simple English on pillars, summaries, blockers, and NBOs."""
    from lib.state_reports import validate_critic_review_payload

    ok_res = validate_critic_review_payload(_sample_critic_payload())
    self.assertTrue(ok_res.valid, ok_res.errors)

    long_sent = " ".join(f"word{i}" for i in range(1, 27)) + "."

    p_bad_pillar = _sample_critic_payload()
    p_bad_pillar["pillars"]["blast_radius"] = "It's safe; no breakage."
    res_pillar = validate_critic_review_payload(p_bad_pillar)
    self.assertFalse(res_pillar.valid)
    self.assertTrue(
        any("pillars.blast_radius" in err for err in res_pillar.errors),
        res_pillar.errors,
    )

    p_bad_summary = _sample_critic_payload()
    p_bad_summary["pillar_summaries"]["intent"] = long_sent
    res_sum = validate_critic_review_payload(p_bad_summary)
    self.assertFalse(res_sum.valid)
    self.assertTrue(
        any("pillar_summaries.intent" in err for err in res_sum.errors),
        res_sum.errors,
    )

    p_bad_nbo = _sample_critic_payload()
    p_bad_nbo["non_blocking_observations"][0]["summary"] = (
        "Naming drift \u2014 helper name is unclear."
    )
    p_bad_nbo["non_blocking_observations"][0]["recommended_action"] = (
        "Don't rename yet."
    )
    res_nbo = validate_critic_review_payload(p_bad_nbo)
    self.assertFalse(res_nbo.valid)
    self.assertTrue(
        any("non_blocking_observations[0].summary" in err for err in res_nbo.errors),
        res_nbo.errors,
    )
    self.assertTrue(
        any(
            "non_blocking_observations[0].recommended_action" in err
            for err in res_nbo.errors
        ),
        res_nbo.errors,
    )

    p_bad_blocker = _sample_critic_payload()
    p_bad_blocker["verdict"] = "REJECTED"
    p_bad_blocker["blockers"] = [
        {
            "id": "BLOCKER-1",
            "pillar": "Verification",
            "location": "lib/simple_english.py:99",
            "wound": "Test doesn't fail when guard is removed.",
            "trap": "Vacuous assertion; always green.",
            "diagnostic_invariant": long_sent,
        }
    ]
    res_blk = validate_critic_review_payload(p_bad_blocker)
    self.assertFalse(res_blk.valid)
    for field in ("wound", "trap", "diagnostic_invariant"):
      self.assertTrue(
          any(f"blockers[0].{field}" in err for err in res_blk.errors),
          f"Missing blockers[0].{field} error in {res_blk.errors}",
      )


def _sample_valid_plan_md() -> str:
  """Builds a valid canonical 8-section plan with protected spans and Gherkin."""
  return (
      "# Target 20 Implementation Plan: GH-878\n\n"
      "## 1. Problem Statement and Root Cause Summary\n\n"
      "Plan artifacts lacked Simple English validation.\n"
      "Check `lib/gates/plan_validation.py` and https://example.com/spec?a=1;b=2.\n\n"
      "```python\n"
      "# don't fail; em-dash — inside plan code fence\n"
      "```\n\n"
      "## 2. BDD Discovery and Acceptance Criteria\n\n"
      "### Scenario 1: Valid Plan Passes Gate\n"
      "- **Given** a canonical eight-section plan with short sentences\n"
      "- **When** the agent runs `check-plan`\n"
      "- **Then** validation exits with code 0.\n\n"
      "## 3. Target Subprojects, Planned File Edits, and Layer Posture\n\n"
      "- Target subproject is the root Python plugin.\n\n"
      "### Specific Edits to Existing Files\n\n"
      "| File Path | Layer Role | Planned Edits |\n"
      "| :--- | :--- | :--- |\n"
      "| `lib/gates/plan_validation.py` | Library module | Validate prose sections. |\n\n"
      "### New Files to Create\n\n"
      "- `lib/simple_english.py`: Shared pure-leaf prose validator.\n\n"
      "### Untouched Files and Scope Quarantine\n\n"
      "- `install.sh` remains untouched.\n\n"
      "## 4. OO Design Patterns, Module Cohesion, and Documentation Standard\n\n"
      "- Use frozen dataclasses and Google-style PEP 257 docstrings.\n\n"
      "## 5. Testing Strategy, Commands, and Burden-Balance Analysis\n\n"
      "- Run `python3 -m unittest -v -f tests/test_simple_english.py`.\n\n"
      "## 6. Red-Green-Refactor TDD Plan\n\n"
      "1. Write failing tests first.\n"
      "2. Add minimal production code.\n\n"
      "## 7. Socratic Invariant Audit Table\n\n"
      "| Invariant / Boundary | Probing Socratic Inquiry | Pre-Implementation Verification / Proof |\n"
      "| :--- | :--- | :--- |\n"
      "| **Fail-Fast Targeted Loops** | Which exact test command runs first? | `python3 -m unittest -v -f` |\n\n"
      "## 8. Consulted Reference Manuals and Target 30 Scar Carry-Forward\n\n"
      "- `skills/makeflow/references/02_archaeology_and_planning.md`\n"
      "- `SCAR-DATA-0014`: Track open code fences before parsing.\n"
  )


def _sample_valid_critic_md() -> str:
  """Builds a valid Six-Pillar Markdown review with protected spans."""
  return (
      "# Adversarial Code Review \u2014 Round 1\n\n"
      "### 1. Intent\n"
      "The diff resolves GH-878 cleanly inside scoped files.\n"
      "See `lib/simple_english.py` and https://example.com/pr?x=1;y=2.\n\n"
      "### 2. Verification\n"
      "Red tests failed before edits. Green tests pass cleanly.\n\n"
      "```python\n"
      "# don't fail; em-dash — inside critic code fence\n"
      "```\n\n"
      "### 3. Architecture\n"
      "Pure leaf imports prevent cycles.\n\n"
      "### 4. Blast Radius\n"
      "Sibling modules remain untouched.\n\n"
      "### 5. Reviewer Defense\n"
      "Review prose follows Simple English rules.\n\n"
      "### 6. Immune Defenses & Crash Antibodies\n"
      "Fence tracking prevents parser spoofing.\n\n"
      "VERDICT: APPROVED (0 BLOCKERS)\n"
  )


class TestPlanAndCriticPromotionSimpleEnglish(unittest.TestCase):
  """Tests Simple English enforcement in plan_validation.py and review_promotion.py (GH-878)."""

  def test_plan_validation_accepts_valid_and_rejects_prose_violations(self) -> None:
    """validate_plan_markdown and sync_plan_file enforce Simple English per section."""
    import tempfile
    from lib.gates.plan_validation import sync_plan_file, validate_plan_markdown

    ok_res = validate_plan_markdown(_sample_valid_plan_md())
    self.assertTrue(ok_res.valid, ok_res.errors)

    long_sent = " ".join(f"planword{i}" for i in range(1, 27)) + "."
    cases = (
        ("contraction", "Plan artifacts didn't validate prose.", "didn't"),
        ("semicolon", "First clause; second clause.", "semicolon"),
        ("em_dash", "Plan prose \u2014 fails here.", "em-dash"),
        ("word_limit", long_sent, "26 > 25"),
    )
    for label, bad_line, expected_tok in cases:
      with self.subTest(case=label):
        mutated = _sample_valid_plan_md().replace(
            "Plan artifacts lacked Simple English validation.", bad_line
        )
        res = validate_plan_markdown(mutated)
        self.assertFalse(res.valid, f"Expected failure for {label}")
        self.assertTrue(
            any(
                "## 1. Problem Statement and Root Cause Summary" in err
                and expected_tok in err
                for err in res.errors
            ),
            f"Expected section and '{expected_tok}' in {res.errors}",
        )

    with tempfile.TemporaryDirectory() as tmpdir:
      os.makedirs(os.path.join(tmpdir, ".workflow", "state"), exist_ok=True)
      src = os.path.join(tmpdir, "bad_plan.md")
      with open(src, "w", encoding="utf-8") as fh:
        fh.write(
            _sample_valid_plan_md().replace(
                "Plan artifacts lacked Simple English validation.",
                "Plan prose won't pass with contractions.",
            )
        )
      failure, outcome = sync_plan_file(tmpdir, src)
      self.assertIsNotNone(failure)
      self.assertIsNone(outcome)
      self.assertIn("won't", failure.trigger)
      self.assertIn("Simple English", failure.reflex)
      self.assertFalse(
          os.path.exists(os.path.join(tmpdir, ".workflow", "state", "20_plan.md"))
      )

  def test_critic_markdown_validation_enforces_simple_english_per_pillar(self) -> None:
    """validate_critic_review_text rejects prose violations inside Six Pillars."""
    from lib.gates.review_promotion import validate_critic_review_text

    ok_res = validate_critic_review_text(_sample_valid_critic_md())
    self.assertTrue(ok_res.valid, ok_res.errors)

    long_sent = " ".join(f"criticword{i}" for i in range(1, 27)) + "."
    cases = (
        ("contraction", "Sibling modules don't break.", "don't"),
        ("semicolon", "Sibling modules hold; callers pass.", "semicolon"),
        ("em_dash", "Sibling modules \u2014 stay untouched.", "em-dash"),
        ("word_limit", long_sent, "26 > 25"),
    )
    for label, bad_line, expected_tok in cases:
      with self.subTest(case=label):
        mutated = _sample_valid_critic_md().replace(
            "Sibling modules remain untouched.", bad_line
        )
        res = validate_critic_review_text(mutated)
        self.assertFalse(res.valid, f"Expected failure for {label}")
        self.assertTrue(
            any(
                "### 4. Blast Radius" in err and expected_tok in err
                for err in res.errors
            ),
            f"Expected pillar heading and '{expected_tok}' in {res.errors}",
        )


def _sample_t45_multi_sentence_chat() -> str:
  """Builds a valid Target 45 summary with four short Simple English sentences per pillar."""
  return (
      "Target 45 review sign-off summary. "
      "Full review: [40_critic_review.md](file:///repo/.workflow/state/40_critic_review.md).\n\n"
      "### 1. Intent\n"
      "The diff resolves GH-878 cleanly. "
      "All four authoring surfaces enforce Simple English rules. "
      "Existing structural template checks remain intact. "
      "No unrelated files were changed.\n\n"
      "### 2. Verification\n"
      "Red tests failed before implementation. "
      "Green unit tests cover positive and negative paths. "
      "Protected spans stay immune to false positives. "
      "All suites run in memory under 100 ms.\n\n"
      "### 3. Architecture\n"
      "One shared module in `lib/simple_english.py` handles prose checks. "
      "It imports only Python standard library modules. "
      "All four validators call this leaf module directly. "
      "No circular dependencies exist.\n\n"
      "### 4. Blast Radius\n"
      "Existing plan and report contracts stay green. "
      "Markdown tables and Gherkin blocks parse safely. "
      "Cross-agent adapters match updated Target 45 rules. "
      "Zero regressions appear across sibling suites.\n\n"
      "### 5. Reviewer Defense\n"
      "Possessives like Makeflow's stay allowed. "
      "Contractions outside code spans fail closed. "
      "Docstrings and generated API docs match code. "
      "Both skill and agent budgets stay within limits.\n\n"
      "### 6. Immune Defenses & Crash Antibodies\n"
      "CommonMark backtick and tilde fences are tracked cleanly. "
      "URLs preserve trailing sentence periods after masking. "
      "Contractions cannot hide inside slash paths. "
      "No production data or network calls occur.\n\n"
      "### Non-Blocking Observations (SCAR-PROC-0108)\n\n"
      "1. **`NBO-1`** (`Architecture`, `lib/simple_english.py:20`)\n"
      "   - **Observation**: Contraction patterns live in one long regex string.\n"
      "   - **Impact & Rationale**: Low risk with clear test coverage.\n"
      "   - **Scope Relationship**: `Somewhat related`\n"
      "   - **Proposed Disposition**: `Skip` - Keep current regex until new patterns arise.\n"
  )


def _sample_t42_chat() -> str:
  """Builds a valid Simple English Target 42 Blocker Digest chat response."""
  return (
      "## Target 42: Blocker Digest (Round 1 - VERDICT: REJECTED (1 BLOCKER))\n\n"
      "Full review report: [40_critic_review.md](file:///repo/.workflow/state/40_critic_review.md).\n\n"
      "### 1. Blocker Manifest\n\n"
      "1. **`BLOCKER-1`** (`Architecture`, `lib/simple_english.py:42`)\n"
      "   - **Wound**: Missing fence tracking corrupts prose checks.\n"
      "   - **Trap**: Scanner ignored tilde code fences.\n"
      "   - **Diagnostic Invariant**: Track both backtick and tilde fences.\n\n"
      "### 2. Proposed Remediation Strategy\n\n"
      "- **`BLOCKER-1` fix (`SCAR-ARCH-0009`)**: Add tilde fence tracking with a failing unit test first.\n\n"
      "### 3. Documentation Impact\n\n"
      "- None.\n\n"
      "### 4. Non-Blocking Observations (NBO) Summary (`SCAR-PROC-0108`)\n\n"
      "- None.\n"
  )


class TestReviewChatTemplateSimpleEnglish(unittest.TestCase):
  """Tests Target 42 and Target 45 chat Simple English validation and cap removal (GH-878)."""

  def test_t45_template_removes_sentence_cap_and_allows_multi_sentence_pillars(
      self,
  ) -> None:
    """Target 45 template removes '1 to 2 concise sentences' and accepts 4 sentences per pillar."""
    from lib.review_chat_template import (
        render_t42_chat_template,
        render_t45_chat_template,
        validate_t42_chat_response,
        validate_t45_chat_response,
    )

    t45_tpl = render_t45_chat_template("list", has_nbos=True)
    self.assertNotIn("1 to 2 concise sentences", t45_tpl)
    self.assertTrue(
        validate_t45_chat_response(t45_tpl, nbo_display_format="list", has_nbos=True).valid
    )

    t42_tpl = render_t42_chat_template("list", round_num=1, blockers_count=1, has_nbos=True)
    self.assertTrue(
        validate_t42_chat_response(t42_tpl, nbo_display_format="list", has_nbos=True).valid
    )

    res = validate_t45_chat_response(
        _sample_t45_multi_sentence_chat(), nbo_display_format="list", has_nbos=True
    )
    self.assertTrue(res.valid, res.errors)

  def test_t45_rejects_simple_english_violations_in_pillars_and_nbos(self) -> None:
    """Target 45 validator rejects contractions, semicolons, em-dashes, and >25-word sentences."""
    from lib.review_chat_template import validate_t45_chat_response

    long_sent = " ".join(f"chatword{i}" for i in range(1, 27)) + "."
    cases = (
        ("contraction", "The diff doesn't break anything.", "doesn't"),
        ("semicolon", "Scope holds; tests pass.", "semicolon"),
        ("em_dash", "Scope holds \u2014 tests pass.", "em-dash"),
        ("word_limit", long_sent, "26 > 25"),
    )
    for label, bad_text, expected_tok in cases:
      with self.subTest(case=label):
        mutated = _sample_t45_multi_sentence_chat().replace(
            "The diff resolves GH-878 cleanly.", bad_text
        )
        res = validate_t45_chat_response(
            mutated, nbo_display_format="list", has_nbos=True
        )
        self.assertFalse(res.valid, f"Expected T45 rejection for {label}")
        self.assertTrue(
            any("### 1. Intent" in err and expected_tok in err for err in res.errors),
            f"Expected heading and '{expected_tok}' in {res.errors}",
        )

    bad_nbo = _sample_t45_multi_sentence_chat().replace(
        "Low risk with clear test coverage.",
        "Low risk; clarifies caller contract.",
    )
    res_nbo = validate_t45_chat_response(
        bad_nbo, nbo_display_format="list", has_nbos=True
    )
    self.assertFalse(res_nbo.valid)
    self.assertTrue(
        any("semicolon" in err for err in res_nbo.errors), res_nbo.errors
    )

  def test_t42_rejects_simple_english_violations_in_blocker_and_remediation(
      self,
  ) -> None:
    """Target 42 validator rejects contractions, semicolons, em-dashes, and >25-word sentences."""
    from lib.review_chat_template import validate_t42_chat_response

    ok_res = validate_t42_chat_response(
        _sample_t42_chat(), nbo_display_format="list", has_nbos=False
    )
    self.assertTrue(ok_res.valid, ok_res.errors)

    bad_t42 = _sample_t42_chat().replace(
        "Missing fence tracking corrupts prose checks.",
        "Missing fence tracking doesn't guard prose; it fails \u2014 badly.",
    )
    res = validate_t42_chat_response(
        bad_t42, nbo_display_format="list", has_nbos=False
    )
    self.assertFalse(res.valid)
    self.assertTrue(
        any("Blocker Manifest" in err and "doesn't" in err for err in res.errors),
        res.errors,
    )
    self.assertTrue(
        any("semicolon" in err for err in res.errors), res.errors
    )
    self.assertTrue(
        any("em-dash" in err for err in res.errors), res.errors
    )


if __name__ == "__main__":
  unittest.main()
