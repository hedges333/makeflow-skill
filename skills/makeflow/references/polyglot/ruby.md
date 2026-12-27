# Polyglot Stack Guide: Ruby

This guide covers detection markers, test and lint commands, smoke test templates, and database isolation for Ruby.

## 1. Detection Markers

Look for these files when scanning a Ruby application or gem:

- `Gemfile`, `Gemfile.lock`, `*.gemspec`, `Rakefile`

## 2. Standard Commands

Run these commands with `bundle exec`:

- Targeted Test: `bundle exec rspec <spec_file>` or `bundle exec rake test TEST=<test_file>`
- Parallel Test: `bundle exec parallel_rspec -n <N>` or `PARALLEL_WORKERS=<N> bundle exec rails test`
- Format and Lint: `bundle exec rubocop` (auto-fix: `bundle exec rubocop -a`)

## 3. Smoke Test Template

If no spec exists, create `spec/smoke_spec.rb`:

```ruby
# frozen_string_literal: true

require 'rspec'

RSpec.describe 'Smoke Test Harness' do
  it 'runs cleanly' do
    expect(true).to be true
  end
end
```

## 4. Test Database and Network Isolation

Follow three isolation rules in Ruby tests:

1. Make sure that `RAILS_ENV=test` or `RACK_ENV=test` is set before running any test command.
2. Configure `database_cleaner` with `:transaction` strategy so all SQL changes roll back after each example.
3. Block and stub external HTTP calls with `webmock` or `vcr`.

## Idiomatic Directory and Module Structure

- **Library and Domain Layer**: Place gem entrypoints in `lib/<gem>.rb` and namespaced classes in `lib/<gem>/` (or `app/models/` and `app/services/` in Rails).
- **Executable Entrypoints and Controllers**: Place thin CLI binstubs in `exe/` or `bin/` that `require` the gem from `lib/` and invoke a runner class.
- **Test Suite Placement and Naming**: Mirror the `lib/` tree inside `spec/` with `*_spec.rb` files for RSpec or `test/` with `*_test.rb` for Minitest.
- **Structural Anti-Patterns to Flag at Target 15**: Flag business logic in `exe/` binstubs or Rake tasks, or class namespaces that mismatch `lib/` paths.

## Code Documentation Standards and Tree Assembly

- **Project Convention Detection**: Inspect `.yardopts`, `Gemfile`, and `.rubocop.yml` (`Style/Documentation`) for `YARD` or RDoc conventions at Target 15 (`SCAR-PROC-0159`).
- **Idiomatic Doc Comment Standard**: Write `YARD` comments using `# @param`, `# @return`, `# @raise`, and `# @example` tags above public methods.
- **Documentation Tree Assembly Command**: Run `bundle exec yard doc --fail-on-warning` and `yard stats --list-undoc` to verify the documentation tree.
- **Documentation Anti-Patterns to Flag at Target 40**: Flag invalid `@param` names, untyped `@return` tags, or `yard doc` parser warnings.

## Testable Script Pattern (BaseScript)

Implement the `SCAR-ARCH-0005` Template Method lifecycle from [`14_design_patterns_and_architecture.md`](../14_design_patterns_and_architecture.md) in a reusable Ruby `BaseScript` class.

```ruby
# frozen_string_literal: true

class BaseScript
  attr_reader :stdout, :stderr, :raw_args

  def initialize
    @stdout = $stdout
    @stderr = $stderr
    @raw_args = []
  end

  def parse_args(args = [])
    @raw_args = Array(args).dup
  end

  def setup; end

  def run
    raise NotImplementedError, 'Subclasses must implement run'
  end

  def cleanup(_exit_code); end

  def execute(args = ARGV, stdout: $stdout, stderr: $stderr)
    @stdout = stdout
    @stderr = stderr
    exit_code = 0
    begin
      parse_args(args)
      setup
      res = run
      exit_code = res.nil? ? 0 : Integer(res)
    rescue StandardError => e
      exit_code = e.respond_to?(:exit_code) ? (Integer(e.exit_code, exception: false) || 1) : 1
      @stderr.puts("Error: #{e.message}")
    ensure
      cleanup(exit_code)
    end
    exit_code
  end
end

exit BaseScript.new.execute if $PROGRAM_NAME == __FILE__
```

