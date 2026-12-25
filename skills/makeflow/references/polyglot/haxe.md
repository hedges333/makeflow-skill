# Polyglot Stack Guide: Haxe

This guide covers detection markers, test and static-check commands, smoke tests, and isolation rules for Haxe projects.
It also defines the testable script pattern and Idiomatic Design Defaults for Haxe applications and games.

## 1. Detection Markers

Look for these files when scanning a Haxe subproject:

- `build.hxml`, `test.hxml`, `*.hxml`, `haxelib.json`, `project.xml`, `*.hx`

## 2. Standard Commands

Run these commands inside the Haxe project root:

- Targeted Test: `haxe test.hxml` or `haxe -cp src -cp test -lib utest -main TestMain --interp`
- Type Check: `haxe --no-output build.hxml`
- Null Safety Check: `haxe --no-output --macro nullSafety("app", Strict) build.hxml` (pass a dot-separated package path, not `-cp` folder `src`)
- Lint: `haxelib run checkstyle -s src -s test`
- Format: `haxelib run formatter --check -s src -s test` (write mode: `haxelib run formatter -s src -s test`)
- Strict Static Analysis: Run `haxe --no-output build.hxml`, `--macro nullSafety("app", Strict)`, `haxelib run checkstyle -s src -s test`, and `haxelib run formatter --check -s src -s test` in CI. These checks catch syntax, typing, and style noise at zero scar-token cost.

## 3. Smoke Test Template

If no unit test exists, create `test/SmokeTest.hx` with `utest`:

```haxe
package;

import utest.Assert;
import utest.Test;

class SmokeTest extends Test {
    function testSmokeHarness() {
        Assert.isTrue(true);
    }
}
```

## 4. Test Isolation and Game Architecture

Follow three rules in Haxe tests:

1. Execute pure domain and gameplay tests on the `--interp` or HashLink target so tests run without window servers.
2. Isolate file writes inside temporary folders and delete them during `teardown()`.
3. In HaxeFlixel, Heaps, or OpenFL game projects, apply the Object Pool, Component, and State patterns from [`14_design_patterns_and_architecture.md`](../14_design_patterns_and_architecture.md).

## Idiomatic Directory and Module Structure

- **Library and Domain Layer**: Place domain classes in `src/<pkg>/` with lowercase `package` declarations matching the folder path and `UpperCamelCase.hx` filenames.
- **Executable Entrypoints and Controllers**: Keep `static function main()` thin inside `src/Main.hx`. Wire targets and dispatch directly into domain packages.
- **Test Suite Placement and Naming**: Place `utest` or `munit` suites in `test/` using `*Test.hx` class files and a `TestMain.hx` runner.
- **Structural Anti-Patterns to Flag at Target 15**: Flag `package` declarations that mismatch directory paths, platform APIs in pure domain classes, or tests inside `src/`.

## Code Documentation Standards and Tree Assembly

- **Project Convention Detection**: Inspect `build.hxml` for `-xml` type flags and `dox` configurations at Target 15 (`SCAR-PROC-0159`).
- **Idiomatic Doc Comment Standard**: Write Haxe `/** ... **/` doc comments above public types, fields, and methods in `src/`.
- **Documentation Tree Assembly Command**: Run `haxe -xml docs.xml` and `haxelib run dox -i docs.xml` to build the API reference tree.
- **Documentation Anti-Patterns to Flag at Target 40**: Flag `//` line comments used instead of `/** ... **/` on public APIs or failed `dox` XML builds.

## Testable Script Pattern (BaseScript)

Implement the six-stage `SCAR-ARCH-0005` lifecycle from [`14_design_patterns_and_architecture.md`](../14_design_patterns_and_architecture.md) using a Haxe `abstract class BaseScript`.
Inject `haxe.io.BytesInput` and `haxe.io.BytesOutput` streams in `utest` suites and return integer exit codes from `execute`.
Run `cleanup` explicitly after `try` and `catch` blocks because Haxe has no `finally` clause.
Keep `Sys.exit(code)` strictly inside `Main.main()`.

