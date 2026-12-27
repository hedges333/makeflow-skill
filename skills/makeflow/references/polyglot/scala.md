# Polyglot Stack Guide: Scala

This guide covers detection markers, test and lint commands, smoke test templates, and database isolation for Scala subprojects.

## 1. Detection Markers

Look for these files when scanning a Scala subproject:

- `build.sbt`, `project/build.properties`, `*.scala`, `*.sc`

## 2. Standard Commands

Run these commands inside the Scala module directory:

- Targeted Test: `sbt "testOnly <ClassName>"`
- Parallel Test: `sbt test` (runs test suites in parallel by default, cap with `Tags.limit(Tags.Test, <N>)`)
- Format: `sbt scalafmtCheck` (write mode: `sbt scalafmtAll`)
- Lint: `sbt "scalafix --check"`
- Strict Static Analysis: enable `scalac -Xfatal-warnings`, `Scalafix`, and `WartRemover` in `build.sbt`

## 3. Smoke Test Template

If no unit test exists, create `src/test/scala/com/example/SmokeTest.scala`:

```scala
package com.example

import org.scalatest.funsuite.AnyFunSuite

class SmokeTest extends AnyFunSuite {
  test("smoke test harness") {
    assert(true)
  }
}
```

## 4. Test Database Isolation

Follow three database isolation rules in Scala tests:

1. Use an embedded H2 database (`jdbc:h2:mem:testdb;DB_CLOSE_DELAY=-1`) for fast unit tests.
2. For database integration tests, launch isolated Docker instances with Testcontainers.
3. Isolate service classes behind trait interfaces using lightweight stubs or fakes.

## Idiomatic Directory and Module Structure

- **Library and Domain Layer**: Place domain and service packages in `src/main/scala/` with `package` headers matching directory paths.
- **Executable Entrypoints and Controllers**: Keep `main` objects, CLI commands, and HTTP routes thin at the application boundary. Inject trait services one-way.
- **Test Suite Placement and Naming**: Mirror the domain package tree inside `src/test/scala/` so suites match production package structure.
- **Structural Anti-Patterns to Flag at Target 15**: Flag cyclic dependencies between packages, business logic inside route handlers, or test sources under `src/main/`.

## Code Documentation Standards and Tree Assembly

- **Project Convention Detection**: Inspect `build.sbt` for `Scaladoc` compiler options and doc settings at Target 15 (`SCAR-PROC-0159`).
- **Idiomatic Doc Comment Standard**: Write `Scaladoc` (`/** @param @return @throws */`) comments on public traits, classes, and methods.
- **Documentation Tree Assembly Command**: Run `sbt doc` to build and verify the Scala documentation tree.
- **Documentation Anti-Patterns to Flag at Target 40**: Flag `@param` tags that mismatch method signatures, broken `[[Symbol]]` links, or undocumented public traits.

## Testable Script Pattern (BaseScript)

Implement the `SCAR-ARCH-0005` Template Method lifecycle from [`14_design_patterns_and_architecture.md`](../14_design_patterns_and_architecture.md) using `ScriptIO` and `trait BaseScript[Config]`. Return integer exit codes instead of calling `sys.exit` inside business methods.

```scala
import java.io.{InputStream, PrintStream}
import scala.util.control.NonFatal

final case class ScriptIO(
    in: InputStream = System.in,
    out: PrintStream = System.out,
    err: PrintStream = System.err
)

trait BaseScript[Config] {
  protected def parseArgs(args: Seq[String]): Config
  protected def setup(config: Config, io: ScriptIO): Unit = ()
  protected def run(config: Config, io: ScriptIO): Int
  protected def cleanup(exitCode: Int, io: ScriptIO): Unit = ()

  final def execute(
      args: Seq[String],
      io: ScriptIO = ScriptIO()
  ): Int = {
    var exitCode = 1
    try {
      val config = parseArgs(args)
      setup(config, io)
      exitCode = run(config, io)
    } catch {
      case NonFatal(ex) =>
        io.err.println(s"Error: ${ex.getMessage}")
        exitCode = 1
    } finally {
      cleanup(exitCode, io)
    }
    exitCode
  }
}
```

## Idiomatic Design Defaults

