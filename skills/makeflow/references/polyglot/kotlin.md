# Polyglot Stack Guide: Kotlin

This guide covers detection markers, test and lint commands, smoke test templates, and database isolation for Kotlin subprojects.

## 1. Detection Markers

Look for these files when scanning a Kotlin subproject:

- `build.gradle.kts`, `settings.gradle.kts`, `pom.xml`, `*.kt`, `*.kts`

## 2. Standard Commands

Run these commands inside the Kotlin module directory:

- Gradle Test: `./gradlew test --tests <ClassName>`
- Maven Test: `mvn test -Dtest=<ClassName>`
- Format and Lint: `./gradlew ktlintCheck` or `./gradlew detekt`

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
