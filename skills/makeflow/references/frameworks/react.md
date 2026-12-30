# Layer 2 Framework Guide: React

This guide covers React framework deltas for JavaScript and TypeScript projects.
Compose this guide alongside [`javascript.md`](../polyglot/javascript.md) and [`typescript.md`](../polyglot/typescript.md).
Query `workflow_query_scars` with `framework: "react"` across Targets 15 through 40 for React runtime traps.

## 1. Detection Markers

Look for these dependency and source markers when scanning a React subproject:

- `package.json` declaring `react` or `react-dom` in `dependencies`, `devDependencies`, or `peerDependencies`
- Component files using `.jsx` or `.tsx` extensions alongside a Vite, Next.js, Parcel, Webpack, or Rsbuild configuration

## 2. Standard Commands

Run these framework-specific checks inside the React subproject alongside base JavaScript or TypeScript tooling:

- Type Check (TypeScript): `npx tsc --noEmit --strict`
- Lint (React Rules): `npx eslint .` with `eslint-plugin-react-hooks`, `eslint-plugin-react`, and `eslint-plugin-jsx-a11y`
- Targeted Component Test: `npx vitest run <path>` or `npx jest <path>` with `@testing-library/react` and `@testing-library/user-event`
- Production Build Verification: `npm run build` (for example `npx vite build`)

Enable `eslint-plugin-react-hooks` (`rules-of-hooks` and `exhaustive-deps`) and `eslint-plugin-jsx-a11y` so syntax and hook-order bugs fail fast statically with zero prompt token cost.

## 3. Smoke Test Template

If a React subproject lacks component tests, create `src/App.test.tsx` (or `src/App.test.jsx`):

```tsx
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';
import { App } from './App';

describe('App smoke test', () => {
  it('renders the main heading and handles user interaction', async () => {
    const user = userEvent.setup();
    render(<App />);

    expect(screen.getByRole('main')).toBeInTheDocument();
    const button = screen.queryByRole('button');
    if (button) {
      await user.click(button);
    }
  });
});
```

## 4. Test Isolation and Mocking Seams

Keep React component tests fast, deterministic, and decoupled from internal component structure:

1. Use `@testing-library/react` with `jsdom` or `happy-dom` and clean up rendered trees automatically in `afterEach`.
2. Stub HTTP calls at the network boundary with `msw` (`setupServer`) and call `server.resetHandlers()` after every test.
3. Wrap components under test in a dedicated `renderWithProviders()` helper that builds fresh Context, Router, and query cache instances per test.
4. Keep unit tests hermetic with fake clocks scoped via `userEvent.setup({ advanceTimers })` and restored via `useRealTimers()` in `afterEach`.

## 5. Idiomatic Directory and Architecture Patterns

- **Feature Modules (`src/features/<domain>/`)**: Co-locate components, domain hooks, API adapters, and `*.test.tsx` suites inside each feature folder.
- **Shared Primitives (`src/components/`)**: Keep reusable UI primitives pure, stateless where possible, and decoupled from feature stores or routers.
- **Custom Hooks (`src/hooks/`)**: Prefix every custom hook with `use` and return explicit state plus action contracts.
- **Imperative Bridges (`src/integrations/`)**: Isolate third-party DOM libraries (charts, maps, editors) behind thin leaf components owning one empty DOM ref.
- **Structural Anti-Patterns to Flag at Target 15**: Flag monolithic components mixing network fetches, globals, and DOM mutations. Flag root Context providers holding fast-changing state.

## Idiomatic Design Defaults

Apply these React defaults alongside `eslint-plugin-react-hooks`, `eslint-plugin-react`, `eslint-plugin-jsx-a11y`, and `tsc --noEmit`.
Query `workflow_query_scars` with `framework: "react"` for detailed runtime traps and Socratic probes.

### State, Purity, and Derived Data

