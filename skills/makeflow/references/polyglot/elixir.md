# Polyglot Stack Guide: Elixir

This guide covers detection markers, test and lint commands, smoke test templates, database isolation, the testable script pattern, and Idiomatic Design Defaults for Elixir subprojects.

## 1. Detection Markers

Look for these files when scanning an Elixir application:

- `mix.exs`, `mix.lock`

## 2. Standard Commands

Run these commands inside the Mix project directory:

- Targeted Test: `mix test <path_to_test>`
- Parallel Test: `mix test --max-cases <N>` (runs `async: true` test modules in parallel by default)
- Format: `mix format --check-formatted`
- Lint: `mix credo --strict`
- Strict Static Analysis: run `mix compile --warnings-as-errors`, `mix credo --strict`, and `mix dialyzer` (`dialyxir`) to enforce mechanical checks at zero scar-token cost

## 3. Smoke Test Template

If no test exists, create `test/smoke_test.exs`:

```elixir
defmodule SmokeTest do
  use ExUnit.Case

  test "smoke test harness" do
    assert true
  end
end
```

## 4. Test Database Isolation

Follow three database isolation rules in Elixir tests:

1. Enable `Ecto.Adapters.SQL.Sandbox` so every test runs inside an isolated SQL transaction that rolls back on exit.
2. In `config/test.exs`, make sure that `database:` points to a dedicated test database such as `<app>_test`.
3. Set `pool: Ecto.Adapters.SQL.Sandbox` so database writes never leak across test runs.

## Idiomatic Directory and Module Structure

- **Library and Domain Layer**: Place domain contexts, schemas, and pure modules in `lib/<app>/`. Keep contexts independent of web transport layers.
- **Executable Entrypoints and Controllers**: Keep Phoenix controllers in `lib/<app>_web/` and Mix tasks in `lib/mix/tasks/` as thin callers of `lib/<app>/`.
- **Test Suite Placement and Naming**: Mirror the `lib/` tree inside `test/` using the `*_test.exs` suffix and load `test/test_helper.exs` first.
- **Structural Anti-Patterns to Flag at Target 15**: Flag `lib/<app>/` modules that call `lib/<app>_web/`, raw `Repo` queries in controllers, or tests without `_test.exs`.

## Code Documentation Standards and Tree Assembly

- **Project Convention Detection**: Inspect `mix.exs` for `:ex_doc` (`ex_doc`) dependencies and `@moduledoc` usage at Target 15 (`SCAR-PROC-0159`).
- **Idiomatic Doc Comment Standard**: Write `@moduledoc`, `@doc`, and `@spec` attributes with `iex>` doctest examples on public functions.
- **Documentation Tree Assembly Command**: Run `mix docs --warnings-as-errors` to compile the HTML documentation tree and reject broken cross-references.
- **Documentation Anti-Patterns to Flag at Target 40**: Flag missing `@moduledoc` on public modules, out-of-date `@spec` types, or failing `iex>` doctests.

## Testable Script Pattern (Runner)

Implement the six-stage `SCAR-ARCH-0005` lifecycle from [`14_design_patterns_and_architecture.md`](../14_design_patterns_and_architecture.md) using an Elixir `@behaviour` and `Runner` module.
Pass `StringIO` streams in ExUnit tests and avoid calling `System.halt/1` inside business logic.

