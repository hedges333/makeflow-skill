# Polyglot Stack Guide: TypeScript

This guide covers detection markers, test and lint commands, smoke test templates, and isolation rules for TypeScript.

## 1. Detection Markers

Look for these files when scanning a TypeScript subproject:

- `tsconfig.json`, `tsconfig.build.json`, `package.json`, `pnpm-lock.yaml`, `yarn.lock`, `package-lock.json`, `*.ts`, `*.tsx`

## 2. Standard Commands

Run these commands inside the subproject directory:

- Type Check: `npx tsc --noEmit --strict` (strict compiler checks)
- Targeted Test: `npm test`, `npx vitest run <path>`, or `npx jest <path>`
- Parallel Test: `npx vitest run --maxWorkers=<N>` or `npx jest --maxWorkers=<N>`
- Format: `npx prettier --check .` (write mode: `npx prettier --write .`)
- Lint: `npx eslint .` (configure `typescript-eslint` with `strictTypeChecked`)

## 3. Smoke Test Template

If no test directory exists, create `tests/smoke.test.ts`:

```typescript
import { describe, expect, it } from 'vitest';

describe('Smoke Test Harness', () => {
  it('runs cleanly', () => {
    expect(true).toBe(true);
  });
});
```

## 4. Test Database and Network Isolation

Follow three isolation rules in TypeScript tests:

1. Make sure that `NODE_ENV=test` is set in every test command.
2. Use in-memory SQLite (`better-sqlite3` with `:memory:`) or local Docker test containers.
3. Stub external HTTP requests with `msw` (Mock Service Worker) or `nock`.

## Idiomatic Directory and Module Structure

- **Library and Domain Layer**: Place pure domain modules in `src/lib/` or `src/domain/`. Export the public package surface through `src/index.ts`.
- **Executable Entrypoints and Controllers**: Place thin CLI scripts or server bootstrap files in `src/cli/` or `bin/` importing one-way from `src/lib/`.
- **Test Suite Placement and Naming**: Place Vitest or Jest suites in `tests/*.test.ts` or `*.spec.ts`. Exclude test files from `tsconfig.build.json`.
- **Structural Anti-Patterns to Flag at Target 15**: Flag circular barrel `index.ts` imports, business logic in CLI entrypoints, or unguarded import side effects.

## Code Documentation Standards and Tree Assembly

- **Project Convention Detection**: Inspect `typedoc.json`, `tsdoc.json`, and `package.json` doc scripts at Target 15 (`SCAR-PROC-0159`).
- **Idiomatic Doc Comment Standard**: Write `TSDoc` blocks (`/** @param @returns @throws @example */`) on exported functions, classes, and interfaces.
- **Documentation Tree Assembly Command**: Run `npx typedoc --treatWarningsAsErrors` to build API docs and catch broken symbol links.
- **Documentation Anti-Patterns to Flag at Target 40**: Flag `@param` tags duplicating TypeScript types in `TSDoc`, stale parameter names, or undocumented exports.

## Testable Script Pattern (BaseScript)

Implement the `SCAR-ARCH-0005` Template Method lifecycle from [`14_design_patterns_and_architecture.md`](../14_design_patterns_and_architecture.md) in a reusable TypeScript `BaseScript` class.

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

## Idiomatic Design Defaults

Apply these TypeScript defaults alongside `npx tsc --noEmit --strict` and `typescript-eslint` (`strictTypeChecked`).
TypeScript automatically inherits [`javascript.md`](./javascript.md) and `javascript` scars for Node.js runtime and standard library rules.
Query `workflow_query_scars` with `language: "typescript"` for conditional type-system, compiler, module, and declaration traps.

### Compiler Strictness and TSConfig

- Enable `strict: true` in every `tsconfig.json` and avoid disabling individual strict sub-flags.
- Enable `noUncheckedIndexedAccess: true` so dynamic array and `Record` lookups include `undefined`.
- Enable `exactOptionalPropertyTypes: true` to separate omitted optional keys from explicit `undefined` values.
- Enable `verbatimModuleSyntax: true` so value imports and type imports stay explicit across bundlers.
- Enable `isolatedModules: true` to keep every file compatible with single-file transpilers like `esbuild` and `swc`.
- Enable `noImplicitOverride: true` so subclass methods require explicit `override` annotations against base classes.
- Enable `noEmitOnError: true` in build configs so `tsc` never writes broken JavaScript artifacts.
- Enable `erasableSyntaxOnly: true` when executing `.ts` files under Node.js native type stripping.

### Types, Unknown, and Narrowing

- Type external JSON, HTTP, and environment inputs as `unknown` and parse them with a runtime schema.
- Avoid `as T`, `as unknown as T`, and non-null `!` assertions at data boundaries.
- Prefer explicit variable annotations (`: Type`) or `satisfies` over type assertions on object literals.
- Avoid `any`, `{}`, `Object`, and `Function` in signatures. Prefer `unknown` or `Record<string, unknown>`.
- Verify every required field and nested type inside user-defined type predicates (`value is Target`).
- Narrow caught `unknown` values with `err instanceof Error` instead of asserting `err as Error`.
- Capture narrowed `let` variables or mutable object fields into local `const` bindings before closures.
- Project explicit boundary DTO fields instead of passing wider variables past freshness checks.

### Unions, Enums, and Domain Modeling

