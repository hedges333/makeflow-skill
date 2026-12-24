# Polyglot Stack Guide: Lua

This guide covers detection markers, test and lint commands, smoke test templates, isolation rules, the testable script pattern, and Idiomatic Design Defaults for Lua.

## 1. Detection Markers

Look for these files when scanning a Lua module or subproject:

- `*.rockspec`, `.busted`, `busted.json`, `.luacheckrc`, `*.lua`

## 2. Standard Commands

Run these commands inside the Lua subproject directory:

- Targeted Test: `busted` or `lua test.lua`
- Format: `stylua --check .` (write mode: `stylua .`)
- Lint: `luacheck .`
- Strict Static Analysis: pin `std` in `.luacheckrc` (or pass `luacheck --std lua54 .`), run `stylua --check .`, and run `busted` for mechanical checks.

## 3. Smoke Test Template

If no test exists, create `spec/smoke_spec.lua`:

```lua
describe("Smoke Test Harness", function()
  it("runs cleanly", function()
    assert.is_true(true)
  end)
end)
```

## 4. Test Data and Environment Isolation

Follow three isolation rules in Lua tests:

1. Stub external I/O or module collaborators with `busted` `stub()` or injected dependency tables.
2. Create isolated temporary paths per test and clean them up inside `after_each()` hooks.
3. Keep test helpers local so tests never leak symbols into the global `_G` table.

## Idiomatic Directory and Module Structure

- **Library and Domain Layer**: Place Lua module tables returning `local M = {}` inside `lua/` or `src/`.
- **Executable Entrypoints and Controllers**: Place thin CLI launchers in `bin/` that `require` library modules one-way without embedding business logic.
- **Test Suite Placement and Naming**: Place Busted test suites in `spec/*_spec.lua` outside runtime source directories.
- **Structural Anti-Patterns to Flag at Target 15**: Flag globals leaked without `local`, circular `require()` calls, or test code inside `src/`.

## Code Documentation Standards and Tree Assembly

- **Project Convention Detection**: Inspect `config.ld` (`LDoc`) or `.luarc.json` (`LuaLS`) annotations at Target 15 (`SCAR-PROC-0159`).
- **Idiomatic Doc Comment Standard**: Write `LDoc` comment blocks (`--- @param @treturn`) on exported module functions and tables.
- **Documentation Tree Assembly Command**: Run `ldoc .` to build the HTML documentation tree and verify module references.
- **Documentation Anti-Patterns to Flag at Target 40**: Flag untyped `LDoc` parameters, stale `@param` names, or exported module functions without doc comments.

## Testable Script Pattern (Runner)

Implement the six-stage `SCAR-ARCH-0005` lifecycle from [`14_design_patterns_and_architecture.md`](../14_design_patterns_and_architecture.md) using a composable `Runner` module.
Pass fake stream tables in Busted specs and never call `os.exit()` inside business logic.

