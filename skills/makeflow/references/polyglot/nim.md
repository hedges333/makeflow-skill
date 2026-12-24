# Polyglot Stack Guide: Nim

This guide covers detection markers, test and lint commands, smoke test templates, isolation rules, the testable script pattern, and Idiomatic Design Defaults for Nim subprojects.

## 1. Detection Markers

Look for these files when scanning a Nim package or workspace:

- `*.nimble`, `nim.cfg`, `config.nims`, `*.nim`

## 2. Standard Commands

Run these commands inside the Nimble package root:

- Targeted Test: `nim c -r tests/t_<name>.nim` or `nimble test`
- Suite Runner: `testament pattern "tests/t_*.nim"`
- Lint and Type Check: `nim check --warningAsError[UnusedImport]:on --warningAsError[BareExcept]:on --warningAsError[GcUnsafe]:on <file>.nim`
- Format: `nph --check <path>` or `nimpretty <file>.nim`
- Strict Static Analysis: run `nim check --warningAsError[UnusedImport]:on --warningAsError[BareExcept]:on --warningAsError[GcUnsafe]:on --styleCheck:error`, `nim c --mm:orc --warningAsError[GcUnsafe]:on`, `nimble test`, and `nph --check` (`nimpretty`) to enforce mechanical checks at zero scar-token cost

## 3. Smoke Test Template

If no unit test exists, create `tests/t_smoke.nim`:

```nim
import std/unittest

suite "Smoke Test Harness":
  test "runs cleanly":
    check true
```

## 4. Test Isolation

Follow three isolation rules in Nim tests:

1. Create scratch directories with `createTempDir` from `std/tempfiles` and remove them in `defer:` blocks.
2. Pass procedural callbacks or concept interfaces to isolate HTTP clients and external processes.
3. Point SQLite or database tests to `:memory:` connections or dedicated `*_test` databases.

## Idiomatic Directory and Module Structure

- **Library and Domain Layer**: Place submodules in `src/<pkg>/` and re-export the public API from the root `src/<pkg>.nim` module.
- **Executable Entrypoints and Controllers**: Guard CLI entrypoints with `when isMainModule:` or place binary targets in `src/<cmd>.nim` calling library modules.
- **Test Suite Placement and Naming**: Place Testament and `std/unittest` files in `tests/` using the `tests/t_<name>.nim` prefix so `nimble test` discovers them.
- **Structural Anti-Patterns to Flag at Target 15**: Flag top-level side effects that run on `import` without `when isMainModule:`, or recursive module imports.

## Code Documentation Standards and Tree Assembly

- **Project Convention Detection**: Inspect `*.nimble` and `nim.cfg` for `nim doc` settings and `##` doc comments at Target 15 (`SCAR-PROC-0159`).
- **Idiomatic Doc Comment Standard**: Write double-hash `##` ReStructuredText or Markdown comments and `runnableExamples:` blocks on exported `*` symbols.
- **Documentation Tree Assembly Command**: Run `nim doc --project --index:on src/<pkg>.nim` to generate the HTML documentation tree and verify `runnableExamples`.
- **Documentation Anti-Patterns to Flag at Target 40**: Flag single-hash `#` comments on exported `*` procs, failing `runnableExamples`, or broken `nim doc` links.

## Testable Script Pattern (Runner)

Implement the six-stage `SCAR-ARCH-0005` lifecycle from [`14_design_patterns_and_architecture.md`](../14_design_patterns_and_architecture.md) using a Nim `Runner` object and `std/streams`.
Pass `newStringStream` buffers in `std/unittest` suites and never call `quit()` inside business logic.

