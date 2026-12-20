# Polyglot Stack Guide: Java

This guide covers detection markers, test and lint commands, smoke test templates, and database isolation for Java subprojects.

## 1. Detection Markers

Look for these files when scanning a Java subproject:

- `pom.xml`, `build.gradle`, `settings.gradle`, `*.java`

## 2. Standard Commands

Run these commands inside the Java module directory:

- Maven Test: `mvn test -Dtest=<ClassName>`
- Gradle Test: `./gradlew test --tests <ClassName>`
- Format and Lint: `mvn spotless:check` or `./gradlew checkstyleMain`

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
