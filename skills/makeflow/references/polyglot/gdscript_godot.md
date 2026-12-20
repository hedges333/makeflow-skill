# Polyglot Stack Guide: GDScript and Godot Engine

This guide covers detection markers, headless test and lint commands, smoke test templates, and isolation rules for GDScript projects in Godot Engine.

## 1. Detection Markers

Look for these files and directories when scanning a Godot subproject:

- `project.godot`, `*.gd`, `*.tscn`, `addons/gut/`, `addons/gdUnit4/`

## 2. Standard Commands

Run these commands inside the Godot project root without opening a graphical window:

- GUT Targeted Test: `godot --headless --path . -s addons/gut/gut_cmdln.gd -gtest=res://test/unit/test_<name>.gd -gexit`
- GdUnit4 Targeted Test: `./addons/gdUnit4/runtest.sh -a test/<name>`
- Lint: `gdlint <path>` and `godot --headless --check-only -s <script>.gd`
- Format: `gdformat --check <path>` (write mode: `gdformat <path>`)

## 3. Smoke Test Template

If no unit test exists, create `test/unit/test_smoke.gd` for GUT:

```gdscript
extends GutTest

func test_smoke_harness() -> void:
	assert_true(true, "Smoke test harness runs")
```

## 4. Test Isolation and Game Architecture

Follow four rules in GDScript tests and gameplay code:

1. Wrap instantiated nodes in `autofree()` or `add_child_autofree()` so orphan nodes do not leak across tests.
2. Write test save files inside `DirAccess.create_temp()` paths instead of shared `user://` profiles.
3. Stub network and platform autoload services with mock nodes or Service Locator interfaces.
4. Apply the Component, State, Object Pool, and Observer signal patterns from [`14_design_patterns_and_architecture.md`](../14_design_patterns_and_architecture.md).

## 5. Idiomatic Design Defaults

Apply these practical defaults when writing GDScript for Godot 4.
Every bullet complements default `gdlint`, `gdformat`, and Godot parse checks with architectural and runtime discipline.

### Static Typing and Warnings

- Annotate every variable, parameter, and return type (`var speed: float = 0.0`, `-> void`) to catch mismatches at parse time and boost runtime speed.
- Prefer explicit type inference (`:=`) only when the right-hand side already has a concrete static type.
- Enable strict GDScript warnings such as `UNTYPED_DECLARATION` and `INFERRED_DECLARATION` in `project.godot` for early static verification.
- Guard downcasts with `if node is Player:` before calling subtype methods instead of chaining unguarded `as` expressions that return `null`.
- Cast at least one integer operand with `float()` before `/` when computing ratios, health percentages, or normalized timers.
- Compare floating-point numbers and vectors with `is_equal_approx()` or `is_zero_approx()` instead of exact `==` equality.
- Use `StringName` literals (`&"jump"`) for hot input actions and `NodePath` literals (`^"Sprite2D"`) when caching repeated path lookups.

### Scene Organization and Signaling

- Follow "call down, signal up" across every scene boundary so child scenes remain reusable and testable in isolation.
- Inject peer or external scene dependencies through `@export` properties instead of hardcoded `get_node("../...")` or `get_parent()` paths.
- Declare typed signals (`signal health_changed(current: int, maximum: int)`) and connect them via callable references (`node.died.connect(_on_died)`).
- Use Scene Unique Names (`%HealthBar`) for local descendant lookups inside one scene so reparenting child UI containers never breaks scripts.
- Compose behaviors from small child `Node` components (Health, Hitbox, Hurtbox, StateMachine) instead of deep script inheritance hierarchies.
- Reserve Autoload singletons strictly for truly global services such as audio buses, input remapping, or persistent settings.
- Keep level state, player stats, and entity registries inside scene-owned nodes or custom `Resource` objects so scene reloads reset cleanly.
- Break cyclic `preload()` dependencies between scenes by injecting `PackedScene` references via `@export` or resolving one side with runtime `load()`.

### Node Lifecycles and `@tool` Scripts