- Keep component render functions pure without mutating props, module globals, or `ref.current`.
- Compute derived values directly during render instead of mirroring props into `useState` via `useEffect`.
- Pass a functional updater (`setCount((prev) => prev + 1)`) whenever next state depends on prior state.
- Replace arrays and nested objects with fresh references instead of mutating React state in place.
- Pass a zero-argument lazy initializer (`useState(() => load())`) for expensive initial state work.
- Reset child component state on entity changes by changing the child `key` prop.
- Use `useReducer` when multiple state fields transition together through named domain events.
- Subscribe to external mutable stores and browser APIs with `useSyncExternalStore` and cached snapshots.

### Effects, Subscriptions, and Async Flows

- Reserve `useEffect` strictly for synchronizing external systems like network subscriptions, DOM APIs, or timers.
- Execute user-triggered POST mutations inside event handlers or form actions instead of `useEffect`.
- Return a symmetric teardown function from every subscribing `useEffect` to survive StrictMode effect replay.
- Cancel in-flight `useEffect` fetches with `AbortController` and an `ignore` cleanup flag to prevent races.
- Keep the outer `useEffect` callback synchronous and invoke an inner async helper function.
- Honor `react-hooks/exhaustive-deps` by redesigning dependencies instead of suppressing linter warnings.
- Extract non-reactive callback logic from long-lived effects using `useEffectEvent` or a synced ref.
- Coordinate async submissions and pending indicators with `useTransition`, `useActionState`, or explicit in-flight guards.

### Keys, Reconciliation, and DOM Boundaries

- Assign stable unique domain identifiers as list `key` props instead of array indexes.
- Generate stable IDs when creating client items rather than calling `Math.random()` or `randomUUID()` in render.
- Define every React component at top-level module scope instead of nesting definitions inside another component.
- Guard numeric JSX conditions explicitly (`items.length > 0 && <List />`) so React never prints `0`.
- Isolate imperative DOM libraries inside an empty leaf element ref and destroy instances on unmount.
- Guard `createPortal` boundaries with `event.stopPropagation()` when isolating synthetic clicks or nested forms.
- Use `<Fragment key={id}>` explicitly whenever mapped list items return multiple sibling elements.
- Keep DOM refs strictly for focus, scroll, measurements, media playback, or isolated imperative widgets.

### Performance, Context, and Concurrent UI

- Memoize Context Provider value objects with `useMemo` so unrelated parent renders skip consumer cascades.
- Split high-frequency state values and stable dispatch functions into separate React Contexts.
- Keep state as close to consuming components as possible before lifting it up the tree.
- Pass JSX elements via `children` props to isolate static subtrees from frequent wrapper state updates.
- Stabilize object, array, and callback props passed to `React.memo` children or hoist constants to module scope.
- Virtualize large scrollable tables and lists instead of mounting thousands of DOM nodes simultaneously.
- Defer expensive filter or chart re-renders with `useDeferredValue` or `startTransition` to keep typing responsive.
- Measure actual render commits with React Profiler before adding manual `useMemo` or `useCallback` wrappers.

### Server Rendering and Hydration Safety

- Keep initial server and client render output byte-identical across SSR and `hydrateRoot`.
- Defer `window`, `document`, `localStorage`, and `matchMedia` reads to `useEffect` or `useSyncExternalStore`.
- Pass an explicit `getServerSnapshot` callback to every `useSyncExternalStore` hook used under SSR.
- Format locale-sensitive dates and timestamps deterministically with explicit timezones during SSR renders.
- Follow valid HTML nesting rules including explicit `<tbody>` inside `<table>` to prevent parser tree rewrites.
- Avoid `useLayoutEffect` on server renders by using `useEffect` or guarding client-only DOM measurements.
- Avoid `suppressHydrationWarning` except on isolated intentional dynamic text leaves like single timestamps.
- Place `<Suspense>` boundaries around async subtrees with lightweight, layout-stable fallback skeletons.

### Security, Accessibility, and Forms

