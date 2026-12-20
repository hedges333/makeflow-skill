# Polyglot Stack Guide: Scala

This guide covers detection markers, test and lint commands, smoke test templates, and database isolation for Scala subprojects.

## 1. Detection Markers

Look for these files when scanning a Scala subproject:

- `build.sbt`, `project/build.properties`, `*.scala`, `*.sc`

## 2. Standard Commands

Run these commands inside the Scala module directory:

- Targeted Test: `sbt "testOnly <ClassName>"`
- Format: `sbt scalafmtCheck` (write mode: `sbt scalafmtAll`)
- Lint: `sbt "scalafix --check"`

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
