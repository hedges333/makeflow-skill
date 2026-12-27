# Polyglot Stack Guide: Bash and POSIX Shell

This guide covers detection markers, test and lint commands, smoke test templates, and isolation rules for Bash and POSIX Shell.

## 1. Detection Markers

Look for these files when scanning a Bash or POSIX Shell subproject:

- `*.sh`, `*.bash`, `.shellcheckrc`, `tests/*.bats`, `Makefile`

## 2. Standard Commands

Run these commands inside the shell subproject directory:

- Targeted Test: `bats tests/<name>.bats` or `bats tests/`
- Parallel Test: `bats --jobs <N> tests/` (cap `<N>` to CPU affinity bounds)
- Lint: `shellcheck -S warning <file>.sh`
- Format: `shfmt -d -i 2 -ci .` (write mode: `shfmt -w -i 2 -ci .`)

## 3. Smoke Test Template

If no BATS suite exists, create `tests/smoke.bats`:

```bash
#!/usr/bin/env bats

@test "smoke test harness runs" {
  run true
  [ "$status" -eq 0 ]
}
```

## 4. Test Database and Network Isolation

Follow three isolation rules in Bash and POSIX Shell tests:

1. Create ephemeral temporary directories with `mktemp -d` and remove them via `trap 'rm -rf "$tmp_dir"' EXIT` (`SCAR-TEST-0045`).
2. Stub external commands (`curl`, `git`, `psql`) by prepending a temporary mock `bin/` directory to `PATH` inside tests.
3. Never connect shell tests to live databases or production paths. Pass isolated test paths through explicit environment variables or flags.

## Idiomatic Directory and Module Structure

- **Library and Domain Layer**: Place sourceable shell function libraries in `lib/` without top-level execution side effects.
- **Executable Entrypoints and Controllers**: Place thin CLI scripts in `bin/` or `scripts/` that source helpers one-way from `lib/`.
- **Test Suite Placement and Naming**: Place BATS test suites in `tests/*.bats` and fixture stubs in `tests/fixtures/`.
- **Structural Anti-Patterns to Flag at Target 15**: Flag top-level side effects in sourced `lib/` files, unquoted variable expansions, or tests inside `bin/`.

## Code Documentation Standards and Tree Assembly

- **Project Convention Detection**: Inspect `.shellcheckrc`, `shdoc` comment headers, and `Makefile` doc targets at Target 15 (`SCAR-PROC-0159`).
- **Idiomatic Doc Comment Standard**: Write `shdoc` headers with `@description`, `@arg`, `@stdout`, and `@exitcode` tags above public functions.
- **Documentation Tree Assembly Command**: Run `shdoc < lib/<module>.sh > docs/<module>.md` and verify scripts with `shellcheck`.
- **Documentation Anti-Patterns to Flag at Target 40**: Flag stale `@arg` indices, missing `@exitcode` tags, or scripts failing `shellcheck` warnings.

## Testable Script Pattern (Runner)

Implement the six-stage `SCAR-ARCH-0005` lifecycle from [`14_design_patterns_and_architecture.md`](../14_design_patterns_and_architecture.md) using a sourced `script_runner_execute()` function in `lib/`.
Return integer status codes from hooks.
Keep `exit` inside the outermost `bin/` wrapper so BATS tests run in-process.

```bash
# lib/script_runner.sh (sourceable library with zero top-level side effects)
script_runner_execute() {
  local prefix="$1"
  local out_fd="$2"
  local err_fd="$3"
  shift 3

  local rc=0
  if "${prefix}_parse_args" "$@" 2>&"$err_fd"; then
    if "${prefix}_setup" 2>&"$err_fd"; then
      if "${prefix}_run" >&"$out_fd" 2>&"$err_fd"; then
        rc=0
      else
        rc=$?
      fi
    else
      rc=$?
    fi
  else
    rc=$?
  fi

  if declare -F "${prefix}_cleanup" >/dev/null 2>&1; then
    "${prefix}_cleanup" "$rc" 2>&"$err_fd" || true
  fi
  return "$rc"
}

sync_task_parse_args() {
  SYNC_DRY_RUN=0
  local arg
  for arg in "$@"; do
    case "$arg" in
      --dry-run) SYNC_DRY_RUN=1 ;;
      *)
        printf 'Error: unknown flag %s\n' "$arg" >&2
        return 2
        ;;
    esac
  done
  return 0
}

sync_task_setup() { return 0; }

sync_task_run() {
  printf 'Sync complete (dry_run=%s).\n' "${SYNC_DRY_RUN:-0}"
  return 0
}

sync_task_cleanup() {
  local _exit_code="$1"
  return 0
}

# bin/sync-task thin entrypoint:
# #!/usr/bin/env bash
# set -euo pipefail
# source "$(dirname "$0")/../lib/script_runner.sh"
# rc=0
# script_runner_execute sync_task 1 2 "$@" || rc=$?
# exit "$rc"
```

