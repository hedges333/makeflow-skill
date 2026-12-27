# Polyglot Stack Guide: Java

This guide covers detection markers, test and lint commands, smoke test templates, and database isolation for Java subprojects.

## 1. Detection Markers

Look for these files when scanning a Java subproject:

- `pom.xml`, `build.gradle`, `settings.gradle`, `*.java`

## 2. Standard Commands

Run these commands inside the Java module directory:

- Maven Test: `mvn test -Dtest=<ClassName>`
- Gradle Test: `./gradlew test --tests <ClassName>`
- Parallel Test: `./gradlew test --parallel --max-workers=<N>` or `mvn -T 1C test`
- Format and Lint: `mvn spotless:check` or `./gradlew checkstyleMain`
- Strict Static Analysis: enable `javac -Xlint:all`, Error Prone, Checkstyle, and PMD in `pom.xml` or `build.gradle`

## 3. Smoke Test Template

If no unit test exists, create `src/test/java/com/example/SmokeTest.java`:

```java
package com.example;

import static org.junit.jupiter.api.Assertions.assertTrue;
import org.junit.jupiter.api.Test;

class SmokeTest {
    @Test
    void testSmokeHarness() {
        assertTrue(true);
    }
}
```

## 4. Test Database Isolation

Follow three database isolation rules in Java tests:

1. Use an embedded H2 database (`jdbc:h2:mem:testdb;DB_CLOSE_DELAY=-1`) for fast unit tests.
2. For database integration tests, launch isolated Docker instances with Testcontainers.
3. Isolate service classes from database repositories with Mockito.

## Idiomatic Directory and Module Structure

- **Library and Domain Layer**: Place domain and service packages in `src/main/java/` with `package` headers matching directory paths.
- **Executable Entrypoints and Controllers**: Keep `main` classes, CLI commands, and HTTP controllers thin at the application boundary. Inject service interfaces one-way.
- **Test Suite Placement and Naming**: Mirror the domain package tree inside `src/test/java/` so tests share package visibility.
- **Structural Anti-Patterns to Flag at Target 15**: Flag cyclic dependencies between packages, business logic inside controllers, or test sources placed under `src/main/`.

## Code Documentation Standards and Tree Assembly

- **Project Convention Detection**: Inspect `pom.xml` or `build.gradle` for `Javadoc` plugins at Target 15 (`SCAR-PROC-0159`).
- **Idiomatic Doc Comment Standard**: Write `Javadoc` (`/** @param @return @throws */`) comments on public classes and methods.
- **Documentation Tree Assembly Command**: Run `mvn javadoc:javadoc` or `./gradlew javadoc` to build and verify the documentation tree.
- **Documentation Anti-Patterns to Flag at Target 40**: Flag `@param` or `@throws` tags that mismatch method signatures or broken `@link` references.

## Testable Script Pattern (BaseScript)

Implement the six-stage `SCAR-ARCH-0005` Template Method lifecycle from [`14_design_patterns_and_architecture.md`](../14_design_patterns_and_architecture.md) in a reusable Java `BaseScript` class.
Inject `InputStream` and `PrintStream` instances in JUnit tests and keep `System.exit()` strictly inside the thin `main` entrypoint.

```java
package com.example.cli;

import java.io.InputStream;
import java.io.PrintStream;
import java.util.Objects;

public final class ScriptExitException extends RuntimeException {
    private final int exitCode;

    public ScriptExitException(int exitCode, String message) {
        super(message);
        this.exitCode = exitCode;
    }

    public int exitCode() {
        return exitCode;
    }
}

public abstract class BaseScript {
    protected InputStream stdin = System.in;
    protected PrintStream stdout = System.out;
    protected PrintStream stderr = System.err;

    protected void parseArgs(String[] args) {}
    protected void setup() {}
    protected abstract int run();
    protected void cleanup(int exitCode) {}

    public final int execute(String[] args) {
        return execute(args, System.in, System.out, System.err);
    }

    public final int execute(
            String[] args,
            InputStream stdin,
            PrintStream stdout,
            PrintStream stderr) {
        Objects.requireNonNull(args, "args");
        this.stdin = Objects.requireNonNull(stdin, "stdin");
        this.stdout = Objects.requireNonNull(stdout, "stdout");
        this.stderr = Objects.requireNonNull(stderr, "stderr");

        int exitCode = 0;
        try {
            parseArgs(args);
            setup();
            exitCode = run();
        } catch (ScriptExitException ex) {
            exitCode = ex.exitCode();
            this.stderr.println(ex.getMessage());
        } catch (RuntimeException ex) {
            exitCode = 1;
            this.stderr.println("Error: " + ex.getMessage());
        } finally {
            cleanup(exitCode);
        }
        return exitCode;
    }
}

public final class SyncTaskScript extends BaseScript {
    private boolean dryRun;

    @Override
    protected void parseArgs(String[] args) {
        for (String arg : args) {
            if ("--dry-run".equals(arg)) {
                dryRun = true;
            } else {
                throw new ScriptExitException(2, "Error: unknown flag " + arg);
            }
        }
    }

    @Override
    protected int run() {
        stdout.println("Sync complete (dryRun=" + dryRun + ").");
        return 0;
    }

    public static void main(String[] args) {
        System.exit(new SyncTaskScript().execute(args));
    }
}
```