```haxe
package cli;

import haxe.Exception;
import haxe.io.Input;
import haxe.io.Output;

class ScriptExitException extends Exception {
    public final exitCode:Int;

    public function new(exitCode:Int, message:String) {
        super(message);
        this.exitCode = exitCode;
    }
}

abstract class BaseScript {
    var stdin:Input;
    var stdout:Output;
    var stderr:Output;

    function new() {
        this.stdin = Sys.stdin();
        this.stdout = Sys.stdout();
        this.stderr = Sys.stderr();
    }

    function parseArgs(args:Array<String>):Void {}

    function setup():Void {}

    abstract function run():Int;

    function cleanup(exitCode:Int):Void {}

    final public function execute(
        args:Array<String>,
        ?stdin:Input,
        ?stdout:Output,
        ?stderr:Output
    ):Int {
        this.stdin = stdin != null ? stdin : Sys.stdin();
        this.stdout = stdout != null ? stdout : Sys.stdout();
        this.stderr = stderr != null ? stderr : Sys.stderr();

        var exitCode = 0;
        var setupCompleted = false;
        try {
            parseArgs(args);
            setup();
            setupCompleted = true;
            exitCode = run();
        } catch (e:ScriptExitException) {
            exitCode = e.exitCode;
            this.stderr.writeString(e.message + "\n");
        } catch (e:Exception) {
            exitCode = 1;
            this.stderr.writeString("Error: " + e.message + "\n");
        }

        if (setupCompleted) {
            try {
                cleanup(exitCode);
            } catch (cleanupErr:Exception) {
                if (exitCode == 0) {
                    exitCode = 1;
                }
                this.stderr.writeString("Cleanup error: " + cleanupErr.message + "\n");
            }
        }
        return exitCode;
    }
}

class SyncTaskScript extends BaseScript {
    var dryRun = false;

    public function new() {
        super();
    }

    override function parseArgs(args:Array<String>):Void {
        for (arg in args) {
            if (arg == "--dry-run") {
                dryRun = true;
            } else {
                throw new ScriptExitException(2, "Unknown flag: " + arg);
            }
        }
    }

    override function run():Int {
        stdout.writeString(dryRun ? "Dry run complete.\n" : "Sync complete.\n");
        return 0;
    }
}

// Keep this entrypoint in src/Main.hx with `import cli.SyncTaskScript;` separate from src/cli/ library classes.
class Main {
    public static function main():Void {
        var code = new SyncTaskScript().execute(Sys.args());
        Sys.exit(code);
    }
}
```

## Idiomatic Design Defaults

Apply these practical defaults alongside `haxe --no-output build.hxml`, `--macro nullSafety("app", Strict)`, `checkstyle`, and `formatter`.
Query `workflow_query_scars` with `language: "haxe"` for conditional cross-target runtime traps.

### Type Safety, Nullability, and Abstracts

- Enable `--macro nullSafety("app", Strict)` on your root package path and use `@:nullSafety(StrictThreaded)` on threaded modules.
- Capture nullable object fields into immutable `final` locals immediately after checking `!= null`.
- Wrap genuinely optional `Int`, `Float`, and `Bool` values in `Null<T>` and initialize required primitives explicitly.
- Avoid `Dynamic` in domain code and use `Any`, typed `enum` ADTs, interfaces, or `typedef` structures instead.
- Narrow unknown values with safe `cast(expr, TargetType)`, `Std.downcast`, or `Std.isOfType` rather than bare `cast`.
- Keep `abstract` implicit `@:from` and `@:to` casts narrow, allocation-free, and unambiguous.
- Expose explicit `fromString()` or `toBytes()` methods on `abstract` types whenever conversion allocates or can fail.
- Remember that `abstract` types erase at runtime, so `Std.isOfType` inspects the underlying runtime type.

### Cross-Target Numbers, Collections, and Equality

- Use `haxe.Int32` for deterministic 32-bit wrapping math and `haxe.Int64` for 64-bit counters across targets.
- Validate decimal strings with `~/^[+-]?\d+$/` before calling `Std.parseInt` and verify `Math.isFinite` before `Std.int`.
- Check `idx >= 0 && idx < arr.length` before indexing `Array<T>` because Haxe arrays never throw bounds exceptions.
- Use `haxe.ds.Vector` for fixed-length hot buffers and `haxe.ds.ReadOnlyArray` to prevent caller mutation.
- Compare parameterized `enum` instances with `Type.enumEq(a, b)` after checking `a != null && b != null`.
- Compare bound instance methods with `Reflect.compareMethods(a, b)` or manage listeners through explicit unsubscribe tokens.
- Collect keys into a temporary `Array` before calling `map.remove(k)` and use `array.filter` during iteration.
- Key value-lookup maps with canonical `String`, `Int`, or `EnumValueMap` keys rather than mutable class objects.

