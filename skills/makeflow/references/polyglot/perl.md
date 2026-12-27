# Polyglot Stack Guide: Perl

This guide covers detection markers, test and lint commands, smoke test templates, isolation rules, the testable script pattern, and Idiomatic Design Defaults for Perl.

## 1. Detection Markers

Look for these files when scanning a Perl distribution:

- `Makefile.PL`, `Build.PL`, `cpanfile`, `dist.ini`, `META.json`, `*.pl`, `*.pm`

## 2. Standard Commands

Run these commands inside the Perl distribution directory:

- Targeted Test: `prove -lv t/<test_file>.t` or `make test`
- Parallel Test: `prove -j<N> -l t/`
- Syntax Check: `perl -cw <file>`
- Format: `perltidy -b <file>`
- Lint: `perlcritic --severity 3 lib/`

## 3. Smoke Test Template

If no test exists, create `t/00-smoke.t`:

```perl
use strict;
use warnings;
use Test::More tests => 1;

ok(1, 'smoke test harness runs cleanly');
```

## 4. Test Database and File Isolation

Follow three isolation rules in Perl tests:

1. Use `DBD::SQLite` with `:memory:` for unit database tests.
2. Simulate SQL statements with `Test::MockDBI` when testing without a database server.
3. Create temporary test directories with `File::Temp` (`tempdir(CLEANUP => 1)`).

## Idiomatic Directory and Module Structure

- **Library and Domain Layer**: Place reusable `.pm` packages in `lib/` where `lib/Foo/Bar.pm` declares `package Foo::Bar;` and ends with a true value.
- **Executable Entrypoints and Controllers**: Place thin `.pl` CLI scripts in `bin/` or `script/`. Parse options and call `lib/` modules immediately.
- **Test Suite Placement and Naming**: Place `Test::More` or `Test2::V0` test scripts in `t/` with the `.t` extension for `prove -lv t/` execution.
- **Structural Anti-Patterns to Flag at Target 15**: Flag business logic inside `.pl` scripts, `.pm` files missing `use strict; use warnings;`, or `.pm` modules outside `lib/`.

## Code Documentation Standards and Tree Assembly

- **Project Convention Detection**: Inspect `Makefile.PL`, `cpanfile`, or `dist.ini` and existing `.pm` files for POD blocks at Target 15 (`SCAR-PROC-0159`).
- **Idiomatic Doc Comment Standard**: Write Plain Old Documentation using `=head1`, `=over`, `=item`, and `=cut` directives for public subroutines.
- **Documentation Tree Assembly Command**: Run `podchecker lib/` and `pod2html` to validate POD syntax and build the documentation tree.
- **Documentation Anti-Patterns to Flag at Target 40**: Flag unclosed `=over` blocks, missing `=cut` terminators, or `podchecker` syntax warnings.

## Testable Script Pattern (BaseScript)

Implement the `SCAR-ARCH-0005` Template Method lifecycle from [`14_design_patterns_and_architecture.md`](../14_design_patterns_and_architecture.md) in a reusable Perl `BaseScript` package.
This keeps CLI scripts unit-testable in-process under `prove` without calling `exit` inside business logic.

```perl
package BaseScript;
use v5.36;
use Getopt::Long qw(GetOptionsFromArray);
use Scalar::Util qw(blessed);

sub new ($class, %args) {
    return bless {
        stdin  => $args{stdin}  // \*STDIN,
        stdout => $args{stdout} // \*STDOUT,
        stderr => $args{stderr} // \*STDERR,
        opts   => {},
        args   => [],
    }, $class;
}

sub option_specs ($self) { return (); }

sub parse_args ($self, $argv) {
    my @copy = @{$argv};
    my %opts;
    my @specs = $self->option_specs();
    if (@specs) {
        GetOptionsFromArray(\@copy, \%opts, @specs)
            or die "Invalid CLI arguments\n";
    }
    $self->{opts} = \%opts;
    $self->{args} = \@copy;
    return;
}

sub setup ($self) { return; }

sub run ($self) { die "Subclasses must implement run()\n"; }

sub cleanup ($self, $exit_code) { return; }

sub execute ($self, %params) {
    $self->{stdin}  = $params{stdin}  if defined $params{stdin};
    $self->{stdout} = $params{stdout} if defined $params{stdout};
    $self->{stderr} = $params{stderr} if defined $params{stderr};
    my $argv = $params{args} // \@ARGV;

    my $exit_code = 0;
    my $ok = eval {
        $self->parse_args($argv);
        $self->setup();
        $exit_code = int($self->run() // 0);
        1;
    };
    if (!$ok) {
        my $err = $@ || "Unknown error\n";
        $exit_code = (blessed($err) && $err->can('exit_code')) ? int($err->exit_code) : 1;
        print {$self->{stderr}} "Error: $err";
    }
    my $cleanup_ok = eval { $self->cleanup($exit_code); 1 };
    if (!$cleanup_ok) {
        my $cleanup_err = $@ || "Unknown cleanup error\n";
        print {$self->{stderr}} "Cleanup error: $cleanup_err";
        $exit_code = 1 if $exit_code == 0;
    }
    return $exit_code;
}

package SyncTaskScript;
use v5.36;
use parent -norequire, 'BaseScript';

sub run ($self) {
    print {$self->{stdout}} "Sync complete.\n";
    return 0;
}

exit SyncTaskScript->new->execute(args => \@ARGV) unless caller;
1;
```

