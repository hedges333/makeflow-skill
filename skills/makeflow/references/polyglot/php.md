# Polyglot Stack Guide: PHP

This guide covers detection markers, test and lint commands, smoke test templates, database isolation, the testable script pattern, and Idiomatic Design Defaults for PHP subprojects.

## 1. Detection Markers

Look for these files when scanning a PHP subproject:

- `composer.json`, `composer.lock`, `phpunit.xml`, `phpunit.xml.dist`, `phpstan.neon`, `psalm.xml`

## 2. Standard Commands

Run these commands inside the PHP subproject directory:

- Targeted Test: `vendor/bin/phpunit --filter <test>` or `vendor/bin/pest <path>`
- Parallel Test: `vendor/bin/pest --parallel --processes=<N>` or `vendor/bin/paratest -p <N>`
- Format: `vendor/bin/php-cs-fixer fix --dry-run --diff`, `vendor/bin/phpcs`, or `vendor/bin/pint --test`
- Lint and Static Analysis: `vendor/bin/phpstan analyse --level=max` (or `--level=8` with `phpstan/phpstan-strict-rules`) or `vendor/bin/psalm --taint-analysis`

## 3. Smoke Test Template

If no test exists, create `tests/SmokeTest.php`:

```php
<?php

declare(strict_types=1);

namespace Tests;

use PHPUnit\Framework\TestCase;

final class SmokeTest extends TestCase
{
    public function testSmokeHarness(): void
    {
        $this->assertTrue(true);
    }
}
```

## 4. Test Database Isolation

Follow three database safety rules in PHP tests:

1. Make sure that `.env.testing` sets `DB_CONNECTION=sqlite` and `DB_DATABASE=:memory:`.
2. Wrap database tests in transaction traits, for example `RefreshDatabase` or `DatabaseTransactions`.
3. Never run `php artisan migrate` unless you first make sure that `APP_ENV=testing` is active.

## Idiomatic Directory and Module Structure

- **Library and Domain Layer**: Place domain classes in `src/` or `app/` following `PSR-4` autoloading so namespaces match directory paths.
- **Executable Entrypoints and Controllers**: Keep HTTP front controllers in `public/index.php` and CLI runners in `bin/` as thin callers of `src/` services.
- **Test Suite Placement and Naming**: Place PHPUnit or Pest suites in `tests/Unit/` and `tests/Feature/` using the `*Test.php` filename suffix.
- **Structural Anti-Patterns to Flag at Target 15**: Flag side effects alongside class declarations (`PSR-1` violation), `PSR-4` namespace mismatches, or SQL queries inside controllers.

## Code Documentation Standards and Tree Assembly

- **Project Convention Detection**: Inspect `phpdoc.dist.xml`, `composer.json`, and `phpstan.neon` for PHPDoc conventions at Target 15 (`SCAR-PROC-0159`).
- **Idiomatic Doc Comment Standard**: Write PHPDoc blocks (`/** @param @return @throws */`) with explicit generic and array type annotations on public methods.
- **Documentation Tree Assembly Command**: Run `phpdoc` (`vendor/bin/phpdoc`) and `vendor/bin/phpstan analyse` to verify PHPDoc types and assemble the reference tree.
- **Documentation Anti-Patterns to Flag at Target 40**: Flag `@param` or `@return` types that contradict native PHP type hints or `phpstan` analysis.

## Testable Script Pattern (BaseScript)

Implement the six-stage `SCAR-ARCH-0005` Template Method lifecycle from [`14_design_patterns_and_architecture.md`](../14_design_patterns_and_architecture.md) in a PHP `BaseScript` class.
Keep `exit()` strictly inside the thin CLI wrapper so PHPUnit tests run in-process without spawning subprocesses.

```php
<?php

declare(strict_types=1);

namespace App\Cli;

final class ScriptExitException extends \RuntimeException
{
    public function __construct(
        public readonly int $exitCode,
        string $message,
    ) {
        parent::__construct($message);
    }
}

abstract class BaseScript
{
    /** @var resource */
    protected $stdin;

    /** @var resource */
    protected $stdout;

    /** @var resource */
    protected $stderr;

    /** @param list<string> $args */
    protected function parseArgs(array $args): void
    {
    }

    protected function setup(): void
    {
    }

    abstract protected function run(): int;

    protected function cleanup(int $exitCode): void
    {
    }

    /**
     * @param list<string> $args
     * @param resource|null $stdin
     * @param resource|null $stdout
     * @param resource|null $stderr
     */
    final public function execute(
        array $args = [],
        $stdin = null,
        $stdout = null,
        $stderr = null,
    ): int {
        $this->stdin = $stdin ?? \STDIN;
        $this->stdout = $stdout ?? \STDOUT;
        $this->stderr = $stderr ?? \STDERR;
        $exitCode = 0;

        try {
            $this->parseArgs($args);
            $this->setup();
            $exitCode = $this->run();
        } catch (ScriptExitException $ex) {
            $exitCode = $ex->exitCode;
            fwrite($this->stderr, $ex->getMessage() . \PHP_EOL);
        } catch (\Throwable $ex) {
            $exitCode = 1;
            fwrite($this->stderr, 'Error: ' . $ex->getMessage() . \PHP_EOL);
        } finally {
            $this->cleanup($exitCode);
        }

        return $exitCode;
    }
}

final class SyncTaskScript extends BaseScript
{
    protected function run(): int
    {
        fwrite($this->stdout, "Sync complete.\n");
        return 0;
    }
}

// In production PSR-1/PSR-4 projects, keep this CLI entrypoint in bin/sync-task.php separate from src/Cli/ classes.
if (\PHP_SAPI === 'cli' && realpath($_SERVER['SCRIPT_FILENAME'] ?? '') === __FILE__) {
    exit((new SyncTaskScript())->execute(array_slice($argv, 1)));
}
```

