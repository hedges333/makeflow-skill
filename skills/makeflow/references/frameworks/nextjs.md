# Layer 2 Framework Guide: Next.js

This guide covers Next.js framework deltas for JavaScript and TypeScript projects.
Compose this guide alongside [`javascript.md`](../polyglot/javascript.md), [`typescript.md`](../polyglot/typescript.md), and [`react.md`](./react.md).
Query `workflow_query_scars` with `framework: "nextjs"` across Targets 15 through 40 for Next.js runtime, caching, routing, and security traps.

## 1. Detection Markers

Look for these dependency and configuration markers when scanning a Next.js subproject:

- `package.json` declaring `next` in `dependencies`, `devDependencies`, `peerDependencies`, or `optionalDependencies`
- Next.js configuration files matching `next.config.js`, `next.config.mjs`, `next.config.ts`, or `next.config.cjs`
- App Router (`app/` or `src/app/`) or Pages Router (`pages/` or `src/pages/`) directory conventions

## 2. Standard Commands

Run these framework-specific checks inside the Next.js subproject alongside base JavaScript, TypeScript, and React tooling:

- Route Type Generation: `npx next typegen`
- Type Check (TypeScript): `npx tsc --noEmit`
- Lint (Next.js Rules): `npx next lint` (uses `@next/eslint-plugin-next`, `eslint-plugin-next`, and `eslint-config-next`)
- Targeted Unit and Component Test: `npx vitest run <path>` or `npx jest <path>`
- End-to-End Route and Server Action Test: `npx playwright test <path>`
- Production Build Verification: `npx next build`

Enable `eslint-config-next` (`next/core-web-vitals` and `next/typescript`) to catch static Next.js bugs early.
It flags raw `<a>` links, synchronous `<script>` tags, async Client Components, and invalid `next/document` imports.

## 3. Smoke Test Template

If a Next.js App Router subproject lacks tests, create a Playwright route smoke test at `e2e/home.spec.ts`:

```ts
import { expect, test } from '@playwright/test';

test('home route renders main landmark without console faults', async ({ page }) => {
  const pageErrors: string[] = [];
  page.on('pageerror', (err) => pageErrors.push(err.message));

  const response = await page.goto('/');
  expect(response?.status()).toBe(200);
  await expect(page.getByRole('main')).toBeVisible();
  expect(pageErrors).toEqual([]);
});
```

## 4. Test Isolation and Mocking Seams

Split Next.js verification across fast hermetic unit tests and real App Router end-to-end tests:

1. Test pure Data Access Layer functions, validators, and synchronous Client Components in Vitest or Jest with zero live databases.
2. Build per-test factory mocks for `next/navigation` and `next/headers` returning fresh `URLSearchParams` and cookie maps. Reset every mock in `afterEach`.
3. Stub outbound HTTP calls with `msw` (`setupServer`). Point database tests strictly to isolated `*_test` schemas or ephemeral containers.
4. Test async Server Components, Server Actions, Route Handlers, and `middleware.ts` end-to-end with Playwright against a local build.

## 5. Idiomatic Directory and Architecture Patterns

- **App Router Segments (`app/` or `src/app/`)**: Keep `page.tsx`, `layout.tsx`, `loading.tsx`, `error.tsx`, and `not-found.tsx` thin for composition and route boundaries.
- **Data Access Layer (`lib/dal/` or `src/data/`)**: Mark server modules with `import 'server-only'`. Verify sessions here and return minimal plain JSON DTOs.
- **Route Handlers (`app/api/<resource>/route.ts`)**: Reserve HTTP Route Handlers for external clients and webhooks. Call DAL functions directly from Server Components instead.
- **Interactive Client Leaves (`components/`)**: Push `'use client'` to small interactive leaves. Pass Server Components through `children` or named JSX props.
- **Structural Anti-Patterns to Flag at Target 15**: Flag `'use client'` on root layouts and Server Components fetching own `/api/*` routes. Flag middleware-only auth, mixed `next/router` imports, and mixed server/client barrels.

## Idiomatic Design Defaults

Apply these Next.js defaults alongside `eslint-config-next`, `next typegen`, `tsc --noEmit`, Vitest, and Playwright.
Query `workflow_query_scars` with `framework: "nextjs"` for detailed runtime traps and Socratic probes.

### Server and Client Component Boundaries

