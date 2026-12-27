# Polyglot Stack Guide: C++

This guide covers detection markers, test and lint commands, smoke test templates, and isolation rules for C++.

## 1. Detection Markers

Look for these files when scanning a C++ subproject:

- `CMakeLists.txt`, `meson.build`, `Makefile`, `vcpkg.json`, `conanfile.txt`, `*.cpp`, `*.cc`, `*.cxx`, `*.hpp`, `*.hh`

## 2. Standard Commands

Run these commands inside the C++ subproject directory:

- Targeted Test: `ctest -R <test_regex> --output-on-failure` or `make test`
- Parallel Test: `ctest --test-dir build --parallel <N> --output-on-failure`
- Format: `clang-format --dry-run -Werror $(find src include -name '*.cpp' -o -name '*.hpp')`
- Lint: `clang-tidy -p build/ <source_file>` or `cppcheck --error-exitcode=1 src/`

## 3. Smoke Test Template

If no unit test exists, create `tests/smoke_test.cpp`:

```cpp
#include <cassert>

int main() {
    assert(true);
    return 0;
}
```

## 4. Test Isolation and Memory Safety

Follow three safety rules in C++ tests:

1. Use abstract interfaces to stub hardware devices, clocks, and network sockets.
2. Do not write to fixed paths under `/tmp`. Create unique scratch directories under `std::filesystem::temp_directory_path()`.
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

## Testable Script Pattern (BaseScript)

Implement the `SCAR-ARCH-0005` Template Method lifecycle from [`14_design_patterns_and_architecture.md`](../14_design_patterns_and_architecture.md) in a reusable C++ `BaseScript` class.
Return an integer exit code from `execute()` instead of terminating the process inside business methods.

```cpp
#include <exception>
#include <iostream>
#include <span>
#include <string_view>
#include <vector>

class BaseScript {
public:
    virtual ~BaseScript() = default;

    int execute(
        std::span<const std::string_view> args,
        std::istream& in = std::cin,
        std::ostream& out = std::cout,
        std::ostream& err = std::cerr) noexcept {
        in_ = &in;
        out_ = &out;
        err_ = &err;
        int exit_code = 0;
        {
            struct CleanupGuard {
                BaseScript& self;
                int& code;
                ~CleanupGuard() noexcept {
                    try {
                        self.cleanup(code);
                    } catch (...) {
                        if (code == 0) {
                            code = 1;
                        }
                    }
                }
            } guard{*this, exit_code};

            try {
                parse_args(args);
                setup();
                exit_code = run();
            } catch (const std::exception& ex) {
                exit_code = 1;
                write_err("Error: ", ex.what());
            } catch (...) {
                exit_code = 1;
                write_err("Error: ", "unknown exception");
            }
        }
        return exit_code;
    }

protected:
    std::istream& in() noexcept { return *in_; }
    std::ostream& out() noexcept { return *out_; }
    std::ostream& err() noexcept { return *err_; }

    virtual void parse_args(std::span<const std::string_view> /*args*/) {}
    virtual void setup() {}
    virtual int run() = 0;
    virtual void cleanup(int /*exit_code*/) {}

private:
    void write_err(std::string_view prefix, std::string_view detail) noexcept {
        try {
            (*err_) << prefix << detail << '\n';
        } catch (...) {
        }
    }

    std::istream* in_ = &std::cin;
    std::ostream* out_ = &std::cout;
    std::ostream* err_ = &std::cerr;
};
```

In `main(int argc, char* argv[])`, build a `std::vector<std::string_view>(argv + 1, argv + argc)` and return `script.execute(args)`.

## Idiomatic Design Defaults

Apply these practical modern C++ defaults alongside `-Wall -Wextra -Werror`, `clang-tidy`, `cppcheck`, and sanitizers.
C++ automatically inherits [`c.md`](./c.md) and `c` scars via `cpp -> c` companion expansion for C-level rules.

### Ownership, RAII, and Resource Management

