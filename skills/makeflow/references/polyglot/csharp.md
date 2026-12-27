# Polyglot Stack Guide: C#

This guide covers detection markers, build and test commands, smoke test templates, isolation rules, and Idiomatic Design Defaults for pure C# (`csharp`).
C# is the parent language for .NET (`dotnet`), Unity, Godot C#, and Mono runtimes.
Apply this guide to every C# project, and add [`polyglot/dotnet.md`](./dotnet.md) when targeting the .NET SDK or ASP.NET Core stack.

## 1. Detection Markers

Look for these files when scanning a C# subproject:

- `*.cs`, `*.asmdef`, `.editorconfig`

## 2. Standard Commands

Run these commands with the active C# toolchain or host test runner:

- Targeted Test: `dotnet test --filter <FullyQualifiedName>` (or Unity/Godot headless test runner)
- Parallel Test: `dotnet test -- RunConfiguration.MaxCpuCount=<N>` (runs test assemblies in parallel by default)
- Format: `dotnet format --verify-no-changes`
- Lint and Build: `dotnet build /warnaserror` (with Roslyn `CA*` and `IDE*` analyzers enabled)

## 3. Smoke Test Template

If no test suite exists, create `tests/SmokeTests.cs`:

```csharp
using Xunit;

namespace Tests;

public sealed class SmokeTests
{
    [Fact]
    public void SmokeTestHarness()
    {
        Assert.True(true);
    }
}
```

## 4. Test Isolation

Follow three isolation rules in pure C# unit tests:

1. Inject external clocks, filesystems, and network boundaries through focused interfaces or `TimeProvider`.
2. Create temporary test directories with a unique subdirectory under `Path.GetTempPath()` and delete them inside `finally` or `Dispose()`.
3. Keep unit tests free of live network calls, production credentials, and shared mutable static state.

## Idiomatic Directory and Module Structure

- **Library and Domain Layer**: Place reusable C# domain models, value types, and pure logic inside `src/<Module>/` free of host engine or CLI coupling.
- **Executable Entrypoints and Controllers**: Keep host entrypoints, scripts, and adapters thin so they delegate business logic one-way to library types.
- **Test Suite Placement and Naming**: Place unit test suites in `tests/` using `*Tests.cs` files that mirror the library namespace structure.
- **Structural Anti-Patterns to Flag at Target 15**: Flag business rules coupled to static singletons or host scripts, circular assembly references, or tests mixed inside `src/`.

## Code Documentation Standards and Tree Assembly

- **Project Convention Detection**: Inspect project files or `.editorconfig` for `<GenerateDocumentationFile>true</GenerateDocumentationFile>` and XML doc warnings at Target 15 (`SCAR-PROC-0159`).
- **Idiomatic Doc Comment Standard**: Write XML comments using `/// <summary>`, `<param name="...">`, `<returns>`, and `<exception>` tags on public C# types and members.
- **Documentation Tree Assembly Command**: Run `dotnet build -warnaserror:CS1591` or `docfx build --warningsAsErrors` to verify XML documentation completeness.
- **Documentation Anti-Patterns to Flag at Target 40**: Flag `CS1591` missing XML comment warnings, stale `<param>` names, or broken `<see cref="..."/>` references.

## Testable Script Pattern (BaseScript)

Implement the six-stage `SCAR-ARCH-0005` Template Method lifecycle from [`14_design_patterns_and_architecture.md`](../14_design_patterns_and_architecture.md) in a reusable pure C# `BaseScript` class.
Return integer exit codes from `Execute()` without calling `Environment.Exit()` inside business logic.
Read [`polyglot/dotnet.md`](./dotnet.md) for async Generic Host scripts.

```csharp
using System;
using System.IO;

namespace Tooling;

public sealed class ScriptExitException(int exitCode, string message) : Exception(message)
{
    public int ExitCode { get; } = exitCode;
}

public abstract class BaseScript
{
    protected TextReader Input { get; private set; } = Console.In;
    protected TextWriter Output { get; private set; } = Console.Out;
    protected TextWriter Error { get; private set; } = Console.Error;

    protected virtual void ParseArgs(string[] args) { }
    protected virtual void Setup() { }
    protected abstract int Run();
    protected virtual void Cleanup(int exitCode) { }

    public int Execute(
        string[] args,
        TextReader? input = null,
        TextWriter? output = null,
        TextWriter? error = null)
    {
        ArgumentNullException.ThrowIfNull(args);
        Input = input ?? Console.In;
        Output = output ?? Console.Out;
        Error = error ?? Console.Error;

        var exitCode = 0;
        try
        {
            ParseArgs(args);
            Setup();
            exitCode = Run();
        }
        catch (ScriptExitException ex)
        {
            exitCode = ex.ExitCode;
            Error.WriteLine(ex.Message);
        }
        catch (Exception ex)
        {
            exitCode = 1;
            Error.WriteLine($"Error: {ex.Message}");
        }
        finally
        {
            Cleanup(exitCode);
        }
        return exitCode;
    }
}

public sealed class SyncTaskScript : BaseScript
{
    private bool _dryRun;

    protected override void ParseArgs(string[] args)
    {
        foreach (var arg in args)
        {
            if (string.Equals(arg, "--dry-run", StringComparison.Ordinal))
            {
                _dryRun = true;
            }
            else
            {
                throw new ScriptExitException(2, $"Error: unknown flag {arg}");
            }
        }
    }

    protected override int Run()
    {
        Output.WriteLine($"Sync complete (DryRun={_dryRun}).");
        return 0;
    }
}

// Thin Program.cs entrypoint:
// return new SyncTaskScript().Execute(args);
```