```lua
-- lua/my_app/cli/runner.lua
local Runner = {}

--- Execute a task table with injectable streams and guaranteed cleanup.
-- @tparam table task Table defining parse_args, setup, run, and cleanup
-- @tparam table args Explicit sequence of CLI argument strings
-- @tparam[opt] table opts Optional table with stdin, stdout, stderr handles
-- @treturn number Process exit code
function Runner.execute(task, args, opts)
  opts = opts or {}
  local streams = {
    stdin = opts.stdin or io.stdin,
    stdout = opts.stdout or io.stdout,
    stderr = opts.stderr or io.stderr,
  }

  local parsed, parse_code, parse_err = task.parse_args(args or {})
  if not parsed then
    streams.stderr:write((parse_err or "Invalid arguments") .. "\n")
    return parse_code or 2
  end

  local state, setup_code, setup_err = task.setup(parsed, streams)
  if not state then
    streams.stderr:write((setup_err or "Setup failed") .. "\n")
    return setup_code or 1
  end

  local ok, result = xpcall(function()
    return task.run(state, streams)
  end, debug.traceback)

  local cleanup_ok, cleanup_err = xpcall(function()
    if task.cleanup then
      task.cleanup(state)
    end
  end, debug.traceback)

  if not cleanup_ok then
    streams.stderr:write("Cleanup error: " .. tostring(cleanup_err) .. "\n")
  end

  if not ok then
    streams.stderr:write("Error: " .. tostring(result) .. "\n")
    return 1
  end

  if not cleanup_ok then
    return 1
  end

  return type(result) == "number" and result or 0
end

-- lua/my_app/cli/sync_task.lua
local SyncTask = {}

function SyncTask.parse_args(args)
  local parsed = { dry_run = false }
  for i = 1, #args do
    if args[i] == "--dry-run" then
      parsed.dry_run = true
    else
      return nil, 2, "Unknown argument: " .. tostring(args[i])
    end
  end
  return parsed
end

function SyncTask.setup(parsed)
  return { dry_run = parsed.dry_run }
end

function SyncTask.run(state, streams)
  if state.dry_run then
    streams.stdout:write("Dry run complete.\n")
  else
    streams.stdout:write("Sync complete.\n")
  end
  return 0
end

function SyncTask.cleanup(_state)
  -- Release handles, temp paths, or locks here.
end

-- Thin bin/sync CLI launcher (outermost entrypoint only):
-- local Runner = require("my_app.cli.runner")
-- local SyncTask = require("my_app.cli.sync_task")
-- local code = Runner.execute(SyncTask, arg)
-- os.exit(code, true)

return Runner
```

## Idiomatic Design Defaults

Apply these practical defaults alongside pinned `luacheck`, `stylua --check .`, and `busted`.
Query `workflow_query_scars` with `language: "lua"` for conditional runtime traps.

### Modules, Scope, and Globals

- Declare every variable, constant, and helper function `local` to prevent silent global table pollution.
- Export module functions by returning a local table `local M = {}` without mutating `_G`.
- Avoid deprecated `module()` calls and keep file-level environments isolated under explicit lexical scoping.
- Keep loaded modules stateless and construct mutable instances through explicit `.new()` factory functions.
- Break circular `require()` dependencies by extracting shared contracts into a small leaf module.
- Use dot syntax (`M.fn`) for stateless module functions and colon syntax (`obj:method`) for stateful methods.
- Wrap object methods passed as callbacks in `function(...) return obj:method(...) end` to preserve `self`.
- Group large constant sets in local tables and use `do ... end` blocks to stay well below 200 locals.
- Bind per-iteration `local` variables inside `while` and `repeat` loops before capturing them in closures.

### Tables, Sequences, and Iteration

- Keep Lua array sequences strictly 1-based and translate zero-based external indices at boundary adapters.
- Keep array-like tables dense without `nil` holes so `#t`, `ipairs`, and `table.concat` stay well-defined.
- Track explicit length with `table.pack(...)` and `.n` whenever sequences or varargs can hold `nil`.
- Avoid inserting new keys into a table during `pairs()` or `next()` traversal by staging additions separately.
- Extract and `table.sort()` keys before emitting serialized text, digests, or snapshot assertions from `pairs()`.
- Iterate backwards (`for i = #t, 1, -1`) or compact with a write cursor when removing array items.
- Enforce strict weak ordering (`a < b`, false on equal values) inside every `table.sort` comparator.
- Allocate fresh mutable nested tables inside constructors rather than placing mutable defaults on `__index` prototypes.
- Use `rawget` and `rawset` on receiver tables inside `__index` and `__newindex` metamethods to avoid recursion.

### Types, Truthiness, and Functions

- Compare counts, strings, and tables explicitly (`count ~= 0`, `s ~= ""`, `next(t) ~= nil`) since only `false` and `nil` are falsy.
- Check `value == nil` explicitly whenever `false` is a valid distinct configuration or domain value.
- Replace `cond and a or b` with an `if` statement whenever `a` can evaluate to `false` or `nil`.
- Keep multi-return calls in final list positions without extra parentheses, or bind named locals before forwarding.
- Forward variadic arguments with `table.pack(...)` and `table.unpack(args, 1, args.n)` to preserve interior `nil` values.
- Normalize table keys consistently to strings or numbers at ingestion boundaries because `t["1"] ~= t[1]`.
- Parse decimal strings explicitly with `tonumber(str, 10)` and check for `nil` instead of relying on arithmetic coercion.
- Isolate Lua 5.1 versus 5.2+ shims (`table.unpack or unpack`, `load`) inside one dedicated `compat.lua` module.
- Return `nil, err` tuples for expected domain failures and reserve `error()` for unmet programmer invariants.

