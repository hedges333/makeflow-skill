# Makefile Workflow Plugin Management

MKFILE_DIR := $(abspath $(dir $(lastword $(MAKEFILE_LIST))))
LIB_DIR := $(MKFILE_DIR)/lib
SCRIPTS_DIR := $(MKFILE_DIR)/scripts
MCP_DIR := $(MKFILE_DIR)/mcp
TESTS_DIR := $(MKFILE_DIR)/tests
PLUGIN_NAME = makeflow
INSTALL_DIR = $(HOME)/.gemini/config/plugins/$(PLUGIN_NAME)
PYTHON ?= python3
JOBS ?= auto
SHARD ?=
TIMINGS ?=
TIMINGS_FILE ?= $(TESTS_DIR)/test_timings.json
SKIP_SEMGREP_RULE_VALIDATE ?= 0
TEST_ENV := env -u MAKEFLAGS -u MFLAGS -u GNUMAKEFLAGS -u MAKEOVERRIDES -u SHARD -u TIMINGS -u TIMINGS_FILE MAKEFLOW_DISABLE_TERMINAL_TITLE=1 MAKEFLOW_DISABLE_ALERTS=1 GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1
VENV_DIR ?= $(MKFILE_DIR)/.venv
VENV_REQUIREMENTS ?= $(MKFILE_DIR)/requirements-dev.txt
VENV_PYTHON := $(if $(and $(wildcard $(VENV_DIR)/bin/semgrep),$(wildcard $(VENV_DIR)/bin/python)),$(VENV_DIR)/bin/python,$(PYTHON))
REPO_ROOT ?= $(MKFILE_DIR)
TICKET ?=
PLUGIN_RUNTIME_PATHS := plugin.json hooks.json mcp_config.json default_config.json LICENSE README.md assets agents lib mcp packs rules skills scripts
PLUGIN_STAGE_EXCLUDES := --exclude=__pycache__ --exclude='*.py[cod]' --exclude='*$$py.class' --exclude=.DS_Store
HOOKS_TEST_MODULES := test_hooks.py test_hooks_pre_tool_guard.py test_hooks_git_guards.py test_hooks_session_and_cli.py
SEMGREP_TEST_MODULES := test_semgrep_graduated_scars.py test_semgrep_rules_and_fallback.py test_semgrep_makefile_and_runtime.py test_semgrep_user_rules.py

define STAGE_TO_DIR
( \
	stage_tmp=$$(mktemp -d) || exit $$?; \
	trap 'rm -rf "$$stage_tmp"' EXIT; \
	tar -C "$(1)" $(PLUGIN_STAGE_EXCLUDES) -cf "$$stage_tmp/plugin.tar" $(PLUGIN_RUNTIME_PATHS) && \
	rm -rf "$(2)" && \
	mkdir -p "$(2)" && \
	tar -xf "$$stage_tmp/plugin.tar" -C "$(2)"; \
)
endef

.PHONY: all validate install uninstall install-opencode uninstall-opencode setup-venv setup-hooks test _test-body test-shard update-test-timings test-static ast-lint semgrep-check test-semgrep test-ast-scrub test-safe-copy test-env-preflight test-signal-trap test-mcp test-sync-scars sync-scars build-scars test-scar-candidate test-manage-scars check-pack-freshness test-scar-packs check-doc-refs test-doc-refs test-compat test-compat-cwd test-opencode test-base-script test-terminal-title test-hooks test-reflex test-tdd-guard test-workspace-mutex test-commit-msg test-interpreter-invocation test-local-tickets test-changelog test-history-ledger docs docs-check test-docs check-plugin-files check-skill-budget check-agents-budget check-intake release-intake help

all: test

