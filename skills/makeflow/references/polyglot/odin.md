# Polyglot Stack Guide: Odin

This guide covers detection markers, test and static-check commands, smoke test templates, memory isolation, the testable script pattern, and Idiomatic Design Defaults for Odin packages.

## 1. Detection Markers

Look for these files when scanning an Odin subproject:

- `ols.json`, `*.odin`

## 2. Standard Commands

Run these commands inside the Odin package or workspace directory:

- Targeted Test: `odin test <package_dir> -define:ODIN_TEST_NAMES=<pkg>.<test_name>` or `odin test <package_dir>`
- Parallel Test: `odin test <package_dir> -define:ODIN_TEST_THREADS=<N>`
- Strict Test Run: `odin test <package_dir> -vet`
- Static Check and Lint: `odin check <package_dir> -vet -strict-style -disallow-do`
- Format Check: `diff -u <file>.odin <(odinfmt <file>.odin)`
- Format Write: `odinfmt -w <path>`
- Strict Static Analysis: Run `odin check <package_dir> -vet -strict-style -disallow-do`, `odin test <package_dir> -vet`, and `odinfmt` in CI. These mechanical checks catch unused symbols, shadowing, `using` statements, and style noise at zero scar-token cost.

## 3. Smoke Test Template

If no unit test exists, create `tests/smoke_test.odin`:

```odin
package tests

import "core:testing"

@(test)
smoke_test_harness :: proc(t: ^testing.T) {
	testing.expect(t, true, "Smoke test harness runs")
}
```

## 4. Test Isolation and Memory Safety

Follow three rules in Odin tests:

1. Keep the built-in `core:testing` `mem.Tracking_Allocator` enabled so `odin test` catches memory leaks and bad frees automatically.
2. Write temporary test files inside isolated scratch directories and clean them up with `defer`.
3. In Raylib, Sokol, or SDL game projects, favor Data Locality, Object Pool, and Spatial Partition patterns from [`14_design_patterns_and_architecture.md`](../14_design_patterns_and_architecture.md).

## Idiomatic Directory and Module Structure

- **Library and Domain Layer**: Group reusable procedures into directory-scoped packages under `src/<pkg>/`. Every `.odin` file in one directory shares the same `package` name.
- **Executable Entrypoints and Controllers**: Place thin `main :: proc()` entrypoints in `src/main/` or `cmd/<app>/`. Import domain packages one-way.
- **Test Suite Placement and Naming**: Write `@(test)` procedures in `*_test.odin` files inside the package directory or inside a dedicated `tests/` package.
- **Structural Anti-Patterns to Flag at Target 15**: Flag multiple `package` names in one directory, circular package imports, or business logic inside `main :: proc()`.

## Code Documentation Standards and Tree Assembly

- **Project Convention Detection**: Inspect `ols.json` and package directory comments for documentation conventions at Target 15 (`SCAR-PROC-0159`).
- **Idiomatic Doc Comment Standard**: Write `//` doc comments directly above exported procedures, structs, and package declarations without blank lines.
- **Documentation Tree Assembly Command**: Run `odin doc .` to extract and validate the package documentation tree cleanly.
- **Documentation Anti-Patterns to Flag at Target 40**: Flag blank lines separating `//` doc comments from procedure signatures or undocumented public procedures.

## Testable Script Pattern (Runner)

Implement the six-stage `SCAR-ARCH-0005` lifecycle from [`14_design_patterns_and_architecture.md`](../14_design_patterns_and_architecture.md) using an Odin `Runner` struct and `core:io` streams.
Inject `bytes.Buffer` streams in `@(test)` procedures and return integer exit codes from `execute`.
Keep `os.exit(code)` strictly inside `main :: proc()`.

