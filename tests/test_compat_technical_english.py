#!/usr/bin/env python3
"""Cross-agent compatibility contracts for Open Technical English specifications and SimpleEnglish removal (GH-502)."""

import os
import re
import sys
import unittest

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
  sys.path.insert(0, _REPO_ROOT)

from tests.cross_agent_helpers import (  # noqa: E402
    _check_prose_punctuation,
    _count_markdown_table_data_rows,
    _extract_markdown_h2_section,
    repo_path,
)


OPEN_ENGLISH_SPEC_REQUIREMENTS = {
    "00_index_and_agentic_rationale.md": [
        "20 words",
        "25 words",
        "6 sentences",
        "3 words",
        "10 words",
        "Plain Mode",
        "Strict Mode",
        "self-attention",
        "plainlanguage.gov",
        "MIL-STD-38784B",
        "NASA SP-7084",
        "CC-BY-4.0",
        "Attempto",
    ],
    "01_us_federal_plain_language.md": [
        "plainlanguage.gov",
        "17 U.S.C. § 105",
        "active voice",
        "nominalization",
        "utilize",
        "commence",
        "terminate",
        "prior to",
        "subsequent to",
        "in order to",
        "sufficient",
        "demonstrate",
    ],
    "02_mil_std_38784b_technical_manuals.md": [
        "MIL-STD-38784B",
        "17 U.S.C. § 105",
        "Section 3",
        "procedural step",
        "checkout",
        "alignment",
        "troubleshooting",
        "maintenance level",
        "shall",
        "Section 4",
        "nomenclature",
        "synonym",
        "first use",
        "single-use",
        "units of measure",
        "cross-reference",
        "Section 4.8",
        "WARNING",
        "CAUTION",
        "NOTE",
        "prohibited action",
        "consequence",
        "multi-step",
        "Section 5",
        "nesting depth",
        "lead-in",
        "Section 5.3",
        "imperative",
        "20 words",
        "Verify that",
        "proceed to step",
        "Not applicable",
        "None",
        "parallel",
        "theory of operation",
        "Symptom/Malfunction",
        "Probable Cause",
        "Test/Inspection",
        "Corrective Action",
        "Wound",
        "Trap",
        "Circuit Breaker",
        "Reflex",
    ],
    "03_nasa_sp_7084_technical_grammar.md": [
        "NASA SP-7084",
        "17 U.S.C. § 105",
        "Mary K. McCaskill",
        "Chapter 1",
        "Chapter 2",
        "Chapter 3",
        "Chapter 4",
        "noun",
        "possessive",
        "abstract noun",
        "pronoun",
        "antecedent",
        "that",
        ", which",
        "active voice",
        "passive voice",
        "tense",
        "mood",
        "Subject-Verb Agreement",
        "15 seconds is",
        "data",
        "none",
        "each",
        "every",
        "number",
        "total",
        "unit modifier",
        "-ly",
        "comparative",
        "superlative",
        "only",
        "preposition",
        "verify",
        "confirm",
        "assert",
        "check",
        "state",
        "show",
        "correlative",
        "both",
        "either",
        "not only",
        "participle",
        "gerund",
        "infinitive",
        "dangling",
        "parallelism",
        "compare to",
        "compare with",
        "incomplete comparison",
        "emphasis",
        "conciseness",
        "circumlocution",
        "expletive",
        "there is",
        "it is",
        "redundant",
        "Apostrophe",
        "Brackets",
        "Colon",
        "Comma",
        "Hyphen",
        "Italics",
        "Parentheses",
        "Period",
        "Question Mark",
        "Quotation Marks",
        "Slash",
        "non-",
        "pre-",
        "re-",
        "self-",
        "sub-",
        "co-",
        "multi-",
        "post-",
        "anti-",
        "subproject",
        "idempotent",
        "precondition",
        "untracked",
        "32-bit and 64-bit",
        "Agentic Override",
        "semicolon",
        "em-dash",
        "00_index_and_agentic_rationale.md",
        "Rule 9",
        "Capitalization",
        "proper noun",
        "the database",
        "the supervisor",
        "Target 20",
        "Headline Style",
        "Sentence Style",
        "acronym",
        "numeral",
        "SI",
    ],
    "04_google_developer_style_guide.md": [
        "Google Developer Documentation Style Guide",
        "CC-BY-4.0",
        "Google LLC",
        "Part I",
        "Part II",
        "Part III",
        "Part IV",
        "Part V",
        "Part VI",
        "Part VII",
        "condition",
        "you",
        "we",
        "simple present",
        "localization",
        "acronym",
        "e.g.",
        "i.e.",
        "etc.",
        "et al.",
        "via",
        "cf.",
        "viz.",
        "Agentic Override",
        "00_index_and_agentic_rationale.md",
        "Rule 8",
        "anthropomorphism",
        "file(s)",
        "task-oriented",
        "numbered",
        "bulleted",
        "description list",
        "colon",
        "Note",
        "Caution",
        "Warning",
        "click here",
        "this file",
        "read more",
        "file://",
        "code",
        "<placeholder_name>",
        "flag",
        "exit code",
        "status code",
        "bold",
        "docstring",
        "Vector 4",
        "please",
        "sorry",
        "allowlist",
        "denylist",
        "primary",
        "replica",
        "main",
        "worker",
        "placeholder variable",
        "coherence check",
        "smoke test",
        "sanity check",
        "stub",
        "dummy",
        "abort",
        "cancel",
        "above",
        "below",
        "argument",
        "parameter",
        "authenticate",
        "authorize",
        "automatically",
        "check",
        "select",
        "verify",
        "click",
        "currently",
        "deprecate",
        "directory",
        "folder",
        "easy",
        "easily",
        "simple",
        "simply",
        "just",
        "obviously",
        "enable",
        "turn on",
        "ensure",
        "execute",
        "run",
        "file name",
        "filename",
        "instantiate",
        "kill",
        "terminate",
        "leverage",
        "login",
        "log in",
        "sign in",
        "may",
        "can",
        "might",
        "once",
        "after",
        "only",
        "parse",
        "populate",
        "recommend",
        "seamless",
        "robust",
        "since",
        "because",
        "specify",
        "sync",
        "tarball",
        "transparent",
        "URL",
        "value",
        "when",
        "whether",
    ],
    "05_attempto_controlled_english_cnl.md": [
        "Attempto Controlled English",
        "University of Zurich",
        "ace_constructionrules.html",
        "ace_interpretationrules.html",
        "ace_troubleshooting.html",
        "Part I",
        "Part II",
        "Part III",
        "Part IV",
        "Part V",
        "Part VI",
        "Part VII",
        "Part VIII",
        "function word",
        "content word",
        "proper name",
        "variable",
        "arithmetic",
        "properly",
        "appropriately",
        "correctly",
        "adequately",
        "usually",
        "mostly",
        "fast",
        "safe",
        "countable",
        "mass noun",
        "determiner",
        "apposition",
        "intransitive",
        "transitive",
        "ditransitive",
        "copula",
        "there is",
        "nobody but",
        "nothing but",
        "if",
        "then",
        "relative clause",
        "subordination",
        "exclusive disjunction",
        "does not",
        "it is false that",
        "not provably",
        "it is not provable that",
        "must",
        "can",
        "should",
        "may",
        "it is necessary that",
        "it is possible that",
        "quantifier",
        "every",
        "each of",
        "at least",
        "at most",
        "exactly",
        "for every",
        "collective",
        "distributive",
        "anaphora",
        "pronoun",
        "definite noun phrase",
        "accessibility",
        "recency",
        "specificity",
        "reflexivity",
        "his own",
        "itself",
        "interrogative",
        "imperative",
        "wh-quer",
        "how much",
        "how many",
        "prepositional",
        "right association",
        "binding order",
        ",and",
        ",or",
    ],
}


