# Polyglot Stack Guide: .NET

This guide covers detection markers, build commands, isolation rules, `BaseScript`, and Idiomatic Design Defaults for .NET (`dotnet`).
.NET inherits [`polyglot/csharp.md`](./csharp.md) and portable `csharp` scars automatically.
Focus this guide on .NET SDK, ASP.NET Core, EF Core, DI, and hosting workflows without duplicating C# rules.

## 1. Detection Markers

Look for these files when scanning a .NET solution or project:

- `*.csproj`, `*.sln`, `global.json`, `Directory.Build.props`, `Directory.Packages.props`, `appsettings.json`

## 2. Standard Commands

Run these commands inside the .NET project or solution directory:

- Targeted Test: `dotnet test --filter <FullyQualifiedName>`
- Parallel Test: `dotnet test -- RunConfiguration.MaxCpuCount=<N>` (runs test assemblies in parallel by default)
- Format: `dotnet format --verify-no-changes`
- Lint and Build: `dotnet build /warnaserror`

## 3. Smoke Test Template

If no test project exists, create `tests/SmokeTests.cs` with xUnit:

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

## 4. Test Database Isolation

Follow three database safety rules in .NET tests:

1. Use an open SQLite `:memory:` connection for fast relational unit tests instead of EF Core `UseInMemoryDatabase`.
2. For SQL Server or PostgreSQL integration tests, start isolated containers with Testcontainers for .NET.
3. Point `appsettings.Testing.json` only to local test databases, never to live servers.

## Idiomatic Directory and Module Structure

- **Library and Domain Layer**: Place domain models and class libraries in `src/<Project>/`. Keep domain projects independent of web or CLI hosts.
- **Executable Entrypoints and Controllers**: Keep `Program.cs` and host controllers thin inside `src/<Project>.Api/` or `src/<Project>.Cli/`. Reference domain class libraries one-way.
- **Test Suite Placement and Naming**: Place xUnit or NUnit test projects in `tests/<Project>.Tests/` with `*Tests.cs` files mirroring the source namespaces.
- **Structural Anti-Patterns to Flag at Target 15**: Flag business logic inside `Program.cs` or controllers, circular `.csproj` references, or test classes inside `src/`.

## Code Documentation Standards and Tree Assembly

- **Project Convention Detection**: Inspect `*.csproj` for `<GenerateDocumentationFile>true</GenerateDocumentationFile>` or `docfx.json` at Target 15 (`SCAR-PROC-0159`).
- **Idiomatic Doc Comment Standard**: Write XML comments using `/// <summary>`, `<param name="...">`, `<returns>`, and `<exception>` tags on public members.
- **Documentation Tree Assembly Command**: Run `dotnet build -warnaserror:CS1591` or `docfx build --warningsAsErrors` to verify the documentation tree.
- **Documentation Anti-Patterns to Flag at Target 40**: Flag `CS1591` missing XML comment warnings, stale `<param>` names, or broken `<see cref="..."/>` links.

## Testable Script Pattern (BaseScript)

Implement the `SCAR-ARCH-0005` six-stage Template Method lifecycle from [`14_design_patterns_and_architecture.md`](../14_design_patterns_and_architecture.md) for .NET CLI and Generic Host entrypoints.

1. Bind injectable `TextReader` and `TextWriter` input and output streams.
2. Parse command-line arguments from the passed array without reading global state directly.
3. Run setup for host or dependency initialization.
4. Execute core logic asynchronously with cancellation support.
5. Run guaranteed cleanup inside `finally`.
6. Trap exceptions and return an integer exit code instead of calling `Environment.Exit` inside business logic.