Apply these practical defaults alongside `scalac -Xfatal-warnings`, `Scalafix`, and `WartRemover`.
Query `workflow_query_scars` with `language: "scala"` for conditional runtime traps.

### Domain Modeling, ADTs, and Types

- Model closed domain hierarchies with `sealed trait` or Scala 3 `enum` instead of open traits.
- Mark every leaf subtype of a `sealed trait` as `final` and every intermediate subtype as `sealed`.
- Replace legacy `scala.Enumeration` objects with Scala 3 `enum` or `sealed trait` and `case object` values.
- Mark leaf `case class` value types `final` to preserve structural `equals`, `hashCode`, and `copy`.
- Annotate explicit return types on every public method, `val`, and `implicit` or `given` definition.
- Represent domain identifiers with opaque types in Scala 3 or `AnyVal` value classes in Scala 2.
- Omit wildcard `case _ =>` fallbacks on sealed ADTs so the compiler enforces exhaustive pattern matching.
- Enable Scala 3 `strictEquality` with `CanEqual` or type-safe equality (`===`) instead of universal `==`.
- Annotate collection literals and `if`/`match` branches explicitly so types never widen to `Any` or `Product`.
- Pass explicit tuple parentheses `f((a, b))` and enable Scalafix `NoAutoTupling` to prevent silent auto-tupling.
- Compose traits and constructor-injected collaborators instead of building deep class inheritance trees.

### Implicits, Givens, and Typeclasses

- Place canonical `implicit` and Scala 3 `given` instances inside the companion object of the type.
- Avoid implicit conversions (`implicit def` or `Conversion`) and write explicit conversion methods instead.
- Import non-companion `implicit` or `given` instances by exact name instead of wildcard imports.
- Prefer Scala 3 `extension` methods over Scala 2 `implicit class` wrappers whenever targeting Scala 3.
- Declare Scala 2 `implicit class` constructor parameters as `private val` to prevent leaking public fields.
- Use context bounds (`[A: Ordering]`) and typeclasses for ad-hoc polymorphism instead of runtime reflection.
- Keep `implicit` and `given` scopes narrow so compiler diagnostics remain clear and predictable.
- Avoid orphan typeclass instances defined outside both the type companion and the typeclass companion.

### Collections, Views, and Immutability

- Import `scala.collection.immutable.Seq` explicitly in Scala 2.12 and cross-compiled libraries.
- Prefer immutable `Vector`, `List`, `Set`, and `Map` values over mutable collections by default.
- Bind every immutable collection transformation to a `val` and enable WartRemover `NonUnitStatements`.
- Use `Vector` or `IndexedSeq` when code needs random indexing or repeated appends (`:+`).
- Build `List` values by prepending (`::`) and reversing once, or using a local `ListBuffer`.
- Materialize `.view` pipelines with `.toVector` or `.toMap` before returning or traversing results twice.
- Store binary payloads in `ArraySeq` or `ByteString` inside `case class` records instead of raw `Array[Byte]`.
- Convert `Set` with `.iterator.map` or `.toSeq.map` before projecting non-unique attributes for aggregation.
- Supply fallback map values explicitly with `map.getOrElse(key, default)` instead of `withDefaultValue`.

### Concurrency, Futures, and ExecutionContext

- Separate pure domain logic from effectful or blocking `ExecutionContext` boundaries.
- Route blocking JDBC, file, and synchronous HTTP calls to a dedicated bounded `ExecutionContext`.
- Wrap unavoidable JVM blocking calls in `scala.concurrent.blocking { ... }` on ForkJoin pools.
- Start independent `Future` computations as strict `val` bindings before entering a `for`-comprehension.
- Compose asynchronous flows with `map`, `flatMap`, and `recover` instead of calling `Await.result` inside callbacks.
- Attach `onComplete` or `recover` logging on every detached background `Future` so failures remain visible.
- Capture immutable `val` snapshots before launching `Future` callbacks instead of mutating shared `var` state.
- Pass request context explicitly across `Future` boundaries instead of relying on JVM `ThreadLocal` or MDC.
- Keep `lazy val` initializers pure and self-contained to prevent monitor cycles across singletons.