## Idiomatic Design Defaults

Apply these practical defaults alongside strict `perl -cw`, `perlcritic`, and `perltidy` checks.
Query `workflow_query_scars` with `language: "perl"` for conditional runtime traps.

### Pragmas, Scoping, and Context Discipline

- Start every Perl 5.36+ file with `use v5.36;` (or `use strict; use warnings;`) and lexical `my` variables.
- Declare `my` variables at the smallest block scope without trailing `if` or `unless` statement modifiers.
- Use `//` and `//=` for default fallback values so valid `0` and `""` inputs stay intact.
- Use `eq`, `ne`, `lt`, `gt`, and `cmp` for strings and `==`, `!=`, `<`, `>`, and `<=>` for numbers.
- Check scalar presence with `defined($val)` or `defined($val) && length($val)` instead of bare boolean `if ($val)`.
- Use `||`, `//`, and `&&` inside assignments and return expressions. Reserve `or` and `and` for control flow.
- Isolate `local` changes to punctuation variables like `$/` inside tight `do { local $/; ... }` blocks.
- Avoid leading-zero octal integer literals (`0123`) and use explicit `oct('0755')` for file mode masks.

### Subroutines, Signatures, and Return Values

- Unpack subroutine parameters with Perl 5.36 signatures or `my (...) = @_;` instead of mutating `$_[0]`.
- Return explicit references (`\@items`, `\%record`) for collections instead of context-sensitive `wantarray` branches.
- Return empty `return;` rather than `return undef;` so list-context callers never receive `(undef)`.
- Force scalar context with `scalar(fn())` whenever calling subroutines as values inside hash constructors.
- Avoid subroutine prototypes. Prefer inline `sort { compare($a, $b) } @list` blocks or `:prototype($$)` under `use v5.36;`.
- Use inline `sort { compare($a, $b) } @list` blocks instead of exporting unprototyped `$a`/`$b` comparators.
- Restrict `state` variables to immutable constants like compiled `qr//` patterns instead of mutable shared caches.
- Favor small single-purpose subroutines with explicit hashref options for functions taking more than three parameters.

### Data Structures, References, and Memory Safety

- Use `Scalar::Util::weaken()` on child-to-parent pointers and captured `$self` references inside stored closures.
- Clone nested hashrefs and arrayrefs with `Storable::dclone()` before mutating shared configuration payloads.
- Guard optional multi-level hashref lookups at each level or apply lexical `no autovivification;`.
- Remove hash keys with `delete $hash{$k}` and remove array elements with `splice(@arr, $i, 1)` or `grep`.
- Iterate hashes deterministically with `for my $k (sort keys %hash)` instead of stateful `each %hash` loops.
- Copy elements inside `for my $item (@$list)` before mutating, or use non-destructive `s///r` inside `map`.
- Prefer `List::Util` helpers (`first`, `any`, `all`, `sum0`, `uniq`) over hand-rolled aggregation loops.
- Inspect object identity with Perl `isa` or `Scalar::Util::blessed($obj) && $obj->isa(...)` instead of `ref($obj) eq`.

### Unicode, I/O Layers, and File Handling

- Pair `use utf8;` with `use open ':std', ':encoding(UTF-8)';` and explicit `Encode::decode` on `@ARGV` and `%ENV`.
- Always use three-argument `open my $fh, '<:encoding(UTF-8)', $path` with lexical filehandles.
- Prefer strict `:encoding(UTF-8)` over unvalidated `:utf8` on all external file and stream handles.
- Pass `Encode::FB_CROAK | Encode::LEAVE_SRC` to `Encode::decode` and `Encode::encode` on external bytes.
- Encode decoded text to UTF-8 octets before computing byte `length()`, cryptographic digests, or socket writes.
- Check `close($fh)` return values on every writable filehandle and piped handle to catch flush and pipe failures.
- Update durable state files atomically via same-directory `File::Temp`, `flush`, `close`, and `rename()`.
- Keep owning `File::Temp` and `File::Temp->newdir` objects alive in scope while using temporary paths.

### Regular Expressions and Text Processing

- Read `$1`, `$2`, and `%+` strictly inside `if ($str =~ /.../)` guards or list assignment captures.
- Anchor whole-string validation patterns with `\A` and `\z` instead of newline-permissive `^` and `$`.
- Escape interpolated literal variables with `\Q$var\E` (`quotemeta`) or use `index()` for plain substring checks.
- Add the `/a` modifier (`/\A\d+\z/a`) or explicit `[0-9]` ranges when validating ASCII numeric tokens.
- Reset `pos($str) = undef;` before starting any new scalar `/g` scan loop on `$str`.
- Precompile reusable patterns with `qr//` objects and avoid the stale-caching `/o` modifier.
- Eliminate nested overlapping quantifiers and use possessive quantifiers (`++`) or negated classes on untrusted input.
- Use `/x` with comments for complex regular expressions and `/r` for non-destructive substitutions.