```csharp
using System;
using System.IO;
using System.Threading;
using System.Threading.Tasks;

namespace Tooling;

public abstract class BaseScript
{
    protected TextReader Input { get; private set; } = Console.In;
    protected TextWriter Output { get; private set; } = Console.Out;
    protected TextWriter Error { get; private set; } = Console.Error;

    protected virtual void ParseArgs(string[] args) { }
    protected virtual Task SetupAsync(CancellationToken cancellationToken) => Task.CompletedTask;
    protected abstract Task<int> RunAsync(CancellationToken cancellationToken);
    protected virtual Task CleanupAsync(int exitCode) => Task.CompletedTask;

    public async Task<int> ExecuteAsync(
        string[] args,
        TextReader? input = null,
        TextWriter? output = null,
        TextWriter? error = null,
        CancellationToken cancellationToken = default)
    {
        Input = input ?? Console.In;
        Output = output ?? Console.Out;
        Error = error ?? Console.Error;

        var exitCode = 0;
        try
        {
            ParseArgs(args);
            await SetupAsync(cancellationToken).ConfigureAwait(false);
            exitCode = await RunAsync(cancellationToken).ConfigureAwait(false);
        }
        catch (OperationCanceledException)
        {
            exitCode = 130;
        }
        catch (Exception ex)
        {
            exitCode = 1;
            await Error.WriteLineAsync($"Error: {ex.Message}").ConfigureAwait(false);
        }
        finally
        {
            await CleanupAsync(exitCode).ConfigureAwait(false);
        }

        return exitCode;
    }
}

// Program.cs: return await new MyCliScript().ExecuteAsync(args);
```

## Idiomatic Design Defaults

Apply these practical .NET SDK, ASP.NET Core, EF Core, and Generic Host defaults alongside `dotnet build /warnaserror` and Roslyn analyzers.
Query `workflow_query_scars` with `language: "dotnet"` to retrieve both `.NET` framework traps and inherited `csharp` scars.

### Project SDK, Build Hygiene, and Package Management

- Pin the .NET SDK version with `global.json` so local builds and CI runners use identical toolchains.
- Centralize NuGet package versions in `Directory.Packages.props` (`ManagePackageVersionsCentrally`) to prevent version drift across projects.
- Share `<Nullable>enable</Nullable>`, `<TreatWarningsAsErrors>true</TreatWarningsAsErrors>`, and `<AnalysisLevel>latest-recommended</AnalysisLevel>` in `Directory.Build.props`.
- Enable `<PublishTrimmed>` and `<PublishAot>` only when all libraries support Native AOT and trimming analyzers pass cleanly.
- Run `dotnet list package --vulnerable --include-transitive` in CI to catch vulnerable NuGet dependencies early.

### Dependency Injection and Generic Host Lifetimes

- Enable `ValidateScopes` and `ValidateOnBuild` in `ServiceProviderOptions` across all environments to catch captive dependencies at startup.
- Inject `IServiceScopeFactory` into singletons and `BackgroundService` workers, and open `await using var scope = factory.CreateAsyncScope()` per unit of work.
- Register disposable services through factory delegates (`AddSingleton<T>(sp => ...)`) instead of pre-constructed `AddSingleton(instance)` objects so the container owns disposal.
- Resolve transient `IDisposable` services inside an explicit `IServiceScope` (`CreateAsyncScope`), never from the root `IServiceProvider`.
- Prefer constructor injection over `IServiceProvider.GetService` service-locator calls inside domain or application classes.
- Keep `Program.cs` composition roots modular with focused `IServiceCollection` extension methods per subsystem.
- Use `IHostApplicationLifetime` and `stoppingToken` for graceful shutdown instead of registering ad-hoc process exit hooks.

### Background Services and Hosted Workers

- Start `BackgroundService.ExecuteAsync` with true async awaits such as `PeriodicTimer.WaitForNextTickAsync` or `ChannelReader.ReadAllAsync` so startup never blocks.
- Pass `stoppingToken` into every loop condition, delay, HTTP call, and database query inside `IHostedService` and `BackgroundService`.
- Catch transient per-iteration exceptions inside `ExecuteAsync` with structured logging and backoff so one fault does not stop the host.
- Set `HostOptions.BackgroundServiceExceptionBehavior` explicitly when fatal worker errors should trigger host shutdown and container restart.
- Set `HostOptions.ShutdownTimeout` deliberately to match Kubernetes or orchestrator termination grace periods.

### HTTP Clients and Resilient Outbound Networking

