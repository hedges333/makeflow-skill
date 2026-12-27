# Polyglot Stack Guide: Rust

This guide covers detection markers, test and lint commands, smoke test templates, and isolation rules for Rust.

## 1. Detection Markers

Look for these files when scanning a Rust crate or workspace:

- `Cargo.toml`, `Cargo.lock`

## 2. Standard Commands

Run these commands inside the crate or workspace root:

- Targeted Test: `cargo test -p <package>` or `cargo test --test <name>`
- Parallel Test: `cargo test -- --test-threads=<N>` or `cargo nextest run -j <N>`
- Format: `cargo fmt -- --check`
- Lint: `cargo clippy --all-targets -- -D warnings`

## 3. Smoke Test Template

If no integration test exists, create `tests/smoke_test.rs`:

```rust
#[test]
fn test_smoke_harness() {
    assert!(true);
}
```

## 4. Test Isolation

Follow three isolation rules in Rust tests:

1. Create temporary directories with the `tempfile` crate so Rust deletes them automatically on drop.
2. Place database access behind traits and pass mock implementations in unit tests.
3. For database integration tests, use SQLite in-memory connections or local containers through `testcontainers-rs`.

## Idiomatic Directory and Module Structure

- **Library and Domain Layer**: Expose reusable types and functions from `src/lib.rs` and domain submodules so benchmarks and integration tests can import them.
- **Executable Entrypoints and Controllers**: Keep `src/main.rs` and `src/bin/*.rs` as thin CLI wrappers that parse arguments and call `src/lib.rs`.
- **Test Suite Placement and Naming**: Place private unit tests in inline `#[cfg(test)] mod tests` blocks and black-box integration suites in `tests/*.rs`.
- **Structural Anti-Patterns to Flag at Target 15**: Flag core domain logic trapped inside `src/main.rs` where `tests/*.rs` cannot import it, or unguarded `#[cfg(test)]` modules.

## Code Documentation Standards and Tree Assembly

- **Project Convention Detection**: Inspect `Cargo.toml` (`[package.metadata.docs.rs]`) and `src/lib.rs` for `#![warn(missing_docs)]` at Target 15 (`SCAR-PROC-0159`).
- **Idiomatic Doc Comment Standard**: Write `rustdoc` `///` item comments and `//!` module headers with `# Errors`, `# Panics`, and `# Examples` sections.
- **Documentation Tree Assembly Command**: Run `RUSTDOCFLAGS="-D warnings" cargo doc --no-deps --all-features` and `cargo test --doc` to verify the tree.
- **Documentation Anti-Patterns to Flag at Target 40**: Flag `pub fn` items returning `Result` without `# Errors`, broken intra-doc links, or failing doctests.

## Testable Script Pattern (Runner)

Implement the `SCAR-ARCH-0005` runner lifecycle from [`14_design_patterns_and_architecture.md`](../14_design_patterns_and_architecture.md) through a trait without calling `std::process::exit` inside business methods.

```rust
use std::io::Write;

pub trait Script {
    fn setup(&mut self) -> Result<(), Box<dyn std::error::Error>> {
        Ok(())
    }
    fn run(
        &mut self,
        args: &[String],
        stdout: &mut dyn Write,
        stderr: &mut dyn Write,
    ) -> Result<i32, Box<dyn std::error::Error>>;
    fn cleanup(&mut self, _exit_code: i32) {}
}

pub fn execute(
    script: &mut dyn Script,
    args: &[String],
    stdout: &mut dyn Write,
    stderr: &mut dyn Write,
) -> i32 {
    let exit_code = match script.setup().and_then(|()| script.run(args, stdout, stderr)) {
        Ok(code) => code,
        Err(err) => {
            let _ = writeln!(stderr, "Error: {err}");
            1
        }
    };
    script.cleanup(exit_code);
    exit_code
}
```

## Idiomatic Design Defaults

Apply these practical defaults alongside `cargo clippy --all-targets -- -D warnings` and `cargo test` when writing Rust code.

### Type-Driven Design, Ownership, and Borrowing

