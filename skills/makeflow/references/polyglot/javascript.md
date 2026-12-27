# Polyglot Stack Guide: JavaScript

This guide covers detection markers, test and lint commands, smoke test templates, and isolation rules for JavaScript and Node.js.

## 1. Detection Markers

Look for these files when scanning a JavaScript or Node.js subproject:

- `package.json`, `pnpm-lock.yaml`, `yarn.lock`, `package-lock.json`, `*.js`, `*.mjs`, `*.cjs`

## 2. Standard Commands

Run these commands inside the subproject directory:

- Targeted Test (Node.js built-in): `node --test <path>`
- Targeted Test (Runner): `npm test`, `npx vitest run <path>`, or `npx jest <path>`
- Parallel Test: `npx vitest run --maxWorkers=<N>`, `npx jest --maxWorkers=<N>`, or `node --test --test-concurrency=<N>`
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

## Idiomatic Design Defaults

Apply these practical defaults alongside strict `eslint` and `prettier` checks.
Query `workflow_query_scars` with `language: "javascript"` for conditional runtime traps.

### Variables, Equality, and Functions

- Declare bindings with `const` by default and use `let` only for reassigned variables.
- Use strict equality (`===` and `!==`) for all comparisons instead of coercing `==`.
- Prefer `??` over `||` for default fallbacks so `0`, `false`, and `""` stay intact.
- Guard nullable API inputs with `??` because default parameters ignore explicit `null` values.
- Wrap object methods in arrow callbacks (`(...args) => svc.handle(...args)`) to preserve `this`.
- Prefer small pure functions and explicit parameter objects over positional boolean flag lists.
- Avoid mutating function parameters and return fresh values or copies at function boundaries.
- Always pass an explicit radix (`10`) to `parseInt()` and validate strict numbers with `Number()`.

### Data Structures, Immutability, and JSON

- Use `Map` and `Set` for dynamic user keys instead of plain `{}` dictionary objects.
- Use `Object.create(null)` when a plain key-value record must avoid `Object.prototype` lookups.
- Check own properties with `Object.hasOwn(obj, key)` rather than calling `obj.hasOwnProperty(key)`.
- Pass an explicit numeric comparator `(a, b) => a - b` and use `toSorted()` to sort arrays.
- Deep-clone nested mutable objects and test fixtures with `structuredClone()` instead of object spread.
- Validate untrusted JSON inputs with an explicit schema parser at every module boundary.
- Transport 64-bit integer IDs as JSON strings to prevent `Number.MAX_SAFE_INTEGER` precision loss.
- Serialize `BigInt`, `Map`, `Set`, and domain records through explicit DTO serializers before `JSON.stringify()`.

### Async, Promises, and the Event Loop

- Prefer `async` and `await` with explicit `try`/`catch` error boundaries over nested `.then()` chains.
- Always `await`, return, or synchronously `.catch()` every created promise in the same turn.
- Use `for...of` for sequential awaits or `Promise.all()` with `.map()` instead of `forEach(async ...)`.
- Choose `Promise.allSettled()` when every parallel outcome matters or share an `AbortController.signal` to cancel siblings.
- Keep `*Sync` filesystem, crypto, and compression calls out of Node.js HTTP request paths.
- Offload CPU-heavy loops to `node:worker_threads` so the main event loop stays responsive.
- Yield recursive deferred work with `setImmediate()` instead of recursive `process.nextTick()` loops.
- Compute async values into local variables before updating shared state across `await` suspension points.

### Streams, Backpressure, and EventEmitters

- Compose Node.js streams with `stream.promises.pipeline()` instead of manual `.pipe()` chains.
- Check `writable.write()` return values and await `'drain'` whenever writing large streams manually.
- Attach a synchronous `'error'` listener to every `EventEmitter`, socket, stream, and child process.
- Remove per-request listeners with `.off()` or `AbortSignal` on close instead of setting `setMaxListeners(0)`.
- Use `.once()` or `events.once(emitter, event, { signal })` for single-shot lifecycle events.
- Destroy aborted streams explicitly so file descriptors and network sockets release immediately.
- Bound transform and buffer sizes with explicit `highWaterMark` values on large streaming pipelines.
- Prefer async generators (`async function*`) with `stream.promises.pipeline()` for readable backpressured producers.

### Modules, ESM/CJS Interop, and Boundaries

