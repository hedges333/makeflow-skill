# Semgrep Automated-Scar Rules and User Rulesets

[Back to Documentation Index](index.md)

Makeflow runs Semgrep during Target 30, Target 50, and `make test-static` via `scripts/semgrep_check.py`.
Default scans run strictly offline with `--metrics=off`, `--disable-version-check`, and a minimal allowlisted environment.
You can add local rule directories, third-party packs, Semgrep Registry packs, and Semgrep Pro rules without modifying plugin files.

---

## 1. Five-Tier Rule Discovery Architecture

Makeflow resolves Semgrep rule packs across five tiers:

1. **Project-local tier (auto-discovered)**: `<workspace>/.workflow/rules/<lang>/<SCAR-ID>.yaml` (plus optional `universal/`).
   Commit this directory in your repository for project-specific or team-wide rules.
2. **User-global tier (auto-discovered)**: `<agent_plugin_data>/rules/<lang>/<SCAR-ID>.yaml` (for example `~/.gemini/antigravity-cli/plugin_data/makeflow/rules/`).
   Use this tier for personal rules shared across all your repositories.
3. **Custom configured packs and opt-in Pro/Registry rules**: `semgrep.extraRuleDirs`, `semgrep.extraConfigs`, and `semgrep.enablePro`.
   Both `extraRuleDirs` and `extraConfigs` union across user-global config, project-local `.workflow/config.json`, and `MAKEFILE_WORKFLOW_SEMGREP_*` environment variables.
4. **Bundled Tier 1 MIT rules**: `<plugin_root>/skills/makeflow/data/rules/<lang>/<SCAR-ID>.yaml` and framework-scoped `<plugin_root>/skills/makeflow/data/rules/frameworks/<fw>/<SCAR-FW-...>.yaml`.
5. **Active Scar Pack rules (opt-in)**: `<pack-dir>/rules/` from active matching Scar Packs configured under `packs.*` or `.workflow/state/ticket_packs.json`.

Auto-discovered tiers (`.workflow/rules/` and `<agent_plugin_data>/rules/`) load automatically when present and skip quietly when absent.
Configured paths in `semgrep.extraRuleDirs` and local entries in `semgrep.extraConfigs` fail closed with status `ERROR` if any path does not exist on disk.
Active Scar Packs honor per-pack and global `packs.enforcement`: `"strict"` fails closed on `ERROR`-severity pack findings, while `"advisory"` (and non-`ERROR` strict findings) report without blocking progression.
Inactive, language-mismatched, or `includePaths`-excluded packs contribute zero Semgrep rules.

---

## 2. Language-Safe Scoping and Cross-Language Protection

Semgrep applies rules using two mechanisms inside YAML rule definitions:

- **`languages:`**: Language-specific rules (such as `languages: [python]` or `languages: [javascript, typescript]`) run only on files matched by that language parser.
- **`paths.include` and `paths.exclude`**: Glob filters restrict which files or directories a rule scans.
- **Language-agnostic rules (`languages: [generic]` and `languages: [regex]`)**: Generic and regex rules do not bind to one programming language AST.
  Without `paths.include`, they can match any text file in the scan target.

To keep polyglot scans fast and prevent cross-language misapplication, Makeflow scopes rule packs before launching Semgrep:

1. **Detect active target languages**: Makeflow scans target paths for programming languages.
   For external packs, it also detects config and IaC markers (`dockerfile`, `terraform`, `hcl`, `yaml`, `json`, `html`, `xml`, `toml`, and `solidity`).
2. **Expand superset languages**: Superset languages include base language rules automatically (`typescript` includes `javascript`, and `cpp` includes `c`).
3. **Prune disjoint language directories**: In language-partitioned external packs, Makeflow selects only subdirectories matching detected languages plus `generic/` or `universal/`.
   Subdirectories for absent languages (such as `java/` or `go/` in a Python repository) are never walked or loaded.
