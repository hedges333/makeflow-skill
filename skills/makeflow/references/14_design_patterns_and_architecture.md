# 14. Design Patterns, Data Access, and Game Architecture

This manual defines object-oriented patterns, module cohesion boundaries, data access trade-offs, and game engineering patterns. Apply it during Target 15 archaeology, Target 20 planning, Target 30 implementation, and Target 40 review.

## 1. Balancing Encapsulation and Speed

Encapsulation (hiding internal state behind module boundaries) keeps modules testable, while runtime speed keeps large workloads responsive. Balance both goals with four default rules:

1. Place business rules behind clear module, trait, or repository interfaces so callers do not depend on storage internals.
2. Use an ORM (a library that maps database rows to objects) by default for standard single-record reads, writes, and schema changes.
3. Large datasets can trigger ORM memory overhead or an N+1 query problem (one extra query per row). If an ORM slows down large queries, write a parameterized SQL or NoSQL query inside the repository method.
4. Bind query parameters instead of concatenating strings, and test custom queries against an isolated `*_test` database.

---

## 2. Classic Object-Oriented Patterns (*Design Patterns*)

Follow two core principles from Gamma, Helm, Johnson, and Vlissides. First, program to an interface instead of a concrete class. Second, favor object composition (combining small objects at runtime) over deep class inheritance trees.

### Class-Scope Patterns (Compile-Time Inheritance)

Class patterns fix relationships between base classes and subclasses at compile time:

- `Factory Method` (Creational): Lets a subclass decide which concrete object type to create.
- `Class Adapter` (Structural): Adapts one interface to another through multiple inheritance or trait mixins.
- `Interpreter` (Behavioral): Evaluates sentences in a small, structured domain grammar.
- `Template Method` (Behavioral): Defines an algorithm skeleton in a base class and lets subclasses override steps.

### Object-Scope Patterns (Runtime Composition)

Object patterns connect interchangeable objects at runtime so unit tests can pass mock collaborators:

- Creational Object Patterns:
  - `Abstract Factory`: Creates families of related objects without naming concrete classes.
  - `Builder`: Constructs complex objects step by step with clear field defaults.
  - `Prototype`: Creates new objects by copying a preconfigured template instance.
  - `Singleton`: Restricts a class to one instance. Avoid mutable global Singletons in new code. Pass dependencies into constructors instead so unit tests stay isolated.
- Structural Object Patterns:
  - `Object Adapter`: Wraps an incompatible object behind the interface that callers expect.
  - `Bridge`: Splits a high-level abstraction from its platform driver so each can change independently.
  - `Composite`: Treats individual items and nested trees through one uniform interface.
  - `Decorator`: Wraps an object to add behavior without changing its class hierarchy.
  - `Facade`: Provides one clean entry interface over a complex multi-class subsystem.
  - `Flyweight`: Shares immutable intrinsic data across thousands of fine-grained instances to save memory.
  - `Proxy`: Places a surrogate in front of an object for lazy loading, caching, or access control.
- Behavioral Object Patterns:
  - `Chain of Responsibility`: Passes a request along a chain of handlers until one processes it.
  - `Command`: Packages an action as an object for queuing, logging, undo, or replay.
  - `Iterator`: Traverses elements of a collection without exposing its underlying storage.
  - `Mediator`: Centralizes communication among peer objects to prevent tangled direct references.
  - `Memento`: Captures and restores object state externally without breaking encapsulation, like `.workflow/state/` cards.
  - `Observer`: Notifies subscribed listeners automatically when subject state changes.
  - `State`: Delegates state-specific behavior to an active state object instead of long conditional branches.
  - `Strategy`: Encapsulates interchangeable algorithms behind one shared interface.
  - `Visitor`: Adds new operations across a stable set of node types without modifying those node classes.

---

## 3. Game Engineering Patterns (*Game Programming Patterns*)

Game engines include Godot, Haxe Flixel or Heaps, Unity, Unreal, SDL, and Raylib. If a subproject builds a game or real-time simulation, apply the patterns from `https://gameprogrammingpatterns.com/contents.html`.  Real-time loops run under strict frame budgets, such as 16.6 milliseconds at 60 frames per second. Avoid hot-loop heap allocations while keeping gameplay systems decoupled.  A summary of the public technical concepts detailed in that work follows:

### Design Patterns Revisited for Games

- `Command`: Represents player inputs and AI actions as objects for key rebinding, undo, and deterministic replays.
- `Flyweight`: Shares terrain tile definitions, meshes, and textures across thousands of world instances.
- `Observer`: Emits physics or combat signals to UI and achievement systems without coupling gameplay code.
- `Prototype`: Spawns entities from data-driven templates or scene prefabs.
- `Singleton`: Avoids global singletons in favor of passed context references or scoped service locators.
- `State`: Models character movement and AI behavior with finite, hierarchical, or pushdown state machines.

### Sequencing Patterns

- `Double Buffer`: Writes next-frame state to a back buffer and swaps buffers atomically so readers see consistent data.
- `Game Loop`: Advances physics in fixed time steps while rendering at variable display rates.
- `Update Method`: Advances each active world entity by one frame slice inside the main loop.

### Behavioral Patterns

- `Bytecode`: Encodes custom spells, rules, or mods as compact virtual-machine instructions in data files.
- `Subclass Sandbox`: Gives ability subclasses a small set of safe protected methods from one base class.
- `Type Object`: Defines monster breeds or item stats in data resources instead of creating hundreds of subclasses.

### Decoupling Patterns

- `Component`: Splits physics, AI, audio, and rendering into independent components attached to one entity container.
- `Event Queue`: Buffers asynchronous audio, combat, or network notifications in a ring buffer to decouple senders from receivers.
- `Service Locator`: Provides runtime-swappable audio, input, or analytics services so headless unit tests can register null providers.

### Optimization Patterns

- `Data Locality`: Stores active components in contiguous arrays so iterations stay inside fast CPU cache lines.
- `Dirty Flag`: Caches derived data such as world transforms and recomputes them only when local values change.
- `Object Pool`: Preallocates fixed arrays of projectiles or particles and reuses slots to prevent garbage-collection pauses.
- `Spatial Partition`: Indexes entities in grids, quadtrees, octrees, or bounding volume hierarchies for fast neighbor queries.

---

## 4. Testable Object-Oriented Script Pattern (BaseScript / Template Method)

Procedural CLI scripts and standalone automation utilities often resist clean unit testing. When scripts execute procedural code at the top level or within a monolithic procedural block, test suites are forced to invoke slow OS subprocesses or mutate global variables. Moreover, calling process termination functions (`sys.exit()`, `process.exit()`, `os.Exit()`) inside business logic aborts the test runner itself.

Under `SCAR-ARCH-0005`, encapsulate script execution in class objects or runner structures using the classic GoF **Template Method** pattern (`BaseScript`). Separate Python modules into three layers:

1. Put reusable classes, validators, and `BaseScript` subclasses in `lib/` (such as `lib/base_script.py`) without executable shebang headers.
2. Keep `scripts/` strictly for thin executable CLI wrappers (`sys.exit(ScriptClass().execute())`) that import from `lib/` and never from peer scripts.
3. Place all `test_*.py` unit test suites in a top-level `tests/` directory.

### Execution Lifecycle Stages

The Template Method (`execute()`) controls execution flow across five distinct lifecycle phases:

```
+-------------------------------------------------------------+
| execute(args, stdout, stderr)                               |
|                                                             |
| 1. Bind Streams: Assign stdout and stderr streams           |
| 2. parse_args(args): Convert CLI strings into structures    |
| 3. setup(): Pre-flight verification and resource acquisition|
| 4. run(): Core business logic, returns exit code            |
| 5. cleanup(exit_code): Guaranteed resource release (finally)|
| 6. Trap Unhandled Exceptions: Return non-zero status        |
+-------------------------------------------------------------+
```

### Polyglot Implementations

Keep this architecture manual language-agnostic.
Read the stack-specific `BaseScript` or `Runner` example in each qualifying CLI polyglot guide.
Exclude non-CLI guides (`gdscript_godot.md`, `postgresql.md`, `sql.md`, and `sqlite.md`) from this list.