OPEN_ENGLISH_REPO_TARGETS = (
    "README.md",
    "install.sh",
    "scripts/session_start.py",
)


OPEN_ENGLISH_INLINE_RULE_TARGETS = (
    "rules/AGENTS.md",
    "skills/makeflow/SKILL.md",
    "skills/makeflow/references/04_six_pillars_adversarial_review.md",
)


INLINE_LANGUAGE_RULE = (
    "Be brief. Start directly with core meaning. Express one concept or thought"
    " per sentence. Use active voice. Avoid multi-clause sentences. Keep"
    " sentences under 25 words. Rewrite longer sentences into multiple"
    " sentences. Do not use contractions, semicolons, or em-dashes. Omit"
    " conversational filler, idioms, slang, emotional appeals, and figurative"
    " expressions. Get to the point."
)


FORBIDDEN_LEGACY_ENGLISH_TOKENS = (
    "SimpleEnglish",
    "simple-english",
    "AminBlg/SimpleEnglish",
    "asd_ste100_spec.md",
    "ASD-STE100",
)


US_FEDERAL_PLAIN_LANGUAGE_SECTIONS = (
    "## 1. Audience and Direct Address",
    "## 2. Document Organization, Headings, and Paragraph Structure",
    "## 3. Active Voice, Verb Tenses, Modal Ladder, and Hidden Verbs (Nominalizations)",
    "## 4. Word Choice, Jargon, Noun Strings, Abbreviations, Definitions, and Compound Prepositions",
    "## 5. Concise Sentences, SVO Proximity, and Positive Language",
    "## 6. Aids to Clarity: Lists, Decision Tables, Examples, Cross-References, and Web Structure",
    "## 7. Testing and Verifying Specification Clarity",
    "## 8. Public-Domain Simple-Word Replacement Dictionary",
)


US_FEDERAL_SECTION_REQUIRED_TOKENS = {
    "## 1. Audience and Direct Address": (
        "audience",
        "separate audiences",
        "you",
    ),
    "## 2. Document Organization, Headings, and Paragraph Structure": (
        "topic sentence",
        "main idea",
        "transition",
        "headings",
    ),
    "## 3. Active Voice, Verb Tenses, Modal Ladder, and Hidden Verbs (Nominalizations)": (
        "active voice",
        "present tense",
        "must",
        "shall",
        "00_index_and_agentic_rationale.md",
        "contractions",
        "make an adjustment",
        "perform an allocation",
        "conduct an audit",
        "provide protection",
        "reach a conclusion",
        "have an effect on",
        "make a determination",
        "perform an initialization",
        "conduct an investigation",
        "provide a description of",
        "perform validation on",
        "achieve a reduction in",
    ),
    "## 4. Word Choice, Jargon, Noun Strings, Abbreviations, Definitions, and Compound Prepositions": (
        "jargon",
        "noun",
        "abbreviations",
        "definitions",
        "only",
        "consistently",
        "by means of",
        "in the absence of",
        "until such time as",
        "with the exception of",
        "at the present time",
        "on the basis of",
        "in close proximity to",
    ),
    "## 5. Concise Sentences, SVO Proximity, and Positive Language": (
        "subject",
        "verb",
        "object",
        "not uncommon",
        "not invalid",
        "unless",
        "cannot",
        "without",
        "Avoid",
        "Use",
    ),
    "## 6. Aids to Clarity: Lists, Decision Tables, Examples, Cross-References, and Web Structure": (
        "vertical list",
        "and/or",
        "decision table",
        "above",
        "below",
        "herein",
        "aforementioned",
        "the preceding section",
        "file://",
        "click here",
    ),
    "## 7. Testing and Verifying Specification Clarity": (
        "paraphrase",
        "usability",
        "comparative",
    ),
    "## 8. Public-Domain Simple-Word Replacement Dictionary": (
        "accorded",
        "adjacent to",
        "afford an opportunity",
        "ascertain",
        "commence",
        "consolidate",
        "disseminate",
        "expedite",
        "facilitate",
        "forfeit",
        "heretofore",
        "inasmuch as",
        "incumbent upon",
        "interpose no objection",
        "notwithstanding",
        "obligate",
        "per",
        "preclude",
        "promulgate",
        "pursuant to",
        "remuneration",
        "solicit",
        "subsequent to",
        "terminate",
        "thereof",
        "until such time as",
        "utilize",
    ),
}


def _check_us_federal_plain_language_expansion(text: str) -> list[str]:
  """Validates full 8-part plainlanguage.gov encapsulation in 01_us_federal_plain_language.md (GH-157)."""
  errs = []
  rel_path = "skills/makeflow/references/resources/language/english/01_us_federal_plain_language.md"
  section_map = {}

  for heading in US_FEDERAL_PLAIN_LANGUAGE_SECTIONS:
    sec_text = _extract_markdown_h2_section(text, heading)
    if not sec_text:
      errs.append(f"{rel_path} missing required H2 section '{heading}'")
      continue
    section_map[heading] = sec_text
    sec_lower = sec_text.lower()
    for tok in US_FEDERAL_SECTION_REQUIRED_TOKENS.get(heading, ()):
      if tok not in sec_text and tok.lower() not in sec_lower:
        errs.append(
            f"{rel_path} section '{heading}' missing required token '{tok}'"
        )

  sec3_key = US_FEDERAL_PLAIN_LANGUAGE_SECTIONS[2]
  if sec3_key in section_map:
    nom_rows = _count_markdown_table_data_rows(section_map[sec3_key])
    if nom_rows < 30:
      errs.append(
          f"{rel_path} Section 3 Nominalizations table must have at least 30 rows (found {nom_rows})"
      )

  sec4_key = US_FEDERAL_PLAIN_LANGUAGE_SECTIONS[3]
  if sec4_key in section_map:
    prep_rows = _count_markdown_table_data_rows(section_map[sec4_key])
    if prep_rows < 20:
      errs.append(
          f"{rel_path} Section 4 Compound Prepositions table must have at least 20 rows (found {prep_rows})"
      )

  sec8_key = US_FEDERAL_PLAIN_LANGUAGE_SECTIONS[7]
  if sec8_key in section_map:
    dict_rows = _count_markdown_table_data_rows(section_map[sec8_key])
    if dict_rows < 220:
      errs.append(
          f"{rel_path} Section 8 Simple-Word Replacement Dictionary must have at least 220 rows (found {dict_rows})"
      )

  errs.extend(_check_prose_punctuation(rel_path, text))
  return errs


INDEX_AGENTIC_RATIONALE_SECTIONS = (
    "## 1. AI transformer self-attention mechanics and agentic rationale",
    "## 2. Core quantitative structural rules",
    "## 3. Operational modes, token preservation, and validator word-counting rules",
    "## 4. Algorithmic sentence-splitting and compression recipes",
    "## 5. Zero-token phrase deletion table",
    "## 6. Worked scar and Socratic probe compression patterns",
    "## 7. Cross-standard precedence hierarchy and conflict-resolution matrix",
)


