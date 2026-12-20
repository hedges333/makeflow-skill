# Polyglot Stack Guide: Lua

This guide covers detection markers, test and lint commands, smoke test templates, and isolation rules for Lua.

## 1. Detection Markers

Look for these files when scanning a Lua module or subproject:

- `*.rockspec`, `.busted`, `busted.json`, `.luacheckrc`, `*.lua`

## 2. Standard Commands

Run these commands inside the Lua subproject directory:

- Targeted Test: `busted` or `lua test.lua`
- Format: `stylua --check .` (write mode: `stylua .`)
- Lint: `luacheck .`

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