- **Bash and POSIX Shell**: Read the `Runner` example in [`polyglot/bash_shell.md`](./polyglot/bash_shell.md).
- **C**: Read the `Runner` example in [`polyglot/c.md`](./polyglot/c.md).
- **C++**: Read the `BaseScript` example in [`polyglot/cpp.md`](./polyglot/cpp.md).
- **C#**: Read the `BaseScript` example in [`polyglot/csharp.md`](./polyglot/csharp.md).
- **Dart**: Read the `BaseScript` example in [`polyglot/dart_flutter.md`](./polyglot/dart_flutter.md).
- **D**: Read the `BaseScript` example in [`polyglot/dlang.md`](./polyglot/dlang.md).
- **.NET**: Read the async `BaseScript` example in [`polyglot/dotnet.md`](./polyglot/dotnet.md).
- **Elixir**: Read the `Runner` example in [`polyglot/elixir.md`](./polyglot/elixir.md).
- **Go**: Read the `Runner` interface example in [`polyglot/go.md`](./polyglot/go.md).
- **Haxe**: Read the `BaseScript` example in [`polyglot/haxe.md`](./polyglot/haxe.md).
- **Java**: Read the `BaseScript` example in [`polyglot/java.md`](./polyglot/java.md).
- **JavaScript**: Read the `BaseScript` example in [`polyglot/javascript.md`](./polyglot/javascript.md).
- **Julia**: Read the `Runner` example in [`polyglot/julia.md`](./polyglot/julia.md).
- **Kotlin**: Read the `BaseScript` example in [`polyglot/kotlin.md`](./polyglot/kotlin.md).
- **Lua**: Read the `Runner` example in [`polyglot/lua.md`](./polyglot/lua.md).
- **Nim**: Read the `Runner` example in [`polyglot/nim.md`](./polyglot/nim.md).
- **Odin**: Read the `Runner` example in [`polyglot/odin.md`](./polyglot/odin.md).
- **Perl**: Read the `BaseScript` example in [`polyglot/perl.md`](./polyglot/perl.md).
- **PHP**: Read the `BaseScript` example in [`polyglot/php.md`](./polyglot/php.md).
- **PowerShell**: Read the `Runner` example in [`polyglot/powershell.md`](./polyglot/powershell.md).
- **Python**: Read the `BaseScript` example and `SCAR-AST-0001` ast-lint note in [`polyglot/python.md`](./polyglot/python.md).
- **R**: Read the `Runner` example in [`polyglot/r.md`](./polyglot/r.md).
- **Ruby**: Read the `BaseScript` example in [`polyglot/ruby.md`](./polyglot/ruby.md).
- **Rust**: Read the `Runner` trait example in [`polyglot/rust.md`](./polyglot/rust.md).
- **Scala**: Read the `BaseScript` example in [`polyglot/scala.md`](./polyglot/scala.md).
- **Swift**: Read the `Runner` protocol example in [`polyglot/swift.md`](./polyglot/swift.md).
- **TypeScript**: Read the `BaseScript` example in [`polyglot/typescript.md`](./polyglot/typescript.md).

---

## 5. Module Size and Cohesion Boundaries

Cohesion means grouping closely related responsibilities inside one focused module.
Plan module decomposition during Target 15 archaeology and Target 20 planning instead of refactoring bloated files late.

1. Keep each new module focused on one domain responsibility with a clear public interface.
2. Place reusable logic in library layers, thin wrappers in entrypoints, and suites in tests (`SCAR-ARCH-0008`).
3. If a new module mixes unrelated concerns or grows hard to scan, split it into cohesive collaborators.
4. Avoid speculative base classes and pass-through wrappers that add zero validation or transformation.
5. If an existing module is oversized, keep edits scoped and flag structural debt at Target 20 (`SCAR-ARCH-0008`).

---

## 6. External Call Sanity Envelopes and Bounds Guards

Guard calculated numeric quantities before dispatching requests to external, billing, hardware, or irreversible APIs (`SCAR-ARCH-0024`).

1. Assert explicit sanity envelopes (`min <= value <= max`, finite, non-NaN) at the outbound dispatch boundary.
2. Fail closed with an explicit error when an irreversible operation receives an out-of-envelope value.
3. Never silently clamp an erroneous calculated value and proceed with an irreversible external call.
4. Reserve range clamping strictly for safe bounded parameters such as page sizes, UI dimensions, or retry backoff delays.
