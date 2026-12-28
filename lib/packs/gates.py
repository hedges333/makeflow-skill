"""Custom deterministic Scar Pack gate execution engine (GH-682).

Executes pack-declared compiler-flag, linter, or custom AST checker commands
strictly for active packs matching the ticket's polyglot scope and
``includePaths`` globs. Short-circuits via an empty-config fast no-op path
when zero packs are configured, fails closed on unwaived ``"strict"`` gate
failures, and reports ``"advisory"`` failures as non-blocking findings.
"""

from dataclasses import dataclass
import os
from pathlib import Path
import shlex
import signal
import subprocess
import time
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Set, Tuple, Union

from lib.config import _SANITIZED_MAKE_ENV_VARS
from lib.config.agent_paths import PathContext, resolve_path_context, safe_abspath
from lib.config.normalizers import VALID_ENV_VAR_NAME_RE, expand_user_path
from lib.packs.manifest import PackGateSpec, PackValidationError
from lib.packs.scoping import (
    ActivePack,
    PackActivationResult,
    detect_language_for_file_path,
    resolve_active_packs,
)

GATE_STATUS_PASSED = "PASSED"
GATE_STATUS_FAILED = "FAILED"
GATE_STATUS_ADVISORY = "ADVISORY"
GATE_STATUS_WAIVED = "WAIVED"
GATE_STATUS_SKIPPED = "SKIPPED"

_OUTPUT_TAIL_CHARS = 300

DEFAULT_PACK_GATE_ENV_ALLOWLIST: Tuple[str, ...] = (
    "PATH",
    "HOME",
    "USER",
    "TMPDIR",
    "TEMP",
    "TMP",
    "LANG",
    "LC_ALL",
    "LC_CTYPE",
    "TERM",
    "SSL_CERT_FILE",
    "SSL_CERT_DIR",
    "XDG_CACHE_HOME",
    "XDG_CONFIG_HOME",
    "VIRTUAL_ENV",
    "PYTHONUTF8",
    "SYSTEMROOT",
    "COMSPEC",
)


def sanitize_pack_gate_env(
    base_env: Optional[Mapping[str, str]] = None,
    *,
    passthrough_allowlist: Optional[Iterable[str]] = None,
) -> Dict[str, str]:
  """Constructs a minimal allowlisted subprocess environment for custom pack gates.

  Prevents ambient developer credentials, cloud keys, and API tokens from
  leaking into custom Scar Pack gate subprocesses (SCAR-LANG-PYTHON-SYS-0003).
  Retains only present keys from ``DEFAULT_PACK_GATE_ENV_ALLOWLIST`` plus any
  explicitly allowlisted valid environment variable names. Unconditionally
  excludes GNU Make recursion variables, Makeflow Makefile exports, wildcards,
  and malformed names without mutating ``base_env``.

  Args:
    base_env: Optional source environment mapping. Defaults to ``os.environ``.
    passthrough_allowlist: Optional iterable of operator-approved exact
      environment variable names to pass through when present in ``base_env``.

  Returns:
    Fresh dictionary containing only allowlisted environment entries.

  Raises:
    TypeError: If ``passthrough_allowlist`` is a bare ``str``, ``bytes``, or
      ``bytearray`` instead of an iterable of variable name strings.
  """
  if isinstance(passthrough_allowlist, (str, bytes, bytearray)):
    raise TypeError(
        "passthrough_allowlist must be an iterable of variable names, not a bare string or bytes."
    )
  source = os.environ if base_env is None else base_env
  clean: Dict[str, str] = {}
  for key in DEFAULT_PACK_GATE_ENV_ALLOWLIST:
    if key in _SANITIZED_MAKE_ENV_VARS:
      continue
    val = source.get(key)
    if val is not None:
      clean[key] = val
  if passthrough_allowlist is not None:
    for raw_key in passthrough_allowlist:
      if not isinstance(raw_key, str):
        continue
      cleaned_key = raw_key.strip()
      if (
          not cleaned_key
          or not VALID_ENV_VAR_NAME_RE.fullmatch(cleaned_key)
          or cleaned_key in _SANITIZED_MAKE_ENV_VARS
      ):
        continue
      val = source.get(cleaned_key)
      if val is not None:
        clean[cleaned_key] = val
  return clean