- Keep Server Components as the default and place `'use client'` only on interactive leaf components.
- Pass Server Components into Client Components via `children` or named JSX props instead of direct imports.
- Serialize server records into plain JSON DTO objects before passing props across a `'use client'` boundary.
- Add `import 'server-only'` at the top of every module accessing secrets, environment credentials, or databases.
- Add `import 'client-only'` to browser-only utility modules that require `window`, `document`, or DOM APIs.
- Avoid barrel `index.ts` re-exports that mix server-only modules and `'use client'` components in one file.
- Use `React.cache()` to deduplicate identical server queries within one request instead of module globals.
- Keep initial Server Component and Client Component HTML output byte-identical across SSR and hydration.

### App Router, Pages Router, and Navigation

- Use `next/navigation` exclusively inside `app/` and reserve `next/router` strictly for legacy `pages/` modules.
- Call `redirect()`, `permanentRedirect()`, and `notFound()` outside `try/catch` blocks, or rethrow via `unstable_rethrow()`.
- Await `params`, `searchParams`, `cookies()`, `headers()`, and `draftMode()` as Promises in Next.js 15 and newer.
- Wrap every Client Component calling `useSearchParams()` inside a narrow `<Suspense>` boundary for static prerendering.
- Mark every `error.tsx` and `global-error.tsx` file with `'use client'` and render `<html>` and `<body>` in `global-error.tsx`.
- Keep persistent chrome in `layout.tsx` and use `template.tsx` when child navigations require fresh state mounts.
- Provide a `default.tsx` fallback for every parallel route `@slot` folder to prevent 404 responses on hard refresh.
- Separate `page.tsx` UI routes and `route.ts` HTTP handlers into distinct `app/` directories.

### Caching, Revalidation, and Static Rendering

- Declare explicit caching on Next.js 15+ `fetch()` calls using `force-cache` or `next: { revalidate, tags }`.
- Call `revalidateTag()` or `revalidatePath()` explicitly inside Server Actions and Route Handlers after every committed mutation.
- Mark live uncacheable queries with `cache: 'no-store'` or `export const dynamic = 'force-dynamic'`.
- Invoke `revalidatePath()` and `revalidateTag()` only in mutations, never during Server Component render execution.
- Keep root `app/layout.tsx` free of `cookies()` and `headers()` reads so public routes prerender statically.
- Scope shared server caches (`unstable_cache`) with explicit tenant or user IDs in both arguments and key parts.
- Fetch independent Server Component datasets concurrently with `Promise.all` and stream slow panels via `<Suspense>`.
- Serialize Pages Router `getStaticProps` returns as JSON primitives and pair `getStaticPaths` with `fallback: 'blocking'`.

### Security, Data Access Layer, and Server Actions

- Enforce authentication and authorization inside a dedicated Data Access Layer instead of relying solely on `middleware.ts`.
- Treat every `'use server'` Server Action as a public `POST` endpoint requiring session, ownership, and schema validation.
- Project minimal public DTO fields in the Data Access Layer so private columns never serialize into RSC payloads.
- Keep all private API keys and secrets unprefixed on the server and never use `NEXT_PUBLIC_` for credentials.
- Read runtime-varying public config on the server inside dynamic components instead of relying on build-inlined `NEXT_PUBLIC_*` values.
- Restrict `images.remotePatterns` to explicit trusted hostnames, `https` protocol, and narrow path prefixes.
- Call shared Data Access Layer functions directly from Server Components instead of fetching own `/api/*` routes over HTTP.
- Store cross-request sessions and rate limits in Redis or a database rather than module-level variables.

### Middleware, Edge Runtime, and Request Lifecycle

- Keep `middleware.ts` restricted to Web Standard APIs (`fetch`, `crypto.subtle`, `URL`) without Node.js built-ins or TCP drivers.
- Export a static `config.matcher` in `middleware.ts` excluding `_next/static`, `_next/image`, and public static assets.
- Use `middleware.ts` only for optimistic redirects, rewrites, localization, and lightweight token format checks.
- Forward downstream request headers to Server Components via `NextResponse.next({ request: { headers } })` on cloned `Headers`.
- Set browser security headers such as CSP and HSTS explicitly on the outgoing `NextResponse` headers object.
- Await critical side effects before returning a Route Handler response or completing a Server Action.
- Schedule non-blocking post-response logging or telemetry via `after()` from `next/server` in Next.js 15 and newer.
- Opt Route Handlers that need native Node.js libraries explicitly into `export const runtime = 'nodejs'`.