- Make illegal states unrepresentable using algebraic `enum` types, newtype wrappers, and typestate builders.
- Wrap raw primitives like IDs, units, or validated paths in distinct newtype structs (`struct UserId(u64);`).
- Encode multi-step lifecycle transitions in typestate parameters so invalid transitions fail at compile time.
- Accept borrowed views (`&T`, `&str`, `&[T]`, `&Path`) in function parameters instead of owned `String` or `Vec<T>`.
- Return owned values (`String`, `Vec<T>`) when constructing new data, and use `Cow<'_, str>` for conditional allocation.
- Prefer borrowing and iterators over calling `.clone()` to satisfy the borrow checker.
- Use `std::mem::take` or `std::mem::replace` to move fields out of `&mut self` without cloning.
- Implement standard conversion traits (`From`, `TryFrom`, `AsRef`, `Display`, `Default`) so callers compose types naturally.
- Derive common value traits (`Debug`, `Clone`, `PartialEq`, `Eq`, `Hash`) on public data types when semantically valid.
- Prefer composition with small focused traits over deep wrapper hierarchies or dynamic dispatch where generics stay simple.

### Error Handling, Lifecycles, and Resource Cleanup

- Use `thiserror` (or explicit `std::error::Error` enums) for structured, matchable library errors in `src/lib.rs`.
- Reserve `anyhow::Result` (or concrete CLI error types) for binary entrypoints (`src/main.rs`) and test harnesses.
- Ensure public library error types implement `std::error::Error + Send + Sync + 'static` for cross-thread propagation.
- Propagate recoverable failures with `?` instead of calling `.unwrap()` or `.expect()` in production library code.
- Never panic inside `Drop::drop` because a second panic during stack unwinding immediately aborts the process.
- Provide an explicit consuming `close(self) -> Result<...>` method for resources with fallible flush or teardown steps.
- Call `writer.flush()?` on `BufWriter` and `file.sync_all()?` on durable `File` writes before dropping handles.
- Declare dependent child fields above parent resource fields in structs because Rust drops fields top to bottom.
- Break `Rc` and `Arc` reference cycles using `Weak` back-references (`downgrade()`) or indexed arenas (`Vec`).

### Async Rust, Concurrency, and Synchronization

- Never call blocking `std::fs`, synchronous sockets, `std::thread::sleep`, or long CPU loops directly inside `async fn`.
- Offload blocking I/O or heavy CPU computations from async executors with `tokio::task::spawn_blocking` or dedicated thread pools.
- Drop synchronous `std::sync::MutexGuard`, `RwLockGuard`, and `RefCell` borrows inside tight blocks strictly before `.await`.
- Use `tokio::sync::Mutex` only when a lock must genuinely stay held across an `.await` point.
- Use documented cancel-safe futures inside `select!` loops, or pin long-lived futures outside the loop to resume them.
- Keep `std::sync::Mutex` critical sections short and panic-free, and restore invariants explicitly before recovering poisoned locks.
- Pair `Ordering::Release` stores with `Ordering::Acquire` loads when publishing shared non-atomic state through `std::sync::atomic`.
- Prefer message passing (`mpsc`, `oneshot`, `watch`) or `std::thread::scope` over shared mutable state across threads.

### Unsafe Rust, Pinning, and FFI Boundaries

- Keep every `unsafe` block minimal, isolated behind a safe module API, and documented with a `// SAFETY:` proof.
- Avoid materializing overlapping `&mut T` references or mutating behind `&T` outside `UnsafeCell` in `unsafe` code.
- Use `pin-project-lite` or `pin-project` for `Pin` projections instead of hand-rolling `unsafe { self.get_unchecked_mut() }`.
- Initialize `MaybeUninit` memory through raw pointer writes (`ptr::write`) before calling `assume_init()`, and avoid `mem::transmute`.
- Restore container invariants with stack drop guards whenever `unsafe` code calls generic `Clone`, `Drop`, or user closures.
- Mark FFI structs `#[repr(C)]`, pass `NonNull::dangling()` for zero-length slices, and use `bytemuck` for byte casts.
- Never rely on `Drop` executing for `unsafe` memory soundness because safe callers can invoke `std::mem::forget`.
- Wrap every `extern "C"` entrypoint and callback body in `std::panic::catch_unwind` to prevent unwinding across FFI.
- Free FFI allocations strictly with a paired deallocator from the allocating side (`Box::from_raw`, `CString::from_raw`).
- Let `rustc` auto-derive `Send` and `Sync`, and document field-level `// SAFETY:` proofs for any `unsafe impl`.
- Specify accurate `PhantomData` markers (`PhantomData<*mut T>` for invariance) on generic structs wrapping raw pointers.