help:
	@echo "Available commands:"
	@echo "  make validate           - Check Semgrep scar rules and plugin manifest, skills, agents, and rules with agy"
	@echo "  make setup-venv         - Create .venv and install ruff and semgrep for static analysis"
	@echo "  make setup-hooks        - Configure Git core.hooksPath to .githooks"
	@echo "  make test               - Run all automated test suites in parallel (JOBS=auto|N) and plugin structure gates"
	@echo "  make test-shard         - Run parallel test discovery shard (SHARD=i/N TIMINGS=10) without static or doc gates"
	@echo "  make update-test-timings - Run full parallel test suite and refresh tests/test_timings.json baseline"
	@echo "  make test-static        - Run pre-flight structural static analysis and Semgrep scar checks"
	@echo "  make semgrep-check      - Validate MIT Semgrep scar rules and run offline Semgrep checks"
	@echo "  make test-semgrep       - Test Semgrep automated-scar infrastructure and optional-tool UX (GH-525)"
	@echo "  make test-safe-copy     - Test safe cross-user file promotion (SCAR-SYS-0005)"
	@echo "  make test-env-preflight - Test native runtime environment path pre-flight (SCAR-SYS-0006)"
	@echo "  make test-signal-trap   - Test POSIX signal trapping and worker cleanup (SCAR-SYS-0007)"
	@echo "  make test-mcp           - Test Model Context Protocol (MCP) server over stdio"
	@echo "  make test-sync-scars    - Test synthetic scars SQLite sync, query, and maintenance CLI"
	@echo "  make test-scar-candidate - Test synthetic scar candidate validator (GH-146)"
	@echo "  make test-manage-scars  - Test user-local and project-local scar DB manager CLI (GH-191)"
	@echo "  make check-pack-freshness - Run zero-LLM upstream watchlist freshness checks on Scar Packs (PACK_DIRS=...)"
	@echo "  make test-scar-packs    - Test Scar Pack CLI, freshness engine, template pack, and docs (GH-683)"
	@echo "  make check-doc-refs     - Sync, compile SQLite, probe upstream doc references, and print freshness report (GH-830)"
	@echo "  make test-doc-refs      - Test documentation reference freshness tracker, SQLite store, and CLI (GH-830)"
	@echo "  make sync-scars         - Sync public synthetic scars registry into upstream JSON and bundled SQLite"
	@echo "  make build-scars        - Validate and compile skills/makeflow/data/scars/**/*.json and scars_upstream/**/*.json into scars_registry.db"
	@echo "  make test-compat        - Check Claude, Codex, Cursor, Copilot, ChatGPT, and OpenCode adapters"
	@echo "  make test-compat-cwd    - Test arbitrary CWD subprocess timeout (GH-62)"
	@echo "  make test-opencode      - Test native OpenCode plugin, guards, adapters, and installer (GH-480)"
	@echo "  make test-base-script   - Test BaseScript execution lifecycle (SCAR-ARCH-0005)"
	@echo "  make test-hooks         - Test SessionStart and PreToolUse hook scripts"
	@echo "  make test-reflex        - Test Vector 4 Reflex emitter and workflow gates (SCAR-ARCH-0006)"
	@echo "  make test-tdd-guard     - Test cryptographically anchored TDD receipts (SCAR-TEST-0012)"
	@echo "  make test-workspace-mutex - Test multi-workspace mutual exclusion (SCAR-SYS-0008)"
	@echo "  make test-commit-msg    - Test Conventional Commits formatter and validator (GH-112)"
	@echo "  make test-interpreter-invocation - Test explicit runtime interpreter invocation (SCAR-SH-0001)"
	@echo "  make test-local-tickets - Test local ticket store and CLI (GH-124, GH-197)"
	@echo "  make test-changelog     - Test Target 90 changelog bullet formatter and validator (GH-228)"
	@echo "  make test-history-ledger - Test Target 90 request history ledger CLI helper (GH-594)"
	@echo "  make docs               - Generate docs/api/ Markdown API reference via scripts/generate_docs.py"
	@echo "  make docs-check         - Verify docs/api/ parity, public PEP 257 docstrings, and Markdown links"
	@echo "  make test-docs          - Test AST API doc generator, docstring auditor, link checker, and docs accuracy"
	@echo "  make check-plugin-files - Check required plugin manifests and core skill files"
	@echo "  make check-skill-budget - Check SKILL.md context size ceiling (SCAR-PROC-0099)"
	@echo "  make check-agents-budget - Check rules/AGENTS.md 24000-byte ceiling (SCAR-DOC-0016)"
	@echo "  make install            - Install plugin into ~/.gemini/config/plugins/$(PLUGIN_NAME)"
	@echo "  make uninstall          - Remove plugin from ~/.gemini/config/plugins/$(PLUGIN_NAME)"
	@echo "  make install-opencode   - Install Makeflow natively into ~/.config/opencode/"
	@echo "  make uninstall-opencode - Remove Makeflow from ~/.config/opencode/ preserving user data"

validate:
	@if command -v agy >/dev/null 2>&1; then \
		echo "Checking plugin with agy..."; \
		STAGE_DIR=$$(mktemp -d) || exit $$?; \
		trap 'rm -rf "$$STAGE_DIR"' EXIT; \
		$(call STAGE_TO_DIR,$(MKFILE_DIR),$$STAGE_DIR/$(PLUGIN_NAME)) || exit $$?; \
		agy plugin validate "$$STAGE_DIR/$(PLUGIN_NAME)" --strict || { \
			$(PYTHON) "$(SCRIPTS_DIR)/emit_reflex.py" \
				--scar-id DOC-0016 \
				--code PLUGIN_MANIFEST_VALIDATION_FAILED \
				--trigger "agy plugin validate $$STAGE_DIR/$(PLUGIN_NAME) --strict failed." \
				--rejected "Shipping invalid plugin manifests, agent frontmatter, or skill metadata." \
				--reflex "Inspect agy validation errors above, fix manifest or frontmatter fields, and re-run make validate."; \
			exit 2; \
		}; \
	else \
		echo "agy CLI not found in PATH. Skipping CLI check."; \
	fi
	@if [ "$(SKIP_SEMGREP_RULE_VALIDATE)" != "1" ]; then \
		$(VENV_PYTHON) "$(SCRIPTS_DIR)/semgrep_check.py" --validate-rules --strict --repo-root "$(MKFILE_DIR)"; \
	fi

check-plugin-files:
	@$(PYTHON) "$(SCRIPTS_DIR)/workflow_gates.py" --repo-root "$(REPO_ROOT)" plugin-files

check-skill-budget:
	@$(PYTHON) "$(SCRIPTS_DIR)/workflow_gates.py" --repo-root "$(REPO_ROOT)" skill-budget

check-agents-budget:
	@$(PYTHON) "$(SCRIPTS_DIR)/workflow_gates.py" --repo-root "$(REPO_ROOT)" agents-budget

ast-lint:
	@echo "Running structural AST scrubber..."
	@$(PYTHON) "$(SCRIPTS_DIR)/ast_scrub.py" --src-dir "$(LIB_DIR)" --strict || (rc=$$?; $(PYTHON) "$(SCRIPTS_DIR)/workflow_gates.py" --repo-root "$(REPO_ROOT)" disarm-autopilot --reason "ast-lint failed (exit $$rc)" >/dev/null 2>&1 || true; exit $$rc)
	@$(PYTHON) "$(SCRIPTS_DIR)/ast_scrub.py" --src-dir "$(SCRIPTS_DIR)" --strict || (rc=$$?; $(PYTHON) "$(SCRIPTS_DIR)/workflow_gates.py" --repo-root "$(REPO_ROOT)" disarm-autopilot --reason "ast-lint failed (exit $$rc)" >/dev/null 2>&1 || true; exit $$rc)
	@$(PYTHON) "$(SCRIPTS_DIR)/ast_scrub.py" --src-dir "$(MCP_DIR)" --strict || (rc=$$?; $(PYTHON) "$(SCRIPTS_DIR)/workflow_gates.py" --repo-root "$(REPO_ROOT)" disarm-autopilot --reason "ast-lint failed (exit $$rc)" >/dev/null 2>&1 || true; exit $$rc)
	@$(PYTHON) "$(SCRIPTS_DIR)/ast_scrub.py" --src-dir "$(TESTS_DIR)" --strict || (rc=$$?; $(PYTHON) "$(SCRIPTS_DIR)/workflow_gates.py" --repo-root "$(REPO_ROOT)" disarm-autopilot --reason "ast-lint failed (exit $$rc)" >/dev/null 2>&1 || true; exit $$rc)