### Numbers, Precision, and Strings

- Store 64-bit IDs and nanosecond timestamps as strings or LuaJIT FFI `int64_t` when supporting 53-bit doubles.
- Check `math.maxinteger` and `math.mininteger` bounds before scaling integers in Lua 5.3+ to prevent wraparound.
- Adjust `a // b` by `+ 1` when `a % b ~= 0` and signs differ for exact zero-truncating integer division.
- Reject `NaN` and infinity explicitly via `x ~= x or x == math.huge or x == -math.huge` before comparisons.
- Convert whole floats with `math.tointeger` or `string.format("%d", n)` before serializing integer IDs in Lua 5.3+.
- Accumulate loop string output in a local table buffer and join once with `table.concat(buf)`.
- Pass `plain = true` to `string.find(s, needle, 1, true)` or escape magic characters for literal searches.
- Escape `%` as `%%` or pass a replacement function to `string.gsub` for dynamic replacement strings.
- Use `utf8.len` and `utf8.offset` for Unicode text boundaries and pin `os.setlocale("C", "numeric")` for wire floats.

### Error Handling, Resources, and Coroutines

- Wrap top-level entrypoints and runners with `xpcall(fn, debug.traceback)` so diagnostics retain stack frames.
- Wrap `xpcall` targets in zero-argument closures when code must remain portable to PUC-Rio Lua 5.1.
- Guard hot-path error formatting behind `if not ok then error(string.format(...), 2) end` instead of eager `assert`.
- Bind Lua 5.4 file handles with `local f <close> = io.open(...)` or wrap teardown in protected `xpcall` cleanup.
- Check `local f, err = io.open(path, mode)` before invoking handle methods, and pass `"rb"` or `"wb"` for binaries.
- Capture `local ok, res = coroutine.resume(co, ...)` on every call and surface `debug.traceback(co, res)` on failure.
- Check `coroutine.status(co) == "suspended"` before resuming pooled coroutines and discard `"dead"` handles immediately.
- Keep `coroutine.yield()` inside pure Lua call frames and verify `coroutine.isyieldable()` across C boundaries.
- Return integer exit codes from `Runner` modules and invoke `os.exit(code, true)` only at outermost `bin/` entrypoints.

### LuaJIT FFI and Performance

- Anchor every `ffi.new` buffer in Lua state while any C handle retains a raw pointer to that memory.
- Attach `ffi.gc(ptr, destructor)` once at allocation and disarm via `ffi.gc(ptr, nil)` before manual release.
- Test every LuaJIT FFI pointer with `ptr == nil` or `ptr ~= nil` because `NULL` `cdata` is truthy.
- Index LuaJIT FFI C arrays strictly from `0` to `n - 1` and pass explicit length to `ffi.string(ptr, len)`.
- Guard shared `ffi.cdef` declarations with `pcall(ffi.typeof, ...)` or centralize them in one FFI header module.
- Reuse long-lived FFI callbacks with explicit `cb:free()` teardown and avoid C-to-Lua callbacks in hot loops.
- Profile hot LuaJIT paths with `luajit -jv` and replace NYI calls like `pairs` with numeric `for` loops.
- Pre-size hot LuaJIT tables with `table.new(narr, nrec)` and recycle bounded scratch tables with `table.clear(t)`.
- Cache hot library functions in file locals and apply `__mode` weak metatables or caps to long-lived caches.

### Sandboxing, I/O, and Security

