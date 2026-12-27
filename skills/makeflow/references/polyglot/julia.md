# Polyglot Stack Guide: Julia

This guide covers detection markers, test and lint commands, smoke test templates, and isolation rules for Julia.

## 1. Detection Markers

Look for these files when scanning a Julia package or subproject:

- `Project.toml`, `Manifest.toml`, `*.jl`

## 2. Standard Commands

Run these commands inside the Julia subproject directory:

- Targeted Test: `julia --project -e 'using Pkg; Pkg.test()'`
- Parallel Test: `julia --project -t <N> -e 'using Pkg; Pkg.test()'`
- Format: `julia --project -e 'using JuliaFormatter; format(".")'`
- Lint (Type & Call Analysis): `julia --project -e 'using JET; report_package()'`
- Package Hygiene: `julia --project -e 'using Aqua, <Pkg>; Aqua.test_all(<Pkg>)'`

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

- **Project Convention Detection**: Inspect `docs/make.jl` and `docs/Project.toml` for `Documenter.jl` setup at Target 15 (`SCAR-PROC-0159`).
- **Idiomatic Doc Comment Standard**: Write triple-quoted Julia docstrings with signature headers and examples above exported functions and types.
- **Documentation Tree Assembly Command**: Run `julia --project=docs docs/make.jl` to build and verify the `Documenter.jl` documentation tree.
- **Documentation Anti-Patterns to Flag at Target 40**: Flag missing `@docs` blocks in `Documenter.jl`, stale method signatures, or undocumented exported symbols.

## Testable Script Pattern (Runner)

Implement the six-stage `SCAR-ARCH-0005` lifecycle from [`14_design_patterns_and_architecture.md`](../14_design_patterns_and_architecture.md) using multiple dispatch over an `AbstractScript` type and an `execute()` runner.
Pass `IOBuffer` streams in `Test` suites and return integer exit codes instead of calling `exit()` inside business logic.

```julia
module ScriptRunner

export AbstractScript, ScriptExitError, parse_args, setup, run_script, cleanup, execute

abstract type AbstractScript end

struct ScriptExitError <: Exception
    exit_code::Int
    message::String
end

parse_args(::AbstractScript, ::AbstractVector{<:AbstractString}) = nothing
setup(::AbstractScript) = nothing
cleanup(::AbstractScript, ::Int) = nothing

function execute(
    script::AbstractScript,
    args::AbstractVector{<:AbstractString};
    stdin_io::IO = stdin,
    stdout_io::IO = stdout,
    stderr_io::IO = stderr,
)::Int
    exit_code = 0
    try
        parsed = parse_args(script, args)
        state = setup(script, parsed)
        exit_code = Int(run_script(script, state, stdin_io, stdout_io, stderr_io))
    catch err
        if err isa ScriptExitError
            exit_code = err.exit_code
            println(stderr_io, err.message)
        else
            exit_code = 1
            println(stderr_io, "Error: ", sprint(showerror, err))
        end
    finally
        cleanup(script, exit_code)
    end
    return exit_code
end

setup(script::AbstractScript, ::Nothing) = setup(script)
setup(::AbstractScript, parsed) = parsed

struct SyncTaskScript <: AbstractScript end

function parse_args(::SyncTaskScript, args::AbstractVector{<:AbstractString})
    dry_run = false
    for arg in args
        if arg == "--dry-run"
            dry_run = true
        else
            throw(ScriptExitError(2, "Error: unknown flag $arg"))
        end
    end
    return (dry_run = dry_run,)
end

setup(::SyncTaskScript, parsed::NamedTuple) = parsed

function run_script(
    ::SyncTaskScript,
    state::NamedTuple,
    ::IO,
    stdout_io::IO,
    ::IO,
)::Int
    println(stdout_io, "Sync complete (dry_run=", state.dry_run, ").")
    return 0
end

end

# Thin bin/sync_task.jl entrypoint:
# using MyPkg.ScriptRunner
# exit(execute(ScriptRunner.SyncTaskScript(), ARGS))
```

## Idiomatic Design Defaults