4. **Filter flat custom YAML files and skip non-rule YAML**: Makeflow inspects top-level `rules:` blocks in custom directories and single YAML files.
   Non-Semgrep YAML files (such as GitHub Actions workflows or GitLab `mappings/` files) are skipped.
   Rule files targeting only languages absent from the scan target are excluded so language-A rules never load for language-B targets.
5. **Scope language-agnostic rules cleanly**: Place Makeflow language-agnostic rules under `universal/` with `languages: [generic]` or `languages: [regex]`.
   Add `paths.include` when targeting specific file types such as `*.env` or `Dockerfile*`.

### Framework-Scoped Bundled Rules (`rules/frameworks/<fw>/`)

Makeflow keeps framework rules isolated from plain language directories under `skills/makeflow/data/rules/frameworks/<fw>/<SCAR-FW-...>.yaml`:

1. **Manifest-Driven Mounting**: `run_semgrep_scan()` calls `detect_stack()` from `lib/stack_detect.py` and mounts `rules/frameworks/<fw>/` strictly when matching framework manifests exist and target files match a parent language. Plain language repositories mount zero framework rules.
2. **Explicit CLI Override**: Pass `--frameworks react,nextjs` (repeatable or comma-separated) to `scripts/semgrep_check.py` to force specific framework rule packs. `SemgrepRunResult.frameworks`, `--json` output, and `make test-static` diagnostics report active frameworks.
3. **Strict Rule Validation and Fixture Isolation**: Run `scripts/semgrep_check.py --validate-rules --strict` to verify `metadata.license: MIT`, `VALID_SCAR_FRAMEWORKS`, `FRAMEWORK_PARENT_LANGUAGES`, and bidirectional `enforced_by` parity. Subdirectories matching `PACK_NON_RULE_DIRS` (`fixtures/`, `tests/`, `test/`) hold positive and negative test fixtures and stay excluded from live scans.
4. **Authoring Rule (`D < N * C`)**: For `#786` framework tickets, ship a Semgrep rule only for deterministic, low-noise AST traps that pass `D < N * C`. Link each rule via `enforced_by: "semgrep:skills/makeflow/data/rules/frameworks/<fw>/<SCAR-FW-...>.yaml"` and rebuild `skills/makeflow/data/scars_registry.db` with `make build-scars`. See [Frameworks Support](frameworks.md).

---

## 3. Standard Rule Layouts and Installation Sources

Makeflow supports every standard Semgrep rule pack layout and installation source.

### Semgrep Community Edition (`semgrep/semgrep-rules`)

Clone the open-source Semgrep Community Edition rules repository locally:

```bash
git clone https://github.com/semgrep/semgrep-rules.git ~/semgrep-rules
```

Layout: language-partitioned directories (`python/`, `javascript/`, `go/`, `generic/`, `dockerfile/`, `terraform/`, and others).
Add `"~/semgrep-rules"` to `semgrep.extraRuleDirs`.
Makeflow selects only subdirectories matching languages detected in your repository.

### Semgrep Registry (Online Packs or Offline Exported YAML)

You can use Semgrep Registry rulesets in two ways:

1. **Offline local export (recommended for zero-network builds)**:
   Export any `p/` ruleset or `r/` rule to a local YAML file and add its directory to `semgrep.extraRuleDirs`:
   ```bash
   mkdir -p ~/.semgrep/rules
   curl -fsSL https://semgrep.dev/c/p/security-audit -o ~/.semgrep/rules/security-audit.yaml
   ```
   You can also point `semgrep.extraRuleDirs` to `~/.semgrep/cache` if Semgrep CLI already cached downloaded bundles locally.
2. **Opt-in online Registry packs (`semgrep.extraConfigs`)**:
   Add Registry identifiers (`p/security-audit`, `p/owasp-top-ten`, `r/python.lang.security`, `auto`, or HTTPS URLs) to `semgrep.extraConfigs`.
   Makeflow keeps network traffic off by default.
   It forwards `SEMGREP_APP_TOKEN` only when `extraConfigs` holds a remote pack or `enablePro` is `true`.

### Paid Semgrep Pro Rules and Semgrep Pro Engine

