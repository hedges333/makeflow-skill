# Polyglot Stack Guide: PowerShell

This guide covers detection markers, test and lint commands, smoke test templates, isolation rules, the testable script pattern, and Idiomatic Design Defaults for PowerShell.

## 1. Detection Markers

Look for these files when scanning a PowerShell module or script directory:

- `*.ps1`, `*.psm1`, `*.psd1`

## 2. Standard Commands

Run these commands with `pwsh`:

- Targeted Test: `pwsh -Command "Invoke-Pester -Path <path> -Output Detailed"`
- Lint: `pwsh -Command "Invoke-ScriptAnalyzer -Path . -Recurse -Severity Warning,Error -EnableExit"`
- Strict Static Analysis: run `Invoke-ScriptAnalyzer -Path . -Recurse -Settings PSScriptAnalyzerSettings.psd1 -EnableExit` to catch syntax, alias, `$null` placement, and `Invoke-Expression` issues at zero scar-token cost.

## 3. Smoke Test Template

If no Pester suite exists, create `tests/Smoke.Tests.ps1`:

```powershell
Describe 'Smoke Test Harness' {
    It 'Runs cleanly' {
        $true | Should -Be $true
    }
}
```

## 4. Test Isolation

Follow three isolation rules in PowerShell tests:

1. Use the `Mock` command in Pester to stub external cmdlets such as `Invoke-RestMethod` or `Send-MailMessage`.
2. Use Pester `TestDrive:` or temporary `PSDrive` roots for file operations during tests.
3. Remove temporary variables and drives inside the `AfterAll` block.

## Idiomatic Directory and Module Structure

- **Library and Domain Layer**: Place exported cmdlets in `Public/*.ps1` and internal helpers in `Private/*.ps1`. Dot-source both folders from `<Module>.psm1`.
- **Executable Entrypoints and Controllers**: Export only `Public/` functions in `FunctionsToExport` inside `<Module>.psd1` and keep automation wrappers in `scripts/` thin.
- **Test Suite Placement and Naming**: Place Pester v5 suites in `tests/` using the `*.Tests.ps1` suffix so `Invoke-Pester` discovers them.
- **Structural Anti-Patterns to Flag at Target 15**: Flag wildcard `FunctionsToExport = '*'` in manifests, top-level execution side effects on `Import-Module`, or unapproved verbs.

## Code Documentation Standards and Tree Assembly

- **Project Convention Detection**: Inspect `*.psd1` manifests and `platyPS` markdown folders for help conventions at Target 15 (`SCAR-PROC-0159`).
- **Idiomatic Doc Comment Standard**: Write PowerShell Comment-Based Help blocks (`<# .SYNOPSIS .DESCRIPTION .PARAMETER .EXAMPLE #>`) inside exported cmdlets.
- **Documentation Tree Assembly Command**: Run `Get-Help <Cmdlet> -Full` and `platyPS` (`New-MarkdownHelp`) to assemble and verify the module documentation tree.
- **Documentation Anti-Patterns to Flag at Target 40**: Flag `.PARAMETER` tags that do not match `param()` blocks or exported cmdlets missing `.SYNOPSIS` and `.EXAMPLE`.

## Testable Script Pattern (Runner)

Implement the six-stage `SCAR-ARCH-0005` lifecycle from [`14_design_patterns_and_architecture.md`](../14_design_patterns_and_architecture.md) with an advanced `Invoke-ScriptRunner` function and a task hashtable.
PowerShell favors modules and `[CmdletBinding()]` functions over class inheritance to avoid module-reload type caching.
Pass `[System.IO.StringReader]` and `[System.IO.StringWriter]` streams in Pester tests and keep `exit` strictly in the outermost CLI script.