## Idiomatic Design Defaults

Apply these practical defaults alongside strict `rubocop`, `rspec`, or `minitest` checks.
Query `workflow_query_scars` with `language: "ruby"` for conditional runtime traps.

### Literals, Immutability, and Value Objects

- Add `# frozen_string_literal: true` at the top of every Ruby source file.
- Allocate mutable string buffers explicitly with `String.new(capacity: n)` or `+"..."` instead of mutating literals.
- Deep-freeze constant arrays and hashes so callers cannot mutate nested elements at runtime.
- Model immutable value records with `Data.define` instead of mutable `Struct` or plain hashes.
- Use `BigDecimal("...")` from strings or integer minor units for currency instead of binary `Float`.
- Prefer non-bang transformation methods (`strip`, `gsub`, `compact`, `uniq`) in chains and assignments.
- Call bang mutation methods only as standalone statements on owned objects and ignore their return values.
- Prefer `Symbol` literals for internal fixed keys and keep untrusted external keys as `String` values.

### Methods, Arguments, and Control Flow

- Use keyword arguments for methods with three or more parameters or boolean flags.
- Forward arguments in Ruby 3 wrappers with `(...)` or explicit `(*args, **kwargs, &block)`.
- Splat dynamic keyword option hashes explicitly with `**opts` at call sites.
- Use `&&`, `||`, and `!` for boolean expressions and fallback assignments instead of `and`, `or`, or `not`.
- Express control flow with explicit `if`, `unless`, or guard clauses instead of `and` or `or`.
- Prefer stabby lambdas (`->(x) { ... }`) over `proc` or `Proc.new` for stored callbacks and strategies.
- Keep methods small with early guard returns and explicit value objects instead of long parameter lists.
- Avoid `nil` sentinel returns when `Hash#fetch`, explicit exceptions, or `Result` objects express failure clearly.

### Collections, Hashing, and Enumeration

- Pass blocks to `Hash.new { |h, k| h[k] = [] }` and `Array.new(n) { {} }` for mutable defaults.
- Deep-copy nested mutable hashes and arrays explicitly instead of relying on shallow `dup` or `clone`.
- Use immutable keys (`Symbol`, frozen `String`, `Integer`, `Data.define`) in `Hash` and `Set` lookups.
- Freeze composite non-String keys before insertion and pair `eql?` with `hash` over immutable fields.
- Use `Hash#fetch` for required keys so missing configuration fails fast with `KeyError`.
- Prefer `Set` over `Array#include?` for repeated membership checks on large collections.
- Stream large files with `File.foreach` or `CSV.foreach` instead of `File.read` or `File.readlines`.
- Chain `each.lazy` for multi-stage transforms on large or unbounded enumerables to bound heap growth.

### Exceptions, Timeouts, and Resource Teardown

- Rescue specific `StandardError` subclasses and never rescue root `Exception` in application code.
- Inherit custom domain error classes from `StandardError` rather than `Exception`.
- Keep `ensure` blocks strictly for cleanup and never execute `return`, `break`, or `next` inside `ensure`.
- Configure native `open_timeout`, `read_timeout`, `write_timeout`, `IO#timeout`, or SQL `statement_timeout` instead of `Timeout.timeout`.
- Open files, sockets, and `Net::HTTP.start` sessions in block form so descriptors close automatically.
- Measure elapsed latencies and retry deadlines with `Process.clock_gettime(Process::CLOCK_MONOTONIC)` instead of `Time.now`.
- Write durable state files via same-directory `Tempfile.create`, `flush`, `fsync`, and atomic `File.rename`.
- Wrap standalone `Tempfile` instances in `ensure { tmp.close! }` when block form is unavailable.

### Regular Expressions, Strings, and Encodings

- Anchor whole-string Ruby validation regexes with `\A` and `\z` instead of multiline `^`, `$`, or `\Z`.
- Configure a bounded global `Regexp.timeout` and verify untrusted-input regexes with `Regexp.linear_time?`.
- Pass a block `str.gsub(pattern) { replacement }` whenever replacement strings are dynamic or untrusted.
- Build large concatenated output with `Array#join` or `StringIO` instead of repeated string concatenation.
- Declare explicit I/O encodings (`File.open(path, "r:UTF-8")`) at filesystem and network boundaries.
- Transcode foreign encodings with `String#encode("UTF-8")` instead of re-labeling bytes with `force_encoding`.
- Validate `str.valid_encoding?` before running regex matches or JSON serialization on external bytes.
- Escape dynamic literal text with `Regexp.escape` before interpolating into a regular expression.