## Idiomatic Design Defaults

Apply these practical C# language defaults alongside strict compiler warnings, `<Nullable>enable</Nullable>`, and Roslyn `CA*` / `IDE*` analyzers.

### Project Hygiene and Compiler Safety

- Enable `<Nullable>enable</Nullable>` and `<TreatWarningsAsErrors>true</TreatWarningsAsErrors>` so nullability and compiler diagnostics fail builds early.
- Enable `<AnalysisLevel>latest-recommended</AnalysisLevel>` (or Roslyn analyzers) and configure `.editorconfig` rules for formatting and naming consistency.
- Mark concrete classes `sealed` by default unless you design and document them explicitly for inheritance.
- Use file-scoped namespaces, target-typed `new()`, and `nameof(...)` instead of hardcoded identifier strings.
- Prefer explicit type names when the right-hand side does not make the inferred `var` type obvious.

### Type System, Value Types, and Records

- Prefer `record` and `readonly record struct` for immutable data models, value objects, and message payloads.
- Declare custom value types as `readonly struct` whenever possible so callers avoid hidden defensive copies on `readonly` fields and `in` parameters.
- Ensure every `struct` works safely in its all-zero `default(T)` state because arrays and uninitialized fields bypass parameterless constructors.
- Implement `IEquatable<T>` and override `Equals` and `GetHashCode` on custom structs used in dictionaries, sets, or LINQ lookups.
- Keep `GetHashCode()` strictly dependent on immutable fields so keys never shift hash buckets inside `Dictionary<TKey, TValue>` or `HashSet<T>`.
- Override `Equals` and `GetHashCode` with `SequenceEqual` or use immutable collections when `record` properties contain lists or arrays.
- Use `IReadOnlyList<T>`, `ReadOnlySpan<T>`, or `IEnumerable<T>` instead of covariant `Base[]` arrays to avoid runtime `ArrayTypeMismatchException`.
- Favor composition through small interfaces over deep inheritance hierarchies, and validate non-null inputs with `ArgumentNullException.ThrowIfNull`.

### Asynchronous Programming and Concurrency