check-intake:
	@$(PYTHON) "$(SCRIPTS_DIR)/workflow_gates.py" --repo-root "$(REPO_ROOT)" intake $(if $(TICKET),--ticket $(TICKET),)

release-intake:
	@$(PYTHON) "$(SCRIPTS_DIR)/workflow_gates.py" --repo-root "$(REPO_ROOT)" release-intake $(if $(TICKET),--ticket $(TICKET),)

semgrep-check:
	@echo "Validating Makeflow MIT Semgrep scar rules and running offline checks..."
	@$(VENV_PYTHON) "$(SCRIPTS_DIR)/semgrep_check.py" --validate-rules --strict --repo-root "$(MKFILE_DIR)" || (rc=$$?; $(PYTHON) "$(SCRIPTS_DIR)/workflow_gates.py" --repo-root "$(REPO_ROOT)" disarm-autopilot --reason "semgrep-check failed (exit $$rc)" >/dev/null 2>&1 || true; exit $$rc)
	@$(VENV_PYTHON) "$(SCRIPTS_DIR)/semgrep_check.py" --repo-root "$(REPO_ROOT)" --strict || (rc=$$?; $(PYTHON) "$(SCRIPTS_DIR)/workflow_gates.py" --repo-root "$(REPO_ROOT)" disarm-autopilot --reason "semgrep-check failed (exit $$rc)" >/dev/null 2>&1 || true; exit $$rc)

test-static: ast-lint semgrep-check
	@echo "Running pre-flight structural static analysis..."
	@$(PYTHON) "$(SCRIPTS_DIR)/static_check.py" || ($(PYTHON) "$(SCRIPTS_DIR)/workflow_gates.py" --repo-root "$(REPO_ROOT)" disarm-autopilot --reason "static_check.py failed" >/dev/null 2>&1 || true; $(PYTHON) "$(SCRIPTS_DIR)/emit_reflex.py" \
		--scar-id TEST-0010 \
		--code STATIC_CHECK_FAILED \
		--trigger "scripts/static_check.py reported Python syntax or undefined-symbol errors." \
		--rejected "Running functional suites before structural static checks pass." \
		--reflex "Fix reported syntax or symbol errors and re-run make test-static.")
	@$(TEST_ENV) $(PYTHON) "$(MKFILE_DIR)/tests/test_static_analysis.py" || ($(PYTHON) "$(SCRIPTS_DIR)/workflow_gates.py" --repo-root "$(REPO_ROOT)" disarm-autopilot --reason "test_static_analysis.py failed" >/dev/null 2>&1 || true; $(PYTHON) "$(SCRIPTS_DIR)/emit_reflex.py" \
		--scar-id TEST-0010 \
		--code STATIC_ANALYSIS_SUITE_FAILED \
		--trigger "tests/test_static_analysis.py failed." \
		--rejected "Proceeding when pre-flight static analysis tests fail." \
		--reflex "Run $(PYTHON) tests/test_static_analysis.py directly, fix the regression, and re-run make test-static.")

test-safe-copy:
	@echo "Testing safe cross-user file promotion..."
	@$(TEST_ENV) $(PYTHON) "$(TESTS_DIR)/test_safe_copy.py" || $(PYTHON) "$(SCRIPTS_DIR)/emit_reflex.py" \
		--scar-id SYS-0005 \
		--code SAFE_COPY_SUITE_FAILED \
		--trigger "tests/test_safe_copy.py failed." \
		--rejected "Using metadata-copying primitives across user boundaries." \
		--reflex "Inspect lib/safe_copy.py stream-copy semantics with shutil.copyfile and re-run make test-safe-copy."

test-env-preflight:
	@echo "Testing native runtime environment path pre-flight..."
	@$(TEST_ENV) $(PYTHON) "$(TESTS_DIR)/test_env_preflight.py" -v || $(PYTHON) "$(SCRIPTS_DIR)/emit_reflex.py" \
		--scar-id SYS-0006 \
		--code ENV_PREFLIGHT_SUITE_FAILED \
		--trigger "tests/test_env_preflight.py failed." \
		--rejected "Launching runtimes without writable TMPDIR fallback checks." \
		--reflex "Inspect lib/env_preflight.py validate_runtime_path logic and re-run make test-env-preflight."

test-signal-trap:
	@echo "Testing POSIX signal trapping and worker cleanup..."
	@$(TEST_ENV) $(PYTHON) "$(TESTS_DIR)/test_signal_trap.py" -v || $(PYTHON) "$(SCRIPTS_DIR)/emit_reflex.py" \
		--scar-id SYS-0007 \
		--code SIGNAL_TRAP_SUITE_FAILED \
		--trigger "tests/test_signal_trap.py failed." \
		--rejected "Leaving worker lockfiles or signal handlers unrestored on exit." \
		--reflex "Inspect SignalTrap LIFO cleanup and lockfile unlinking in lib/signal_trap.py and re-run make test-signal-trap."

test-mcp:
	@echo "Testing MCP server JSON-RPC protocol..."
	@$(TEST_ENV) $(PYTHON) -m unittest discover -s "$(TESTS_DIR)" -p "test_mcp_server.py" -v -f || $(PYTHON) "$(SCRIPTS_DIR)/emit_reflex.py" \
		--scar-id GIT-0025 \
		--code MCP_SERVER_SUITE_FAILED \
		--trigger "tests/test_mcp_server.py failed." \
		--rejected "Breaking MCP state transition, tree check, or safety guard contracts." \
		--reflex "Run $(PYTHON) -m unittest -v -f tests/test_mcp_server.py, inspect failing JSON-RPC case, and fix mcp/server.py."

