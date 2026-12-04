# Syncing and Maintaining Synthetic Scars

[Back to Documentation Index](index.md)

Update `skills/makeflow/data/scars_registry.db` with the three maintainer targets and `make install`.

## Quick Run

```bash
make sync-scars
make import-scars MODEL=gemini-4-hydrogen-high WORKERS=8
make probe-scars MODEL=gemini-4-neon-high WORKERS=6
make test-sync-scars test-scar-candidate
make install
```

Run `agy models` to list valid `MODEL` identifiers for `agy` (Antigravity CLI).

## Steps

1. **`make sync-scars`** (`scripts/sync_synthetic_scars.py`): Fetches `https://syntheticscars.org/registry.json` and updates changed `ss_id` rows in place. It inserts unseen scars, keeps `source = 'makeflow'` rows untouched, and prints counts.
2. **`make import-scars`** (`scripts/import_synthetic_scars.py`): Runs `agy --agent synthetic-scar-importer ... --print=<prompt>` for one scar per call. It validates Simple English with `ScarCandidateValidator` and happy-path `keywords` with `validate_keywords()`, preserves those keywords during enrichment, and commits on the main thread without touching `socratic_probe`.
3. **`make probe-scars`** (`scripts/write_scar_probes.py`): Runs `agy --agent socratic-probe-writer ... --print=<prompt>` for one scar per call. It validates `socratic_probe` with `validate_socratic_probe()`, enriches metadata, and commits on the main thread.
4. **`make test-sync-scars test-scar-candidate` and `make install`**: Verifies the scar suites, validates the plugin, and installs updates into `~/.gemini/config/plugins/makeflow`.

## Options and Safety

- Pass `MODEL=<name>` (`--model <name>`) to select an `agy` model.
- Pass `WORKERS=<n>` (`--workers <n>`) to run up to `n` parallel single-scar calls (default `1`).
- Pass `TIMEOUT=<sec>` (`--timeout <sec>`) to set the per-call timeout in seconds (default `120`).
- Pass `MAX_RETRIES=<n>` (`--max-retries <n>`) to set retries per scar for validation or transient errors (default `2`).
- Pass `MAX_ERRORS=<n>` (`--max-errors <n>`) to set the consecutive transient error limit before aborting (default `5`).
- Pass `VERBOSE=1` (`--verbose`) to write buffered per-scar attempt traces to `stderr` without interleaving.
- Pass `PRINT_RESULT=1` (`--print-result`) to print each committed scar row as formatted JSON to `stdout`.
- Transient errors include timeouts, rate limits, network errors, and 5xx exits.
- Both scripts retry transient errors per scar up to `MAX_RETRIES` times.
- A circuit breaker stops a batch after repeated consecutive failures.
- If consecutive transient failures reach `MAX_ERRORS`, the script stops unstarted scars and drains active workers.
- Each committed scar resets the consecutive transient error counter to zero.
- Fatal launch, flag, model, and auth errors fail fast with zero retries.
- If you press `Ctrl+C`, the script sends `SIGTERM` to active workers. It preserves committed rows and rebuilds `scars_fts` (the SQLite search index).

## Vetting Scars in `agy`

A scar vetting session reviews unvetted rows in `skills/makeflow/data/scars_registry.db` before release.
Curation flags track review decisions in the SQLite database. `vetted = 1` marks a reviewed scar, and `active = 0` hides an ignored scar. `override = 1` keeps custom local prose, and `override_notes` explains why an override exists.
Populate `override_notes` only when `override = 1`.
If upstream changes a scar, `make sync-scars` resets flags to force re-vetting while preserving `override_notes`.

1. Run `make sync-scars`, `make import-scars`, and `make probe-scars` first.
2. Start an interactive `agy` session inside this repository.
3. Paste the vetting prompt below into `agy`.
4. For each unvetted scar, keep it (`vetted = 1`) or ignore it (`vetted = 1, active = 0`). To revise prose, set `vetted = 1, override = 1, override_notes = '<reason>'`.
5. After vetting finishes, rebuild `scars_fts`, update `meta.db_size_bytes`, and run `make test-sync-scars test-scar-candidate`.

### Copy-Paste Vetting Prompt

```text
Start an interactive scar vetting session on skills/makeflow/data/scars_registry.db.
List scars where vetted = 0 ordered by id ASC in batches of 5.
For each scar, show id, ss_id, title, override_notes (if present), wound, trap, circuit_breaker, reflex, and socratic_probe.
Wait for my decision on each scar:
- approve: set vetted = 1 (clear override_notes to NULL if a prior override is no longer needed)
- rewrite: update Simple English prose, validate with ScarCandidateValidator and validate_socratic_probe, set vetted = 1, override = 1, and record a concise reason in override_notes
- ignore: set vetted = 1, active = 0
Keep source, ss_id, raw_* fields, and raw_hash unchanged.
After updates, run enrich_scars_cursor on changed IDs, rebuild scars_fts with populate_scars_fts, vacuum, and call update_db_size_meta.
```
