# Polyglot Stack Guide: Kotlin

This guide covers detection markers, test and lint commands, smoke test templates, database isolation, the testable script pattern, and Idiomatic Design Defaults for Kotlin subprojects.

## 1. Detection Markers

Look for these files when scanning a Kotlin subproject:

- `build.gradle.kts`, `settings.gradle.kts`, `pom.xml`, `*.kt`, `*.kts`

## 2. Standard Commands

Run these commands inside the Kotlin module directory:

- Gradle Test: `./gradlew test --tests <ClassName>`
- Maven Test: `mvn test -Dtest=<ClassName>`
- Parallel Test: `./gradlew test --parallel --max-workers=<N>` or `mvn -T 1C test`
- Format and Lint: `./gradlew ktlintCheck` or `./gradlew detekt`
- Strict Static Analysis: enable `kotlinc -Werror` (`allWarningsAsErrors = true` in Gradle), `detekt`, and `ktlint` in `build.gradle.kts` or `pom.xml`

## 3. Smoke Test Template

If no unit test exists, create `src/test/kotlin/com/example/SmokeTest.kt`:

```kotlin
package com.example

import org.junit.jupiter.api.Assertions.assertTrue
import org.junit.jupiter.api.Test

class SmokeTest {
    @Test
    fun testSmokeHarness() {
        assertTrue(true)
    }
}
```

## 4. Test Database Isolation

Follow three database isolation rules in Kotlin tests:

1. Use an embedded H2 database (`jdbc:h2:mem:testdb;DB_CLOSE_DELAY=-1`) for fast unit tests.
2. For database integration tests, launch isolated Docker instances with Testcontainers.
3. Isolate service classes from database repositories with MockK.

## Idiomatic Directory and Module Structure

- **Library and Domain Layer**: Place domain and service packages in `src/main/kotlin/` with `package` headers matching directory paths.
- **Executable Entrypoints and Controllers**: Keep `main` entrypoints, CLI commands, and HTTP controllers thin at the application boundary. Inject service interfaces one-way.
- **Test Suite Placement and Naming**: Mirror the domain package tree inside `src/test/kotlin/` so tests match production package structure.
- **Structural Anti-Patterns to Flag at Target 15**: Flag cyclic dependencies between packages, business logic inside controllers, or test sources placed under `src/main/`.

## Code Documentation Standards and Tree Assembly

- **Project Convention Detection**: Inspect `build.gradle.kts` or `pom.xml` for `KDoc` and Dokka plugins at Target 15 (`SCAR-PROC-0159`).
- **Idiomatic Doc Comment Standard**: Write `KDoc` (`/** @param @return @throws */`) comments on public classes, properties, and functions.
- **Documentation Tree Assembly Command**: Run `./gradlew dokkaHtml` to build and verify the Kotlin documentation tree.
- **Documentation Anti-Patterns to Flag at Target 40**: Flag `@param` or `@throws` tags that mismatch function signatures or broken `[Symbol]` links.

## Testable Script Pattern (BaseScript)

Implement the six-stage `SCAR-ARCH-0005` Template Method lifecycle from [`14_design_patterns_and_architecture.md`](../14_design_patterns_and_architecture.md) in a Kotlin `BaseScript` class.
Keep `exitProcess` strictly inside `main()` so unit tests run in-process without spawning JVM subprocesses.

```kotlin
package com.example.cli

import java.io.InputStream
import java.io.PrintStream
import kotlin.system.exitProcess

class ScriptExitException(val exitCode: Int, message: String) : RuntimeException(message)

abstract class BaseScript {
    protected var stdin: InputStream = System.`in`
    protected var stdout: PrintStream = System.out
    protected var stderr: PrintStream = System.err

    protected open fun parseArgs(args: Array<String>) = Unit
    protected open fun setup() = Unit
    protected abstract fun run(): Int
    protected open fun cleanup(exitCode: Int) = Unit

    fun execute(
        args: Array<String> = emptyArray(),
        stdin: InputStream = System.`in`,
        stdout: PrintStream = System.out,
        stderr: PrintStream = System.err,
    ): Int {
        this.stdin = stdin
        this.stdout = stdout
        this.stderr = stderr
        var exitCode = 0
        try {
            parseArgs(args)
            setup()
            exitCode = run()
        } catch (ex: ScriptExitException) {
            exitCode = ex.exitCode
            stderr.println(ex.message)
        } catch (ex: Exception) {
            exitCode = 1
            stderr.println("Error: ${ex.message ?: ex::class.simpleName}")
        } finally {
            cleanup(exitCode)
        }
        return exitCode
    }
}

class SyncTaskScript : BaseScript() {
    override fun run(): Int {
        stdout.println("Sync complete.")
        return 0
    }
}

fun main(args: Array<String>) {
    exitProcess(SyncTaskScript().execute(args))
}
```

## Idiomatic Design Defaults