test-sync-scars:
	@echo "Testing synthetic scars SQLite sync, query, and maintenance CLI..."
	@$(TEST_ENV) $(PYTHON) -m unittest -v "$(TESTS_DIR)/test_sync_synthetic_scars.py" "$(TESTS_DIR)/test_scar_maintenance.py" || $(PYTHON) "$(SCRIPTS_DIR)/emit_reflex.py" \
		--scar-id ARCH-0005 \
		--code SCARS_SYNC_SUITE_FAILED \
		--trigger "tests/test_sync_synthetic_scars.py or tests/test_scar_maintenance.py failed." \
		--rejected "Failing synthetic scars synchronization, FTS5 indexing, query, or maintenance CLI tests." \
		--reflex "Run $(PYTHON) -m unittest -v tests/test_sync_synthetic_scars.py tests/test_scar_maintenance.py, fix failing tests, and re-run make test-sync-scars."

sync-scars:
	@echo "Syncing public synthetic scars registry into upstream JSON and bundled package database..."
	@mkdir -p "$(REPO_ROOT)/skills/makeflow/data"
	@$(PYTHON) "$(SCRIPTS_DIR)/sync_synthetic_scars.py" --db-path "$(REPO_ROOT)/skills/makeflow/data/scars_registry.db" --upstream-dir "$(REPO_ROOT)/skills/makeflow/data/scars_upstream" --scars-dir "$(REPO_ROOT)/skills/makeflow/data/scars"

build-scars:
	@echo "Compiling Makeflow and upstream JSON scars into bundled package database..."
	@mkdir -p "$(REPO_ROOT)/skills/makeflow/data"
	@$(PYTHON) "$(SCRIPTS_DIR)/build_scars_db.py" --scars-dir "$(REPO_ROOT)/skills/makeflow/data/scars" --upstream-dir "$(REPO_ROOT)/skills/makeflow/data/scars_upstream" --db-path "$(REPO_ROOT)/skills/makeflow/data/scars_registry.db" || $(PYTHON) "$(SCRIPTS_DIR)/emit_reflex.py" \
		--scar-id ARCH-0005 \
		--code BUILD_SCARS_FAILED \
		--trigger "scripts/build_scars_db.py failed to validate or compile Makeflow and upstream JSON scars." \
		--rejected "Shipping invalid scar JSON files or a drifted skills/makeflow/data/scars_registry.db." \
		--reflex "Fix the reported JSON validation errors and re-run make build-scars."

test-scar-candidate:
	@echo "Testing synthetic scar candidate validator..."
	@$(TEST_ENV) $(PYTHON) -m unittest "$(TESTS_DIR)/test_validate_scar_candidate.py" -v || $(PYTHON) "$(SCRIPTS_DIR)/emit_reflex.py" \
		--scar-id ARCH-0005 \
		--code SCAR_CANDIDATE_SUITE_FAILED \
		--trigger "tests/test_validate_scar_candidate.py failed." \
		--rejected "Failing synthetic scar candidate validation, sentence length checks, or span preservation." \
		--reflex "Run $(PYTHON) -m unittest -v tests/test_validate_scar_candidate.py, fix failing tests, and re-run make test-scar-candidate."

test-manage-scars:
	@echo "Testing user-local and project-local scar DB manager CLI..."
	@$(TEST_ENV) $(PYTHON) -m unittest -v -f "$(TESTS_DIR)/test_manage_scars.py" || $(PYTHON) "$(SCRIPTS_DIR)/emit_reflex.py" \
		--scar-id ARCH-0005 \
		--code MANAGE_SCARS_SUITE_FAILED \
		--trigger "tests/test_manage_scars.py failed." \
		--rejected "Breaking user-local or project-local SQLite scar editor, validation, or CRUD contracts." \
		--reflex "Run $(PYTHON) -m unittest -v -f tests/test_manage_scars.py, fix failing tests, and re-run make test-manage-scars."