### Error Handling, Option, and Null Safety

- Model expected domain failures with `Either[DomainError, A]` or typed ADTs rather than throwing exceptions.
- Match `case NonFatal(e) =>` from `scala.util.control.NonFatal` instead of catching bare `Throwable` or `_`.
- Restore thread interrupt status with `Thread.currentThread().interrupt()` when handling `InterruptedException`.
- Wrap nullable Java return values and environment lookups with `Option(value)` instead of `Some(value)`.
- Replace partial `Option.get`, `Try.get`, `.head`, and `.reduce` calls with `fold`, `getOrElse`, or `headOption`.
- Avoid refutable `val` pattern destructuring and mark intentional `for`-comprehension filtering explicitly with `case`.
- Avoid `return` statements inside closures and express early exits with `find`, `collectFirst`, or `@tailrec`.
- Convert `Option` to collections explicitly with `.toSeq` or `.toList` instead of relying on `Option2Iterable`.
- Release `AutoCloseable` resources deterministically with `scala.util.Using` instead of manual close calls.

### JVM Interop, Initialization, and Performance

- Copy `.asScala` wrappers from `scala.jdk.CollectionConverters` into `.toVector` or `.toMap` at boundaries.
- Declare abstract trait members as `def` or Scala 3 trait parameters instead of overridden strict `val`s.
- Format values explicitly with typed accessors instead of `String` `+` and enable WartRemover `StringPlusAny`.
- Bind by-name (`=> A`) parameters to a local `lazy val` when referenced more than once.
- Evolve public library APIs with method overloads or config case classes instead of changing default arguments.
- Replace reflective structural types (`{ def close(): Unit }`) with explicit traits or typeclasses.
- Annotate recursive loops with `@scala.annotation.tailrec` so the compiler verifies constant stack usage.
- Publish cross-thread state via immutable `final case class` snapshots or `AtomicReference` updates.
- Use atomic `compute`, `putIfAbsent`, or `replace` methods on concurrent maps instead of check-then-act sequences.
- Use `BigDecimal("0.1")` string constructors and explicit `RoundingMode` settings for financial calculations.
- Use `java.time.Instant` and injected `java.time.Clock` instances instead of `java.util.Date`.

### Testing, Tooling, and Static Verification

- Run `sbt "testOnly <ClassName>"` for fast fail-fast unit loops before full repository sweeps.
- Enforce `sbt scalafmtCheck`, `sbt "scalafix --check"`, and `WartRemover` in local checks and CI.
- Enable `-Xfatal-warnings` in `scalacOptions` so non-exhaustive matches and unused imports fail compilation.
- Run Scalafix `ExplicitResultTypes`, `LeakingImplicitClassVal`, and `NoAutoTupling` to protect public library compatibility.
- Inject `ExecutionContext`, `Clock`, and repository traits into services for deterministic in-memory tests.
- Keep `Await.result` with explicit finite timeouts strictly inside top-level test assertions and entrypoints.
- Test Scala CLI scripts in-process by passing byte-array streams in `ScriptIO` to `BaseScript.execute`.
- Isolate database integration suites with Testcontainers separately from fast unit tests.

### Authoritative Lookup Resources

Use these permissive open-source references when checking Scala idioms, static warts, refactoring rules, and formatting:

- [Effective Scala](https://twitter.github.io/effectivescala/) (`CC-BY-3.0`): Twitter engineering guide covering types, collections, concurrency, immutability, implicits, and `NonFatal` error handling.
- [WartRemover Warts](https://www.wartremover.org/doc/warts.html) (`Apache-2.0`): Catalog of Scala compiler warts covering `Any`, `Product`, `OptionPartial`, `Var`, `Return`, and `Equals`.
- [Scalafix Built-in Rules](https://scalacenter.github.io/scalafix/docs/rules/overview.html) (`BSD-3-Clause`): Semantic and syntactic lint rules including `ExplicitResultTypes`, `LeakingImplicitClassVal`, and `DisableSyntax`.
- [Scalafmt Configuration](https://scalameta.org/scalafmt/docs/configuration.html) (`Apache-2.0`): Deterministic Scala code formatting configuration reference for Scala 2 and Scala 3 projects.
