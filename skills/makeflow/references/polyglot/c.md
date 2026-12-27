# Polyglot Stack Guide: C

This guide covers detection markers, test and lint commands, smoke test templates, and isolation rules for C.

## 1. Detection Markers

Look for these files when scanning a C subproject:

- `CMakeLists.txt`, `meson.build`, `Makefile`, `vcpkg.json`, `conanfile.txt`, `*.c`, `*.h`

## 2. Standard Commands

Run these commands inside the C subproject directory:

- Targeted Test: `ctest -R <test_regex> --output-on-failure` or `make test`
- Parallel Test: `ctest --test-dir build --parallel <N> --output-on-failure`
- Format: `clang-format --dry-run -Werror $(find src include -name '*.c' -o -name '*.h')`
- Lint: `clang-tidy -p build/ <source_file>` or `cppcheck --error-exitcode=1 src/`

## 3. Smoke Test Template

If no unit test exists, create `tests/smoke_test.c`:

```c
#include <assert.h>

int main(void) {
    assert(1 == 1);
    return 0;
}
```

## 4. Test Isolation and Memory Safety

Follow three safety rules in C tests:

1. Use function pointer tables to stub hardware devices and network sockets.
2. Do not write to fixed paths under `/tmp`. Create unique scratch directories with `mkdtemp()`.
3. Compile test targets with `-fsanitize=address,undefined` when supported to catch memory errors early.

## Idiomatic Directory and Module Structure

- **Library and Domain Layer**: Place public headers in `include/<pkg>/` and compiled library sources in `src/`. Keep library code free of CLI state.
- **Executable Entrypoints and Controllers**: Place thin `main()` binaries in `apps/` or `tools/`. Link executables one-way against library targets.
- **Test Suite Placement and Naming**: Place unit and integration suites in `tests/` and register them with CTest in `CMakeLists.txt`.
- **Structural Anti-Patterns to Flag at Target 15**: Flag non-inline function definitions in headers, circular header includes, or test binaries inside `src/`.

## Code Documentation Standards and Tree Assembly

- **Project Convention Detection**: Inspect `Doxyfile` or `CMakeLists.txt` (`find_package(Doxygen)`) and existing header comments before writing code (`SCAR-PROC-0159`).
- **Idiomatic Doc Comment Standard**: Use `Doxygen` blocks (`/** ... */`) with `@param` and `@return` tags above public declarations in `include/`.
- **Documentation Tree Assembly Command**: Run `doxygen Doxyfile` with `WARN_AS_ERROR = YES` so missing parameter docs fail the build.
- **Documentation Anti-Patterns to Flag at Target 40**: Flag `@param` tags that mismatch function signatures, undocumented public headers, or broken `Doxygen` references.

## Testable Script Pattern (Runner)

Implement the six-stage `SCAR-ARCH-0005` lifecycle from [`14_design_patterns_and_architecture.md`](../14_design_patterns_and_architecture.md) using a `struct script_runner` table and `script_runner_execute()`.
Inject `FILE *` streams (such as `tmpfile()` or `fmemopen()`) in unit tests.
Return integer exit codes without calling `exit()` inside business functions.

```c
#include <stdio.h>
#include <string.h>

typedef struct {
    FILE *in;
    FILE *out;
    FILE *err;
} script_streams_t;

typedef struct script_runner {
    int (*parse_args)(void *ctx, int argc, char *const argv[], const script_streams_t *io);
    int (*setup)(void *ctx, const script_streams_t *io);
    int (*run)(void *ctx, const script_streams_t *io);
    void (*cleanup)(void *ctx, int exit_code);
} script_runner_t;

int script_runner_execute(
    const script_runner_t *runner,
    void *ctx,
    int argc,
    char *const argv[],
    const script_streams_t *io) {
    script_streams_t streams = {
        .in = (io && io->in) ? io->in : stdin,
        .out = (io && io->out) ? io->out : stdout,
        .err = (io && io->err) ? io->err : stderr,
    };
    int exit_code = 0;

    if (runner == NULL || runner->run == NULL) {
        fprintf(streams.err, "%s\n", "Error: invalid script runner");
        return 1;
    }
    if (runner->parse_args != NULL) {
        exit_code = runner->parse_args(ctx, argc, argv, &streams);
        if (exit_code != 0) {
            goto cleanup;
        }
    }
    if (runner->setup != NULL) {
        exit_code = runner->setup(ctx, &streams);
        if (exit_code != 0) {
            goto cleanup;
        }
    }
    exit_code = runner->run(ctx, &streams);

cleanup:
    if (runner->cleanup != NULL) {
        runner->cleanup(ctx, exit_code);
    }
    return exit_code;
}

typedef struct {
    int dry_run;
} sync_ctx_t;

static int sync_parse_args(void *raw, int argc, char *const argv[], const script_streams_t *io) {
    sync_ctx_t *ctx = (sync_ctx_t *)raw;
    ctx->dry_run = 0;
    for (int i = 1; i < argc; ++i) {
        if (strcmp(argv[i], "--dry-run") == 0) {
            ctx->dry_run = 1;
        } else {
            fprintf(io->err, "Error: unknown flag %s\n", argv[i]);
            return 2;
        }
    }
    return 0;
}

static int sync_run(void *raw, const script_streams_t *io) {
    const sync_ctx_t *ctx = (const sync_ctx_t *)raw;
    fprintf(io->out, "Sync complete (dry_run=%d).\n", ctx->dry_run);
    return 0;
}

/* Outermost apps/sync_cli.c entrypoint:
int main(int argc, char *argv[]) {
    sync_ctx_t ctx = {0};
    script_runner_t runner = {
        .parse_args = sync_parse_args,
        .setup = NULL,
        .run = sync_run,
        .cleanup = NULL,
    };
    return script_runner_execute(&runner, &ctx, argc, argv, NULL);
}
*/
```