INDEX_SECTION_REQUIRED_TOKENS = {
    "## 1. AI transformer self-attention mechanics and agentic rationale": (
        "self-attention",
        "clause distance",
        "parenthetical",
        "polysemy",
        "attention",
        "token",
    ),
    "## 2. Core quantitative structural rules": (
        "20 words",
        "25 words",
        "6 sentences",
        "3 words",
        "10 words",
        "Rule 8",
        "Rule 9",
        "contractions",
        "semicolons",
        "em-dashes",
    ),
    "## 3. Operational modes, token preservation, and validator word-counting rules": (
        "Plain Mode",
        "Strict Mode",
        "lib/scars/candidate.py",
        "mask_code_and_math_spans",
        "split_into_sentences",
        "count_words_in_sentence",
        "__FENCED_CODE__",
        "__INLINE_CODE__",
        "__DISPLAY_MATH__",
        "__INLINE_MATH__",
        "ScarCandidateValidator",
    ),
    "## 4. Algorithmic sentence-splitting and compression recipes": (
        "because",
        ", which",
        "participial",
        "Before",
        "After",
        "Verify that",
    ),
    "## 5. Zero-token phrase deletion table": (
        "it is important to note that",
        "in order to ensure that",
        "make sure that you always",
        "has the ability to",
        "it should be noted that",
        "in the process of",
        "is capable of",
        "take action to",
    ),
    "## 6. Worked scar and Socratic probe compression patterns": (
        "wound",
        "trap",
        "circuit_breaker",
        "reflex",
        "socratic_probe",
        "Before",
        "After",
        "words)",
    ),
    "## 7. Cross-standard precedence hierarchy and conflict-resolution matrix": (
        "05_attempto_controlled_english_cnl.md",
        "last",
        "DANGER",
        "WARNING",
        "CAUTION",
        "NOTE",
        "sentence case",
        "1,000",
        "15 ms",
        "we",
        "you",
        "because",
        "since",
        "verify that",
        "delete",
        "component",
        "implement",
        "interface",
        "option",
        "parameter",
        "argument",
        "plainlanguage.gov",
        "MIL-STD-38784B",
        "NASA SP-7084",
        "CC-BY-4.0",
        "Attempto",
    ),
}


def _check_index_and_agentic_rationale_expansion(text: str) -> list[str]:
  """Validates full 7-part operational manual expansion in 00_index_and_agentic_rationale.md (GH-156)."""
  errs = []
  rel_path = "skills/makeflow/references/resources/language/english/00_index_and_agentic_rationale.md"
  section_map = {}

  for heading in INDEX_AGENTIC_RATIONALE_SECTIONS:
    sec_text = _extract_markdown_h2_section(text, heading)
    if not sec_text:
      errs.append(f"{rel_path} missing required H2 section '{heading}'")
      continue
    section_map[heading] = sec_text
    sec_lower = sec_text.lower()
    for tok in INDEX_SECTION_REQUIRED_TOKENS.get(heading, ()):
      if tok not in sec_text and tok.lower() not in sec_lower:
        errs.append(
            f"{rel_path} section '{heading}' missing required token '{tok}'"
        )

  sec5_key = INDEX_AGENTIC_RATIONALE_SECTIONS[4]
  if sec5_key in section_map:
    del_rows = _count_markdown_table_data_rows(section_map[sec5_key])
    if del_rows < 25:
      errs.append(
          f"{rel_path} Section 5 Zero-Token Phrase Deletion table must have at least 25 rows (found {del_rows})"
      )

  sec7_key = INDEX_AGENTIC_RATIONALE_SECTIONS[6]
  if sec7_key in section_map:
    matrix_rows = _count_markdown_table_data_rows(section_map[sec7_key])
    if matrix_rows < 15:
      errs.append(
          f"{rel_path} Section 7 Cross-Standard Conflict-Resolution Matrix tables must have at least 15 rows (found {matrix_rows})"
      )

  errs.extend(_check_prose_punctuation(rel_path, text))
  return errs


def _check_open_english_bundle(
    english_files: dict[str, str],
    repo_files: dict[str, str],
    legacy_spec_exists: bool = False,
) -> list[str]:
  """Validates the 6 open technical English spec files, legacy spec removal, and 8 repo references."""
  errs = []
  base_rel = "skills/makeflow/references/resources/language/english"

  if legacy_spec_exists:
    errs.append(
        "Legacy proprietary spec skills/makeflow/references/resources/asd_ste100_spec.md must not exist"
    )

  for fname, req_tokens in OPEN_ENGLISH_SPEC_REQUIREMENTS.items():
    rel_path = f"{base_rel}/{fname}"
    if fname not in english_files:
      errs.append(f"Missing {rel_path}")
      continue
    content = english_files[fname]
    content_lower = content.lower()
    for tok in req_tokens:
      if tok not in content and tok.lower() not in content_lower:
        errs.append(f"{rel_path} missing required token '{tok}'")
    if fname == "01_us_federal_plain_language.md":
      row_count = _count_markdown_table_data_rows(content)
      if row_count < 35:
        errs.append(
            f"{rel_path} Simple-Word Replacement Dictionary must have at least 35 rows (found {row_count})"
        )
    if fname == "02_mil_std_38784b_technical_manuals.md":
      row_count = _count_markdown_table_data_rows(content)
      if row_count < 20:
        errs.append(
            f"{rel_path} MIL-STD-38784B normative tables must have at least 20 rows (found {row_count})"
        )
    if fname == "03_nasa_sp_7084_technical_grammar.md":
      row_count = _count_markdown_table_data_rows(content)
      if row_count < 30:
        errs.append(
            f"{rel_path} NASA SP-7084 lookup tables must have at least 30 rows (found {row_count})"
        )
    if fname == "04_google_developer_style_guide.md":
      row_count = _count_markdown_table_data_rows(content)
      if row_count < 45:
        errs.append(
            f"{rel_path} tables (Latin, Inclusive, and Developer A-Z Word List) must have at least 45 rows (found {row_count})"
        )
    if fname == "05_attempto_controlled_english_cnl.md":
      row_count = _count_markdown_table_data_rows(content)
      if row_count < 20:
        errs.append(
            f"{rel_path} ACE tables must have at least 20 rows (found {row_count})"
        )
    errs.extend(_check_prose_punctuation(rel_path, content))

  expected_ref = "skills/makeflow/references/resources/language/english/"
  for rel_path in OPEN_ENGLISH_REPO_TARGETS + OPEN_ENGLISH_INLINE_RULE_TARGETS:
    if rel_path not in repo_files:
      errs.append(f"Missing {rel_path}")
      continue
    rtext = repo_files[rel_path]
    sanitized_text = rtext.replace("--import-simple-english", "")
    sanitized_lower = sanitized_text.lower()
    for bad_tok in FORBIDDEN_LEGACY_ENGLISH_TOKENS:
      if bad_tok in sanitized_text or bad_tok.lower() in sanitized_lower:
        errs.append(f"{rel_path} must not reference legacy token '{bad_tok}'")
    if rel_path in OPEN_ENGLISH_INLINE_RULE_TARGETS:
      if INLINE_LANGUAGE_RULE not in rtext:
        errs.append(f"{rel_path} must include concise inline language rule")
      if expected_ref in rtext:
        errs.append(f"{rel_path} must not reference '{expected_ref}'")
    else:
      if expected_ref not in rtext:
        errs.append(f"{rel_path} must reference '{expected_ref}'")

  return errs