- Follow the Rule of Zero by owning resources through RAII types like `std::unique_ptr`, `std::vector`, and `std::string`.
- Allocate owned heap objects with `std::make_unique` or `std::make_shared` instead of raw `new` and `delete`.
- Use `std::unique_ptr` by default and reach for `std::shared_ptr` only when true shared ownership exists.
- Break cyclic `std::shared_ptr` ownership graphs with `std::weak_ptr` for back-references, caches, and observer links.
- Inherit publicly from `std::enable_shared_from_this<T>` when a managed object must produce a `std::shared_ptr` to itself.
- Pass non-owning raw pointers or references to functions that borrow objects without extending their lifetimes.
- Use `std::unique_ptr<T[]>` or `std::vector<T>` for dynamic arrays rather than `std::unique_ptr<T>` with `new T[]`.
- Wrap OS handles, sockets, and C pointers in dedicated RAII classes or `std::unique_ptr` with custom deleters.
- Keep a local owning copy of an aliased `std::shared_ptr` before passing its raw pointer to callees.

### Value Semantics, Rule of Zero/Five, and Class Design

- Prefer stack-allocated value semantics and `const` variables by default across domain models and helpers.
- Mark single-argument and default-argument constructors `explicit` to stop unintended implicit conversions.
- Declare a public `virtual` destructor or a `protected` non-virtual destructor on every polymorphic base class.
- Mark overriding member functions `override` and seal leaf polymorphic classes with `final` when inheritance stops there.
- Keep constructors and destructors free of virtual member calls because derived state is not active yet.
- Initialize class members in declaration order inside member initializer lists and use default member initializers.
- Define or `= delete` all five special members whenever a class manually manages a raw resource.
- Mark custom move constructors and move assignment operators `noexcept` so `std::vector` moves elements during reallocation.
- Pass and return polymorphic objects by reference or smart pointer rather than by value to prevent slicing.
- Never apply `memcpy`, `memset`, or `memcmp` to non-trivially-copyable C++ class objects.

### Views, Lifetimes, and Non-Owning References

- Use `std::string_view` and `std::span<const T>` for read-only non-owning function parameters.
- Store owning `std::string` or `std::vector` members inside structs and classes instead of non-owning views.
- Never return a `std::string_view`, `std::span`, or reference pointing to a local variable or temporary object.
- Never pass `std::string_view::data()` to C APIs expecting a NUL-terminated string.
- Bind intermediate temporaries to named local variables before iterating over sub-objects in range-based `for` loops.
- Use Construct-On-First-Use local `static` functions or `constinit` globals to avoid cross-unit static initialization order bugs.
- Prefer trivially destructible globals or explicit dependency injection over interdependent static singletons.

### STL Containers, Iterators, and Algorithms

- Prefer `std::vector` as the default contiguous sequence container and call `reserve()` when final size is known.
- Avoid holding iterators, pointers, or references into a `std::vector` across operations that may reallocate storage.
- Use `std::erase` and `std::erase_if` (C++20) or `it = container.erase(it)` when removing elements during iteration.
- Pair `std::remove` and `std::unique` immediately with `container.erase(...)` to shrink the container.
- Query maps with `find()`, `contains()`, or `at()` instead of `operator[]` when missing keys should not insert.
- Supply strict weak ordering comparators (`<` rather than `<=`) to `std::sort`, `std::set`, and `std::map`.
- Prefer `std::array<T, N>` over C arrays and `std::span<T>` over `(T*, size_t)` pairs in C++ interfaces.
- Check `has_value()` or `std::get_if` before accessing `std::optional` and `std::variant` values.

### Templates, Move Semantics, and Lambdas

- Return local variables directly (`return local;`) instead of `return std::move(local);` so compilers apply NRVO.
- Never apply `std::move` to `const` objects because moving a `const` value silently invokes a copy.
- Treat moved-from objects as valid only for destruction or complete reassignment unless the type documents stronger guarantees.
- Capture explicit values (`[x, self = shared_from_this()]`) in asynchronous or stored lambdas instead of `[&]` or `[this]`.
- Constrain forwarding-reference template constructors with C++20 `requires` clauses so they never hijack copy construction.
- Write `const auto&` or `auto&` in range loops and bindings whenever copying elements is unintended.
- Use parentheses `std::vector<int>(count, value)` when braced initialization `{a, b}` would select `std::initializer_list`.

### Exceptions, `noexcept`, and Error Handling