- Register outbound clients with `AddHttpClient` (`IHttpClientFactory`) instead of allocating `new HttpClient()` per request.
- Configure `SocketsHttpHandler.PooledConnectionLifetime` (for example two minutes) on long-lived singleton `HttpClient` instances so DNS changes take effect.
- Inject `IHttpClientFactory` instead of transient typed `HttpClient` wrappers into singleton services to avoid pinning stale handlers.
- Add `Microsoft.Extensions.Http.Resilience` standard resilience handlers for bounded timeouts, retries with jitter, and circuit breakers.
- Pass `CancellationToken` into every `HttpClient` call and stream large payloads with `HttpCompletionOption.ResponseHeadersRead`.

### ASP.NET Core Request Pipeline and Minimal APIs

- Never pass `HttpContext` or `IHttpContextAccessor` into background threads. Copy required claims and headers into immutable DTOs first.
- Keep Kestrel `AllowSynchronousIO` disabled and use async stream APIs for all request and response body operations.
- Register header changes via `context.Response.OnStarting(...)` and check `!context.Response.HasStarted` before writing fallback error bodies.
- Place `app.UseForwardedHeaders()` before `UseHsts`, `UseHttpsRedirection`, and `UseAuthentication` behind reverse proxies, and restrict `KnownProxies` or `KnownNetworks`.
- Order pipeline middleware strictly as `UseExceptionHandler`, `UseHsts`, `UseHttpsRedirection`, `UseRouting`, `UseCors`, `UseAuthentication`, `UseAuthorization`, then endpoints.
- Accept `CancellationToken` bound to `HttpContext.RequestAborted` on every endpoint and forward it to EF Core and `HttpClient` calls.
- Bind HTTP request payloads to dedicated input DTO records instead of EF Core entities to prevent over-posting.
- Return RFC 7807 `ProblemDetails` (`AddProblemDetails` and `UseExceptionHandler`) for consistent API error contracts.
- Protect public endpoints with built-in `AddRateLimiter()` policies and explicit request body size limits.
- Register liveness and readiness probes with `AddHealthChecks()` and `MapHealthChecks()` for container orchestration.

### Entity Framework Core and Data Access

- Never share one `DbContext` across concurrent async tasks. Use `IDbContextFactory<TContext>` (`AddDbContextFactory`) for parallel or Blazor workloads.
- Keep lazy loading disabled, project read endpoints directly into DTOs with `Select()`, and use `AsSplitQuery()` for multi-collection `Include()` graphs.
- Keep `Where()`, `OrderBy()`, `Skip()`, and `Take()` on `IQueryable<T>` so predicates translate to SQL before materialization.
- Use `AsNoTracking()` strictly for read-only queries, tracked queries for read-modify-write flows, and `ExecuteUpdateAsync` or `ExecuteDeleteAsync` for set operations.
- Enforce bounded keyset or offset pagination on collection queries and declare covering indexes via `HasIndex()` in `OnModelCreating`.
- Run EF Core migrations through idempotent SQL scripts (`dotnet ef migrations script --idempotent`) or a dedicated migration job, not concurrent web startup.
- Verify relational constraints and SQL translation using SQLite `:memory:` or Testcontainers instead of EF Core `UseInMemoryDatabase`.

### Configuration, Options, Logging, and Serialization

- Inject `IOptionsSnapshot<T>` in scoped services and `IOptionsMonitor<T>` in singletons when configuration must reload without restarts.
- Chain `.BindConfiguration(section).ValidateDataAnnotations().ValidateOnStart()` on every required options class so bad deployments fail at startup.
- Reuse a `static readonly JsonSerializerOptions` instance, `JsonSerializerOptions.Web`, or source-generated `JsonSerializerContext` instead of allocating options per call.
- Project EF Core entities to flat acyclic DTOs before `System.Text.Json` serialization to prevent reference cycles and over-posting.
- Use compile-time `[LoggerMessage]` source generators and structured message templates instead of string interpolation in `ILogger` calls.
- Prefer `HybridCache` (.NET 9+) for stampede-safe caching, or set `IMemoryCache` `SizeLimit`, per-entry `Size`, and keyed `SemaphoreSlim` locks.