@dataclass(frozen=True)
class PackGateOutcome:
  """Immutable execution record for one custom Scar Pack gate.

  Attributes:
    pack_id: Canonical lowercase pack identifier.
    gate_id: Unique lowercase gate slug inside the pack.
    enforcement: Effective pack enforcement mode (``"strict"`` or ``"advisory"``).
    status: Outcome status (``PASSED``, ``FAILED``, ``ADVISORY``, ``WAIVED``, or
      ``SKIPPED``).
    exit_code: Process exit code (``0`` on pass, ``124`` on timeout, ``None`` when
      skipped).
    blocking: True when this outcome must fail closed in Target 30/40/50.
    timed_out: True when gate execution exceeded ``timeout_seconds``.
    duration_ms: Elapsed execution duration in milliseconds.
    languages: Tuple of matched canonical language keys for this gate.
    matched_files: Tuple of matched ticket-scoped POSIX file paths.
    output_tail: Concise bounded diagnostic tail from stderr or stdout.
    waived_by: Optional human approver or waiver rule reference when status is
      ``WAIVED``.
  """

  pack_id: str
  gate_id: str
  enforcement: str
  status: str
  exit_code: Optional[int]
  blocking: bool
  timed_out: bool = False
  duration_ms: int = 0
  languages: Tuple[str, ...] = ()
  matched_files: Tuple[str, ...] = ()
  output_tail: str = ""
  waived_by: str = ""

  def to_dict(self) -> Dict[str, Any]:
    """Serializes this gate outcome into a JSON-compatible dictionary.

    Returns:
      Dictionary matching canonical compliance receipt gate fields.
    """
    payload: Dict[str, Any] = {
        "packId": self.pack_id,
        "id": self.gate_id,
        "enforcement": self.enforcement,
        "status": self.status,
        "exitCode": self.exit_code,
        "blocking": self.blocking,
        "timedOut": self.timed_out,
        "durationMs": self.duration_ms,
        "languages": list(self.languages),
    }
    if self.output_tail:
      payload["outputTail"] = self.output_tail
    if self.waived_by:
      payload["waivedBy"] = self.waived_by
    return payload


@dataclass(frozen=True)
class PackGateSuiteResult:
  """Immutable aggregate result of running custom gates across active Scar Packs.

  Attributes:
    ok: True when zero blocking gate failures occurred.
    is_noop: True when zero packs were configured and execution short-circuited.
    outcomes: Ordered tuple of ``PackGateOutcome`` entries across executed and
      skipped gates.
    activation: Optional ``PackActivationResult`` from ticket-scoped resolution.
    errors: Tuple of pack configuration or validation error strings.
  """

  ok: bool
  is_noop: bool = False
  outcomes: Tuple[PackGateOutcome, ...] = ()
  activation: Optional[PackActivationResult] = None
  errors: Tuple[str, ...] = ()

  @property
  def blocking_failures(self) -> Tuple[PackGateOutcome, ...]:
    """Returns all blocking gate outcomes that failed closed.

    Returns:
      Tuple of ``PackGateOutcome`` entries with ``blocking is True``.
    """
    return tuple(item for item in self.outcomes if item.blocking)

  @property
  def advisory_findings(self) -> Tuple[PackGateOutcome, ...]:
    """Returns all non-blocking advisory gate findings.

    Returns:
      Tuple of ``PackGateOutcome`` entries with ``status == "ADVISORY"``.
    """
    return tuple(item for item in self.outcomes if item.status == GATE_STATUS_ADVISORY)

  def outcomes_for_pack(self, pack_id: str) -> Tuple[PackGateOutcome, ...]:
    """Returns ordered gate outcomes belonging to ``pack_id``.

    Args:
      pack_id: Canonical pack identifier string.

    Returns:
      Tuple of ``PackGateOutcome`` entries for ``pack_id``.
    """
    return tuple(item for item in self.outcomes if item.pack_id == pack_id)

  def to_dict(self) -> Dict[str, Any]:
    """Serializes this suite result into a JSON-compatible dictionary.

    Returns:
      Dictionary containing ``ok``, ``isNoop``, ``outcomes``,
      ``blockingFailureCount``, ``advisoryFindingCount``, and ``errors``.
    """
    return {
        "ok": self.ok,
        "isNoop": self.is_noop,
        "outcomes": [item.to_dict() for item in self.outcomes],
        "blockingFailureCount": len(self.blocking_failures),
        "advisoryFindingCount": len(self.advisory_findings),
        "errors": list(self.errors),
    }


