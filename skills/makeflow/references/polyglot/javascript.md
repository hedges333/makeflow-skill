# Polyglot Stack Guide: JavaScript

This guide covers detection markers, test and lint commands, smoke test templates, and isolation rules for JavaScript and Node.js.

## 1. Detection Markers

Look for these files when scanning a JavaScript or Node.js subproject:

- `package.json`, `pnpm-lock.yaml`, `yarn.lock`, `package-lock.json`, `*.js`, `*.mjs`, `*.cjs`

## 2. Standard Commands

Run these commands inside the subproject directory:

- Targeted Test (Node.js built-in): `node --test <path>`
- Targeted Test (Runner): `npm test`, `npx vitest run <path>`, or `npx jest <path>`
- Format: `npx prettier --check .` (write mode: `npx prettier --write .`)
- Lint: `npx eslint .`

## 3. Smoke Test Template

If no test directory exists, create `tests/smoke.test.js`:

```javascript
const test = require('node:test');
const assert = require('node:assert');

test('smoke test harness', () => {
  assert.strictEqual(true, true);
});
```

## 4. Test Database and Network Isolation

Follow three isolation rules in Node.js JavaScript tests:

1. Make sure that `NODE_ENV=test` is set in every test command.
2. Use in-memory SQLite (`better-sqlite3` with `:memory:`) or local Docker test containers.
3. Stub external HTTP requests with `msw` (Mock Service Worker) or `nock`.

## Idiomatic Directory and Module Structure

- **Library and Domain Layer**: Place pure domain modules in `src/lib/` or `src/domain/`. Export the public package surface through `src/index.js`.
- **Executable Entrypoints and Controllers**: Place thin CLI scripts or server bootstrap files in `src/cli/` or `bin/` importing one-way from `src/lib/`.
- **Test Suite Placement and Naming**: Place `node:test`, Vitest, or Jest suites in `tests/*.test.js` or co-located `*.spec.js` files.
- **Structural Anti-Patterns to Flag at Target 15**: Flag circular barrel `index.js` imports, business logic in CLI entrypoints, or unguarded import side effects.

## Code Documentation Standards and Tree Assembly

- **Project Convention Detection**: Inspect `jsdoc.json` and `package.json` doc scripts at Target 15 (`SCAR-PROC-0159`).
- **Idiomatic Doc Comment Standard**: Write `JSDoc` blocks (`/** @param @returns @throws @example */`) on exported functions and classes.
- **Documentation Tree Assembly Command**: Run `npx jsdoc -c jsdoc.json` to build API docs and verify exported symbol documentation.
- **Documentation Anti-Patterns to Flag at Target 40**: Flag stale `@param` names, untyped public `JSDoc` parameters, or undocumented exported modules.

## Testable Script Pattern (BaseScript)

Implement the `SCAR-ARCH-0005` Template Method lifecycle from [`14_design_patterns_and_architecture.md`](../14_design_patterns_and_architecture.md) in a reusable JavaScript `BaseScript` class.

```javascript
class BaseScript {
  constructor() {
    this.stdout = process.stdout;
    this.stderr = process.stderr;
  }

  async setup() {}
  async run() {
    throw new Error('Subclasses must implement run()');
  }
  async cleanup(_exitCode) {}

  async execute(args = process.argv.slice(2), stdout, stderr) {
    if (stdout) this.stdout = stdout;
    if (stderr) this.stderr = stderr;
    this.args = args;
    let exitCode = 0;
    try {
      await this.setup();
      exitCode = await this.run();
    } catch (err) {
      exitCode = 1;
      this.stderr.write(`Error: ${err}\n`);
    } finally {
      await this.cleanup(exitCode);
    }
    return exitCode;
  }
}

module.exports = { BaseScript };
```