### Security, Data Protection, and Secret Management

- Persist `DataProtection` keys to shared storage (`PersistKeysToDbContext`, Redis, or Azure Blob) with `SetApplicationName` and `ProtectKeysWith*` in containers.
- Store local development secrets in `dotnet user-secrets` and production credentials in environment variables or a secret vault, never `appsettings.json`.
- Require HTTPS with `UseHsts()` in production and declare explicit `WithOrigins(...)` allowlists instead of `SetIsOriginAllowed(_ => true)` with `AllowCredentials()`.
- Configure explicit cookie flags (`HttpOnly`, `SecurePolicy = CookieSecurePolicy.Always`, `SameSite`) on authentication and antiforgery cookies.

### Authoritative Lookup Resources

- [.NET Fundamentals and Runtime Guidelines (CC-BY-4.0 / MIT)](https://learn.microsoft.com/en-us/dotnet/fundamentals/)
- [Guidelines for Using HttpClient (CC-BY-4.0 / MIT)](https://learn.microsoft.com/en-us/dotnet/fundamentals/networking/http/httpclient-guidelines)
- [Use IHttpClientFactory in .NET (CC-BY-4.0 / MIT)](https://learn.microsoft.com/en-us/dotnet/core/extensions/httpclient-factory)
- [Dependency Injection Guidelines in .NET (CC-BY-4.0 / MIT)](https://learn.microsoft.com/en-us/dotnet/core/extensions/dependency-injection-guidelines)
- [Worker Services and BackgroundService in .NET (CC-BY-4.0 / MIT)](https://learn.microsoft.com/en-us/dotnet/core/extensions/workers)
- [Options Pattern and Validation in .NET (CC-BY-4.0 / MIT)](https://learn.microsoft.com/en-us/dotnet/core/extensions/options)
- [ASP.NET Core Best Practices (CC-BY-4.0 / MIT)](https://learn.microsoft.com/en-us/aspnet/core/fundamentals/best-practices)
- [ASP.NET Core Middleware Order (CC-BY-4.0 / MIT)](https://learn.microsoft.com/en-us/aspnet/core/fundamentals/middleware/)
- [Use HttpContext in ASP.NET Core (CC-BY-4.0 / MIT)](https://learn.microsoft.com/en-us/aspnet/core/fundamentals/use-http-context)
- [Configure ASP.NET Core for Proxy Servers and Load Balancers (CC-BY-4.0 / MIT)](https://learn.microsoft.com/en-us/aspnet/core/host-and-deploy/proxy-load-balancer)
- [Enable Cross-Origin Requests (CORS) in ASP.NET Core (CC-BY-4.0 / MIT)](https://learn.microsoft.com/en-us/aspnet/core/security/cors)
- [Cache In-Memory in ASP.NET Core (CC-BY-4.0 / MIT)](https://learn.microsoft.com/en-us/aspnet/core/performance/caching/memory)
- [Configure ASP.NET Core Data Protection (CC-BY-4.0 / MIT)](https://learn.microsoft.com/en-us/aspnet/core/security/data-protection/configuration/overview)
- [Safe Storage of App Secrets in ASP.NET Core (CC-BY-4.0 / MIT)](https://learn.microsoft.com/en-us/aspnet/core/security/app-secrets)
- [EF Core DbContext Lifetime and Configuration (CC-BY-4.0 / MIT)](https://learn.microsoft.com/en-us/ef/core/dbcontext-configuration/)
- [Efficient Querying in EF Core (CC-BY-4.0 / MIT)](https://learn.microsoft.com/en-us/ef/core/performance/efficient-querying)
- [Choosing a Testing Strategy in EF Core (CC-BY-4.0 / MIT)](https://learn.microsoft.com/en-us/ef/core/testing/choosing-a-testing-strategy)
- [System.Text.Json Serialization Overview (CC-BY-4.0 / MIT)](https://learn.microsoft.com/en-us/dotnet/standard/serialization/system-text-json/overview)
