# Polyglot Stack Guide: TypeScript and JavaScript

This guide covers detection markers, test and lint commands, smoke test templates, and isolation rules for TypeScript and Node.js.

## 1. Detection Markers

Look for these files when scanning a TypeScript or JavaScript subproject:

- `package.json`, `tsconfig.json`, `pnpm-lock.yaml`, `yarn.lock`, `package-lock.json`

## 2. Standard Commands

Run these commands inside the subproject directory:

- Targeted Test (TypeScript): `npm test`, `npx vitest run <path>`, or `npx jest <path>`
- Targeted Test (Node.js built-in): `node --test`
- Format: `npx prettier --check .` (write mode: `npx prettier --write .`)
- Lint: `npx eslint .`

## 3. Smoke Test Templates

If no test directory exists, create `tests/smoke.test.ts` or `tests/smoke.test.js`.

### TypeScript (`tests/smoke.test.ts`)

```typescript
import { describe, expect, it } from 'vitest';

describe('Smoke Test Harness', () => {
  it('runs cleanly', () => {
    expect(true).toBe(true);
  });
});
```

### Node.js JavaScript (`tests/smoke.test.js`)

```javascript
const test = require('node:test');
const assert = require('node:assert');

test('smoke test harness', () => {
  assert.strictEqual(true, true);
});
```

## 4. Test Database and Network Isolation

Follow three isolation rules in Node.js and TypeScript tests:

1. Make sure that `NODE_ENV=test` is set in every test command.
2. Use in-memory SQLite (`better-sqlite3` with `:memory:`) or local Docker test containers.
3. Stub external HTTP requests with `msw` (Mock Service Worker) or `nock`.

## Idiomatic Directory and Module Structure

- **Library and Domain Layer**: Place pure domain modules in `src/lib/` or `src/domain/` and export the public package surface through `src/index.ts`.
- **Executable Entrypoints and Controllers**: Place thin CLI scripts or server bootstrap files in `src/cli/` or `bin/` that import one-way from `src/lib/`.
- **Test Suite Placement and Naming**: Place Vitest or Jest suites in `tests/*.test.ts` (or co-located `*.spec.ts`) and exclude test files from `tsconfig.build.json`.
- **Structural Anti-Patterns to Flag at Target 15**: Flag circular barrel `index.ts` imports, business logic in CLI entrypoints, or unguarded top-level side effects on module import.

## Code Documentation Standards and Tree Assembly

- **Project Convention Detection**: Inspect `typedoc.json`, `tsdoc.json`, or `jsdoc.json` and `package.json` doc scripts at Target 15 (`SCAR-PROC-159`).
- **Idiomatic Doc Comment Standard**: Write `TSDoc` or `JSDoc` blocks (`/** @param @returns @throws @example */`) on exported functions, classes, and interfaces.
- **Documentation Tree Assembly Command**: Run `npx typedoc --treatWarningsAsErrors` to build the API documentation tree and catch broken symbol links.
- **Documentation Anti-Patterns to Flag at Target 40**: Flag `@param` tags duplicating TypeScript types in `TSDoc`, stale parameter names, or undocumented exports.

## Testable Script Pattern (BaseScript)

Implement the `SCAR-ARCH-05` Template Method lifecycle from [`14_design_patterns_and_architecture.md`](../14_design_patterns_and_architecture.md) in a reusable TypeScript `BaseScript` class.

```typescript
import { Writable } from 'node:stream';

export abstract class BaseScript {
  protected stdout: Writable = process.stdout;
  protected stderr: Writable = process.stderr;

  abstract run(): Promise<number>;
  async setup(): Promise<void> {}
  async cleanup(exitCode: number): Promise<void> {}

  async execute(args: string[] = process.argv.slice(2), stdout?: Writable, stderr?: Writable): Promise<number> {
    if (stdout) this.stdout = stdout;
    if (stderr) this.stderr = stderr;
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
```