- Avoid `dangerouslySetInnerHTML` and raw `ref.current.innerHTML` writes in favor of structured JSX elements.
- Sanitize unavoidable HTML payloads with `DOMPurify` and a strict allowlist before `dangerouslySetInnerHTML`.
- Validate dynamic `href`, `src`, and `formAction` URLs with `new URL()` against safe protocol allowlists.
- Destructure explicit allowlisted props instead of spreading untrusted API dictionaries onto JSX elements.
- Use native `<button type="button">` for actions and `<a href>` for navigation instead of clickable divs.
- Generate unique form and ARIA IDs with `useId()` inside every reusable input component.
- Move focus into opened modals and restore focus to the trigger control on close.
- Keep controlled form inputs defined from mount (`value={text ?? ""}`) or use `defaultValue` consistently.

### Testing With React Testing Library

- Query elements by accessible roles, labels, and visible text (`getByRole`, `getByLabelText`) instead of CSS selectors.
- Simulate real user workflows with awaited `userEvent.setup()` rather than low-level synchronous `fireEvent`.
- Await asynchronous UI updates using `findBy*` queries or `waitFor` instead of manual `act()` wrappers.
- Pass `advanceTimers` matching Vitest or Jest into `userEvent.setup()` whenever fake timers are active.
- Restore real timers and clear mocks inside `afterEach` so fake clocks never leak between tests.
- Wrap major route shells and widgets in recovery boundaries and test fallback rendering paths explicitly.
- Handle event handler and async rejections explicitly in component state because recovery boundaries skip them.
- Build a fresh provider wrapper per test so Context state and caches never bleed across cases.

### TypeScript Integration

- Declare plain function components with explicit typed props rather than assuming implicit `React.FC` children.
- Type component children explicitly as `React.ReactNode` when a component accepts nested JSX.
- Initialize DOM refs with `null` (`useRef<HTMLInputElement>(null)`) to satisfy React 19 strict ref types.
- Pass `ref` as a standard component prop in React 19 instead of wrapping components with `forwardRef`.
- Use concrete React event types (`React.ChangeEvent<HTMLInputElement>`, `React.FormEvent<HTMLFormElement>`) on handlers.
- Compose wrapper element prop types cleanly with `React.ComponentPropsWithoutRef<'button'>` instead of manual duplication.
- Type `useReducer` actions as strict discriminated unions with exhaustive `switch` handling.
- Annotate `useState<User | null>(null)` explicitly whenever initial state starts empty or nullable.

### Authoritative Lookup Resources

Use these verified open-source and official references when checking React runtime semantics, hooks, accessibility, testing, and TypeScript rules:

- [React Core Repository](https://github.com/facebook/react) (`MIT`): Core reconciler, `react-dom`, `use-sync-external-store`, and release changelogs.
- [ESLint Plugin React Hooks](https://github.com/facebook/react/tree/main/packages/eslint-plugin-react-hooks) (`MIT`): Rules of Hooks, `exhaustive-deps`, and React Compiler lint rules.
- [React Testing Library Documentation](https://testing-library.com/docs/react-testing-library/intro/) (`MIT`): Accessible query priority, async utilities, and `user-event` testing guides.
- [ESLint Plugin React Rules](https://github.com/jsx-eslint/eslint-plugin-react) (`MIT`): Static checks for keys, nested components, leaked renders, context values, and XSS sinks.
- [ESLint Plugin JSX A11y Rules](https://github.com/jsx-eslint/eslint-plugin-jsx-a11y) (`MIT`): Accessible semantic controls, keyboard handlers, ARIA roles, and label associations.
- [React TypeScript Cheatsheet](https://github.com/typescript-cheatsheets/react) (`MIT`): Component props, hooks, events, refs, and context typing patterns.
- [DefinitelyTyped `@types/react`](https://github.com/DefinitelyTyped/DefinitelyTyped/tree/master/types/react) (`MIT`): Official TypeScript declarations for React 18 and React 19 APIs.
- [Official React API Reference (`react.dev`)](https://react.dev/reference/react) (`CC-BY-4.0`, external lookup only): Official hooks, components, APIs, and React 19 migration notes.