- Return `Task` or `ValueTask` from every async method and restrict `async void` strictly to top-level event handlers with `try` blocks.
- Propagate `async` and `await` end to end instead of calling `.Result`, `.Wait()`, or `.GetAwaiter().GetResult()`.
- Append `.ConfigureAwait(false)` on every `await` inside reusable, host-agnostic C# libraries so continuations do not stall UI or game threads.
- Await every `ValueTask<T>` directly once and call `.AsTask()` before caching, sharing, or passing it to `Task.WhenAll`.
- Accept and forward `CancellationToken` through every async method and long loop, and dispose linked `CancellationTokenSource` instances with `using`.
- Keep `async` and `await` on methods returning tasks inside `using` or `try` blocks so resources stay alive.
- Inspect `allTasks.Exception?.InnerExceptions` after awaiting `Task.WhenAll` whenever callers must observe every concurrent fault.
- Synchronize critical sections on a dedicated private `Lock` (C# 13+) or `private readonly object`, never on `this`, `typeof(T)`, or strings.
- Guard concurrent shared collections with `ConcurrentDictionary`, immutable collections, or private locks, and wrap side-effecting `GetOrAdd` factories in `Lazy<T>`.
- Use `Random.Shared` for non-cryptographic randomness across threads instead of sharing a single `new Random()` instance.

### Resource Disposal, Events, and Memory Efficiency

- Wrap every local `IDisposable` in `using` and every `IAsyncDisposable` in `await using` so handles close and async buffers flush deterministically.
- Wrap raw unmanaged handles in `SafeHandle` subclasses instead of writing custom finalizers (`~Type`), and never access managed fields in finalizers.
- Store named delegate references for long-lived `event` subscriptions and pair every `+=` with `-=` inside `Dispose()` or teardown hooks.
- Slice rented `ArrayPool<T>` buffers to requested lengths, return them once inside `finally`, and pass `clearArray: true` for references or secrets.
- Use `Span<T>`, `ReadOnlySpan<T>`, and `Memory<T>` for slicing hot buffers without intermediate array or substring allocations.
- Constrain hot-path generic methods (`where T : IMyInterface`) to prevent boxing value types on interface calls.

### LINQ, Collections, and Closures

- Accept `IReadOnlyList<T>` or `IReadOnlyCollection<T>` on multi-pass APIs and materialize deferred `IEnumerable<T>` inputs once at boundaries.
- Return `Array.Empty<T>()` or empty read-only collections instead of `null` from collection-returning methods.
- Copy `for`-loop counters into a fresh inner local variable before capturing them inside lambdas, delegates, or `Task.Run`.
- Prefer `TryGetValue` over calling `ContainsKey` followed by an indexer lookup on `Dictionary<TKey, TValue>`.
- Pre-size `List<T>` and `Dictionary<TKey, TValue>` capacities when element counts are known ahead of loops.

### Exceptions, Arithmetic, Strings, Regex, Time, and Security

- Use bare `throw;` inside direct `catch` blocks and `ExceptionDispatchInfo.Capture(ex).Throw()` when rethrowing stored exceptions across scopes.
- Catch specific exception types or use `when` filters rather than swallowing bare `Exception` blocks silently.
- Wrap untrusted size calculations and narrowing integer casts in `checked` blocks or `Convert.ToInt32` to prevent silent `unchecked` overflow.
- Store monetary totals in `decimal` (or integer minor units) and pass an explicit `MidpointRounding` mode to every `Math.Round` call.
- Pass `StringComparison.Ordinal` or `OrdinalIgnoreCase` for technical strings and `CultureInfo.InvariantCulture` for non-UI parsing and formatting.
- Use `string.EnumerateRunes()` or `StringInfo` when truncating or counting user Unicode text so UTF-16 surrogate pairs stay intact.
- Supply an explicit finite `matchTimeout` or `RegexOptions.NonBacktracking` on every `Regex` matching untrusted input, and prefer `[GeneratedRegex]`.
- Store absolute instants with `DateTimeOffset.UtcNow` (or `TimeProvider`) and measure elapsed durations strictly with `Stopwatch.GetTimestamp()`.
- Generate tokens and salts with `RandomNumberGenerator` and compare secrets using constant-time `CryptographicOperations.FixedTimeEquals`.
- Canonicalize untrusted filesystem paths with `Path.GetFullPath()` and verify separator-terminated base directory containment after `Path.Combine`.

### Authoritative Lookup Resources

- [C# Programming Guide (CC-BY-4.0 / MIT)](https://learn.microsoft.com/en-us/dotnet/csharp/programming-guide/)
- [C# Coding Conventions (CC-BY-4.0 / MIT)](https://learn.microsoft.com/en-us/dotnet/csharp/fundamentals/coding-style/coding-conventions)
- [Framework Design Guidelines (CC-BY-4.0 / MIT)](https://learn.microsoft.com/en-us/dotnet/standard/design-guidelines/)
- [Task Asynchronous Programming Model (CC-BY-4.0 / MIT)](https://learn.microsoft.com/en-us/dotnet/csharp/asynchronous-programming/task-asynchronous-programming-model)
- [Write Safe and Efficient C# Code (CC-BY-4.0 / MIT)](https://learn.microsoft.com/en-us/dotnet/csharp/write-safe-efficient-code)
- [Implement a Dispose Method (CC-BY-4.0 / MIT)](https://learn.microsoft.com/en-us/dotnet/standard/garbage-collection/implementing-dispose)
- [Implement a DisposeAsync Method (CC-BY-4.0 / MIT)](https://learn.microsoft.com/en-us/dotnet/standard/garbage-collection/implementing-disposeasync)
- [Cancellation in Managed Threads (CC-BY-4.0 / MIT)](https://learn.microsoft.com/en-us/dotnet/standard/threading/cancellation-in-managed-threads)
- [Thread-Safe Collections (CC-BY-4.0 / MIT)](https://learn.microsoft.com/en-us/dotnet/standard/collections/thread-safe/)
- [Best Practices for Comparing Strings (CC-BY-4.0 / MIT)](https://learn.microsoft.com/en-us/dotnet/standard/base-types/best-practices-strings)
- [Best Practices for Regular Expressions (CC-BY-4.0 / MIT)](https://learn.microsoft.com/en-us/dotnet/standard/base-types/best-practices)
- [Choosing Between DateTime and DateTimeOffset (CC-BY-4.0 / MIT)](https://learn.microsoft.com/en-us/dotnet/standard/datetime/choosing-between-datetime)
- [.NET Code Analysis Quality Rules (CC-BY-4.0 / MIT)](https://learn.microsoft.com/en-us/dotnet/fundamentals/code-analysis/quality-rules/)
