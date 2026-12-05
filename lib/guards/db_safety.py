"""Structured database connection-target extraction and safety evaluation (GH-384).

Parses database CLI flags, URIs, libpq strings, environment variables, and
inline scripts by syntax position. Ignores SQL queries and text payloads while
blocking live hosts and production databases.
"""

import ast
from dataclasses import dataclass
import os
import re
import shlex
import textwrap
from urllib.parse import parse_qs, urlparse

DB_TOOLS = (
    "psql",
    "pg_dump",
    "pg_restore",
    "mysql",
    "mysqldump",
    "mariadb",
    "mongo",
    "mongosh",
    "redis-cli",
    "sqlite3",
    "sqlcmd",
    "flyway",
    "liquibase",
    "alembic",
    "prisma",
    "goose",
    "dbmate",
)

PROD_TOKEN_RE = re.compile(
    r"(?:^|[^a-zA-Z0-9])(prod|production)(?:$|[^a-zA-Z0-9])",
    re.IGNORECASE,
)

URI_USERINFO_RE = re.compile(r"(://)[^/\s'\";@]+@")

HOST_VALUE_RE = re.compile(
    r"(?:"
    r"(?:^|\s)-(?:h|S)\s*['\"]?|"
    r"--host(?:=|\s+)['\"]?|"
    r"\b(?:DB_HOST|PGHOST|MYSQL_HOST|MARIADB_HOST|REDIS_HOST|MONGO_HOST|HOST)=['\"]?|"
    r"://|"
    r"@"
    r")([a-zA-Z0-9._-]+)",
    re.IGNORECASE,
)

QUOTED_ARG_PAT = r"(?:'[^']*'|\"(?:\\.|[^\"\\])*\")"

INLINE_QUERY_RE = re.compile(
    rf"(?:(?<=^)|(?<=\s))(?:-c|-e|--command|--execute|--eval)(?:=|\s*){QUOTED_ARG_PAT}",
    re.IGNORECASE,
)

SQLITE_CMD_RE = re.compile(
    rf"(\bsqlite3\b[^\n]*?\s){QUOTED_ARG_PAT}\s*$",
    re.IGNORECASE,
)

_DB_TOOLS_SET = frozenset(DB_TOOLS)

_DB_HOST_ENV_VARS = frozenset({
    "DB_HOST",
    "PGHOST",
    "MYSQL_HOST",
    "MARIADB_HOST",
    "REDIS_HOST",
    "MONGO_HOST",
    "HOST",
})

_DB_TARGET_ENV_VARS = frozenset({
    "DATABASE_URL",
    "PGDATABASE",
    "MYSQL_DATABASE",
    "MYSQL_DB",
    "MARIADB_DATABASE",
    "MONGO_URI",
    "MONGODB_URI",
    "REDIS_URL",
    "FLYWAY_URL",
    "GOOSE_DBSTRING",
    "SQLALCHEMY_DATABASE_URI",
    "DB_NAME",
    "DATABASE_NAME",
    "PGURI",
    "PGSERVICE",
})

_DB_TRIGGER_ENV_VARS = tuple(
    sorted((_DB_HOST_ENV_VARS - {"HOST"}) | _DB_TARGET_ENV_VARS)
)

_ENV_ASSIGN_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)=(.*)$", re.DOTALL)

_CONNINFO_KV_RE = re.compile(
    r"(?:^|\s)(host|hostaddr|dbname|database|server)\s*=\s*(?:'([^']*)'|\"([^\"]*)\"|(\S+))",
    re.IGNORECASE,
)

_SHELL_KEYWORDS = frozenset({
    "(",
    "{",
    "}",
    ")",
    "!",
    "if",
    "then",
    "elif",
    "else",
    "do",
    "while",
    "until",
})

_ENV_EXPORT_BUILTINS = frozenset({"export", "declare", "typeset", "local"})

_SQLITE_ONE_ARG_FLAGS = frozenset({
    "-cmd",
    "-init",
    "-separator",
    "-newline",
    "-nullvalue",
    "-mmap",
    "-nonce",
    "-vfs",
    "-pagesize",
    "-maxsize",
})

_SQLITE_TWO_ARG_FLAGS = frozenset({"-lookaside", "-pagecache"})

_PSQL_SKIP_SHORT_FLAGS = frozenset({
    "-c",
    "-f",
    "-v",
    "-o",
    "-L",
    "-P",
    "-F",
    "-R",
    "-T",
    "-U",
    "-p",
})

_PSQL_SKIP_LONG_FLAGS = frozenset({
    "--command",
    "--file",
    "--set",
    "--variable",
    "--output",
    "--log-file",
    "--pset",
    "--field-separator",
    "--record-separator",
    "--table-attr",
    "--username",
    "--port",
})

_PG_DUMP_RESTORE_SKIP_SHORT_FLAGS = frozenset({
    "-f",
    "-F",
    "-j",
    "-n",
    "-N",
    "-t",
    "-T",
    "-U",
    "-p",
    "-E",
    "-S",
    "-Z",
})

_PG_DUMP_RESTORE_SKIP_LONG_FLAGS = frozenset({
    "--file",
    "--format",
    "--jobs",
    "--schema",
    "--exclude-schema",
    "--table",
    "--exclude-table",
    "--username",
    "--port",
    "--encoding",
    "--superuser",
    "--compress",
    "--role",
})

_MYSQL_SKIP_SHORT_FLAGS = frozenset({"-e", "-u", "-P"})

_MYSQLDUMP_SKIP_SHORT_FLAGS = frozenset({"-u", "-P", "-r"})

_MYSQL_SKIP_LONG_FLAGS = frozenset({
    "--execute",
    "--user",
    "--password",
    "--port",
    "--defaults-file",
    "--defaults-extra-file",
    "--default-character-set",
    "--result-file",
    "--init-command",
    "--protocol",
    "--ssl-ca",
})

_MONGO_SKIP_FLAGS = frozenset({
    "-e",
    "--eval",
    "-u",
    "--username",
    "-p",
    "--password",
    "--port",
    "--authenticationDatabase",
    "--authenticationMechanism",
    "-f",
    "--file",
    "--tlsCAFile",
})

_REDIS_SKIP_FLAGS = frozenset({
    "-p",
    "-a",
    "--pass",
    "--user",
    "-n",
    "-r",
    "-i",
    "--cacert",
    "--cert",
    "--key",
})

_SQLCMD_SKIP_FLAGS = frozenset({
    "-Q",
    "-q",
    "-U",
    "-P",
    "-i",
    "-o",
    "-v",
    "-l",
    "-t",
    "-s",
    "-w",
})

_MIGRATION_TOOLS = frozenset({
    "flyway",
    "liquibase",
    "alembic",
    "prisma",
    "goose",
    "dbmate",
})

_MIGRATION_URL_FLAGS = frozenset({"--url", "-url", "--database-url", "-u"})

_MIGRATION_SKIP_FLAGS = frozenset({
    "-m",
    "--message",
    "-c",
    "--config",
    "-n",
    "--name",
    "--schema",
    "--dir",
    "-dir",
    "-d",
    "-table",
    "--table",
})

_PYTHON_EXE_RE = re.compile(r"^python(?:\d+(?:\.\d+)*)?$", re.IGNORECASE)

_SHELL_INTERPRETERS = frozenset({"sh", "bash", "zsh", "dash", "ksh"})

_OTHER_SCRIPT_INTERPRETERS = frozenset({"node", "ruby", "perl", "php"})

_PYTHON_ONE_ARG_FLAGS = frozenset({"-W", "-X", "-m", "-Q"})

