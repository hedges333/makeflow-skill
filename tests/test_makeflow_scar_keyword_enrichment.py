"""Hermetic contract tests for enriched happy-path Makeflow scar keywords (GH-586).

Verifies that every bundled ``source = 'makeflow'`` scar across JSON source
files and ``skills/makeflow/data/scars_registry.db`` carries comprehensive,
deduplicated, failure-word-free happy-path keywords (>= 10), passes
``ScarCandidateValidator`` and ``validate_keywords()``, and recalls via SQLite
FTS5 across all 26 language directories that previously contained sparse scars.
"""

import json
import os
import pathlib
import unittest

from lib.scars.candidate import (
    ScarCandidateValidator,
    validate_keywords,
    validate_socratic_probe,
)
from lib.scars.db import query_scars
from tests.scar_contract_helpers import (
    BUNDLED_SCARS_DB,
    FORBIDDEN_KEYWORD_FAILURE_WORDS,
    fetch_all_scar_rows_readonly,
)

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MAKEFLOW_SCARS_DIR = os.path.join(
    REPO_ROOT, "skills", "makeflow", "data", "scars"
)

# Representative previously sparse (< 10 keywords) scar from each of the 26
# language directories, paired with its pre-enrichment keyword count.
REPRESENTATIVE_PREVIOUSLY_SPARSE_SCARS = (
    ("bash", "SCAR-LANG-BASH-ERR-0001", 9),
    ("c", "SCAR-LANG-C-API-0001", 5),
    ("cpp", "SCAR-LANG-CPP-API-0001", 5),
    ("csharp", "SCAR-LANG-CSHARP-ASYNC-0001", 6),
    ("dart", "SCAR-LANG-DART-ASYNC-0001", 7),
    ("dotnet", "SCAR-LANG-DOTNET-ARCH-0001", 5),
    ("elixir", "SCAR-LANG-ELIXIR-API-0001", 9),
    ("gdscript", "SCAR-LANG-GDSCRIPT-MATH-0001", 9),
    ("go", "SCAR-LANG-GO-ARCH-0001", 6),
    ("java", "SCAR-LANG-JAVA-API-0001", 5),
    ("javascript", "SCAR-LANG-JAVASCRIPT-API-0001", 6),
    ("kotlin", "SCAR-LANG-KOTLIN-API-0001", 5),
    ("lua", "SCAR-LANG-LUA-API-0001", 9),
    ("perl", "SCAR-LANG-PERL-ERR-0003", 9),
    ("php", "SCAR-LANG-PHP-API-0001", 8),
    ("postgresql", "SCAR-LANG-POSTGRESQL-CONC-0001", 7),
    ("python", "SCAR-LANG-PYTHON-API-0001", 9),
    ("r", "SCAR-LANG-R-ARCH-0001", 8),
    ("ruby", "SCAR-LANG-RUBY-ARCH-0001", 5),
    ("rust", "SCAR-LANG-RUST-API-0001", 6),
    ("scala", "SCAR-LANG-SCALA-API-0001", 5),
    ("sql", "SCAR-LANG-SQL-CONC-0001", 7),
    ("sqlite", "SCAR-LANG-SQLITE-API-0001", 5),
    ("swift", "SCAR-LANG-SWIFT-API-0001", 6),
    ("typescript", "SCAR-LANG-TYPESCRIPT-API-0001", 6),
    ("universal", "SCAR-ARCH-0009", 6),
)