### Error Handling, Signals, and Process Control

- Check block `eval { ...; 1 }` return truth before reading `$@`, or use `Try::Tiny` or `try`/`catch`.
- Check every system call return value before reading `$!` and copy `my $errno = $!;` immediately.
- Guard global `$SIG{__DIE__}` hooks with `return if $^S || !defined $^S;` to preserve caught `eval` blocks.
- Check `print` and `system` explicitly even when `use autodie;` is active in the current lexical scope.
- Decode wait status `$?` using `$? == -1`, `$? & 127`, and `$? >> 8` instead of comparing raw `$?`.
- Flush parent handles before `fork()` and terminate child workers with `POSIX::_exit($code)`.
- Keep `%SIG` handlers minimal by setting a shutdown flag and enable `STDOUT->autoflush(1)` for piped workers.
- Measure timeouts with `Time::HiRes::clock_gettime(CLOCK_MONOTONIC)` and format UTC dates with `Time::Piece::gmtime`.

### Databases, Serialization, and Security

- Connect `DBI` handles with `{ RaiseError => 1, PrintError => 0, AutoCommit => 1 }` and wrap multi-writes in transactions.
- Bind every runtime SQL value with `?` placeholders and validate dynamic table or column names against static allowlists.
- Open `DBI` connections after `fork()`, or set `$dbh->{InactiveDestroy} = 1` immediately in child processes.
- Replace magic single-diamond `<>` with double-diamond `<<>>` or explicit three-argument `open` on `@ARGV`.
- Spawn external commands with `system { $cmd[0] } @cmd` or `IPC::Run3` to bypass `/bin/sh` unconditionally.
- Deserialize untrusted payloads with `JSON::PP`, `Cpanel::JSON::XS`, or `YAML::XS` with `$YAML::XS::LoadBlessed = 0`.
- Coerce JSON numbers (`0 + $n`), strings (`"" . $s`), and booleans explicitly, and write `encode_json` octets to `:raw` handles.
- Generate tokens with `Crypt::URandom`, compare secrets in constant time, and enforce `Cwd::realpath` path containment.

### Object Orientation, Modules, and Testing

- Export library functions opt-in via `@EXPORT_OK` and `%EXPORT_TAGS` instead of polluting caller namespaces with `@EXPORT`.
- Use two-argument `bless $self, $class` (or `Moo` / Perl 5.38 `class`) so constructors support subclassing cleanly.
- Favor object composition and injected collaborators over deep inheritance hierarchies or mutable package globals.
- Keep `exit` out of `lib/*.pm` modules and return integer exit codes from `BaseScript` methods.
- Add only absolute `FindBin` paths to `@INC` and never push relative `.` directories into `@INC`.
- End every `Test::More` or `Test2::V0` file with `done_testing();` or an explicit `tests => N` plan.
- Scope `%ENV` and `@ARGV` test overrides with `local` and isolate temporary files via `File::Temp::tempdir(CLEANUP => 1)`.
- Run `perl -cw`, `perlcritic --severity 3 lib/`, `perltidy`, `podchecker lib/`, and `prove -lv t/` before commit.

### Authoritative Lookup Resources

Use these official Perl references, toolchain docs, and verified MIT community guide for lookup and verification:

- [Official Perl Documentation (`perldoc.perl.org`)](https://perldoc.perl.org/): Canonical lookup for Perl 5 core syntax, built-in functions, special variables, and core modules.
- [Official Perl Style Guide (`perlstyle`)](https://perldoc.perl.org/perlstyle): Core Perl formatting, indentation, naming, and layout guidelines.
- [Perl Unicode Introduction (`perlunicode`)](https://perldoc.perl.org/perlunicode): Canonical reference for `use utf8`, PerlIO `:encoding(UTF-8)` layers, and `Encode` boundaries.
- [Perl Security Guide (`perlsec`)](https://perldoc.perl.org/perlsec): Official guidance on taint mode, safe `open`, `@INC` hygiene, and subprocess handling.
- [Perl::Critic on MetaCPAN](https://metacpan.org/pod/Perl::Critic): Policy catalog and severity levels for static analysis coverage boundaries.
- [Perl::Tidy on MetaCPAN](https://metacpan.org/pod/Perl::Tidy): Canonical Perl code formatter options and configuration reference.
- [Test2::V0 on MetaCPAN](https://metacpan.org/pod/Test2::V0): Current Perl 5 unit testing bundle and assertion helpers for `prove`.
- [Writing More Secure Perl CGI Scripts (`eriksjolund`, MIT)](https://github.com/eriksjolund/writing-more-secure-perl-cgi-scripts): Permissive MIT security patterns covering tainting, IPC, and input handling.