_PYTHON_DB_CONNECT_FUNCS = frozenset({
    "connect",
    "create_engine",
    "create_async_engine",
    "from_url",
    "MongoClient",
    "AsyncIOMotorClient",
    "Redis",
    "StrictRedis",
})

_PYTHON_SUBPROCESS_FUNCS = frozenset({
    "subprocess.run",
    "subprocess.Popen",
    "subprocess.call",
    "subprocess.check_call",
    "subprocess.check_output",
    "os.system",
    "os.popen",
})

_PYTHON_PATH_JOIN_FUNCS = frozenset({
    "os.path.join",
    "path.join",
    "join",
    "Path",
    "pathlib.Path",
    "PurePath",
    "pathlib.PurePath",
    "PosixPath",
    "pathlib.PosixPath",
    "PurePosixPath",
    "pathlib.PurePosixPath",
})

_PYTHON_PATH_UNARY_FUNCS = frozenset({
    "str",
    "os.path.expanduser",
    "os.path.abspath",
    "os.path.realpath",
    "os.path.normpath",
    "expanduser",
    "abspath",
    "realpath",
    "normpath",
})

_PYTHON_PATH_METHODS = frozenset({
    "resolve",
    "expanduser",
    "absolute",
    "as_posix",
})

_DB_SCHEME_URI_RE = re.compile(
    r"\b(?:postgres(?:ql)?|mysql|mariadb|mongodb(?:\+srv)?|rediss?|sqlite)://[^\s'\"]+",
    re.IGNORECASE,
)

_PYTHON_DB_HINT_RE = re.compile(
    r"\b(?:psycopg2?|pymysql|pymongo|asyncpg|sqlalchemy|create_engine|"
    r"MongoClient|AsyncIOMotorClient|StrictRedis|Redis|subprocess)\b|"
    r"\b(?:connect|system|popen)\s*\(|"
    r"\b(?:postgres(?:ql)?|mysql|mariadb|mongodb(?:\+srv)?|rediss?|sqlite)://",
    re.IGNORECASE,
)

