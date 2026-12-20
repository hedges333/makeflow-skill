# Polyglot Stack Guide: C++

This guide covers detection markers, test and lint commands, smoke test templates, and isolation rules for C++.

## 1. Detection Markers

Look for these files when scanning a C++ subproject:

- `CMakeLists.txt`, `meson.build`, `Makefile`, `vcpkg.json`, `conanfile.txt`, `*.cpp`, `*.cc`, `*.cxx`, `*.hpp`, `*.hh`

## 2. Standard Commands

Run these commands inside the C++ subproject directory:

- Targeted Test: `ctest -R <test_regex> --output-on-failure` or `make test`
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