```elixir
defmodule MyApp.CLI.ScriptBehaviour do
  @type io_streams :: %{stdin: IO.device(), stdout: IO.device(), stderr: IO.device()}
  @type state :: term()

  @callback parse_args([String.t()]) :: {:ok, map()} | {:error, pos_integer(), String.t()}
  @callback setup(map()) :: {:ok, state()} | {:error, pos_integer(), String.t()}
  @callback run(state(), io_streams()) :: non_neg_integer()
  @callback cleanup(state()) :: :ok
end

defmodule MyApp.CLI.Runner do
  @spec execute(module(), [String.t()], keyword()) :: non_neg_integer()
  def execute(script_mod, args, opts \\ []) do
    streams = %{
      stdin: Keyword.get(opts, :stdin, :stdio),
      stdout: Keyword.get(opts, :stdout, :stdio),
      stderr: Keyword.get(opts, :stderr, :standard_error)
    }

    with {:ok, parsed} <- script_mod.parse_args(args),
         {:ok, state} <- script_mod.setup(parsed) do
      run_with_cleanup(script_mod, state, streams)
    else
      {:error, code, message} ->
        IO.puts(streams.stderr, message)
        code
    end
  end

  defp run_with_cleanup(script_mod, state, streams) do
    try do
      script_mod.run(state, streams)
    rescue
      exception ->
        IO.puts(streams.stderr, "Error: #{Exception.message(exception)}")
        1
    catch
      kind, reason ->
        IO.puts(streams.stderr, "Error (#{kind}): #{inspect(reason)}")
        1
    after
      script_mod.cleanup(state)
    end
  end
end

defmodule MyApp.CLI.SyncTask do
  @behaviour MyApp.CLI.ScriptBehaviour

  @impl true
  def parse_args(args) do
    case OptionParser.parse(args, strict: [dry_run: :boolean]) do
      {opts, [], []} -> {:ok, Map.new(opts)}
      {_, _, [_ | _] = invalid} -> {:error, 2, "Invalid flags: #{inspect(invalid)}"}
      {_, [_ | _] = extra, []} -> {:error, 2, "Unexpected args: #{inspect(extra)}"}
    end
  end

  @impl true
  def setup(parsed), do: {:ok, parsed}

  @impl true
  def run(_state, streams) do
    IO.puts(streams.stdout, "Sync complete.")
    0
  end

  @impl true
  def cleanup(_state), do: :ok
end

# Outermost escript main/1 entrypoint (after Runner.execute/3 cleanup finishes):
# exit_code = MyApp.CLI.Runner.execute(MyApp.CLI.SyncTask, System.argv())
# if exit_code != 0, do: System.halt(exit_code)
#
# Outermost Mix.Task run/1 entrypoint:
# case MyApp.CLI.Runner.execute(MyApp.CLI.SyncTask, args) do
#   0 -> :ok
#   code -> exit({:shutdown, code})
# end
```

## Idiomatic Design Defaults

Apply these practical defaults alongside `mix compile --warnings-as-errors`, `mix credo --strict`, and `mix dialyzer` (`dialyxir`).
Query `workflow_query_scars` with `language: "elixir"` for conditional runtime traps.

### Modules, Structs, and Pattern Matching

- Organize stateless domain logic in plain modules and structs instead of wrapping pure functions in processes.
- Keep structs compact below 32 domain fields (32 total map keys) by decomposing models into cohesive nested structs.
- Enforce required struct attributes with `@enforce_keys` and construct structs via `%Mod{...}` literals or `struct!/2`.
- Update existing structs with `%{struct | key: value}` instead of `Map.put/3` so unknown fields fail immediately.
- Use dot notation (`map.key`) or pattern matching (`%{key: val}`) for required keys, reserving `map[:key]` for optional keys.
- Pattern match explicit shapes (`{:ok, val}`, `true`, `false`) instead of relying on loose truthy `if` checks.
- Keep multi-clause functions focused on one cohesive operation and use `Protocol` for open polymorphism across types.
- Scope all custom modules, Plugs, and adapters under your own application root namespace to prevent package collisions.
- Model mutually exclusive roles and modes with explicit atoms or tagged tuples instead of overlapping boolean flags.

### Processes, GenServer, and OTP Supervision

- Introduce `GenServer` or `Agent` only when you need runtime state, concurrency, or fault isolation.
- Supervise every long-lived or background process under `Supervisor`, `DynamicSupervisor`, or `Task.Supervisor`.
- Co-locate `GenServer` client API functions and server callbacks inside one module to avoid scattered process interfaces.
- Keep `GenServer.init/1` fast and defer slow startup I/O to `handle_continue/2` via `{:ok, state, {:continue, :load}}`.
- Default to synchronous `GenServer.call/3` for natural backpressure instead of unbounded `GenServer.cast/2` producer loops.
- Keep synchronous `GenServer.call/3` call graphs acyclic, extract internal helpers for callbacks, and use finite timeouts.
- Extract only needed fields before crossing process boundaries so `GenServer.call/3` and `send/2` avoid copying large structs.
- Trap exits explicitly with `Process.flag(:trap_exit, true)` or isolate resource ownership in monitor processes when cleanup matters.
- Define `child_spec/1` with explicit `:restart` and `:shutdown` strategies on every supervised worker module.

### Tasks, ETS, and Concurrency Boundaries