Teams with a Semgrep Pro license can run local or Registry Pro rules with interfile analysis:

1. Authenticate with `semgrep login` (saved in `~/.semgrep/settings.yml`) or export `SEMGREP_APP_TOKEN`.
2. Set `"enablePro": true` under `"semgrep"` (or `MAKEFILE_WORKFLOW_SEMGREP_ENABLE_PRO=true`).
3. Add any local Pro rule directory to `semgrep.extraRuleDirs` or Registry/Pro pack to `semgrep.extraConfigs`.

When `enablePro` is `true`, Makeflow passes `--pro` to `semgrep scan`.
It also forwards `SEMGREP_APP_TOKEN` and `SEMGREP_SETTINGS_FILE` inside the allowlisted subprocess environment.

### Third-Party Rule Packs

Makeflow supports third-party and enterprise SAST rule repositories out of the box:

- **Trail of Bits (`trailofbits/semgrep-rules`)**: Language-partitioned directories (`go/`, `solidity/`, `python/`, and others). Add the cloned directory to `semgrep.extraRuleDirs`.
- **GitLab SAST Rules (`sast-rules`)**: Uses `rules/<license>/<lang>/` (for example `rules/mitl/python/` and `rules/lgpl/go/`) plus a non-rule `mappings/` folder. Makeflow automatically skips `mappings/` and selects matching language subdirectories under `rules/<license>/`.
- **OWASP and Custom Team Repositories**: Supports language-partitioned directories, flat directories of `*.yaml` / `*.yml` files (such as `<workspace>/.semgrep/`), or individual YAML rule files.

---

## 4. Configuration Example and Environment Overrides

Configure `semgrep` in `<agent_plugin_data>/config.json` (user-global) and `<workspace>/.workflow/config.json` (project-local).
Paths support `{workspace}`, `{agent_data}`, `{plugin_root}`, `~`, and workspace-relative paths.

```json
{
  "semgrep": {
    "extraRuleDirs": [
      "~/semgrep-rules",
      "~/dev/trailofbits-semgrep-rules",
      ".semgrep"
    ],
    "extraConfigs": [
      "p/security-audit"
    ],
    "enablePro": false,
    "jobs": "auto",
    "maxConcurrentRuns": "auto",
    "ruleTimeoutSeconds": 30.0,
    "lockWaitSeconds": 180.0
  }
}
```

### Host-Wide Concurrency Budgeting (`pools/semgrep`)

Makeflow bounds Semgrep CPU usage across concurrent sessions using `detect_available_cpus()` (`C`) and an atomic `os.mkdir` pool under `~/.workflow/locks/pools/semgrep/` (honoring `WORKFLOW_LOCK_DIR`):