```nim
import std/os
import std/parseopt
import std/streams

type
  ScriptStreams* = object
    stdin*: Stream
    stdout*: Stream
    stderr*: Stream

  SyncConfig* = object
    dryRun*: bool

  SyncState* = object
    config*: SyncConfig
    ready*: bool

  ScriptRunner*[Cfg, State] = object
    parseArgs*: proc(args: seq[string]): Cfg
    setup*: proc(cfg: Cfg): State
    run*: proc(state: var State; io: ScriptStreams): int
    cleanup*: proc(state: var State)

proc defaultStreams*(): ScriptStreams =
  result = ScriptStreams(
    stdin: newFileStream(stdin),
    stdout: newFileStream(stdout),
    stderr: newFileStream(stderr),
  )

proc execute*[Cfg, State](
    runner: ScriptRunner[Cfg, State];
    args: seq[string];
    io: ScriptStreams = defaultStreams();
): int =
  var cfg: Cfg
  try:
    cfg = runner.parseArgs(args)
  except ValueError as err:
    io.stderr.writeLine("Invalid arguments: " & err.msg)
    return 2

  var state: State
  var setupDone = false
  try:
    state = runner.setup(cfg)
    setupDone = true
    result = runner.run(state, io)
  except CatchableError as err:
    io.stderr.writeLine("Error: " & err.msg)
    result = 1
  finally:
    if setupDone:
      runner.cleanup(state)

proc parseSyncArgs*(args: seq[string]): SyncConfig =
  if args.len == 0:
    return SyncConfig()
  var parser = initOptParser(args, shortNoVal = {'n'}, longNoVal = @["dry-run"])
  for kind, key, val in parser.getopt():
    case kind
    of cmdLongOption, cmdShortOption:
      if key in ["dry-run", "n"] and val.len == 0:
        result.dryRun = true
      else:
        raise newException(ValueError, "Unknown option: " & key)
    of cmdArgument:
      raise newException(ValueError, "Unexpected argument: " & key)
    of cmdEnd:
      break

proc setupSync*(cfg: SyncConfig): SyncState =
  SyncState(config: cfg, ready: true)

proc runSync*(state: var SyncState; io: ScriptStreams): int =
  if state.config.dryRun:
    io.stdout.writeLine("Dry run complete.")
  else:
    io.stdout.writeLine("Sync complete.")
  return 0

proc cleanupSync*(state: var SyncState) =
  state.ready = false

when isMainModule:
  let runner = ScriptRunner[SyncConfig, SyncState](
    parseArgs: parseSyncArgs,
    setup: setupSync,
    run: runSync,
    cleanup: cleanupSync,
  )
  let exitCode = execute(runner, commandLineParams())
  quit(exitCode)
```

## Idiomatic Design Defaults

Apply these practical defaults alongside `nim check --warningAsError[UnusedImport]:on`, `--styleCheck:error`, `--mm:orc`, `nimble test`, and `nph --check`.
Query `workflow_query_scars` with `language: "nim"` for conditional runtime traps.

### Memory Management, ARC/ORC, and Move Semantics

- Compile applications with `--mm:orc` by default so cyclic `ref object` graphs collect deterministically without manual cycle breaking.
- Switch to `--mm:arc` only for strictly acyclic workloads or arena-indexed graphs with verified zero-cycle invariants.
- Implement `=wasMoved`, `=copy`, and `=dup` (or disable copies with `{.error.}`) whenever a type defines a custom `=destroy`.
- Guard custom `=destroy` hooks against `nil` handles so destroying a moved-from object remains a safe no-op.
- Implement `=trace` on custom `UncheckedArray` containers holding generic or `ref` fields under `--mm:orc`.
- Reserve `{.cursor.}` strictly for short-lived traversal aliases dominated by a live owning container, never for owning fields.
- Accept `openArray[T]` for read-only sequence views, `sink T` for ownership transfer, and `lent T` for read-only container borrows.
- Preallocate known output buffers with `newStringOfCap` or `newSeqOfCap` and append in place using `add` instead of `&`.
- Inspect generated lifetime hooks with `--expandArc:procName` when tuning allocation-critical hot paths.

### Types, Value Objects, and Data Containers

- Default to stack-allocated value `object` types and reserve `ref object` for shared graphs, cycles, or polymorphic hierarchies.
- Replace entire `case` object variants on branch transitions (`obj = Node(kind: nkLeaf)`) instead of mutating discriminators in place.
- Store value types (`Table`, `seq`, `object`) inside copied structs, or write explicit deep-clone helpers for nested `ref` fields.
- Collect target keys into a `seq` before deleting from `Table` or `HashSet` instead of mutating containers during iteration.
- Reference elements inside growable `seq[T]` arenas by integer index or generational handle instead of caching `addr s[i]` pointers.
- Avoid aliasing a mutable `var` container with a `var` or `lent` element view in the same call.
- Use signed `int` or `Natural` for counts and indices, and fixed-width `int64` or `uint32` for wire formats.
- Check `isNil` at boundaries on nullable `ref`, `ptr`, and `proc` parameters, or wrap absence in `std/options.Option[T]`.
- Validate `JsonNode.kind == JObject` and read optional keys via `hasKey`, `getOrDefault`, or `std/jsonutils.jsonTo`.

### Procedures, Effects, and Error Handling

- Mark pure computations as `func` (`{.noSideEffect.}`) and enable `--experimental:strictFuncs` when strict heap-mutation purity matters.
- Build return values in local variables and use explicit `return` statements instead of mutating implicit `result` before early exits.
- Catch specific `CatchableError` subclasses (`IOError`, `ValueError`) and never catch `Defect` or bare `except:` in production logic.
- Return `Option[T]` or structured `Result` types for expected domain misses instead of raising exceptions for routine control flow.
- Guard `Option.get()` with a dominating `isSome` check, or provide a fallback using `opt.get(defaultValue)`.
- Reserve `assert` strictly for debug invariants and enforce production validation with explicit `if ... raise` checks or `doAssert`.
- Prefer `case` object variants or procedural fields over `RootObj` inheritance, reserving `{.base.}` `method` for true dynamic dispatch.
- Guard executable startup inside `when isMainModule:` so importing a module in tests triggers zero top-level side effects.
- Return integer exit codes from a `Runner` and invoke `quit(exitCode)` strictly inside the outermost `when isMainModule:` block.

