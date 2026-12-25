# Polyglot Stack Guide: D

This guide covers detection markers, test and lint commands, smoke test templates, and isolation rules for D (`dlang`) packages.

## 1. Detection Markers

Look for these files when scanning a D subproject:

- `dub.json`, `dub.sdl`, `*.d`

## 2. Standard Commands

Run these commands inside the Dub package directory:

- Targeted Test: `dub test` or `dmd -unittest -main -run source/<module>.d`
- Compiler Warnings: `dmd -w -o- source/<module>.d` or `ldc2 -w -o- source/<module>.d`
- Lint: `dscanner --styleCheck source/`
- Format Check: `diff -u source/<module>.d <(dfmt source/<module>.d)`
- Format Write: `dfmt --inplace source/<module>.d`

## 3. Smoke Test Template

If no unit test exists, create `source/smoke_test.d`:

```d
module smoke_test;

unittest {
    assert(true, "Smoke test harness runs");
}
```

## 4. Test Isolation

Follow three isolation rules in D tests:

1. Create temporary test directories inside `std.file.tempDir` and remove them inside `scope(exit)` blocks.
2. Place network and storage clients behind `interface` contracts so `unittest` blocks can pass in-memory fakes.
3. Point SQLite or database integration tests to `:memory:` or dedicated `*_test` databases.

## Idiomatic Directory and Module Structure

- **Library and Domain Layer**: Place reusable Dub modules in `source/<pkg>/` with `module <pkg>.<name>` declarations matching the directory hierarchy.
- **Executable Entrypoints and Controllers**: Keep the `main()` entrypoint thin inside `source/app.d`. Delegate argument parsing and work to library modules.
- **Test Suite Placement and Naming**: Use inline `unittest` blocks for module unit checks and place integration test modules in `tests/`.
- **Structural Anti-Patterns to Flag at Target 15**: Flag `module` names that mismatch file paths, heavy logic in `source/app.d`, or network calls in `unittest` blocks.

## Code Documentation Standards and Tree Assembly

- **Project Convention Detection**: Inspect `dub.json` (`ddoxFilterArgs`) or `.ddoc` macro files for project conventions at Target 15 (`SCAR-PROC-0159`).
- **Idiomatic Doc Comment Standard**: Write `Ddoc` comments (`///` or `/** ... */`) with `Params:`, `Returns:`, and `Throws:` sections on exported symbols.
- **Documentation Tree Assembly Command**: Run `dub build --build=docs` or `dmd -D` to assemble the package documentation tree cleanly.
- **Documentation Anti-Patterns to Flag at Target 40**: Flag `Params:` entries that do not match parameter names or undocumented public symbols in `source/`.

## Testable Script Pattern (BaseScript)

Implement the `SCAR-ARCH-0005` Template Method lifecycle from [`14_design_patterns_and_architecture.md`](../14_design_patterns_and_architecture.md) in a reusable D `BaseScript` class.
Return an integer exit code from `execute` instead of calling bare process termination inside business logic.

```d
module pkg.base_script;

import std.stdio : File, stdin, stdout, stderr;

abstract class BaseScript {
    protected File input;
    protected File output;
    protected File errOut;
    protected string[] rawArgs;

    protected void parseArgs(string[] args) {
        rawArgs = args;
    }

    protected void setup() {}

    protected abstract int run();

    protected void cleanup(int exitCode) {}

    final int execute(
        string[] args,
        File input = stdin,
        File output = stdout,
        File errOut = stderr
    ) {
        this.input = input;
        this.output = output;
        this.errOut = errOut;
        int exitCode = 0;
        {
            scope(exit) {
                try {
                    cleanup(exitCode);
                } catch (Exception ex) {
                    if (exitCode == 0) {
                        exitCode = 1;
                    }
                    this.errOut.writeln("Cleanup error: ", ex.msg);
                }
            }
            try {
                parseArgs(args);
                setup();
                exitCode = run();
            } catch (Exception ex) {
                exitCode = 1;
                this.errOut.writeln("Error: ", ex.msg);
            }
        }
        return exitCode;
    }
}
```