```powershell
function Invoke-ScriptRunner {
    [CmdletBinding()]
    [OutputType([int])]
    param(
        [Parameter(Mandatory)]
        [hashtable]$Task,

        [string[]]$Arguments = @(),

        [System.IO.TextReader]$In = [Console]::In,

        [System.IO.TextWriter]$Out = [Console]::Out,

        [System.IO.TextWriter]$Err = [Console]::Error
    )

    $ErrorActionPreference = 'Stop'
    $streams = @{ In = $In; Out = $Out; Err = $Err }
    $context = $null
    $exitCode = 0

    try {
        $parsed = if ($Task.ContainsKey('ParseArgs')) {
            & $Task.ParseArgs $Arguments
        } else {
            @{}
        }
        $context = if ($Task.ContainsKey('Setup')) {
            & $Task.Setup $parsed $streams
        } else {
            $parsed
        }
        $exitCode = [int](& $Task.Run $context $streams)
    } catch {
        $Err.WriteLine("Error: $($_.Exception.Message)")
        $exitCode = 1
    } finally {
        if ($Task.ContainsKey('Cleanup')) {
            $null = & $Task.Cleanup $context $exitCode
        }
    }

    return $exitCode
}

function New-SyncTask {
    [CmdletBinding()]
    param()

    return @{
        ParseArgs = {
            param([string[]]$cliArgs)
            @{ DryRun = ($cliArgs -contains '--dry-run') }
        }
        Setup = {
            param([hashtable]$parsed, [hashtable]$streams)
            $parsed
        }
        Run = {
            param([hashtable]$ctx, [hashtable]$streams)
            $streams.Out.WriteLine("Sync complete (DryRun=$($ctx.DryRun)).")
            return 0
        }
        Cleanup = {
            param([hashtable]$ctx, [int]$code)
            # Release temporary resources cleanly.
        }
    }
}

# Outermost CLI entrypoint in scripts/sync-task.ps1:
# $code = Invoke-ScriptRunner -Task (New-SyncTask) -Arguments $args
# exit $code
```

## Idiomatic Design Defaults

Follow these practical defaults alongside strict `Invoke-ScriptAnalyzer` checks and Pester v5 tests.
Query `workflow_query_scars` with `language: "powershell"` for conditional runtime traps.

### Strict Mode and Parameter Contracts

- Start scripts with `Set-StrictMode -Version 3.0` (or an explicit pinned version) and `$ErrorActionPreference = 'Stop'`.
- Add `[CmdletBinding()]` and explicit parameter types on every public function and script entrypoint.
- Name every public function with an approved `Verb-Noun` pair verified by `Get-Verb`.
- Use validation attributes (`[ValidateNotNullOrEmpty()]`, `[ValidateSet()]`, `[ValidateRange()]`) to reject invalid inputs at the parameter boundary.
- Declare `[CmdletBinding(SupportsShouldProcess)]` and guard destructive actions with `$PSCmdlet.ShouldProcess()` so `-WhatIf` and `-Confirm` work natively.
- Pass multi-parameter invocations via hashtable splatting (`@params`) instead of trailing backtick line continuations or string concatenation.
- Invoke PowerShell cmdlets and functions in argument mode with named parameters rather than parentheses and commas.
- Declare `[OutputType([...])]` on public functions so editors and callers know the emitted object contract.
- Use `[switch]` parameters instead of `[bool]` flags for boolean CLI toggles.

### Output Streams and Pipeline Discipline

- Keep the Success stream (`1`) pure for structured output objects and send diagnostics to `Write-Verbose`, `Write-Information`, or `Write-Warning`.
- Discard unwanted return values from helper cmdlets and .NET methods with `$null = ...` or `[void]...`.
- Emit collections with `Write-Output -NoEnumerate $list` or `, $list` when callers require a preserved array wrapper.
- Wrap caller captures in `@(...)` whenever downstream code indexes elements or reads `.Count`.
- Implement `begin {}`, `process {}`, and `end {}` blocks on every function accepting `[Parameter(ValueFromPipeline)]`.
- Use `return` inside `ForEach-Object` script blocks to skip one item instead of `break` or `continue`.
- Emit `[pscustomobject]@{ ... }` records directly to the pipeline instead of formatting strings with `Format-Table` inside data functions.
- Reserve `Write-Host` strictly for interactive `Show-*` display helpers rather than reusable automation functions.

### Collections, Null Handling, and Comparisons

- Place `$null` on the left side of equality checks (`$null -eq $x`, `$null -ne $x`) to guarantee boolean results.
- Use `-contains`, `-notcontains`, `-in`, and `-notin` for collection membership checks instead of `-eq` or `-ne` on arrays.
- Guard `$null -ne $items` or `@($items).Count -gt 0` before iterating nullable variables in PowerShell 5.1.
- Capture loop results directly (`$items = foreach ($x in $src) { ... }`) or use `[System.Collections.Generic.List[object]]::new()` instead of `+=`.
- Construct `[System.Collections.Hashtable]::new([System.StringComparer]::Ordinal)` when keys require case-sensitive lookup.
- Use `-ceq`, `-cne`, `-cmatch`, `-clike`, and `-cin` whenever string comparisons must stay case-sensitive.
- Snapshot keys with `foreach ($k in @($hash.Keys))` before adding or removing hashtable entries during iteration.
- Deep-copy nested hashtables and arrays explicitly instead of mutating `.Clone()` results from shared templates.
- Probe optional properties on dynamic objects via `$obj.PSObject.Properties['Name']` under strict mode.