## Idiomatic Design Defaults

Apply these practical defaults alongside `-Wall -Wextra -Werror`, `clang-tidy`, `cppcheck`, and sanitizers when writing C code.

### Ownership, Lifecycles, and Single-Exit Cleanup

- Adopt single-exit `goto cleanup;` teardown so every error path frees handles, locks, and heap blocks cleanly.
- Zero-initialize owned pointers (`T *p = NULL;`) and file descriptors (`int fd = -1;`) before the first fallible call.
- Release resources in reverse acquisition order inside the `cleanup:` label.
- Set struct member pointers to `NULL` immediately after `free()` so repeated teardown stays safe.
- Check every `malloc`, `calloc`, `realloc`, `fopen`, `open`, and I/O return value before continuing.
- Assign `realloc` results to a temporary pointer (`void *tmp = realloc(p, n);`) before overwriting `p`.
- Never pass zero to `realloc(p, 0)`. Call `free(p)` and set `p = NULL` explicitly.
- Document pointer ownership and lifetime rules on every public header function signature.
- Never return or store pointers to stack locals or inner block-scoped compound literals.
- Scrub cryptographic keys and passwords with `memset_explicit()`, `explicit_bzero()`, or a `volatile` wipe loop before `free()`.

### Buffers, Strings, and Bounds Checking

- Pass explicit `(ptr, len)` buffer pairs to every array or slice helper instead of relying on `sizeof`.
- Size allocations and clears with `sizeof(*ptr)` rather than `sizeof(ptr)` or duplicated type names.
- Never copy C strings with `strncpy`. Copy bounded slices with `strnlen` plus `memcpy` and write `'\0'`.
- Check `int n = snprintf(...)` for `n < 0` or `(size_t)n >= rem` before advancing buffer cursors.
- Guard `memcpy`, `memmove`, `memset`, and `qsort` with `if (n > 0)` when pointers may be `NULL`.
- Use `memmove` instead of `memcpy` whenever source and destination ranges may overlap.
- Validate remaining span (`len <= (size_t)(end - p)`) before advancing pointer cursors to avoid out-of-bounds pointer arithmetic.
- Always pass compile-time literal format strings (`printf("%s", msg)`) and annotate custom wrappers with `__attribute__((format(printf, m, n)))`.
- Cast `char` arguments to `(unsigned char)` before passing them to any `<ctype.h>` function.
- Avoid variable-length arrays (`VLA`) and `alloca()` on runtime sizes. Compile with `-Werror=vla` and bound stack buffers.
- Parse numbers with `strtol`, `strtoll`, or `strtoull` while resetting `errno = 0` and verifying `endptr` and `ERANGE`.
- Bind string literals strictly to `const char *` and compile with `-Wwrite-strings`.

### Integers, Types, and Arithmetic Safety

- Use `size_t` consistently for object sizes, counts, capacities, and non-negative array indices.
- Use fixed-width `<stdint.h>` types (`uint32_t`, `int64_t`) for binary protocols, storage formats, and hardware registers.
- Reject negative signed values before casting `int`, `ssize_t`, or `ptrdiff_t` to `size_t`.
- Check signed integer bounds before adding or multiplying, or use C23 `<stdckdint.h>` `ckd_add` and `ckd_mul`.
- Use `calloc(count, sizeof(*ptr))` or check `count <= SIZE_MAX / sizeof(*ptr)` to stop unsigned allocation wraparound.
- Verify `offset <= cap` before subtracting `cap - offset` on unsigned lengths.
- Cast narrow `int` or `uint32_t` operands to `size_t` or `int64_t` before multiplying into wide results.
- Guard `divisor == 0` and `(dividend == INT_MIN && divisor == -1)` before signed `/` or `%`.
- Use unsigned literals (`UINT64_C(1) << n`) for bitmasks and verify `n < width` before shifting.

### Pointers, Aliasing, Structs, and ABI Boundaries

