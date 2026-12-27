# Polyglot Stack Guide: Go

This guide covers detection markers, test and lint commands, smoke test templates, and isolation rules for Go.

## 1. Detection Markers

Look for these files when scanning a Go module:

- `go.mod`, `go.sum`

## 2. Standard Commands

Run these commands inside the Go module directory:

- Targeted Test: `go test -race -v ./<package>/...`
- Parallel Test: `go test -race -p <N> -parallel <N> ./...` (`-p` caps parallel packages, `-parallel` caps concurrent `t.Parallel()` tests)
- Format: `gofmt -s -l .` (write mode: `gofmt -s -w .`)
- Vet and Static Analysis: `go vet ./...` and `staticcheck ./...`
- Lint: `golangci-lint run`

## 3. Smoke Test Template

If no `*_test.go` file exists, create `smoke_test.go`:

```go
package main

import "testing"

func TestSmokeHarness(t *testing.T) {
	if false {
		t.Fatal("Smoke test failed")
	}
}
```

## 4. Test Isolation

Follow three isolation rules in Go tests:

1. Simulate SQL queries with `github.com/DATA-DOG/go-sqlmock` when testing without a database process.
2. For integration tests, point connection strings to `localhost:5432/<app>_test`, never to shared or production servers.
3. Create temporary test directories with `t.TempDir()`. Go deletes those directories automatically when each test finishes.

## Idiomatic Directory and Module Structure

- **Library and Domain Layer**: Place private application packages in `internal/<pkg>/` so the Go compiler blocks external module imports. Use `pkg/` for shared libraries.
- **Executable Entrypoints and Controllers**: Place each binary entrypoint in `cmd/<app>/main.go`. Keep `package main` limited to flag parsing, wiring, and signal handling.
- **Test Suite Placement and Naming**: Co-locate `*_test.go` files in the same directory as the package under test, not in a separate `tests/` tree.
- **Structural Anti-Patterns to Flag at Target 15**: Flag business logic inside `cmd/`, separate Java-style `tests/` folders for unit tests, or catch-all `util` packages.

## Code Documentation Standards and Tree Assembly

- **Project Convention Detection**: Inspect `go.mod`, `doc.go` files, and `golangci-lint` (`revive` exported rules) at Target 15 (`SCAR-PROC-0159`).
- **Idiomatic Doc Comment Standard**: Write `Godoc` `// SymbolName ...` comments as complete sentences directly above every exported package, type, and function.
- **Documentation Tree Assembly Command**: Run `go doc ./...` and `pkgsite` (or `golangci-lint run`) to verify package documentation trees.
- **Documentation Anti-Patterns to Flag at Target 40**: Flag blank lines between a `Godoc` comment and its declaration, or exported symbols without `// SymbolName` prefixes.

## Testable Script Pattern (Runner)

Implement the `SCAR-ARCH-0005` runner lifecycle from [`14_design_patterns_and_architecture.md`](../14_design_patterns_and_architecture.md) through an interface without calling `os.Exit` inside business methods.

```go
type Script interface {
    Setup(ctx context.Context) error
    Run(ctx context.Context) (int, error)
    Cleanup(exitCode int)
}

func Execute(s Script, args []string, stdout, stderr io.Writer) int {
    // Coordinate lifecycle and return integer status code
}
```

## Idiomatic Design Defaults

Apply these defaults alongside strict `go vet`, `staticcheck`, and `golangci-lint` checks. Query `workflow_query_scars` with `language: "go"` for conditional runtime traps.

### Interfaces, Types, and Zero Values

- Accept small consumer-defined interfaces at call sites and return concrete structs from constructors.
- Keep interfaces narrow, typically one to three methods, and define them in the consuming package.
- Make zero values useful so structs work safely without mandatory constructors whenever practical.
- Return literal `nil` on success paths instead of returning a typed `nil` pointer as an `error` interface.
- Always narrow interfaces with comma-ok assertions (`v, ok := x.(T)`) or a `type switch`.
- Keep receiver types consistent across all methods of a struct, using pointer receivers for mutable or mutex-bearing types.
- Verify interface satisfaction at compile time with blank assignments (`var _ io.Reader = (*MyReader)(nil)`).
- Prefer concrete `enum` types (`type State int` with `iota`) starting unknown or invalid values at zero.

### Error Handling and Control Flow

- Wrap errors with `fmt.Errorf("...: %w", err)` when callers inspect underlying causes, or use `%v` to hide internals.
- Inspect sentinel errors with `errors.Is(err, target)` and extract custom error types with `errors.As(err, &target)`.
- Handle each error once by returning it or logging it, never both in the same layer.
- Keep the happy path left-aligned by handling errors early and returning immediately without redundant `else` blocks.
- Avoid `defer` inside `for` loops by extracting each iteration body into a helper function.
- Wrap return-time cleanup in `defer func() { ... }()` and check writable `os.File.Close()` errors explicitly.
- Return explicit `error` values from library functions instead of calling `panic` on recoverable failures.
- Reserve `panic` strictly for unreachable programmer invariants or startup `Must*` helpers.

### Concurrency, Context, and Synchronization

- Pass `context.Context` as the first parameter of every I/O or cancellable function, never inside a struct field.
- Pair every `context.WithCancel`, `WithTimeout`, or `WithDeadline` call immediately with `defer cancel()`.
- Give every spawned goroutine a clear stop signal via `ctx.Done()` and wait for its exit on shutdown.
- Call `wg.Add(1)` synchronously before `go` statements and pair it with `defer wg.Done()` inside workers.
- Store `sync.Mutex` or `sync.RWMutex` as unexported named fields (`mu`), never embedded in exported structs.
- Guard every concurrent read and write to shared `map` values with a mutex or `sync.Map`.
- Close channels only from the sole producer or after all producers exit, never from receivers.
- Reuse one `time.NewTimer` with `defer timer.Stop()` in loops, and always call `defer ticker.Stop()`.
- Bound concurrent fan-out with worker pools or `golang.org/x/sync/errgroup` (`SetLimit`).