def _terminate_gate_process_tree(proc: subprocess.Popen) -> None:
  """Terminates a spawned gate process group on POSIX (or process on Windows)."""
  if os.name != "nt":
    try:
      os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError, OSError):
      pass
  try:
    proc.kill()
  except (ProcessLookupError, OSError):
    pass


def _resolve_gate_script_path(pack_dir: str, gate: PackGateSpec) -> str:
  """Resolves and validates containment of an optional gate script inside ``pack_dir``."""
  if not gate.script:
    return ""
  root = Path(pack_dir).resolve()
  candidate = (root / gate.script).resolve()
  if not candidate.is_relative_to(root) or not candidate.is_file():
    raise PackValidationError(
        f"Pack gate '{gate.id}' script '{gate.script}' is missing or escapes '{root}'."
    )
  return str(candidate)


def _substitute_command(
    command: Union[str, Tuple[str, ...]],
    *,
    pack_dir: str,
    script_path: str,
    repo_root: str,
) -> Union[List[str], Tuple[str, ...]]:
  """Builds the final ``subprocess.Popen`` argv with safe placeholder substitution."""
  if isinstance(command, tuple):
    argv: List[str] = []
    for token in command:
      replaced = (
          token.replace("{pack_dir}", pack_dir)
          .replace("{script}", script_path)
          .replace("{repo_root}", repo_root)
      )
      argv.append(replaced)
    return argv

  shell_cmd = (
      command.replace("{pack_dir}", shlex.quote(pack_dir))
      .replace("{script}", shlex.quote(script_path))
      .replace("{repo_root}", shlex.quote(repo_root))
  )
  return ["/bin/sh", "-c", shell_cmd]


def _select_gate_scope(
    active_pack: ActivePack,
    gate: PackGateSpec,
) -> Tuple[Tuple[str, ...], Tuple[str, ...]]:
  """Filters ``active_pack.matched_files`` by optional gate-level ``languages``."""
  if not gate.languages or "universal" in gate.languages:
    return active_pack.matched_files, active_pack.matched_languages

  gate_lang_set = set(gate.languages)
  matched_files: List[str] = []
  matched_langs: Set[str] = set()
  for rel_path in active_pack.matched_files:
    lang = detect_language_for_file_path(rel_path)
    if lang and lang in gate_lang_set:
      matched_files.append(rel_path)
      matched_langs.add(lang)
  return tuple(matched_files), tuple(sorted(matched_langs))


def _collapse_output_tail(stderr_text: str, stdout_text: str) -> str:
  """Returns a concise single-line tail snippet from gate stderr or stdout."""
  raw = (stderr_text or "").strip() or (stdout_text or "").strip()
  if not raw:
    return ""
  collapsed = " ".join(raw.split())
  if len(collapsed) > _OUTPUT_TAIL_CHARS:
    return collapsed[-_OUTPUT_TAIL_CHARS:]
  return collapsed


