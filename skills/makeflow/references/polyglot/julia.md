# Polyglot Stack Guide: Julia

This guide covers detection markers, test and lint commands, smoke test templates, and isolation rules for Julia.

## 1. Detection Markers

Look for these files when scanning a Julia package or subproject:

- `Project.toml`, `Manifest.toml`, `*.jl`

## 2. Standard Commands

Run these commands inside the Julia subproject directory:

- Targeted Test: `julia --project -e 'using Pkg; Pkg.test()'`
- Format: `julia --project -e 'using JuliaFormatter; format(".")'`
- Lint: `julia --project -e 'using JET; report_package()'`

## 3. Smoke Test Template

If no test exists, create `test/runtests.jl`:

```julia
using Test

@testset "Smoke Test Harness" begin
    @test true
end
```

## 4. Test Data and Environment Isolation

Follow three isolation rules in Julia tests:

1. Create ephemeral scratch directories with `mktempdir() do dir ... end` so cleanup runs automatically.
2. Isolate package dependencies inside the active `Project.toml` environment instead of mutating the global Julia depot.
3. Stub external I/O or HTTP clients behind multiple-dispatch interfaces or in-memory buffers.

## Idiomatic Directory and Module Structure

- **Library and Domain Layer**: Place Julia module definitions in `src/<Pkg>.jl` and internal submodules under `src/`.
- **Executable Entrypoints and Controllers**: Place thin CLI drivers in `bin/` or `scripts/` that import the module from `src/` one-way.
- **Test Suite Placement and Naming**: Place `Test` suites under `test/` invoked from `test/runtests.jl`.
- **Structural Anti-Patterns to Flag at Target 15**: Flag top-level script execution inside `src/`, circular `include()` graphs, or untyped global variables.

## Code Documentation Standards and Tree Assembly

- **Project Convention Detection**: Inspect `docs/make.jl` and `docs/Project.toml` for `Documenter.jl` setup at Target 15 (`SCAR-PROC-159`).
- **Idiomatic Doc Comment Standard**: Write triple-quoted Julia docstrings with signature headers and examples above exported functions and types.
- **Documentation Tree Assembly Command**: Run `julia --project=docs docs/make.jl` to build and verify the `Documenter.jl` documentation tree.
- **Documentation Anti-Patterns to Flag at Target 40**: Flag missing `@docs` blocks in `Documenter.jl`, stale method signatures, or undocumented exported symbols.
