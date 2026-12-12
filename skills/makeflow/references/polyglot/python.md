# Polyglot Stack Guide: Python

This guide covers detection markers, test and lint commands, smoke test templates, and database isolation for Python.

## 1. Detection Markers

Look for these files when scanning a Python subproject:

- `pyproject.toml`, `requirements.txt`, `setup.py`, `Pipfile`, `tox.ini`

## 2. Standard Commands

Run these commands inside the Python subproject directory:

- Targeted Test: `pytest <subproject>/tests/ -v` (or `python3 -m unittest discover <subproject>/tests`)
- Format: `ruff format --check .` or `black --check .`
- Lint: `ruff check .` or `flake8 .`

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
5. Use `tempfile.TemporaryDirectory()` for temporary files (`SCAR-TEST-45`). Never hardcode `/tmp/` writes or rely on manual `mkdtemp` or `NamedTemporaryFile(delete=False)` cleanup.

## Idiomatic Directory and Module Structure

- **Library and Domain Layer**: Place reusable modules in `src/<pkg>/` or `lib/` with `__init__.py` and zero executable shebang headers (`SCAR-ARCH-05`).
- **Executable Entrypoints and Controllers**: Place thin CLI wrappers in `scripts/` subclassing `BaseScript` and delegating `run()` to `lib/` without cross-script imports.
- **Test Suite Placement and Naming**: Place suites in `tests/test_*.py` with behavioral domain names (`SCAR-TEST-22`) so `pytest` and `unittest` discover them automatically.
- **Structural Anti-Patterns to Flag at Target 15**: Flag peer script imports (`from scripts.other import ...`), shebangs inside `lib/`, or unguarded module-level side effects.

## Code Documentation Standards and Tree Assembly

- **Project Convention Detection**: Inspect `docs/conf.py`, `mkdocs.yml`, or `pyproject.toml` (`[tool.ruff.lint.pydocstyle]`) for docstring conventions at Target 15 (`SCAR-PROC-159`).
- **Idiomatic Doc Comment Standard**: Write `PEP 257` docstrings (Google, NumPy, or Sphinx style) documenting `Args:`, `Returns:`, and `Raises:`.
- **Documentation Tree Assembly Command**: Run `sphinx-build -W -b html docs/ docs/_build/html` or `mkdocs build --strict` to verify the documentation tree.
- **Documentation Anti-Patterns to Flag at Target 40**: Flag `Args:` or `Raises:` sections that mismatch function signatures or mixed docstring styles.

## Testable Script Pattern (BaseScript)

Implement the `SCAR-ARCH-05` Template Method lifecycle from [`14_design_patterns_and_architecture.md`](../14_design_patterns_and_architecture.md) in a reusable `BaseScript` class.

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

Calling `self.stderr.write(...)` inside `except Exception as exc:` logs the error and satisfies `SCAR-AST-01` (the structural syntax tree check). Run `make -f .workflow/state/Makefile ast-lint` directly without inspecting `scripts/ast_scrub.py`.