```odin
package main

import "core:flags"
import "core:fmt"
import "core:io"
import "core:os"

Script_Streams :: struct {
	stdin:  io.Stream,
	stdout: io.Stream,
	stderr: io.Stream,
}

Sync_Config :: struct {
	dry_run: bool `args:"name=dry-run" usage:"Preview changes without writing"`,
}

Sync_State :: struct {
	config: Sync_Config,
	ready:  bool,
}

Runner :: struct {
	parse_args: proc(args: []string) -> (Sync_Config, flags.Error),
	setup:      proc(cfg: Sync_Config) -> (Sync_State, bool),
	run:        proc(state: ^Sync_State, streams: Script_Streams) -> (int, bool),
	cleanup:    proc(state: ^Sync_State),
}

default_streams :: proc() -> Script_Streams {
	return Script_Streams{
		stdin  = os.to_stream(os.stdin),
		stdout = os.to_stream(os.stdout),
		stderr = os.to_stream(os.stderr),
	}
}

execute :: proc(runner: Runner, args: []string, streams: Script_Streams) -> int {
	cfg, parse_err := runner.parse_args(args)
	if parse_err != nil {
		if _, is_help := parse_err.(flags.Help_Request); is_help {
			flags.write_usage(streams.stdout, typeid_of(Sync_Config), "sync", .Unix)
			return 0
		}
		fmt.wprintfln(streams.stderr, "Invalid arguments: %v", parse_err)
		return 2
	}

	state, setup_ok := runner.setup(cfg)
	defer if setup_ok {
		runner.cleanup(&state)
	}
	if !setup_ok {
		fmt.wprintln(streams.stderr, "Setup failed.")
		return 1
	}

	code, run_ok := runner.run(&state, streams)
	if !run_ok {
		fmt.wprintln(streams.stderr, "Execution failed.")
		return 1
	}
	return code
}

parse_sync_args :: proc(args: []string) -> (cfg: Sync_Config, err: flags.Error) {
	err = flags.parse(&cfg, args, .Unix)
	return
}

setup_sync :: proc(cfg: Sync_Config) -> (Sync_State, bool) {
	return Sync_State{config = cfg, ready = true}, true
}

run_sync :: proc(state: ^Sync_State, streams: Script_Streams) -> (int, bool) {
	if state.config.dry_run {
		fmt.wprintln(streams.stdout, "Dry run complete.")
	} else {
		fmt.wprintln(streams.stdout, "Sync complete.")
	}
	return 0, true
}

cleanup_sync :: proc(state: ^Sync_State) {
	state.ready = false
}

main :: proc() {
	runner := Runner{
		parse_args = parse_sync_args,
		setup      = setup_sync,
		run        = run_sync,
		cleanup    = cleanup_sync,
	}
	code := execute(runner, os.args[1:], default_streams())
	os.exit(code)
}
```

## Idiomatic Design Defaults

Apply these practical defaults alongside `odin check -vet -strict-style -disallow-do`, `odin test -vet`, and `odinfmt`.
Query `workflow_query_scars` with `language: "odin"` for conditional runtime traps.

### Memory Management, Allocators, and Lifetimes

- Accept an explicit `allocator := context.allocator` parameter on every procedure that allocates returned memory.
- Document who owns and frees returned memory in the `//` doc comment above each allocating procedure.
- Clone temporary strings or slices into an owning allocator before returning them past `free_all(context.temp_allocator)`.
- Call `free_all(context.temp_allocator)` at every frame, request, or batch-iteration boundary in long-running loops.
- Pair every `make`, `new`, and `strings.clone` call with a matching `defer delete` or `defer free` using the same allocator.
- Use `core:mem/virtual.Arena` for phase-scoped allocations and release them in bulk via `vmem.arena_destroy` or `free_all`.
- Wrap nested scratch scopes inside `vmem.arena_temp_begin` and `vmem.arena_temp_end` instead of calling individual `free()`.
- Wrap `context.allocator` with `mem.Tracking_Allocator` during debug runs to report unfreed allocations and bad frees deterministically.

### Data Containers, Slices, and Ownership

- Reference elements inside growable `[dynamic]T` arrays by integer index or generational handle instead of raw element pointers.
- Re-query `map[K]V` entries by key after any insertion because map growth reallocates bucket storage.
- Buffer new map insertions into a slice during `for k, v in m` loops because growth rehashes buckets.
- Use `for &item in items` or `for _, &val in m` when mutating struct elements in place or reading large structs.
- Write explicit `clone_<type>` and `destroy_<type>` procedures for structs owning heap slices, strings, dynamic arrays, or maps.
- Accept caller-provided destination slices `buf: []u8` for formatting helpers instead of returning slices of local `[N]u8` arrays.
- Call `clear(&arr)` only to reuse allocated capacity after freeing owned children, and call `delete(arr)` at final teardown.
- Preallocate known sizes with `reserve(&arr, n)` or `reserve(&m, n)` and build loop strings using `strings.Builder`.

### Types, Zero Values, Unions, and Control Flow