- Start fallible background tasks from a `GenServer` with `Task.Supervisor.async_nolink/3` instead of linked `Task.async/1`.
- Pair every `Task.yield/2` timeout branch with `Task.shutdown(task, :brutal_kill)` to stop runaway workers and clean monitors.
- Use `Task.async_stream/3` with explicit `:max_concurrency` and `:timeout` bounds for parallel fan-out work.
- Own shared `:ets` tables in a minimal supervisor-managed owner process or configure `{:heir, pid, data}` across restarts.
- Enable `read_concurrency: true` or `write_concurrency: true` on `:ets` tables only after profiling contention patterns.
- Bind small extracted values before spawning task closures so closures never capture large unused outer-scope variables.
- Register dynamic workers with `Registry` via `{:via, Registry, ...}` instead of creating dynamic atom process names.
- Handle unexpected messages safely in `GenServer.handle_info/2` and flush stale monitor refs with `Process.demonitor(ref, [:flush])`.
- Measure elapsed durations, retry budgets, and cache TTLs with `System.monotonic_time/1` instead of `DateTime.utc_now/0`.

### Data Types, Collections, and BEAM Memory

- Compare `Date`, `DateTime`, `NaiveDateTime`, and `Decimal` structs with `Module.compare/2` instead of `<` or `>`.
- Sort struct collections with semantic comparators such as `Enum.sort(dates, Date)` instead of structural term order.
- Call `:binary.copy/1` on small sub-binaries extracted from large payloads before storing them in long-lived state or ETS.
- Prepend elements with `[item | acc]` in reducers and call `Enum.reverse/1` once instead of `acc ++ [item]`.
- Assemble large strings, templates, and wire payloads as `iodata` lists instead of repeated `<>` concatenation in loops.
- Pattern match `[]` or `[_ | _]` for list emptiness and `""` or `byte_size/1` instead of `length/1` or `String.length/1`.
- Validate public keyword option lists with `Keyword.validate!/2` and use `Map` for large or dynamic key-value collections.
- Stream large files line-by-line with `File.stream!/3` and terminate every `Stream` pipeline with `Enum.into/2` or `Stream.run/1`.
- Define `~r/.../` regexes inline inside functions or with `/E` for exports instead of module attributes on OTP 28+.

### Error Handling, Pipelines, and Control Flow

- Return `{:ok, value}` or `{:error, reason}` tuples for expected domain outcomes instead of `try`/`rescue` control flow.
- Reserve `!` bang functions and `raise` for programmer bugs, unmet invariants, or explicit fail-fast boundaries.
- Keep `with` clauses uniform by wrapping each step in a small private helper that normalizes failure tuples.
- Avoid sprawling `with ... else` blocks that flatten unrelated failure shapes from many pipeline steps.
- Tag non-tuple checks inside `with` so unmatched `nil` or `false` values never fall through silently.
- Expose separate named functions instead of option flags that change a function's return type shape.
- Start pipe chains (`|>`) with a clear data value and pass data explicitly as the first function argument.
- Use strict boolean operators (`and`, `or`, `not`) for boolean expressions and reserve `&&` and `||` for truthy values.
- Return integer exit codes from a `Runner` module. Call `System.halt/1` or `exit({:shutdown, code})` only at CLI entrypoints.

### Macros, Configuration, and Library Design

- Prefer plain functions, structs, protocols, and behaviours over `defmacro` whenever runtime abstractions suffice.
- Keep `quote` blocks inside `__using__/1` minimal and delegate runtime work to shared library helper functions.
- Expose explicit `import`, `alias`, or `require` APIs instead of requiring `use` when no compile-time hooks exist.
- Avoid transitive compile-time dependencies by keeping cross-module calls inside function bodies and auditing `mix xref graph`.
- Keep reusable libraries passive by accepting explicit options and exposing `child_spec/1` instead of `Application.get_env/3`.
- Read deployment environment variables in `config/runtime.exs` and fetch them at runtime with `Application.fetch_env!/2`.
- Reserve `Application.compile_env/3` strictly for true compile-time settings and never read runtime secrets in module attributes.
- Replace static `apply/3` calls with direct remote calls (`module.fun(args)`) or `@behaviour` callbacks for compiler checks.
- Provide clear `@type` and `@spec` contracts on all public library functions so `mix dialyzer` validates callers.

### Ecto, Persistence, and Security