### Assets, Bundling, and Core Web Vitals

- Declare native Node addons and dynamic-require server SDKs in `serverExternalPackages` inside `next.config.*`.
- Configure `experimental.optimizePackageImports` for large icon and UI component libraries to speed builds and shrink bundles.
- Use `next/image` with explicit `width` and `height`, or pair `fill` with a `relative` container and `sizes`.
- Mark only the primary above-the-fold LCP hero image with `priority` instead of every card image.
- Load third-party scripts through `next/script` with `afterInteractive` or `lazyOnload` and a unique `id`.
- Reserve `next/script` `beforeInteractive` strictly for critical scripts inside the root layout or document.
- Load Google and local fonts with `next/font` so font metrics self-host with zero layout shift.
- Generate route metadata with static `metadata` exports or async `generateMetadata` functions rather than manual `<head>` tags.

### Standalone Builds and Deployment

- Configure `output: 'standalone'` in `next.config.*` for minimal self-hosted Node.js container deployments.
- Copy `.next/static` and `public/` alongside `.next/standalone` inside production Docker runner stages.
- Verify `npx next build` and `/_next/static` asset delivery in CI before shipping container images.
- Keep `next.config.*` deterministic without querying unreachable external production databases during image builds.
- Pin `images.unoptimized: true` when deploying static exports (`output: 'export'`) without an image optimizer server.
- Run database migrations as an explicit deployment step outside Next.js Server Component render paths.
- Expose a lightweight uncached `/api/health` Route Handler for container readiness probes without leaking secrets.
- Configure explicit `Cache-Control` headers on public Route Handlers and static asset overrides in `next.config.*`.

### Testing App Router and Server Boundaries

- Test pure Data Access Layer modules, DTO mappers, and Zod schemas directly in Vitest or Jest.
- Test synchronous Client Components with React Testing Library and accessible role queries in Vitest or Jest.
- Cover async Server Components, streaming routes, Middleware, and Server Actions end-to-end with Playwright.
- Return fresh `URLSearchParams`, router spy objects, and cookie maps from per-test `next/navigation` mock factories.
- Clear and reset `next/navigation` and `next/headers` mocks inside `afterEach` so test state never bleeds.
- Run `next typegen` and `tsc --noEmit` in CI to catch route parameter and async signature mismatches statically.
- Run `next lint` with `eslint-config-next` to catch link, script, font, and async Client Component traps early.
- Keep all test suites hermetic against in-memory stores, `msw` handlers, or isolated `*_test` databases.

### Authoritative Lookup Resources

Use these verified open-source and official references when checking Next.js runtime semantics, App Router APIs, caching, security, and testing rules:

- [Next.js Core Repository](https://github.com/vercel/next.js) (`MIT`): Framework source, `packages/next`, release notes, and upgrade codemods.
- [Next.js App Router Documentation Source](https://github.com/vercel/next.js/tree/canary/docs/01-app) (`MIT`): App Router composition, caching, Server Actions, Middleware, and Next.js 15 async APIs.
- [Next.js Pages Router Documentation Source](https://github.com/vercel/next.js/tree/canary/docs/02-pages) (`MIT`): Pages Router data fetching, ISR, `next/router`, and migration guides.
- [Next.js ESLint Plugin (`@next/eslint-plugin-next`)](https://github.com/vercel/next.js/tree/canary/packages/eslint-plugin-next) (`MIT`): Static rules for links, images, scripts, fonts, and async Client Components.
- [Next.js Standalone Docker Example](https://github.com/vercel/next.js/tree/canary/examples/with-docker) (`MIT`): Multi-stage container build copying `.next/standalone`, `.next/static`, and `public/`.
- [Next.js Vitest Example](https://github.com/vercel/next.js/tree/canary/examples/with-vitest) (`MIT`): Official Vitest configuration for App Router and Client Component unit tests.
- [Next.js Playwright Example](https://github.com/vercel/next.js/tree/canary/examples/with-playwright) (`MIT`): Official end-to-end Playwright test setup for Next.js routes and navigation.
- [Playwright Repository](https://github.com/microsoft/playwright) (`Apache-2.0`): Cross-browser end-to-end testing engine for async Server Components and Server Actions.
- [Official Next.js Documentation Portal (`nextjs.org/docs`)](https://nextjs.org/docs) (`MIT` source in `vercel/next.js`, hosted reference portal): Rendered guides, API references, and error message index.
