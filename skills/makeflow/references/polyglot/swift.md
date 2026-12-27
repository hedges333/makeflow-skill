# Polyglot Stack Guide: Swift

This guide covers detection markers, test and lint commands, smoke test templates, isolation rules, and Idiomatic Design Defaults for Swift (`swift`).

## 1. Detection Markers

Look for these files when scanning a Swift package or Xcode workspace:

- `Package.swift`, `*.xcodeproj`, `*.xcworkspace`

## 2. Standard Commands

Run these commands inside the Swift package directory:

- Targeted Test: `swift test --filter <TestClass>`
- Parallel Test: `swift test --parallel --num-workers <N>`
- Strict Concurrency Check: `swift build -Xswiftc -strict-concurrency=complete`
- Format: `swiftformat --lint .`
- Lint: `swiftlint`

## 3. Smoke Test Template

If no test target exists, create `Tests/SmokeTests/SmokeTests.swift`:

```swift
import XCTest

final class SmokeTests: XCTestCase {
    func testSmokeHarness() {
        XCTAssertTrue(true)
    }
}
```

## 4. Test Isolation

Follow three isolation rules in Swift tests:

1. Configure CoreData and SwiftData stores in memory during tests so zero rows write to disk.
2. Place HTTP calls behind protocols and pass `URLProtocol` stubs in unit tests.
3. Write temporary test files under unique subdirectories of `FileManager.default.temporaryDirectory`.

## Idiomatic Directory and Module Structure

- **Library and Domain Layer**: Place reusable module code in `Sources/<LibraryTarget>/` and declare the library target in `Package.swift` with minimal `public` surface.
- **Executable Entrypoints and Controllers**: Place thin `@main` structs or `main.swift` files in `Sources/<ExecutableTarget>/` that depend on `<LibraryTarget>`.
- **Test Suite Placement and Naming**: Place XCTest and Swift Testing suites in `Tests/<Target>Tests/*Tests.swift` using `@testable import <LibraryTarget>`.
- **Structural Anti-Patterns to Flag at Target 15**: Flag business logic inside executable targets that test targets cannot import, or view controllers executing raw networking.

## Code Documentation Standards and Tree Assembly

- **Project Convention Detection**: Inspect `Package.swift` for `swift-docc-plugin` and `.docc` catalog bundles at Target 15 (`SCAR-PROC-0159`).
- **Idiomatic Doc Comment Standard**: Write `DocC` `///` comments using `- Parameter`, `- Returns:`, and `- Throws:` callouts on `public` declarations.
- **Documentation Tree Assembly Command**: Run `swift package generate-documentation --warnings-as-errors` to compile the `DocC` archive and validate symbol links.
- **Documentation Anti-Patterns to Flag at Target 40**: Flag `public` throwing functions missing `- Throws:` documentation or unresolved `` ``Symbol`` `` links.

## Testable Script Pattern (Runner)

Implement the six-stage `SCAR-ARCH-0005` lifecycle from [`14_design_patterns_and_architecture.md`](../14_design_patterns_and_architecture.md) using a protocol and free `execute` function.
Inject input and output streams, and return an integer status instead of terminating the process.

```swift
public protocol ScriptRunner {
    associatedtype Config
    mutating func parseArgs(_ args: [String]) throws -> Config
    mutating func setup(config: Config) throws
    mutating func run<Out: TextOutputStream, Err: TextOutputStream>(
        config: Config,
        stdin: () -> String?,
        stdout: inout Out,
        stderr: inout Err
    ) throws -> Int32
    mutating func cleanup(exitCode: Int32)
}

public extension ScriptRunner {
    mutating func setup(config: Config) throws {}
    mutating func cleanup(exitCode: Int32) {}
}

public func execute<R: ScriptRunner, Out: TextOutputStream, Err: TextOutputStream>(
    _ runner: inout R,
    args: [String],
    stdin: () -> String? = { readLine() },
    stdout: inout Out,
    stderr: inout Err
) -> Int32 {
    var exitCode: Int32 = 1
    defer { runner.cleanup(exitCode: exitCode) }
    do {
        let config = try runner.parseArgs(args)
        try runner.setup(config: config)
        exitCode = try runner.run(
            config: config,
            stdin: stdin,
            stdout: &stdout,
            stderr: &stderr
        )
    } catch {
        stderr.write("Error: \(error)\n")
        exitCode = 1
    }
    return exitCode
}
```