### Macros, Conditional Compilation, and DCE

- Separate compile-time macros into `*Macro.hx` modules or guard macro imports and bodies inside `#if macro ... #end`.
- Inspect target defines inside macros using `haxe.macro.Context.defined("flag")` instead of preprocessor `#if flag` blocks.
- Keep `@:build` and `@:autoBuild` macros order-independent with metadata guards and defer aggregation to `Context.onAfterTyping`.
- Forward caller source positions with `Context.currentPos()` when reporting errors or constructing expressions inside macros.
- Annotate classes or fields accessed via `Reflect`, `Type.resolveClass`, or host FFI with `@:keep` or `@:keepSub`.
- Test release builds with `-dce full` to catch stripped reflection or serialization symbols before shipping.
- Use `target.*` defines (`target.sys`, `target.threaded`, `target.utf16`, `target.static`) instead of fragile platform lists.
- Keep macro bodies free of target-specific extern imports such as `js.Browser` or `hl.*`.

### Control Flow, Pattern Matching, and Exceptions

- Declare `switch` case constants as `inline final` or `enum abstract` so identifiers match values instead of capturing.
- Prefix intentional catch-all `switch` bindings with `case var name:` to prevent silent typo captures.
- Compare runtime variables inside `switch` using explicit guards such as `case v if (v == expected):`.
- Use explicit `while (i >= 0)` loops for countdowns because `start...end` iterates strictly upward.
- Throw `haxe.Exception` subclasses and catch with `catch (e:SpecificException)` or Haxe 4.1 wildcard `catch (e)`.
- Chain root causes with `new Exception(message, previous)` and rethrow `e` directly to preserve stack traces.
- Wrap `FileInput`, `FileOutput`, `Process`, and `Mutex` lifetimes in a cleanup helper covering both normal and `catch` exits.
- Avoid legacy `throw "string"` and `catch (e:Dynamic)` in Haxe 4.1+ codebases.

### Strings, Unicode, Regex, and Binary I/O

- Wrap non-BMP and international text in `UnicodeString` or iterate code points with `haxe.iterators.StringIteratorUnicode`.
- Remember that `String.length` counts UTF-16 code units on `target.utf16`, code points on UTF-8 `target.unicode`, and bytes on `neko`.
- Guard `index >= 0 && index < s.length` before `StringTools.fastCodeAt` and avoid it on strings containing `\0`.
- Assemble loop strings with `StringBuf` and binary payloads with `haxe.io.BytesBuffer` instead of repeated `+=`.
- Restrict cross-target `EReg` patterns to portable syntax and test regex suites on every declared target.
- Set `stream.bigEndian` explicitly on `haxe.io.Input`, `Output`, `BytesInput`, and `BytesOutput` streams.
- Handle `catch (_:haxe.io.Eof)` as normal end-of-stream termination when reading from `haxe.io.Input`.
- Prefer `@:structInit class` or `interface` over anonymous `typedef` structures inside static-target hot loops.

### Serialization, Security, and Subprocesses

- Parse external JSON with `haxe.Json.parse` into `DynamicAccess<Any>` and validate every required field and type explicitly.
- Convert `Map`, `enum`, and class instances into plain anonymous structures before calling `haxe.Json.stringify`.
- Never pass untrusted external payloads to `haxe.Unserializer.run` without an explicit allowlist `TypeResolver`.
- Pass an explicit `Array<String>` as `args` on every `Sys.command` and `new sys.io.Process` call.
- Drain `process.stdout` and `process.stderr` before `exitCode()`, using a `sys.thread.Thread` for large dual-pipe output, and call `close()`.
- Route tokens, nonces, and session IDs through a host OS CSPRNG adapter instead of `Math.random()`.
- Validate untrusted relative file paths against a canonical base directory before calling `sys.io.File` or `sys.FileSystem`.
- Keep `extern class` declarations strict with `Null<T>` on nullable host returns and isolate `Syntax.code` wrappers.

### Concurrency, Time, and Platform Adapters