## Idiomatic Design Defaults

Follow these practical defaults when writing Bash or POSIX Shell scripts.
Rely on `shellcheck -S warning` and `shfmt -d -i 2 -ci` for mechanical syntax and formatting checks.

### When to Use Shell and Interpreter Selection

- Keep shell scripts focused on thin CLI orchestration and small utilities under roughly 100 lines.
- Move complex quoting, nested JSON or YAML parsing, or stateful logic into a typed language (`SCAR-SH-0001`).
- Start Bash executables with `#!/usr/bin/env bash` and POSIX scripts with `#!/bin/sh`.
- Avoid placing `set` flags in the shebang line because `env` flag handling differs across operating systems.
- Wrap executable script logic inside a `main()` function and invoke `main "$@"` only when executed directly.
- Omit file extensions on executable scripts in `bin/` and use `.sh` for sourceable helper libraries in `lib/`.

### Strict Mode and Exit-Status Discipline

- Begin standalone Bash scripts with `set -euo pipefail` to catch failing commands, unset variables, and pipeline failures.
- Keep `IFS` at its default value globally and override `IFS=` locally on `read` statements only.
- Add explicit `|| return 1` guards inside functions called from `if`, `&&`, or `||` lists because conditionals disable `set -e`.
- Increment counters with `(( ++count ))` or `count=$(( count + 1 ))` instead of `(( count++ ))` to avoid zero-evaluation aborts.
- Copy `rc=$?` or `pipe_statuses=("${PIPESTATUS[@]}")` on the line immediately after a command before logging or branching.
- Prefer explicit `if / elif / else` blocks over `cmd_a && cmd_b || cmd_c` chains so launch failures never trigger fallback branches.
- Handle `SIGPIPE` exit `141` explicitly when piping large output into `head` or `grep -q` under `set -o pipefail`.

### Quoting, Expansions, and Globbing

- Double-quote every variable expansion (`"$var"`) and command substitution (`"$(cmd)"`) to prevent word splitting and globbing.
- Guard every destructive path variable with `${VAR:?message}` so an empty string never expands to `/`.
- Expand optional arrays portably under `set -u` with `${arr[@]+"${arr[@]}"}` for Bash 3.2 through 4.3 compatibility.
- Use `printf '%s\n' "$var"` instead of `echo "$var"` so leading hyphens and backslashes stay literal across shells.
- Prefer `$(...)` over backticks because modern command substitution nests cleanly and avoids extra escaping.
- Guard wildcard `for` loops with `[ -e "$f" ] || [ -L "$f" ] || continue` so unmatched globs do not run as literal names.
- Terminate options with `--` before dynamic filenames (`rm -f -- "$path"`, `mv -- "$src" "$dst"`).

### Variables, Scope, and Constants

- Declare `local var` on its own line before assigning `var="$(cmd)"` so `local` never masks a non-zero exit code.
- Name `local` variables in `lower_snake_case` and `readonly` constants or exported environment variables in `UPPER_SNAKE_CASE`.
- Guard top-level `readonly` constants inside sourced libraries with an include-guard variable so re-sourcing never aborts.
- Prefix zero-padded numbers with `10#` inside Bash arithmetic (`$(( 10#$month ))`) to prevent octal parsing on `08` and `09`.
- Store regular expressions in single-quoted variables and leave them unquoted on the right side of `[[ "$str" =~ $pattern ]]`.
- Prefix internal helper and `local -n` nameref variables with `__` to prevent Bash dynamic scoping collisions with callers.

### Control Flow, Conditionals, and Pipelines

- Prefer `[[ ... ]]` over `[ ... ]` inside Bash scripts for safer string comparisons and pattern matching.
- Use POSIX `[ ... ]` with quoted operands (`[ "$a" = "$b" ]`) when targeting `/bin/sh` or `dash`.
- Feed `while IFS= read -r` loops via process substitution `< <(cmd)` or `mapfile -t` to preserve parent-shell variable updates.
- Iterate arbitrary filenames with `find ... -print0` or `git ls-files -z` paired with `while IFS= read -r -d '' path`.
- Stream NUL-delimited or binary payloads directly through pipes instead of storing them inside shell variables.
- Use `case "$value" in` blocks for multi-branch string dispatch instead of long `if / elif` chains.

### Files, Redirections, and Temporary Storage