- Keep destructors, `swap`, and deallocation functions non-throwing because throwing during stack unwinding calls `std::terminate`.
- Catch exceptions by `const` reference (`catch (const std::exception& ex)`) and rethrow with bare `throw;`.
- Return `std::expected<T, E>` (C++23) or `std::optional<T>` for expected parse or lookup misses instead of exceptions.
- Reserve exceptions for invariant violations and unrecoverable boundary errors that callers cannot handle locally.
- Return status codes from `main()` and never call `std::exit()` or `std::abort()` inside library code.
- Catch all C++ exceptions at `extern "C"` callbacks and shared-library ABI boundaries before returning error codes.
- Call `seekp` or `seekg` before writing after a `std::fstream` read. Call `flush` or `seekg` before reading after writes.

### Concurrency, Atomics, and Coroutines

- Prefer `std::jthread` (C++20) or an RAII join guard over bare `std::thread` so threads always join cleanly.
- Lock multiple mutexes simultaneously with `std::scoped_lock lock(m1, m2);` to prevent lock-order inversion.
- Give every `std::lock_guard`, `std::unique_lock`, and `std::scoped_lock` a variable name so it does not unlock immediately.
- Use `std::call_once` with `std::once_flag` or function-local `static` initialization instead of manual double-checked locking.
- Pass parameters by value into C++20 coroutines instead of references or views that expire across `co_await`.
- Release every `std::mutex` lock guard before suspending a coroutine at `co_await` or `co_yield`.
- Store the `std::future` returned by `std::async` with explicit `std::launch::async` so tasks do not block silently.
- Synchronize concurrent reads and writes to the same `std::shared_ptr` object with a mutex or `std::atomic`.
- Join all worker threads before destroying any `std::mutex` member they lock.
- Use `std::atomic<T>` with explicit memory ordering rather than plain `volatile` for cross-thread shared flags.

### Static Analysis, Sanitizers, and Build Hygiene

- Compile with `-std=c++20 -Wall -Wextra -Werror -Wpedantic -Wshadow -Wnon-virtual-dtor -Wconversion`.
- Run CI tests under `-fsanitize=address,undefined` (`ASan`/`UBSan`) and multithreaded tests under `-fsanitize=thread` (`TSan`).
- Enable `clang-tidy` `cppcoreguidelines-*`, `modernize-*`, `bugprone-*`, `concurrency-*`, and `performance-*` checks alongside `cppcheck`.
- Mark header-defined functions and constants `inline` or `constexpr` to uphold the One Definition Rule across translation units.
- Never place `using namespace` directives in header files so downstream lookup stays predictable.
- Seed `<random>` engines with `std::random_device` for simulations and use OS CSPRNG libraries for cryptographic secrets.

### Authoritative Lookup Resources

- [C++ Core Guidelines (isocpp/CppCoreGuidelines, MIT)](https://isocpp.github.io/CppCoreGuidelines/CppCoreGuidelines)
- [C++ Core Guidelines Repository (isocpp, MIT)](https://github.com/isocpp/CppCoreGuidelines)
- [SEI CERT C++ Coding Standard (cmu-sei, CC-BY-4.0 / MIT)](https://wiki.sei.cmu.edu/confluence/display/cplusplus/SEI+CERT+C%2B%2B+Coding+Standard)
- [SEI CERT Coding Standards Repository (cmu-sei, CC-BY-4.0 / MIT)](https://github.com/cmu-sei/secure-coding-standards)
- [Google C++ Style Guide (google/styleguide, CC-BY-3.0)](https://google.github.io/styleguide/cppguide.html)
- [LLVM Clang-Tidy Checks Index (Apache-2.0 with LLVM Exception)](https://clang.llvm.org/extra/clang-tidy/checks/list.html)
- [LLVM Clang-Tidy `cppcoreguidelines-*` Checks (Apache-2.0 with LLVM Exception)](https://clang.llvm.org/extra/clang-tidy/checks/list.html#cppcoreguidelines)
- [LLVM Clang-Tidy `bugprone-*` Checks (Apache-2.0 with LLVM Exception)](https://clang.llvm.org/extra/clang-tidy/checks/list.html#bugprone)
- [LLVM Clang AddressSanitizer Documentation (Apache-2.0 with LLVM Exception)](https://clang.llvm.org/docs/AddressSanitizer.html)
- [LLVM Clang ThreadSanitizer Documentation (Apache-2.0 with LLVM Exception)](https://clang.llvm.org/docs/ThreadSanitizer.html)
