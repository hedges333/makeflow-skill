# Layer 2 Framework Guide: Node.js

This guide covers Node.js runtime and server framework deltas for JavaScript and TypeScript projects.
Compose this guide alongside [`javascript.md`](../polyglot/javascript.md) and [`typescript.md`](../polyglot/typescript.md).
Query `workflow_query_scars` with `framework: "nodejs"` across Targets 15 through 40 for Node.js runtime, server, stream, and lifecycle traps.

## 1. Detection Markers

Look for these dependency and version markers when scanning a Node.js subproject:

- `package.json` declaring `engines.node` or runtime dependencies (`express`, `fastify`, `koa`, `hono`, `@nestjs/core`, `@types/node`)
- Runtime version pins in `.nvmrc`
- Server entrypoints or `package.json` `"type": "module"` and `"exports"` fields targeting Node.js

## 2. Standard Commands

Run these Node.js checks inside the subproject alongside base JavaScript and TypeScript tooling:

- Targeted Test (Built-in Runner): `node --test <path>`
- Targeted Test (Vitest): `npx vitest run <path>`
- Lint (Node.js Rules): `npx eslint .` with `eslint-plugin-n` enabled
- Type Check (TypeScript): `npx tsc --noEmit`
- Dependency Audit: `npm audit --omit=dev`
- Development Watch Mode: `node --watch <entry>`

Enable `eslint-plugin-n` to catch unsupported Node.js APIs, missing imports, deprecated globals, and invalid `package.json` version ranges statically.

## 3. Smoke Test Template

If a Node.js HTTP service subproject lacks tests, create a hermetic smoke test at `tests/health.test.mjs`:

```javascript
import assert from 'node:assert/strict';
import http from 'node:http';
import test from 'node:test';

test('health endpoint returns 200 on an ephemeral loopback port', async (t) => {
  const server = http.createServer((req, res) => {
    res.writeHead(200, { 'content-type': 'application/json' });
    res.end(JSON.stringify({ status: 'ok' }));
  });
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
  t.after(() => new Promise((resolve) => server.close(resolve)));

  const { port } = server.address();
  const res = await fetch(`http://127.0.0.1:${port}/health`);
  assert.equal(res.status, 200);
  assert.deepEqual(await res.json(), { status: 'ok' });
});
```

## 4. Test Isolation and Mocking Seams

Keep Node.js service tests fast, parallel-safe, and free of live external dependencies:

1. Export server or app factory functions (`createApp(deps)`) separately from `server.listen()` entrypoints so tests import apps cleanly.
2. Bind HTTP integration test servers to ephemeral `127.0.0.1:0`, read `server.address().port`, and close them inside `t.after()` or `afterAll()`.
3. Stub outbound HTTP calls with `undici.MockAgent` or `msw`, saving and restoring the global dispatcher in teardown.
4. Set `NODE_ENV=test`, reset `node:test` `mock.timers` after each test, and isolate database tests against `*_test` schemas or in-memory stores.

## 5. Idiomatic Directory and Architecture Patterns

- **Server Bootstrap Entrypoint (`src/server.ts` or `src/bin/www.js`)**: Parse config, construct the app factory, bind the configured host and port, and register `SIGTERM` and `SIGINT` handlers.
- **HTTP Transport Layer (`src/routes/`, `src/middleware/`)**: Validate payloads, map domain errors to HTTP status codes, and delegate work to services.
- **Domain Services (`src/services/`)**: Keep business rules framework-agnostic without importing Express `req`/`res` or Fastify `reply` objects.
- **Repositories and Clients (`src/repositories/`, `src/clients/`)**: Encapsulate database pools and shared `undici.Agent` HTTP clients with explicit shutdown `close()` hooks.
- **Structural Anti-Patterns to Flag at Target 15**: Flag top-level `app.listen()` side effects, `fs.*Sync` inside request handlers, blanket `trust proxy: true`, in-memory session stores, and missing `SIGTERM` draining.

## Idiomatic Design Defaults

Apply these Node.js defaults alongside `eslint-plugin-n`, `tsc --noEmit`, `node --test`, and `vitest`.
Query `workflow_query_scars` with `framework: "nodejs"` for detailed runtime traps and Socratic probes.

### Module Resolution, ESM, and Package Exports

- Keep ESM and CommonJS module boundaries explicit via `"type"` in `package.json` and `.mjs` or `.cjs` extensions.
- Write explicit `.js`, `.mjs`, or `.cjs` file extensions and full index names on every relative ESM import.
- Use `import.meta.dirname` and `import.meta.filename` (or `fileURLToPath(import.meta.url)`) instead of `__dirname` in ES modules.
- Use `createRequire(import.meta.url)` when an ES module must load a legacy CommonJS module or native addon.
- Keep ESM packages consumed through Node.js 22+ `require(esm)` free of top-level `await` statements.
- Order `package.json` conditional `exports` keys with `"types"` first, `"import"` or `"require"` next, and `"default"` last.
- Declare explicit `engines.node` and `.nvmrc` pins matching an active Long Term Support release line.
- Run compiled ESM entrypoints directly with `node` in CI to verify native module resolution.

### Event Loop, Libuv Threadpool, and Worker Threads

- Never block the event loop with synchronous `fs.*Sync` calls or heavy CPU loops on request paths.
- Tune `UV_THREADPOOL_SIZE` before startup when concurrent `fs`, `zlib`, `crypto.scrypt`, and `dns.lookup` workloads contend.
- Reuse a bounded `node:worker_threads` pool sized to CPU cores instead of spawning a new `Worker` per request.
- Bind custom callback queues and legacy pool callbacks with `AsyncResource.bind()` or `AsyncLocalStorage.snapshot()`.
- Scope `AsyncLocalStorage` lifecycles with `als.run()` instead of `als.enterWith()` to prevent cross-request context bleed.
- Configure `NODE_OPTIONS=--max-old-space-size` to roughly 70 to 75 percent of container memory limits for off-heap headroom.
- Copy small retained `Buffer.subarray()` views with `Buffer.from()` so caches never pin shared 8 KB memory slabs.
- Monitor event loop lag with `perf_hooks.monitorEventLoopDelay()` in latency-sensitive Node.js services.

### Streams, Backpressure, and Buffering

- Compose readable, transform, and writable streams with `stream.pipeline()` or `stream.promises.pipeline()` instead of unchecked `.pipe()`.
- Honor stream backpressure by checking `writable.write()` return values and awaiting `'drain'` on manual writes.
- Decode chunked UTF-8 streams with `StringDecoder` or `stream.setEncoding('utf8')` instead of calling `chunk.toString()` per chunk.
- Attach all `'data'` and `'error'` listeners synchronously before resuming a `Readable` stream into flowing mode.
- Tee a shared `Readable` stream through `PassThrough` branches when multiple consumers must read one stream.
- Lower `highWaterMark` explicitly on `objectMode: true` streams carrying large parsed records to bound heap pressure.
- Pass an `AbortSignal` to `stream.promises.pipeline()` so client disconnects destroy upstream file and network streams immediately.
- Stream large uploads and downloads directly to storage instead of buffering entire payloads into heap arrays.

### HTTP Servers, Express, Fastify, and Koa Lifecycle

- Set `server.keepAliveTimeout` slightly above the upstream load balancer idle timeout and keep `server.headersTimeout` strictly higher.
- Wrap Express 4 `async` route handlers to forward rejected promises to `next(err)`, or upgrade to Express 5.
- Bound proxy hops explicitly via Express `trust proxy`, Fastify `trustProxy`, or Koa `app.maxIpsCount` instead of unbounded trust.
- Keep all four parameters `(err, req, res, _next)` on Express exception middleware and mount it after all routes.
- Return immediately whenever sending an early response (`return res.status(401).json(...)`) to prevent `ERR_HTTP_HEADERS_SENT`.
- Return payloads directly or `return reply.send(...)` consistently inside `async` Fastify route handlers.
- Always `await next()` inside Koa middleware so downstream async routes finish inside the onion boundary.
- Store production sessions and rate limits in Redis or a shared database rather than process memory.

### Outbound HTTP, Undici, TLS, and DNS

- Share one bounded `undici.Agent` or `http.Agent` pool per service lifecycle and close it during shutdown.
- Configure explicit `connectTimeout`, `headersTimeout`, and `bodyTimeout` on outbound `undici` clients and `fetch()` calls.
- Always consume or cancel outbound response bodies so keep-alive sockets return cleanly to the pool.
- Reuse HTTP keep-alive pools and add TTL-bounded DNS caching when high outbound concurrency hits `dns.lookup()`.
- Keep TLS certificate verification enabled and inject private CA bundles through `NODE_EXTRA_CA_CERTS` or explicit `ca` options.
- Never set `NODE_TLS_REJECT_UNAUTHORIZED=0` or `rejectUnauthorized: false` in application code or deployment manifests.
- Validate outbound webhook and redirect URLs against SSRF allowlists before opening sockets.
- Pass `AbortSignal.timeout(ms)` into outbound requests so hung peers cannot hold worker slots indefinitely.

### Process Lifecycle, Signals, Cluster, and Containers

- Register `SIGTERM` and `SIGINT` graceful shutdown handlers that stop new traffic and drain active requests.
- Call `server.close()`, invoke `server.closeIdleConnections()`, close database pools, and bound shutdown with an `.unref()` timer.
- Run containerized Node.js under `tini` or `--init` and invoke `node` directly instead of `npm start` as PID 1.
- Bind server listen hosts from environment config (`0.0.0.0` in containers, `127.0.0.1` in local tests).
- Log `uncaughtException` faults synchronously, stop accepting requests, and exit non-zero for clean supervisor restarts.
- Cap `node:cluster` worker counts to CPU quotas, add restart backoff on `'exit'`, and externalize shared state.
- Set `NODE_ENV=production` explicitly in production container stages and validate required environment variables once at startup.
- Attach `'error'` listeners synchronously to every `EventEmitter`, socket, stream, and spawned child process.

### Security, Permissions, and Supply Chain Hygiene

- Disable `X-Powered-By` and apply `helmet` (or `@fastify/helmet`) security headers on every HTTP service.
- Restrict credentialed CORS responses to an explicit static origin allowlist instead of reflecting arbitrary request origins.
- Serve static files only from a dedicated `public/` directory with `dotfiles: 'deny'` and directory listings disabled.
- Serve user-uploaded assets from isolated storage with `Content-Disposition: attachment` and `X-Content-Type-Options: nosniff`.
- Never treat `node:vm` contexts as a security sandbox for untrusted user code or templates.
- Scope `--experimental-permission` (Node 20) or `--permission` (Node 22.13+) filesystem flags narrowly without wildcards or child-process bypasses.
- Pin exact lockfile dependencies with `npm ci --ignore-scripts` in CI and run `npm audit --omit=dev`.
- Validate incoming JSON, query, and header schemas at the HTTP boundary with strict body byte limits.

### Observability, AsyncLocalStorage, and Testing

- Replace high-volume `console.log()` calls with a structured JSON logger such as `pino` with secret redaction.
- Propagate request correlation IDs across async handlers and structured logs via `AsyncLocalStorage`.
- Expose separate `/healthz` liveness and `/readyz` readiness probes that flip unavailable during graceful shutdown.
- Export app factory functions without auto-listening so unit and integration tests control server lifecycles cleanly.
- Bind HTTP test servers to ephemeral port `0` (`server.listen(0, '127.0.0.1')`) and close them in `t.after()`.
- Save `getGlobalDispatcher()`, install `undici.MockAgent` per test, and restore the original dispatcher in teardown.
- Reset `node:test` `mock.timers` and `process.env` overrides inside `t.after()` or `afterEach()`.
- Run `eslint` with `eslint-plugin-n`, `tsc --noEmit`, and targeted `node --test` or `vitest` in inner loops.

### Authoritative Lookup Resources

Use these verified open-source and external references when checking Node.js runtime semantics, HTTP frameworks, linting, and testing rules:

- [Node.js Core Repository and API Docs Source](https://github.com/nodejs/node) (`MIT`): Official Node.js runtime source, `doc/api/` Markdown docs, ESM, streams, worker threads, and permissions.
- [Node.js Official API Documentation](https://nodejs.org/api/) (`MIT`): Rendered reference for `node:http`, `node:stream`, `node:worker_threads`, `node:async_hooks`, `node:test`, and CLI flags.
- [Node.js Undici HTTP Client](https://github.com/nodejs/undici) (`MIT`): Official `fetch()` engine, connection `Agent` pooling, timeouts, and `MockAgent` test doubles.
- [Express Repository](https://github.com/expressjs/express) (`MIT`): Routing, error middleware arity, `trust proxy`, `express.static`, and Express 5 async handling.
- [Fastify Repository](https://github.com/fastify/fastify) (`MIT`): Async route handler lifecycle, `reply.send()` rules, schema validation, and `listen()` host defaults.
- [Koa Repository](https://github.com/koajs/koa) (`MIT`): Onion middleware `await next()` composition, context lifecycle, and error handling.
- [ESLint Plugin for Node (`eslint-plugin-n`)](https://github.com/eslint-community/eslint-plugin-n) (`MIT`): Static lint rules for Node.js module imports, supported engine APIs, and `node:` prefixes.
- [Vitest Testing Framework](https://github.com/vitest-dev/vitest) (`MIT`): Fast TypeScript and ESM test runner with isolated worker pools and fake timers.
- [Helmet Security Headers Middleware](https://github.com/helmetjs/helmet) (`MIT`): Express and Node.js HTTP response hardening for CSP, HSTS, and `X-Content-Type-Options`.
- [Pino Structured JSON Logger](https://github.com/pinojs/pino) (`MIT`): Low-overhead asynchronous JSON logging with redaction and child request loggers.
- [Node.js Best Practices (`goldbergyoni/nodebestpractices`)](https://github.com/goldbergyoni/nodebestpractices) (`CC-BY-SA-4.0`, external lookup reference only): Community checklist for Node.js architecture, testing, security, and production readiness. Excluded from bundled Tier 1 scars.