## Idiomatic Design Defaults

Apply these practical defaults alongside strict `javac -Xlint:all`, Error Prone, Checkstyle, and PMD checks.
Query `workflow_query_scars` with `language: "java"` for conditional runtime traps.

### Domain Modeling, Records, and Types

- Prefer immutable `record` classes and `sealed` interfaces over mutable JavaBeans for domain value objects.
- Keep domain classes `final` by default and favor constructor dependency injection over static singletons.
- Copy incoming mutable lists and arrays with `List.copyOf()` or `clone()` before validating in constructors.
- Return `List.copyOf()`, `Arrays.copyOf()`, or `Instant` values from getters instead of internal mutable fields.
- Validate preconditions in compact `record` constructors or static factory methods using `Objects.requireNonNull()`.
- Avoid calling overridable methods inside constructors or `clone()` so subclasses never observe uninitialized fields.
- Use `enum` types with `final` fields and immutable collections for fixed domain state sets.
- Replace `public static final` arrays with `List.of()` constants so callers cannot mutate shared elements.

### Collections, Streams, and Optional

- Use unmodifiable factories (`List.of()`, `Set.of()`, `Map.of()`) when building small non-null constant collections.
- Copy lists from `Arrays.asList()`, `List.of()`, or `Stream.toList()` into `ArrayList` before calling `add()` or `remove()`.
- Key `HashMap` and `HashSet` strictly on immutable `record`s or `final` fields with matching `equals()` and `hashCode()`.
- Remove collection elements during traversal with `removeIf()` or `iterator.remove()` instead of enhanced `for` loops.
- Consume each `Stream` once with a terminal operation and collect into an unmodifiable `List` before sharing.
- Reserve `Optional` strictly for method return types rather than fields, parameters, or collection elements.
- Use `Optional.orElseGet(() -> compute())` instead of `orElse(compute())` whenever fallback evaluation allocates or runs logic.
- Prefer `ArrayDeque` and `ArrayList` over legacy `Stack`, `Vector`, `Hashtable`, and `LinkedList`.

### Strings, Charsets, Locales, and Numbers

- Pass `StandardCharsets.UTF_8` explicitly to `String.getBytes()`, `new String()`, `Files.readString()`, and `InputStreamReader`.
- Pass `Locale.ROOT` explicitly to `toLowerCase()`, `toUpperCase()`, and `String.format()` for protocol and storage strings.
- Pass `-1` to `String.split(Pattern.quote(delim), -1)` so trailing empty fields stay intact.
- Construct `BigDecimal` from strings (`new BigDecimal("0.1")`) or `BigDecimal.valueOf()` instead of `new BigDecimal(double)`.
- Compare `BigDecimal` numeric values with `compareTo() == 0` instead of scale-sensitive `equals()`.
- Specify an explicit `RoundingMode` on every `BigDecimal.divide()` and `setScale()` operation.
- Use `Math.addExact()`, `Math.multiplyExact()`, and `Math.toIntExact()` when integer overflow affects sizes or totals.
- Use `Math.floorMod()` or `Integer.remainderUnsigned()` instead of `Math.abs(hash) % n` for bucket indexes.

### Concurrency, Locks, and Virtual Threads

- Declare `ThreadLocal` fields `private static final` and clear values inside `finally { threadLocal.remove(); }`.
- Move blocking I/O outside `synchronized` blocks and use `ReentrantLock` for blocking sections on Java 21-23 virtual threads.
- Acquire `ReentrantLock` immediately before `try` and release `lock.unlock()` as the first line of `finally`.
- Synchronize exclusively on a dedicated `private final Object` monitor, never boxed primitives, strings, or `Lock` objects.
- Guard shared `static` state with a `private static final Object` lock or `ConcurrentHashMap`.
- Use `volatile` or static holder classes for lazy thread-safe initialization instead of non-volatile double-checked locking.
- Use `AtomicLong` or `LongAdder` for concurrent counters instead of non-atomic `volatile` increments.
- Wait on `Object.wait()` or `Condition.await()` inside a `while` loop, or prefer `BlockingQueue`.

### Exceptions, Resources, and I/O