Pass `File.tmpfile()` instances into `execute` inside `unittest` blocks so CLI scripts run in-process without OS subprocesses.

## Idiomatic Design Defaults

Apply these practical defaults alongside `dscanner`, `dub test`, and `dmd` or `ldc2 -w` when writing D code.

### Memory Safety, `@safe` Default, and Lifetime Hygiene

- Annotate modules and public APIs `@safe` by default so the compiler verifies memory safety automatically.
- Isolate unavoidable pointer or FFI work inside minimal `@trusted` helpers with documented memory invariants.
- Let generic templates infer `@safe`, `pure`, `nothrow`, and `@nogc` instead of stamping `@trusted` on templates.
- Compile with `-preview=dip1000` so the compiler blocks escaping pointers or slices into local stack frames.
- Mark non-escaping slice and pointer parameters `scope` and annotate returned borrows with `return scope` or `return ref`.
- Call `.dup` or `.idup` whenever a slice of a local static array `T[N]` must outlive its stack frame.
- Prefer bounds-checked slices over raw pointer arithmetic across application logic and domain libraries.

### Slices, Ownership, and Value Semantics

- Keep slice ownership explicit and call `.dup` or `.idup` before mutating shared buffers.
- Pass slices by `ref` when callers expect `~=` appends to remain visible after reallocation.
- Audit every `assumeSafeAppend` call to prove zero live sibling slices reference trailing elements.
- Preallocate loop-built arrays and strings with `reserve` or `std.array.appender` to cut repeated allocations.
- Check slice emptiness explicitly with `slice.length == 0` or `slice.empty` instead of `if (slice)`.
- Never store self-referential interior pointers inside D `struct` types because structs relocate via bitwise moves.
- Define explicit copy constructors (`this(ref return scope inout T rhs)`) instead of legacy `this(this)` postblits.
- Use `@disable this(this)` or `@disable this(ref typeof(this))` on unique-ownership RAII resource structs.
- Keep `struct` field defaults `null` or `immutable` so `T.init` never shares mutable heap objects across instances.
- Use `foreach (ref item; items)` to mutate `struct` elements in place and `foreach (ref const item; items)` for large reads.

### Ranges, Pipelines, and Phobos Algorithms

- Compose lazy Phobos `std.range` and `std.algorithm` pipelines to avoid temporary array allocations.
- Require `isForwardRange` and call `r.save` before multipass traversal instead of copying range variables directly.
- Use `byLineCopy` or `.idup` when storing elements from transient ranges like `File.byLine` and `File.byChunk`.
- Constrain generic templates with `std.range.primitives` traits like `isInputRange`, `isForwardRange`, and `ElementType`.
- Use Uniform Function Call Syntax (UFCS) chains to keep multi-step range transformations readable from left to right.

### GC Control, `@nogc`, and C Interoperability

- Annotate real-time, audio, and hot-loop functions `@nogc` and inspect implicit allocations with `dmd -vgc` or `ldc2 -vgc`.
- Use `static immutable` arrays, fixed `T[N]` buffers, and `scope` delegates to prevent hidden GC heap allocations.
- Never allocate GC memory or dereference GC-managed fields inside class `~this()` destructors.
- Release files, sockets, and OS handles deterministically via `scope(exit)`, stack `struct` RAII, or explicit `close()`.
- Register manual `malloc` or custom-allocator buffers holding GC pointers with `GC.addRange` and `GC.removeRange`.
- Convert D `string` values with `std.string.toStringz` or `std.utf.toUTFz` before calling `extern(C)` APIs.
- Pin GC-allocated buffers retained by C libraries using `GC.addRoot` or allocate them with `malloc`.
- Map platform-dependent C types with `core.stdc.config` (`c_long`, `c_ulong`) and `core.stdc.stdint` widths.
- Mark every `extern(C)` callback `nothrow` and trap `Exception` internally before returning to C frames.