## Idiomatic Design Defaults

Apply these practical defaults alongside strict `phpstan` (level 8/max with `phpstan-strict-rules`), `psalm`, `phpcs`, `pint`, or `php-cs-fixer` checks.
Query `workflow_query_scars` with `language: "php"` for conditional runtime traps.

### Type Safety and Strict Semantics

- Start every PHP file with `declare(strict_types=1);` to reject silent caller-side scalar coercion.
- Use strict comparison operators (`===`, `!==`) for all scalar, object, and array comparisons.
- Pass `true` as the strict third argument on every `in_array()`, `array_search()`, and `array_keys()` call.
- Replace `switch` statements with PHP 8 `match` expressions for strict value dispatch without fallthrough.
- Check empty strings with `$val === ''` and empty arrays with `$arr === []` instead of `empty()`.
- Use `array_key_exists()` instead of `isset()` whenever an array key can legally store `null`.
- Use `str_contains()`, `str_starts_with()`, and `str_ends_with()` instead of testing `strpos()` truthiness.
- Model closed domain states with PHP 8.1 backed or unit `enum` types instead of raw string constants.

### Arrays, References, and Immutability

- Mutate arrays through key indexing (`$arr[$key] = ...`) or `array_map()` instead of `foreach ($arr as &$item)`.
- Call `unset($item)` immediately after any unavoidable reference `foreach` loop to detach the dangling alias.
- Reindex filtered lists with `array_values()` before returning JSON arrays or `list<T>` payloads.
- Use `array_replace()` instead of `array_merge()` when preserving numeric entity IDs with right-hand overrides.
- Mark value objects and DTOs as `final readonly class` and store only immutable nested fields inside them.
- Implement `__clone()` whenever cloning objects that hold nested mutable properties.
- Validate external integer strings with `filter_var($raw, FILTER_VALIDATE_INT)` instead of silent `(int)` or `intval()`.
- Avoid calling `extract()` on dynamic arrays and read explicit keys or typed DTO properties instead.

### Database Access and PDO Safety

- Configure every `PDO` connection with `ATTR_EMULATE_PREPARES => false` and `ATTR_ERRMODE => ERRMODE_EXCEPTION`.
- Set `ATTR_DEFAULT_FETCH_MODE => FETCH_ASSOC` on `PDO` connections to keep repository row shapes predictable.
- Include `charset=utf8mb4` directly inside every MySQL or MariaDB `PDO` DSN string.
- Bind `LIMIT` and `OFFSET` values explicitly with `$stmt->bindValue(':limit', $limit, PDO::PARAM_INT)`.
- Keep schema DDL and `TRUNCATE` outside `PDO::beginTransaction()` blocks on MySQL and MariaDB.
- Check `$pdo->inTransaction()` before calling `$pdo->rollBack()` inside `catch` blocks.
- Allowlist dynamic table names, column names, and sort directions against fixed maps before building SQL.
- Keep raw SQL queries inside repository classes and bind every user value as a prepared parameter.

### Security, Cryptography, and Serialization

- Serialize structured data as JSON with `JSON_THROW_ON_ERROR` and never pass untrusted bytes to `unserialize()`.
- Compare webhook HMAC digests, API keys, and CSRF tokens with constant-time `hash_equals()`.
- Generate tokens, nonces, and reset codes with `random_bytes()` or `random_int()`, never `mt_rand()` or `uniqid()`.
- Hash user credentials with `password_hash($pw, PASSWORD_DEFAULT)` and verify them with `password_verify()`.
- Escape HTML output with `htmlspecialchars($val, ENT_QUOTES | ENT_SUBSTITUTE, 'UTF-8')` or auto-escaping templates.
- Spawn external binaries with array-form `proc_open([$bin, $arg], ...)` or Symfony `Process` instead of shell strings.
- Validate file paths by rejecting `://` schemes and verifying `realpath()` stays inside the base directory.
- Rotate session IDs with `session_regenerate_id(true)` on login and set `httponly`, `secure`, `samesite`, and `use_strict_mode`.

### Timezones, Dates, and Precision Arithmetic