- Open every `AutoCloseable` handle and I/O-backed `Stream` (`Files.lines()`, `Files.walk()`) inside `try-with-resources`.
- Restore thread cancellation with `Thread.currentThread().interrupt()` whenever catching `InterruptedException` without rethrowing.
- Avoid `return`, `break`, `continue`, or throwing calls inside `finally` blocks so original exceptions survive.
- Catch narrow domain exceptions and wrap causes (`new DomainException(msg, cause)`) instead of swallowing errors.
- Observe every `ExecutorService.submit()` `Future` and terminate detached `CompletableFuture` chains with `.exceptionally()`.
- Submit nested blocking subtasks to a separate executor instead of sharing one bounded thread pool.
- Check `int n = in.read(...)` against `-1` before casting and prefer `readNBytes()` or `readFully()`.
- Use `Files.delete()` instead of `File.delete()` so filesystem failures throw informative `IOException` errors.

### Security, Serialization, and XML

- Serialize wire and cache payloads with JSON or Protobuf instead of untrusted `ObjectInputStream.readObject()`.
- Bind all JDBC and JPQL parameters with `PreparedStatement` placeholders instead of concatenating SQL strings.
- Enable `disallow-doctype-decl` on DOM/SAX parsers, and disable `SUPPORT_DTD` and `IS_SUPPORTING_EXTERNAL_ENTITIES` on StAX `XMLInputFactory`.
- Generate session IDs, API keys, and nonces with `java.security.SecureRandom`, never `java.util.Random`.
- Encrypt with `AES/GCM/NoPadding` and fresh 12-byte random IVs, and compare digests via `MessageDigest.isEqual()`.
- Canonicalize user paths and `ZipEntry` targets with `normalize()` and verify `target.startsWith(base)` before I/O.
- Cap entry counts, total decompressed bytes, and compression ratios when streaming untrusted `ZipInputStream` archives.
- Escape untrusted text with `Pattern.quote()` before compiling regular expressions and bound input lengths.

### Time, Networking, and Subprocesses

- Use immutable `java.time` types (`Instant`, `LocalDate`, `ZonedDateTime`) and `DateTimeFormatter` instead of `Date` or `SimpleDateFormat`.
- Inject `java.time.Clock` into services and pass explicit `ZoneOffset.UTC` or domain `ZoneId` on conversions.
- Convert `Instant` via `atZone(zoneId)` before adding calendar `Period` months or years.
- Represent and compare endpoints with `java.net.URI` instead of `java.net.URL` to avoid blocking DNS lookups.
- Set explicit connect and request timeouts on `java.net.http.HttpClient` requests and consume response bodies.
- Launch external commands with `new ProcessBuilder(List.of(...))` directly without `Runtime.exec(String)` or shell wrappers.
- Drain subprocess stdout and stderr streams concurrently and enforce `waitFor(timeout, unit)` limits.
- Close `ExecutorService` pools deterministically via `shutdown()`, `awaitTermination()`, and fallback `shutdownNow()`.

### Testing and Static Verification

- Run `javac -Xlint:all`, Error Prone, Checkstyle, PMD, and Spotless inside fast local verification loops.
- Isolate unit tests with JUnit 5 `@TempDir`, in-memory H2 databases, and constructor-injected `Clock` instances.
- Use `Clock.fixed()` in unit tests instead of `Thread.sleep()` or host timezone assumptions.
- Prefer fake repositories or Mockito boundary mocks over hitting external HTTP or database hosts.
- Assert exact exception types and messages with `assertThrows()` instead of catching broad `Exception`.
- Test serialization, charset, and locale boundaries explicitly with non-ASCII UTF-8 strings and `Locale.forLanguageTag("tr")`.
- Verify `equals()`, `hashCode()`, and defensive-copy invariants on every custom value object and key class.
- Keep database integration tests isolated inside dedicated Testcontainers suites separate from fast unit tests.

### Authoritative Lookup Resources

Use these permissive open-source references when checking Java security rules, bug patterns, style, and formatting:

- [SEI CERT Oracle Coding Standard for Java](https://wiki.sei.cmu.edu/confluence/display/java/SEI+CERT+Oracle+Coding+Standard+for+Java) (`CC-BY-4.0`): Secure coding rules for concurrency, serialization, I/O, charsets, numerics, locking, and injection prevention.
- [Google Error Prone Bug Patterns](https://errorprone.info/bugpatterns) (`Apache-2.0`): Static bug pattern catalog covering `BigDecimal`, `java.time`, `Optional`, streams, URLs, and concurrency traps.
- [Google Java Style Guide](https://google.github.io/styleguide/javaguide.html) (`CC-BY-3.0`): Formatting, naming, exception handling, `@Override`, and Javadoc conventions.
- [Spotless Code Formatter](https://github.com/diffplug/spotless) (`Apache-2.0`): Deterministic Java formatting plugin configuration for Maven and Gradle builds.