## Idiomatic Design Defaults

Apply these practical Swift language defaults alongside `swiftlint`, `swift test`, and Swift 6 strict concurrency checking.

### Project Hygiene and API Design

- Enable Swift 6 language mode or strict concurrency checking in `Package.swift` so data races fail at compile time.
- Name functions, parameters, and types using the official Swift API Design Guidelines for clarity at the call site.
- Mark concrete classes `final` by default unless you design and document them explicitly for subclassing.
- Keep stored properties `let` by default and expose narrow access levels (`private`, `fileprivate`, `internal`) before `public`.
- Use `guard` early returns to keep the primary execution path flat and validate preconditions upfront.

### Value Types, Protocols, and Generics

- Prefer immutable `struct` and `enum` value types over classes whenever identity and shared mutation are unnecessary.
- Favor protocol-oriented composition with small focused protocols over deep class inheritance hierarchies.
- Keep every property inside a `struct` a value type, or guard shared reference storage with `isKnownUniquelyReferenced`.
- Declare every method meant for dynamic customization inside the `protocol` body instead of only in a `protocol extension`.
- Prefer opaque `some Protocol` parameters and return types over existential `any Protocol` unless heterogeneous storage is required.
- Rely on compiler-synthesized `Equatable` and `Hashable` conformances, and match `==` with `hash(into:)` when customizing either.
- Use `Collection` indices (`startIndex`, `indices`, `first`) rather than hardcoded zero offsets when handling `ArraySlice` or `Substring`.
- Convert long-lived `Substring` slices with `String(slice)` so caches never retain full backing `String` buffers.
- Place `defer` statements at the exact block scope requiring cleanup because `defer` runs in LIFO order on block exit.

### Optionals, Error Handling, and Arithmetic

- Bind optionals safely with `guard let`, `if let`, or `??` and avoid force-unwrapping (`!`) outside proven tests.
- Use `dict.updateValue(nil, forKey: key)` when storing `nil` in optional-valued dictionaries because `dict[key] = nil` removes the key.
- Avoid `try!` and implicitly unwrapped optionals (`T!`) on external data, network responses, or file inputs.
- Propagate recoverable errors with `throws` or `Result` rather than flattening failures silently to `nil` with `try?`.
- Reserve `fatalError()` and `preconditionFailure()` strictly for impossible programmer invariants, never for bad user or network input.
- Use checked Swift arithmetic by default and reserve wrapping operators (`&+`, `&-`, `&*`) for proven bitwise math.
- Convert untrusted integer widths with `Int(exactly:)` instead of `Int(truncatingIfNeeded:)` so out-of-range values fail safely.
- Store monetary amounts in `Decimal` or integer minor units and filter `isNaN` values before sorting floating-point collections.

### Structured Concurrency and Actors

- Prefer structured concurrency (`async let`, `withTaskGroup`, `withThrowingTaskGroup`) over unstructured `Task { ... }` or `Task.detached`.
- Store and cancel every unstructured `Task` handle inside owning lifecycles (`deinit`, teardown, or `.task` modifiers).
- Re-check actor state invariants after every `await` suspension point because Swift actors are reentrant.
- Never block cooperative thread-pool threads with `DispatchSemaphore.wait()`, locks held across `await`, or synchronous disk I/O.
- Check `Task.checkCancellation()` inside long async loops and bridge teardown to `withTaskCancellationHandler`.
- Resume every `CheckedContinuation` or `UnsafeContinuation` strictly once across every success, error, and cancellation branch.
- Drain completed child results with `await group.next()` inside bounded `withTaskGroup` loops to cap concurrent memory growth.
- Avoid `@unchecked Sendable` and `nonisolated(unsafe)` unless an internal lock or actor guarantees thread-safe access.
- Offload heavy synchronous parsing, compression, or disk I/O off `@MainActor` onto non-isolated async tasks or dedicated actors.

### Automatic Reference Counting and Streams

