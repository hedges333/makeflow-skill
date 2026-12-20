"""Vector 4 Reflex emitter library module (SCAR-ARCH-0005, SCAR-ARCH-0006).

Emits actionable runtime recovery directives on stderr (text or JSON) and returns
exit code 2 so deterministic Make and Python gates guide agent self-correction
without inflating static SKILL.md context.
"""

import argparse
from dataclasses import dataclass
import json
import os
import re
import sys
from typing import Dict, List, Optional, TextIO, Tuple

from lib.base_script import BaseScript, ReflexArgumentError, SilentArgumentParser
from lib.config.scar_locations import resolve_scar_locations
from lib.reference_manuals import (
    resolve_manual_path,
    resolve_scar_spoke_path,
    resolve_target_breadcrumbs,
)

REFLEX_EXIT_CODE = 2
_HEAVY_BORDER = "=" * 80
_LIGHT_BORDER = "-" * 80
_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_CORE_SCAR_PROBE_CACHE: Dict[str, str] = {}


@dataclass(frozen=True)
class GateFailure:
  """Canonical Vector 4 Reflex failure payload returned by deterministic gates.

  Attributes:
    scar_id: Synthetic scar identifier (for example ``GIT-0025`` or ``PROC-0099``).
    code: Machine-readable violation code.
    trigger: Concrete condition that triggered the gate failure.
    rejected: Action or trap rejected by the gate.
    reflex: Actionable recovery directive for the caller.
    target: Optional workflow target identifier (for example ``"T20"`` or
      ``"T60"``) used to emit the active phase manual breadcrumb.
    phase_manual: Optional explicit phase manual path overriding ``target``
      resolution.
  """

  scar_id: str
  code: str
  trigger: str
  rejected: str
  reflex: str
  target: str = ""
  phase_manual: str = ""


def normalize_scar_id(raw_scar_id: str) -> Tuple[str, str]:
  """Normalizes ``SCAR-PROC-0099`` or ``PROC-0099`` to ``('SCAR-PROC-0099', 'PROC-0099')``.

  Args:
    raw_scar_id: Raw scar identifier string with or without ``SCAR-`` prefix.

  Returns:
    Tuple of ``(full_scar_id, short_scar_id)``.

  Raises:
    ReflexArgumentError: If ``raw_scar_id`` is empty after stripping prefixes.
  """
  cleaned = (raw_scar_id or "").strip()
  while cleaned.upper().startswith("SCAR-"):
    cleaned = cleaned[5:].strip()
  if not cleaned:
    raise ReflexArgumentError("scar_id must not be empty")
  return f"SCAR-{cleaned}", cleaned


def resolve_core_scar_probe(
    scar_id: str, repo_root: Optional[str] = None
) -> str:
  """Resolves the Socratic Probe for a core scar from ``skills/makeflow/references/scars/*.md``.

  Args:
    scar_id: Scar identifier (with or without ``SCAR-`` prefix).
    repo_root: Optional repository or plugin root directory override.

  Returns:
    Socratic probe text if found, or an empty string otherwise.
  """
  try:
    full_id, _ = normalize_scar_id(scar_id)
  except ReflexArgumentError:
    return ""

  root = os.path.abspath(repo_root or _REPO_ROOT)
  cache_key = f"{root}:{full_id}"
  if cache_key in _CORE_SCAR_PROBE_CACHE:
    return _CORE_SCAR_PROBE_CACHE[cache_key]

  header_pat = re.compile(
      rf"^###\s+{re.escape(full_id)}\b", re.IGNORECASE | re.MULTILINE
  )
  probe_pat = re.compile(
      r"^-\s+\*\*Socratic Probe\*\*:\s*(.+)$", re.MULTILINE
  )

  for md_path in resolve_scar_locations(plugin_root=root).process_scar_files:
    try:
      with open(md_path, "r", encoding="utf-8") as f:
        text = f.read()
    except OSError:
      continue
    m_hdr = header_pat.search(text)
    if not m_hdr:
      continue
    rest = text[m_hdr.end() :]
    next_hdr = re.search(r"^###\s+SCAR-", rest, re.MULTILINE)
    section = rest[: next_hdr.start()] if next_hdr else rest
    m_probe = probe_pat.search(section)
    if m_probe:
      probe_val = m_probe.group(1).strip()
      _CORE_SCAR_PROBE_CACHE[cache_key] = probe_val
      return probe_val

  _CORE_SCAR_PROBE_CACHE[cache_key] = ""
  return ""