- Understand Godot initialization order: `_init()` runs on allocation, `_enter_tree()` runs top-down, and `@onready` plus `_ready()` run bottom-up.
- Avoid accessing `@onready` child nodes inside property setters before `_ready()` completes without guarding via `is_node_ready()`.
- Prefer `get_node_or_null()` for optional children so missing nodes do not emit spurious engine errors.
- Avoid calling `add_child()` directly on a parent during its own child `_ready()` traversal. Use `add_child.call_deferred()` instead.
- Gate runtime-only loops, physics, autoload calls, and `queue_free()` inside `@tool` scripts with `if Engine.is_editor_hint(): return`.
- Assign `child.owner = get_tree().edited_scene_root` only when an editor `@tool` script intentionally saves generated nodes into a `.tscn` file.
- Override `_get_configuration_warnings()` on `@tool` nodes to surface missing required exports or child shapes directly in the scene dock.

### Memory Management and Shared Resources

- Use `RefCounted` subclasses for pure domain models and value logic that never require a transform or scene tree entry.
- Break cyclic references between `RefCounted` objects with `weakref(obj)` (`WeakRef`) or explicit `null` cleanup during teardown.
- Remember that `Object` and `Node` do not use reference counting. Free unused nodes with `queue_free()` and manual objects with `free()`.
- Treat `remove_child()` strictly as detachment for reparenting or pooling, and guarantee every detached node has a clear free owner.
- Enable `resource_local_to_scene` or call `resource.duplicate(true)` inside `_ready()` before mutating shared `Resource`, `Material`, or `Shape2D` instances.
- Use custom `Resource` classes (`class_name ItemData extends Resource`) for data-driven templates, stats, and designer-editable assets.
- Create node animations via `self.create_tween()`, store the active `Tween`, and call `_tween.kill()` before starting a replacement tween.

### Physics, Movement, and Processing Loops

- Run all movement, gravity, raycasts, and collision queries inside `_physics_process(delta)` for deterministic, framerate-independent simulation.
- Reserve `_process(delta)` strictly for visual interpolation, camera smoothing, shaders, and HUD animations.
- Assign `CharacterBody2D` and `CharacterBody3D` `velocity` in units per second without multiplying by `delta` before calling `move_and_slide()`.
- Multiply acceleration terms such as gravity by `delta` when integrating into `velocity`, then let `move_and_slide()` apply `delta` once.
- Mutate `CollisionShape` `disabled`, `Area` `monitoring`, and physics children with `set_deferred()` or `call_deferred()` inside collision signal callbacks.
- Drive `RigidBody2D` and `RigidBody3D` movement through `apply_force()` or `apply_central_impulse()`, and apply teleports inside `_integrate_forces(state)`.
- Disable unused `_process()` and `_physics_process()` callbacks via `set_process(false)` when nodes are idle or off-screen.

### Data Structures and Collections

- Remember that `Array` and `Dictionary` pass by reference, whereas `Packed*Array` types pass by value with copy-on-write semantics.
- Return modified `PackedByteArray`, `PackedVector2Array`, or other `Packed*Array` values from helper functions and reassign them at call sites.
- Clone template `Array` and `Dictionary` defaults with `.duplicate(true)` before mutating per-instance collections.
- Use typed arrays (`var scores: Array[int] = []`) for domain collections and populate them from untyped arrays via `typed_array.assign(raw_array)`.
- Prefer `Dictionary` lookups over linear `Array.has()` scans inside hot loops when checking membership across large entity sets.
- Never erase elements from an `Array` while iterating forward over it. Iterate backward or build a filtered replacement array.
- Use `Packed*Array` types for dense vertex, audio, or binary buffers to minimize per-element Variant overhead.

### Async Coroutines (`await`), Signals, and Concurrency