- Use `DateTimeImmutable` everywhere in domain models, parameters, and return types instead of mutable `DateTime`.
- Pass an explicit `new DateTimeZone('UTC')` when creating or parsing backend timestamps.
- Clamp month-end billing dates explicitly instead of calling `modify('+1 month')` on arbitrary days.
- Store monetary amounts in integer minor units or `bcmath` (`BcMath\Number`), never binary `float`.
- Use `intdiv()` for integer division and guard counters against `PHP_INT_MAX` float promotion.
- Pass `JSON_BIGINT_AS_STRING | JSON_THROW_ON_ERROR` when decoding JSON containing large 64-bit integer IDs.
- Cast empty JSON object maps explicitly with `new \stdClass()` or `(object) $map` inside `jsonSerialize()`.
- Use the spaceship operator (`<=>`) inside `usort()`, `uasort()`, and `uksort()` comparison callbacks.

### Strings, UTF-8, and Regular Expressions

- Use `mb_strlen()`, `mb_substr()`, and `mb_strtolower()` with `'UTF-8'` for international text processing.
- Use `ext-intl` `NumberFormatter` and `IntlDateFormatter` for per-user localization instead of process-wide `setlocale()`.
- Append the `/u` modifier to every `preg_*` pattern matching UTF-8 strings.
- Anchor whole-string regex validators with `\A...\z` or the `/D` modifier to reject trailing newlines.
- Check `preg_match() === false` and `preg_replace() === null` explicitly to catch PCRE backtrack limits.
- Use single-pass `strtr($subject, $pairs)` instead of `str_replace()` arrays for overlapping token maps.
- Guard `$input === ''` before calling `explode()` on optional delimited strings.
- Pass `true` as the strict second argument to `base64_decode($input, true)` and check `=== false`.

### I/O, Concurrency, and Long-Running Workers

- Call `clearstatcache(true, $path)` before re-checking `filesize()`, `filemtime()`, or `file_exists()` after writes.
- Write durable state files via same-directory temporary files, `fflush()`, `fsync()`, and atomic `rename()`.
- Open `flock()`-guarded files with `'c+'` mode and call `ftruncate()` only after acquiring `LOCK_EX`.
- Set explicit `CURLOPT_CONNECTTIMEOUT`, `CURLOPT_TIMEOUT`, and TLS verification options on every cURL handle.
- Release PHP session file locks early with `session_write_close()` or `['read_and_close' => true]`.
- Avoid `static` property caches for request state in FrankenPHP, RoadRunner, Swoole, or queue workers.
- Collect array chunks inside loops and flatten once afterward with `array_merge(...$chunks)`.
- Consume forward-only `Generator` and `iterable` parameters in one pass or require an `array`.

### Testing, Static Analysis, and Architecture

- Run `phpstan analyse --level=max` (or `psalm`) and `phpcs` or `pint` in fast local loops.
- Catch `\Throwable` at top-level HTTP, queue, and `BaseScript` boundaries and clean up inside `finally`.
- Avoid the `@` error-control operator and handle expected I/O failures through explicit checks or exceptions.
- Return integer exit codes from `BaseScript` classes and keep `exit()` strictly in `bin/` entrypoints.
- Mark classes `final` by default and favor constructor dependency injection over inheritance hierarchies.
- Use `static::` instead of `self::` in inheritable static factories when subclass late static binding applies.
- Annotate array shapes and collections in PHPDoc (`list<T>`, `array<string, T>`) for static analyzer precision.
- Isolate PHPUnit tests with SQLite `:memory:`, transaction rollbacks, and injected fake HTTP or clock adapters.

### Authoritative Lookup Resources

Use these permissive open-source references when checking PHP language semantics, security rules, and static analysis:

- [Official PHP Manual](https://www.php.net/manual/en/) (`CC-BY-3.0`): Core language reference covering types, arrays, references, PDO, DateTimeImmutable, PCRE, JSON, and migration appendices.
- [PHP Manual Security Guide](https://www.php.net/manual/en/security.php) (`CC-BY-3.0`): Official guidance on session management, password hashing, database queries, filesystem safety, and error reporting.
- [PHP Type Comparison Tables](https://www.php.net/manual/en/types.comparisons.php) (`CC-BY-3.0`): Authoritative matrix for `empty()`, `isset()`, loose `==`, and strict `===` semantics.
- [PHPStan Documentation](https://phpstan.org/user-guide/getting-started) (`MIT`): Rule levels, PHPDoc generics, array shapes, and baseline configuration for static analysis.
- [PHPStan Strict Rules](https://github.com/phpstan/phpstan-strict-rules) (`MIT`): Extra strict rules covering `empty()`, loose comparisons, strict function arguments, and loop variable safety.
- [Psalm Documentation](https://psalm.dev/docs/) (`MIT`): Type inference, immutability annotations, strictness levels, and issue reference documentation.
- [Psalm Security Analysis](https://psalm.dev/docs/security_analysis/) (`MIT`): Taint-analysis documentation for SQL, HTML, shell, file path, SSRF, and `unserialize()` sinks.