Apply these practical defaults alongside strict `kotlinc -Werror`, `detekt`, and `ktlint` checks.
Query `workflow_query_scars` with `language: "kotlin"` for conditional runtime traps.

### Domain Modeling, Sealed Hierarchies, and Null Safety

- Model closed domain states with `sealed interface` or `sealed class` and exhaustive `when` expressions.
- Prefer immutable `val` properties and read-only collection interfaces across domain entities and service boundaries.
- Replace not-null assertions (`!!`) with safe calls (`?.`), Elvis defaults (`?:`), or `requireNotNull()`.
- Use `require()` for invalid caller arguments and `check()` for invalid internal object state.
- Avoid `lateinit var` when constructor injection, nullable properties, or `by lazy` express lifecycle clearly.
- Keep base class `init` blocks free of calls to `open` functions or reads of `open` properties.
- Use `enum.entries` instead of `enum.values()` so enum iteration avoids per-call array allocations.
- Favor constructor dependency injection and small interfaces over mutable global `object` singletons.
- Return exit codes from `BaseScript` classes and keep `exitProcess` strictly inside `main()`.

### Coroutines and Structured Concurrency

- Tie every coroutine to a lifecycle-bound `CoroutineScope` or `coroutineScope` builder instead of `GlobalScope`.
- Inject `CoroutineDispatcher` instances through constructors instead of hardcoding `Dispatchers.IO` or `Dispatchers.Default`.
- Rethrow `CancellationException` whenever broad `catch (e: Exception)` or `runCatching` wraps a `suspend` call.
- Move blocking I/O onto `Dispatchers.IO` and CPU work onto `Dispatchers.Default` via `withContext`.
- Wrap parallel `async` calls inside `coroutineScope` so sibling failures cancel peer work immediately.
- Never pass a fresh `Job()` or `SupervisorJob()` directly into `launch` or `async` builders.
- Call `ensureActive()` or `yield()` inside long computational loops in `suspend` functions for cooperative cancellation.
- Wrap suspending teardown calls inside `finally` blocks with `withContext(NonCancellable)`.
- Avoid declaring `suspend fun` with a `CoroutineScope` receiver, and install `CoroutineExceptionHandler` only on root scopes.

### Flows, Channels, and Reactive State

- Switch upstream `Flow` dispatchers declaratively with `flowOn()` instead of calling `withContext()` inside `flow { ... }`.
- Use `channelFlow` or `callbackFlow` whenever producers emit elements concurrently from multiple coroutines or callbacks.
- End every `callbackFlow` with `awaitClose { ... }` to unregister listeners and prevent resource leaks.
- Use `SharingStarted.WhileSubscribed(timeout)` when converting cold flows with `stateIn` or `shareIn` for UI consumers.
- Keep `SharedFlow` `replay` counts small and bounded so hot streams do not retain unbounded history.
- Emit new immutable copies into `MutableStateFlow` using `.update { ... }` instead of mutating objects in place.
- Avoid holding `synchronized` monitors or `ReentrantLock` across `suspend` calls by using `Mutex` or confined dispatchers.
- Never reenter a `kotlinx.coroutines.sync.Mutex` inside nested `withLock` calls because coroutine mutexes are non-reentrant.
- Use `suspendCancellableCoroutine` with `invokeOnCancellation` for callbacks, and reserve `collectLatest` for idempotent work.

### Data Classes, Immutability, and Value Types

- Override `equals` and `hashCode` with `contentEquals` and `contentHashCode` when a `data class` holds `Array` properties.
- Keep `data class` properties immutable `val` fields whenever instances serve as `Map` keys or `Set` elements.
- Place every state property that defines equality inside the `data class` primary constructor.
- Use `@ConsistentCopyVisibility` or plain classes instead of `data class` when `private constructor` invariants must hold.
- Copy incoming `MutableList` or `MutableMap` parameters with `.toList()` or `.toMap()` before storing them.
- Override `toString()` on `data class` types holding tokens, passwords, or PII to redact sensitive fields.
- Wrap domain identifiers in `@JvmInline value class` types to prevent primitive parameter mix-ups.
- Avoid positional destructuring on large `data class` models whose constructor parameter order may evolve.
- Model JPA entities as plain open classes with `kotlin-jpa` instead of `data class` definitions.

### Collections, Sequences, and Scope Functions

- Use `asSequence()` for multi-step `filter` and `map` pipelines over large collections to avoid intermediate lists.
- Keep small single-step transformations on eager collections to avoid `Sequence` wrapper overhead.
- Iterate single-use `Sequence` instances once, or materialize results with `.toList()` before multiple passes.
- Use `apply` and `also` when returning the receiver object, and `let` or `run` when returning lambda results.
- Keep scope function nesting shallow and avoid shadowing implicit `it` across nested lambdas.
- Pass `Char` or literal string delimiters to `String.split()` instead of unescaped `Regex` patterns.
- Use `ConcurrentHashMap.computeIfAbsent()` instead of Kotlin `MutableMap.getOrPut()` for atomic concurrent cache population.
- Pre-size `ArrayList` and `HashMap` capacities when building large collections with known element counts.
- Stream large files inside `File.useLines { ... }` without letting the line `Sequence` escape the block.

