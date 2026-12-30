# Layer 2 Framework and Library Guides

This directory holds composable Layer 2 guides for code frameworks and major libraries.
Target 15 stack detection loads matching guides alongside Layer 1 parent language guides under `skills/makeflow/references/polyglot/`.

## Guide Composition and Scar Isolation

1. Layer 1 guides cover languages and true dialects under `skills/makeflow/references/polyglot/`.
2. Layer 2 guides live in this directory and register in `FRAMEWORK_GUIDE_BY_KEY` inside `lib/reference_manuals.py`.
3. Each framework guide caps `## Idiomatic Design Defaults` at 80 concise Simple English bullets plus `### Authoritative Lookup Resources`.
4. Bundled framework scars use canonical `SCAR-FW-<FRAMEWORK>-<DOMAIN>-<NNNN>` IDs under `skills/makeflow/data/scars/frameworks/<fw>/`.
5. Query framework scars with `workflow_query_scars(framework="<fw>", ...)` at Target 15, Target 20, Target 30, and Target 40.
6. Bare `language` queries without `framework` exclude `SCAR-FW-*` rows automatically to prevent cross-repository leakage.

Read [`../02_archaeology_and_planning.md`](../02_archaeology_and_planning.md) and [`../11_polyglot_monorepos.md`](../11_polyglot_monorepos.md) for Target 15 wiring rules.