### Modules, Refinements, and ActiveRecord Boundaries

- Prefer object composition and small service objects over deep class inheritance or tangled module mixins.
- Avoid global core-class monkey-patching and prefer module helpers, decorators, or lexically scoped `refine` and `using`.
- Store per-class state in class instance variables (`@var`) instead of hierarchy-shared `@@` class variables.
- Nest explicit `module A; class B` declarations when referencing sibling constants so `Module.nesting` stays accurate.
- Eager-load ActiveRecord associations with `includes`, `preload`, or `eager_load` and enable `strict_loading` in tests.
- Call `.size` or Ruby filtering on preloaded ActiveRecord collections instead of `.count` or `.where`.
- Enqueue background jobs and webhooks inside `after_commit` or post-transaction services, never inside `after_save`.
- Pass `requires_new: true` on nested ActiveRecord `transaction` blocks that rely on savepoint rollback.

### Concurrency, Threads, Fibers, and Ractors

- Never rely on MRI's GVL to make compound check-then-act operations or collection mutations atomic.
- Guard shared mutable state across threads with `Thread::Mutex#synchronize`, `Thread::Queue`, or `concurrent-ruby`.
- Pass per-request tenant and auth context as explicit method parameters instead of `Thread.current` globals.
- Clear unavoidable `Thread.current` or `thread_variable_set` values inside an `ensure` block on pooled workers.
- Distinguish Fiber-local `Thread.current[:key]` from Thread-local `thread_variable_get` when using fibers or async servers.
- Pass explicit arguments into `Ractor.new` and freeze shared constants with `Ractor.make_shareable`.
- Use `move: true` on `Ractor#send` when transferring exclusive ownership of large mutable payloads.
- Always configure `OpenSSL::SSL::VERIFY_PEER` and bounded timeouts on outbound `Net::HTTP` connections.

### Security, Serialization, Testing, and Tooling

- Parse untrusted payloads with `JSON.parse` or `YAML.safe_load` (`permitted_classes:`, `aliases: false`), never `Marshal.load`.
- Open files with `File.open` instead of `Kernel#open` and spawn commands with `Open3.capture3` arrays.
- Compare HMAC digests and secrets with `OpenSSL.fixed_length_secure_compare` and generate tokens with `SecureRandom`.
- Route dynamic method or class names through frozen allowlist hashes instead of raw `send` or `const_get`.
- Validate user file paths with `File.realpath` and `target.start_with?(root + File::SEPARATOR)` checks.
- Keep external I/O behind thin injectable adapters so unit specs run without network or disk state.
- Run `bundle exec rubocop` and targeted `bundle exec rspec <spec>` in tight inner loops.
- Keep `RAILS_ENV=test` or `RACK_ENV=test` active with transactional rollbacks and `webmock` stubs.

### Authoritative Lookup Resources

Use these permissive open-source references when checking Ruby semantics, standard library APIs, style, and lint rules:

- [Official Ruby Documentation](https://docs.ruby-lang.org/en/master/) (`BSD-2-Clause`): Core classes, syntax precedence, refinements, encodings, exceptions, `Regexp.timeout`, `Ractor`, and security guides.
- [Community Ruby Style Guide](https://rubystyle.guide/) (`CC-BY-3.0`): Idiomatic Ruby naming, frozen string literals, collections, exceptions, and class variable rules.
- [RuboCop Lint Cops Reference](https://docs.rubocop.org/rubocop/cops_lint.html) (`MIT`): Core lint rule rationales and default static analysis coverage boundaries.
- [RuboCop Security Cops Reference](https://docs.rubocop.org/rubocop/cops_security.html) (`MIT`): Security lint rules covering `Marshal`, `YAML`, `Kernel#open`, and command execution.
- [Ruby on Rails API Documentation](https://api.rubyonrails.org/) (`MIT`): Official `ActiveRecord::QueryMethods`, `ActiveRecord::Callbacks`, and `ActiveRecord::Transactions` contracts.