- Capture `[weak self]` in stored or long-lived escaping closures that reference the owning class instance.
- Capture `[weak self]` inside long-lived `Task` loops iterating `AsyncSequence` streams so owning classes still reach `deinit`.
- Prefer `[weak self]` over `[unowned self]` whenever target lifetime can end before the closure executes.
- Declare class-bound delegate protocols with `AnyObject` and mark delegate properties `weak var` to prevent retain cycles.
- Pass an explicit `BufferingPolicy` (`.bufferingNewest` or `.bufferingOldest`) and register `onTermination` on every `AsyncStream`.

### Codable Serialization and Schema Evolution

- Declare explicit `CodingKeys` enums on `Codable` wire models so property renames never alter serialized keys silently.
- Write custom `init(from:)` with explicit defaults or unknown-case enum fallbacks when decoding evolving external schemas.
- Configure `JSONDecoder` key and date strategies explicitly once at the transport boundary rather than mixing conventions.

### Strings, Regex, Time, Performance, Interop, and Security

- Use `string.utf8.count` for byte limits and `Range(nsRange, in: string)` for `NSString` bridges instead of `String.count`.
- Prefer compile-time `/.../` regex literals or precompiled `Regex` instances stored outside loops over repeated runtime compilation.
- Measure elapsed intervals and timeouts with `ContinuousClock` or `SuspendingClock` instead of wall-clock `Date()`.
- Pre-size arrays and strings with `reserveCapacity(_:)` and mutate dictionary values in place via `dict[key, default: ...]` subscripts.
- Keep `UnsafePointer` and `UnsafeBufferPointer` handles strictly inside `withUnsafeBytes` or `withUnsafeBufferPointer` closures.
- Use `loadUnaligned(fromByteOffset:as:)` or explicit `bindMemory(to:capacity:)` instead of type-punning raw memory with `assumingMemoryBound(to:)`.
- Pass `.atomic` to `Data.write(to:options:)` when persisting durable files so crashes never leave truncated output.
- Compare secret digests with constant-time verification rather than `==` to prevent byte-by-byte timing side channels.
- Resolve `standardizedFileURL.resolvingSymlinksInPath()` and assert slash-terminated base directory containment after `URL.appendingPathComponent`.

### Authoritative Lookup Resources

- [The Swift Programming Language (Apache-2.0)](https://docs.swift.org/swift-book/documentation/the-swift-programming-language/)
- [Swift Concurrency Guide (Apache-2.0)](https://docs.swift.org/swift-book/documentation/the-swift-programming-language/concurrency/)
- [Automatic Reference Counting (Apache-2.0)](https://docs.swift.org/swift-book/documentation/the-swift-programming-language/automaticreferencecounting/)
- [Memory Safety in Swift (Apache-2.0)](https://docs.swift.org/swift-book/documentation/the-swift-programming-language/memorysafety/)
- [Swift API Design Guidelines (Apache-2.0)](https://www.swift.org/documentation/api-design-guidelines/)
- [Migrating to Swift 6 Concurrency Guide (Apache-2.0)](https://www.swift.org/migration/documentation/swift-6-concurrency-migration-guide/)
- [SE-0304 Structured Concurrency (Apache-2.0)](https://github.com/swiftlang/swift-evolution/blob/main/proposals/0304-structured-concurrency.md)
- [SE-0306 Actors (Apache-2.0)](https://github.com/swiftlang/swift-evolution/blob/main/proposals/0306-actors.md)
- [SE-0314 AsyncStream and AsyncThrowingStream (Apache-2.0)](https://github.com/swiftlang/swift-evolution/blob/main/proposals/0314-async-streams.md)
- [SE-0316 Global Actors (Apache-2.0)](https://github.com/swiftlang/swift-evolution/blob/main/proposals/0316-global-actors.md)
- [SE-0329 Clock, Instant, and Duration (Apache-2.0)](https://github.com/swiftlang/swift-evolution/blob/main/proposals/0329-clock-instant-duration.md)
- [SE-0166 Swift Archival and Serialization (Apache-2.0)](https://github.com/swiftlang/swift-evolution/blob/main/proposals/0166-swift-archival-serialization.md)
- [SE-0350 Regex Type and Overview (Apache-2.0)](https://github.com/swiftlang/swift-evolution/blob/main/proposals/0350-regex-type-overview.md)
- [Swift Foundation Repository (Apache-2.0)](https://github.com/swiftlang/swift-foundation/blob/main/README.md)
- [Swift Crypto Repository (Apache-2.0)](https://github.com/apple/swift-crypto/blob/main/README.md)