### Error Handling and Native Commands

- Pass `-ErrorAction Stop` explicitly on cmdlets inside `try` blocks and on calls into imported `.psm1` modules.
- Check `if ($LASTEXITCODE -ne 0)` immediately after every native executable (`git`, `dotnet`, `docker`, `kubectl`).
- Enable `$PSNativeCommandUseErrorActionPreference = $true` when targeting PowerShell 7.4 and newer.
- Temporarily scope `$ErrorActionPreference = 'Continue'` around native `2>&1` stderr capture on Windows PowerShell 5.1, then check `$LASTEXITCODE`.
- Call `$PSCmdlet.ThrowTerminatingError($record)` for fatal invariants inside `[CmdletBinding()]` functions instead of bare `Write-Error`.
- Follow intentional non-terminating `Write-Error` calls with `return` so per-item mutations do not continue running.
- Use `finally {}` blocks to release file handles, temporary directories, and runspace pools deterministically.
- Preserve original exception details via `$PSCmdlet.ThrowTerminatingError($_)` or `throw` inside `catch` blocks.

### Strings, Encoding, Paths, and Serialization

- Use single quotes (`'...'`) for literal strings and double quotes (`"..."`) only when interpolation is required.
- Wrap property lookups and expressions inside double-quoted strings with subexpressions (`"$($user.Name)"`) or use `-f` formatting.
- Pass `'SimpleMatch'` (`$text -split '.', 0, 'SimpleMatch'`) or call `.Split('.')` when splitting on literal characters.
- Terminate mutually exclusive `switch` branches with `break` and verify scalar input when array iteration is unintended.
- Pass `-LiteralPath` on filesystem cmdlets (`Get-Item`, `Get-Content`, `Remove-Item`, `Test-Path`) whenever paths are concrete filenames.
- Resolve relative paths via `$PSCmdlet.GetUnresolvedProviderPathFromPSPath()` or `$PWD.ProviderPath` before calling .NET `[System.IO.*]` APIs.
- Pass `-Raw` to `Get-Content` when reading entire JSON, YAML, XML, or multiline text documents.
- Write cross-platform text files with UTF-8 no-BOM (`Set-Content -Encoding utf8NoBOM` or `[System.Text.UTF8Encoding]::new($false)`), avoiding `Out-File` width wrapping.
- Pass an explicit `-Depth` (such as `-Depth 10`) on every `ConvertTo-Json` call to prevent silent depth-2 truncation.
- Use `ConvertTo-Json -AsArray` (or `-InputObject @($items)` on 5.1) when JSON schemas require top-level arrays.
- Pass `ConvertFrom-Json -AsHashtable` when parsing JSON maps with case-variant or dynamic keys.
- Pass `-NoTypeInformation` to `Export-Csv` and project uniform columns with `Select-Object` first.

### Modules, Scopes, ScriptBlocks, and Classes

- Enumerate every public function explicitly in `FunctionsToExport` inside `<Module>.psd1` instead of wildcard `'*'`.
- Keep `Private/*.ps1` helpers unexported and keep `.psm1` imports free of top-level side effects.
- Declare all function inputs in `param()` and initialize local variables explicitly so dynamic scoping never reads caller variables.
- Prefer `[pscustomobject]` with `PSTypeName` and advanced functions over PowerShell `class` types for reloadable script modules.
- Load module-defined PowerShell classes via `using module` or compiled C# assemblies when strict CLR types are required.
- Require minimum PowerShell versions explicitly with `#Requires -Version 7.2` or `PowerShellVersion` in `.psd1`.
- Store script-local helper state in `$script:` variables instead of polluting `$global:` scope.
- Keep module functions independent of caller preference variables by passing `-ErrorAction` and `-Verbose` explicitly.

### Concurrency, Remoting, and Performance