- `semgrep.jobs`: Sets `-j` for repository scans (`"auto"` default computes `min(4, max(1, C // 2))`). Rule validation and small scans (`<= 4` files) always force `-j 1`.
- `semgrep.maxConcurrentRuns`: Sizes the `pools/semgrep` host semaphore (`"auto"` default computes `max(1, min(2, C // 8))`). Total host Semgrep threads stay capped at `max(1, min(8, C // 2))`.
- `semgrep.ruleTimeoutSeconds`: Passes `--timeout` explicitly (default `30.0` seconds instead of Semgrep's 5-second default).
- `semgrep.lockWaitSeconds`: Bounds slot wait time (default `180.0` seconds) and reports active holder PIDs and workspaces on timeout.

Each Semgrep scan and rule-validation run launches `semgrep` via `subprocess.Popen` under a scoped main-thread `SignalTrap`.
On `SIGTERM` or `SIGINT`, Makeflow terminates and reaps the child process with `SIGKILL` escalation before releasing the `pools/semgrep` slot.
Makeflow restores prior OS `SIGINT` and `SIGTERM` handlers when each run returns.

Environment variable overrides:

- `MAKEFILE_WORKFLOW_SEMGREP_EXTRA_RULE_DIRS`: Comma-separated local rule directories or YAML files (unioned with config files).
- `MAKEFILE_WORKFLOW_SEMGREP_EXTRA_CONFIGS`: Comma-separated Registry packs or local config paths (unioned with config files).
- `MAKEFILE_WORKFLOW_SEMGREP_ENABLE_PRO`: Set to `true` or `1` to enable `--pro` (overrides scalar config value).
- `MAKEFLOW_SEMGREP_JOBS`: Overrides `semgrep.jobs` (`"auto"` or positive integer).
- `MAKEFLOW_SEMGREP_MAX_CONCURRENT`: Overrides `semgrep.maxConcurrentRuns` (`"auto"` or positive integer).
- `MAKEFLOW_SEMGREP_RULE_TIMEOUT`: Overrides `semgrep.ruleTimeoutSeconds` (positive number of seconds).
- `MAKEFLOW_SEMGREP_LOCK_WAIT`: Overrides `semgrep.lockWaitSeconds` (non-negative number of seconds).

---

## 5. Automatic System Semgrep Library Detection

Makeflow includes `scripts/discover_semgrep_rules.py` to locate Semgrep rule libraries already installed on your machine.
It searches `~/.semgrep/cache`, `~/.semgrep/rules`, XDG Semgrep paths, and `SEMGREP_RULES_DIR`.
It also probes common home checkouts (`~/semgrep-rules`, `~/dev/sast-rules`, `~/dev/trailofbits-semgrep-rules`), system share directories (`/usr/local/share/semgrep`, `/usr/share/semgrep`, `/opt/semgrep`, `/opt/homebrew/share/semgrep`), and workspace `.semgrep` folders.

### Chat Trigger Workflow

Ask your coding agent in plain chat:

> `"Please add my semgrep libraries to makeflow-skill config"`

The agent runs:

```bash
python3 scripts/discover_semgrep_rules.py --json
```

It prints every discovered library (path, source, layout, rule count, and languages) in chat.
Then it prompts you with `ask_question` to choose which libraries to add and whether to save them to:

- Project-local `<workspace>/.workflow/config.json` (`--scope project-local`)
- User-global `<agent_plugin_data>/config.json` (for example `~/.gemini/antigravity-cli/plugin_data/makeflow/config.json`, `--scope user-global`)
- Both (`--scope both`)

The agent then runs `scripts/discover_semgrep_rules.py --add <path> --scope <scope>` to update the chosen JSON file atomically without overwriting existing keys.

---

## 6. Target 90 Interactive Scar Rule Authoring

At Target 90, you can convert active project, user, or custom scars into validated Semgrep rules via `scripts/scar_miner.py`:

- Run `python3 scripts/scar_miner.py automate-plan --tier project --workspace . --id <SCAR-ID>` to inspect format choices and resolved rule paths.
- Run `python3 scripts/scar_miner.py author-rule --tier <scar-tier> --rule-tier <project|user|custom> --id <SCAR-ID> --language <lang> --pattern <expr>` (or `--rule-yaml <path>`). It validates YAML and offline `semgrep scan` compilation, writes the rule file atomically, and updates the scar to `automated` or `hybrid`. Pass `--register-config-scope` for custom directories to update `semgrep.extraRuleDirs`.
- Run `python3 scripts/scar_miner.py upstream-submit --preview --semgrep-rule <path>` (then `--approved` after review) to contribute a scrubbed MIT rule upstream.

---

## 7. Licensing Boundaries

- Makeflow bundles only original **MIT-licensed** Semgrep rules under `skills/makeflow/data/rules/`.
- Makeflow invokes `semgrep` strictly as an external user-installed CLI subprocess and never bundles or links the Semgrep engine.
- Third-party, LGPL, Semgrep Registry, and paid Semgrep Pro rules remain user-installed outside the Makeflow package.
  Makeflow loads them only through opt-in local configuration.
- When `semgrep` is absent, `workflow_query_scars` keeps `semgrep:` automated scars active as prose so safety rules never disappear silently.

Read [Configuration and Custom Models](configuration.md), [Scar Packs and Compliance Guide](scar-packs.md), and [Polyglot Support](polyglot.md) for related settings.
