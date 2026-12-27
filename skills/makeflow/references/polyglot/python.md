# Polyglot Stack Guide: Python

This guide covers detection markers, test and lint commands, smoke test templates, and database isolation for Python.

## 1. Detection Markers

Look for these files when scanning a Python subproject:

- `pyproject.toml`, `requirements.txt`, `setup.py`, `Pipfile`, `tox.ini`

## 2. Standard Commands

Run these commands inside the Python subproject directory:

- Targeted Test: `pytest <subproject>/tests/ -v` (or `python3 -m unittest discover <subproject>/tests`)
- Parallel Test: `pytest -n auto --dist worksteal` (with `pytest-xdist`, or `pytest -n <N> --dist worksteal` capped to CPU affinity)
- Format: `ruff format --check .` or `black --check .`
- Lint: `ruff check .` or `flake8 .`
- Type Check: `mypy .` or `pyright`

## 3. Smoke Test Template

If the subproject has no test directory, create `tests/test_smoke.py`:

```python
"""Smoke test template for Python subprojects."""


def test_smoke():
  """Makes sure that the test runner executes cleanly."""
  assert True
```

## 4. Test Database and Network Isolation

Follow five isolation rules in Python tests:

1. Use SQLite in-memory connections (`sqlite:///:memory:`) for unit tests.
2. For PostgreSQL or MySQL integration tests, set `TEST_DATABASE_URL=postgres://user:pass@localhost:5432/<app>_test`.
3. Never point `DATABASE_URL` to staging or production hosts.
4. Mock external HTTP requests with `pytest-mock` or `unittest.mock`.
5. Use `tempfile.TemporaryDirectory()` for temporary files (`SCAR-TEST-0045`). Never hardcode `/tmp/` writes or rely on manual `mkdtemp` or `NamedTemporaryFile(delete=False)` cleanup.

## Idiomatic Directory and Module Structure

- **Library and Domain Layer**: Place reusable modules in `src/<pkg>/` or `lib/` with `__init__.py` and zero executable shebang headers (`SCAR-ARCH-0005`).
- **Executable Entrypoints and Controllers**: Place thin CLI wrappers in `scripts/` subclassing `BaseScript` and delegating `run()` to `lib/` without cross-script imports.
- **Test Suite Placement and Naming**: Place suites in `tests/test_*.py` with behavioral domain names (`SCAR-TEST-0022`) so `pytest` and `unittest` discover them automatically.
- **Structural Anti-Patterns to Flag at Target 15**: Flag peer script imports (`from scripts.other import ...`), shebangs inside `lib/`, or unguarded module-level side effects.

## Code Documentation Standards and Tree Assembly

- **Project Convention Detection**: Inspect `docs/conf.py`, `mkdocs.yml`, or `pyproject.toml` (`[tool.ruff.lint.pydocstyle]`) for docstring conventions at Target 15 (`SCAR-PROC-0159`).
- **Idiomatic Doc Comment Standard**: Write `PEP 257` docstrings (Google, NumPy, or Sphinx style) documenting `Args:`, `Returns:`, and `Raises:`.
- **Documentation Tree Assembly Command**: Run `sphinx-build -W -b html docs/ docs/_build/html` or `mkdocs build --strict` to verify the documentation tree.
- **Documentation Anti-Patterns to Flag at Target 40**: Flag `Args:` or `Raises:` sections that mismatch function signatures or mixed docstring styles.

## Testable Script Pattern (BaseScript)

Implement the `SCAR-ARCH-0005` Template Method lifecycle from [`14_design_patterns_and_architecture.md`](../14_design_patterns_and_architecture.md) in a reusable `BaseScript` class.

```python
import sys
from typing import List, Optional, TextIO

class BaseScript:
    def __init__(self) -> None:
        self.stdout: TextIO = sys.stdout
        self.stderr: TextIO = sys.stderr
        self.raw_args: List[str] = []

    def parse_args(self, args: Optional[List[str]] = None) -> None:
        self.raw_args = list(args) if args is not None else []

    def setup(self) -> None:
        pass

    def run(self) -> Optional[int]:
        return 0

    def cleanup(self, exit_code: int) -> None:
        pass

    def execute(self, args: Optional[List[str]] = None, stdout: Optional[TextIO] = None, stderr: Optional[TextIO] = None) -> int:
        self.stdout = stdout if stdout is not None else sys.stdout
        self.stderr = stderr if stderr is not None else sys.stderr
        if args is None:
            args = sys.argv[1:]
        exit_code = 0
        try:
            self.parse_args(args)
            self.setup()
            res = self.run()
            exit_code = 0 if res is None else int(res)
        except Exception as exc:
            raw_code = getattr(exc, "exit_code", 1)
            try:
                exit_code = int(raw_code)
            except (ValueError, TypeError):
                exit_code = 1
            self.stderr.write(f"Error: {exc}\n")
        finally:
            self.cleanup(exit_code)
        return exit_code

if __name__ == "__main__":
    sys.exit(BaseScript().execute())
```

Calling `self.stderr.write(...)` inside `except Exception as exc:` logs the error and satisfies `SCAR-AST-0001` (the structural syntax tree check). Run `make -f .workflow/state/Makefile ast-lint` directly without inspecting `scripts/ast_scrub.py`.