### Concurrency, TLS, and `shared` Synchronization

- Remember that unqualified module globals and `static` variables use thread-local storage (TLS) by default.
- Prefer message passing with `immutable` payloads via `std.concurrency.send` and `receive` for thread coordination.
- Restrict `__gshared` to C `extern` bindings or audited low-level state guarded by explicit synchronization.
- Use `core.atomic` (`atomicLoad`, `atomicStore`, `atomicOp`, `cas`) for all lock-free `shared` scalar operations.
- Guard `shared` composite structures with `core.sync.mutex.Mutex` or `synchronized` before casting away `shared` inside locked scopes.
- Use `std.parallelism.parallel` only on data-independent loop iterations free of unsynchronized shared writes.

### Error Handling, Types, Strings, and Module Hygiene

- Catch recoverable `Exception` subclasses in application handlers instead of catching `Throwable` or unrecoverable `Error`.
- Never cast away `const` or `immutable` to mutate data. Build immutable results in `pure` functions or verified `assumeUnique`.
- Define a matching `toHash` whenever implementing custom `opEquals` on associative array key types.
- Compare class references against `null` strictly with `obj is null` and `obj !is null`.
- Snapshot `aa.keys` before removing associative array entries and re-query `key in aa` after insertions or `.rehash`.
- Wrap strings explicitly with `std.utf.byCodeUnit`, `byDchar`, or `std.uni.byGrapheme` instead of relying on implicit auto-decoding.
- Initialize `float`, `double`, and `real` accumulators explicitly because default floating-point values start at `NaN`.
- Guard signed values with `x >= 0` before comparing against unsigned `size_t` lengths like `arr.length`.
- Avoid `static this()` and `shared static this()` across mutually importing modules to prevent startup cycle errors.

### Static Analysis and Quality Tooling

- Run `dub test` inside the package root and compile with `-w` to treat warnings as build failures.
- Run `dscanner --styleCheck source/` to catch syntax, naming, and style issues mechanically before review.
- Format modified files with `dfmt --inplace` and check formatting via `diff -u` against `dfmt` output.
- Follow the official D Style Guide (`PascalCase` types, `camelCase` functions and variables, lowercase module names).

### Authoritative Lookup Resources

- [Official D Language Specification (BSL-1.0)](https://dlang.org/spec/spec.html)
- [Memory-Safe-D Specification (BSL-1.0)](https://dlang.org/spec/memory-safe-d-spec.html)
- [D Arrays and Slices Specification (BSL-1.0)](https://dlang.org/spec/arrays.html)
- [D Slices Article by Steven Schveighoffer (BSL-1.0)](https://dlang.org/articles/d-array-article.html)
- [D Structs and Copy Constructors Specification (BSL-1.0)](https://dlang.org/spec/struct.html)
- [D Const and Immutable Specification (BSL-1.0)](https://dlang.org/spec/const3.html)
- [D Garbage Collection Specification (BSL-1.0)](https://dlang.org/spec/garbage.html)
- [Interfacing to C Specification (BSL-1.0)](https://dlang.org/spec/interfaceToC.html)
- [Migrating to Shared Article (BSL-1.0)](https://dlang.org/articles/migrate-to-shared.html)
- [Phobos Range Primitives Documentation (BSL-1.0)](https://dlang.org/phobos/std_range_primitives.html)
- [Phobos core.atomic Documentation (BSL-1.0)](https://dlang.org/phobos/core_atomic.html)
- [D Statements and Foreach Reference (BSL-1.0)](https://dlang.org/spec/statement.html#ForeachStatement)
- [The D Style Guide (BSL-1.0)](https://dlang.org/dstyle.html)