- Design structs so default zero-initialization represents a valid idle state ("make the zero value useful").
- Wrap optional primitives where zero is valid (such as indices or handles) in `Maybe(T)` or start enums with `.None = 0`.
- Unwrap `union` and `any` values using exhaustive `switch v in u` or two-value `val, ok := u.(T)` checks.
- Prefer exhaustive `switch` statements over `#partial switch` on domain enums and unions so new variants trigger compile checks.
- Use two-value map lookups `val, ok := m[key]` or `key in m` whenever `0`, `false`, or `""` is valid.
- Define `distinct` types for domain IDs, units, and handles to prevent accidental parameter swaps at compile time.
- Model flag sets with `bit_set[My_Enum]` instead of manual bitmask integer shifts.
- Use `#soa` slices and `matrix[R, C]f32` primitives for data-oriented hot loops instead of pointer-chasing object graphs.

### Procedures, Error Handling, and Scoping

- Place `defer` in the lexical scope that owns the resource because Odin executes `defer` at block exit, not procedure exit.
- Annotate fallible procedures with `@(require_results)` so callers cannot silently discard trailing status or error returns.
- Guard partial allocations with `defer if !ok { delete(res) }` immediately after acquisition before any later `or_return`.
- Reserve `or_else` for benign optional lookups and propagate I/O, allocation, or strict parsing errors with `or_return`.
- Reserve `assert` for side-effect-free internal programmer invariants because `-disable-assert` removes `assert` calls in release builds.
- Validate untrusted external inputs with explicit `if` branches returning typed error enums, or use `ensure` for fatal invariants.
- Use signed `int` for indices and lengths, `#reverse for` for countdown loops, and range checks before narrowing integer casts.
- Return integer exit codes from a `Runner` and keep `os.exit()` strictly inside `main :: proc()`.

### C Interoperability and Raw Pointers

- Mark C callback procedures `proc "c"` and restore `context = runtime.default_context()` or `user_data` before calling Odin packages.
- Convert dynamic Odin strings with `strings.clone_to_cstring` and `defer delete` before passing them to C APIs.
- Keep `[^]T` multi-pointers confined to thin FFI wrappers and guard `ptr != nil && count > 0` before slicing.
- Convert validated C array pointers immediately to bounds-checked Odin slices with `ptr[:count]` or `slice.from_ptr`.
- Map C headers using `core:c` ABI types (`c.int`, `c.long`, `c.size_t`, `c.bool`) instead of platform-varying Odin `int`.
- Verify C-ABI struct sizes and offsets at compile time with `#assert(size_of(T) == ...)` and `offset_of`.
- Keep `foreign` blocks inside a dedicated binding package and expose idiomatic Odin wrappers to application packages.
- Free buffers allocated by C libraries with the paired C free procedure instead of Odin `delete` or `free`.

### Concurrency, Atomics, and Thread Isolation

- Leave `t.init_context = nil` on `core:thread` workers so each thread creates an isolated `context.temp_allocator`.
- Never share a parent arena or unsynchronized `context.temp_allocator` across concurrent `core:thread` workers.
- Wrap `sync.Mutex` critical sections with `if sync.guard(&mu)` or `sync.mutex_lock(&mu); defer sync.mutex_unlock(&mu)`.
- Access cross-thread stop flags and counters with `sync.atomic_load` and `sync.atomic_store` instead of plain shared variables.
- Pass ownership of work items through `core:sync/chan` channels or `thread.Pool` tasks instead of ad-hoc shared globals.
- Always pair `thread.create` with `thread.join` and `thread.destroy` so worker handles and stacks release cleanly.
- Pass explicit thread-safe allocators when worker threads allocate data returned to the main thread.
- Keep lock scopes small and never invoke blocking I/O or external callbacks while holding a `sync.Mutex`.

### I/O, UTF-8, Security, and Time

- Iterate UTF-8 code points with `for r, idx in s` and slice text on rune boundaries using `core:unicode/utf8`.
- Remember that `len(s)` returns UTF-8 byte length while `utf8.rune_count_in_string(s)` counts Unicode runes.
- Fill session tokens, nonces, and secret keys with `crypto.rand_bytes` from `core:crypto`, never `core:math/rand`.
- Measure elapsed durations, frame deltas, and timeouts with monotonic `time.tick_now()` and `time.tick_since()`, reserving `time.now()` for timestamps.
- Pass `vmem.arena_allocator(&arena)` to `core:encoding/json.unmarshal` and release decoded allocations via `defer vmem.arena_destroy(&arena)`.
- Close every `^os.File` handle with `defer os.close(file)` immediately after checking the open status.
- Parse CLI flags with `flags.parse(&opts, args, .Unix)` instead of `flags.parse_or_exit` so CLI parsing remains unit-testable.
- Normalize and verify untrusted relative paths inside a fixed root directory before opening or deleting files.