def emit_reflex(
    stderr: Optional[TextIO] = None,
    scar_id: str = "",
    violation_code: str = "",
    trigger: str = "",
    rejected: str = "",
    reflex: str = "",
    as_json: bool = False,
    *,
    code: Optional[str] = None,
    socratic_probe: Optional[str] = None,
    output_json: Optional[bool] = None,
    stream: Optional[TextIO] = None,
    target: Optional[str] = None,
    phase_manual: Optional[str] = None,
    plugin_root: Optional[str] = None,
) -> int:
  """Writes a formatted Vector 4 Reflex block or JSON payload to stderr.

  Args:
    stderr: Optional output stream (defaults to ``sys.stderr``).
    scar_id: Synthetic scar identifier.
    violation_code: Machine-readable violation code.
    trigger: Triggering condition description.
    rejected: Rejected anti-pattern description.
    reflex: Actionable recovery instruction.
    as_json: Emit single-line JSON when True.
    code: Optional keyword alias overriding ``violation_code``.
    socratic_probe: Optional explicit Socratic probe text.
    output_json: Optional keyword alias overriding ``as_json``.
    stream: Optional keyword alias overriding ``stderr``.
    target: Optional workflow target ID or gate name used to emit the active
      phase manual path.
    phase_manual: Optional explicit phase manual path overriding ``target``.
    plugin_root: Optional Makeflow plugin root override for resolving scar
      spoke and phase manual paths.

  Returns:
    Integer Vector 4 Reflex exit code (``2``).
  """
  target_stream = stream if stream is not None else (stderr or sys.stderr)
  use_json = output_json if output_json is not None else as_json
  full_id, short_id = normalize_scar_id(scar_id)
  v_code = (code if code is not None else violation_code).strip()
  trig = trigger.strip()
  trap = rejected.strip()
  action = reflex.strip()
  resolved_probe = (
      socratic_probe.strip()
      if socratic_probe and socratic_probe.strip()
      else resolve_core_scar_probe(full_id, repo_root=plugin_root)
  )
  scar_spoke = resolve_scar_spoke_path(full_id, plugin_root=plugin_root) or ""
  if phase_manual and phase_manual.strip():
    resolved_manual = resolve_manual_path(
        phase_manual.strip(), plugin_root=plugin_root
    )
  elif target and target.strip():
    resolved_manual = resolve_target_breadcrumbs(
        target.strip(), plugin_root=plugin_root
    ).phase_manual
  else:
    resolved_manual = ""

  if use_json:
    payload = {
        "scar_id": full_id,
        "short_id": short_id,
        "violation_code": v_code,
        "trigger": trig,
        "rejected": trap,
        "reflex": action,
        "socratic_probe": resolved_probe,
        "scar_spoke": scar_spoke,
        "phase_manual": resolved_manual,
        "exit_code": REFLEX_EXIT_CODE,
    }
    target_stream.write(json.dumps(payload) + "\n")
  else:
    probe_line = (
        f"SOCRATIC PROBE:  {resolved_probe}\n" if resolved_probe else ""
    )
    spoke_line = f"SCAR SPOKE:      {scar_spoke}\n" if scar_spoke else ""
    manual_line = (
        f"PHASE MANUAL:    {resolved_manual}\n" if resolved_manual else ""
    )
    block = (
        f"{_HEAVY_BORDER}\n"
        f"[SCAR-ID: {short_id}] {v_code}\n"
        f"{_LIGHT_BORDER}\n"
        f"TRIGGER (THIS):  {trig}\n"
        f"REJECTED (TRAP): {trap}\n"
        f"REFLEX (ACTION): {action}\n"
        f"{probe_line}"
        f"{spoke_line}"
        f"{manual_line}"
        f"{_HEAVY_BORDER}\n"
    )
    target_stream.write(block)
  return REFLEX_EXIT_CODE