### C Interoperability and Raw Pointers

- Isolate `{.importc.}` bindings, `cstring` conversions, and `ptr` arithmetic behind thin, safe Nim wrapper modules.
- Keep Nim `string` owners alive in local variables across synchronous C calls, and copy retained strings into C-owned buffers.
- Pin managed `ref object` context passed to C callbacks with `GC_ref`/`GC_unref` or allocate with `createShared`/`freeShared`.
- Annotate C wrappers with `{.importc, cdecl.}` and C value structs with `{.bycopy, header: "...".}` using `cint` and `csize_t`.
- Pair `alloc`/`dealloc` on one thread, `allocShared`/`deallocShared` across threads, and free C buffers via C's paired free function.
- Guard `seq` and `openArray` FFI pointers with `if buf.len > 0: addr buf[0] else: nil` before passing to C.
- Mark every `{.exportc.}` C callback `{.cdecl, raises: [].}`, trap `CatchableError`, and return explicit C status codes.
- Represent variable-length C buffers with `ptr UncheckedArray[T]` paired with explicit length checks instead of unchecked pointer arithmetic.
- Avoid `cast` across incompatible widths or managed types and validate alignment before reinterpreting byte slices.

### Multithreading, Isolation, and Async I/O

- Compile threaded programs with `--threads:on --mm:orc` and keep worker entrypoints genuinely `{.gcsafe.}` without `{.cast(gcsafe).}` shortcuts.
- Transfer exclusive ownership of mutable `ref` graphs between threads with `std/isolation.isolate` (`Isolated[T]`) or `Channel` messages.
- Initialize `{.threadvar.}` storage lazily inside each worker thread because every new thread starts with zeroed thread-local state.
- Wrap `std/locks.Lock` critical sections in `withLock(lock):` or `acquire(lock); defer: release(lock)` to avoid lock leaks on exceptions.
- Pair `initLock`/`deinitLock`, `initCond`/`deinitCond`, and `Channel.open`/`close` inside `defer` blocks or custom `=destroy` hooks.
- Observe every `Future` with `await` or `asyncCheck` instead of `discard` so asynchronous exceptions never vanish silently.
- Use `sleepAsync`, `AsyncHttpClient`, `std/asyncnet`, and `std/asyncfile` inside `{.async.}` procs instead of blocking OS calls.
- Wrap loop-created callbacks and async closures in `std/sugar.capture` so each closure binds its iteration value instead of a shared slot.
- Reserve `waitFor` and `runForever` for top-level entrypoints and tests, never nesting `waitFor` inside active `asyncdispatch` callbacks.

### Templates, Macros, and Compile-Time Code

- Prefer plain `proc`, `func`, generics, and `{.inline.}` procs over `template` or `macro` whenever runtime abstractions suffice.
- Bind multi-use `template` parameters once into a local `let` variable to prevent duplicate side-effect evaluation.
- Keep templates hygienic by default and mark only intentional caller-visible bindings with `{.inject.}` instead of `{.dirty.}`.
- Use `bindSym` for internal library helpers and `genSym` for local temporaries inside `std/macros`, reserving `ident` for caller names.
- Keep `const` and `static:` blocks pure Nim without C FFI, branching with `when nimvm:` when compile-time behavior differs.
- Follow NEP 1 naming (`camelCase` values and procs, `PascalCase` types) and avoid names differing only by case or underscores.
- Annotate exported `enum` types with `{.pure.}` or a NEP 1 prefix so enum members never collide across imported modules.
- Validate macro AST inputs with `expectKind` and emit actionable `error(msg, node)` diagnostics pointing at the caller AST node.
- Keep `quote do:` blocks small and delegate runtime work to typed library helper procedures.

### Security, Networking, I/O, and Unicode

- Launch external commands with `std/osproc.startProcess(cmd, args = @[...], options = {poUsePath})` without `poEvalCommand`, and `defer: p.close()`.
- Generate cryptographic tokens, nonces, and keys with `std/sysrand.urandom`, calling `randomize()` once for non-security `std/random` usage.
- Validate untrusted file paths by rejecting `isAbsolute`, normalizing paths, and enforcing `isRelativeTo(candidate, baseRoot)`.
- Compile HTTPS clients with `-d:ssl`, keep `CVerifyPeer` or `CVerifyPeerUseEnvVars` enabled, and supply custom CAs via `caFile`/`caDir`.
- Set a positive millisecond `timeout` on `newHttpClient`, wrap `AsyncHttpClient` calls in `withTimeout`, and run `defer: client.close()`.
- Pass static `sql"..."` templates with `?` bound arguments in `db_connector/db_sqlite`, never interpolating runtime strings into SQL.
- Use `std/unicode` (`runeLen`, `runes`, `runeSubStr`, `validateUtf8`) for character operations on UTF-8 text instead of raw byte slicing.
- Measure elapsed intervals, retry budgets, and TTLs with `std/monotimes.getMonoTime()` instead of wall-clock `std/times.getTime()`.
- Close every `File`, `Stream`, `Socket`, and `DbConn` deterministically via `defer: handle.close()` right after opening.