- Use `memcpy(&val, buf, sizeof(val))` for type punning instead of casting incompatible pointer types.
- Compare structs field by field rather than calling `memcmp` over indeterminate alignment padding bytes.
- Serialize wire structs field by field in explicit endianness instead of writing raw struct memory.
- Never take the address of a member inside a `__attribute__((packed))` struct. Copy it into an aligned local first.
- Allocate C99 flexible-array structs dynamically with overflow-checked sizing, and copy them by total byte count via `memcpy`.
- Keep opaque struct pointers (`typedef struct foo foo_t;`) in public headers to preserve ABI compatibility.
- Declare read-only pointer parameters `const T *` and use `restrict` only when non-aliasing is guaranteed.

### Preprocessor, Macros, and Linkage Hygiene

- Prefer `static inline` functions over function-like macros to preserve type checks and single argument evaluation.
- Parenthesize every macro parameter and result, and wrap multi-statement macros in `do { ... } while (0)`.
- Split stateful increments and stream reader calls into separate statements so argument evaluation order never matters.
- Keep `assert()` strictly side-effect-free because release builds compiled with `-DNDEBUG` remove assertions completely.
- Mark file-private helpers and globals `static` to keep internal linkage clean.
- Name header include guards without leading underscores (`PKG_MODULE_H_INCLUDED`) to avoid ISO C reserved identifiers.

### POSIX I/O, Signals, and Concurrency

- Store `fgetc`, `getc`, `getchar`, and `getopt` results in `int`, never `char`, to preserve `EOF`.
- Check syscall return values before reading `errno`, and copy `int saved_errno = errno;` before cleanup calls.
- Open descriptors with `O_CLOEXEC`, `SOCK_CLOEXEC`, or `fopen` `"e"` so child `exec` never inherits handles.
- Wrap POSIX `read` and `write` calls in loops that retry `EINTR` and complete partial transfers.
- Open files atomically with `O_CREAT | O_EXCL | O_NOFOLLOW` and inspect `fstat(fd, &st)` instead of `stat()` then `open()`.
- Call `fseek`, `fsetpos`, or `rewind` before switching an update stream from read to write. Call `fflush` or `fseek` before switching from write to read.
- Use reentrant `strtok_r`, `localtime_r`, `gmtime_r`, and `strerror_r` inside libraries and threaded programs.
- Inside POSIX signal handlers, set only `volatile sig_atomic_t` flags or write to a self-pipe while preserving `errno`.
- Synchronize shared thread state with C11 `<stdatomic.h>` or `pthread_mutex_t`, never plain `volatile`.
- Wrap `pthread_cond_wait` and `cnd_wait` inside `while (!predicate)` loops to handle spurious wakeups.
- Avoid concurrent unsynchronized writes to adjacent struct bit-fields sharing one memory location.

### Static Analysis, Compiler Flags, and Sanitizers

- Compile and test with `-Wall -Wextra -Werror -Wpedantic -Wconversion -Wshadow -Wformat=2 -Werror=vla`.
- Run CI test suites under `-fsanitize=address,undefined` (`ASan` and `UBSan`) with `-fno-omit-frame-pointer`.
- Run multithreaded C test suites under `-fsanitize=thread` (`TSan`) to catch data races and lock inversions.
- Enable `clang-tidy` `bugprone-*`, `cert-*`, and `clang-analyzer-*` checks alongside `cppcheck` in CI.

### Authoritative Lookup Resources

- [SEI CERT C Coding Standard (GitHub Pages, CC-BY-4.0 / MIT)](https://cmu-sei.github.io/secure-coding-standards/)
- [SEI CERT Coding Standards Source Repository (cmu-sei, CC-BY-4.0 / MIT)](https://github.com/cmu-sei/secure-coding-standards)
- [SEI CERT C Coding Standard Confluence Index (cmu-sei, CC-BY-4.0)](https://wiki.sei.cmu.edu/confluence/display/c/SEI+CERT+C+Coding+Standard)
- [LLVM Clang-Tidy Checks Index (Apache-2.0 with LLVM Exception)](https://clang.llvm.org/extra/clang-tidy/checks/list.html)
- [LLVM Clang-Tidy `cert-*` Checks (Apache-2.0 with LLVM Exception)](https://clang.llvm.org/extra/clang-tidy/checks/list.html#cert)
- [LLVM Clang-Tidy `bugprone-*` Checks (Apache-2.0 with LLVM Exception)](https://clang.llvm.org/extra/clang-tidy/checks/list.html#bugprone)
- [LLVM Clang AddressSanitizer Documentation (Apache-2.0 with LLVM Exception)](https://clang.llvm.org/docs/AddressSanitizer.html)
- [LLVM Clang UndefinedBehaviorSanitizer Documentation (Apache-2.0 with LLVM Exception)](https://clang.llvm.org/docs/UndefinedBehaviorSanitizer.html)
- [LLVM Clang ThreadSanitizer Documentation (Apache-2.0 with LLVM Exception)](https://clang.llvm.org/docs/ThreadSanitizer.html)
- [LLVM Clang Static Analyzer Documentation (Apache-2.0 with LLVM Exception)](https://clang.llvm.org/docs/ClangStaticAnalyzer.html)