- Re-check `is_instance_valid(target)` and `is_inside_tree()` immediately after every `await` before touching nodes or `get_tree()`.
- Keep `await` out of `_process()` and `_physics_process()`. Drive frame-loop delays with cooldown floats, `Timer` nodes, or explicit state machines.
- Guard asynchronous signal handlers with an in-flight boolean flag so rapid triggers cannot stack overlapping coroutines.
- Use `CONNECT_ONE_SHOT` when a listener should run only once, and disconnect long-lived Autoload signals inside `_exit_tree()`.
- Keep active `SceneTree` reads and mutations on the main thread. Build detached data or nodes on worker threads and commit via `call_deferred()`.
- Track every manual `Thread` instance, signal shutdown flags, and join with `wait_to_finish()` inside `_exit_tree()`, or prefer `WorkerThreadPool`.
- Default multiplayer methods to `@rpc("authority")`, and verify `multiplayer.is_server()` plus `multiplayer.get_remote_sender_id()` inside `@rpc("any_peer")` handlers.

### Input Routing, UI Controls, and Save Persistence

- Handle gameplay clicks and hotkeys in `_unhandled_input(event)` so `Control` GUI elements consume clicks first without gameplay bleed-through.
- Set `Control.mouse_filter` to `MOUSE_FILTER_IGNORE` on decorative overlays so HUD panels never block mouse interaction unintentionally.
- Call `get_viewport().set_input_as_handled()` when a custom handler consumes an event that downstream listeners must ignore.
- Write all runtime saves, settings, caches, and logs under `user://` paths, keeping `res://` strictly read-only for exported builds.
- Serialize untrusted player saves and network payloads as JSON or `ConfigFile` plain data. Never call `ResourceLoader.load()` on user saves or enable `allow_objects = true`.
- Check `FileAccess.get_open_error()` and `JSON.parse()` return codes explicitly before trusting loaded save payloads.

### Testing, Headless Verification, and Performance

- Separate pure gameplay calculations into `RefCounted` classes so GUT or GdUnit4 tests run in milliseconds without scene-tree overhead.
- Register every test node created via `Node.new()` or `PackedScene.instantiate()` with GUT `autofree()`, `add_child_autofree()`, or GdUnit4 `auto_free()`.
- Direct test file persistence into `DirAccess.create_temp()` directories instead of shared `user://` user data folders.
- Load large runtime scenes and asset banks asynchronously via `ResourceLoader.load_threaded_request()` instead of blocking the main thread with synchronous `load()`.
- Pool high-frequency projectiles, particles, and hit sparks (`Object Pool`) to avoid frame spikes from repeated `instantiate()` and `queue_free()` churn.
- Run `gdlint`, `gdformat --check`, and `godot --headless --check-only` in CI alongside headless GUT or GdUnit4 test suites.

## 6. Authoritative Lookup Resources

Consult these official permissive references (`CC-BY-3.0` for `godotengine/godot-docs`) for Godot 4 APIs and patterns.