PACK_DIRS ?= $(wildcard $(MKFILE_DIR)/examples/packs/* $(MKFILE_DIR)/packs/*)

check-pack-freshness:
	@echo "Checking Scar Pack upstream watchlist freshness..."
	@if [ "$(origin PACK_DIRS)" = "command line" ] && [ -z "$(strip $(PACK_DIRS))" ]; then \
		echo "Error: PACK_DIRS must not be empty when explicitly overridden." >&2; \
		exit 2; \
	fi
	@if [ -z "$(strip $(PACK_DIRS))" ]; then \
		echo "No Scar Pack directories found. Pass PACK_DIRS='<dir1> <dir2>'."; \
		exit 0; \
	fi
	@$(PYTHON) "$(SCRIPTS_DIR)/scar_pack.py" check-freshness $(PACK_DIRS)

test-scar-packs:
	@echo "Testing Scar Pack CLI, watchlist freshness engine, MIT template pack, and docs..."
	@$(TEST_ENV) $(VENV_PYTHON) -m unittest -v -f "$(TESTS_DIR)/test_scar_packs_cli_and_freshness.py" || $(PYTHON) "$(SCRIPTS_DIR)/emit_reflex.py" \
		--scar-id ARCH-0005 \
		--code SCAR_PACKS_CLI_SUITE_FAILED \
		--trigger "tests/test_scar_packs_cli_and_freshness.py failed." \
		--rejected "Breaking Scar Pack CLI subcommands, watchlist freshness engine, MIT template pack, or docs." \
		--reflex "Run $(PYTHON) -m unittest -v -f tests/test_scar_packs_cli_and_freshness.py, fix failing tests, and re-run make test-scar-packs."

DOC_REFS_CHECK_ARGS ?=

check-doc-refs:
	@echo "Syncing, probing, and reporting documentation reference freshness..."
	@$(PYTHON) "$(SCRIPTS_DIR)/doc_refs.py" sync --repo-root "$(REPO_ROOT)" --build-db
	@$(PYTHON) "$(SCRIPTS_DIR)/doc_refs.py" check --repo-root "$(REPO_ROOT)" $(DOC_REFS_CHECK_ARGS)
	@$(PYTHON) "$(SCRIPTS_DIR)/doc_refs.py" report --repo-root "$(REPO_ROOT)"

test-doc-refs:
	@echo "Testing centralized documentation reference freshness tracker..."
	@$(TEST_ENV) $(PYTHON) -m unittest -v -f "$(TESTS_DIR)/test_doc_refs.py" || $(PYTHON) "$(SCRIPTS_DIR)/emit_reflex.py" \
		--scar-id ARCH-0005 \
		--code DOC_REFS_SUITE_FAILED \
		--trigger "tests/test_doc_refs.py failed." \
		--rejected "Breaking documentation reference harvesting, SQLite compilation, zero-LLM probing, or CLI reporting." \
		--reflex "Run $(PYTHON) -m unittest -v -f tests/test_doc_refs.py, fix failing tests, and re-run make test-doc-refs."

test-compat:
	@echo "Testing cross-agent compatibility..."
	@$(TEST_ENV) $(PYTHON) "$(TESTS_DIR)/test_cross_agent_compatibility.py" && $(TEST_ENV) $(PYTHON) -m unittest discover -s "$(TESTS_DIR)" -p "test_compat_*.py" -v -f || $(PYTHON) "$(SCRIPTS_DIR)/emit_reflex.py" \
		--scar-id DOC-0016 \
		--code CROSS_AGENT_COMPAT_FAILED \
		--trigger "Cross-agent compatibility suites reported contract drift." \
		--rejected "Breaking adapter, scar routing, pause gate, or manifest invariants." \
		--reflex "Read the reported compatibility errors above, align the affected file, and re-run make test-compat."

test-compat-cwd:
	@echo "Testing arbitrary CWD subprocess timeout..."
	@$(TEST_ENV) $(PYTHON) -m unittest "$(TESTS_DIR)/test_compat_cwd.py" -v || $(PYTHON) "$(SCRIPTS_DIR)/emit_reflex.py" \
		--scar-id TEST-0008 \
		--code COMPAT_CWD_SUITE_FAILED \
		--trigger "tests/test_compat_cwd.py failed." \
		--rejected "Failing arbitrary CWD timeout or exception handling unit tests." \
		--reflex "Run $(PYTHON) -m unittest -v tests/test_compat_cwd.py, fix failing tests, and re-run make test-compat-cwd."

test-opencode:
	@echo "Testing native OpenCode plugin, guards, adapters, and installer..."
	@$(TEST_ENV) $(PYTHON) -m unittest -v -f "$(TESTS_DIR)/test_opencode_support.py" || $(PYTHON) "$(SCRIPTS_DIR)/emit_reflex.py" \
		--scar-id DOC-0016 \
		--code OPENCODE_SUPPORT_SUITE_FAILED \
		--trigger "tests/test_opencode_support.py failed." \
		--rejected "Breaking native OpenCode paths, guards, ESM plugin hooks, or installer." \
		--reflex "Run $(PYTHON) -m unittest -v -f tests/test_opencode_support.py, fix failing tests, and re-run make test-opencode."

test-base-script:
	@echo "Testing BaseScript execution lifecycle..."
	@$(TEST_ENV) $(PYTHON) "$(TESTS_DIR)/test_base_script.py" -v || $(PYTHON) "$(SCRIPTS_DIR)/emit_reflex.py" \
		--scar-id ARCH-0005 \
		--code BASE_SCRIPT_SUITE_FAILED \
		--trigger "tests/test_base_script.py failed." \
		--rejected "Calling process-terminating sys.exit inside script business logic." \
		--reflex "Preserve BaseScript execute/setup/run/cleanup stream isolation and re-run make test-base-script."

test-terminal-title:
	@echo "Testing terminal title detection and setting..."
	@$(TEST_ENV) $(PYTHON) -m unittest "$(TESTS_DIR)/test_terminal_title.py" -v || $(PYTHON) "$(SCRIPTS_DIR)/emit_reflex.py" \
		--scar-id ARCH-0005 \
		--code TERMINAL_TITLE_SUITE_FAILED \
		--trigger "tests/test_terminal_title.py failed." \
		--rejected "Failing terminal capability detection or title escape formatting." \
		--reflex "Run $(PYTHON) -m unittest -v tests/test_terminal_title.py, fix failing tests, and re-run make test-terminal-title."

test-hooks:
	@echo "Testing SessionStart and PreToolUse hooks..."
	@(for mod in $(HOOKS_TEST_MODULES); do \
		test -f "$(TESTS_DIR)/$$mod" || exit 1; \
	done && for mod in $(HOOKS_TEST_MODULES); do \
		$(TEST_ENV) $(PYTHON) -m unittest -v -f "$(TESTS_DIR)/$$mod" || exit $$?; \
	done) || $(PYTHON) "$(SCRIPTS_DIR)/emit_reflex.py" \
		--scar-id GIT-0025 \
		--code HOOK_GUARD_SUITE_FAILED \
		--trigger "One or more split hook test modules ($(HOOKS_TEST_MODULES)) failed or are missing." \
		--rejected "Weakening PreToolUse command guards or SessionStart state restoration." \
		--reflex "Run $(PYTHON) -m unittest -v -f $(addprefix tests/,$(HOOKS_TEST_MODULES)) directly, inspect the failing hook assertion, and re-run make test-hooks."
	@$(TEST_ENV) $(PYTHON) -m unittest -v -f "$(TESTS_DIR)/test_pre_tool_guard.py" || $(PYTHON) "$(SCRIPTS_DIR)/emit_reflex.py" \
		--scar-id PROC-0102 \
		--code PRE_TOOL_TURN_BOUNDARY_SUITE_FAILED \
		--trigger "tests/test_pre_tool_guard.py failed." \
		--rejected "Allowing same-turn pause-gate exits or pause-gated commands without an intervening human turn." \
		--reflex "Run $(PYTHON) -m unittest -v -f tests/test_pre_tool_guard.py directly, inspect the failing assertion, and re-run make test-hooks."

test-reflex:
	@echo "Testing Vector 4 Reflex emitter and workflow gates..."
	@$(TEST_ENV) $(PYTHON) "$(TESTS_DIR)/test_emit_reflex.py" -v || $(PYTHON) "$(SCRIPTS_DIR)/emit_reflex.py" \
		--scar-id ARCH-0006 \
		--code REFLEX_GATE_SUITE_FAILED \
		--trigger "tests/test_emit_reflex.py failed." \
		--rejected "Breaking Vector 4 Reflex output contracts, gate exit codes, or SKILL.md budget." \
		--reflex "Run $(PYTHON) -m unittest -v -f tests/test_emit_reflex.py, fix the failing gate or SKILL.md size, and re-test."

test-tdd-guard:
	@echo "Testing cryptographically anchored TDD receipts..."
	@$(TEST_ENV) $(PYTHON) "$(TESTS_DIR)/test_tdd_guard.py" -v || $(PYTHON) "$(SCRIPTS_DIR)/emit_reflex.py" \
		--scar-id TEST-0012 \
		--code TDD_GUARD_SUITE_FAILED \
		--trigger "tests/test_tdd_guard.py failed." \
		--rejected "Weakening witness-red sealing, verify-green replay, or forensic collision logging." \
		--reflex "Run $(PYTHON) -m unittest -v -f tests/test_tdd_guard.py, fix the failing guard check, and re-run make test-tdd-guard."

test-ast-scrub:
	@echo "Testing structural AST scrubber..."
	@$(TEST_ENV) $(PYTHON) -m unittest "$(TESTS_DIR)/test_ast_scrub.py" -v || $(PYTHON) "$(SCRIPTS_DIR)/emit_reflex.py" \
		--scar-id AST-0001 \
		--code AST_SCRUB_SUITE_FAILED \
		--trigger "tests/test_ast_scrub.py failed." \
		--rejected "Weakening structural AST scrubber detection rules or execution speed." \
		--reflex "Run $(PYTHON) -m unittest -v tests/test_ast_scrub.py directly, fix the regression, and re-run make test-ast-scrub."

test-semgrep:
	@echo "Testing Semgrep automated-scar infrastructure and optional-tool UX..."
	@(for mod in $(SEMGREP_TEST_MODULES); do \
		test -f "$(TESTS_DIR)/$$mod" || exit 1; \
	done && for mod in $(SEMGREP_TEST_MODULES); do \
		$(TEST_ENV) $(VENV_PYTHON) -m unittest discover -s "$(TESTS_DIR)" -p "$$mod" -v -f || exit $$?; \
	done) || $(PYTHON) "$(SCRIPTS_DIR)/emit_reflex.py" \
		--scar-id TEST-0010 \
		--code SEMGREP_GUARD_SUITE_FAILED \
		--trigger "One or more Semgrep test modules ($(SEMGREP_TEST_MODULES)) failed or are missing." \
		--rejected "Breaking Semgrep automated-scar rules, user ruleset scoping, offline runner, MCP fallback, or optional-tool UX." \
		--reflex "Run $(VENV_PYTHON) -m unittest -v -f $(addprefix tests/,$(SEMGREP_TEST_MODULES)) directly, fix the regression, and re-run make test-semgrep."

test-workspace-mutex:
	@echo "Testing multi-workspace ticket mutual exclusion and collision detection..."
	@$(TEST_ENV) $(PYTHON) -m unittest "$(TESTS_DIR)/test_workspace_mutex.py" -v || $(PYTHON) "$(SCRIPTS_DIR)/emit_reflex.py" \
		--scar-id SYS-0008 \
		--code WORKSPACE_MUTEX_SUITE_FAILED \
		--trigger "tests/test_workspace_mutex.py failed." \
		--rejected "Allowing parallel sessions on the same ticket across workspaces." \
		--reflex "Run $(PYTHON) -m unittest -v tests/test_workspace_mutex.py, fix failing tests, and re-run make test-workspace-mutex."

test-commit-msg:
	@echo "Testing Conventional Commits formatter and validator..."
	@$(TEST_ENV) $(PYTHON) -m unittest "$(TESTS_DIR)/test_commit_msg.py" -v || $(PYTHON) "$(SCRIPTS_DIR)/emit_reflex.py" \
		--scar-id GIT-0020 \
		--code COMMIT_MSG_SUITE_FAILED \
		--trigger "tests/test_commit_msg.py failed." \
		--rejected "Failing Conventional Commits parsing, formatting, or trailer validation." \
		--reflex "Run $(PYTHON) -m unittest -v tests/test_commit_msg.py, fix failing tests, and re-run make test-commit-msg."

test-interpreter-invocation:
	@echo "Testing explicit runtime interpreter invocation..."
	@$(TEST_ENV) $(PYTHON) -m unittest "$(TESTS_DIR)/test_interpreter_invocation.py" -v || $(PYTHON) "$(SCRIPTS_DIR)/emit_reflex.py" \
		--scar-id SH-0001 \
		--code INTERPRETER_INVOCATION_SUITE_FAILED \
		--trigger "tests/test_interpreter_invocation.py failed." \
		--rejected "Violating explicit runtime interpreter invocation or SCAR-ARCH-0005 layer separation rules." \
		--reflex "Run $(PYTHON) -m unittest -v tests/test_interpreter_invocation.py, fix failing tests, and re-run make test-interpreter-invocation."

test-local-tickets:
	@echo "Testing local ticket store and CLI..."
	@$(TEST_ENV) $(PYTHON) -m unittest -v -f "$(TESTS_DIR)/test_local_tickets.py" || $(PYTHON) "$(SCRIPTS_DIR)/emit_reflex.py" \
		--scar-id ARCH-0005 \
		--code LOCAL_TICKETS_SUITE_FAILED \
		--trigger "tests/test_local_tickets.py failed." \
		--rejected "Breaking local ticket store CRUD, resolution comments, or dependency checks." \
		--reflex "Run $(PYTHON) -m unittest -v -f tests/test_local_tickets.py, fix failing tests, and re-run make test-local-tickets."

test-changelog:
	@echo "Testing Target 90 changelog bullet formatter and validator..."
	@$(TEST_ENV) $(PYTHON) -m unittest -v -f "$(TESTS_DIR)/test_changelog.py" || $(PYTHON) "$(SCRIPTS_DIR)/emit_reflex.py" \
		--scar-id ARCH-0005 \
		--code CHANGELOG_SUITE_FAILED \
		--trigger "tests/test_changelog.py failed." \
		--rejected "Breaking ticket-prefixed CHANGELOG.md formatting, parsing, or validation." \
		--reflex "Run $(PYTHON) -m unittest -v -f tests/test_changelog.py, fix failing tests, and re-run make test-changelog."

test-history-ledger:
	@echo "Testing Target 90 request history ledger CLI helper..."
	@$(TEST_ENV) $(PYTHON) -m unittest -v -f "$(TESTS_DIR)/test_history_ledger.py" || $(PYTHON) "$(SCRIPTS_DIR)/emit_reflex.py" \
		--scar-id ARCH-0005 \
		--code HISTORY_LEDGER_SUITE_FAILED \
		--trigger "tests/test_history_ledger.py failed." \
		--rejected "Breaking Target 90 history.json validation, deterministic history.md rendering, or ledger queries." \
		--reflex "Run $(PYTHON) -m unittest -v -f tests/test_history_ledger.py, fix failing tests, and re-run make test-history-ledger."

docs:
	@echo "Generating API reference documentation under docs/api/..."
	@$(PYTHON) "$(SCRIPTS_DIR)/generate_docs.py" build --repo-root "$(REPO_ROOT)"

docs-check:
	@echo "Checking generated API docs parity, public docstrings, and Markdown links..."
	@$(PYTHON) "$(SCRIPTS_DIR)/generate_docs.py" check --repo-root "$(REPO_ROOT)" || $(PYTHON) "$(SCRIPTS_DIR)/emit_reflex.py" \
		--scar-id PROC-0159 \
		--code DOCS_CHECK_FAILED \
		--trigger "scripts/generate_docs.py check reported API drift, docstring errors, or broken Markdown links." \
		--rejected "Advancing with stale docs/api/ files, undocumented public symbols, or broken documentation links." \
		--reflex "Fix reported docstrings or links, run make docs, and re-run make docs-check."

test-docs:
	@echo "Testing documentation generator, docstring auditor, link checker, and docs accuracy..."
	@$(TEST_ENV) $(PYTHON) -m unittest -v -f "$(TESTS_DIR)/test_docs_and_docgen.py" || $(PYTHON) "$(SCRIPTS_DIR)/emit_reflex.py" \
		--scar-id PROC-0159 \
		--code DOCS_SUITE_FAILED \
		--trigger "tests/test_docs_and_docgen.py failed." \
		--rejected "Breaking documentation tree generation, docstring compliance, or README/docs accuracy invariants." \
		--reflex "Run $(PYTHON) -m unittest -v -f tests/test_docs_and_docgen.py, fix failing tests, and re-run make test-docs."

_test-body: test-static
	@echo "Running parallel test discovery across $(TESTS_DIR) (JOBS=$(JOBS))..."
	@run_semgrep_sep=0; \
	if [ "$(abspath $(VENV_PYTHON))" != "$(abspath $(PYTHON))" ]; then \
		for mod in $(SEMGREP_TEST_MODULES); do \
			if [ -f "$(TESTS_DIR)/$$mod" ]; then \
				run_semgrep_sep=1; \
				break; \
			fi; \
		done; \
	fi; \
	has_other=1; \
	if [ "$$run_semgrep_sep" = "1" ]; then \
		set -- "$(TESTS_DIR)" -type f -name 'test_*.py' ! -name 'test_static_analysis.py'; \
		for mod in $(SEMGREP_TEST_MODULES); do \
			set -- "$$@" ! -name "$$mod"; \
		done; \
		other_match=$$(find "$$@" 2>/dev/null); \
		if [ -z "$$other_match" ]; then \
			has_other=0; \
		fi; \
	fi; \
	if [ "$$has_other" = "1" ]; then \
		set --; \
		if [ "$$run_semgrep_sep" = "1" ]; then \
			for mod in $(SEMGREP_TEST_MODULES); do \
				set -- "$$@" --exclude "$$mod"; \
			done; \
		fi; \
		$(TEST_ENV) $(PYTHON) "$(SCRIPTS_DIR)/run_tests.py" --tests-dir "$(TESTS_DIR)" --jobs "$(JOBS)" --failfast --exclude test_static_analysis.py "$$@" $(if $(SHARD),--shard "$(SHARD)",) $(if $(TIMINGS),--timings "$(TIMINGS)",) $(if $(and $(TIMINGS_FILE),$(wildcard $(TIMINGS_FILE))),--timings-file "$(TIMINGS_FILE)",) || $(PYTHON) "$(SCRIPTS_DIR)/emit_reflex.py" \
			--scar-id TEST-0009 \
			--code TEST_DISCOVERY_SUITE_FAILED \
			--trigger "Parallel test discovery across tests/test_*.py failed." \
			--rejected "Proceeding when any discovered test fails." \
			--reflex "Run $(PYTHON) scripts/run_tests.py --tests-dir tests --jobs 1 --failfast directly, fix the failing test, and re-run make test."; \
	fi
	@if [ "$(abspath $(VENV_PYTHON))" != "$(abspath $(PYTHON))" ]; then \
		has_semgrep_suite=0; \
		for mod in $(SEMGREP_TEST_MODULES); do \
			if [ -f "$(TESTS_DIR)/$$mod" ]; then \
				has_semgrep_suite=1; \
				break; \
			fi; \
		done; \
		if [ "$$has_semgrep_suite" = "1" ]; then \
			$(MAKE) -f "$(firstword $(MAKEFILE_LIST))" test-semgrep; \
		fi; \
	fi
	@echo "Testing file structure and skill context budget..."
	@$(PYTHON) "$(SCRIPTS_DIR)/workflow_gates.py" --repo-root "$(REPO_ROOT)" plugin-files
	@$(PYTHON) "$(SCRIPTS_DIR)/workflow_gates.py" --repo-root "$(REPO_ROOT)" skill-budget
	@$(PYTHON) "$(SCRIPTS_DIR)/workflow_gates.py" --repo-root "$(REPO_ROOT)" agents-budget
	@$(MAKE) -f "$(firstword $(MAKEFILE_LIST))" docs-check
	@$(MAKE) -f "$(firstword $(MAKEFILE_LIST))" validate SKIP_SEMGREP_RULE_VALIDATE=1
	@echo "All tests passed."

ifneq (,$(filter 1 true TRUE yes YES on ON,$(MAKEFLOW_TEST_LOCK_HELD) $(MAKEFLOW_DISABLE_TEST_LOCK)))
test: _test-body
else
test:
	@$(PYTHON) "$(SCRIPTS_DIR)/with_host_lock.py" --repo-root "$(REPO_ROOT)" -- $(MAKE) -f "$(firstword $(MAKEFILE_LIST))" _test-body PYTHON="$(PYTHON)" JOBS="$(JOBS)" SHARD="$(SHARD)" TIMINGS="$(TIMINGS)" TIMINGS_FILE="$(TIMINGS_FILE)" VENV_DIR="$(VENV_DIR)" REPO_ROOT="$(REPO_ROOT)" SKIP_SEMGREP_RULE_VALIDATE="$(SKIP_SEMGREP_RULE_VALIDATE)"
endif

setup-venv:
	@if [ ! -x "$(VENV_DIR)/bin/pip" ]; then \
		echo "Creating virtual environment in $(VENV_DIR)..."; \
		"$(PYTHON)" -m venv "$(VENV_DIR)"; \
	fi
	@echo "Installing pinned ruff and semgrep from $(VENV_REQUIREMENTS) in $(VENV_DIR)..."
	@"$(VENV_DIR)/bin/pip" install -r "$(VENV_REQUIREMENTS)"

test-shard:
	@echo "Running parallel test shard across $(TESTS_DIR) (JOBS=$(JOBS) SHARD=$(if $(SHARD),$(SHARD),all))..."
	@$(TEST_ENV) $(PYTHON) "$(SCRIPTS_DIR)/run_tests.py" --tests-dir "$(TESTS_DIR)" --jobs "$(JOBS)" --failfast --exclude test_static_analysis.py $(if $(SHARD),--shard "$(SHARD)",) $(if $(TIMINGS),--timings "$(TIMINGS)",) $(if $(and $(TIMINGS_FILE),$(wildcard $(TIMINGS_FILE))),--timings-file "$(TIMINGS_FILE)",) || $(PYTHON) "$(SCRIPTS_DIR)/emit_reflex.py" \
		--scar-id TEST-0009 \
		--code TEST_DISCOVERY_SUITE_FAILED \
		--trigger "Parallel test shard across tests/test_*.py failed." \
		--rejected "Proceeding when any discovered test fails." \
		--reflex "Run $(PYTHON) scripts/run_tests.py --tests-dir tests --jobs 1 --failfast directly, fix the failing test, and re-run make test-shard."

update-test-timings:
	@echo "Refreshing test timings manifest at $(TIMINGS_FILE) (JOBS=$(JOBS))..."
	@$(TEST_ENV) $(PYTHON) "$(SCRIPTS_DIR)/run_tests.py" --tests-dir "$(TESTS_DIR)" --jobs "$(JOBS)" --failfast --exclude test_static_analysis.py $(if $(and $(TIMINGS_FILE),$(wildcard $(TIMINGS_FILE))),--timings-file "$(TIMINGS_FILE)",) --write-timings "$(TIMINGS_FILE)" || $(PYTHON) "$(SCRIPTS_DIR)/emit_reflex.py" \
		--scar-id TEST-0009 \
		--code TEST_TIMINGS_UPDATE_FAILED \
		--trigger "Refreshing test timings manifest at $(TIMINGS_FILE) failed." \
		--rejected "Writing an incomplete or failed timing manifest." \
		--reflex "Fix the failing test and re-run make update-test-timings."

setup-hooks:
	@git -C "$(REPO_ROOT)" config core.hooksPath .githooks
	@echo "Configured Git hooks path to .githooks in $(REPO_ROOT)."

install: test
	@if command -v agy >/dev/null 2>&1; then \
		echo "Installing with agy plugin install..."; \
		STAGE_DIR=$$(mktemp -d) || exit $$?; \
		trap 'rm -rf "$$STAGE_DIR"' EXIT; \
		$(call STAGE_TO_DIR,$(MKFILE_DIR),$$STAGE_DIR/$(PLUGIN_NAME)) || exit $$?; \
		agy plugin validate "$$STAGE_DIR/$(PLUGIN_NAME)" --strict || { \
			$(PYTHON) "$(SCRIPTS_DIR)/emit_reflex.py" \
				--scar-id DOC-0016 \
				--code PLUGIN_MANIFEST_VALIDATION_FAILED \
				--trigger "agy plugin validate $$STAGE_DIR/$(PLUGIN_NAME) --strict failed." \
				--rejected "Shipping invalid plugin manifests, agent frontmatter, or skill metadata." \
				--reflex "Inspect agy validation errors above, fix manifest or frontmatter fields, and re-run make install."; \
			exit 2; \
		}; \
		agy plugin install "$$STAGE_DIR/$(PLUGIN_NAME)"; \
	else \
		echo "Copying plugin to $(INSTALL_DIR)..."; \
		$(call STAGE_TO_DIR,$(MKFILE_DIR),$(INSTALL_DIR)) || exit $$?; \
		echo "Installed to $(INSTALL_DIR)"; \
	fi

uninstall:
	@if command -v agy >/dev/null 2>&1; then \
		agy plugin uninstall $(PLUGIN_NAME) || true; \
	fi
	@rm -rf "$(INSTALL_DIR)"
	@echo "Uninstalled $(PLUGIN_NAME)."

install-opencode: test
	@$(PYTHON) "$(SCRIPTS_DIR)/install_opencode.py" install --source-root "$(MKFILE_DIR)"

uninstall-opencode:
	@$(PYTHON) "$(SCRIPTS_DIR)/install_opencode.py" uninstall --source-root "$(MKFILE_DIR)"