class EmitReflexScript(BaseScript):
  """CLI script runner for emitting Vector 4 Reflex recovery directives."""

  def __init__(self) -> None:
    """Initializes default Vector 4 Reflex CLI fields."""
    super().__init__()
    self.scar_id: str = ""
    self.violation_code: str = ""
    self.trigger: str = ""
    self.rejected: str = ""
    self.reflex: str = ""
    self.target: str = ""
    self.phase_manual: str = ""
    self.as_json: bool = False

  def parse_args(self, args: Optional[List[str]] = None) -> None:
    """Parses named or positional Vector 4 Reflex CLI arguments.

    Args:
      args: Optional CLI argument list.
    """
    super().parse_args(args)
    parser = SilentArgumentParser(
        prog="emit_reflex.py",
        description="Emit a structured Vector 4 Reflex recovery directive on stderr and exit 2 (SCAR-ARCH-0006).",
        epilog=(
            "Examples:\n"
            "  python3 scripts/emit_reflex.py --scar-id GIT-0025 --code UNCLEAN_STATE \\\n"
            "    --trigger 'Dirty tree.' --rejected 'Committing dirty tree.' --reflex 'Clean tree.'\n"
            "  python3 scripts/emit_reflex.py GIT-0025 UNCLEAN_STATE 'Dirty tree.' 'Committing dirty tree.' 'Clean tree.'"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--scar-id",
        dest="opt_scar_id",
        help="Synthetic scar identifier (for example SCAR-GIT-0025 or GIT-0025).",
    )
    parser.add_argument(
        "--code",
        dest="opt_code",
        help="Machine-readable violation code (for example UNCLEAN_INTAKE_STATE).",
    )
    parser.add_argument(
        "--trigger",
        dest="opt_trigger",
        help="Description of the condition that triggered the violation.",
    )
    parser.add_argument(
        "--rejected",
        dest="opt_rejected",
        help="Description of the rejected action or trap.",
    )
    parser.add_argument(
        "--reflex",
        dest="opt_reflex",
        help="Actionable recovery instruction for the agent.",
    )
    parser.add_argument(
        "--target",
        dest="opt_target",
        default="",
        help="Optional Makeflow target identifier (for example T20 or T60) for phase manual resolution.",
    )
    parser.add_argument(
        "--phase-manual",
        dest="opt_phase_manual",
        default="",
        help="Optional explicit reference manual path overriding --target.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Emit the Vector 4 Reflex payload as single-line JSON on stderr.",
    )
    parser.add_argument(
        "positional",
        nargs="*",
        help="Optional 5 positional arguments: <scar_id> <code> <trigger> <rejected> <reflex>.",
    )

    ns = parser.parse_args(self.raw_args)
    named = (
        ns.opt_scar_id,
        ns.opt_code,
        ns.opt_trigger,
        ns.opt_rejected,
        ns.opt_reflex,
    )
    any_named = any(val is not None for val in named)
    all_named = all(val is not None for val in named)

    if ns.positional and any_named:
      parser.error(
          "Do not mix positional arguments with --scar-id/--code/--trigger/--rejected/--reflex flags."
      )
    elif len(ns.positional) == 5 and not any_named:
      raw_scar, raw_code, raw_trigger, raw_rejected, raw_reflex = ns.positional
    elif not ns.positional and all_named:
      raw_scar, raw_code, raw_trigger, raw_rejected, raw_reflex = named
    else:
      parser.error(
          "Provide either --scar-id, --code, --trigger, --rejected, and --reflex "
          "or 5 positional arguments: <scar_id> <code> <trigger> <rejected> <reflex>."
      )

    for label, val in (
        ("scar_id", raw_scar),
        ("code", raw_code),
        ("trigger", raw_trigger),
        ("rejected", raw_rejected),
        ("reflex", raw_reflex),
    ):
      if not val or not val.strip():
        parser.error(f"Required argument '{label}' must not be empty.")

    normalize_scar_id(raw_scar)
    self.scar_id = raw_scar
    self.violation_code = raw_code
    self.trigger = raw_trigger
    self.rejected = raw_rejected
    self.reflex = raw_reflex
    self.target = (ns.opt_target or "").strip()
    self.phase_manual = (ns.opt_phase_manual or "").strip()
    self.as_json = bool(ns.as_json)

  def run(self) -> int:
    """Emits the configured Vector 4 Reflex to ``self.stderr``.

    Returns:
      Integer Vector 4 Reflex exit code (``2``).
    """
    return emit_reflex(
        stderr=self.stderr,
        scar_id=self.scar_id,
        violation_code=self.violation_code,
        trigger=self.trigger,
        rejected=self.rejected,
        reflex=self.reflex,
        as_json=self.as_json,
        target=self.target or None,
        phase_manual=self.phase_manual or None,
    )