def validate_open_technical_english_specs():
  """Validates open technical English specifications and removal of simple-english / ASD-STE100 (GH-152, GH-356)."""
  errors = []
  base_rel = "skills/makeflow/references/resources/language/english"
  english_files = {}
  for fname in OPEN_ENGLISH_SPEC_REQUIREMENTS:
    fpath = repo_path(f"{base_rel}/{fname}")
    if os.path.isfile(fpath):
      with open(fpath, "r", encoding="utf-8") as f:
        english_files[fname] = f.read()

  repo_files = {}
  for rel_path in OPEN_ENGLISH_REPO_TARGETS + OPEN_ENGLISH_INLINE_RULE_TARGETS:
    fpath = repo_path(rel_path)
    if os.path.isfile(fpath):
      with open(fpath, "r", encoding="utf-8") as f:
        repo_files[rel_path] = f.read()

  legacy_exists = os.path.exists(
      repo_path("skills/makeflow/references/resources/asd_ste100_spec.md")
  )
  errors.extend(
      _check_open_english_bundle(
          english_files, repo_files, legacy_spec_exists=legacy_exists
      )
  )
  if "00_index_and_agentic_rationale.md" in english_files:
    errors.extend(
        _check_index_and_agentic_rationale_expansion(
            english_files["00_index_and_agentic_rationale.md"]
        )
    )
  if "01_us_federal_plain_language.md" in english_files:
    errors.extend(
        _check_us_federal_plain_language_expansion(
            english_files["01_us_federal_plain_language.md"]
        )
    )

  # In-memory negative falsification checks (SCAR-TEST-0011)
  dict_rows = "\n".join(
      f"| word_{i} | simple_{i} |" for i in range(40)
  )
  sample_english = {
      "00_index_and_agentic_rationale.md": (
          "# Index\n"
          "Procedural limit is 20 words and descriptive limit is 25 words.\n"
          "Paragraphs have 6 sentences, noun clusters have 3 words, and terms use 10 words.\n"
          "Operate in Plain Mode or Strict Mode for self-attention clarity.\n"
          "Sources include plainlanguage.gov, MIL-STD-38784B, NASA SP-7084, CC-BY-4.0, and Attempto.\n"
      ),
      "01_us_federal_plain_language.md": (
          "# US Federal Plain Language\n"
          "Source is plainlanguage.gov in the Public Domain under 17 U.S.C. § 105.\n"
          "Use active voice and avoid nominalization.\n"
          "| Complex | Simple |\n"
          "| :--- | :--- |\n"
          "| utilize | use |\n"
          "| commence | start |\n"
          "| terminate | stop |\n"
          "| prior to | before |\n"
          "| subsequent to | after |\n"
          "| in order to | to |\n"
          "| sufficient | enough |\n"
          "| demonstrate | show |\n"
          f"{dict_rows}\n"
      ),
      "02_mil_std_38784b_technical_manuals.md": (
          "# MIL-STD-38784B\n"
          "Source is MIL-STD-38784B under 17 U.S.C. § 105.\n"
          "Section 3 defines procedural step, checkout, alignment, troubleshooting, maintenance level, and shall.\n"
          "Section 4 covers nomenclature, synonym drift, first use, single-use abbreviations, units of measure, and cross-reference rules.\n"
          "Section 4.8 covers WARNING, CAUTION, and NOTE alerts with prohibited action, consequence, and multi-step scoping.\n"
          "Section 5 covers nesting depth and lead-in text.\n"
          "Section 5.3 covers imperative steps of 20 words, Verify that checks, and proceed to step branching.\n"
          "Tables use Not applicable or None and lists stay parallel.\n"
          "Theory of operation and Symptom/Malfunction, Probable Cause, Test/Inspection, Corrective Action map to Wound, Trap, Circuit Breaker, and Reflex.\n"
          "| Term | Meaning |\n"
          "| :--- | :--- |\n"
          f"{dict_rows}\n"
      ),
      "03_nasa_sp_7084_technical_grammar.md": (
          "# NASA SP-7084\n"
          "Source is NASA SP-7084 by Mary K. McCaskill under 17 U.S.C. § 105.\n"
          "## Chapter 1: Technical Grammar\n"
          "Cover noun clusters, possessive forms, and abstract noun avoidance.\n"
          "Check pronoun and antecedent rules with that and, which clauses.\n"
          "Use active voice over passive voice, consistent tense, mood, and Subject-Verb Agreement.\n"
          "Write 15 seconds is for singular units and handle data, none, each, every, number, and total.\n"
          "Hyphenate each unit modifier, omit hyphens after -ly adverbs, and check comparative, superlative, and only.\n"
          "Use preposition idioms, retain that after verify, confirm, assert, check, state, and show, and balance correlative pairs both, either, and not only.\n"
          "Avoid dangling participle, gerund, or infinitive phrases and keep parallelism with compare to, compare with, and no incomplete comparison.\n"
          "## Chapter 2: Technical Sentence Style\n"
          "Build emphasis and conciseness by cutting circumlocution, expletive there is or it is, and redundant words.\n"
          "## Chapter 3: Technical Punctuation\n"
          "Cover Apostrophe, Brackets, Colon, Comma, Hyphen, Italics, Parentheses, Period, Question Mark, Quotation Marks, and Slash.\n"
          "Include prefixes non-, pre-, re-, self-, sub-, co-, multi-, post-, anti- and solid words subproject, idempotent, precondition, untracked, plus 32-bit and 64-bit.\n"
          "Apply the Agentic Override for semicolon and em-dash from 00_index_and_agentic_rationale.md Rule 9.\n"
          "## Chapter 4: Capitalization\n"
          "Distinguish proper noun forms like Target 20 from the database and the supervisor, and apply Headline Style, Sentence Style, acronym, numeral, and SI rules.\n"
          "| Construct | Rule |\n"
          "| :--- | :--- |\n"
          f"{dict_rows}\n"
      ),
      "04_google_developer_style_guide.md": (
          "# Google Style\n"
          "Source is Google Developer Documentation Style Guide under CC-BY-4.0 by Google LLC.\n"
          "Covers Part I, Part II, Part III, Part IV, Part V, Part VI, and Part VII.\n"
          "Place the condition before the instruction, address `you` instead of `we`, use simple present tense, and support localization.\n"
          "Define each acronym, follow the Agentic Override in `00_index_and_agentic_rationale.md` Rule 8, avoid anthropomorphism, and avoid `file(s)`.\n"
          "Write task-oriented headings, numbered lists, bulleted lists, a description list after a colon, and Note, Caution, or Warning callouts.\n"
          "Avoid `click here`, `this file`, and `read more`, and use `file://` links.\n"
          "Format `code` spans, `<placeholder_name>`, CLI `flag` options, `exit code`, HTTP `status code`, **bold** UI labels, and docstring blocks.\n"
          "Write Vector 4 error messages without `please` or `sorry`.\n"
          "Use inclusive terms: `allowlist`, `denylist`, `primary`, `replica`, `main`, `worker`, `placeholder variable`, `coherence check`, `smoke test` instead of `sanity check`, and `stub` instead of `dummy`.\n"
          "Word list covers `abort`, `cancel`, `above`, `below`, `argument`, `parameter`, `authenticate`, `authorize`, `automatically`, `check`, `select`, `verify`, `click`, `currently`, `deprecate`, `directory`, `folder`, `easy`, `easily`, `simple`, `simply`, `just`, `obviously`, `enable`, `turn on`, `ensure`, `execute`, `run`, `file name`, `filename`, `instantiate`, `kill`, `terminate`, `leverage`, `login`, `log in`, `sign in`, `may`, `can`, `might`, `once`, `after`, `only`, `parse`, `populate`, `recommend`, `seamless`, `robust`, `since`, `because`, `specify`, `sync`, `tarball`, `transparent`, `URL`, `value`, `when`, and `whether`.\n"
          "| Avoid | Use |\n"
          "| :--- | :--- |\n"
          "| `e.g.` | `for example` |\n"
          "| `i.e.` | `that is` |\n"
          "| `etc.` | `and similar items` |\n"
          "| `et al.` | `and others` |\n"
          "| `via` | `through` |\n"
          "| `cf.` | `compare` |\n"
          "| `viz.` | `namely` |\n"
          f"{dict_rows}\n"
      ),
      "05_attempto_controlled_english_cnl.md": (
          "# Attempto Controlled English\n"
          "Source is Attempto Controlled English from the University of Zurich.\n"
          "References: ace_constructionrules.html, ace_interpretationrules.html, and ace_troubleshooting.html.\n"
          "## Part I\n"
          "Vocabulary covers function word, content word, proper name, variable, and arithmetic rules.\n"
          "Ban properly, appropriately, correctly, adequately, usually, mostly, fast, and safe.\n"
          "## Part II\n"
          "Phrases cover countable, mass noun, determiner, apposition, intransitive, transitive, ditransitive, copula, there is, nobody but, and nothing but.\n"
          "## Part III\n"
          "Composites cover if, then, relative clause, subordination, and exclusive disjunction.\n"
          "## Part IV\n"
          "Negation and modality cover does not, it is false that, not provably, it is not provable that, must, can, should, may, it is necessary that, and it is possible that.\n"
          "## Part V\n"
          "Scope covers quantifier, every, each of, at least, at most, exactly, for every, collective, and distributive.\n"
          "## Part VI\n"
          "Binding covers anaphora, pronoun, definite noun phrase, accessibility, recency, specificity, reflexivity, his own, and itself.\n"
          "## Part VII\n"
          "Queries cover interrogative, imperative, wh-queries, how much, how many, socratic_probe, and 20 words.\n"
          "## Part VIII\n"
          "Attachment covers prepositional, right association, binding order, `,and`, and `,or`.\n"
          "| Avoid | Use |\n"
          "| :--- | :--- |\n"
          f"{dict_rows}\n"
      ),
  }
  sample_repo = {
      rel: "Follow skills/makeflow/references/resources/language/english/ rules.\n"
      for rel in OPEN_ENGLISH_REPO_TARGETS
  }
  for rel in OPEN_ENGLISH_INLINE_RULE_TARGETS:
    sample_repo[rel] = f"{INLINE_LANGUAGE_RULE}\n"

  baseline_errs = _check_open_english_bundle(
      sample_english, sample_repo, legacy_spec_exists=False
  )
  if baseline_errs:
    errors.append(
        f"Negative falsification baseline failed for open English bundle: {baseline_errs}"
    )

  # 1. Missing spec file
  missing_eng = dict(sample_english)
  missing_eng.pop("03_nasa_sp_7084_technical_grammar.md")
  if not any(
      "Missing skills/makeflow/references/resources/language/english/03_nasa_sp_7084_technical_grammar.md"
      in e
      for e in _check_open_english_bundle(missing_eng, sample_repo)
  ):
    errors.append(
        "Negative falsification failed: missing 03_nasa_sp_7084_technical_grammar.md was not rejected"
    )

  # 2. Missing attribution token
  no_attr_eng = dict(sample_english)
  no_attr_eng["04_google_developer_style_guide.md"] = no_attr_eng[
      "04_google_developer_style_guide.md"
  ].replace("CC-BY-4.0", "OpenLicense")
  if not any(
      "CC-BY-4.0" in e
      for e in _check_open_english_bundle(no_attr_eng, sample_repo)
  ):
    errors.append(
        "Negative falsification failed: missing CC-BY-4.0 attribution was not rejected"
    )

  # 3. Prose semicolon
  semi_eng = dict(sample_english)
  semi_eng["00_index_and_agentic_rationale.md"] += "Bad prose line; with semicolon.\n"
  if not any(
      "semicolon" in e
      for e in _check_open_english_bundle(semi_eng, sample_repo)
  ):
    errors.append(
        "Negative falsification failed: prose semicolon was not rejected"
    )

  # 4. Prose em-dash
  emdash_eng = dict(sample_english)
  emdash_eng["02_mil_std_38784b_technical_manuals.md"] += (
      "Bad prose line — with em-dash.\n"
  )
  if not any(
      "em-dash" in e
      for e in _check_open_english_bundle(emdash_eng, sample_repo)
  ):
    errors.append(
        "Negative falsification failed: prose em-dash was not rejected"
    )

  # 5. Legacy asd_ste100_spec.md exists
  if not any(
      "asd_ste100_spec.md" in e
      for e in _check_open_english_bundle(
          sample_english, sample_repo, legacy_spec_exists=True
      )
  ):
    errors.append(
        "Negative falsification failed: existing asd_ste100_spec.md was not rejected"
    )

  # 6. Leftover SimpleEnglish / asd_ste100_spec.md in repo file
  bad_repo = dict(sample_repo)
  bad_repo["README.md"] += "Install SimpleEnglish plugin for ASD-STE100.\n"
  if not any(
      "README.md must not reference" in e
      for e in _check_open_english_bundle(sample_english, bad_repo)
  ):
    errors.append(
        "Negative falsification failed: leftover SimpleEnglish in README.md was not rejected"
    )

  # 7. Insufficient replacement dictionary rows (< 35)
  short_dict_eng = dict(sample_english)
  short_dict_eng["01_us_federal_plain_language.md"] = (
      "# US Federal Plain Language\n"
      "Source is plainlanguage.gov under 17 U.S.C. § 105 with active voice and no nominalization.\n"
      "Terms: utilize commence terminate prior to subsequent to in order to sufficient demonstrate.\n"
      "| Complex | Simple |\n"
      "| :--- | :--- |\n"
      "| utilize | use |\n"
  )
  if not any(
      "at least 35 rows" in e
      for e in _check_open_english_bundle(short_dict_eng, sample_repo)
  ):
    errors.append(
        "Negative falsification failed: < 35 replacement dictionary rows was not rejected"
    )

  # 8. Missing inline language rule in prompt doc (GH-356)
  missing_inline_repo = dict(sample_repo)
  missing_inline_repo["rules/AGENTS.md"] = "Write concise docs.\n"
  if not any(
      "rules/AGENTS.md must include concise inline language rule" in e
      for e in _check_open_english_bundle(sample_english, missing_inline_repo)
  ):
    errors.append(
        "Negative falsification failed: missing inline language rule in rules/AGENTS.md was not rejected"
    )

  # 9. Reintroduced language spec directory pointer in prompt doc (GH-356)
  reintroduced_ptr_repo = dict(sample_repo)
  reintroduced_ptr_repo["skills/makeflow/SKILL.md"] += (
      "See skills/makeflow/references/resources/language/english/.\n"
  )
  if not any(
      "skills/makeflow/SKILL.md must not reference" in e
      for e in _check_open_english_bundle(sample_english, reintroduced_ptr_repo)
  ):
    errors.append(
        "Negative falsification failed: reintroduced language spec directory pointer in SKILL.md was not rejected"
    )

  # GH-157 in-memory baseline and 6 negative falsification checks (SCAR-TEST-0011)
  nom_required = (
      "make an adjustment",
      "perform an allocation",
      "conduct an audit",
      "provide protection",
      "reach a conclusion",
      "have an effect on",
      "make a determination",
      "perform an initialization",
      "conduct an investigation",
      "provide a description of",
      "perform validation on",
      "achieve a reduction in",
  )
  nom_rows_str = "\n".join(
      [f"| `{phrase}` | `verb_{i}` |" for i, phrase in enumerate(nom_required)]
      + [f"| `nominalization_{i}` | `action_{i}` |" for i in range(25)]
  )
  prep_required = (
      "by means of",
      "in the absence of",
      "until such time as",
      "with the exception of",
      "at the present time",
      "on the basis of",
      "in close proximity to",
  )
  prep_rows_str = "\n".join(
      [f"| `{phrase}` | `prep_{i}` |" for i, phrase in enumerate(prep_required)]
      + [f"| `compound_prep_{i}` | `simple_prep_{i}` |" for i in range(18)]
  )
  dict_required = (
      "accorded",
      "adjacent to",
      "afford an opportunity",
      "ascertain",
      "commence",
      "consolidate",
      "disseminate",
      "expedite",
      "facilitate",
      "forfeit",
      "heretofore",
      "inasmuch as",
      "incumbent upon",
      "interpose no objection",
      "notwithstanding",
      "obligate",
      "per",
      "preclude",
      "promulgate",
      "pursuant to",
      "remuneration",
      "solicit",
      "subsequent to",
      "terminate",
      "thereof",
      "until such time as",
      "utilize",
  )
  full_dict_rows_str = "\n".join(
      [f"| `{term}` | `plain_{i}` |" for i, term in enumerate(dict_required)]
      + [f"| `complex_word_{i}` | `simple_word_{i}` |" for i in range(205)]
  )
  sample_federal_expanded = (
      "# U.S. Federal Plain Language Guidelines\n\n"
      "## 1. Audience and Direct Address\n"
      "Identify the audience, address separate audiences separately, and address the reader as you.\n\n"
      "## 2. Document Organization, Headings, and Paragraph Structure\n"
      "Write informative headings, start with a topic sentence, put the main idea first, and use transition words.\n\n"
      "## 3. Active Voice, Verb Tenses, Modal Ladder, and Hidden Verbs (Nominalizations)\n"
      "Use active voice, present tense, and must instead of shall. "
      "Note the 00_index_and_agentic_rationale.md override banning contractions.\n"
      "| Hidden Verb | Action Verb |\n"
      "| :--- | :--- |\n"
      f"{nom_rows_str}\n\n"
      "## 4. Word Choice, Jargon, Noun Strings, Abbreviations, Definitions, and Compound Prepositions\n"
      "Avoid jargon and long noun strings, minimize abbreviations and definitions, place only carefully, and use terms consistently.\n"
      "| Compound Preposition | Simple Preposition |\n"
      "| :--- | :--- |\n"
      f"{prep_rows_str}\n\n"
      "## 5. Concise Sentences, SVO Proximity, and Positive Language\n"
      "Keep subject, verb, and object close together. "
      "Avoid double negatives such as not uncommon, not invalid, unless, or cannot without. Use affirmative phrasing.\n\n"
      "## 6. Aids to Clarity: Lists, Decision Tables, Examples, Cross-References, and Web Structure\n"
      "Use a vertical list, ban and/or, and use a decision table for branching logic. "
      "Ban above, below, herein, aforementioned, and the preceding section in favor of file:// links, and never write click here.\n\n"
      "## 7. Testing and Verifying Specification Clarity\n"
      "Use paraphrase testing, usability testing, and comparative studies.\n\n"
      "## 8. Public-Domain Simple-Word Replacement Dictionary\n"
      "| Complex | Simple |\n"
      "| :--- | :--- |\n"
      f"{full_dict_rows_str}\n"
  )

  fed_baseline_errs = _check_us_federal_plain_language_expansion(
      sample_federal_expanded
  )
  if fed_baseline_errs:
    errors.append(
        f"Negative falsification baseline failed for GH-157 expansion: {fed_baseline_errs}"
    )

  # GH-157 Falsification 1: Missing H2 section
  missing_sec_fed = sample_federal_expanded.replace(
      "## 7. Testing and Verifying Specification Clarity",
      "### 7. Omitted Section",
  )
  if not any(
      "missing required H2 section" in e
      for e in _check_us_federal_plain_language_expansion(missing_sec_fed)
  ):
    errors.append(
        "Negative falsification failed: missing H2 section in 01_us_federal_plain_language.md was not rejected"
    )

  # GH-157 Falsification 2: Nominalization table < 30 rows
  short_nom_fed = re.sub(
      r"(\| `nominalization_\d+` \| `action_\d+` \|\n)+",
      "",
      sample_federal_expanded,
  )
  if not any(
      "Section 3 Nominalizations table must have at least 30 rows" in e
      for e in _check_us_federal_plain_language_expansion(short_nom_fed)
  ):
    errors.append(
        "Negative falsification failed: < 30 nominalization rows was not rejected"
    )

  # GH-157 Falsification 3: Compound-preposition table < 20 rows
  short_prep_fed = re.sub(
      r"(\| `compound_prep_\d+` \| `simple_prep_\d+` \|\n)+",
      "",
      sample_federal_expanded,
  )
  if not any(
      "Section 4 Compound Prepositions table must have at least 20 rows" in e
      for e in _check_us_federal_plain_language_expansion(short_prep_fed)
  ):
    errors.append(
        "Negative falsification failed: < 20 compound preposition rows was not rejected"
    )

  # GH-157 Falsification 4: Simple-Word Replacement Dictionary < 220 rows
  short_full_dict_fed = re.sub(
      r"(\| `complex_word_\d+` \| `simple_word_\d+` \|\n)+",
      "",
      sample_federal_expanded,
  )
  if not any(
      "Section 8 Simple-Word Replacement Dictionary must have at least 220 rows"
      in e
      for e in _check_us_federal_plain_language_expansion(short_full_dict_fed)
  ):
    errors.append(
        "Negative falsification failed: < 220 replacement dictionary rows was not rejected"
    )

  # GH-157 Falsification 5: Missing double-negative tokens in Section 5
  missing_dneg_fed = sample_federal_expanded.replace("not uncommon", "rare")
  if not any(
      "not uncommon" in e
      for e in _check_us_federal_plain_language_expansion(missing_dneg_fed)
  ):
    errors.append(
        "Negative falsification failed: missing double-negative token 'not uncommon' was not rejected"
    )

  # GH-157 Falsification 6: Missing positional cross-reference ban in Section 6
  missing_xref_fed = sample_federal_expanded.replace("aforementioned", "prior")
  if not any(
      "aforementioned" in e
      for e in _check_us_federal_plain_language_expansion(missing_xref_fed)
  ):
    errors.append(
        "Negative falsification failed: missing positional cross-reference ban token 'aforementioned' was not rejected"
    )

  # 8. Missing Part VIII in 05_attempto_controlled_english_cnl.md
  missing_part_eng = dict(sample_english)
  missing_part_eng["05_attempto_controlled_english_cnl.md"] = missing_part_eng[
      "05_attempto_controlled_english_cnl.md"
  ].replace("Part VIII", "Section 8")
  if not any(
      "missing required token 'Part VIII'" in e
      for e in _check_open_english_bundle(missing_part_eng, sample_repo)
  ):
    errors.append(
        "Negative falsification failed: missing Part VIII in 05_attempto_controlled_english_cnl.md was not rejected"
    )

  # 9. Insufficient ACE table rows (< 20) in 05_attempto_controlled_english_cnl.md
  short_ace_eng = dict(sample_english)
  short_ace_eng["05_attempto_controlled_english_cnl.md"] = short_ace_eng[
      "05_attempto_controlled_english_cnl.md"
  ].replace(dict_rows, "| vague | specific |")
  if not any(
      "ACE tables must have at least 20 rows" in e
      for e in _check_open_english_bundle(short_ace_eng, sample_repo)
  ):
    errors.append(
        "Negative falsification failed: < 20 ACE table rows in 05_attempto_controlled_english_cnl.md was not rejected"
    )

  # 10. Missing Part heading, Agentic Override, or word-list token in 04_google_developer_style_guide.md (GH-160)
  missing_google_toks = dict(sample_english)
  missing_google_toks["04_google_developer_style_guide.md"] = (
      missing_google_toks["04_google_developer_style_guide.md"]
      .replace("Part VII", "Section 7")
      .replace("Agentic Override", "Local Note")
      .replace("tarball", "archive")
  )
  google_tok_errs = _check_open_english_bundle(missing_google_toks, sample_repo)
  for expected_missing in ("Part VII", "Agentic Override", "tarball"):
    if not any(
        f"missing required token '{expected_missing}'" in e
        for e in google_tok_errs
    ):
      errors.append(
          f"Negative falsification failed: missing '{expected_missing}' in 04_google_developer_style_guide.md was not rejected"
      )

  # 11. Insufficient table rows (< 45) in 04_google_developer_style_guide.md (GH-160)
  short_google_eng = dict(sample_english)
  short_google_eng["04_google_developer_style_guide.md"] = short_google_eng[
      "04_google_developer_style_guide.md"
  ].replace(dict_rows, "| `abort` | `stop` |")
  if not any(
      "04_google_developer_style_guide.md" in e and "at least 45 rows" in e
      for e in _check_open_english_bundle(short_google_eng, sample_repo)
  ):
    errors.append(
        "Negative falsification failed: < 45 table rows in 04_google_developer_style_guide.md was not rejected"

    )

  # 12. Missing MIL-STD-38784B troubleshooting / procedural tokens
  missing_mil_eng = dict(sample_english)
  missing_mil_eng["02_mil_std_38784b_technical_manuals.md"] = missing_mil_eng[
      "02_mil_std_38784b_technical_manuals.md"
  ].replace("Symptom/Malfunction", "RemovedToken").replace(
      "Circuit Breaker", "RemovedGate"
  )
  mil_token_errs = _check_open_english_bundle(missing_mil_eng, sample_repo)
  if not any("Symptom/Malfunction" in e for e in mil_token_errs) or not any(
      "Circuit Breaker" in e for e in mil_token_errs
  ):
    errors.append(
        "Negative falsification failed: missing MIL-STD-38784B troubleshooting tokens were not rejected"
    )

  # 13. Insufficient MIL-STD-38784B normative table rows (< 20)
  short_mil_eng = dict(sample_english)
  short_mil_eng["02_mil_std_38784b_technical_manuals.md"] = (
      "# MIL-STD-38784B\n"
      "Source is MIL-STD-38784B under 17 U.S.C. § 105.\n"
      "Section 3 defines procedural step, checkout, alignment, troubleshooting, maintenance level, and shall.\n"
      "Section 4 covers nomenclature, synonym drift, first use, single-use abbreviations, units of measure, and cross-reference rules.\n"
      "Section 4.8 covers WARNING, CAUTION, and NOTE alerts with prohibited action, consequence, and multi-step scoping.\n"
      "Section 5 covers nesting depth and lead-in text.\n"
      "Section 5.3 covers imperative steps of 20 words, Verify that checks, and proceed to step branching.\n"
      "Tables use Not applicable or None and lists stay parallel.\n"
      "Theory of operation and Symptom/Malfunction, Probable Cause, Test/Inspection, Corrective Action map to Wound, Trap, Circuit Breaker, and Reflex.\n"
      "| Term | Meaning |\n"
      "| :--- | :--- |\n"
      "| WARNING | Hazard |\n"
  )
  if not any(
      "at least 20 rows" in e
      for e in _check_open_english_bundle(short_mil_eng, sample_repo)
  ):
    errors.append(
        "Negative falsification failed: < 20 MIL-STD-38784B table rows was not rejected"
    )

  # 14. Missing NASA SP-7084 chapter or agentic override construct
  missing_ch_eng = dict(sample_english)
  missing_ch_eng["03_nasa_sp_7084_technical_grammar.md"] = (
      missing_ch_eng["03_nasa_sp_7084_technical_grammar.md"]
      .replace("Chapter 4", "Section X")
      .replace("Agentic Override", "Standard Rule")
  )
  nasa_missing_errs = _check_open_english_bundle(missing_ch_eng, sample_repo)
  if not any("Chapter 4" in e for e in nasa_missing_errs) or not any(
      "Agentic Override" in e for e in nasa_missing_errs
  ):
    errors.append(
        "Negative falsification failed: missing NASA SP-7084 chapter or Agentic Override was not rejected"
    )

  # 15. Insufficient NASA SP-7084 lookup table rows (< 30)
  short_nasa_eng = dict(sample_english)
  short_nasa_eng["03_nasa_sp_7084_technical_grammar.md"] = short_nasa_eng[
      "03_nasa_sp_7084_technical_grammar.md"
  ].replace(dict_rows, "| non- | non-blocking |")
  if not any(
      "at least 30 rows" in e
      for e in _check_open_english_bundle(short_nasa_eng, sample_repo)
  ):
    errors.append(
        "Negative falsification failed: < 30 NASA SP-7084 lookup table rows was not rejected"
    )

  # GH-156 in-memory baseline and 7 negative falsification checks (SCAR-TEST-0011)
  del_required = (
      "it is important to note that",
      "in order to ensure that",
      "make sure that you always",
      "has the ability to",
      "it should be noted that",
      "in the process of",
      "is capable of",
      "take action to",
  )
  del_rows_str = "\n".join(
      [f"| `{phrase}` | `DELETE (0 tokens)` |" for phrase in del_required]
      + [f"| `filler_phrase_{i}` | `DELETE (0 tokens)` |" for i in range(20)]
  )
  matrix_rows_str = "\n".join(
      f"| `rule_{i}` | `precedence_{i}` |" for i in range(16)
  )
  sample_index_expanded = (
      "# Technical English language guidelines: index and agentic rationale\n\n"
      "## 1. AI transformer self-attention mechanics and agentic rationale\n"
      "Explain self-attention, clause distance, parenthetical nesting, polysemy, attention weights, and token overhead.\n\n"
      "## 2. Core quantitative structural rules\n"
      "Enforce 20 words, 25 words, 6 sentences, 3 words, and 10 words limits.\n"
      "Rule 8 bans contractions and Rule 9 bans semicolons and em-dashes.\n\n"
      "## 3. Operational modes, token preservation, and validator word-counting rules\n"
      "Cover Plain Mode, Strict Mode, and lib/scars/candidate.py mechanics.\n"
      "Functions mask_code_and_math_spans, split_into_sentences, and count_words_in_sentence use "
      "__FENCED_CODE__, __INLINE_CODE__, __DISPLAY_MATH__, and __INLINE_MATH__ inside ScarCandidateValidator.\n\n"
      "## 4. Algorithmic sentence-splitting and compression recipes\n"
      "Split because, , which, and participial clauses with Before and After examples and Verify that checks.\n\n"
      "## 5. Zero-token phrase deletion table\n"
      "| Phrase | Action |\n"
      "| :--- | :--- |\n"
      f"{del_rows_str}\n\n"
      "## 6. Worked scar and Socratic probe compression patterns\n"
      "Compress wound, trap, circuit_breaker, reflex, and socratic_probe with Before (30 words) and After (15 words).\n\n"
      "## 7. Cross-standard precedence hierarchy and conflict-resolution matrix\n"
      "Rank 05_attempto_controlled_english_cnl.md last across plainlanguage.gov, MIL-STD-38784B, NASA SP-7084, CC-BY-4.0, and Attempto.\n"
      "Define DANGER, WARNING, CAUTION, and NOTE, sentence case, 1,000, 15 ms, we, you, because, since, verify that, "
      "delete, component, implement, interface, option, parameter, and argument.\n"
      "| Conflict | Resolution |\n"
      "| :--- | :--- |\n"
      f"{matrix_rows_str}\n"
  )

  idx_baseline_errs = _check_index_and_agentic_rationale_expansion(
      sample_index_expanded
  )
  if idx_baseline_errs:
    errors.append(
        f"Negative falsification baseline failed for GH-156 expansion: {idx_baseline_errs}"
    )

  # GH-156 Falsification 1: Missing H2 section in 00_index_and_agentic_rationale.md
  missing_sec_idx = sample_index_expanded.replace(
      "## 4. Algorithmic sentence-splitting and compression recipes",
      "### 4. Omitted Section",
  )
  if not any(
      "missing required H2 section" in e
      for e in _check_index_and_agentic_rationale_expansion(missing_sec_idx)
  ):
    errors.append(
        "Negative falsification failed: missing H2 section in 00_index_and_agentic_rationale.md was not rejected"
    )

  # GH-156 Falsification 2: Section 5 Zero-Token Phrase Deletion table < 25 rows
  short_del_idx = re.sub(
      r"(\| `filler_phrase_\d+` \| `DELETE \(0 tokens\)` \|\n)+",
      "",
      sample_index_expanded,
  )
  if not any(
      "Section 5 Zero-Token Phrase Deletion table must have at least 25 rows" in e
      for e in _check_index_and_agentic_rationale_expansion(short_del_idx)
  ):
    errors.append(
        "Negative falsification failed: < 25 phrase deletion rows in 00_index_and_agentic_rationale.md was not rejected"
    )

  # GH-156 Falsification 3: Missing canonical phrase deletion token (it is important to note that)
  missing_phrase_idx = sample_index_expanded.replace(
      "it is important to note that", "removed_phrase_token"
  )
  if not any(
      "it is important to note that" in e
      for e in _check_index_and_agentic_rationale_expansion(missing_phrase_idx)
  ):
    errors.append(
        "Negative falsification failed: missing phrase deletion token 'it is important to note that' was not rejected"
    )

  # GH-156 Falsification 4: Missing validate_scar_candidate.py tokenization function token (mask_code_and_math_spans)
  missing_tok_fn_idx = sample_index_expanded.replace(
      "mask_code_and_math_spans", "removed_tokenizer_fn"
  )
  if not any(
      "mask_code_and_math_spans" in e
      for e in _check_index_and_agentic_rationale_expansion(missing_tok_fn_idx)
  ):
    errors.append(
        "Negative falsification failed: missing tokenization function token 'mask_code_and_math_spans' was not rejected"
    )

  # GH-156 Falsification 5: Missing worked scar/probe compression token (socratic_probe)
  missing_probe_idx = sample_index_expanded.replace(
      "socratic_probe", "removed_probe_field"
  )
  if not any(
      "socratic_probe" in e
      for e in _check_index_and_agentic_rationale_expansion(missing_probe_idx)
  ):
    errors.append(
        "Negative falsification failed: missing worked scar/probe token 'socratic_probe' was not rejected"
    )

  # GH-156 Falsification 6: Section 7 tables < 15 rows
  short_matrix_idx = re.sub(
      r"(\| `rule_\d+` \| `precedence_\d+` \|\n)+",
      "| `rule_0` | `precedence_0` |\n",
      sample_index_expanded,
  )
  if not any(
      "Section 7 Cross-Standard Conflict-Resolution Matrix tables must have at least 15 rows"
      in e
      for e in _check_index_and_agentic_rationale_expansion(short_matrix_idx)
  ):
    errors.append(
        "Negative falsification failed: < 15 Section 7 table rows in 00_index_and_agentic_rationale.md was not rejected"
    )

  # GH-156 Falsification 7: Missing conflict-resolution rule token (DANGER or sentence case)
  missing_conflict_idx = sample_index_expanded.replace(
      "DANGER", "REMOVED_TIER"
  ).replace("sentence case", "removed_casing")
  conflict_errs = _check_index_and_agentic_rationale_expansion(
      missing_conflict_idx
  )
  if not any("DANGER" in e for e in conflict_errs) or not any(
      "sentence case" in e for e in conflict_errs
  ):
    errors.append(
        "Negative falsification failed: missing conflict-resolution tokens 'DANGER' / 'sentence case' were not rejected"
    )

  return errors