## Idiomatic Design Defaults

Apply these practical defaults alongside strict `ruff check`, `mypy`, or `pyright` runs. Query `workflow_query_scars` with `language: "python"` for conditional runtime traps.

### Types, Data Models, and Interfaces

- Prefer `@dataclass(frozen=True, slots=True)` for immutable value objects instead of untyped dictionaries at domain boundaries.
- Use `typing.Protocol` (`PEP 544`) for structural interfaces instead of deep abstract base class hierarchies.
- Use `TypedDict` only for JSON wire dictionaries that stay dictionary-shaped at API boundaries.
- Annotate all public function parameters and return types (`PEP 484`), and enable strict `mypy` or `pyright` checks in CI.
- Accept abstract read-only interfaces (`Sequence`, `Mapping`, `Iterable`) in function parameters and return concrete types (`list`, `dict`, `tuple`).
- Model finite discrete states with `enum.Enum` or `enum.StrEnum` instead of bare magic strings or integers.
- Guard runtime integer checks against booleans with `isinstance(val, int) and not isinstance(val, bool)`.
- Declare `ClassVar` for class constants and `dataclasses.field(default_factory=...)` for mutable per-instance dataclass attributes.

### Functions, State, and Control Flow

- Default optional mutable parameters to `None` and allocate fresh containers inside the function body.
- Keep functions small, cohesive, and single-purpose with explicit keyword-only arguments (`*`) for boolean flags and options.
- Bind loop variables eagerly with `functools.partial` or default arguments whenever creating callbacks inside loops.
- Use comprehensions or iterate over `list(container)` snapshots instead of mutating a list, dict, or set during iteration.
- Materialize `Iterable` inputs into `tuple(items)` once whenever a function traverses the sequence more than once.
- Pass `strict=True` to `zip()` whenever paired iterables must have identical lengths, or use `itertools.zip_longest()`.
- Use `str.removeprefix()` and `str.removesuffix()` instead of `lstrip()` or `rstrip()` for literal token trimming.
- Use `is None` and `is not None` for `None` checks, and reserve `==` for value comparisons.

### Files, Paths, Encoding, and Resources

- Use `pathlib.Path` for filesystem paths instead of string concatenation or raw `os.path` arithmetic.
- Pass `encoding="utf-8"` explicitly to every text `open()`, `Path.read_text()`, and `Path.write_text()` call (`PEP 597`).
- Acquire files, locks, sockets, and database connections through context managers (`with`) or `contextlib.ExitStack`.
- Resolve untrusted paths with `(base / rel).resolve()` and verify `target.is_relative_to(base.resolve())` before file access.
- Use `tempfile.TemporaryDirectory()` for scratch files and close handles before handing paths to external readers (`SCAR-TEST-0045`).
- Pass `filter="data"` to `tarfile.extractall()` and validate `zipfile` member paths against the extraction root.
- Copy files across system users with `shutil.copyfile` instead of `shutil.copy2` (`SCAR-LANG-PYTHON-SYS-0005`).
- Write large file updates atomically by writing to a sibling temp file, flushing, and calling `os.replace()`.

### Error Handling and Logging

- Catch specific exception classes or `Exception` at boundaries, never `BaseException` unless unconditionally re-raising.
- Preserve causal tracebacks with `raise DomainError(msg) from exc`, or suppress internal causes explicitly with `from None`.
- Handle concurrent `asyncio.TaskGroup` errors with `except*` (`PEP 654`) instead of plain `except` blocks.
- Keep `return`, `break`, and `continue` statements out of `finally` blocks so active exceptions propagate cleanly.
- Return `False` or `None` from custom `__exit__` methods unless explicitly suppressing a verified exception type.
- Obtain module loggers with `logging.getLogger(__name__)` and attach only `logging.NullHandler()` inside reusable libraries.
- Pass lazy `%s` placeholders to logger calls (`logger.info("Loaded %d rows", count)`) instead of eager f-strings.
- Reserve `logging.basicConfig()` and handler configuration strictly for top-level application entrypoints.

### Concurrency and Asyncio

- Retain strong references to background `asyncio.create_task()` handles in a tracked set, or prefer `asyncio.TaskGroup`.
- Keep synchronous I/O, `time.sleep()`, and CPU-bound loops off async event loops by offloading via `asyncio.to_thread()`.
- Always re-raise `asyncio.CancelledError` after cleanup so `asyncio.timeout()` and parent cancellation work cleanly.
- Select explicit `multiprocessing.get_context("spawn")` or `"forkserver"` whenever threads, sockets, or SQLite handles exist.
- Open database connections and network sockets inside child worker processes after startup rather than inheriting them.
- Synchronize shared mutable state across threads with `threading.Lock` or `queue.Queue` instead of relying on the GIL.
- Bound concurrent async fan-out with `asyncio.Semaphore` and structured `asyncio.TaskGroup` scopes.
- Run async test suites with `PYTHONASYNCIODEBUG=1` to surface slow callbacks and unawaited coroutines early.