- Emit objects from `ForEach-Object -Parallel` to the pipeline for aggregation instead of mutating shared hashtables or lists.
- Use `[System.Collections.Concurrent.ConcurrentDictionary[string, object]]` or `ConcurrentBag[object]` when parallel runspaces share state.
- Pass caller values into parallel or remote script blocks explicitly via `$using:` and import needed modules inside each runspace.
- Bound concurrency with explicit `-ThrottleLimit` values and clean up jobs with `Wait-Job -Timeout` and `finally { Remove-Job -Force }`.
- Scope `$ProgressPreference = 'SilentlyContinue'` locally around bulk `Invoke-WebRequest` or `Invoke-RestMethod` downloads and pass `-UseBasicParsing` on 5.1.
- Prefer `Start-ThreadJob` or `ForEach-Object -Parallel` over heavyweight `Start-Job` child processes for I/O-bound fan-out.
- Dispose `[System.Management.Automation.Runspaces.RunspacePool]` and stream writers inside `finally {}` blocks.

### Security and Pester v5 Testing

- Parse `.psd1` data files with `Import-PowerShellDataFile` instead of dot-sourcing or `Invoke-Expression`.
- Never pass untrusted input into `Invoke-Expression`, `[scriptblock]::Create()`, or `$ExecutionContext.InvokeCommand.ExpandString()`.
- Invoke external executables directly with `& $exe @argArray` under `$PSNativeCommandArgumentPassing = 'Standard'` instead of unquoted `Start-Process -ArgumentList`.
- Manage credentials through `[PSCredential]`, `Microsoft.PowerShell.SecretManagement`, and `Invoke-RestMethod -Authentication Bearer -Token`.
- Place Pester v5 test-generation data in `BeforeDiscovery` and move `Import-Module`, fixtures, and `Mock` calls into `BeforeAll` or `BeforeEach`.
- Pass `-ModuleName <ModuleName>` to both `Mock` and `Should -Invoke` when testing functions inside an imported `.psm1` module.
- Isolate Pester file assertions inside `TestDrive:` and pass injectable `StringReader`/`StringWriter` streams into `Invoke-ScriptRunner`.
- Run `Invoke-ScriptAnalyzer` with `-Severity Warning,Error -EnableExit` before executing Pester suites in CI.

## Authoritative Lookup Resources

- [Official Microsoft PowerShell Documentation (`CC-BY-4.0`)](https://learn.microsoft.com/en-us/powershell/scripting/overview): Authoritative PowerShell language, cmdlet, security, and cross-platform guides.
- [PowerShell Pipelines (`about_Pipelines`, `CC-BY-4.0`)](https://learn.microsoft.com/en-us/powershell/module/microsoft.powershell.core/about/about_pipelines): Object streaming, enumeration, and pipeline parameter binding semantics.
- [PowerShell Error Handling (`about_Error_Handling`, `CC-BY-4.0`)](https://learn.microsoft.com/en-us/powershell/module/microsoft.powershell.core/about/about_error_handling): Non-terminating vs terminating errors, `try`/`catch`/`finally`, and preference variables.
- [Everything You Wanted to Know About Arrays (`CC-BY-4.0`)](https://learn.microsoft.com/en-us/powershell/scripting/learn/deep-dives/everything-about-arrays): Array unrolling, `@(...)`, `List[T]`, and indexing nuances.
- [Everything You Wanted to Know About `$null` (`CC-BY-4.0`)](https://learn.microsoft.com/en-us/powershell/scripting/learn/deep-dives/everything-about-null): `$null` placement, `AutomationNull`, and pipeline behavior.
- [Everything You Wanted to Know About Hashtables (`CC-BY-4.0`)](https://learn.microsoft.com/en-us/powershell/scripting/learn/deep-dives/everything-about-hashtable): Case sensitivity, `.Clone()`, iteration, and splatting.
- [PowerShell Scripting Performance Considerations (`CC-BY-4.0`)](https://learn.microsoft.com/en-us/powershell/scripting/dev-cross-plat/performance/script-authoring-considerations): Loop array allocation, output suppression, and file reading performance.
- [PSScriptAnalyzer Built-In Rules (`MIT`)](https://learn.microsoft.com/en-us/powershell/utility-modules/psscriptanalyzer/rules/list-of-psscriptanalyzer-rules): Complete catalog of static analysis rules, severities, and default states.
- [Pester v5 Discovery and Run Documentation (`Apache-2.0`)](https://pester.dev/docs/usage/discovery-and-run): Official Pester v5 lifecycle, `BeforeDiscovery`, `BeforeAll`, and module mocking guide.
- [`platyPS` Markdown Help Generator (`MIT`)](https://github.com/PowerShell/platyPS): Official PowerShell module Markdown help authoring and validation tooling.