- Guard multithreaded modules with `#if target.threaded` and keep shared collections isolated from concurrent mutation.
- Coordinate `sys.thread.Thread` workers with immutable messages over `sys.thread.Deque` or guarded `sys.thread.Mutex` blocks.
- Release every `sys.thread.Mutex` on both normal return and `catch` rethrow paths to avoid permanent lockups.
- Add `1` to `Date.getMonth()` when displaying calendar months because Haxe months are zero-indexed (`0..11`).
- Measure elapsed timeouts, latencies, and frame deltas with `haxe.Timer.stamp()` rather than wall-clock `Date.now()`.
- Use `Date.getUTC*` methods for portable UTC timestamps instead of local-timezone calendar accessors.
- Isolate `#if js`, `#if sys`, `#if hl`, and `#if cpp` blocks inside thin platform adapter classes behind domain interfaces.
- Keep `Sys.exit()` strictly inside `Main.main()` and return integer exit codes from `BaseScript` classes.

### Testing, Builds, and Static Verification

- Run fast Red-Green loops on `--interp` while keeping CI test runs active for every declared production target.
- Include a `-dce full` build and test check in CI for shipped targets.
- Inject `BytesInput` and `BytesOutput` streams into `BaseScript` subclasses so CLI workflows test in-process via `utest`.
- Isolate filesystem tests inside unique temporary directories cleaned up inside `teardown()`.
- Configure `haxe-checkstyle` and `haxe-formatter` in CI to enforce mechanical style rules consistently.
- Pin library versions in `haxelib.json` or `lix` manifests so builds stay reproducible across machines.
- Write `/** ... **/` doc comments on public types and verify XML extraction with `haxe -xml docs.xml`.
- Keep `build.hxml` shared configuration in a common `.hxml` file included by each target `.hxml`.

### Authoritative Lookup Resources

Use these permissive open-source and open-content Haxe references when verifying cross-target semantics, macros, standard library APIs, and static analysis:

- [Official Haxe Manual](https://haxe.org/manual/) (`CC-BY-4.0`): Authoritative language specification covering types, compiler features, macros, standard library, and targets.
- [Haxe Manual: Nullability](https://haxe.org/manual/types-nullability.html) (`CC-BY-4.0`): Static versus dynamic target defaults for `Int`, `Float`, `Bool`, and `Null<T>` wrappers.
- [Haxe Manual: Overflow](https://haxe.org/manual/types-overflow.html) (`CC-BY-4.0`): Cross-target 32-bit `Int` overflow versus IEEE-754 float precision and `haxe.Int32` guidance.
- [Haxe Manual: Abstract Implicit Casts](https://haxe.org/manual/types-abstract-implicit-casts.html) (`CC-BY-4.0`): Direct `from`/`to` rules, `@:from`/`@:to` conversions, and compile-time `abstract` erasure semantics.
- [Haxe Manual: Null Safety](https://haxe.org/manual/cr-null-safety.html) (`CC-BY-4.0`): `@:nullSafety` strictness modes (`Loose`, `Strict`, `StrictThreaded`) and `--macro nullSafety` setup.
- [Haxe Manual: Dead Code Elimination](https://haxe.org/manual/cr-dce.html) (`CC-BY-4.0`): `-dce` modes and `@:keep`, `@:keepSub`, and `--macro keep` preservation metadata.
- [Haxe Manual: Macro Context](https://haxe.org/manual/macro-context.html) (`CC-BY-4.0`): Eval macro host rules, `haxe.macro.Context` APIs, and `@:build` macro limitations.
- [Haxe Manual: Pattern Matching](https://haxe.org/manual/lf-pattern-matching.html) (`CC-BY-4.0`): `switch` exhaustiveness, variable capture rules, `case var`, and guards.
- [Haxe Manual: Unicode Strings](https://haxe.org/manual/std-String-unicode.html) (`CC-BY-4.0`): Target string encodings (`target.utf16`, UTF-8), BMP boundaries, and `UnicodeString`.
- [Haxe Standard Library API Documentation](https://api.haxe.org/) (`MIT`): Complete class reference for `Std`, `Type`, `Reflect`, `StringBuf`, `haxe.io`, `sys.io`, and `sys.thread`.
- [Haxe Code Cookbook](https://code.haxe.org/) (`CC-BY-4.0`): Curated recipes for abstracts, macros, null safety, and Haxe design patterns.
- [Official Haxe Compiler Repository](https://github.com/HaxeFoundation/haxe) (`MIT`): Standard library source code, compiler flags, and release notes.
- [Haxe Checkstyle](https://github.com/HaxeCheckstyle/haxe-checkstyle) (`MIT`): Static style and code-quality checker for Haxe projects.
- [Haxe Formatter](https://github.com/HaxeCheckstyle/haxe-formatter) (`MIT`): Official code formatter for Haxe source files.