### Testing, Builds, and Static Verification

- Run `odin check <pkg> -vet -strict-style -disallow-do` and `odin test <pkg> -vet` on every CI build.
- Keep `core:testing`'s default `mem.Tracking_Allocator` active in `@(test)` procedures instead of silently replacing `context.allocator`.
- Isolate `@(test)` state in local variables and temporary directories cleaned up with `defer` or `testing.cleanup`.
- Keep runtime bounds checks enabled in release builds (`-o:speed` without global `-no-bounds-check`).
- Limit `#no_bounds_check` strictly to profiled inner loops with proven index bounds invariants.
- Test CLI `Runner` pipelines in-process by injecting `bytes.Buffer` `io.Stream` handles and asserting returned exit codes.
- Write `//` doc comments directly above exported symbols and run `odin doc .` to verify documentation extraction.
- Format all modified `.odin` files with `odinfmt` and verify zero formatting drift in CI.

### Authoritative Lookup Resources

Use these permissive `Zlib`-licensed official Odin references when verifying semantics, allocators, FFI contracts, and core library APIs:

- [Official Odin Overview](https://odin-lang.org/docs/overview/) (`Zlib`): Core language specification for `context`, allocators, `defer`, arrays, slices, maps, unions, `or_return`, `or_else`, and C interop.
- [Official Odin FAQ](https://odin-lang.org/docs/faq/) (`Zlib`): Design rationale for manual memory management, `context.temp_allocator`, zero-initialization, and explicit allocators.
- [core:mem Documentation](https://pkg.odin-lang.org/core/mem/) (`Zlib`): Allocator interfaces, `mem.Arena`, `mem.Tracking_Allocator`, and memory helpers.
- [core:mem/virtual Documentation](https://pkg.odin-lang.org/core/mem/virtual/) (`Zlib`): Virtual-memory growing arenas (`vmem.Arena`), `arena_temp_begin`, `arena_temp_end`, and bulk resets.
- [core:strings Documentation](https://pkg.odin-lang.org/core/strings/) (`Zlib`): `strings.Builder`, `strings.clone`, and `strings.clone_to_cstring` conversion utilities.
- [core:flags Documentation](https://pkg.odin-lang.org/core/flags/) (`Zlib`): Struct-tagged CLI argument parsing with `flags.parse` and validation error types.
- [core:c Documentation](https://pkg.odin-lang.org/core/c/) (`Zlib`): Platform-portable C ABI integer and primitive types (`c.int`, `c.long`, `c.size_t`, `c.bool`).
- [core:thread Documentation](https://pkg.odin-lang.org/core/thread/) (`Zlib`): OS thread creation, `init_context` isolation, `thread.Pool`, and thread teardown.
- [core:sync Documentation](https://pkg.odin-lang.org/core/sync/) (`Zlib`): `sync.Mutex`, `sync.guard`, `sync.RW_Mutex`, `sync.Cond`, and atomic memory-ordering operations.
- [core:unicode/utf8 Documentation](https://pkg.odin-lang.org/core/unicode/utf8/) (`Zlib`): UTF-8 rune counting, decoding, validation, and safe boundary slicing.
- [core:crypto Documentation](https://pkg.odin-lang.org/core/crypto/) (`Zlib`): Cryptographically secure system entropy (`crypto.rand_bytes`) and cryptographic primitives.
- [core:time Documentation](https://pkg.odin-lang.org/core/time/) (`Zlib`): Monotonic `time.tick_now()`, `time.tick_since()`, `time.Stopwatch`, and wall-clock `time.now()`.
- [core:testing Documentation](https://pkg.odin-lang.org/core/testing/) (`Zlib`): Built-in `@(test)` runner, `testing.expect_value`, `testing.cleanup`, and leak tracking.
- [core:encoding/json Documentation](https://pkg.odin-lang.org/core/encoding/json/) (`Zlib`): JSON marshaling, `json.unmarshal` allocator ownership, and `json.destroy_value`.
- [Official Odin Repository](https://github.com/odin-lang/Odin) (`Zlib`): Compiler flags (`-vet`, `-strict-style`, `-disallow-do`, `-no-bounds-check`) and core library source code.