### Slices, Maps, Strings, and Memory Hygiene

- Preallocate slices and maps with `make([]T, 0, n)` or `make(map[K]V, n)` when sizes are known.
- Cap sub-slices with three-index expressions (`s[:n:n]`) or `slices.Clone` before calling `append`.
- Copy small sub-slices from large buffers (`slices.Clone`, `strings.Clone`) before storing them in long-lived state.
- Clone incoming and returned slices or maps at API boundaries with `slices.Clone` and `maps.Clone`.
- Sort map keys with `slices.Sorted(maps.Keys(m))` whenever output, hashing, or test order must stay deterministic.
- Mutate struct elements inside slices by index (`for i := range items`) instead of mutating value copies.
- Iterate UTF-8 text by rune (`for _, r := range s`) and count characters with `utf8.RuneCountInString`.
- Build large strings in loops with `strings.Builder` instead of repeated `+` concatenation.

### Networking, HTTP, and Serialization

- Configure explicit timeouts on every `&http.Client` and `&http.Server` instead of using `http.DefaultClient` or `http.ListenAndServe`.
- Share one long-lived `*http.Client` across goroutines and derive custom transports with `http.DefaultTransport.(*http.Transport).Clone()`.
- Call `defer resp.Body.Close()` right after `err == nil` and drain bounded residual bytes to preserve keep-alive pooling.
- Cap incoming stream reads with `http.MaxBytesReader` or `io.LimitReader` before `io.ReadAll` or `json.Decode`.
- Initialize API response slices with `make([]T, 0)` when JSON contracts require `[]` instead of `null`.
- Enable `dec.DisallowUnknownFields()` and verify trailing `io.EOF` when decoding strict JSON payloads.
- Decode dynamic JSON numbers with `dec.UseNumber()` or typed `int64` structs to preserve 64-bit precision.

### Databases, Files, and OS Processes

- Share one `*sql.DB` pool per database with explicit `SetMaxOpenConns`, `SetMaxIdleConns`, and `SetConnMaxLifetime`.
- Always call `defer rows.Close()` right after `QueryContext` and check `rows.Err()` after `for rows.Next()`.
- Pair every `db.BeginTx` immediately with `defer tx.Rollback()` before executing queries and calling `tx.Commit()`.
- Bind query parameters with driver placeholders (`$1`, `?`), never concatenate untrusted strings into SQL.
- Configure `cmd.WaitDelay` and process-group `cmd.Cancel` when spawning subprocesses with `exec.CommandContext`.
- Compare `time.Time` instants with `t1.Equal(t2)` and measure elapsed intervals with `time.Since(start)`.

### Security, Cryptography, and Templates

- Generate security tokens, keys, and nonces with `crypto/rand`, never `math/rand`.
- Compare secrets, API keys, and HMAC digests with `subtle.ConstantTimeCompare` or `hmac.Equal`.
- Render HTML exclusively with `html/template` and never cast untrusted input to `template.HTML`.
- Confine untrusted file paths with `os.OpenRoot` or verified `filepath.Rel` checks after resolving symlinks.
- Precompile static regular expressions once at package scope with `regexp.MustCompile`.

### Package Design, Modularity, and Dependency Injection

- Isolate side effects behind explicit struct constructor dependencies (`NewService(deps)`) instead of mutable package globals.
- Keep `init()` functions empty or strictly pure without file, network, or environment I/O.
- Name packages with short, singular lowercase nouns and avoid stuttering exported symbol names (`http.Server`, not `http.HTTPServer`).
- Prefer flat package trees with `internal/` for private domain code and thin `cmd/<app>/main.go` entrypoints.
- Document every exported symbol with a complete Godoc sentence beginning with its exact identifier name.

### Testing, Benchmarking, and Static Analysis

- Write table-driven tests with named `t.Run` subtests and clear `got` versus `want` failure messages.
- Isolate each test with `t.TempDir()`, `t.Cleanup()`, and `t.Setenv()`, avoiding shared mutable fixtures or fixed `/tmp` paths.
- Run `go test -race ./...` regularly to catch data races across goroutines and shared maps.
- Run `go vet ./...`, `staticcheck ./...`, and `golangci-lint run` to enforce mechanical checks at zero scar-token cost.
- Write `fuzz` tests (`func FuzzX(f *testing.F)`) for parsers, decoders, and untrusted input handlers.

### Authoritative Lookup Resources

- [Effective Go (BSD-3-Clause)](https://go.dev/doc/effective_go)
- [The Go Programming Language Specification (BSD-3-Clause)](https://go.dev/ref/spec)
- [The Go Memory Model (BSD-3-Clause)](https://go.dev/ref/mem)
- [Go Frequently Asked Questions (BSD-3-Clause)](https://go.dev/doc/faq)
- [Go Wiki: CodeReviewComments (BSD-3-Clause)](https://go.dev/wiki/CodeReviewComments)
- [Go Wiki: CommonMistakes (BSD-3-Clause)](https://go.dev/wiki/CommonMistakes)
- [Go Standard Library Reference (BSD-3-Clause)](https://pkg.go.dev/std)
- [Uber Go Style Guide (Apache-2.0)](https://github.com/uber-go/guide/blob/master/style.md)
- [Google Go Style Guide (CC-BY-3.0)](https://google.github.io/styleguide/go/guide)
- [Staticcheck Check Documentation (MIT)](https://staticcheck.dev/docs/checks/)