- Model closed domain states with discriminated unions and terminate `switch` blocks with a `never` helper.
- Prefer `as const` objects with derived literal unions over TypeScript numeric `enum` declarations.
- Avoid `const enum` because cross-file inlining breaks `isolatedModules`, bundlers, and published `.d.ts` files.
- Define branded types using unique symbol tags for distinct primitive IDs like `UserId` and `TenantId`.
- Prefer `interface` for extensible object contracts and `type` for unions, tuples, and closed records.
- Use `as const satisfies Schema` on static lookup tables to keep literal keys and validate values.
- Accept `readonly T[]` on non-mutating array parameters to prevent covariant subtype array corruption.
- Declare interface callbacks with function-property syntax (`fn: (x: T) => void`) instead of method shorthand.

### Generics, Variance, and Utility Types

- Constrain generic type parameters with `extends` to express required capabilities clearly.
- Avoid introducing a generic type parameter that appears only once in a function signature.
- Wrap conditional types as `[T] extends [U]` when you want to disable union distribution.
- Add `in` and `out` variance annotations when documenting variance on complex generic container types.
- Prefer built-in `Pick`, `Omit`, `Partial`, `Required`, `Readonly`, and `ReturnType` over manual type copies.
- Order function overload signatures from most specific to most general, or prefer union parameters.
- Avoid `() => void` for hooks that run `async` callbacks. Use `() => Promise<void> | void`.
- Annotate explicit parameter and return types on exported functions to stabilize public contracts.

### Classes and Runtime Boundaries

- Use ECMAScript `#private` fields instead of TypeScript `private` whenever values need runtime confidentiality.
- Implement explicit `toJSON()` methods on classes that hold tokens or internal handles.
- Mark type-only subclass field refinements with `declare` under `useDefineForClassFields: true`.
- Prefer object composition and narrow interfaces over deep TypeScript class inheritance hierarchies.
- Replace internal TypeScript `namespace` blocks with standard ES module files and named exports.
- Avoid constructor parameter properties when targeting `erasableSyntaxOnly` or native type stripping.
- Keep `Object.keys()` typed as `string[]` and narrow keys against an explicit allowlist or `Set`.
- Treat `readonly` as shallow at compile time and clone or freeze nested shared objects when needed.

### Modules, Resolution, and Bundling

- Match `module` and `moduleResolution` to the runtime: `nodenext` for Node.js, `bundler` for Vite or esbuild.
- Mark every type-only import and re-export explicitly with `import type` and `export type`.
- Write `.js`, `.mjs`, or `.cjs` extensions on relative imports under `moduleResolution: "nodenext"`.
- Use `package.json` `#subpath` `imports` or relative paths instead of expecting `tsc` to rewrite `paths`.
- Avoid circular barrel `index.ts` re-exports that create runtime initialization cycles.
- Keep every `.d.ts` file in module mode by including `export` or `export {}`.
- Avoid `declare global` augmentations inside reusable libraries to prevent consumer type collisions.
- Pin `@types/*` packages to match runtime package major versions and avoid catch-all `declare module '*'`.

### Declarations and Package Publishing

- Place `"types"` as the first condition key inside every `package.json` `exports` branch.
- Emit separate `.d.mts` and `.d.cts` declaration pairs when publishing dual ESM and CommonJS packages.
- Enable `declaration: true` and `declarationMap: true` for published libraries and monorepo packages.
- Consider `isolatedDeclarations: true` in multi-package monorepos for parallel `.d.ts` emission.
- Verify emitted `.d.ts` files in CI with `skipLibCheck: false` or package type checks.
- Keep public exported signatures free of unexported internal helper types to prevent `TS4023` errors.
- Run `npx typedoc --treatWarningsAsErrors` to validate exported TSDoc comments and symbol links.
- Omit redundant TypeScript types from TSDoc `@param` and `@returns` tags.

### Testing and Static Verification

- Run `npx tsc --noEmit --strict` before executing Vitest or Jest suites in fast inner loops.
- Enable `typescript-eslint` `strictTypeChecked` plus `switch-exhaustiveness-check` and `method-signature-style`.
- Exclude test files from `tsconfig.build.json` so test types never leak into published builds.
- Build typed test doubles using `satisfies` or narrow `Pick` interfaces instead of `as unknown as T`.
- Add compile-time type assertions (`expectTypeOf`) for complex generic utilities and conditional types.
- Test runtime schema parsers against malformed external payloads to prove boundary rejection.
- Execute built `nodenext` JavaScript artifacts directly in Node.js to catch missing extensions or aliases.
- Run `npx prettier --check .` and `npx eslint .` alongside targeted `npx vitest run <path>`.

### Authoritative Lookup Resources

Use these permissive open-source references when checking TypeScript type-system rules, compiler flags, style, and lint rules:

- [Official TypeScript Handbook](https://www.typescriptlang.org/docs/handbook/intro.html) (`MIT` / `Apache-2.0`): Everyday types, narrowing, generics, conditional types, modules, enums, and declaration files.
- [TypeScript TSConfig Reference](https://www.typescriptlang.org/tsconfig/) (`MIT` / `Apache-2.0`): Strict compiler flags, module resolution modes, emit options, and declaration settings.
- [TypeScript Deep Dive](https://basarat.gitbook.io/typescript/) (`MIT`): Structural typing, object literal freshness, nominal branding patterns, and type compatibility.
- [Google TypeScript Style Guide](https://google.github.io/styleguide/tsguide.html) (`CC-BY-3.0`): Type assertions, `unknown` over `any`, disallowed `const enum` and `namespace`, and module conventions.
- [typescript-eslint Rules Reference](https://typescript-eslint.io/rules/) (`MIT` / `BSD-2-Clause`): Type-checked rule rationales including `method-signature-style`, `switch-exhaustiveness-check`, and `no-unsafe-type-assertion`.