class TestTechnicalEnglishContracts(unittest.TestCase):
  """Unittest wrapper for Open Technical English specification and SimpleEnglish removal invariants."""

  def test_open_technical_english_specs(self) -> None:
    """Verifies Open Technical English specs, US Federal Plain Language, and SimpleEnglish removal (GH-152)."""
    errors = validate_open_technical_english_specs()
    self.assertEqual(errors, [], "\n".join(errors))

  def test_frontloaded_simple_english_and_removed_sentence_cap(self) -> None:
    """Verifies GH-878 Simple English frontloading and removal of the 1 to 2 sentence cap."""
    frontload_files = (
        "agents/archaeology-worker.md",
        "adapters/grok/agents/archaeology-worker.md",
        "adapters/opencode/agents/archaeology-worker.md",
        "agents/adversarial-critic.md",
        "adapters/grok/agents/adversarial-critic.md",
        "adapters/opencode/agents/adversarial-critic.md",
        "skills/makeflow/references/02_archaeology_and_planning.md",
        "skills/makeflow/references/04_critic_protocol.md",
        "skills/makeflow/references/04_six_pillars_adversarial_review.md",
        "rules/AGENTS.md",
        "skills/makeflow/SKILL.md",
    )
    first_use_files = (
        "agents/archaeology-worker.md",
        "adapters/grok/agents/archaeology-worker.md",
        "adapters/opencode/agents/archaeology-worker.md",
        "agents/adversarial-critic.md",
        "adapters/grok/agents/adversarial-critic.md",
        "adapters/opencode/agents/adversarial-critic.md",
        "skills/makeflow/references/02_archaeology_and_planning.md",
        "skills/makeflow/references/04_critic_protocol.md",
        "skills/makeflow/references/04_six_pillars_adversarial_review.md",
        "rules/AGENTS.md",
    )
    cap_removed_files = (
        "rules/AGENTS.md",
        "skills/makeflow/SKILL.md",
        "skills/makeflow/references/04_six_pillars_adversarial_review.md",
        "lib/review_chat_template.py",
        "adapters/chatgpt/instructions.md",
        "adapters/grok/AGENTS.md",
        "adapters/opencode/AGENTS.md",
        "CLAUDE.md",
        ".cursorrules",
        ".cursor/rules/makeflow.mdc",
        ".github/copilot-instructions.md",
    )
    errors = []
    for rel in frontload_files:
      with open(repo_path(rel), "r", encoding="utf-8") as fh:
        text = fh.read()
      if INLINE_LANGUAGE_RULE not in text:
        errors.append(f"{rel} must frontload canonical Simple English rule verbatim")
    for rel in first_use_files:
      with open(repo_path(rel), "r", encoding="utf-8") as fh:
        text = fh.read()
      if "Define unfamiliar technical terms plainly at first use." not in text:
        errors.append(f"{rel} must include first-use technical term definition rule")
    for rel in cap_removed_files:
      with open(repo_path(rel), "r", encoding="utf-8") as fh:
        text = fh.read()
      if "1 to 2 concise sentences" in text:
        errors.append(f"{rel} must not contain '1 to 2 concise sentences' cap")
    for rel in (
        "agents/adversarial-critic.md",
        "skills/makeflow/references/04_six_pillars_adversarial_review.md",
    ):
      with open(repo_path(rel), "r", encoding="utf-8") as fh:
        text = fh.read()
      for banned in (
          "multi-sentence architectural prose",
          "thorough architectural prose",
      ):
        if banned in text:
          errors.append(f"{rel} must replace '{banned}' with Simple English guidance")
    self.assertEqual(errors, [], "\n".join(errors))


if __name__ == "__main__":
  unittest.main()