### Testing, Nimble, and Static Verification

- Run `nim check` with `--warningAsError[UnusedImport]:on`, `--warningAsError[GcUnsafe]:on`, `--styleCheck:error`, `nimble test`, and `nph --check` in CI.
- Build production binaries with `-d:release --mm:orc` to retain bounds, nil, and overflow checks, avoiding `-d:danger` on services.
- Commit `nimble.lock` via `nimble lock` for applications and bound library `requires` ranges with upper major version limits.
- Isolate `std/unittest` fixtures per test using `setup:`/`teardown:` and `std/tempfiles.createTempDir` with `defer: removeDir(...)`.
- Synchronize async and threaded tests with `waitFor withTimeout` or `Channel`/`Cond` signals instead of arbitrary `std/os.sleep`.
- Test CLI `Runner` pipelines in-process by injecting `newStringStream` buffers and asserting returned integer exit codes.
- Write `##` doc comments with `runnableExamples:` on exported `*` symbols and verify them with `nim doc --project --index:on`.
- Organize integration suites behind separate Nimble tasks or tags so fast hermetic unit tests run in milliseconds.
- Enable `--styleCheck:hint` or `--styleCheck:usages` in `nim.cfg` to catch accidental case/underscore naming drift early.

### Authoritative Lookup Resources

Use these permissive open-source references when checking Nim semantics, ORC/ARC memory management, macros, standard library APIs, and style conventions:

- [Official Nim Manual](https://nim-lang.org/docs/manual.html) (`MIT`): Core specification for types, object variants, effects, `cstring` FFI, `gcsafe`, `threadvar`, and templates.
- [Nim's Memory Management Guide](https://nim-lang.org/docs/gc.html) (`MIT`): Detailed guide to `--mm:orc`, `--mm:arc`, cycle collection, and multithreaded memory behavior.
- [Nim Destructors and Move Semantics](https://nim-lang.org/docs/destructors.html) (`MIT`): Specification for `=destroy`, `=copy`, `=dup`, `=sink`, `=wasMoved`, `=trace`, `sink`, `lent`, and `{.cursor.}`.
- [NEP 1 Standard Library Style Guide](https://nim-lang.org/docs/nep1.html) (`MIT`): Official naming, style-insensitivity, and `enum` conventions for Nim modules and packages.
- [Nim Compiler User Guide](https://nim-lang.org/docs/nimc.html) (`MIT`): Build profiles (`-d:release`, `-d:danger`), `--warningAsError[...]:on`, `nim.cfg`, and `config.nims` configuration.
- [std/macros Documentation](https://nim-lang.org/docs/macros.html) (`MIT`): AST manipulation, `NimNode`, `bindSym`, `genSym`, `ident`, and hygienic macro authoring.
- [std/asyncdispatch Documentation](https://nim-lang.org/docs/asyncdispatch.html) (`MIT`): Asynchronous event loop, `Future`, `await`, `asyncCheck`, `withTimeout`, and `waitFor` rules.
- [std/isolation Documentation](https://nim-lang.org/docs/isolation.html) (`MIT`): Safe `Isolated[T]` subgraph construction and exclusive cross-thread ownership transfer.
- [std/osproc Documentation](https://nim-lang.org/docs/osproc.html) (`MIT`): Subprocess launching with `startProcess`, `execProcess`, and `ProcessOption` (`poEvalCommand` risks).
- [std/httpclient Documentation](https://nim-lang.org/docs/httpclient.html) (`MIT`): Synchronous and async HTTP clients, `timeout` configuration, TLS `verifyMode`, and socket cleanup.
- [Official Nim db_connector Package](https://github.com/nim-lang/db_connector) (`MIT`): Nim 2.x database connectors (`db_sqlite`, `db_postgres`, `db_mysql`) with `?` parameterized SQL queries.
- [Official Nimble Package Manager](https://github.com/nim-lang/nimble) (`BSD-3-Clause`): Package manifests (`*.nimble`), `requires` version bounds, and `nimble.lock` workflows.
- [Nph Nim Formatter](https://github.com/arnetheduck/nph) (`MIT`): Opinionated source code formatter supporting `--check` verification in CI pipelines.