Apply these practical defaults alongside strict static tooling (`JET.jl`, `Aqua.jl`, `JuliaFormatter.jl`, `Pkg.test()`) when writing Julia code.

### Type Stability, Structs, and Multiple Dispatch

- Parameterize struct fields with concrete type parameters (`struct Point{T<:Real}; x::T; y::T; end`). Avoid abstract field types like `Real` or `AbstractVector`.
- Prefer immutable `struct` definitions by default so the compiler stack-allocates values cleanly.
- Use concrete container types like `Vector{Float64}` instead of `Vector{Any}` on compute paths.
- Keep compute kernels inside type-stable functions that return one concrete type across branches.
- Initialize loop accumulators with `zero(eltype(x))` or `oftype(x, 0)` instead of literal `0`.
- Pass shared state as function parameters instead of reading non-`const` globals inside hot loops.
- Declare module constants with `const`. Wrap mutable module state in typed `const STATE = Ref{T}(...)` containers.
- Split dynamic container extraction from hot loops with a function barrier so LLVM specializes the inner loop.
- Bind captured variables inside `let x = x` around closures, `do`-blocks, and generators to avoid `Core.Box` allocations.
- Reserve `Val{T}()` dispatch for small compile-time constants. Pass variable runtime values as normal arguments.
- Use abstract argument types like `AbstractVector{<:Real}` in function signatures while keeping struct fields concrete.

### Memory Layout, Allocation Control, and Views

- Iterate multi-dimensional Julia arrays in column-major order with the first index varying fastest inside the innermost loop.
- Wrap array slices inside `@views` or call `view(A, :, j)` to avoid temporary slice copies.
- Fuse elementwise array operations with dot-broadcast syntax (`@. y = a * x + b`) to avoid intermediate vectors.
- Pre-allocate output buffers outside loops and mutate them with bang-suffixed methods (`mul!`, `copyto!`, `sort!`).
- Write direct scalar loops when clearer than vectorized expressions because Julia compiles loops to native code.
- Prefer `Tuple` or `NamedTuple` over heap-allocated `Vector` or `Dict` objects for small fixed-size records.
- Avoid repeated string concatenation in loops. Build large strings with `IOBuffer` or `join`.
- Measure runtime and allocations with `BenchmarkTools.@btime` after warm-up instead of timing the first JIT call.

### Memory-Safe Julia and Unsafe Boundary Hygiene

- Keep default array bounds checks enabled. Treat `@inbounds` as an audited unsafe opt-out that can corrupt memory.
- Add `@inbounds` only after profiling proves overhead and after verifying every index against `axes(A)`.
- Guard custom array indexers with `@boundscheck checkbounds(A, i)` and `@propagate_inbounds` so callers opt out safely.
- Call `Base.require_one_based_indexing(A)` before any `@inbounds` loop that assumes 1-based indexing.
- Treat every `@ccall`, `ccall`, and `_jll` library call as stepping outside Julia memory guarantees.
- Match C and Fortran headers explicitly with `Cint`, `Cuint`, `Csize_t`, `Cdouble`, and `Ptr{T}` instead of `Int`.
- Pass Julia objects directly through typed `ccall` arguments. Wrap manual `pointer()`, `unsafe_load`, or `unsafe_store!` access in `GC.@preserve`.
- Check every returned C pointer against `C_NULL` and validate output buffer lengths before calling foreign code.
- Pass `own=true` to `unsafe_wrap` only for buffers allocated by the matching C `malloc` allocator.
- Initialize raw `Ptr`, `dlopen` handles, and `@cfunction` pointers inside `function __init__()` using `Ref{Ptr{Cvoid}}(C_NULL)` for precompilation safety.
- Prefer pure-Julia code or vetted stdlib wrappers over raw `unsafe_*` primitives whenever performance budgets allow.

### Task-Based Concurrency and Thread Safety