def _execute_single_gate(
    active_pack: ActivePack,
    gate: PackGateSpec,
    *,
    repo_root: str,
    matched_files: Tuple[str, ...],
    matched_languages: Tuple[str, ...],
    base_env: Optional[Mapping[str, str]] = None,
    waived_by: str = "",
) -> PackGateOutcome:
  """Executes one validated pack gate subprocess with process-group timeout cleanup."""
  script_path = _resolve_gate_script_path(active_pack.pack_dir, gate)
  argv = _substitute_command(
      gate.command,
      pack_dir=active_pack.pack_dir,
      script_path=script_path,
      repo_root=repo_root,
  )
  env = sanitize_pack_gate_env(
      os.environ if base_env is None else base_env,
      passthrough_allowlist=active_pack.gate_env_allowlist,
  )
  env.setdefault("PYTHONDONTWRITEBYTECODE", "1")
  env["MAKEFLOW_PACK_ID"] = active_pack.id
  env["MAKEFLOW_PACK_DIR"] = active_pack.pack_dir
  env["MAKEFLOW_PACK_ENFORCEMENT"] = active_pack.enforcement
  env["MAKEFLOW_PACK_GATE_ID"] = gate.id
  env["MAKEFLOW_PACK_GATE_SCRIPT"] = script_path
  env["MAKEFLOW_PACK_MATCHED_FILES"] = "\n".join(matched_files)
  env["MAKEFLOW_REPO_ROOT"] = repo_root

  start = time.monotonic()
  proc: Optional[subprocess.Popen] = None
  timed_out = False
  stdout_text = ""
  stderr_text = ""
  exit_code = 1

  try:
    proc = subprocess.Popen(
        argv,
        cwd=repo_root,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        errors="replace",
        start_new_session=(os.name != "nt"),
    )
    try:
      stdout_text, stderr_text = proc.communicate(timeout=gate.timeout_seconds)
      exit_code = int(proc.returncode if proc.returncode is not None else 1)
    except subprocess.TimeoutExpired:
      timed_out = True
      exit_code = 124
      _terminate_gate_process_tree(proc)
      try:
        stdout_text, stderr_text = proc.communicate(timeout=5)
      except (subprocess.SubprocessError, OSError):
        stdout_text, stderr_text = "", ""
      stderr_text = (
          f"Gate '{gate.id}' timed out after {gate.timeout_seconds}s. {stderr_text}"
      ).strip()
  except (OSError, subprocess.SubprocessError) as exc:
    exit_code = 127
    stderr_text = f"Failed to launch gate '{gate.id}': {exc}"
  finally:
    if proc is not None:
      if proc.poll() is None:
        _terminate_gate_process_tree(proc)
        try:
          proc.wait(timeout=5)
        except (subprocess.SubprocessError, OSError):
          pass
      for stream in (proc.stdout, proc.stderr):
        if stream is not None:
          try:
            stream.close()
          except OSError:
            pass

  duration_ms = max(0, int((time.monotonic() - start) * 1000))
  tail = _collapse_output_tail(stderr_text, stdout_text)

  if not timed_out and exit_code == 0:
    return PackGateOutcome(
        pack_id=active_pack.id,
        gate_id=gate.id,
        enforcement=active_pack.enforcement,
        status=GATE_STATUS_PASSED,
        exit_code=0,
        blocking=False,
        timed_out=False,
        duration_ms=duration_ms,
        languages=matched_languages,
        matched_files=matched_files,
        output_tail="",
    )

  if active_pack.enforcement == "strict":
    if waived_by:
      return PackGateOutcome(
          pack_id=active_pack.id,
          gate_id=gate.id,
          enforcement=active_pack.enforcement,
          status=GATE_STATUS_WAIVED,
          exit_code=exit_code,
          blocking=False,
          timed_out=timed_out,
          duration_ms=duration_ms,
          languages=matched_languages,
          matched_files=matched_files,
          output_tail=tail,
          waived_by=waived_by,
      )
    return PackGateOutcome(
        pack_id=active_pack.id,
        gate_id=gate.id,
        enforcement=active_pack.enforcement,
        status=GATE_STATUS_FAILED,
        exit_code=exit_code,
        blocking=True,
        timed_out=timed_out,
        duration_ms=duration_ms,
        languages=matched_languages,
        matched_files=matched_files,
        output_tail=tail,
    )

  return PackGateOutcome(
      pack_id=active_pack.id,
      gate_id=gate.id,
      enforcement=active_pack.enforcement,
      status=GATE_STATUS_ADVISORY,
      exit_code=exit_code,
      blocking=False,
      timed_out=timed_out,
      duration_ms=duration_ms,
      languages=matched_languages,
      matched_files=matched_files,
      output_tail=tail,
  )