### Subprocesses, OS Interaction, and Security

- Pass explicit `argv` lists with `shell=False` to `subprocess.run()` and place `--` before dynamic positional operands.
- Drain subprocess pipes with `subprocess.run(..., capture_output=True, timeout=...)` or `Popen.communicate()`, never `Popen.wait()`.
- Pass a minimal allowlisted `env` mapping when spawning external tools so ambient `os.environ` secrets stay isolated.
- Guard multithreaded subprocess registries with `threading.RLock` and broadcast `SIGTERM` under one shared `time.monotonic()` deadline (`SCAR-SYS-0009`).
- Never pass `preexec_fn` (such as `PR_SET_PDEATHSIG`) to `Popen` inside multithreaded Python worker pools (`SCAR-SYS-0009`).
- Never deserialize untrusted data with `pickle`, `marshal`, or `shelve`. Use JSON or explicit schema formats instead.
- Generate API keys, session IDs, and nonces with `secrets.token_urlsafe()` or `secrets.token_hex()`, never `random`.
- Compare tokens, API keys, and HMAC signatures with `hmac.compare_digest()` to prevent timing side channels.
- Parse untrusted XML with `defusedxml` instead of stdlib `xml.etree.ElementTree`, `xml.dom`, or `xml.sax`.
- Validate full allowlist strings with `re.fullmatch()` or `\A...\Z` so trailing newlines never slip past `$`.

### Data, Serialization, Time, and SQLite

- Construct `decimal.Decimal` from strings or integers (`Decimal("0.1")`) and pass `parse_float=Decimal` to `json.loads()` for currency.
- Pass `allow_nan=False` to `json.dumps()` on external APIs so non-standard `NaN` or `Infinity` never leak onto the wire.
- Guard floating-point sorting and comparisons with `math.isfinite()` and test `NaN` strictly with `math.isnan()`.
- Create timezone-aware UTC timestamps with `datetime.now(timezone.utc)` and convert via `zoneinfo.ZoneInfo` only at display edges.
- Measure elapsed durations, deadlines, and TTL windows with `time.monotonic()`, never wall-clock `time.time()`.
- Pass an explicit finite `timeout=` on every `urllib.request.urlopen()`, `http.client`, and `socket` call.
- Wrap `sqlite3.connect()` in `contextlib.closing()` or `finally: conn.close()` because `with conn:` commits without closing.
- Run `conn.execute("PRAGMA foreign_keys = ON")` on every opened `sqlite3` connection inside a shared connection factory.

### Modularity, Packaging, and Dependency Injection

- Prefer explicit constructor dependency injection over module-global mutable singletons so components stay testable.
- Execute package modules via `python3 -m pkg.mod` instead of file path to prevent `__main__` dual-import identity splits.
- Use `copy.deepcopy()` or immutable value types when cloning nested dicts and lists before mutation.
- Use `@functools.cached_property` or pure helper functions instead of `@functools.lru_cache` on instance methods.
- Ensure base URLs end with `/` when calling `urllib.parse.urljoin()` and verify the parsed scheme and host.
- Keep package dependencies pinned in `pyproject.toml` and avoid import-time network, filesystem, or logging side effects.

### Testing and Static Verification

- Run `ruff check`, `mypy` or `pyright`, and `pytest -v -x` (or `unittest -v -f`) in fast inner loops.
- Patch imported dependencies at their lookup site with `unittest.mock.patch(..., autospec=True)` or inject test doubles.
- Run tests with `PYTHONWARNDEFAULTENCODING=1` and `PYTHONWARNINGS=default` to catch locale and deprecation issues early.
- Keep unit tests hermetic using in-memory SQLite, `tempfile.TemporaryDirectory()`, and mocked network boundaries (`SCAR-TEST-0008`).
- Use `copy.deepcopy()` or fresh factory helpers per test case so shared fixtures never bleed state across tests.
- Write concrete failure-mode assertions checking specific error types and messages rather than bare non-empty checks (`SCAR-TEST-0050`).

### Authoritative Lookup Resources

Use these permissive open-source references when checking Python semantics, style, and lint rules:

- [Python 3 Official Documentation](https://docs.python.org/3/) (`PSF-2.0` / `0BSD`): Language Reference, Data Model, Standard Library, and FAQs.
- [Python Enhancement Proposals (PEPs)](https://peps.python.org/) (`CC0-1.0` / Public Domain): PEP 8, PEP 20, PEP 484, PEP 544, PEP 597, PEP 618, PEP 654, and PEP 687.
- [Google Python Style Guide](https://google.github.io/styleguide/pyguide.html) (`CC-BY-3.0`): Idiomatic style, exceptions, typing, docstrings, and modularity defaults.
- [Ruff Linter Rules Reference](https://docs.astral.sh/ruff/rules/) (`MIT`): Semantic opt-in rule rationales (`B`, `ASYNC`, `S`, `PERF`, `DTZ`, `PLW`, `TRY`).
- [Mypy Documentation](https://mypy.readthedocs.io/en/stable/) (`MIT`) and [Pyright Documentation](https://microsoft.github.io/pyright/) (`MIT`): Static type-checking configuration and strictness options.