- Pass mode `"t"` and an explicit minimal `env` table to `load()` and `loadfile()` on untrusted input.
- Prefer structured data parsers such as JSON over executing user-supplied Lua scripts via `load()`.
- Avoid `os.execute` and `io.popen` with interpolated strings by using argv subprocess APIs or strict POSIX escaping.
- Normalize `os.execute()` and `pipe:close()` results across Lua 5.1 integer returns and Lua 5.2+ boolean tuples.
- Build script sandboxes from explicit allowlists, set `__metatable = false`, and enforce `debug.sethook` instruction limits.
- Replace `os.tmpname()` with `io.tmpfile()` or exclusive OS temp directory APIs (`mkdtemp`) with guaranteed teardown.
- Generate security tokens and nonces from OS cryptographic randomness rather than global `math.random()`.
- Measure deadlines, retry backoffs, and cache TTLs with monotonic host clocks rather than CPU-bound `os.clock()`.
- Validate external paths, sizes, and numeric sanity envelopes at I/O boundaries before dispatching irreversible actions.

### Busted Testing and Static Verification

- Pin target runtime `std` (such as `std = "lua54"` or `std = "luajit"`) in `.luacheckrc` instead of `"max"`.
- List host globals under `read_globals` in `.luacheckrc` and add `+busted` only inside `files["spec"]` overrides.
- Scope inline `-- luacheck: ignore <code>` comments to single lines with explicit numeric warning codes.
- Run `luacheck .`, `stylua --check .`, and `busted` in CI to enforce mechanical checks at zero scar cost.
- Pass injectable `stdin`, `stdout`, and `stderr` stream tables into `Runner.execute()` during in-process Busted unit tests.
- Isolate temporary files per Busted spec inside ephemeral directories cleaned up deterministically in `after_each()`.
- Reset stubbed dependencies and avoid mutating `package.loaded` shared module state across Busted test cases.
- Write `LDoc` doc comments (`--- @param @treturn`) on exported module functions and verify trees with `ldoc .`.
- Test cross-version libraries against both LuaJIT or Lua 5.1 and Lua 5.4 in CI matrices.

### Authoritative Lookup Resources

Use these permissive open-source references when checking Lua semantics, LuaJIT FFI rules, static analysis, and testing:

- [Official Lua 5.4 Reference Manual](https://www.lua.org/manual/5.4/manual.html) (`MIT`): Authoritative specification for Lua 5.4 values, metatables, weak tables, `<close>` variables, and semantics.
- [Lua 5.4 Standard Libraries](https://www.lua.org/manual/5.4/manual.html#6) (`MIT`): Official reference for `basic`, `coroutine`, `package`, `string`, `utf8`, `table`, `math`, `io`, `os`, and `debug`.
- [Lua 5.4 Pattern Matching Reference](https://www.lua.org/manual/5.4/manual.html#6.4.1) (`MIT`): Complete syntax for Lua character classes, magic characters, captures, and non-PCRE pattern boundaries.
- [Official Lua 5.1 Reference Manual](https://www.lua.org/manual/5.1/manual.html) (`MIT`): Baseline specification for Lua 5.1 and LuaJIT compatibility, double numbers, `xpcall`, and coroutine yield rules.
- [LuaJIT Official Documentation](https://luajit.org/luajit.html) (`MIT`): Overview of LuaJIT 2.x architecture, tracing compiler execution flags (`-jv`), and performance guides.
- [LuaJIT FFI Semantics](https://luajit.org/ext_ffi_semantics.html) (`MIT`): Reference for `cdata` garbage collection, `NULL` pointer comparisons, C type conversions, and callbacks.
- [LuaJIT FFI Library API](https://luajit.org/ext_ffi_api.html) (`MIT`): Official API documentation for `ffi.cdef`, `ffi.new`, `ffi.cast`, `ffi.gc`, and `ffi.string`.
- [LuaJIT Extensions](https://luajit.org/extensions.html) (`MIT`): Reference for LuaJIT extensions including `table.new`, `table.clear`, `bit`, and 64-bit integer literals.
- [Luacheck Warnings and Configuration](https://luacheck.readthedocs.io/en/stable/warnings.html) (`MIT`): Complete list of Luacheck warning codes (`111` through `631`), `std` profiles, and `read_globals` settings.
- [Busted Testing Framework](https://lunarmodules.github.io/busted/) (`MIT`): Official guide for Busted spec structure, `before_each`/`after_each` lifecycle hooks, spies, and stubs.