def run_pack_gates(
    *,
    ticket_files: Optional[Iterable[str]] = None,
    phase: str = "diff",
    activation: Optional[PackActivationResult] = None,
    waived_gates: Optional[Mapping[Tuple[str, str], str]] = None,
    config: Optional[Mapping[str, Any]] = None,
    state_dir: Optional[Union[str, os.PathLike]] = None,
    workspace_dir: Optional[str] = None,
    agent: Optional[str] = None,
    home_dir: Optional[str] = None,
    plugin_root: Optional[str] = None,
    context: Optional[PathContext] = None,
    env: Optional[Mapping[str, str]] = None,
) -> PackGateSuiteResult:
  """Executes custom deterministic gates for active matching Scar Packs.

  Short-circuits immediately with ``is_noop=True`` when zero packs are
  configured. Skipped, disabled, language-mismatched, and
  ``includePaths``-unmatched packs execute zero gates.

  Args:
    ticket_files: Optional explicit iterable of ticket-scoped file paths.
    phase: Scope phase when ``ticket_files`` is omitted (``"diff"`` or ``"plan"``).
    activation: Optional pre-computed ``PackActivationResult`` to avoid duplicate
      discovery.
    waived_gates: Optional mapping of ``(pack_id, gate_id) -> approver_label``
      for validated waivers.
    config: Optional pre-resolved workflow config dictionary.
    state_dir: Optional ``.workflow/state`` directory path.
    workspace_dir: Optional project repository root directory.
    agent: Optional active agent override.
    home_dir: Optional home directory override for hermetic testing.
    plugin_root: Optional Makeflow plugin root override.
    context: Optional bundled ``PathContext`` overriding legacy path kwargs.
    env: Optional environment mapping override.

  Returns:
    Immutable ``PackGateSuiteResult`` recording every executed or skipped gate.
  """
  ctx = resolve_path_context(
      context,
      workspace_dir=workspace_dir,
      agent=agent,
      home_dir=home_dir,
      plugin_root=plugin_root,
  )
  eff_ws = (
      safe_abspath(expand_user_path(ctx.workspace_dir, home_dir=ctx.home_dir))
      if ctx.workspace_dir
      else os.getcwd()
  )

  try:
    resolved_activation = (
        activation
        if activation is not None
        else resolve_active_packs(
            ticket_files=ticket_files,
            phase=phase,
            config=config,
            state_dir=state_dir,
            context=ctx,
            env=env,
        )
    )
  except PackValidationError as exc:
    return PackGateSuiteResult(
        ok=False,
        is_noop=False,
        outcomes=(),
        activation=None,
        errors=(str(exc),),
    )

  if resolved_activation.is_noop:
    return PackGateSuiteResult(
        ok=True,
        is_noop=True,
        outcomes=(),
        activation=resolved_activation,
        errors=(),
    )

  waiver_map = waived_gates or {}
  outcomes: List[PackGateOutcome] = []
  errors: List[str] = []

  for active_pack in resolved_activation.active_packs:
    for gate in active_pack.manifest.gates:
      gate_files, gate_langs = _select_gate_scope(active_pack, gate)
      if not gate_files:
        outcomes.append(
            PackGateOutcome(
                pack_id=active_pack.id,
                gate_id=gate.id,
                enforcement=active_pack.enforcement,
                status=GATE_STATUS_SKIPPED,
                exit_code=None,
                blocking=False,
                languages=gate.languages,
            )
        )
        continue
      waived_by = waiver_map.get((active_pack.id, gate.id), "")
      try:
        outcome = _execute_single_gate(
            active_pack,
            gate,
            repo_root=eff_ws,
            matched_files=gate_files,
            matched_languages=gate_langs,
            base_env=env,
            waived_by=waived_by,
        )
      except PackValidationError as exc:
        errors.append(str(exc))
        outcomes.append(
            PackGateOutcome(
                pack_id=active_pack.id,
                gate_id=gate.id,
                enforcement=active_pack.enforcement,
                status=GATE_STATUS_FAILED,
                exit_code=2,
                blocking=True,
                languages=gate_langs,
                matched_files=gate_files,
                output_tail=str(exc),
            )
        )
      else:
        outcomes.append(outcome)

  ok = (not errors) and not any(item.blocking for item in outcomes)
  return PackGateSuiteResult(
      ok=ok,
      is_noop=False,
      outcomes=tuple(outcomes),
      activation=resolved_activation,
      errors=tuple(errors),
  )