- Create temporary directories portably with `tmp_dir="$(mktemp -d "${TMPDIR:-/tmp}/app.XXXXXX")"` for Linux and macOS compatibility.
- Register cleanup traps immediately after `mktemp` creation so early exits never leak temporary directories.
- Never redirect `>` output back to a file that the same pipeline reads because redirection truncates the file first.
- Replace files atomically by writing to a same-directory `mktemp` file and moving it into place with `mv -- "$tmp" "$target"`.
- Acquire exclusive locks with atomic `mkdir "$lock_dir"` (POSIX) or `flock` on an open file descriptor instead of `test -f`.
- Pin `LC_ALL=C` around `sort`, `comm`, `join`, and byte-order character ranges and `LC_NUMERIC=C` around decimal `awk` math.

### Signals, Traps, and Subprocesses

- Save `rc=$?` (`local rc=$?` in Bash, plain `rc=$?` in POSIX `sh`) first inside `cleanup()` traps so teardown preserves exit status.
- Maintain one central idempotent `cleanup()` handler bound to `EXIT` (and `INT TERM` in POSIX `sh`) instead of overwriting traps.
- Record every background job PID (`pids+=("$!")`) and check each `wait "$pid"` individually because bare `wait` always returns zero.
- Terminate tracked background child PIDs inside the `EXIT` cleanup handler so aborted scripts leave zero orphan processes.
- Use `exec "$@"` in thin wrapper entrypoints so POSIX signals reach the target process directly without an extra shell.
- Replace fixed `sleep` polling loops with bounded readiness checks or event-driven waits.

### Security and Environment Hygiene

- Eliminate `eval` by storing dynamic command arguments inside Bash arrays (`cmd=("$bin" "$arg"); "${cmd[@]}"`).
- Validate untrusted numeric strings strictly against `^[0-9]+$` before passing them to `(( ... ))`, `$(( ... ))`, or `-eq`.
- Pass secrets via stdin, file descriptors, tool environment variables, or `0600` temp config files instead of CLI arguments.
- Keep `set -x` disabled whenever tokens, passwords, or private keys are in scope so traces never leak credentials.
- Pass shell values into `jq` with `--arg` and into `awk` with `-v` instead of interpolating strings into filter programs.
- Verify required external tools at startup with `command -v <tool> >/dev/null 2>&1` and emit clear diagnostics on stderr.

### Functions, Modularity, and Sourced Libraries

- Keep sourced `lib/*.sh` libraries free of top-level `set`, `shopt`, `cd`, or execution side effects.
- Guard dual-purpose scripts with `if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then main "$@"; fi` so tests can source functions safely.
- Write user-facing logs and errors to stderr (`>&2`) and keep stdout clean for machine-readable output.
- Name functions in `lower_snake_case` and scope each function to one clear responsibility.
- Avoid shadowing POSIX builtins or standard utilities with function names unless wrapping intentionally with `command`.
- Document every public library function with `shdoc` `@description`, `@arg`, `@stdout`, and `@exitcode` annotations.

### Testing and Static Analysis Defaults

- Run `shellcheck -S warning` and `shfmt -d -i 2 -ci` on every script before executing functional tests.
- Write unit tests in `tests/*.bats` using BATS-core with isolated temporary directories (`$BATS_TEST_TMPDIR` or `mktemp -d`).
- Prepend a temporary mock `bin/` directory to `PATH` inside `setup()` so tests never invoke live `curl`, `git`, or database CLIs.
- Decouple fixture filesystem state from mocked binary exit codes so failure branches stay independently testable.
- Assert `status`, `output`, or temp-file contents after BATS `run` because `run` executes inside a subshell.
- Test sourced POSIX `sh` libraries against both `/bin/sh` (`dash`) and `bash -c 'set -euo pipefail; ...'` subshells.

## Authoritative Lookup Resources

- [Google Shell Style Guide (CC-BY-3.0)](https://google.github.io/styleguide/shellguide.html): Executable structure, quoting, `local` scoping, naming, and shell-vs-language threshold.
- [GNU Bash Reference Manual](https://www.gnu.org/software/bash/manual/): Authoritative specification for Bash syntax, `set` builtins, arrays, arithmetic, redirections, and job control.
- [POSIX Shell Command Language (IEEE Std 1003.1)](https://pubs.opengroup.org/onlinepubs/9699919799/utilities/V3_chap02.html): Standard semantics for portable `/bin/sh` quoting, expansions, redirections, special builtins, and traps.
- [ShellCheck Static Analysis](https://www.shellcheck.net/): Linter CLI and rule index for catching mechanical shell syntax and quoting defects.
- [`shfmt` Shell Formatter (`mvdan/sh`)](https://github.com/mvdan/sh): Canonical formatter and parser for Bash and POSIX shell scripts.
- [BATS-core Testing Framework](https://bats-core.readthedocs.io/en/stable/): Automated unit testing framework for Bash and shell scripts.
- [`shdoc` Documentation Generator](https://github.com/reconquest/shdoc): Markdown documentation generator for shell libraries.