### Arithmetic, Strings, Collections, and Portability

- Use `checked_add`, `checked_mul`, `saturating_*`, or `wrapping_*` on untrusted or boundary integer arithmetic for `--release` safety.
- Replace narrowing or sign-changing numeric `as` casts with `TryFrom` or `TryInto`, and widen via `From`.
- Slice `&str` safely with `str::get`, `char_indices()`, or `is_char_boundary()` instead of raw byte indices.
- Derive `Hash` and `Eq` together on map keys, and never mutate hashed fields through interior mutability.
- Use `BTreeMap` or sort collected keys before serializing `HashMap` entries so outputs and snapshots stay deterministic.
- Wrap looped `File`, `TcpStream`, or `stdout().lock()` I/O in `BufReader` and `BufWriter` to batch syscalls.

### API Stability, Cargo Features, and Performance

- Annotate extensible public enums and config structs with `#[non_exhaustive]`, or hide struct fields behind builders.
- Seal public traits not meant for downstream implementation with a private `Sealed` supertrait.
- Delegate large generic functions (`impl AsRef<Path>`) immediately to non-generic private inner helpers to curb monomorphization bloat.
- Keep every Cargo feature strictly additive (`std` instead of `no-std`) so workspace feature unification never conflicts.
- Avoid `std::env::set_var` and `set_current_dir` inside parallel `cargo test` threads. Inject parameters or use `Command::env`.

### Static Analysis, Miri, and Quality Tooling

- Run `cargo fmt -- --check` and `cargo clippy --all-targets -- -D warnings` on every change.
- Test crates across `--no-default-features` and `--all-features`, and audit `unsafe` modules under `cargo miri test`.
- Configure workspace `[lints.clippy]` for high-signal pedantic casts (`cast_possible_truncation`, `cast_sign_loss`) and `missing_errors_doc`.

### Authoritative Lookup Resources

- [The Rustonomicon (MIT / Apache-2.0)](https://doc.rust-lang.org/nomicon/)
- [Rust API Guidelines (MIT / Apache-2.0)](https://rust-lang.github.io/api-guidelines/)
- [The Rust Reference (MIT / Apache-2.0)](https://doc.rust-lang.org/reference/)
- [Asynchronous Programming in Rust (MIT / Apache-2.0)](https://rust-lang.github.io/async-book/)
- [Clippy Lint Documentation (MIT / Apache-2.0)](https://rust-lang.github.io/rust-clippy/master/index.html)
- [Rust Standard Library Documentation (MIT / Apache-2.0)](https://doc.rust-lang.org/std/)
- [The Cargo Book: Features Reference (MIT / Apache-2.0)](https://doc.rust-lang.org/cargo/reference/features.html)
- [Tokio Async Runtime Documentation (MIT)](https://docs.rs/tokio/latest/tokio/)
- [Tokio `select!` Cancellation Safety Guide (MIT)](https://docs.rs/tokio/latest/tokio/macro.select.html)
- [Rust Reference: Undefined Behavior Catalog (MIT / Apache-2.0)](https://doc.rust-lang.org/reference/behavior-considered-undefined.html)
- [Rust Reference: Destructors and Drop Order (MIT / Apache-2.0)](https://doc.rust-lang.org/reference/destructors.html)
- [Rust Standard Library: Pin and Structural Pinning (MIT / Apache-2.0)](https://doc.rust-lang.org/std/pin/index.html)