_FALLBACK_PY_CONNECT_RE = re.compile(
    r"\b(?:connect|create_engine|from_url|MongoClient|Redis)\s*\("
    r"[^)\n]*?(?:(?:database|dbname|db|dsn|url|uri|host|hostname)\s*=\s*)?"
    r"(?:'([^']*)'|\"([^\"]*)\")",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class DatabaseTargets:
  """Parsed connection targets extracted from a shell subcommand.

  Attributes:
    hosts: Extracted hostnames or server identifiers.
    databases: Extracted database names, SQLite file paths, or URI paths.
    nested_commands: Nested shell commands extracted from subprocess calls.
    fallback_text: Raw subcommand text when tokenization failed closed.
    parse_failed: True when shell quoting failed and fallback rules apply.
  """

  hosts: tuple
  databases: tuple
  nested_commands: tuple = ()
  fallback_text: str = ""
  parse_failed: bool = False


def is_database_command(cmd):
  """Checks whether a shell command invokes a known database tool or DB env var.

  Args:
    cmd: Raw shell command string.

  Returns:
    True when the command references a database CLI tool or database variable.
  """
  for env_var in _DB_TRIGGER_ENV_VARS:
    if re.search(rf"(?:^|[^a-zA-Z0-9_]){env_var}(?:$|[^a-zA-Z0-9_])", cmd):
      return True
  for tool in DB_TOOLS:
    if re.search(
        rf"(?:^|[^a-zA-Z0-9_-]){re.escape(tool)}(?:$|[^a-zA-Z0-9_-])", cmd
    ):
      return True
  return False


def _contains_identifier(text, name):
  sep = r"[^a-zA-Z0-9_-]"
  pattern = rf"(?:^|{sep}){re.escape(name)}(?:$|{sep})"
  return re.search(pattern, text, re.IGNORECASE) is not None


def _strip_identifier(text, name):
  pattern = (
      rf"(?i)(?:(?<=^)|(?<=[^a-zA-Z0-9_-])){re.escape(name)}(?=$|[^a-zA-Z0-9_-])"
  )
  return re.sub(pattern, " ", text)


def _has_prod_host_token(text):
  for match in HOST_VALUE_RE.finditer(text):
    if PROD_TOKEN_RE.search(match.group(1)):
      return True
  return False


def _classify_malformed_uri(val, hosts, databases):
  """Safely extracts host/path segments from malformed bracketed URIs."""
  cleaned = URI_USERINFO_RE.sub(r"\1", val)
  if "://" in cleaned:
    scheme, remainder = cleaned.split("://", 1)
    remainder = remainder.split("?", 1)[0].split("#", 1)[0]
    parts = remainder.split("/", 1)
    authority = parts[0].rsplit("@", 1)[-1].strip("[]")
    path = parts[1].strip("[]") if len(parts) > 1 else ""
    if scheme.lower() in ("file", "sqlite"):
      if authority and authority.lower() != "localhost":
        databases.append(authority)
      if path:
        databases.append(path)
    else:
      if authority:
        hosts.append(authority.split(":", 1)[0])
      if path:
        databases.append(path)
    return
  body = cleaned[5:] if cleaned.lower().startswith("file:") else cleaned
  stripped = body.split("?", 1)[0].strip("[]")
  if stripped:
    databases.append(stripped)


def _classify_target_value(value, hosts, databases):
  """Classifies a connection target string into host and database targets."""
  if not value:
    return
  val = value.strip()
  if not val:
    return

  lower = val.lower()
  if lower.startswith("jdbc:"):
    val = val[5:]
    lower = val.lower()

  if lower.startswith("file:"):
    try:
      parsed = urlparse(val)
    except ValueError:
      _classify_malformed_uri(val, hosts, databases)
      return
    if parsed.netloc and parsed.netloc.lower() != "localhost":
      hosts.append(parsed.netloc)
    if parsed.path:
      databases.append(parsed.path)
    return

  if "://" in val:
    clean_uri = URI_USERINFO_RE.sub(r"\1", val)
    try:
      parsed = urlparse(clean_uri)
    except ValueError:
      _classify_malformed_uri(val, hosts, databases)
      return
    if parsed.netloc:
      for segment in parsed.netloc.split(","):
        host_part = segment.rsplit("@", 1)[-1].strip()
        if host_part.startswith("["):
          host_name = host_part.split("]", 1)[0].lstrip("[")
        else:
          host_name = host_part.split(":", 1)[0]
        if host_name:
          hosts.append(host_name)
    db_path = parsed.path.lstrip("/")
    if db_path:
      databases.append(db_path)
    if parsed.query:
      params = parse_qs(parsed.query)
      for h_key in ("host", "hostaddr"):
        for item in params.get(h_key, ()):
          if item:
            hosts.append(item)
      for d_key in ("dbname", "database"):
        for item in params.get(d_key, ()):
          if item:
            databases.append(item)
    return

  conninfo_matches = list(_CONNINFO_KV_RE.finditer(val))
  if conninfo_matches:
    for match in conninfo_matches:
      key = match.group(1).lower()
      extracted = match.group(2) or match.group(3) or match.group(4) or ""
      if not extracted:
        continue
      if key in ("host", "hostaddr", "server"):
        hosts.append(extracted)
      else:
        databases.append(extracted)
    return

  databases.append(val)


def _record_env_assignment(tok, hosts, databases):
  """Records a recognized DB host or target env assignment token."""
  match = _ENV_ASSIGN_RE.match(tok)
  if not match:
    return False
  key, val = match.group(1), match.group(2)
  if key in _DB_HOST_ENV_VARS:
    hosts.append(val)
  elif key in _DB_TARGET_ENV_VARS:
    _classify_target_value(val, hosts, databases)
  return True


def _extract_leading_env_targets(tokens, hosts, databases):
  """Extracts DB host and target env vars across export and shell wrappers."""
  idx = 0
  n = len(tokens)
  while idx < n:
    tok = tokens[idx]
    if tok in _SHELL_KEYWORDS:
      idx += 1
      continue
    if _record_env_assignment(tok, hosts, databases):
      idx += 1
      continue
    exe = os.path.basename(tok)
    if exe in _ENV_EXPORT_BUILTINS:
      idx += 1
      while idx < n:
        arg = tokens[idx]
        if arg == "--":
          idx += 1
          continue
        if arg.startswith("-"):
          idx += 1
          continue
        _record_env_assignment(arg, hosts, databases)
        idx += 1
      break
    if exe == "env":
      idx += 1
      while idx < n and tokens[idx].startswith("-"):
        flag = tokens[idx]
        if flag == "--":
          idx += 1
          break
        if flag in {"-u", "-C", "--unset", "--chdir"}:
          idx += 2
        else:
          idx += 1
      continue
    if exe in {"command", "builtin", "exec", "nohup", "time"}:
      idx += 1
      while idx < n and tokens[idx].startswith("-"):
        flag = tokens[idx]
        if flag == "--":
          idx += 1
          break
        idx += 1
      continue
    if exe == "sudo":
      idx += 1
      while idx < n and tokens[idx].startswith("-"):
        flag = tokens[idx]
        if flag == "--":
          idx += 1
          break
        if flag in {"-u", "-g", "-C", "-D", "-h", "-p", "-r", "-t", "-T", "-U"}:
          idx += 2
        else:
          idx += 1
      continue
    if exe == "timeout":
      idx += 1
      while idx < n and tokens[idx].startswith("-"):
        flag = tokens[idx]
        if flag == "--":
          idx += 1
          break
        if flag in {"-k", "-s", "--kill-after", "--signal"}:
          idx += 2
        else:
          idx += 1
      if idx < n:
        idx += 1
      continue
    if exe == "nice":
      idx += 1
      while idx < n and tokens[idx].startswith("-"):
        flag = tokens[idx]
        if flag == "--":
          idx += 1
          break
        if flag in {"-n", "--adjustment"}:
          idx += 2
        else:
          idx += 1
      continue
    if exe == "xargs":
      idx += 1
      while idx < n and tokens[idx].startswith("-"):
        flag = tokens[idx]
        if flag == "--":
          idx += 1
          break
        if flag in {"-n", "-L", "-s", "-P", "-I", "-d", "-E", "-a"}:
          idx += 2
        else:
          idx += 1
      continue
    break


def _normalize_sqlite_flag(tok):
  """Normalizes double-dash SQLite option names to their single-dash form."""
  if tok.startswith("--") and len(tok) > 2:
    return tok[1:]
  return tok


def _parse_sqlite_args(args, hosts, databases):
  """Extracts the database path positional argument from sqlite3 arguments."""
  idx = 0
  n = len(args)
  after_dd = False
  positionals = []
  while idx < n:
    tok = args[idx]
    if not after_dd:
      if tok == "--":
        after_dd = True
        idx += 1
        continue
      norm = _normalize_sqlite_flag(tok)
      if norm in _SQLITE_TWO_ARG_FLAGS:
        idx += 3
        continue
      if norm in _SQLITE_ONE_ARG_FLAGS:
        idx += 2
        continue
      if tok.startswith("-") and tok != "-":
        idx += 1
        continue
    positionals.append(tok)
    idx += 1
  if positionals:
    _classify_target_value(positionals[0], hosts, databases)


def _parse_postgres_args(exe, args, hosts, databases):
  """Extracts host and database targets from psql, pg_dump, or pg_restore."""
  skip_short = (
      _PSQL_SKIP_SHORT_FLAGS
      if exe == "psql"
      else _PG_DUMP_RESTORE_SKIP_SHORT_FLAGS
  )
  skip_long = (
      _PSQL_SKIP_LONG_FLAGS
      if exe == "psql"
      else _PG_DUMP_RESTORE_SKIP_LONG_FLAGS
  )
  idx = 0
  n = len(args)
  after_dd = False
  positionals = []
  while idx < n:
    tok = args[idx]
    if not after_dd:
      if tok == "--":
        after_dd = True
        idx += 1
        continue
      if tok in ("-h", "--host"):
        if idx + 1 < n:
          hosts.append(args[idx + 1])
        idx += 2
        continue
      if tok.startswith("--host="):
        hosts.append(tok.split("=", 1)[1])
        idx += 1
        continue
      if tok.startswith("-h") and len(tok) > 2:
        hosts.append(tok[2:])
        idx += 1
        continue
      if tok in ("-d", "--dbname"):
        if idx + 1 < n:
          _classify_target_value(args[idx + 1], hosts, databases)
        idx += 2
        continue
      if tok.startswith("--dbname="):
        _classify_target_value(tok.split("=", 1)[1], hosts, databases)
        idx += 1
        continue
      if tok.startswith("-d") and len(tok) > 2:
        _classify_target_value(tok[2:], hosts, databases)
        idx += 1
        continue
      if tok in skip_short or tok in skip_long:
        idx += 2
        continue
      if tok.startswith("--") and "=" in tok:
        idx += 1
        continue
      if tok.startswith("-") and len(tok) > 2 and tok[:2] in skip_short:
        idx += 1
        continue
      if tok.startswith("-") and tok != "-":
        idx += 1
        continue
    positionals.append(tok)
    idx += 1

  if exe in ("psql", "pg_dump") and positionals:
    _classify_target_value(positionals[0], hosts, databases)


def _parse_mysql_args(exe, args, hosts, databases):
  """Extracts host and database targets from mysql, mariadb, or mysqldump."""
  skip_short = (
      _MYSQLDUMP_SKIP_SHORT_FLAGS
      if exe == "mysqldump"
      else _MYSQL_SKIP_SHORT_FLAGS
  )
  idx = 0
  n = len(args)
  after_dd = False
  all_pos_are_dbs = False
  positionals = []
  while idx < n:
    tok = args[idx]
    if not after_dd:
      if tok == "--":
        after_dd = True
        idx += 1
        continue
      if tok in ("-h", "--host", "-S", "--socket"):
        if idx + 1 < n:
          hosts.append(args[idx + 1])
        idx += 2
        continue
      if tok.startswith("--host=") or tok.startswith("--socket="):
        hosts.append(tok.split("=", 1)[1])
        idx += 1
        continue
      if (tok.startswith("-h") or tok.startswith("-S")) and len(tok) > 2:
        hosts.append(tok[2:])
        idx += 1
        continue
      if tok in ("-D", "--database"):
        if idx + 1 < n:
          _classify_target_value(args[idx + 1], hosts, databases)
        idx += 2
        continue
      if tok.startswith("--database="):
        _classify_target_value(tok.split("=", 1)[1], hosts, databases)
        idx += 1
        continue
      if tok.startswith("-D") and len(tok) > 2:
        _classify_target_value(tok[2:], hosts, databases)
        idx += 1
        continue
      if exe == "mysqldump" and tok in ("-B", "--databases"):
        all_pos_are_dbs = True
        idx += 1
        continue
      if tok in skip_short or tok in _MYSQL_SKIP_LONG_FLAGS:
        idx += 2
        continue
      if tok.startswith("--") and "=" in tok:
        idx += 1
        continue
      if tok.startswith("-") and len(tok) > 1:
        idx += 1
        continue
    positionals.append(tok)
    idx += 1

  if all_pos_are_dbs:
    for pos in positionals:
      _classify_target_value(pos, hosts, databases)
  elif positionals:
    _classify_target_value(positionals[0], hosts, databases)


def _parse_mongo_args(args, hosts, databases):
  """Extracts host and database targets from mongo or mongosh arguments."""
  idx = 0
  n = len(args)
  after_dd = False
  positionals = []
  while idx < n:
    tok = args[idx]
    if not after_dd:
      if tok == "--":
        after_dd = True
        idx += 1
        continue
      if tok == "--host":
        if idx + 1 < n:
          hosts.append(args[idx + 1])
        idx += 2
        continue
      if tok.startswith("--host="):
        hosts.append(tok.split("=", 1)[1])
        idx += 1
        continue
      if tok in _MONGO_SKIP_FLAGS:
        idx += 2
        continue
      if tok.startswith("--") and "=" in tok:
        idx += 1
        continue
      if tok.startswith("-") and tok != "-":
        idx += 1
        continue
    positionals.append(tok)
    idx += 1
  if positionals:
    _classify_target_value(positionals[0], hosts, databases)


def _parse_redis_args(args, hosts, databases):
  """Extracts host, socket, and URI targets from redis-cli arguments."""
  idx = 0
  n = len(args)
  while idx < n:
    tok = args[idx]
    if tok == "--":
      break
    if tok in ("-h", "-s"):
      if idx + 1 < n:
        hosts.append(args[idx + 1])
      idx += 2
      continue
    if (tok.startswith("-h") or tok.startswith("-s")) and len(tok) > 2:
      hosts.append(tok[2:])
      idx += 1
      continue
    if tok == "-u":
      if idx + 1 < n:
        _classify_target_value(args[idx + 1], hosts, databases)
      idx += 2
      continue
    if tok.startswith("-u") and len(tok) > 2:
      _classify_target_value(tok[2:], hosts, databases)
      idx += 1
      continue
    if tok in _REDIS_SKIP_FLAGS:
      idx += 2
      continue
    if tok.startswith("-"):
      idx += 1
      continue
    break


def _parse_sqlcmd_args(args, hosts, databases):
  """Extracts server and database targets from sqlcmd arguments."""
  idx = 0
  n = len(args)
  while idx < n:
    tok = args[idx]
    if tok in ("-S", "--server"):
      if idx + 1 < n:
        hosts.append(args[idx + 1])
      idx += 2
      continue
    if tok.startswith("--server="):
      hosts.append(tok.split("=", 1)[1])
      idx += 1
      continue
    if tok.startswith("-S") and len(tok) > 2:
      hosts.append(tok[2:])
      idx += 1
      continue
    if tok in ("-d", "--database"):
      if idx + 1 < n:
        _classify_target_value(args[idx + 1], hosts, databases)
      idx += 2
      continue
    if tok.startswith("--database="):
      _classify_target_value(tok.split("=", 1)[1], hosts, databases)
      idx += 1
      continue
    if tok.startswith("-d") and len(tok) > 2:
      _classify_target_value(tok[2:], hosts, databases)
      idx += 1
      continue
    if tok in _SQLCMD_SKIP_FLAGS:
      idx += 2
      continue
    idx += 1


def _parse_migration_args(exe, args, hosts, databases):
  """Extracts URL, connection-string, and goose dbstring targets from migration CLIs."""
  idx = 0
  n = len(args)
  positionals = []
  while idx < n:
    tok = args[idx]
    if tok in _MIGRATION_URL_FLAGS:
      if idx + 1 < n:
        _classify_target_value(args[idx + 1], hosts, databases)
      idx += 2
      continue
    if any(tok.startswith(flag + "=") for flag in _MIGRATION_URL_FLAGS):
      _classify_target_value(tok.split("=", 1)[1], hosts, databases)
      idx += 1
      continue
    if tok in _MIGRATION_SKIP_FLAGS:
      idx += 2
      continue
    if tok.startswith("-") and "=" in tok:
      key, val = tok.split("=", 1)
      if key.lower() in ("-url", "--url", "--database-url"):
        _classify_target_value(val, hosts, databases)
      idx += 1
      continue
    if tok.startswith("-"):
      idx += 1
      continue
    positionals.append(tok)
    if "://" in tok or _CONNINFO_KV_RE.search(tok):
      _classify_target_value(tok, hosts, databases)
    idx += 1

  if exe == "goose" and len(positionals) >= 2:
    _classify_target_value(positionals[1], hosts, databases)


def _dotted_attr_name(node):
  """Returns a dotted attribute name (such as ``sqlite3.connect``) or None."""
  parts = []
  cur = node
  while isinstance(cur, ast.Attribute):
    parts.append(cur.attr)
    cur = cur.value
  if isinstance(cur, ast.Name):
    parts.append(cur.id)
    parts.reverse()
    return ".".join(parts)
  return None


def _collect_import_aliases(tree):
  """Collects module and symbol import aliases from a Python AST."""
  module_aliases = {}
  func_aliases = {}
  for node in ast.walk(tree):
    if isinstance(node, ast.Import):
      for alias in node.names:
        bound = alias.asname or alias.name
        module_aliases[bound] = alias.name
    elif isinstance(node, ast.ImportFrom) and node.module:
      for alias in node.names:
        bound = alias.asname or alias.name
        func_aliases[bound] = f"{node.module}.{alias.name}"
  return module_aliases, func_aliases


def _canonicalize_call_name(call_name, module_aliases, func_aliases):
  """Resolves an AST call name through collected import aliases."""
  if not call_name:
    return None
  if call_name in func_aliases:
    return func_aliases[call_name]
  if "." in call_name:
    head, tail = call_name.split(".", 1)
    if head in module_aliases:
      return f"{module_aliases[head]}.{tail}"
    if head in func_aliases:
      return f"{func_aliases[head]}.{tail}"
  return call_name


def _resolve_ast_strings(node, str_vars, module_aliases, func_aliases):
  """Resolves a Python AST expression into a list of candidate strings."""
  if isinstance(node, ast.Constant) and isinstance(node.value, str):
    return [node.value]
  if isinstance(node, ast.Name):
    return list(str_vars.get(node.id, ()))
  if isinstance(node, ast.JoinedStr):
    results = [""]
    for part in node.values:
      if isinstance(part, ast.Constant) and isinstance(part.value, str):
        results = [r + part.value for r in results]
      elif isinstance(part, ast.FormattedValue):
        cands = _resolve_ast_strings(
            part.value, str_vars, module_aliases, func_aliases
        )
        cands = cands or ["_"]
        results = [r + c for r in results for c in cands][:8]
    return [r for r in results if r]
  if isinstance(node, ast.BinOp):
    left_vals = _resolve_ast_strings(
        node.left, str_vars, module_aliases, func_aliases
    )
    right_vals = _resolve_ast_strings(
        node.right, str_vars, module_aliases, func_aliases
    )
    if isinstance(node.op, ast.Add):
      if left_vals and right_vals:
        return [lv + rv for lv in left_vals for rv in right_vals][:8]
      if left_vals:
        return [lv + "_" for lv in left_vals]
      if right_vals:
        return ["_" + rv for rv in right_vals]
    if isinstance(node.op, ast.Div):
      left_eff = left_vals or [""]
      right_eff = right_vals or [""]
      joined = []
      for lv in left_eff:
        for rv in right_eff:
          parts = [p for p in (lv, rv) if p]
          if parts:
            joined.append("/".join(parts))
      return joined[:8]
  if isinstance(node, ast.Call):
    if (
        isinstance(node.func, ast.Attribute)
        and node.func.attr in _PYTHON_PATH_METHODS
        and not node.args
    ):
      return _resolve_ast_strings(
          node.func.value, str_vars, module_aliases, func_aliases
      )
    raw_name = _dotted_attr_name(node.func)
    call_name = _canonicalize_call_name(raw_name, module_aliases, func_aliases)
    if call_name in _PYTHON_PATH_UNARY_FUNCS and node.args:
      return _resolve_ast_strings(
          node.args[0], str_vars, module_aliases, func_aliases
      )
    if call_name in _PYTHON_PATH_JOIN_FUNCS and node.args:
      results = [[]]
      for arg in node.args:
        cands = _resolve_ast_strings(
            arg, str_vars, module_aliases, func_aliases
        )
        cands = cands or ["_"]
        results = [r + [c] for r in results for c in cands][:8]
      return ["/".join(parts) for parts in results if parts]
  return []


def _append_unique(mapping, key, values):
  """Appends candidate string values without overwriting earlier assignments."""
  bucket = mapping.setdefault(key, [])
  for val in values:
    if val not in bucket:
      bucket.append(val)


def _expand_ast_cmd_list(elts, str_vars, module_aliases, func_aliases):
  """Expands a Python AST list/tuple of subprocess args into candidate commands."""
  combos = [[]]
  for elt in elts:
    cands = _resolve_ast_strings(elt, str_vars, module_aliases, func_aliases)
    if not cands:
      continue
    combos = [prev + [c] for prev in combos for c in cands][:8]
  return [shlex.join(parts) for parts in combos if parts]


def _extract_python_code_targets(code, hosts, databases, nested_commands):
  """Extracts DB connection targets and nested commands from Python source."""
  try:
    tree = ast.parse(code)
  except SyntaxError:
    found_any = False
    for match in _FALLBACK_PY_CONNECT_RE.finditer(code):
      val = match.group(1) if match.group(1) is not None else match.group(2)
      if val:
        _classify_target_value(val, hosts, databases)
        found_any = True
    for uri_match in _DB_SCHEME_URI_RE.finditer(code):
      _classify_target_value(uri_match.group(0), hosts, databases)
      found_any = True
    return not found_any and bool(re.search(r"\bconnect\s*\(", code))

  module_aliases, func_aliases = _collect_import_aliases(tree)
  str_vars = {}
  list_vars = {}
  for node in ast.walk(tree):
    if isinstance(node, ast.Assign):
      if isinstance(node.value, (ast.List, ast.Tuple)):
        expanded_cmds = _expand_ast_cmd_list(
            node.value.elts, str_vars, module_aliases, func_aliases
        )
        if expanded_cmds:
          for target in node.targets:
            if isinstance(target, ast.Name):
              _append_unique(list_vars, target.id, expanded_cmds)
      else:
        vals = _resolve_ast_strings(
            node.value, str_vars, module_aliases, func_aliases
        )
        if vals:
          for target in node.targets:
            if isinstance(target, ast.Name):
              _append_unique(str_vars, target.id, vals)
    elif isinstance(node, ast.AnnAssign) and node.value is not None:
      if isinstance(node.target, ast.Name):
        if isinstance(node.value, (ast.List, ast.Tuple)):
          expanded_cmds = _expand_ast_cmd_list(
              node.value.elts, str_vars, module_aliases, func_aliases
          )
          if expanded_cmds:
            _append_unique(list_vars, node.target.id, expanded_cmds)
        else:
          vals = _resolve_ast_strings(
              node.value, str_vars, module_aliases, func_aliases
          )
          if vals:
            _append_unique(str_vars, node.target.id, vals)

  for node in ast.walk(tree):
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
      for uri_match in _DB_SCHEME_URI_RE.finditer(node.value):
        _classify_target_value(uri_match.group(0), hosts, databases)
      continue

    if not isinstance(node, ast.Call):
      continue

    raw_name = _dotted_attr_name(node.func)
    call_name = _canonicalize_call_name(raw_name, module_aliases, func_aliases)
    if not call_name:
      continue
    leaf_name = call_name.rsplit(".", 1)[-1]

    if leaf_name in _PYTHON_DB_CONNECT_FUNCS:
      if node.args:
        arg0_vals = _resolve_ast_strings(
            node.args[0], str_vars, module_aliases, func_aliases
        )
        for arg0 in arg0_vals:
          if len(node.args) >= 4 and "://" not in arg0 and "=" not in arg0:
            hosts.append(arg0)
          else:
            _classify_target_value(arg0, hosts, databases)
      if len(node.args) >= 4:
        for arg3 in _resolve_ast_strings(
            node.args[3], str_vars, module_aliases, func_aliases
        ):
          _classify_target_value(arg3, hosts, databases)
      for kw in node.keywords:
        if not kw.arg:
          continue
        kw_key = kw.arg.lower()
        kw_vals = _resolve_ast_strings(
            kw.value, str_vars, module_aliases, func_aliases
        )
        for kw_val in kw_vals:
          if kw_key in ("host", "hostname", "server"):
            hosts.append(kw_val)
          elif kw_key in (
              "database",
              "dbname",
              "db",
              "dsn",
              "url",
              "uri",
              "conninfo",
          ):
            _classify_target_value(kw_val, hosts, databases)
    elif call_name in _PYTHON_SUBPROCESS_FUNCS and node.args:
      first_arg = node.args[0]
      if isinstance(first_arg, (ast.List, ast.Tuple)):
        nested_commands.extend(
            _expand_ast_cmd_list(
                first_arg.elts, str_vars, module_aliases, func_aliases
            )
        )
      else:
        if isinstance(first_arg, ast.Name) and first_arg.id in list_vars:
          nested_commands.extend(list_vars[first_arg.id])
        for cmd_str in _resolve_ast_strings(
            first_arg, str_vars, module_aliases, func_aliases
        ):
          nested_commands.append(cmd_str)

  return False


def _extract_python_inline_code(args):
  """Extracts the inline code string passed via ``-c`` to a Python interpreter."""
  idx = 0
  n = len(args)
  while idx < n:
    tok = args[idx]
    if tok == "--" or tok == "-":
      break
    if tok == "-c":
      return args[idx + 1] if idx + 1 < n else ""
    if tok.startswith("-c") and len(tok) > 2:
      return tok[2:]
    if tok in _PYTHON_ONE_ARG_FLAGS:
      idx += 2
      continue
    if tok.startswith("-"):
      idx += 1
      continue
    break
  return None


def _extract_other_script_targets(snippet, hosts, databases):
  """Extracts connection literals and DB URIs from non-Python script snippets."""
  for match in _FALLBACK_PY_CONNECT_RE.finditer(snippet):
    val = match.group(1) if match.group(1) is not None else match.group(2)
    if val:
      _classify_target_value(val, hosts, databases)
  for uri_match in _DB_SCHEME_URI_RE.finditer(snippet):
    _classify_target_value(uri_match.group(0), hosts, databases)


def extract_cli_targets(subcmd, unwrap_fn):
  """Extracts database hosts and names from a single shell subcommand.

  Args:
    subcmd: Preprocessed shell subcommand string.
    unwrap_fn: Callable mapping token list to ``(executable, args)``.

  Returns:
    ``DatabaseTargets`` instance describing parsed connection targets.
  """
  try:
    tokens = shlex.split(subcmd, posix=True)
  except ValueError:
    return DatabaseTargets(
        hosts=(),
        databases=(),
        fallback_text=subcmd,
        parse_failed=True,
    )

  if not tokens:
    return DatabaseTargets(hosts=(), databases=())

  hosts = []
  databases = []
  nested_commands = []
  _extract_leading_env_targets(tokens, hosts, databases)
  exe, args = unwrap_fn(tokens)

  if exe == "sqlite3":
    _parse_sqlite_args(args, hosts, databases)
  elif exe in ("psql", "pg_dump", "pg_restore"):
    _parse_postgres_args(exe, args, hosts, databases)
  elif exe in ("mysql", "mysqldump", "mariadb"):
    _parse_mysql_args(exe, args, hosts, databases)
  elif exe in ("mongo", "mongosh"):
    _parse_mongo_args(args, hosts, databases)
  elif exe == "redis-cli":
    _parse_redis_args(args, hosts, databases)
  elif exe == "sqlcmd":
    _parse_sqlcmd_args(args, hosts, databases)
  elif exe in _MIGRATION_TOOLS:
    _parse_migration_args(exe, args, hosts, databases)
  elif exe and _PYTHON_EXE_RE.match(exe):
    inline_code = _extract_python_inline_code(args)
    if inline_code is not None:
      parse_failed = _extract_python_code_targets(
          inline_code, hosts, databases, nested_commands
      )
      if parse_failed:
        return DatabaseTargets(
            hosts=tuple(hosts),
            databases=tuple(databases),
            nested_commands=tuple(nested_commands),
            fallback_text=subcmd,
            parse_failed=True,
        )
    else:
      for tok in args:
        for uri_match in _DB_SCHEME_URI_RE.finditer(tok):
          _classify_target_value(uri_match.group(0), hosts, databases)
  elif exe in _OTHER_SCRIPT_INTERPRETERS:
    for idx, tok in enumerate(args):
      if tok in ("-e", "-r", "--eval") and idx + 1 < len(args):
        _extract_other_script_targets(args[idx + 1], hosts, databases)
      for uri_match in _DB_SCHEME_URI_RE.finditer(tok):
        _classify_target_value(uri_match.group(0), hosts, databases)
  elif exe not in _DB_TOOLS_SET:
    for tok in args:
      for uri_match in _DB_SCHEME_URI_RE.finditer(tok):
        _classify_target_value(uri_match.group(0), hosts, databases)

  return DatabaseTargets(
      hosts=tuple(hosts),
      databases=tuple(databases),
      nested_commands=tuple(nested_commands),
  )


def _evaluate_fallback_text(text, db_cfg):
  """Fails closed on unparsed or malformed subcommands using scrubbed regexes."""
  clean_cmd = URI_USERINFO_RE.sub(r"\1", text)
  prod_hosts = [
      h for h in (db_cfg.get("prodHosts") or []) if isinstance(h, str) and h
  ]
  prod_dbs = [
      d for d in (db_cfg.get("prodDatabases") or []) if isinstance(d, str) and d
  ]
  test_dbs = [
      t for t in (db_cfg.get("testDatabases") or []) if isinstance(t, str) and t
  ]

  for host in prod_hosts:
    if _contains_identifier(clean_cmd, host):
      return "prod_host_configured", host, None

  for db_name in prod_dbs:
    if _contains_identifier(clean_cmd, db_name):
      return "prod_db_configured", db_name, None

  if _has_prod_host_token(clean_cmd):
    return "prod_host_token", "prod", None

  matched_test_dbs = [
      t for t in test_dbs if _contains_identifier(clean_cmd, t)
  ]
  scrubbed = INLINE_QUERY_RE.sub(" ", clean_cmd)
  scrubbed = SQLITE_CMD_RE.sub(r"\1", scrubbed)
  for test_db in matched_test_dbs:
    scrubbed = _strip_identifier(scrubbed, test_db)
  prod_rem = PROD_TOKEN_RE.search(scrubbed)
  if prod_rem:
    return "prod_db_token", prod_rem.group(1), None
  return None, "", (matched_test_dbs[0] if matched_test_dbs else None)


def evaluate_targets_violation(targets, db_cfg):
  """Evaluates parsed ``DatabaseTargets`` against database safety rules.

  Args:
    targets: ``DatabaseTargets`` extracted from a subcommand.
    db_cfg: Dictionary with optional ``prodHosts``, ``prodDatabases``, and
      ``testDatabases`` lists.

  Returns:
    Tuple ``(violation_kind, detail, matched_test_db)`` where ``violation_kind``
    is ``None`` when safe.
  """
  db_cfg = db_cfg or {}
  if targets.parse_failed:
    return _evaluate_fallback_text(targets.fallback_text, db_cfg)

  prod_hosts = [
      h for h in (db_cfg.get("prodHosts") or []) if isinstance(h, str) and h
  ]
  prod_dbs = [
      d for d in (db_cfg.get("prodDatabases") or []) if isinstance(d, str) and d
  ]
  test_dbs = [
      t for t in (db_cfg.get("testDatabases") or []) if isinstance(t, str) and t
  ]

  for host in prod_hosts:
    for target_host in targets.hosts:
      if _contains_identifier(target_host, host):
        return "prod_host_configured", host, None
    for target_db in targets.databases:
      if _contains_identifier(target_db, host):
        return "prod_host_configured", host, None

  for db_name in prod_dbs:
    for target_db in targets.databases:
      if _contains_identifier(target_db, db_name):
        return "prod_db_configured", db_name, None

  for target_host in targets.hosts:
    prod_match = PROD_TOKEN_RE.search(target_host)
    if prod_match:
      return "prod_host_token", prod_match.group(1), None

  matched_test_db = None
  for target_db in targets.databases:
    scrubbed = target_db
    for test_db in test_dbs:
      if _contains_identifier(scrubbed, test_db):
        if matched_test_db is None:
          matched_test_db = test_db
        scrubbed = _strip_identifier(scrubbed, test_db)
    prod_match = PROD_TOKEN_RE.search(scrubbed)
    if prod_match:
      return "prod_db_token", prod_match.group(1), None

  return None, "", matched_test_db


def format_hook_verdict(violation_kind, detail):
  """Formats a database safety violation for PreToolUse hook responses.

  Args:
    violation_kind: Violation category string or ``None`` when safe.
    detail: Matched host or database token string.

  Returns:
    Tuple ``(is_safe, deny_reason)``.
  """
  if violation_kind is None:
    return True, ""
  if violation_kind == "prod_host_configured":
    return (
        False,
        f"Blocked database command targeting live host '{detail}'. "
        "Do not connect to live databases. "
        "Point tests to a *_test database or an in-memory mock.",
    )
  if violation_kind == "prod_db_configured":
    return (
        False,
        f"Blocked database command with live database name '{detail}'. "
        "Do not connect to live databases. "
        "Point tests to a *_test database or an in-memory mock.",
    )
  if violation_kind == "prod_host_token":
    return (
        False,
        "Blocked database command targeting a production host. "
        "Do not connect to live databases. "
        "Point tests to a *_test database or an in-memory mock.",
    )
  return (
      False,
      f"Blocked database command with production name '{detail}'. "
      "Do not connect to live databases. "
      "Point tests to a *_test database or an in-memory mock.",
  )


def format_mcp_verdict(violation_kind, detail, matched_test_db=None):
  """Formats a database safety violation for MCP ``workflow_safety_check``.

  Args:
    violation_kind: Violation category string or ``None`` when safe.
    detail: Matched host or database token string.
    matched_test_db: Optional matched configured test database name.

  Returns:
    Tuple ``(is_safe, reason)``.
  """
  if violation_kind is None:
    if matched_test_db:
      return True, f"Allowed configured test database: {matched_test_db}"
    return True, "OK"
  if violation_kind == "prod_host_configured":
    return False, f"Production database host detected: {detail}"
  if violation_kind == "prod_db_configured":
    return False, f"Production database name detected: {detail}"
  if violation_kind == "prod_host_token":
    return False, "Production database host detected"
  return False, f"Production database name detected: {detail}"


def _scan_line_for_heredoc(line, open_quote):
  """Scans a line for an unquoted heredoc while preserving multiline quote state.

  Returns ``(heredoc_spec_or_none, next_open_quote)``.
  """
  quote = open_quote
  escaped = False
  arith_depth = 0
  spec = None
  i = 0
  n = len(line)
  while i < n:
    ch = line[i]
    if escaped:
      escaped = False
      i += 1
      continue
    if ch == "\\" and quote != "'":
      escaped = True
      i += 1
      continue
    if quote:
      if ch == quote:
        quote = None
      i += 1
      continue
    if ch in ("'", '"'):
      quote = ch
      i += 1
      continue
    if ch == "#" and (i == 0 or line[i - 1] in " \t;|&()"):
      break
    if line[i : i + 3] == "$((":
      arith_depth += 1
      i += 3
      continue
    if line[i : i + 2] == "((":
      arith_depth += 1
      i += 2
      continue
    if arith_depth > 0 and line[i : i + 2] == "))":
      arith_depth -= 1
      i += 2
      continue
    if line[i : i + 3] == "<<<":
      i += 3
      continue
    if spec is None and arith_depth == 0 and line[i : i + 2] == "<<":
      strip_tabs = line[i : i + 3] == "<<-"
      j = i + (3 if strip_tabs else 2)
      while j < n and line[j] in (" ", "\t"):
        j += 1
      delim_chars = []
      d_quote = None
      d_esc = False
      while j < n:
        dc = line[j]
        if d_esc:
          delim_chars.append(dc)
          d_esc = False
          j += 1
          continue
        if dc == "\\" and d_quote != "'":
          d_esc = True
          j += 1
          continue
        if d_quote:
          if dc == d_quote:
            d_quote = None
          else:
            delim_chars.append(dc)
          j += 1
          continue
        if dc in ("'", '"'):
          d_quote = dc
          j += 1
          continue
        if dc in (" ", "\t", ";", "|", "&", "<", ">", ")"):
          break
        delim_chars.append(dc)
        j += 1
      delim = "".join(delim_chars)
      if delim:
        spec = (i, delim, strip_tabs)
        i = j
        continue
    i += 1
  return spec, quote


def _split_heredoc_blocks(cmd):
  """Splits a shell script into plain chunks and ``(header, op_idx, body)`` heredocs."""
  lines = cmd.splitlines()
  blocks = []
  plain_lines = []
  open_quote = None
  i = 0
  n = len(lines)
  while i < n:
    line = lines[i]
    spec, open_quote = _scan_line_for_heredoc(line, open_quote)
    if spec is None or open_quote is not None:
      plain_lines.append(line)
      i += 1
      continue
    if plain_lines:
      blocks.append(("plain", "\n".join(plain_lines), None, None))
      plain_lines = []
    op_idx, delim, strip_tabs = spec
    body_lines = []
    j = i + 1
    while j < n:
      candidate = lines[j].lstrip("\t") if strip_tabs else lines[j]
      if candidate == delim:
        j += 1
        break
      body_lines.append(candidate)
      j += 1
    blocks.append(("heredoc", line, op_idx, "\n".join(body_lines)))
    i = j
  if plain_lines:
    blocks.append(("plain", "\n".join(plain_lines), None, None))
  return blocks


def _heredoc_consumer_executables(header_line, op_idx, expand_fn, unwrap_fn):
  """Returns executables that directly or via pipeline consume a heredoc body."""
  subcmds = expand_fn(header_line)
  if not subcmds:
    return []

  # Identify the command on the same pipeline stage as `<<`.
  stage_start = 0
  stage_end = len(header_line)
  quote = None
  escaped = False
  for idx, ch in enumerate(header_line):
    if escaped:
      escaped = False
      continue
    if ch == "\\" and quote != "'":
      escaped = True
      continue
    if quote:
      if ch == quote:
        quote = None
      continue
    if ch in ("'", '"'):
      quote = ch
      continue
    if ch in ("|", ";", "&"):
      if ch == "&" and (
          (idx > 0 and header_line[idx - 1] in ("<", ">"))
          or (idx + 1 < len(header_line) and header_line[idx + 1] == ">")
      ):
        continue
      if idx < op_idx:
        stage_start = idx + 1
      elif idx > op_idx:
        stage_end = idx
        break

  direct_stage = header_line[stage_start:stage_end].strip()
  direct_exes = []
  for seg in expand_fn(direct_stage):
    try:
      tokens = shlex.split(seg, posix=True)
    except ValueError:
      continue
    if tokens:
      exe, _ = unwrap_fn(tokens)
      if exe:
        direct_exes.append(exe)

  # If the direct receiver is a DB CLI tool, the heredoc body is SQL/query input.
  if any(exe in _DB_TOOLS_SET for exe in direct_exes):
    return direct_exes

  # Otherwise include downstream piped consumers (for example `cat <<EOF | bash`).
  consumers = list(direct_exes)
  after_stage = header_line[stage_end:].lstrip()
  if after_stage.startswith("|") and not after_stage.startswith("||"):
    for seg in expand_fn(after_stage[1:]):
      try:
        tokens = shlex.split(seg, posix=True)
      except ValueError:
        continue
      if tokens:
        exe, _ = unwrap_fn(tokens)
        if exe and exe not in consumers:
          consumers.append(exe)
  return consumers


def _evaluate_python_heredoc(body_text, db_cfg, expand_fn, unwrap_fn, depth):
  """Evaluates Python source code supplied via a heredoc."""
  dedented = textwrap.dedent(body_text)
  hosts = []
  databases = []
  nested_commands = []
  parse_failed = _extract_python_code_targets(
      dedented, hosts, databases, nested_commands
  )
  targets = DatabaseTargets(
      hosts=tuple(hosts),
      databases=tuple(databases),
      nested_commands=tuple(nested_commands),
      fallback_text=dedented if parse_failed else "",
      parse_failed=parse_failed,
  )
  violation_kind, detail, matched_test_db = evaluate_targets_violation(
      targets, db_cfg
  )
  if violation_kind is not None:
    return violation_kind, detail, None
  if depth < 2:
    for nested in targets.nested_commands:
      n_kind, n_detail, n_test_db = evaluate_command_safety(
          nested, db_cfg, expand_fn, unwrap_fn, _depth=depth + 1
      )
      if n_kind is not None:
        return n_kind, n_detail, None
      if matched_test_db is None and n_test_db is not None:
        matched_test_db = n_test_db
  return None, "", matched_test_db


def _evaluate_other_script_heredoc(body_text, db_cfg):
  """Evaluates non-Python script heredoc bodies for DB connect literals and URIs."""
  hosts = []
  databases = []
  _extract_other_script_targets(body_text, hosts, databases)
  if not hosts and not databases:
    return None, "", None
  return evaluate_targets_violation(
      DatabaseTargets(hosts=tuple(hosts), databases=tuple(databases)), db_cfg
  )


def _split_top_level_segments(cmd):
  """Splits a plain shell chunk on unquoted ;, &&, ||, |, &, and newline."""
  parts = []
  buf = []
  quote = None
  escaped = False
  i = 0
  n = len(cmd)
  while i < n:
    ch = cmd[i]
    if escaped:
      buf.append(ch)
      escaped = False
      i += 1
      continue
    if ch == "\\" and quote != "'":
      buf.append(ch)
      escaped = True
      i += 1
      continue
    if quote:
      buf.append(ch)
      if ch == quote:
        quote = None
      i += 1
      continue
    if ch in ("'", '"'):
      quote = ch
      buf.append(ch)
      i += 1
      continue
    if ch in (";", "\n"):
      seg = "".join(buf).strip()
      if seg:
        parts.append(seg)
      buf = []
      i += 1
      continue
    if ch == "|":
      seg = "".join(buf).strip()
      if seg:
        parts.append(seg)
      buf = []
      i += 2 if (i + 1 < n and cmd[i + 1] == "|") else 1
      continue
    if ch == "&":
      if i + 1 < n and cmd[i + 1] == "&":
        seg = "".join(buf).strip()
        if seg:
          parts.append(seg)
        buf = []
        i += 2
        continue
      if (i > 0 and cmd[i - 1] in ("<", ">")) or (
          i + 1 < n and cmd[i + 1] == ">"
      ):
        buf.append(ch)
        i += 1
        continue
      seg = "".join(buf).strip()
      if seg:
        parts.append(seg)
      buf = []
      i += 1
      continue
    buf.append(ch)
    i += 1
  tail = "".join(buf).strip()
  if tail:
    parts.append(tail)
  return parts or [cmd]


def _extract_shell_c_heredoc_segment(seg, unwrap_fn):
  """Returns ``(tokens, payload)`` when ``seg`` unwraps to ``SHELL_C`` with ``<<``."""
  try:
    tokens = shlex.split(seg.strip(), posix=True)
  except ValueError:
    return None, None
  if not tokens:
    return None, None
  exe, rem = unwrap_fn(tokens)
  if exe == "SHELL_C" and rem and "<<" in rem[0]:
    return tokens, rem[0]
  return None, None


def evaluate_command_safety(cmd, db_cfg, expand_fn, unwrap_fn, _depth=0):
  """Evaluates a full shell command (including heredocs) for database safety.

  Args:
    cmd: Raw shell command string to evaluate.
    db_cfg: Optional database protection configuration dictionary.
    expand_fn: Callable expanding a shell string into subcommand strings.
    unwrap_fn: Callable mapping token list to ``(executable, args)``.
    _depth: Internal recursion depth guard for nested shell or Python payloads.

  Returns:
    Tuple ``(violation_kind, detail, matched_test_db)`` where ``violation_kind``
    is ``None`` when safe.
  """
  db_cfg = db_cfg or {}
  last_test_db = None

  if "<<" not in cmd:
    for subcmd in expand_fn(cmd):
      v_kind, detail, test_db = evaluate_subcommand_safety(
          subcmd, db_cfg, unwrap_fn, expand_fn=expand_fn, _depth=_depth
      )
      if v_kind is not None:
        return v_kind, detail, None
      if test_db is not None:
        last_test_db = test_db
    return None, "", last_test_db

  for kind, text, op_idx, body in _split_heredoc_blocks(cmd):
    if kind == "plain":
      segments = (
          _split_top_level_segments(text)
          if ("<<" in text and _depth < 2)
          else [text]
      )
      for seg in segments:
        seg_tokens, nested_shell_c = (
            _extract_shell_c_heredoc_segment(seg, unwrap_fn)
            if ("<<" in seg and _depth < 2)
            else (None, None)
        )
        if nested_shell_c is not None:
          env_hosts = []
          env_dbs = []
          _extract_leading_env_targets(seg_tokens, env_hosts, env_dbs)
          if env_hosts or env_dbs:
            v_kind, detail, test_db = evaluate_targets_violation(
                DatabaseTargets(
                    hosts=tuple(env_hosts), databases=tuple(env_dbs)
                ),
                db_cfg,
            )
            if v_kind is not None:
              return v_kind, detail, None
            if test_db is not None:
              last_test_db = test_db
          v_kind, detail, test_db = evaluate_command_safety(
              nested_shell_c, db_cfg, expand_fn, unwrap_fn, _depth=_depth + 1
          )
          if v_kind is not None:
            return v_kind, detail, None
          if test_db is not None:
            last_test_db = test_db
          continue
        for subcmd in expand_fn(seg):
          v_kind, detail, test_db = evaluate_subcommand_safety(
              subcmd, db_cfg, unwrap_fn, expand_fn=expand_fn, _depth=_depth
          )
          if v_kind is not None:
            return v_kind, detail, None
          if test_db is not None:
            last_test_db = test_db
      continue

    for subcmd in expand_fn(text):
      v_kind, detail, test_db = evaluate_subcommand_safety(
          subcmd, db_cfg, unwrap_fn, expand_fn=expand_fn, _depth=_depth
      )
      if v_kind is not None:
        return v_kind, detail, None
      if test_db is not None:
        last_test_db = test_db

    if not body or _depth >= 2:
      continue

    consumers = _heredoc_consumer_executables(text, op_idx, expand_fn, unwrap_fn)
    for consumer in consumers:
      if consumer in _SHELL_INTERPRETERS:
        v_kind, detail, test_db = evaluate_command_safety(
            body, db_cfg, expand_fn, unwrap_fn, _depth=_depth + 1
        )
      elif _PYTHON_EXE_RE.match(consumer):
        v_kind, detail, test_db = _evaluate_python_heredoc(
            body, db_cfg, expand_fn, unwrap_fn, _depth
        )
      elif consumer in _OTHER_SCRIPT_INTERPRETERS:
        v_kind, detail, test_db = _evaluate_other_script_heredoc(body, db_cfg)
      else:
        continue
      if v_kind is not None:
        return v_kind, detail, None
      if test_db is not None:
        last_test_db = test_db

  return None, "", last_test_db


def evaluate_subcommand_safety(
    subcmd, db_cfg, unwrap_fn, expand_fn=None, _depth=0
):
  """Evaluates a single shell subcommand for database safety violations.

  Args:
    subcmd: Preprocessed shell subcommand string.
    db_cfg: Optional database protection configuration dictionary.
    unwrap_fn: Callable mapping token list to ``(executable, args)``.
    expand_fn: Optional shell expander used for nested subprocess commands.
    _depth: Internal recursion depth guard for nested subprocess commands.

  Returns:
    Tuple ``(violation_kind, detail, matched_test_db)``.
  """
  if not is_database_command(subcmd) and not _PYTHON_DB_HINT_RE.search(subcmd):
    return None, "", None
  targets = extract_cli_targets(subcmd, unwrap_fn)
  violation_kind, detail, matched_test_db = evaluate_targets_violation(
      targets, db_cfg
  )
  if violation_kind is not None:
    return violation_kind, detail, None
  if _depth < 2:
    for nested in targets.nested_commands:
      if expand_fn is not None:
        n_kind, n_detail, n_test_db = evaluate_command_safety(
            nested, db_cfg, expand_fn, unwrap_fn, _depth=_depth + 1
        )
      else:
        n_kind, n_detail, n_test_db = evaluate_subcommand_safety(
            nested, db_cfg, unwrap_fn, expand_fn=expand_fn, _depth=_depth + 1
        )
      if n_kind is not None:
        return n_kind, n_detail, None
      if matched_test_db is None and n_test_db is not None:
        matched_test_db = n_test_db
  return None, "", matched_test_db