- Back every Ecto uniqueness rule with a migration `unique_index` and `Ecto.Changeset.unique_constraint/3`.
- Keep `Repo.transaction/2` and `Ecto.Multi` strictly database-only, running external HTTP calls before or after commit.
- Define separate tight `Ecto.Changeset.cast/3` allowlists per trust boundary and assign privileged fields with `put_change/3`.
- Batch-load Ecto associations with `Repo.preload/3` or query joins instead of querying per record inside `Enum.map/2`.
- Bind parameters positionally in `Repo.query/3` and `fragment/1`, never interpolating runtime strings into SQL.
- Never pass untrusted strings to `String.to_atom/1`, `List.to_atom/1`, or `Module.concat/1`. Use string keys or allowlists.
- Decode untrusted data with JSON parsers, and pass `[:safe]` plus schema validation to `:erlang.binary_to_term/2`.
- Execute external tools with `System.cmd/3` discrete argument lists and scrub sensitive keys via `:env` instead of `:os.cmd/1`.
- Validate untrusted paths with `Path.safe_relative/2`, generate tokens with `:crypto.strong_rand_bytes/1`, and compare with `:crypto.hash_equals/2`.

### ExUnit Testing and Static Verification

- Run `mix compile --warnings-as-errors`, `mix format --check-formatted`, `mix credo --strict`, and `mix dialyzer` in CI.
- Enable `use ExUnit.Case, async: true` only for tests isolated from global named processes and `Application` env.
- Start OTP workers inside tests with `start_supervised!/2` so ExUnit shuts down every process synchronously on exit.
- Isolate database tests with `Ecto.Adapters.SQL.Sandbox` and grant worker access explicitly via `Sandbox.allow/3`.
- Synchronize asynchronous process tests with `assert_receive/3`, `Process.monitor/1`, or `:sys.get_state/1` instead of `Process.sleep/1`.
- Pass injectable `StringIO` devices to CLI `Runner.execute/3` calls for fast in-process command testing.
- Isolate temporary files per test using `@tag :tmp_dir` instead of fixed `/tmp` paths.
- Use `ExUnit.CaptureLog` and `:telemetry` test handlers to assert structured side effects deterministically.
- Tag slow external integration suites with `@tag :integration` so fast hermetic unit loops run in milliseconds.

### Authoritative Lookup Resources

Use these permissive open-source references when checking Elixir idioms, anti-patterns, BEAM runtime memory, Ecto, and static analysis:

- [Official Elixir Anti-Patterns Overview](https://hexdocs.pm/elixir/what-anti-patterns.html) (`Apache-2.0`): Taxonomy of Code, Design, Process, and Meta-programming anti-patterns.
- [Elixir Code-Related Anti-Patterns](https://hexdocs.pm/elixir/code-anti-patterns.html) (`Apache-2.0`): Dynamic atom creation, non-assertive map access, complex `with` clauses, and 32-field structs.
- [Elixir Design-Related Anti-Patterns](https://hexdocs.pm/elixir/design-anti-patterns.html) (`Apache-2.0`): Exceptions for control flow, boolean obsession, alternative return types, and library configuration.
- [Elixir Process-Related Anti-Patterns](https://hexdocs.pm/elixir/process-anti-patterns.html) (`Apache-2.0`): Process bottlenecks, unsupervised processes, scattered interfaces, and cross-process data copying.
- [Elixir Meta-Programming Anti-Patterns](https://hexdocs.pm/elixir/macro-anti-patterns.html) (`Apache-2.0`): Compile-time dependencies, unnecessary macros, large `quote` generation, and `use` vs `import`.
- [Official Elixir Library Guidelines](https://hexdocs.pm/elixir/library-guidelines.html) (`Apache-2.0`): Passive supervision, explicit options, structs, and public API conventions for Hex packages.
- [Elixir Naming Conventions](https://hexdocs.pm/elixir/naming-conventions.html) (`Apache-2.0`): Module, function, predicate, and bang (`!`) naming standards across the standard library.
- [Erlang/OTP Efficiency Guide](https://www.erlang.org/doc/system/efficiency_guide.html) (`Apache-2.0`): BEAM binary reference counting, sub-binary copying, `iodata`, list handling, and ETS performance.
- [Ecto Official Documentation](https://hexdocs.pm/ecto/Ecto.html) (`Apache-2.0`): Changeset validation, database constraints, transactions, preloading, and SQL Sandbox isolation.
- [Credo Documentation](https://hexdocs.pm/credo/overview.html) (`MIT`): Static code analysis checks and rationales for Elixir code quality and security boundaries.
- [Dialyxir Documentation](https://hexdocs.pm/dialyxir/readme.html) (`Apache-2.0`): Mix task integration for running Dialyzer success-typing analysis across Elixir projects.