- Use explicit `node:` prefixes (`node:fs/promises`, `node:path`, `node:crypto`) for all built-in modules.
- Separate ESM and CommonJS entrypoints cleanly in `package.json` `exports` without duplicating stateful classes.
- Keep shared state inside one canonical module when shipping dual ESM and CommonJS packages.
- Avoid circular imports across sibling modules and import concrete files instead of root barrel `index.js`.
- Keep top-level module imports free of network calls, filesystem writes, and background timers.
- Throw `Error` subclasses with `{ cause: err }` instead of throwing plain strings or raw objects.
- Keep `Intl.Segmenter` and `/u` or `/v` regex flags active when slicing or matching Unicode text.
- Omit `/g` and `/y` flags on shared `RegExp` validation constants to avoid stateful `lastIndex` drift.

### Security, Cryptography, and Filesystem Safety

- Reject `__proto__`, `constructor`, and `prototype` keys before merging or copying external objects.
- Generate session IDs, API tokens, and nonces with `crypto.randomBytes()` or `crypto.randomUUID()`, never `Math.random()`.
- Compare webhook signatures and secret digests with `crypto.timingSafeEqual()` on equal-length buffers.
- Validate user file paths with `path.resolve()`, `fs.realpath()`, and `path.relative()` containment checks.
- Allocate binary buffers with zero-filled `Buffer.alloc()` instead of `Buffer.allocUnsafe()` by default.
- Bound untrusted string length and avoid nested quantifiers in regular expressions to prevent ReDoS.
- Open or create files directly with atomic flags (`'wx'`) instead of `fs.existsSync()` pre-checks.
- Write durable config and state files to a sibling temp file, call `sync()`, and `fs.rename()`.

### HTTP, Subprocesses, and Process Lifecycle

- Pass `{ signal: AbortSignal.timeout(ms) }` on every `fetch()` call and check `response.ok` explicitly.
- Consume or cancel every `fetch()` response body so keep-alive sockets return to the pool.
- Cap incoming HTTP request body bytes and keep finite `headersTimeout` and `requestTimeout` configured.
- Spawn CLI binaries with `execFile()` or `spawn()` argument arrays and `shell: false`, never `exec()`.
- Pass explicit `timeout` or `signal` on subprocesses and stream large outputs via `spawn()`.
- Store currency in integer minor units or `BigInt`, never binary floating-point `Number` values.
- Measure elapsed durations and deadlines with `performance.now()` or `process.hrtime.bigint()`, never `Date.now()`.
- Assign `process.exitCode` and close open handles or `.unref()` background timers instead of calling `process.exit()`.

### Testing and Static Verification

- Run `npx eslint .`, `npx prettier --check .`, and `node --test <path>` in fast inner loops.
- Prefer constructor dependency injection over monkey-patching module globals in unit tests.
- Restore `mock.method()`, fake timers, and `process.env` overrides inside `t.after()` or `afterEach()`.
- Create isolated scratch files with `fs.promises.mkdtemp()` inside `os.tmpdir()` and remove them in `t.after()`.
- Assert explicit error classes and codes (`assert.rejects(fn, { code: 'ENOENT' })`) on failure paths.
- Include explicit `Z` or numeric offsets on ISO dates and test across UTC and DST boundaries.
- Verify Node.js version pins in `package.json` `engines` or `devEngines` before running test suites.
- Keep unit tests hermetic with in-memory stores and stubbed HTTP clients (`msw` or `nock`).

### Authoritative Lookup Resources

Use these permissive open-source references when checking JavaScript semantics, Node.js APIs, style, and lint rules:

- [Node.js Official API Documentation](https://nodejs.org/api/) (`MIT`): Event loop, streams, backpressure, security best practices, crypto, ESM/CJS packages, timers, and `node:test`.
- [Airbnb JavaScript Style Guide](https://github.com/airbnb/javascript) (`MIT`): Idiomatic bindings, functions, arrays, destructuring, coercion, and module conventions.
- [Google JavaScript Style Guide](https://google.github.io/styleguide/jsguide.html) (`CC-BY-3.0`): Arrow functions, `this` binding, exceptions, numbers, and JSDoc standards.
- [ESLint Core Rules Reference](https://eslint.org/docs/latest/rules/) (`MIT`): Semantic rule rationales including `require-atomic-updates`, `require-unicode-regexp`, and `no-loss-of-precision`.
- [Prettier Documentation](https://prettier.io/docs/) (`MIT`): Deterministic JavaScript formatting configuration and CLI checks.