- [Godot Best Practices Index](https://docs.godotengine.org/en/stable/tutorials/best_practices/index.html) covers scene architecture, data preferences, and Godot OOP design.
- [Scene Organization](https://docs.godotengine.org/en/stable/tutorials/best_practices/scene_organization.html) explains loose coupling, dependency injection, and "call down, signal up".
- [When to Use Scenes Versus Scripts and Node Alternatives](https://docs.godotengine.org/en/stable/tutorials/best_practices/node_alternatives.html) covers `Object`, `RefCounted`, and `Resource` trade-offs.
- [Autoloads Versus Internal Nodes](https://docs.godotengine.org/en/stable/tutorials/best_practices/autoloads_versus_internal_nodes.html) defines strict boundaries for global singletons.
- [GDScript Reference](https://docs.godotengine.org/en/stable/tutorials/scripting/gdscript/gdscript_basics.html) documents syntax, integer division, signals, coroutines, and memory semantics.
- [Static Typing in GDScript](https://docs.godotengine.org/en/stable/tutorials/scripting/gdscript/static_typing.html) details type annotations, typed arrays, `assign()`, and safe casting.
- [GDScript Style Guide](https://docs.godotengine.org/en/stable/tutorials/scripting/gdscript/gdscript_styleguide.html) defines naming, declaration order, formatting, and conventions.
- [GDScript Warning System](https://docs.godotengine.org/en/stable/tutorials/scripting/gdscript/warning_system.html) lists static analysis warnings and `@warning_ignore` rules.
- [GDScript Documentation Comments](https://docs.godotengine.org/en/stable/tutorials/scripting/gdscript/gdscript_documentation_comments.html) specifies `##` doc comments, BBCode, and Inspector tooltips.
- [Nodes, Scene Instances, and Resources](https://docs.godotengine.org/en/stable/tutorials/scripting/resources.html) covers `resource_local_to_scene`, `duplicate()`, and loading patterns.
- [Running Code in the Editor (`@tool`)](https://docs.godotengine.org/en/stable/tutorials/plugins/running_code_in_the_editor.html) explains `Engine.is_editor_hint()` guards and editor safety.
- [Idle and Physics Processing](https://docs.godotengine.org/en/stable/tutorials/scripting/idle_and_physics_processing.html) and [Using CharacterBody2D](https://docs.godotengine.org/en/stable/tutorials/physics/using_character_body_2d.html) cover fixed-step physics and `move_and_slide()`.
- [Using Multiple Threads](https://docs.godotengine.org/en/stable/tutorials/performance/using_multiple_threads.html) and [Thread-Safe APIs](https://docs.godotengine.org/en/stable/tutorials/performance/thread_safe_apis.html) define `Thread`, `WorkerThreadPool`, and `call_deferred()` safety.
- [Saving Games](https://docs.godotengine.org/en/stable/tutorials/io/saving_games.html), [Data Paths](https://docs.godotengine.org/en/stable/tutorials/io/data_paths.html), and [Background Loading](https://docs.godotengine.org/en/stable/tutorials/io/background_loading.html) cover secure saves, `user://` paths, and threaded loading.
- [Using InputEvent](https://docs.godotengine.org/en/stable/tutorials/inputs/inputevent.html) and [High-Level Multiplayer](https://docs.godotengine.org/en/stable/tutorials/networking/high_level_multiplayer.html) document input propagation and `@rpc` authority validation.
- [GUT (Godot Unit Test)](https://github.com/bitwes/Gut) provides MIT-licensed headless GDScript unit testing with `autofree()` and `add_child_autofree()`.
- [GdUnit4](https://github.com/godot-gdunit-labs/gdUnit4) provides MIT-licensed Godot 4 unit and scene testing with `auto_free()`.
- [GDScript Toolkit (`gdtoolkit`)](https://github.com/Scony/godot-gdscript-toolkit) provides MIT-licensed `gdlint` static analysis and `gdformat` code formatting.

## Idiomatic Directory and Module Structure

- **Library and Domain Layer**: Place pure `RefCounted` domain classes and custom `Resource` definitions in `scripts/` or domain folders without scene dependencies.
- **Executable Entrypoints and Controllers**: Place `.tscn` hierarchies and thin node controllers in `scenes/`. Delegate state transitions and math to domain classes.
- **Test Suite Placement and Naming**: Place GUT or gdUnit4 test scripts in `test/unit/` and `test/integration/` using the `test_<name>.gd` prefix.
- **Structural Anti-Patterns to Flag at Target 15**: Flag monolithic autoload singletons, coupled `get_node("../../...")` paths across scenes, or domain logic trapped inside UI nodes.

## Code Documentation Standards and Tree Assembly

- **Project Convention Detection**: Inspect `project.godot` and existing `*.gd` scripts for `##` doc comments at Target 15 (`SCAR-PROC-0159`).
- **Idiomatic Doc Comment Standard**: Write double-hash `##` GDScript doc comments with `@tutorial` tags and BBCode formatting above classes, signals, and functions.
- **Documentation Tree Assembly Command**: Run `godot --headless --doctool docs/` to extract XML class references from the project tree.
- **Documentation Anti-Patterns to Flag at Target 40**: Flag single-hash `#` comments used instead of `##` on public APIs or invalid BBCode tags.