def format_pack_gates_summary(result: PackGateSuiteResult) -> str:
  """Formats a concise human-readable summary of pack gate execution outcomes.

  Args:
    result: Completed ``PackGateSuiteResult`` instance.

  Returns:
    Multi-line summary string, or empty string when ``result.is_noop`` is True
    or zero gates ran.
  """
  if result.is_noop:
    return ""
  lines: List[str] = []
  for err in result.errors:
    lines.append(f"Pack gate error: {err}")
  for outcome in result.outcomes:
    if outcome.status == GATE_STATUS_SKIPPED:
      continue
    detail = f" ({outcome.output_tail})" if outcome.output_tail else ""
    waiver_note = f" [waived by {outcome.waived_by}]" if outcome.waived_by else ""
    lines.append(
        f"[{outcome.status}] {outcome.pack_id}:{outcome.gate_id} "
        f"(enforcement={outcome.enforcement}, exit={outcome.exit_code}){waiver_note}{detail}"
    )
  return "\n".join(lines)


def dispatch_pack_gates_gate(script: Any) -> int:
  """Dispatches the ``workflow_gates.py pack-gates`` subcommand cleanly.

  Args:
    script: Active ``WorkflowGatesScript`` instance exposing ``repo_root``,
      ``as_json``, ``stdout``, and ``_fail``.

  Returns:
    Process exit code (0 on pass or no-op, 2 on strict gate/waiver failure).
  """
  import json as _json
  from lib.gates.autopilot_gates import disarm_autopilot_if_armed
  from lib.packs.compliance import evaluate_pack_compliance

  pack_eval = evaluate_pack_compliance(
      workspace_dir=script.repo_root, phase="diff", run_gates=True
  )
  if pack_eval.is_noop:
    if script.as_json:
      script.stdout.write(
          _json.dumps({"ok": True, "isNoop": True, "outcomes": []}) + "\n"
      )
    return 0
  gate_result = pack_eval.gate_suite
  summary = (
      format_pack_gates_summary(gate_result) if gate_result is not None else ""
  )
  if not pack_eval.ok:
    err_parts: List[str] = []
    if pack_eval.errors:
      err_parts.append("; ".join(pack_eval.errors))
    if summary:
      err_parts.append(summary)
    err_detail = (
        " | ".join(err_parts)
        if err_parts
        else "One or more strict Scar Pack gates failed."
    )
    disarm_autopilot_if_armed(
        os.path.join(script.repo_root, ".workflow", "state"),
        f"pack-gates failed: {err_detail}",
    )
    return script._fail(
        "TEST-0010",
        pack_eval.error_code or "PACK_GATE_FAILED",
        err_detail,
        "Advancing with failing strict Scar Pack gates or invalid waivers.",
        "Fix the reported strict pack gate violations or record a policy-compliant human waiver, then re-run pack-gates.",
        target="T30",
    )
  if script.as_json:
    out_payload = (
        gate_result.to_dict()
        if gate_result is not None
        else {"ok": True, "isNoop": False, "outcomes": []}
    )
    if pack_eval.payload is not None:
      out_payload["packCompliance"] = pack_eval.payload
    script.stdout.write(_json.dumps(out_payload) + "\n")
  elif summary:
    script.stdout.write(summary + "\n")
  return 0