### Java Interoperability and JVM Boundaries

- Declare explicit nullable (`T?`) or non-null (`T`) Kotlin types immediately at every unannotated Java boundary.
- Annotate Java APIs with JSpecify `@NullMarked` and `@Nullable` so Kotlin sees exact nullability.
- Add `@Throws` on Kotlin functions that throw exceptions Java callers must catch explicitly.
- Add `@JvmStatic` and `@JvmOverloads` on public Kotlin `companion object` and default-argument APIs consumed from Java.
- Review `@JvmWildcard` and `@JvmSuppressWildcards` on public generic signatures shared with Java callers.
- Avoid exposing `@JvmInline value class` parameters directly in Java-facing APIs without a clear wrapper method.
- Use default `LazyThreadSafetyMode.SYNCHRONIZED` for `by lazy` properties accessed from multiple threads or dispatchers.
- Pass `crossinline` or `noinline` on `inline` lambda parameters when non-local `return` must be disallowed.
- Compare `BigDecimal` values with `compareTo() == 0` instead of Kotlin `==` when scale differs.

### Serialization, Exceptions, and Security

- Configure `kotlinx.serialization` `Json` explicitly with `ignoreUnknownKeys` and `encodeDefaults` to match wire contracts.
- Model polymorphic `kotlinx.serialization` payloads with `sealed` hierarchies or explicit `SerializersModule` registrations.
- Use `typeOf<T>()` or explicit `KType` tokens when generic type arguments must survive JVM type erasure.
- Never call `runBlocking` inside a `suspend` function or on shared event-loop and UI threads.
- Release allocated resources inside `try`/`finally` or `use` blocks when wrapping work in `withTimeoutOrNull`.
- Use `java.security.SecureRandom` for tokens and nonces, and compare secrets with constant-time `MessageDigest.isEqual()`.
- Canonicalize untrusted filesystem paths with `Path.normalize()` and verify `startsWith(baseDir)` before I/O.
- Close `Closeable` resources deterministically with Kotlin `.use { ... }` extension blocks.
- Pass `Locale.ROOT` to `String.format` and `"%...".format`, and measure intervals with `TimeSource.Monotonic`.

### Testing and Static Verification

- Run `kotlinc -Werror`, `detekt`, and `ktlintCheck` inside fast local verification loops before full test runs.
- Test `suspend` functions and flows with `kotlinx.coroutines.test.runTest` and `StandardTestDispatcher` instead of `Thread.sleep`.
- Launch infinite `Flow` collectors inside `runTest` using `backgroundScope` so tests terminate cleanly.
- Inject fake repositories, clocks, and `TestDispatcher` instances into services for deterministic unit tests.
- Use JUnit 5 `@TempDir` and in-memory H2 databases for fast hermetic storage tests.
- Assert exact exception types and messages with `assertThrows` or `assertFailsWith` instead of catching broad `Exception`.
- Test Kotlin-to-Java nullability boundaries with explicit `null` inputs from Java test helpers or mocks.
- Isolate Docker-backed Testcontainers database suites from fast unit test tasks in Gradle or Maven.
- Use `Regex.containsMatchIn()` for substring checks and reserve `Regex.matches()` strictly for full-string validation.

### Authoritative Lookup Resources

Use these permissive open-source references when checking Kotlin language rules, coroutines, serialization, style, and static analysis:

- [Official Kotlin Documentation](https://kotlinlang.org/docs/home.html) (`Apache-2.0`): Language guide covering null safety, data classes, generics, inline functions, and Java interoperability.
- [Kotlin Coding Conventions](https://kotlinlang.org/docs/coding-conventions.html) (`Apache-2.0`): Official formatting, naming, scope function, immutability, and KDoc guidelines.
- [Kotlin Coroutines Guide](https://kotlinlang.org/docs/coroutines-guide.html) (`Apache-2.0`): Structured concurrency, cancellation, dispatchers, `Flow`, `Channel`, and coroutine testing rules.
- [Kotlin Serialization Guide](https://kotlinlang.org/docs/serialization.html) (`Apache-2.0`): `kotlinx.serialization` configuration, default values, unknown keys, and polymorphic hierarchies.
- [Detekt Coroutines Rules](https://detekt.dev/docs/rules/coroutines/) (`Apache-2.0`): Static analysis rationales for structured concurrency, dispatchers, and coroutine cancellation traps.
- [Detekt Potential Bugs Rules](https://detekt.dev/docs/rules/potential-bugs/) (`Apache-2.0`): Static analysis rationales for locale, nullability, process exit, and runtime bug patterns.
- [ktlint Documentation](https://pinterest.github.io/ktlint/latest/) (`MIT`): Official Kotlin code style linter and formatter rules.