class TestMakeflowScarKeywordEnrichment(unittest.TestCase):
  """Verifies comprehensive happy-path keyword enrichment across Makeflow scars (GH-586)."""

  def test_all_makeflow_scars_have_enriched_valid_happy_path_keywords(
      self,
  ) -> None:
    """Every source='makeflow' scar has >=10 deduplicated valid happy-path keywords in JSON and SQLite."""
    json_records = {}
    for json_path in sorted(pathlib.Path(MAKEFLOW_SCARS_DIR).rglob("*.json")):
      record = json.loads(json_path.read_text(encoding="utf-8"))
      json_records[record["id"]] = record

    db_rows = fetch_all_scar_rows_readonly(BUNDLED_SCARS_DB, source="makeflow")
    db_by_id = {row["id"]: row for row in db_rows}

    self.assertEqual(
        set(json_records.keys()),
        set(db_by_id.keys()),
        "JSON source files and SQLite source='makeflow' rows must match 1-to-1",
    )

    validator = ScarCandidateValidator()
    sparse_ids = []
    for scar_id, row in sorted(db_by_id.items()):
      json_keywords = json_records[scar_id]["keywords"]
      db_keywords = json.loads(row["keywords"])
      self.assertEqual(
          db_keywords,
          json_keywords,
          f"{scar_id} SQLite keywords drifted from JSON source",
      )
      self.assertEqual(validate_keywords(db_keywords, scar_id), [])
      if len(db_keywords) < 10:
        sparse_ids.append((scar_id, len(db_keywords)))

      seen_lower = set()
      for kw in db_keywords:
        kw_lower = kw.strip().lower()
        self.assertNotIn(
            kw_lower,
            seen_lower,
            f"{scar_id} contains duplicate keyword '{kw}'",
        )
        seen_lower.add(kw_lower)
        for bad_word in FORBIDDEN_KEYWORD_FAILURE_WORDS:
          self.assertNotIn(
              bad_word,
              kw_lower,
              f"{scar_id} keyword '{kw}' must stay happy-path without '{bad_word}'",
          )

      validation_row = dict(row)
      has_raw_cb = bool(
          str(validation_row.get("raw_circuit_breaker") or "").strip()
      )
      if not has_raw_cb and validation_row.get("circuit_breaker") is None:
        validation_row["circuit_breaker"] = ""
      self.assertEqual(
          validator.validate(validation_row),
          [],
          f"{scar_id} failed ScarCandidateValidator",
      )
      self.assertEqual(
          validate_socratic_probe(row["socratic_probe"], scar_id),
          [],
          f"{scar_id} failed validate_socratic_probe",
      )

    self.assertEqual(
        sparse_ids,
        [],
        f"Expected zero sparse (<10 keywords) source='makeflow' scars; found {len(sparse_ids)}: {sparse_ids[:10]}",
    )

  def test_fts5_recalls_enriched_keywords_across_all_26_languages(
      self,
  ) -> None:
    """FTS5 recalls representative previously sparse scars using newly added keywords in all 26 languages."""
    db_rows = {
        row["id"]: row
        for row in fetch_all_scar_rows_readonly(
            BUNDLED_SCARS_DB, source="makeflow"
        )
    }

    for lang, scar_id, prior_count in REPRESENTATIVE_PREVIOUSLY_SPARSE_SCARS:
      with self.subTest(language=lang, scar_id=scar_id):
        row = db_rows.get(scar_id)
        self.assertIsNotNone(row, f"Missing {scar_id} in bundled registry")
        assert row is not None
        keywords = json.loads(row["keywords"])
        self.assertGreaterEqual(
            len(keywords),
            10,
            f"{scar_id} must have >=10 enriched keywords (had {prior_count})",
        )
        new_keyword = keywords[prior_count]
        hits = query_scars(
            BUNDLED_SCARS_DB,
            query=new_keyword,
            language=lang,
            lifecycle="all",
            limit=50,
        )
        self.assertIn(
            scar_id,
            [r["id"] for r in hits],
            f"FTS5 query '{new_keyword}' (language='{lang}') failed to recall {scar_id}",
        )

  def test_negative_falsification_rejects_empty_and_failure_word_keywords(
      self,
  ) -> None:
    """Negative checks confirm validate_keywords and failure-word rules reject invalid inputs."""
    self.assertNotEqual(validate_keywords([], "SCAR-ARCH-0009"), [])
    self.assertNotEqual(
        validate_keywords(["valid phrase", "   "], "SCAR-ARCH-0009"), []
    )
    self.assertNotEqual(
        validate_keywords(["line1\nline2"], "SCAR-ARCH-0009"), []
    )
    for sample_bad in ("memory leak", "handle error", "crash recovery"):
      self.assertTrue(
          any(bw in sample_bad for bw in FORBIDDEN_KEYWORD_FAILURE_WORDS),
          f"Expected failure-word detector to flag '{sample_bad}'",
      )


if __name__ == "__main__":
  unittest.main()