- Never index shared buffers by `Threads.threadid()` because Julia tasks migrate across OS threads and threadpools.
- Partition parallel work with `Threads.@spawn`, accumulate into task-local buffers, and merge results after `fetch`.
- Reuse heavy scratch buffers across tasks through a bounded `Channel` pool rather than thread-ID arrays.
- Never mutate shared `Dict`, `Vector`, `Set`, or `mutable struct` fields concurrently without synchronization.
- Guard unavoidable shared state mutations with `ReentrantLock` (`lock(l) do ... end`) or `@atomic` struct fields.
- Avoid acquiring locks or blocking I/O inside GC `finalizer` callbacks because GC runs on active tasks.
- Provide deterministic `close()` and `do`-block resource managers instead of relying on GC `finalizer` timing.
- Use task-local `Random.default_rng()` for threaded draws. Assign independent seeded `Xoshiro` instances per chunk for reproducible streams.
- Set `LinearAlgebra.BLAS.set_num_threads(1)` inside outer Julia threaded loops. Test multithreaded suites under `julia -t auto`.

### Packages, Interfaces, Strings, and Numeric Semantics

- Avoid type piracy by owning either the function or at least one concrete argument type.
- Use comprehensions (`[Int[] for _ in 1:n]`) instead of `fill(Int[], n)` when initializing arrays of mutable objects.
- Iterate generic `AbstractArray` inputs with `eachindex(A)`, `axes(A, d)`, `firstindex`, and `lastindex` instead of `1:length(A)`.
- Iterate UTF-8 `String` values with `for c in s`, `eachindex(s)`, `nextind`, and `prevind` instead of byte arithmetic.
- Use `Base.checked_add`, `Base.checked_mul`, `widemul`, or `BigInt` when `Int64` overflow would silently corrupt results.
- Handle three-valued `missing` comparisons with `isequal`, `coalesce`, `ismissing`, or `skipmissing` instead of branching on `==`.
- Keep `@generated` functions pure functions of argument types only. Prefer normal multiple dispatch or compile-time macros.
- Avoid calling `eval` inside functions at runtime. Route dynamic dispatch through dictionaries, explicit parsers, or multiple dispatch.
- Use `Base.invokelatest` only at true dynamic world-age boundaries like interactive plugin hooks or REPL evaluation.

### Static Analysis and Quality Tooling

- Run `Pkg.test()` inside the active `Project.toml` environment on every slice for reproducible test isolation.
- Run `JET.report_package()` to detect undefined variables, broken method dispatches, and type instabilities automatically.
- Run `Aqua.test_all(<Pkg>)` in tests to catch method ambiguities, undefined exports, stale dependencies, and type piracy.
- Format code with `JuliaFormatter.jl` and follow Julia Style Guide naming (`lowercase` functions, `CamelCase` types, `!` suffixes).
- Inspect hot kernels with `@code_warntype` to eliminate red `Any` or `Core.Box` entries before optimizing.

### Authoritative Lookup Resources

- [Official Julia v1 Manual (MIT)](https://docs.julialang.org/en/v1/)
- [Julia Performance Tips (MIT)](https://docs.julialang.org/en/v1/manual/performance-tips/)
- [Julia Style Guide (MIT)](https://docs.julialang.org/en/v1/manual/style-guide/)
- [Noteworthy Differences from Other Languages (MIT)](https://docs.julialang.org/en/v1/manual/noteworthy-differences/)
- [Julia Multi-Threading Manual (MIT)](https://docs.julialang.org/en/v1/manual/multi-threading/)
- [Calling C and Fortran Code (MIT)](https://docs.julialang.org/en/v1/manual/calling-c-and-fortran-code/)
- [Bounds Checking Developer Documentation (MIT)](https://docs.julialang.org/en/v1/devdocs/boundscheck/)
- [Julia Interfaces Manual (MIT)](https://docs.julialang.org/en/v1/manual/interfaces/)
- [Julia Strings and UTF-8 Manual (MIT)](https://docs.julialang.org/en/v1/manual/strings/)
- [Julia Integers and Floating-Point Numbers (MIT)](https://docs.julialang.org/en/v1/manual/integers-and-floating-point-numbers/)
- [Julia Modules and Precompilation Manual (MIT)](https://docs.julialang.org/en/v1/manual/modules/)
- [Julia Metaprogramming and World Age Manual (MIT)](https://docs.julialang.org/en/v1/manual/metaprogramming/)
