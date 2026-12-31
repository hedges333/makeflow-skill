"""Declarative target configuration, turn-boundary guard, and subagent halt airlock (GH-186, GH-220).

Enforces:
1. Pause gates (T20, T42, T45, T50, T60, T75) and pause-gated shell commands
   (git commit, git push, gh pr merge) require an intervening human USER_INPUT
   turn (SCAR-PROC-0102).
2. Deterministic supervisory halt airlock (SCAR-PROC-0095) blocking concurrent
   Depth-0 supervisor tool calls while Makeflow phase subagents execute.
"""

import io
import json
import os
import re
import time

from lib.active_state import ActiveStateStore
from lib.approval_state import ApprovalStateStore
from lib.reflex import emit_reflex
from lib.review_chat_template import (
    normalize_nbo_display_format,
    validate_review_chat_response,
)
from lib.sync_state import SyncStateStore
from lib.ticket_state import TicketStateStore, canonicalize_ticket_id
from lib.guards.shell_safety import (
    ENV_ASSIGN_RE,
    _expand_shell_subcommands,
    _extract_redirection_targets,
    _extract_shell_substitutions,
    _parse_git_subcommand,
    _preprocess_shell,
    _split_git_args,
    _tokenize_subcommand,
    _unwrap_command_tokens,
)

from lib.guards.t50_commit_prompt import (
    find_latest_t50_commit_prompt_decision,
    is_t50_commit_autopilot_ask_question_call,
    list_t50_commit_prompt_decisions,
    verify_t50_autopilot_ask_question_step,
)

GATE_ENTRY_FILENAME = "gate_entry.json"
ACTIVE_SUBAGENT_FILENAME = "active_subagent.json"
MAKEFLOW_PHASE_WORKERS = frozenset({
    "archaeology-worker",
    "tdd-worker",
    "adversarial-critic",
    "triage-worker",
})
SUPERVISOR_INSPECTION_TOOLS = frozenset({
    "read_file",
    "manage_subagents",
    "ask_question",
    "call_mcp_tool",
    "run_command",
})
_OPENCODE_INSPECTION_TOOLS = frozenset({
    "read",
    "Read",
    "question",
    "AskUserQuestion",
    "bash",
    "Bash",
    "shell",
    "run_terminal_cmd",
})
_ALL_SUPERVISOR_INSPECTION_TOOLS = (
    SUPERVISOR_INSPECTION_TOOLS | _OPENCODE_INSPECTION_TOOLS
)
_READONLY_MAKEFLOW_MCP_TOOLS = frozenset({
    "workflow_get_state",
    "workflow_get_config",
    "workflow_query_scars",
    "workflow_repo_tree",
    "workflow_repo_grep",
    "workflow_git_ancestry",
    "workflow_verify_tree",
    "workflow_safety_check",
    "workflow_poll_ci",
})


def _is_readonly_makeflow_mcp_tool(tool_name):
  """Returns True when tool_name is a read-only Makeflow MCP inspection tool."""
  cleaned = str(tool_name or "").strip()
  for prefix in ("mcp__makeflow__", "makeflow__", "mcp_makeflow_makeflow_"):
    if cleaned.startswith(prefix):
      cleaned = cleaned[len(prefix) :]
      break
  return cleaned in _READONLY_MAKEFLOW_MCP_TOOLS

_MAKE_GOAL_TO_TARGET = {
    "ticket-assigned": "T10",
    "archaeology-verified": "T15",
    "approved-plan": "T20",
    "implementation-diff": "T30",
    "adversarial-review": "T40",
    "triaged-blockers": "T42",
    "approved-review": "T45",
    "commit": "T50",
    "push": "T60",
    "bot-quiescence": "T70",
    "ready-to-land": "T75",
    "land": "T80",
    "codified-scars-consolidated": "T90",
    "finish": "T90",
}
_TARGET_TO_MAKE_GOAL = {
    tid: goal
    for goal, tid in _MAKE_GOAL_TO_TARGET.items()
    if goal != "finish"
}
_GOAL_OR_INIT_TO_TARGET = {"read-init-d": "T00", **_MAKE_GOAL_TO_TARGET}

_SHELL_TOOL_NAMES = frozenset({
    "run_command",
    "Bash",
    "bash",
    "shell",
    "run_terminal_cmd",
})
_ASK_QUESTION_TOOL_NAMES = frozenset({
    "ask_question",
    "question",
    "AskUserQuestion",
})


def _extract_question_option_text(opt):
  """Extracts searchable option text from a string or OpenCode {label, description} dict."""
  if isinstance(opt, str):
    return opt.strip()
  if isinstance(opt, dict):
    parts = [
        str(_unwrap_json_val(opt.get(k) or "")).strip()
        for k in ("label", "description", "title", "value")
    ]
    return " ".join(p for p in parts if p)
  return ""

DEFAULT_TARGETS_CONFIG = {
    "T00": {
        "next": [
            "T10",
            "T15",
            "T20",
            "T30",
            "T40",
            "T42",
            "T45",
            "T50",
            "T60",
            "T70",
            "T75",
            "T80",
            "T90",
        ],
        "recoveryNext": [],
        "pauseGate": False,
        "evidenceKey": None,
        "entryCards": [],
        "gatedCommands": [],
    },
    "T10": {
        "next": ["T15"],
        "recoveryNext": [],
        "pauseGate": False,
        "evidenceKey": None,
        "entryCards": [],
        "gatedCommands": [],
    },
    "T15": {
        "next": ["T20"],
        "recoveryNext": [],
        "pauseGate": False,
        "evidenceKey": None,
        "entryCards": [],
        "gatedCommands": [],
    },
    "T20": {
        "next": ["T30"],
        "recoveryNext": ["T15"],
        "pauseGate": True,
        "evidenceKey": "humanPlanApproved",
        "entryCards": ["20_plan.md"],
        "gatedCommands": [],
    },
    "T30": {
        "next": ["T40"],
        "recoveryNext": ["T20", "T15"],
        "pauseGate": False,
        "evidenceKey": None,
        "entryCards": [],
        "gatedCommands": [],
    },
    "T40": {
        "next": ["T42", "T45"],
        "recoveryNext": ["T30", "T20"],
        "pauseGate": False,
        "evidenceKey": None,
        "entryCards": [],
        "gatedCommands": [],
    },
    "T42": {
        "next": ["T30"],
        "recoveryNext": ["T20", "T15"],
        "pauseGate": True,
        "evidenceKey": "humanBlockerTriageApproved",
        "entryCards": ["40_critic_review.md"],
        "gatedCommands": [],
    },
    "T45": {
        "next": ["T50"],
        "recoveryNext": ["T30", "T20"],
        "pauseGate": True,
        "evidenceKey": "humanReviewApproved",
        "entryCards": ["40_critic_review.md"],
        "gatedCommands": [],
    },
    "T50": {
        "next": ["T60", "T70"],
        "recoveryNext": ["T30"],
        "pauseGate": True,
        "evidenceKey": "humanCommitApproved",
        "entryCards": ["50_commit_msg.txt"],
        "gatedCommands": ["git commit"],
    },
    "T60": {
        "next": ["T70"],
        "recoveryNext": ["T40", "T30"],
        "pauseGate": True,
        "evidenceKey": "humanPushApproved",
        "entryCards": [],
        "gatedCommands": ["git push"],
    },
    "T70": {
        "next": ["T75"],
        "recoveryNext": ["T30"],
        "pauseGate": False,
        "evidenceKey": None,
        "entryCards": [],
        "gatedCommands": [],
    },
    "T75": {
        "next": ["T80"],
        "recoveryNext": ["T30", "T40", "T70"],
        "pauseGate": True,
        "evidenceKey": "humanLandingApproved",
        "entryCards": ["70_bot_triage.md"],
        "gatedCommands": ["gh pr merge", "glab mr merge", "glab mr accept"],
    },
    "T80": {
        "next": ["T90"],
        "recoveryNext": ["T30", "T40", "T60", "T70"],
        "pauseGate": False,
        "evidenceKey": None,
        "entryCards": [],
        "gatedCommands": [],
    },
    "T90": {
        "next": [],
        "recoveryNext": [],
        "pauseGate": False,
        "evidenceKey": None,
        "entryCards": [],
        "gatedCommands": [],
    },
}


def load_targets_config():
  """Loads declarative target config from ``default_config.json`` with fallback.

  Returns:
    Dictionary mapping canonical target IDs to target transition metadata.
  """
  from lib.config.defaults import PLUGIN_ROOT
  cfg_path = os.path.join(
      PLUGIN_ROOT,
      "default_config.json",
  )
  if os.path.isfile(cfg_path):
    try:
      with open(cfg_path, "r", encoding="utf-8") as f:
        data = json.load(f)
      if isinstance(data, dict) and isinstance(data.get("targets"), dict):
        return data["targets"]
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError, TypeError):
      pass
  return DEFAULT_TARGETS_CONFIG


TARGETS_CONFIG = load_targets_config()

PAUSE_GATE_TARGETS = frozenset(
    tid for tid, meta in TARGETS_CONFIG.items() if meta.get("pauseGate")
)

PAUSE_GATE_ENTRIES = frozenset(
    (src_t, dst_t)
    for src_t, meta in TARGETS_CONFIG.items()
    for dst_t in list(meta.get("next", ())) + list(meta.get("recoveryNext", ()))
    if dst_t in PAUSE_GATE_TARGETS
)

PAUSE_GATE_EXITS = {
    (tid, next_t): meta["evidenceKey"]
    for tid, meta in TARGETS_CONFIG.items()
    if meta.get("pauseGate") and meta.get("evidenceKey")
    for next_t in meta.get("next", ())
}

GATE_EVIDENCE_KEYS = dict(PAUSE_GATE_EXITS)

VALID_TRANSITIONS = {
    tid: set(meta.get("next", ())) | set(meta.get("recoveryNext", ()))
    for tid, meta in TARGETS_CONFIG.items()
}

_PAUSE_GATE_EXIT_DEST_SOURCES = {}
for _src_t, _dst_t in PAUSE_GATE_EXITS:
  _PAUSE_GATE_EXIT_DEST_SOURCES.setdefault(_dst_t, set()).add(_src_t)

RECOVERY_TRANSITIONS = frozenset(
    (src_t, dst_t)
    for src_t, meta in TARGETS_CONFIG.items()
    for dst_t in meta.get("recoveryNext", ())
)

EXPLICIT_FROM_RECOVERY_TRANSITIONS = frozenset(
    (src_t, dst_t)
    for (src_t, dst_t) in RECOVERY_TRANSITIONS
    if dst_t in _PAUSE_GATE_EXIT_DEST_SOURCES
)

_PAUSE_GATED_COMMAND_TUPLES = frozenset(
    tuple(cmd_spec.split())
    for meta in TARGETS_CONFIG.values()
    if meta.get("pauseGate")
    for cmd_spec in meta.get("gatedCommands", ())
    if isinstance(cmd_spec, str) and cmd_spec.strip()
)


def _unwrap_json_val(val):
  """Unwraps JSON-encoded string values found in compact transcript.jsonl."""
  if isinstance(val, str):
    stripped = val.strip()
    if stripped and stripped[0] in ('"', "{", "["):
      try:
        return json.loads(stripped)
      except (json.JSONDecodeError, ValueError, TypeError):
        return val
  return val


def load_transcript_steps(transcript_path):
  """Loads JSONL steps from ``transcript_path`` safely.

  Args:
    transcript_path: Path to the conversation transcript JSONL file.

  Returns:
    Ordered list of parsed step dictionaries, or an empty list if unreadable.
  """
  if not transcript_path or not isinstance(transcript_path, str):
    return []
  if not os.path.isfile(transcript_path):
    return []
  steps = []
  try:
    with open(transcript_path, "r", encoding="utf-8") as f:
      for line in f:
        line_s = line.strip()
        if not line_s:
          continue
        try:
          obj = json.loads(line_s)
          if isinstance(obj, dict):
            steps.append(obj)
        except (json.JSONDecodeError, ValueError, TypeError):
          continue
  except (OSError, UnicodeDecodeError):
    return []
  if steps:
    from lib.grok_hook_bridge import (
        is_grok_transcript_record,
        normalize_grok_transcript_records,
    )

    if any(is_grok_transcript_record(st) for st in steps):
      return normalize_grok_transcript_records(steps)
  return steps


def _infer_shell_current_target(
    resolved_state_dir, prior_target="", next_target=""
):
  """Infers currentTarget for a shell advance call when FROM is omitted."""
  if prior_target:
    return prior_target
  if not resolved_state_dir:
    return "T00"

  entry = read_gate_entry(resolved_state_dir)
  if entry and next_target and entry.get("gate") == next_target:
    from_t = str(entry.get("fromTarget") or "").strip()
    if from_t:
      return from_t

  try:
    from lib.gates.state_machine import infer_current_target

    inferred = infer_current_target(resolved_state_dir, next_target=next_target)
    if inferred and inferred != "T00":
      return inferred
  except ImportError:
    infer_current_target = None

  if entry and entry.get("gate") and entry.get("gate") != next_target:
    return str(entry["gate"]).strip()

  if infer_current_target is not None:
    return infer_current_target(resolved_state_dir, next_target=next_target)
  return "T00"


def _resolve_shell_state_dirs(makefile_arg, dir_arg, default_state_dir):
  """Resolves (workspace_dir, state_dir) from make -f / -C flags."""
  raw_mf = (makefile_arg or "").replace("\\", "/")
  raw_dir = (dir_arg or "").replace("\\", "/").rstrip("/")
  mf_norm = os.path.normpath(raw_mf).replace("\\", "/") if raw_mf else ""
  dir_norm = os.path.normpath(raw_dir).replace("\\", "/") if raw_dir else ""
  is_state_mk = (
      mf_norm == ".workflow/state/Makefile"
      or mf_norm.endswith("/.workflow/state/Makefile")
      or (
          mf_norm in ("", ".", "Makefile")
          and (
              dir_norm == ".workflow/state"
              or dir_norm.endswith("/.workflow/state")
          )
      )
  )
  if not is_state_mk:
    return None, None

  if mf_norm == ".workflow/state/Makefile" or mf_norm.endswith(
      "/.workflow/state/Makefile"
  ):
    if os.path.isabs(mf_norm):
      st_dir = os.path.dirname(mf_norm)
      return os.path.dirname(os.path.dirname(st_dir)), st_dir
    if dir_norm:
      st_dir = os.path.normpath(os.path.join(dir_norm, os.path.dirname(mf_norm)))
      return os.path.dirname(os.path.dirname(st_dir)), st_dir
  elif (
      dir_norm == ".workflow/state" or dir_norm.endswith("/.workflow/state")
  ) and os.path.isabs(dir_norm):
    return os.path.dirname(os.path.dirname(dir_norm)), dir_norm

  ws_dir = (
      os.path.dirname(os.path.dirname(os.path.abspath(default_state_dir)))
      if default_state_dir
      else ""
  )
  return ws_dir, default_state_dir


def _parse_make_tokens(rem):
  """Extracts (makefile_arg, dir_arg, make_vars, goals) from make tokens."""
  makefile_arg = ""
  dir_arg = ""
  make_vars = {}
  goals = []
  idx = 0
  while idx < len(rem):
    tok = rem[idx]
    if tok in ("-f", "--file", "--makefile") and idx + 1 < len(rem):
      makefile_arg = rem[idx + 1]
      idx += 2
      continue
    if tok.startswith("-f") and len(tok) > 2:
      makefile_arg = tok[2:]
    elif tok.startswith(("--file=", "--makefile=")):
      makefile_arg = tok.split("=", 1)[1]
    elif tok in ("-C", "--directory") and idx + 1 < len(rem):
      dir_arg = rem[idx + 1]
      idx += 2
      continue
    elif tok.startswith("-C") and len(tok) > 2:
      dir_arg = tok[2:]
    elif tok.startswith("--directory="):
      dir_arg = tok.split("=", 1)[1]
    elif tok in ("-I", "--include-dir", "-W", "--what-if", "-o", "--old-file"):
      idx += 2
      continue
    elif not tok.startswith("-") and "=" in tok:
      key, val = tok.split("=", 1)
      make_vars[key.strip()] = val.strip()
    elif not tok.startswith("-"):
      goals.append(tok.strip())
    idx += 1
  return makefile_arg, dir_arg, make_vars, goals


def _build_shell_adv_record(
    curr_t,
    next_t,
    approved_raw,
    complete,
    dirs,
    from_omitted=False,
    autopilot_raw="",
):
  """Builds a normalized advance-call dict from parsed shell parameters.

  Args:
    curr_t: Resolved source target ID (explicit or inferred).
    next_t: Canonical destination target ID.
    approved_raw: Raw ``APPROVED`` / ``--approved`` value from the command.
    complete: True when the command invokes ``finish`` completion.
    dirs: Tuple ``(workspace_dir, state_dir)``.
    from_omitted: True when the shell command omitted explicit ``FROM``/``--from``.
    autopilot_raw: Raw deprecated ``AUTOPILOT`` / ``--autopilot`` flag value.

  Returns:
    Normalized advance-call dictionary preserving structural exit metadata.
  """
  ws_dir, st_dir = dirs
  ev = {}
  if complete:
    ev["complete"] = True
  is_approved = str(approved_raw or "").strip().lower() in (
      "1",
      "true",
      "yes",
  )
  has_deprecated_autopilot = bool(str(autopilot_raw or "").strip())
  gate_key = PAUSE_GATE_EXITS.get((curr_t, next_t))
  if gate_key and is_approved:
    ev[gate_key] = True
  return {
      "currentTarget": curr_t,
      "nextTarget": next_t,
      "evidence": ev,
      "workspaceDir": ws_dir or "",
      "stateDir": st_dir or "",
      "fromOmitted": bool(from_omitted),
      "approved": is_approved,
      "deprecatedAutopilot": has_deprecated_autopilot,
  }


def _consume_workflow_gates_entry(exe, args):
  """Strips python/module wrapper tokens if invocation targets workflow_gates."""
  base = os.path.basename(exe).lower()
  if base.startswith("python"):
    is_mod = False
    while args and args[0].startswith("-"):
      flag = args.pop(0)
      if flag == "-m":
        is_mod = True
        break
      if flag.startswith("-m") and len(flag) > 2:
        args.insert(0, flag[2:])
        is_mod = True
        break
    if not args:
      return False
    target = args.pop(0).replace("\\", "/")
    if is_mod:
      return target in (
          "scripts.workflow_gates",
          "lib.gates.workflow_gates",
          "workflow_gates",
      )
    return target.endswith("workflow_gates.py")
  return base == "workflow_gates.py"


def _resolve_complete_sync_target(raw_return_to, state_dir):
  """Resolves the destination target ID for a ``complete-sync`` command."""
  cleaned = str(raw_return_to or "").strip()
  if cleaned:
    mapped = _GOAL_OR_INIT_TO_TARGET.get(cleaned.lower(), cleaned.upper())
    if mapped in TARGETS_CONFIG:
      return mapped
  if state_dir and os.path.isdir(state_dir):
    sync_state = SyncStateStore(state_dir).load()
    if sync_state is not None and sync_state.return_target in TARGETS_CONFIG:
      return sync_state.return_target
  return "T30"


def _parse_workflow_gates_cli_advance(exe, rem, cwd_dir, default_state_dir, ctx):
  """Extracts an advance record from direct workflow_gates.py CLI tokens."""
  args = list(rem)
  if not _consume_workflow_gates_entry(exe, args):
    return None
  is_complete_sync = "complete-sync" in args
  is_nbo_relock = "relock-nbo-remediation" in args
  if "advance" not in args and not is_complete_sync and not is_nbo_relock:
    return None
  prior, prefix_env = ctx if isinstance(ctx, tuple) else (str(ctx or ""), {})

  repo_root = cwd_dir or ""
  raw_from, raw_to, raw_return_to, approved, autopilot_raw = "", "", "", "", ""
  complete, use_make_env = False, False
  idx = 0
  while idx < len(args):
    tok = args[idx]
    if tok == "--repo-root" and idx + 1 < len(args):
      repo_root, idx = args[idx + 1], idx + 2
      continue
    if tok.startswith("--repo-root="):
      repo_root = tok.split("=", 1)[1]
    elif tok == "--from" and idx + 1 < len(args):
      raw_from, idx = args[idx + 1], idx + 2
      continue
    elif tok.startswith("--from="):
      raw_from = tok.split("=", 1)[1]
    elif tok == "--to" and idx + 1 < len(args):
      raw_to, idx = args[idx + 1], idx + 2
      continue
    elif tok.startswith("--to="):
      raw_to = tok.split("=", 1)[1]
    elif tok == "--return-to" and idx + 1 < len(args):
      raw_return_to, idx = args[idx + 1], idx + 2
      continue
    elif tok.startswith("--return-to="):
      raw_return_to = tok.split("=", 1)[1]
    elif tok == "--approved":
      if idx + 1 < len(args) and not args[idx + 1].startswith("-"):
        approved, idx = args[idx + 1], idx + 2
      else:
        approved, idx = "1", idx + 1
      continue
    elif tok.startswith("--approved="):
      approved = tok.split("=", 1)[1]
    elif tok == "--autopilot":
      if idx + 1 < len(args) and not args[idx + 1].startswith("-"):
        autopilot_raw, idx = args[idx + 1], idx + 2
      else:
        autopilot_raw, idx = "1", idx + 1
      continue
    elif tok.startswith("--autopilot="):
      autopilot_raw = tok.split("=", 1)[1]
    elif tok == "--complete":
      complete = True
    elif tok == "--make-env":
      use_make_env = True
    idx += 1

  if use_make_env and prefix_env:
    raw_from = raw_from or prefix_env.get("FROM", "")
    raw_to = raw_to or prefix_env.get("TO", "")
    raw_return_to = raw_return_to or prefix_env.get("RETURN_TO", "")
    approved = approved or prefix_env.get("APPROVED", "")
    autopilot_raw = autopilot_raw or prefix_env.get("AUTOPILOT", "")

  eff_root = "" if repo_root in ("", ".") else repo_root
  st_dir = (
      os.path.join(eff_root, ".workflow", "state")
      if eff_root
      else default_state_dir
  )
  if is_complete_sync:
    next_t = _resolve_complete_sync_target(raw_return_to, st_dir)
  elif is_nbo_relock:
    next_t = "T45"
  else:
    next_t = _GOAL_OR_INIT_TO_TARGET.get(raw_to, raw_to)
    if raw_to == "finish":
      complete = True
  if not next_t:
    return None
  curr_t = (
      "T40"
      if is_nbo_relock
      else (
          _GOAL_OR_INIT_TO_TARGET.get(raw_from, raw_from)
          if raw_from
          else _infer_shell_current_target(st_dir, prior, next_target=next_t)
      )
  )
  return _build_shell_adv_record(
      curr_t,
      next_t,
      approved,
      complete,
      (eff_root, st_dir),
      from_omitted=(
          False if (is_complete_sync or is_nbo_relock) else not bool(raw_from)
      ),
      autopilot_raw=autopilot_raw,
  )


def _unwrap_tokens_preserving_env(tokens):
  """Unwraps command tokens while capturing leading KEY=VALUE assignments."""
  exe, rem = _unwrap_command_tokens(tokens)
  if not exe or exe == "SHELL_C":
    return exe, rem, {}
  prefix_end = max(0, len(tokens) - len(rem) - 1)
  env_vars = {}
  idx = 0
  while idx < prefix_end:
    tok = tokens[idx]
    if tok in ("-i", "--ignore-environment"):
      env_vars.clear()
    elif tok in ("-u", "--unset") and idx + 1 < prefix_end:
      env_vars.pop(tokens[idx + 1], None)
      idx += 2
      continue
    elif tok in (
        "-C",
        "--chdir",
        "-g",
        "-D",
        "-h",
        "-p",
        "-r",
        "-t",
        "-T",
        "-U",
    ):
      idx += 2
      continue
    elif ENV_ASSIGN_RE.match(tok):
      key, val = tok.split("=", 1)
      env_vars[key.strip()] = val.strip()
    idx += 1
  return exe, rem, env_vars


def _extract_shell_advance_calls(cmd_str, default_state_dir=""):
  """Extracts Makeflow target advance calls from a shell command string."""
  if not cmd_str or not isinstance(cmd_str, str):
    return []
  extracted = []
  cwd_override = ""
  prior_target = ""

  for subcmd in _expand_shell_subcommands(cmd_str):
    for tokens in _tokenize_subcommand(subcmd):
      exe, rem, prefix_env = _unwrap_tokens_preserving_env(tokens)
      if not exe:
        continue
      base_exe = os.path.basename(exe).lower()
      if base_exe == "cd" and rem:
        cwd_override = rem[0]
        continue

      if base_exe in ("make", "gmake"):
        mf_arg, dir_arg, make_arg_vars, goals = _parse_make_tokens(rem)
        mvars = {**prefix_env, **make_arg_vars}
        ws_dir, st_dir = _resolve_shell_state_dirs(
            mf_arg, dir_arg or cwd_override, default_state_dir
        )
        if st_dir is None and ws_dir is None:
          continue
        for goal in goals:
          complete = goal == "finish"
          is_complete_sync = goal == "complete-sync"
          is_nbo_relock = goal == "relock-nbo-remediation"
          if goal in _MAKE_GOAL_TO_TARGET:
            next_t = _MAKE_GOAL_TO_TARGET[goal]
          elif goal == "advance":
            raw_to = mvars.get("TO", "")
            complete = complete or (raw_to == "finish")
            next_t = _GOAL_OR_INIT_TO_TARGET.get(raw_to, raw_to)
          elif is_complete_sync:
            next_t = _resolve_complete_sync_target(
                mvars.get("RETURN_TO", ""), st_dir
            )
          elif is_nbo_relock:
            next_t = "T45"
          else:
            continue
          if not next_t:
            continue
          raw_from = mvars.get("FROM", "")
          curr_t = (
              "T40"
              if is_nbo_relock
              else (
                  _GOAL_OR_INIT_TO_TARGET.get(raw_from, raw_from)
                  if raw_from
                  else _infer_shell_current_target(
                      st_dir, prior_target, next_target=next_t
                  )
              )
          )
          rec = _build_shell_adv_record(
              curr_t,
              next_t,
              mvars.get("APPROVED"),
              complete,
              (ws_dir, st_dir),
              from_omitted=(
                  False
                  if (is_complete_sync or is_nbo_relock)
                  else not bool(raw_from)
              ),
              autopilot_raw=mvars.get("AUTOPILOT", ""),
          )
          extracted.append(rec)
          prior_target = next_t
        continue

      cli_rec = _parse_workflow_gates_cli_advance(
          exe, rem, cwd_override, default_state_dir, (prior_target, prefix_env)
      )
      if cli_rec is not None:
        extracted.append(cli_rec)
        prior_target = cli_rec["nextTarget"]

  return extracted


def extract_advance_target_calls(tool_calls, default_state_dir=""):
  """Extracts normalized ``workflow_advance_target`` calls from a list of ``tool_calls``.

  Args:
    tool_calls: Sequence of serialized tool-call dictionaries from a transcript step.
    default_state_dir: Optional fallback ``.workflow/state`` directory path.

  Returns:
    List of normalized target-transition dictionaries.
  """
  if not isinstance(tool_calls, list):
    return []
  results = []
  for tc in tool_calls:
    if not isinstance(tc, dict):
      continue
    name = _unwrap_json_val(tc.get("name", ""))
    raw_args = _unwrap_json_val(tc.get("args", {}))
    if not isinstance(raw_args, dict):
      continue

    if name in _SHELL_TOOL_NAMES:
      cmd_line = _unwrap_json_val(
          raw_args.get("CommandLine")
          or raw_args.get("command")
          or raw_args.get("cmd")
          or ""
      )
      results.extend(
          _extract_shell_advance_calls(str(cmd_line), default_state_dir)
      )
      continue

    inner_args = None
    if name == "call_mcp_tool":
      tool_name = _unwrap_json_val(raw_args.get("ToolName", ""))
      if tool_name == "workflow_advance_target":
        cand = _unwrap_json_val(raw_args.get("Arguments", {}))
        if isinstance(cand, dict):
          inner_args = cand
    elif name in (
        "workflow_advance_target",
        "mcp_makeflow_makeflow_workflow_advance_target",
        "makeflow__workflow_advance_target",
        "mcp__makeflow__workflow_advance_target",
    ) or (isinstance(name, str) and name.endswith("_workflow_advance_target")):
      inner_args = raw_args

    if isinstance(inner_args, dict):
      curr_t = _unwrap_json_val(inner_args.get("currentTarget", ""))
      next_t = _unwrap_json_val(inner_args.get("nextTarget", ""))
      ev = _unwrap_json_val(inner_args.get("evidence", {}))
      ws_dir = _unwrap_json_val(inner_args.get("workspaceDir", ""))
      st_dir = _unwrap_json_val(inner_args.get("stateDir", ""))
      results.append({
          "currentTarget": str(curr_t).strip() if curr_t else "",
          "nextTarget": str(next_t).strip() if next_t else "",
          "evidence": ev if isinstance(ev, dict) else {},
          "workspaceDir": str(ws_dir).strip() if ws_dir else "",
          "stateDir": str(st_dir).strip() if st_dir else "",
          "deprecatedAutopilot": bool(
              isinstance(ev, dict) and ev.get("autopilotApproved")
          ),
      })
  return results


def extract_arm_autopilot_calls(tool_calls, default_state_dir=""):
  """Extracts shell invocations targeting ``arm-autopilot`` from ``tool_calls``.

  Args:
    tool_calls: Sequence of serialized tool-call dictionaries.
    default_state_dir: Optional fallback ``.workflow/state`` directory path.

  Returns:
    List of dicts with ``workspaceDir`` and ``stateDir`` for each matching call.
  """
  if not isinstance(tool_calls, list):
    return []
  extracted = []
  for tc in tool_calls:
    cmd_str = _extract_shell_tool_command(tc)
    if not cmd_str:
      continue
    cwd_override = ""
    for subcmd in _expand_shell_subcommands(cmd_str):
      for tokens in _tokenize_subcommand(subcmd):
        exe, rem, _ = _unwrap_tokens_preserving_env(tokens)
        if not exe:
          continue
        base_exe = os.path.basename(exe).lower()
        if base_exe == "cd" and rem:
          cwd_override = rem[0]
          continue
        if base_exe in ("make", "gmake"):
          mf_arg, dir_arg, _, goals = _parse_make_tokens(rem)
          ws_dir, st_dir = _resolve_shell_state_dirs(
              mf_arg, dir_arg or cwd_override, default_state_dir
          )
          if (st_dir is not None or ws_dir is not None) and (
              "arm-autopilot" in goals
          ):
            extracted.append({
                "workspaceDir": ws_dir or "",
                "stateDir": st_dir or "",
            })
          continue
        cli_args = list(rem)
        if _consume_workflow_gates_entry(exe, cli_args) and (
            "arm-autopilot" in cli_args
        ):
          repo_root = cwd_override or ""
          idx = 0
          while idx < len(cli_args):
            tok = cli_args[idx]
            if tok == "--repo-root" and idx + 1 < len(cli_args):
              repo_root, idx = cli_args[idx + 1], idx + 2
              continue
            if tok.startswith("--repo-root="):
              repo_root = tok.split("=", 1)[1]
            idx += 1
          eff_root = "" if repo_root in ("", ".") else repo_root
          st_dir = (
              os.path.join(eff_root, ".workflow", "state")
              if eff_root
              else default_state_dir
          )
          extracted.append({
              "workspaceDir": eff_root,
              "stateDir": st_dir or "",
          })
  return extracted


AUTOPILOT_COMPOSITE_GATES = frozenset({
    "autopilot-commit-push",
    "autopilot-land",
    "autopilot-finalize",
})


def extract_autopilot_composite_calls(tool_calls, default_state_dir=""):
  """Extracts shell invocations targeting composite Post-Commit Autopilot gates.

  Matches ``make -f .workflow/state/Makefile autopilot-*``,
  ``make -C .workflow/state autopilot-*``, and ``workflow_gates.py ... autopilot-*``.

  Args:
    tool_calls: Sequence of serialized tool-call dictionaries.
    default_state_dir: Optional fallback ``.workflow/state`` directory path.

  Returns:
    List of dicts with ``gate``, ``workspaceDir``, and ``stateDir`` per matched
    composite target invocation.
  """
  if not isinstance(tool_calls, list):
    return []
  extracted = []
  for tc in tool_calls:
    cmd_str = _extract_shell_tool_command(tc)
    if not cmd_str:
      continue
    cwd_override = ""
    for subcmd in _expand_shell_subcommands(cmd_str):
      for tokens in _tokenize_subcommand(subcmd):
        exe, rem, _ = _unwrap_tokens_preserving_env(tokens)
        if not exe:
          continue
        base_exe = os.path.basename(exe).lower()
        if base_exe == "cd" and rem:
          cwd_override = rem[0]
          continue
        if base_exe in ("make", "gmake"):
          mf_arg, dir_arg, _, goals = _parse_make_tokens(rem)
          ws_dir, st_dir = _resolve_shell_state_dirs(
              mf_arg, dir_arg or cwd_override, default_state_dir
          )
          if st_dir is not None or ws_dir is not None:
            for goal in goals:
              if goal in AUTOPILOT_COMPOSITE_GATES:
                extracted.append({
                    "gate": goal,
                    "workspaceDir": ws_dir or "",
                    "stateDir": st_dir or "",
                })
          continue
        cli_args = list(rem)
        if _consume_workflow_gates_entry(exe, cli_args):
          repo_root = cwd_override or ""
          subcmd_gate = ""
          idx = 0
          _top_val_flags = frozenset({"--repo-root", "--lock-dir"})
          while idx < len(cli_args):
            tok = cli_args[idx]
            if tok == "--repo-root" and idx + 1 < len(cli_args):
              repo_root, idx = cli_args[idx + 1], idx + 2
              continue
            if tok.startswith("--repo-root="):
              repo_root = tok.split("=", 1)[1]
              idx += 1
              continue
            if tok in _top_val_flags and idx + 1 < len(cli_args):
              idx += 2
              continue
            if tok.startswith("-"):
              idx += 1
              continue
            if not subcmd_gate:
              subcmd_gate = tok
            break
          if subcmd_gate in AUTOPILOT_COMPOSITE_GATES:
            eff_root = "" if repo_root in ("", ".") else repo_root
            st_dir = (
                os.path.join(eff_root, ".workflow", "state")
                if eff_root
                else default_state_dir
            )
            extracted.append({
                "gate": subcmd_gate,
                "workspaceDir": eff_root,
                "stateDir": st_dir or "",
            })
  return extracted


def extract_cancel_calls(tool_calls, default_state_dir=""):
  """Extracts shell invocations targeting Makeflow ``cancel`` from ``tool_calls``.

  Matches ``make -f .workflow/state/Makefile cancel``,
  ``make -C .workflow/state cancel``, and ``workflow_gates.py ... cancel`` while
  ignoring unrelated project-root ``make cancel`` invocations.

  Args:
    tool_calls: Sequence of serialized tool-call dictionaries.
    default_state_dir: Optional fallback ``.workflow/state`` directory path.

  Returns:
    List of dicts with ``workspaceDir`` and ``stateDir`` for each matching call.
  """
  if not isinstance(tool_calls, list):
    return []
  extracted = []
  for tc in tool_calls:
    cmd_str = _extract_shell_tool_command(tc)
    if not cmd_str:
      continue
    cwd_override = ""
    for subcmd in _expand_shell_subcommands(cmd_str):
      for tokens in _tokenize_subcommand(subcmd):
        exe, rem, _ = _unwrap_tokens_preserving_env(tokens)
        if not exe:
          continue
        base_exe = os.path.basename(exe).lower()
        if base_exe == "cd" and rem:
          cwd_override = rem[0]
          continue
        if base_exe in ("make", "gmake"):
          mf_arg, dir_arg, _, goals = _parse_make_tokens(rem)
          ws_dir, st_dir = _resolve_shell_state_dirs(
              mf_arg, dir_arg or cwd_override, default_state_dir
          )
          if (st_dir is not None or ws_dir is not None) and ("cancel" in goals):
            extracted.append({
                "workspaceDir": ws_dir or "",
                "stateDir": st_dir or "",
            })
          continue
        cli_args = list(rem)
        if _consume_workflow_gates_entry(exe, cli_args):
          repo_root = cwd_override or ""
          subcommand = ""
          idx = 0
          while idx < len(cli_args):
            tok = cli_args[idx]
            if tok == "--repo-root" and idx + 1 < len(cli_args):
              repo_root, idx = cli_args[idx + 1], idx + 2
              continue
            if tok.startswith("--repo-root="):
              repo_root = tok.split("=", 1)[1]
              idx += 1
              continue
            if tok == "--lock-dir" and idx + 1 < len(cli_args):
              idx += 2
              continue
            if tok.startswith("--lock-dir=") or tok in ("--json", "--make-env"):
              idx += 1
              continue
            if tok.startswith("-"):
              idx += 1
              continue
            subcommand = tok
            break
          if subcommand == "cancel":
            eff_root = "" if repo_root in ("", ".") else repo_root
            st_dir = (
                os.path.join(eff_root, ".workflow", "state")
                if eff_root
                else default_state_dir
            )
            extracted.append({
                "workspaceDir": eff_root,
                "stateDir": st_dir or "",
            })
  return extracted


_CANCEL_VERB_RE = re.compile(
    r"\b(?:cancel|cancellation|abort|abandon|drop|withdraw)\b",
    re.IGNORECASE,
)
_CANCEL_DECLINE_RE = re.compile(
    r"(?:\b(?:don'?t|do\s+not|never|not|avoid|refuse\s+to|hold\s+off\s+on)\s+"
    r"(?:please\s+)?(?:cancel|abort|abandon|drop|withdraw)\b)"
    r"|(?:\b(?:no\s+cancellation|keep\s+(?:working|going|this\s+ticket|the\s+ticket|it\s+open))\b)"
    r"|(?:\b(?:cancellation|cancel)\s+(?:is\s+)?(?:denied|declined|refused|rejected|not\s+approved)\b)",
    re.IGNORECASE,
)
_CANCEL_TOPIC_VERB_RE = re.compile(
    r"\b(?:implement|add|build|create|fix|edit|change|update|test|document|"
    r"explain|describe|review|design|plan|work\s+on|start\s+work\s+on)\b"
    r"[^.!?\n]*\b(?:make\s+cancel|cancel\s+(?:target|gate|feature|command|"
    r"guard|support|workflow|lifecycle|status))\b",
    re.IGNORECASE,
)
_CANCEL_INTERROGATIVE_RE = re.compile(
    r"(?:^|[.!?\n]\s*)(?:what|how|why|when|where|which|who|should|can|could|"
    r"would|is|are|does|do|did|will)\b[^.!?\n]*"
    r"\b(?:cancel|abort|abandon|drop|withdraw)\b",
    re.IGNORECASE,
)
_CANCEL_AFFIRM_PATTERNS = (
    re.compile(
        r"^\s*(?:yes|no|ok|okay|sure|please|go\s+ahead|confirmed?)?"
        r"[\s,!.:;-]*(?:please\s+)?(?:cancel|abort|abandon)"
        r"(?:\s+(?:it|this|now|please))?[\s.!]*$",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:please\s+|go\s+ahead\s+and\s+|ok(?:ay)?,?\s+|yes,?\s+)?"
        r"(?:run|execute|invoke|call)\s+(?:the\s+)?"
        r"(?:make\s+(?:-f\s+\S+\s+)?cancel|workflow_gates\.py\b[^\n]*\bcancel)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:cancel|abort|abandon|drop|withdraw)\s+"
        r"(?:this\s+|the\s+|active\s+|current\s+)?"
        r"(?:ticket|issue|work|workflow|branch|pr|pull\s+request|task|"
        r"(?:gh|gl|op|local)-\d+|#\d+)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"(?:^|[.!?\n]\s*)(?:yes|no|ok|okay|sure|please|go\s+ahead|confirmed?)?"
        r"[\s,!.:;-]*(?:please\s+)?(?:cancel|abort|abandon)\s+"
        r"(?:it|this)(?=$|[\s,!.:;])",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:confirm|approve|authorize)\s+(?:the\s+|this\s+)?"
        r"(?:ticket\s+)?(?:cancel|cancellation|abort|abandonment)\b",
        re.IGNORECASE,
    ),
)


def human_message_declines_cancel(text):
  """Returns True when human chat text explicitly refuses ticket cancellation.

  Args:
    text: Raw content string from a verified human ``USER_INPUT`` step.

  Returns:
    True when the message declines or prohibits canceling the ticket, else False.
  """
  if not isinstance(text, str) or not text.strip():
    return False
  return _CANCEL_DECLINE_RE.search(text) is not None


def human_message_authorizes_cancel(text):
  """Returns True when human chat text explicitly requests or confirms cancellation.

  Rejects refusals, interrogative questions, and feature-topic mentions such as
  implementing ``make cancel`` itself.

  Args:
    text: Raw content string from a verified human ``USER_INPUT`` step.

  Returns:
    True when the message explicitly authorizes ticket cancellation, else False.
  """
  if not isinstance(text, str) or not text.strip():
    return False
  stripped = text.strip()
  if not _CANCEL_VERB_RE.search(stripped):
    return False
  if human_message_declines_cancel(stripped):
    return False
  if _CANCEL_TOPIC_VERB_RE.search(stripped):
    return False
  if _CANCEL_INTERROGATIVE_RE.search(stripped):
    return False
  for sentence in re.split(r"(?<=[.!?\n])\s+", stripped):
    if _CANCEL_VERB_RE.search(sentence) and "?" in sentence:
      return False
  return any(pat.search(stripped) for pat in _CANCEL_AFFIRM_PATTERNS)


def verify_human_cancel_authorization(state_dir, transcript_path=""):
  """Verifies whether a ``PreToolUse`` ``make cancel`` call has human authorization.

  Enforces ``SCAR-PROC-0102`` fail-closed:
  - Returns ``("deny", reason)`` when a readable transcript proves the latest
    human ``USER_INPUT`` step did not request cancellation or explicitly
    declined it.
  - Returns ``("force_ask", reason)`` when the latest human turn explicitly
    requested or confirmed cancellation, or when no readable transcript exists.

  Args:
    state_dir: Path to ``.workflow/state``.
    transcript_path: Optional active session transcript JSONL path.

  Returns:
    Tuple ``(decision, reason)`` where ``decision`` is ``"deny"`` or
    ``"force_ask"``.
  """
  entry = read_gate_entry(state_dir) if state_dir else None
  eff_transcript = str(transcript_path or "").strip() or (
      str(entry.get("transcriptPath") or "").strip() if entry else ""
  )
  if not eff_transcript or not os.path.isfile(eff_transcript):
    return (
        "force_ask",
        "SCAR-PROC-0102 Ticket Cancellation Gate: Running 'make cancel'"
        " requires explicit operator confirmation (no readable session"
        " transcript is available to verify prior chat approval).",
    )

  steps = load_transcript_steps(eff_transcript)
  if not steps:
    return (
        "force_ask",
        "SCAR-PROC-0102 Ticket Cancellation Gate: Running 'make cancel'"
        " requires explicit operator confirmation (session transcript is"
        " empty).",
    )

  last_user_step = None
  for st in reversed(steps):
    if is_human_user_input_step(st):
      last_user_step = st
      break

  if last_user_step is None:
    return (
        "deny",
        "BLOCKED: [SCAR-PROC-0102] UNAPPROVED_TICKET_CANCEL: Cannot run"
        " 'make cancel' because no human USER_INPUT turn exists in the"
        " session transcript. Stop tool calls and ask the operator in plain"
        " chat to confirm cancellation.",
    )

  full_map = (
      _load_full_step_content_map(eff_transcript)
      if isinstance(last_user_step.get("truncated_fields"), list)
      else None
  )
  user_text = _extract_step_text(
      last_user_step,
      transcript_path=eff_transcript,
      full_content_map=full_map,
  )
  if human_message_declines_cancel(user_text):
    return (
        "deny",
        "BLOCKED: [SCAR-PROC-0102] UNAPPROVED_TICKET_CANCEL: The latest human"
        " USER_INPUT turn declined ticket cancellation. Keep the ticket"
        " active.",
    )
  if not human_message_authorizes_cancel(user_text):
    return (
        "deny",
        "BLOCKED: [SCAR-PROC-0102] UNAPPROVED_TICKET_CANCEL: Unilateral agent"
        " ticket cancellation is prohibited. The latest human USER_INPUT turn"
        " did not request or confirm canceling this ticket. Stop tool calls,"
        " explain the reason in plain chat, and wait for explicit human"
        " confirmation before running 'make -f .workflow/state/Makefile cancel'.",
    )

  return (
      "force_ask",
      "SCAR-PROC-0102 Ticket Cancellation Gate: Approve to run 'make cancel'"
      " and transition the active ticket to CANCELED.",
  )


_AUTOPILOT_TOKEN_RE = re.compile(r"\b(?:autopilot|auto[- ]pilot)\b", re.IGNORECASE)
_AUTOPILOT_TOPIC_AFTER_RE = (
    r"(?!\s+(?:wording|text|docs?|documentation|pr|pull\s+request|ticket|issue|"
    r"feature|branch|code|tests?|spec|plan|message|section|title|comment|headline|"
    r"logic|guard|mode\s+docs?)\b)"
)
_AUTOPILOT_AFFIRM_PATTERNS = (
    re.compile(
        r"^\s*(?:yes|ok|okay|approved|commit\s+approved|go\s+ahead|proceed|lgtm|sure|please)?"
        r"[\s,!.:;-]*(?:with\s+|on\s+|in\s+)?(?:post[- ]commit\s+)?(?:autopilot|auto[- ]pilot)"
        r"(?:\s+(?:mode|on|enabled|armed|active|please|now|to\s+[^?]+|through\s+[^?]+|until\s+[^?]+))?"
        r"[\s.!]*$",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:enable|arm|activate|turn\s+on|switch\s+on|engage|use|run|"
        r"run\s+(?:with|on|in)|proceed\s+(?:with|on|in)|go\s+(?:with|on)|"
        r"go\s+ahead\s+(?:with|on|in)|continue\s+(?:with|on)|commit\s+with|"
        r"approved?\s+(?:with|on)|opt[- ]?in(?:to)?|authorize|approve)\s+"
        r"(?:post[- ]commit\s+)?(?:autopilot|auto[- ]pilot)\b"
        + _AUTOPILOT_TOPIC_AFTER_RE,
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:post[- ]commit\s+)?(?:autopilot|auto[- ]pilot)\s+"
        r"(?:mode\s+)?(?:on|enabled|armed|active|approved|authorized|please|"
        r"to\s+(?:make\s+)?finish|to\s+t90|to\s+target\s*90|"
        r"through\s+(?:t90|target\s*90|make\s+finish))\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:post[- ]commit\s+)?(?:autopilot|auto[- ]pilot)\s*(?:=|:)\s*"
        r"(?:on|true|1|yes|armed|enabled)\b",
        re.IGNORECASE,
    ),
)
_AUTOPILOT_NEG_GLOBAL_RE = re.compile(
    r"(?:\b(?:no|not|without|don'?t|do\s+not|never|disable|disabled|disarm|"
    r"disarmed|stop|cancel|abort|skip|off|exit|halt|pause|avoid|"
    r"instead\s+of|rather\s+than)\b[^.!?\n]*\b(?:autopilot|auto[- ]pilot)\b)"
    r"|(?:\b(?:autopilot|auto[- ]pilot)\b[^.!?\n]*"
    r"\b(?:off|disabled?|disarmed?|cancelled?|canceled?|no|false|not|stopped?)\b)"
    r"|(?:\b(?:manual\s+review|manually|standard\s+(?:pause\s+)?gates|"
    r"keep\s+(?:standard\s+)?pause\s+gates|pause\s+at\s+(?:each|every|target|t\d+))\b)",
    re.IGNORECASE,
)
_AUTOPILOT_TOPIC_VERB_RE = re.compile(
    r"\b(?:fix|edit|change|update|rewrite|reword|remove|check|review|explain|"
    r"describe|document|rename|test)\s+(?:the\s+)?(?:post[- ]commit\s+)?"
    r"(?:autopilot|auto[- ]pilot)\b",
    re.IGNORECASE,
)
_AUTOPILOT_INTERROGATIVE_RE = re.compile(
    r"(?:^|[.!?\n]\s*)(?:what|how|why|when|where|which|who|should|can|could|"
    r"would|is|are|does|do|will)\b[^.!?\n]*\b(?:autopilot|auto[- ]pilot)\b",
    re.IGNORECASE,
)
_AUTOPILOT_DISARM_RE = re.compile(
    r"(?:\b(?:no|not|without|don'?t|do\s+not|never|stop|disarm|cancel|"
    r"disable|disabled|abort|halt|pause|skip|exit|avoid|turn\s+off|"
    r"instead\s+of|rather\s+than)\b[^.!?\n]*\b(?:autopilot|auto[- ]pilot)\b)"
    r"|(?:\b(?:autopilot|auto[- ]pilot)\b[^.!?\n]*"
    r"\b(?:off|disabled?|disarmed?|cancelled?|canceled?|no|false|not|"
    r"stop(?:ped)?)\b)",
    re.IGNORECASE,
)
_AUTOPILOT_PRE_T50_TARGETS = frozenset({"T00", "T10", "T15", "T20", "T30", "T42"})
_AUTOPILOT_ELIGIBLE_EXIT_PAIRS = frozenset({
    ("T45", "T50"),
    ("T50", "T60"),
    ("T50", "T70"),
    ("T60", "T70"),
    ("T75", "T80"),
})
_AUTOPILOT_ELIGIBLE_CMD_GATES = frozenset({"T50", "T60", "T75"})


def _extract_step_text(step, transcript_path="", full_content_map=None):
  """Extracts full string content from a transcript step with truncation recovery."""
  if not isinstance(step, dict):
    return ""
  raw_content = _unwrap_json_val(step.get("content"))
  text = raw_content if isinstance(raw_content, str) else str(raw_content or "")
  truncated = step.get("truncated_fields")
  if (
      transcript_path
      and isinstance(truncated, list)
      and "content" in truncated
  ):
    content_map = (
        full_content_map
        if full_content_map is not None
        else _load_full_step_content_map(transcript_path)
    )
    s_idx = step.get("step_index")
    if isinstance(s_idx, int) and not isinstance(s_idx, bool) and s_idx in content_map:
      text = content_map[s_idx]
  return text.strip()


def _load_full_step_content_map(transcript_path):
  """Loads step_index -> content for USER_INPUT and PLANNER_RESPONSE from transcript_full.jsonl."""
  full_path = os.path.join(
      os.path.dirname(os.path.abspath(transcript_path)),
      "transcript_full.jsonl",
  )
  if os.path.abspath(full_path) == os.path.abspath(transcript_path):
    return {}
  if not os.path.isfile(full_path):
    return {}
  contents = {}
  try:
    with open(full_path, "r", encoding="utf-8", errors="replace") as fh:
      for raw_line in fh:
        stripped = raw_line.strip()
        if not stripped:
          continue
        try:
          rec = json.loads(stripped)
        except (ValueError, TypeError):
          continue
        if not isinstance(rec, dict):
          continue
        s_idx = rec.get("step_index")
        if isinstance(s_idx, int) and not isinstance(s_idx, bool) and s_idx >= 0:
          contents[s_idx] = str(rec.get("content") or "")
  except OSError:
    return {}
  return contents


def human_message_authorizes_autopilot(text):
  """Returns True when human chat text explicitly authorizes post-commit autopilot.

  Requires unambiguous affirmative opt-in intent to enable, arm, or run
  autopilot and rejects bare topic mentions, questions, commit-message
  revision requests, declines, and manual-review overrides.

  Args:
    text: Raw content string from a verified human ``USER_INPUT`` step.

  Returns:
    True when the message explicitly authorizes autopilot, otherwise False.
  """
  if not isinstance(text, str) or not text.strip():
    return False
  stripped = text.strip()
  if not _AUTOPILOT_TOKEN_RE.search(stripped):
    return False
  if human_message_disarms_autopilot(stripped):
    return False
  if _AUTOPILOT_NEG_GLOBAL_RE.search(stripped):
    return False
  if _AUTOPILOT_TOPIC_VERB_RE.search(stripped):
    return False
  if _AUTOPILOT_INTERROGATIVE_RE.search(stripped):
    return False
  for sentence in re.split(r"(?<=[.!?\n])\s+", stripped):
    if _AUTOPILOT_TOKEN_RE.search(sentence) and "?" in sentence:
      return False
  return any(pat.search(stripped) for pat in _AUTOPILOT_AFFIRM_PATTERNS)


def human_message_disarms_autopilot(text):
  """Returns True when human chat text explicitly requests disarming autopilot.

  Args:
    text: Raw content string from a verified human ``USER_INPUT`` step.

  Returns:
    True when the message explicitly stops, cancels, disables, or disarms
    autopilot, otherwise False.
  """
  if not isinstance(text, str) or not text.strip():
    return False
  return _AUTOPILOT_DISARM_RE.search(text) is not None


def _active_ticket_id_for_state_dir(state_dir):
  """Resolves canonical active ticket ID from 10_ticket.json or active_target.json."""
  if not state_dir or not os.path.isdir(state_dir):
    return ""
  ticket = TicketStateStore(state_dir).load()
  if ticket is not None and ticket.ticket_id:
    return canonicalize_ticket_id(ticket.ticket_id)
  active = ActiveStateStore(state_dir).load()
  if active is not None and not active.is_terminal() and active.ticket_id:
    return canonicalize_ticket_id(active.ticket_id)
  return ""


def verify_human_autopilot_authorization(state_dir, transcript_path=""):
  """Verifies an explicit human Target 50 decision authorized post-commit autopilot.

  Fails closed under ``SCAR-PROC-0102`` unless:
  1. The active workflow target in ``state_dir`` is strictly ``T50``,
  2. A readable session transcript JSONL file exists,
  3. Either an intervening human ``USER_INPUT`` step or a completed structured
     Target 50 ``ask_question`` response occurred strictly after Target 50
     entry (never in the same autonomous turn without operator response and
     never a ``SYSTEM_MESSAGE``), and
  4. The latest chronological human decision explicitly authorizes autopilot
     without negation or disarm.

  Args:
    state_dir: Path to ``.workflow/state``.
    transcript_path: Optional active transcript JSONL path (falls back to
      ``gate_entry.json["transcriptPath"]`` when omitted).

  Returns:
    Tuple ``(authorized, reason, human_turn_step_index, effective_transcript)``.
  """
  if not state_dir or not os.path.isdir(state_dir):
    return (
        False,
        "BLOCKED: [SCAR-PROC-0102] Cannot arm Post-Commit Autopilot without an"
        " active .workflow/state directory.",
        None,
        "",
    )

  active_state = ActiveStateStore(state_dir).load()
  current_target = ""
  if active_state is not None:
    if active_state.is_complete():
      current_target = "COMPLETE"
    elif active_state.is_canceled():
      current_target = "CANCELED"
    elif active_state.target:
      current_target = active_state.target
  if not current_target:
    try:
      from lib.gates.state_machine import infer_current_target

      current_target = infer_current_target(state_dir)
    except ImportError:
      current_target = ""

  if current_target != "T50":
    return (
        False,
        f"BLOCKED: [SCAR-PROC-0102] Post-Commit Autopilot can only be armed at"
        f" Target 50 (commit gate), not '{current_target or 'UNKNOWN'}'.",
        None,
        "",
    )

  entry = read_gate_entry(state_dir)
  eff_transcript = str(transcript_path or "").strip() or (
      str(entry.get("transcriptPath") or "").strip() if entry else ""
  )
  if not eff_transcript or not os.path.isfile(eff_transcript):
    return (
        False,
        "BLOCKED: [SCAR-PROC-0102] Post-Commit Autopilot requires a readable"
        " session transcript proving an explicit Target 50 human USER_INPUT"
        " turn; arming without transcript proof is denied.",
        None,
        "",
    )

  steps = load_transcript_steps(eff_transcript)
  if not steps:
    return (
        False,
        "BLOCKED: [SCAR-PROC-0102] Session transcript is empty; cannot verify"
        " human Target 50 autopilot authorization.",
        None,
        eff_transcript,
    )

  last_t50_entry_pos = -1
  for pos, st in enumerate(steps):
    if step_enters_gate(st, "T50", default_state_dir=state_dir):
      last_t50_entry_pos = pos

  entry_step_idx = -1
  if entry and entry.get("gate") == "T50":
    raw_idx = entry.get("entryStepIndex", -1)
    if isinstance(raw_idx, int) and not isinstance(raw_idx, bool) and raw_idx >= 0:
      entry_step_idx = raw_idx

  if last_t50_entry_pos == -1 and entry_step_idx < 0:
    return (
        False,
        "BLOCKED: [SCAR-PROC-0102] Target 50 gate entry is not recorded in the"
        " transcript or gate_entry.json; cannot arm Post-Commit Autopilot.",
        None,
        eff_transcript,
    )

  last_user_pos = -1
  last_user_eff_idx = -1
  for pos, st in enumerate(steps):
    if is_human_user_input_step(st):
      last_user_pos = pos
      last_user_eff_idx = _step_effective_index(st, pos)

  t50_decisions = list_t50_commit_prompt_decisions(
      steps,
      last_t50_entry_pos=last_t50_entry_pos,
      entry_step_idx=entry_step_idx,
      transcript_path=eff_transcript,
  )
  t50_decisions_by_pos = {d.response_pos: d for d in t50_decisions}
  has_post_t50_ask = bool(t50_decisions)

  if last_user_pos == -1 and not has_post_t50_ask:
    return (
        False,
        "BLOCKED: [SCAR-PROC-0102] Cannot arm Post-Commit Autopilot because no"
        " human USER_INPUT turn or completed Target 50 ask_question response"
        " exists in the transcript.",
        None,
        eff_transcript,
    )

  if (
      last_t50_entry_pos != -1
      and last_user_pos <= last_t50_entry_pos
      and not has_post_t50_ask
  ):
    return (
        False,
        "BLOCKED: [SCAR-PROC-0102] Cannot arm Post-Commit Autopilot in the same"
        " autonomous turn that entered Target 50 without an intervening human"
        " USER_INPUT turn or completed Target 50 ask_question response.",
        None,
        eff_transcript,
    )

  if (
      last_t50_entry_pos == -1
      and entry_step_idx >= 0
      and last_user_eff_idx <= entry_step_idx
      and not has_post_t50_ask
  ):
    return (
        False,
        "BLOCKED: [SCAR-PROC-0102] Cannot arm Post-Commit Autopilot without a"
        " new human USER_INPUT turn or completed Target 50 ask_question"
        " response after Target 50 gate entry.",
        None,
        eff_transcript,
    )

  full_map = None
  for pos in range(len(steps) - 1, -1, -1):
    st = steps[pos]
    eff_idx = _step_effective_index(st, pos)
    if last_t50_entry_pos != -1 and pos <= last_t50_entry_pos:
      break
    if (
        last_t50_entry_pos == -1
        and entry_step_idx >= 0
        and eff_idx <= entry_step_idx
    ):
      break
    if pos in t50_decisions_by_pos:
      dec = t50_decisions_by_pos[pos]
      if dec.status == "approved_autopilot":
        return True, "", dec.response_step_idx, eff_transcript
      return (
          False,
          "BLOCKED: [SCAR-PROC-0102] Latest Target 50 ask_question response"
          " declined or omitted Post-Commit Autopilot.",
          None,
          eff_transcript,
      )
    if not is_human_user_input_step(st):
      continue
    if full_map is None and isinstance(st.get("truncated_fields"), list):
      full_map = _load_full_step_content_map(eff_transcript)
    user_text = _extract_step_text(
        st, transcript_path=eff_transcript, full_content_map=full_map
    )
    if human_message_disarms_autopilot(user_text):
      return (
          False,
          "BLOCKED: [SCAR-PROC-0102] Latest human Target 50 turn declined or"
          " disarmed Post-Commit Autopilot.",
          None,
          eff_transcript,
      )
    if human_message_authorizes_autopilot(user_text):
      return True, "", eff_idx, eff_transcript

  return (
      False,
      "BLOCKED: [SCAR-PROC-0102] Post-Commit Autopilot was not explicitly"
      " authorized by the human in a Target 50 ask_question response or"
      " USER_INPUT turn. Proceed with standard pause gates unless the human"
      " explicitly opts into autopilot.",
      None,
      eff_transcript,
  )


def is_verified_autopilot_armed(state_dir, transcript_path=""):
  """Returns True only when ``approvals.json`` holds verified human-armed autopilot.

  Cross-checks ``AutopilotApproval`` against the active session status, ticket
  ID scope, and the recorded Target 50 human ``USER_INPUT`` turn or completed
  Target 50 ``ask_question`` response step in the session transcript so forged
  ``approvals.json`` records or later human stop/decline decisions fail closed
  across both anchor and resumed/compacted transcripts (SCAR-PROC-0102).

  Args:
    state_dir: Path to ``.workflow/state``.
    transcript_path: Optional live session transcript JSONL path.

  Returns:
    True when post-commit autopilot is actively armed and cryptographically
    anchored to a verified Target 50 human ``USER_INPUT`` or ``ask_question``
    response step, else False.
  """
  if not state_dir or not os.path.isdir(state_dir):
    return False
  active_state = ActiveStateStore(state_dir).load()
  if active_state is not None:
    if active_state.is_terminal():
      return False
    if active_state.target in _AUTOPILOT_PRE_T50_TARGETS:
      return False

  approvals = ApprovalStateStore(state_dir).load()
  auto = approvals.autopilot
  if auto is None:
    return False

  active_ticket_id = _active_ticket_id_for_state_dir(state_dir)
  if not auto.is_active_for_ticket(active_ticket_id):
    return False

  anchor_transcript = auto.transcript_path or str(transcript_path or "").strip()
  if not anchor_transcript or not os.path.isfile(anchor_transcript):
    return False

  anchor_steps = load_transcript_steps(anchor_transcript)
  if not anchor_steps:
    return False

  matched_step = None
  matched_pos = -1
  for pos, st in enumerate(anchor_steps):
    if _step_effective_index(st, pos) == auto.human_turn_step_index:
      matched_step = st
      matched_pos = pos
      break

  if matched_step is None:
    return False

  is_t50_ask_anchor = verify_t50_autopilot_ask_question_step(
      anchor_steps, matched_pos, transcript_path=anchor_transcript
  )
  if not is_t50_ask_anchor and not is_human_user_input_step(matched_step):
    return False

  # Prove matched_step occurred strictly after a Target 50 gate entry (BLOCKER-2).
  has_t50_entry_before = any(
      step_enters_gate(st, "T50", default_state_dir=state_dir)
      for st in anchor_steps[:matched_pos]
  )
  if not has_t50_entry_before:
    entry = read_gate_entry(state_dir)
    entry_step_idx = -1
    if entry and entry.get("gate") == "T50":
      raw_idx = entry.get("entryStepIndex", -1)
      if (
          isinstance(raw_idx, int)
          and not isinstance(raw_idx, bool)
          and raw_idx >= 0
      ):
        entry_step_idx = raw_idx
    if not (
        entry_step_idx >= 0
        and auto.human_turn_step_index > entry_step_idx
        and (active_state is None or active_state.target == "T50")
    ):
      return False

  full_map = None
  if not is_t50_ask_anchor:
    full_map = (
        _load_full_step_content_map(anchor_transcript)
        if isinstance(matched_step.get("truncated_fields"), list)
        else None
    )
    step_text = _extract_step_text(
        matched_step, transcript_path=anchor_transcript, full_content_map=full_map
    )
    if not human_message_authorizes_autopilot(step_text):
      return False

  # Check if any later human turn or later T50 ask_question response disarmed/declined it.
  later_t50_decisions = {
      d.response_pos: d
      for d in list_t50_commit_prompt_decisions(
          anchor_steps,
          last_t50_entry_pos=matched_pos,
          transcript_path=anchor_transcript,
      )
  }
  for later_pos in range(matched_pos + 1, len(anchor_steps)):
    if (
        later_pos in later_t50_decisions
        and later_t50_decisions[later_pos].status != "approved_autopilot"
    ):
      return False
    st = anchor_steps[later_pos]
    if is_human_user_input_step(st):
      if full_map is None and isinstance(st.get("truncated_fields"), list):
        full_map = _load_full_step_content_map(anchor_transcript)
      txt = _extract_step_text(
          st, transcript_path=anchor_transcript, full_content_map=full_map
      )
      if human_message_disarms_autopilot(txt):
        return False

  # Check all human turns and T50 ask_question decisions in a resumed/compacted live transcript.
  live_tr = str(transcript_path or "").strip()
  if (
      live_tr
      and os.path.isfile(live_tr)
      and os.path.abspath(live_tr) != os.path.abspath(anchor_transcript)
  ):
    live_steps = load_transcript_steps(live_tr)
    for live_dec in list_t50_commit_prompt_decisions(
        live_steps, transcript_path=live_tr
    ):
      if live_dec.status != "approved_autopilot":
        return False
    live_full_map = None
    for st in live_steps:
      if is_human_user_input_step(st):
        if live_full_map is None and isinstance(
            st.get("truncated_fields"), list
        ):
          live_full_map = _load_full_step_content_map(live_tr)
        txt = _extract_step_text(
            st, transcript_path=live_tr, full_content_map=live_full_map
        )
        if human_message_disarms_autopilot(txt):
          return False

  return True


def _pause_gate_exit_source(adv):
  """Returns canonical pause-gate source ID when ``adv`` is a pause-gate exit.

  Detects pause-gate exits deterministically across both ``PreToolUse`` and
  later transcript replays even when ``FROM`` was omitted and on-disk
  ``active_target.json`` has subsequently moved, completed, or been removed:

  1. Explicit or currently inferred pair ``(curr_t, next_t) in PAUSE_GATE_EXITS``.
  2. Structural ``FROM``-omitted call whose destination is in
     ``_PAUSE_GATE_EXIT_DEST_SOURCES`` (``T30``, ``T50``, ``T60``, ``T70``,
     or ``T80``). Because overloaded recovery loop-backs into those
     destinations require explicit ``FROM=<source>``, any ``FROM``-omitted
     call targeting them classifies unconditionally as a forward pause-gate
     exit regardless of ``APPROVED=1`` or mutable disk state.

  Args:
    adv: Normalized advance-call dictionary.

  Returns:
    Source pause-gate ID string (or ``"A/B"`` when multiple pause gates share
    the destination and ``FROM`` was omitted), or ``""`` when ``adv`` is not a
    pause-gate exit.
  """
  curr_t = adv.get("currentTarget", "")
  next_t = adv.get("nextTarget", "")
  if (curr_t, next_t) in PAUSE_GATE_EXITS:
    return curr_t
  if adv.get("fromOmitted") and next_t in _PAUSE_GATE_EXIT_DEST_SOURCES:
    return "/".join(sorted(_PAUSE_GATE_EXIT_DEST_SOURCES[next_t]))
  return ""


def is_from_omitted_recovery_transition(curr_t, next_t, from_omitted):
  """Returns True when an overloaded recovery loop-back omitted explicit FROM=.

  Args:
    curr_t: Resolved source target ID (for example ``"T70"`` or ``"T80"``).
    next_t: Canonical destination target ID (for example ``"T30"``).
    from_omitted: True when the shell or CLI command omitted ``FROM=`` or
      ``--from``.

  Returns:
    True when ``from_omitted`` is True and ``(curr_t, next_t)`` belongs to
    ``EXPLICIT_FROM_RECOVERY_TRANSITIONS``.
  """
  return bool(from_omitted) and (
      curr_t,
      next_t,
  ) in EXPLICIT_FROM_RECOVERY_TRANSITIONS


def format_missing_from_recovery_message(curr_t, next_t):
  """Formats the refusal message requiring explicit FROM=<current> on recovery.

  Args:
    curr_t: Resolved source target ID (for example ``"T70"`` or ``"T80"``).
    next_t: Canonical destination target ID (for example ``"T30"``).

  Returns:
    Deterministic refusal message naming the exact ``make`` command with
    ``FROM=<curr_t>``.
  """
  goal = _TARGET_TO_MAKE_GOAL.get(next_t, next_t)
  return (
      f"BLOCKED: Recovery transition {curr_t} -> {next_t} requires explicit"
      f" FROM={curr_t} because {next_t} is also a pause-gate exit target."
      f" Run: make -f .workflow/state/Makefile {goal} FROM={curr_t}"
  )


def classify_bundled_pause_gate_violation(adv_calls):
  """Classifies bundled pause-gate chaining violations within one tool call.

  Detects two distinct violations when a single tool call bundles multiple
  target advance transitions:

  1. ``"entry_and_downstream"``: An earlier transition enters a pause gate
     (``nextTarget in PAUSE_GATE_TARGETS``) and a later transition attempts
     any downstream advance in the same command.
  2. ``"exit_and_chained"``: A pause-gate exit transition (explicit,
     disk-inferred, or structurally identified ``FROM``-omitted exit) is
     bundled with any other target advance in the same command.

  Args:
    adv_calls: Sequence of normalized advance-call dicts extracted from one
      tool call.

  Returns:
    Tuple ``(violation_kind, curr_t, next_t)`` where ``violation_kind`` is
    ``"entry_and_downstream"`` or ``"exit_and_chained"``, or ``None`` when
    ``adv_calls`` has no bundled pause-gate violation.
  """
  if not adv_calls or len(adv_calls) <= 1:
    return None
  entered_gates = set()
  for adv in adv_calls:
    if not isinstance(adv, dict):
      continue
    curr_t = adv.get("currentTarget", "")
    next_t = adv.get("nextTarget", "")
    if entered_gates:
      return ("entry_and_downstream", curr_t, next_t)
    exit_src = _pause_gate_exit_source(adv)
    if exit_src:
      return ("exit_and_chained", exit_src, next_t)
    if next_t in PAUSE_GATE_TARGETS:
      entered_gates.add(next_t)
  return None


def is_bundled_pause_gate_advance_call(adv_calls):
  """Returns True when one tool call's advance calls form a self-denied bundle.

  Args:
    adv_calls: Sequence of normalized advance-call dicts extracted from one
      tool call.

  Returns:
    True when ``classify_bundled_pause_gate_violation(adv_calls)`` identifies
    a bundled pause-gate violation that ``PreToolUse`` denies before execution.
  """
  return classify_bundled_pause_gate_violation(adv_calls) is not None


def _extract_shell_tool_command(tc):
  """Extracts the unwrapped shell command string from a shell tool-call dict.

  Args:
    tc: Transcript tool-call dictionary.

  Returns:
    Command string when ``tc`` invokes a shell tool with dict arguments, or
    ``""`` otherwise.
  """
  if not isinstance(tc, dict):
    return ""
  tc_name = _unwrap_json_val(tc.get("name", ""))
  if tc_name not in _SHELL_TOOL_NAMES:
    return ""
  tc_args = _unwrap_json_val(tc.get("args", {}))
  if not isinstance(tc_args, dict):
    return ""
  cmd_line = _unwrap_json_val(
      tc_args.get("CommandLine")
      or tc_args.get("command")
      or tc_args.get("cmd")
      or ""
  )
  return str(cmd_line) if cmd_line else ""


def _shell_command_contains_gated_git_command(cmd_str):
  """Returns True when a shell command invokes a pause-gated Git or forge CLI command.

  Matches pause-gate ``gatedCommands`` declared in ``TARGETS_CONFIG`` (``git
  commit``, ``git push``, ``gh pr merge``, ``glab mr merge``) plus every
  declarative ``MergeCliPattern`` registered by ``GitForgeProvider`` classes
  via ``get_gated_forge_merge_commands()`` across chained subcommands, shell
  wrappers, and global flags using ``lib.guards.shell_safety`` tokenizers so
  transcript replay matches ``PreToolUse`` gated-Git bundling denial semantics.

  Args:
    cmd_str: Raw shell command string.

  Returns:
    True if any expanded subcommand invokes a pause-gated Git or forge merge
    command.
  """
  if not cmd_str or not isinstance(cmd_str, str):
    return False
  from lib.guards.git_safety import get_gated_forge_merge_commands

  forge_patterns = get_gated_forge_merge_commands()
  for subcmd in _expand_shell_subcommands(cmd_str):
    for tokens in _tokenize_subcommand(subcmd):
      exe, rem = _unwrap_command_tokens(tokens)
      if not exe or exe == "SHELL_C":
        continue
      exe_lower = exe.lower()
      for pattern in forge_patterns:
        if exe_lower != pattern.executable:
          continue
        _, _, _, cli_pos, _ = _split_git_args(
            rem,
            short_value_chars=pattern.short_value_chars,
            long_value_flags=pattern.long_value_flags,
        )
        req_sub = pattern.subcommand_tokens
        if (
            len(cli_pos) >= len(req_sub)
            and tuple(tok.lower() for tok in cli_pos[: len(req_sub)]) == req_sub
        ):
          return True
      if exe_lower == "git":
        subcmd_name, _, _ = _parse_git_subcommand(rem)
        if subcmd_name and ("git", subcmd_name) in _PAUSE_GATED_COMMAND_TUPLES:
          return True
      else:
        for gated_tuple in _PAUSE_GATED_COMMAND_TUPLES:
          if (
              len(gated_tuple) >= 2
              and gated_tuple[0].lower() == exe_lower
          ):
            _, _, _, cli_pos, _ = _split_git_args(
                rem,
                short_value_chars="R",
                long_value_flags=("--repo", "--hostname"),
            )
            req_sub = tuple(tok.lower() for tok in gated_tuple[1:])
            if (
                len(cli_pos) >= len(req_sub)
                and tuple(tok.lower() for tok in cli_pos[: len(req_sub)])
                == req_sub
            ):
              return True
  return False


def is_denied_gated_git_pause_bundle(cmd_str, adv_calls):
  """Returns True when a shell call bundles a gated Git command with pause-gate entry.

  Mirrors the unconditional ``PreToolUse`` denial for shell commands that pair
  a pause-gated Git or ``gh`` command (``git commit``, ``git push``, or
  ``gh pr merge``) with an advance entering any pause gate in
  ``PAUSE_GATE_TARGETS``.

  Args:
    cmd_str: Raw shell command string from the tool call.
    adv_calls: Sequence of normalized advance-call dicts extracted from the
      same tool call.

  Returns:
    True when ``adv_calls`` enters a pause gate and ``cmd_str`` invokes a
    pause-gated Git or ``gh`` command.
  """
  if not cmd_str or not adv_calls:
    return False
  enters_pause_gate = any(
      isinstance(adv, dict) and adv.get("nextTarget") in PAUSE_GATE_TARGETS
      for adv in adv_calls
  )
  if not enters_pause_gate:
    return False
  return _shell_command_contains_gated_git_command(cmd_str)


def _is_self_denied_advance_tool_call(tc, adv_calls):
  """Returns True when a single tool call is deterministically denied by PreToolUse.

  Args:
    tc: Transcript tool-call dictionary.
    adv_calls: Normalized advance-call dicts already extracted from ``tc``.

  Returns:
    True when ``tc`` triggers either bundled pause-gate target chaining or
    gated-Git plus pause-gate entry bundling.
  """
  if not adv_calls:
    return False
  if is_bundled_pause_gate_advance_call(adv_calls):
    return True
  cmd_str = _extract_shell_tool_command(tc)
  return is_denied_gated_git_pause_bundle(cmd_str, adv_calls)


def _extract_effective_advance_calls(tool_calls, default_state_dir=""):
  """Extracts advance calls while excluding self-denied bundled tool calls.

  A single tool call that triggers ``classify_bundled_pause_gate_violation``
  or ``is_denied_gated_git_pause_bundle`` is deterministically denied by
  ``PreToolUse`` before execution and never mutates workflow state. Skipping
  each such tool call prevents denied-call same-turn lockouts and target/gate
  spoofing while retaining separate executed tool calls in the same turn.

  Args:
    tool_calls: List of transcript tool_call dictionaries from one step.
    default_state_dir: Optional fallback ``.workflow/state`` directory path.

  Returns:
    List of normalized advance-call dicts from non-bundled tool calls.
  """
  if not isinstance(tool_calls, list):
    return []
  effective = []
  for tc in tool_calls:
    if not isinstance(tc, dict):
      continue
    adv_calls = extract_advance_target_calls(
        [tc], default_state_dir=default_state_dir
    )
    if not adv_calls or _is_self_denied_advance_tool_call(tc, adv_calls):
      continue
    effective.extend(adv_calls)
  return effective


_MAKEFLOW_HOOK_SYSTEM_MARKERS = (
    "injected by a PreInvocation hook",
    "injected by a SessionStart hook",
    "injected by a PostInvocation hook",
    "injected by a Stop hook",
    "Makefile Workflow Stop hook:",
    "Makefile Workflow detected context compaction",
    "Makefile Workflow found active ticket state",
    "Makefile Workflow: Workspace is clean",
    "Makefile Workflow loaded configuration from",
)


def _is_makeflow_hook_system_message(content):
  """Returns True when ``content`` is a Makeflow lifecycle hook system message."""
  if not content or not isinstance(content, str):
    return False
  if "[Message]" in content and "sender=" in content:
    return False
  return any(marker in content for marker in _MAKEFLOW_HOOK_SYSTEM_MARKERS)


def is_human_approval_step(step, gate=None):
  """Returns True if ``step`` represents an explicit human turn or artifact approval.

  Args:
    step: Parsed transcript step dictionary.
    gate: Optional canonical pause-gate target ID (for example ``T20``).

  Returns:
    True when the step counts as explicit human approval, otherwise False.
  """
  if not isinstance(step, dict):
    return False
  step_type = step.get("type", "")
  source = str(step.get("source") or "").strip()
  if source == "USER_EXPLICIT":
    return True
  if step_type == "USER_INPUT":
    return source != "SYSTEM"
  if gate == "T20" and step_type == "SYSTEM_MESSAGE":
    content = str(step.get("content", ""))
    if _is_makeflow_hook_system_message(content):
      return False
    if "[Approved]" in content or (
        "plan.md" in content and "Approved" in content
    ):
      return True
  return False


def _matches_entry_card_basename(raw_path, card_names):
  """Returns True when raw_path points to a filename in card_names.

  Args:
    raw_path: Candidate path string from CLI flags or redirections.
    card_names: Collection of entry-card basenames for the target gate.

  Returns:
    True if the normalized basename matches an entry in ``card_names``.
  """
  if not raw_path or not isinstance(raw_path, str):
    return False
  clean = raw_path.strip().strip("'\"").replace("\\", "/")
  return bool(clean) and os.path.basename(clean) in card_names


def _consume_commit_msg_entry(exe, args):
  """Strips python/module wrapper tokens if invocation targets commit_msg.

  Args:
    exe: Unwrapped executable name or path.
    args: Mutable argument token list modified in place when matched.

  Returns:
    True if the invocation targets ``commit_msg.py`` or its module forms.
  """
  base = os.path.basename(exe).lower()
  if base.startswith("python"):
    is_mod = False
    while args and args[0].startswith("-"):
      flag = args.pop(0)
      if flag == "-m":
        is_mod = True
        break
      if flag.startswith("-m") and len(flag) > 2:
        args.insert(0, flag[2:])
        is_mod = True
        break
    if not args:
      return False
    target = args.pop(0).replace("\\", "/")
    if is_mod:
      return target in ("scripts.commit_msg", "lib.commit_msg", "commit_msg")
    return target.endswith("commit_msg.py")
  return base == "commit_msg.py"


def _shell_command_writes_entry_card(cmd, entry_cards):
  """Returns True if a shell command writes any pause-gate entry card.

  Detects ``commit_msg.py format --out <path>`` (and ``--out=<path>``),
  ``make``/``gmake`` ``sync-plan`` on ``.workflow/state/Makefile`` and
  ``workflow_gates.py sync-plan`` (Target 20 ``20_plan.md`` writers),
  explicit shell output redirections (``>``, ``>>``, ``>|``, ``&>``), and
  ``tee`` targeting an ``entry_cards`` basename while ignoring read-only
  commands such as ``git commit -F``, ``commit_msg.py validate``,
  ``check-plan``, and ``cat``.

  Args:
    cmd: Raw shell command string from a tool call.
    entry_cards: Iterable of entry-card basenames for the pause gate.

  Returns:
    True if ``cmd`` writes to a file matching ``entry_cards``.
  """
  if not cmd or not isinstance(cmd, str) or not entry_cards:
    return False
  card_names = set(entry_cards)

  preprocessed = _preprocess_shell(cmd)
  for candidate in [preprocessed] + _extract_shell_substitutions(preprocessed):
    for target in _extract_redirection_targets(candidate):
      if _matches_entry_card_basename(target, card_names):
        return True

  for subcmd in _expand_shell_subcommands(cmd):
    for tokens in _tokenize_subcommand(subcmd):
      exe, rem = _unwrap_command_tokens(tokens)
      if not exe or exe == "SHELL_C":
        continue
      base_exe = os.path.basename(exe).lower()

      if base_exe == "tee":
        for arg in rem:
          if arg.startswith("-"):
            continue
          if _matches_entry_card_basename(arg, card_names):
            return True
        continue

      if "20_plan.md" in card_names:
        if base_exe in ("make", "gmake"):
          mf_arg, dir_arg, _, goals = _parse_make_tokens(rem)
          ws_dir, st_dir = _resolve_shell_state_dirs(
              mf_arg, dir_arg, ".workflow/state"
          )
          if (ws_dir is not None or st_dir is not None) and "sync-plan" in goals:
            return True
          continue

        gate_args = list(rem)
        if _consume_workflow_gates_entry(exe, gate_args):
          g_idx = 0
          while g_idx < len(gate_args):
            tok = gate_args[g_idx]
            if tok in ("--repo-root", "--lock-dir") and g_idx + 1 < len(gate_args):
              g_idx += 2
              continue
            if tok.startswith(("--repo-root=", "--lock-dir=")) or tok in (
                "--json",
                "--make-env",
            ):
              g_idx += 1
              continue
            break
          if g_idx < len(gate_args) and gate_args[g_idx] == "sync-plan":
            return True
          continue

      cli_args = list(rem)
      if _consume_commit_msg_entry(exe, cli_args):
        idx = 0
        while idx < len(cli_args):
          tok = cli_args[idx]
          if tok == "--repo-root" and idx + 1 < len(cli_args):
            idx += 2
            continue
          if tok.startswith("--repo-root=") or tok == "--json":
            idx += 1
            continue
          break
        if idx < len(cli_args) and cli_args[idx] == "format":
          j = idx + 1
          while j < len(cli_args):
            tok = cli_args[j]
            if tok == "--out" and j + 1 < len(cli_args):
              if _matches_entry_card_basename(cli_args[j + 1], card_names):
                return True
              j += 2
              continue
            if tok.startswith("--out="):
              if _matches_entry_card_basename(
                  tok.split("=", 1)[1], card_names
              ):
                return True
            j += 1

  return False


def _tool_call_writes_entry_card(tc, entry_cards):
  """Returns True when a non-advance tool call writes any file in entry_cards.

  Args:
    tc: Transcript tool-call dictionary.
    entry_cards: Collection of entry-card basenames for a pause gate.

  Returns:
    True when ``tc`` writes an entry card via ``write_file``, ``edit_file``,
    or a shell command writer.
  """
  if not entry_cards or not isinstance(tc, dict):
    return False
  tc_name = _unwrap_json_val(tc.get("name", ""))
  tc_args = _unwrap_json_val(tc.get("args", {}))
  if not isinstance(tc_args, dict):
    return False
  if tc_name in (
      "write_file",
      "edit_file",
      "write",
      "Write",
      "edit",
      "Edit",
      "StrReplace",
  ):
    path_val = str(
        _unwrap_json_val(
            tc_args.get("Path")
            or tc_args.get("TargetFile")
            or tc_args.get("filePath")
            or tc_args.get("file_path")
            or tc_args.get("path")
            or ""
        )
    )
    base = os.path.basename(path_val.replace("\\", "/"))
    return base in entry_cards
  if tc_name in _SHELL_TOOL_NAMES:
    cmd_line = _extract_shell_tool_command(tc)
    return _shell_command_writes_entry_card(cmd_line, entry_cards)
  return False


def step_enters_gate(step, gate, default_state_dir=""):
  """Checks if a PLANNER_RESPONSE step entered the specified pause gate.

  Inspects each element of ``step["tool_calls"]`` independently so a
  self-denied bundled call or an advance to another target never masks a
  sibling parallel tool call that enters ``gate`` or writes one of its
  ``entryCards`` (SCAR-PROC-0102). Preserves optional ``default_state_dir=""``
  for backward compatibility (SCAR-API-0002).

  Args:
    step: Transcript step dictionary.
    gate: Canonical pause-gate target ID (for example ``T20`` or ``T50``).
    default_state_dir: Optional fallback ``.workflow/state`` directory path
      for resolving ``FROM``-omitted shell advance calls.

  Returns:
    True if any non-denied tool call in the step advances into ``gate`` or
    writes one of its ``entryCards``.
  """
  if not isinstance(step, dict) or step.get("type") != "PLANNER_RESPONSE":
    return False

  tool_calls = step.get("tool_calls") or []
  entry_cards = tuple(TARGETS_CONFIG.get(gate, {}).get("entryCards", ()))

  for tc in tool_calls:
    if not isinstance(tc, dict):
      continue
    adv_calls = extract_advance_target_calls(
        [tc], default_state_dir=default_state_dir
    )
    if adv_calls:
      if _is_self_denied_advance_tool_call(tc, adv_calls):
        continue
      if any(adv["nextTarget"] == gate for adv in adv_calls):
        return True
      continue
    if _tool_call_writes_entry_card(tc, entry_cards):
      return True

  return False


def step_enters_or_presents_gate(
    step, gate, check_content_prompt=False, default_state_dir=""
):
  """Alias for step_enters_gate without prose or 99_next_action.md scraping.

  Args:
    step: Transcript step dictionary.
    gate: Canonical pause-gate target ID.
    check_content_prompt: Unused legacy parameter retained for API compatibility.
    default_state_dir: Optional fallback ``.workflow/state`` directory path.

  Returns:
    True if ``step_enters_gate`` detects entry into ``gate``.
  """
  del check_content_prompt
  return step_enters_gate(step, gate, default_state_dir=default_state_dir)


def detect_latest_target(steps, state_dir=None):
  """Returns the latest active target reached in transcript steps, active_target.json, or gate_entry.json.

  Ignores ``COMPLETE`` records persisted in ``active_target.json`` by
  ``make finish`` so completed workspaces never trigger ``T80``/``T90``
  post-landing pause-gate exemptions (SCAR-PROC-0102).

  Args:
    steps: Iterable of parsed transcript step dictionaries.
    state_dir: Optional path to ``.workflow/state``.

  Returns:
    Canonical active target ID string (for example ``"T50"`` or ``"T90"``),
    or ``""`` when no active target is found.
  """
  latest = ""
  for st in steps or ():
    if not isinstance(st, dict):
      continue
    for adv in _extract_effective_advance_calls(
        st.get("tool_calls") or [], default_state_dir=state_dir or ""
    ):
      if adv["nextTarget"]:
        latest = adv["nextTarget"]
  if not latest and state_dir and isinstance(state_dir, str):
    active_state = ActiveStateStore(state_dir).load()
    if (
        active_state is not None
        and active_state.target
        and not active_state.is_terminal()
    ):
      latest = active_state.target
  if not latest and state_dir:
    entry = read_gate_entry(state_dir)
    if entry and entry.get("gate"):
      latest = str(entry["gate"])
  return latest


def read_gate_entry(state_dir):
  """Reads ``.workflow/state/gate_entry.json`` if it exists.

  Args:
    state_dir: Path to the ``.workflow/state`` directory.

  Returns:
    Parsed gate-entry dictionary, or None when absent or unreadable.
  """
  if not state_dir or not isinstance(state_dir, str):
    return None
  path = os.path.join(state_dir, GATE_ENTRY_FILENAME)
  if not os.path.isfile(path):
    return None
  try:
    with open(path, "r", encoding="utf-8") as f:
      data = json.load(f)
    return data if isinstance(data, dict) else None
  except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError, TypeError):
    return None


def record_gate_entry(state_dir, from_target, gate_target, transcript_path=""):
  """Records entry into a pause gate in ``.workflow/state/gate_entry.json``.

  Args:
    state_dir: Path to the ``.workflow/state`` directory.
    from_target: Source target ID prior to entering the gate.
    gate_target: Canonical pause-gate target ID.
    transcript_path: Optional active transcript JSONL path.
  """
  if (
      not state_dir
      or not isinstance(state_dir, str)
      or not os.path.isdir(state_dir)
      or gate_target not in PAUSE_GATE_TARGETS
  ):
    return

  existing = read_gate_entry(state_dir)
  if (
      not transcript_path
      and existing
      and existing.get("gate") == gate_target
      and existing.get("transcriptPath")
  ):
    payload = {
        "gate": gate_target,
        "fromTarget": from_target or existing.get("fromTarget", ""),
        "enteredAt": existing.get("enteredAt", time.time()),
        "entryStepIndex": existing.get("entryStepIndex", -1),
        "userInputCountAtEntry": existing.get("userInputCountAtEntry", 0),
        "transcriptPath": existing["transcriptPath"],
        "humanTurnVerified": bool(existing.get("humanTurnVerified", False)),
    }
  else:
    steps = load_transcript_steps(transcript_path) if transcript_path else []
    last_step_idx = -1
    user_count = 0
    for idx, st in enumerate(steps):
      s_idx = st.get("step_index")
      last_step_idx = (
          s_idx
          if isinstance(s_idx, int) and not isinstance(s_idx, bool)
          else idx
      )
      if is_human_approval_step(st, gate_target):
        user_count += 1

    payload = {
        "gate": gate_target,
        "fromTarget": from_target,
        "enteredAt": time.time(),
        "entryStepIndex": last_step_idx,
        "userInputCountAtEntry": user_count,
        "transcriptPath": transcript_path or "",
        "humanTurnVerified": False,
    }

  path = os.path.join(state_dir, GATE_ENTRY_FILENAME)
  try:
    with open(path, "w", encoding="utf-8") as f:
      json.dump(payload, f, indent=2, sort_keys=True)
  except OSError:
    pass


def record_t90_entry(state_dir, from_target="T80", transcript_path=""):
  """Records Target 90 entry step index in ``.workflow/state/gate_entry.json``.

  Keeps ``T90`` excluded from ``PAUSE_GATE_TARGETS`` so ``ask_question`` stays
  permitted during Target 90 closeout while anchoring the release-prompt check.

  Args:
    state_dir: Path to the ``.workflow/state`` directory.
    from_target: Source target ID prior to entering Target 90.
    transcript_path: Optional active transcript JSONL path.
  """
  if not state_dir or not isinstance(state_dir, str) or not os.path.isdir(state_dir):
    return

  existing = read_gate_entry(state_dir)
  if (
      not transcript_path
      and existing
      and existing.get("gate") == "T90"
      and existing.get("transcriptPath")
  ):
    return

  steps = load_transcript_steps(transcript_path) if transcript_path else []
  last_step_idx = -1
  for idx, st in enumerate(steps):
    last_step_idx = _step_effective_index(st, idx)

  payload = {
      "gate": "T90",
      "fromTarget": from_target or "T80",
      "enteredAt": time.time(),
      "entryStepIndex": last_step_idx,
      "userInputCountAtEntry": 0,
      "transcriptPath": transcript_path or "",
      "humanTurnVerified": False,
  }
  path = os.path.join(state_dir, GATE_ENTRY_FILENAME)
  try:
    with open(path, "w", encoding="utf-8") as f:
      json.dump(payload, f, indent=2, sort_keys=True)
  except OSError:
    pass


def mark_gate_human_verified(state_dir, gate_target, transcript_path=""):
  """Marks a pause gate entry as verified by an intervening human turn.

  Args:
    state_dir: Path to the ``.workflow/state`` directory.
    gate_target: Canonical pause-gate target ID to mark verified.
    transcript_path: Optional active transcript JSONL path to record.
  """
  entry = read_gate_entry(state_dir)
  if not entry or entry.get("gate") != gate_target:
    return
  entry["humanTurnVerified"] = True
  if transcript_path:
    entry["transcriptPath"] = transcript_path
  path = os.path.join(state_dir, GATE_ENTRY_FILENAME)
  try:
    with open(path, "w", encoding="utf-8") as f:
      json.dump(entry, f, indent=2, sort_keys=True)
  except OSError:
    pass


def clear_gate_entry(state_dir, gate_target=None):
  """Removes ``.workflow/state/gate_entry.json`` when exiting a pause gate.

  Args:
    state_dir: Path to the ``.workflow/state`` directory.
    gate_target: Optional gate target ID; clears only when matching if set.
  """
  if not state_dir or not isinstance(state_dir, str):
    return
  entry = read_gate_entry(state_dir)
  if entry is None:
    return
  if gate_target is not None and entry.get("gate") != gate_target:
    return
  path = os.path.join(state_dir, GATE_ENTRY_FILENAME)
  try:
    os.unlink(path)
  except OSError:
    pass


def _has_user_turn_since_entry(steps, gate, entry, default_state_dir=""):
  """Checks whether steps contain a human approval turn after entry.

  Args:
    steps: List of parsed transcript step dictionaries.
    gate: Canonical pause-gate target ID (for example ``T20`` or ``T75``).
    entry: Parsed ``gate_entry.json`` dictionary.
    default_state_dir: Optional fallback ``.workflow/state`` directory path
      forwarded to ``step_enters_gate`` when ``entryStepIndex`` is absent.

  Returns:
    True when an explicit human approval step occurred after entering ``gate``.
  """
  entry_step_idx = entry.get("entryStepIndex", -1)
  if (
      isinstance(entry_step_idx, bool)
      or not isinstance(entry_step_idx, int)
      or entry_step_idx < 0
  ):
    last_entry_idx = -1
    last_user_idx = -1
    for idx, st in enumerate(steps):
      if is_human_approval_step(st, gate):
        last_user_idx = idx
      if step_enters_gate(st, gate, default_state_dir=default_state_dir):
        last_entry_idx = idx
    return last_entry_idx != -1 and last_user_idx > last_entry_idx

  entry_user_count = entry.get("userInputCountAtEntry", 0)
  user_count = 0
  has_after_idx = False
  for idx, st in enumerate(steps):
    if is_human_approval_step(st, gate):
      user_count += 1
      s_idx = st.get("step_index")
      eff_idx = (
          s_idx
          if isinstance(s_idx, int) and not isinstance(s_idx, bool)
          else idx
      )
      if eff_idx > entry_step_idx:
        has_after_idx = True
  return has_after_idx and user_count > entry_user_count


def _resolve_t50_approval_state(
    steps, last_entry_idx, entry, transcript_path=""
):
  """Computes chronological Target 50 approval state across USER_INPUT and T50 ask_question.

  Returns:
    Tuple ``(last_approval_idx, approved_via_ask_status, latest_declined,
    approval_after_entry_step)`` where ``last_approval_idx`` is the step
    position of the latest valid approval (or ``-1``),
    ``approved_via_ask_status`` is ``"approved_no_autopilot"`` or
    ``"approved_autopilot"`` when the latest approval came from a verified
    Target 50 ``ask_question`` picker (otherwise ``""``), ``latest_declined``
    is True when the latest post-entry Target 50 ``ask_question`` response was
    declined without a subsequent human approval, and
    ``approval_after_entry_step`` tracks whether an approval occurred strictly
    after ``entry["entryStepIndex"]``.
  """
  entry_step_idx = -1
  if entry and entry.get("gate") == "T50":
    raw_idx = entry.get("entryStepIndex", -1)
    if isinstance(raw_idx, int) and not isinstance(raw_idx, bool) and raw_idx >= 0:
      entry_step_idx = raw_idx

  t50_decisions = list_t50_commit_prompt_decisions(
      steps,
      last_t50_entry_pos=last_entry_idx,
      entry_step_idx=entry_step_idx,
      transcript_path=transcript_path,
  )
  t50_by_pos = {d.response_pos: d for d in t50_decisions}

  last_approval_idx = -1
  approved_via_ask_status = ""
  latest_declined = False
  approval_after_entry_step = False

  for idx, st in enumerate(steps):
    if idx in t50_by_pos:
      dec = t50_by_pos[idx]
      if dec.status in ("approved_no_autopilot", "approved_autopilot"):
        last_approval_idx = idx
        approved_via_ask_status = dec.status
        latest_declined = False
        if entry_step_idx < 0 or dec.response_step_idx > entry_step_idx:
          approval_after_entry_step = True
      else:
        approved_via_ask_status = ""
        latest_declined = True
        approval_after_entry_step = False
    elif is_human_approval_step(st, "T50"):
      last_approval_idx = idx
      approved_via_ask_status = ""
      latest_declined = False
      eff_idx = _step_effective_index(st, idx)
      if entry_step_idx < 0 or eff_idx > entry_step_idx:
        approval_after_entry_step = True

  return (
      last_approval_idx,
      approved_via_ask_status,
      latest_declined,
      approval_after_entry_step,
  )


def has_verified_t50_ask_question_commit_approval(
    state_dir, transcript_path=""
):
  """Returns True when Target 50 Option 1 (without autopilot) was approved via ``ask_question``.

  Used by ``PreToolUse`` so an operator selecting Option 1 (approve commit
  without autopilot) in the Target 50 ``ask_question`` picker does not hit a
  duplicate ``force_ask`` prompt on ``git commit`` when Target 45 review
  approval is already valid (GH-857). Option 2 (``approved_autopilot``) returns
  ``False`` so the agent must still run ``arm-autopilot`` in its own shell call
  before ``git commit`` (GH-780). Plain-text ``USER_INPUT`` approvals without
  ``ask_question`` also return ``False`` to preserve existing ``force_ask``
  behavior.

  Args:
    state_dir: Path to ``.workflow/state``.
    transcript_path: Optional live session transcript JSONL path.

  Returns:
    True only when active state is Target 50 and the latest post-T50 approval
    is a completed Target 50 ``ask_question`` response with status
    ``"approved_no_autopilot"``.
  """
  if not state_dir or not os.path.isdir(state_dir):
    return False
  active_state = ActiveStateStore(state_dir).load()
  if active_state is None or active_state.is_terminal() or active_state.target != "T50":
    return False

  entry = read_gate_entry(state_dir)
  eff_transcript = str(transcript_path or "").strip() or (
      str(entry.get("transcriptPath") or "").strip() if entry else ""
  )
  if not eff_transcript or not os.path.isfile(eff_transcript):
    return False
  steps = load_transcript_steps(eff_transcript)
  if not steps:
    return False

  last_entry_idx = -1
  for idx, st in enumerate(steps):
    if step_enters_gate(st, "T50", default_state_dir=state_dir):
      last_entry_idx = idx

  entry_step_idx = -1
  if entry and entry.get("gate") == "T50":
    raw_idx = entry.get("entryStepIndex", -1)
    if isinstance(raw_idx, int) and not isinstance(raw_idx, bool) and raw_idx >= 0:
      entry_step_idx = raw_idx

  if last_entry_idx == -1 and entry_step_idx < 0:
    return False

  (
      last_approval_idx,
      approved_via_ask_status,
      latest_declined,
      after_entry_step,
  ) = _resolve_t50_approval_state(
      steps, last_entry_idx, entry, transcript_path=eff_transcript
  )
  if (
      approved_via_ask_status != "approved_no_autopilot"
      or latest_declined
      or last_approval_idx == -1
  ):
    return False
  if last_entry_idx != -1 and last_approval_idx <= last_entry_idx:
    return False
  if last_entry_idx == -1 and not after_entry_step:
    return False
  return True


def evaluate_advance_target_turn_boundary(
    current_target, next_target, transcript_path, state_dir=None
):
  """Verifies that a pause-gate exit occurs after an intervening human turn.

  Args:
    current_target: Active canonical target ID.
    next_target: Requested next canonical target ID.
    transcript_path: Active transcript JSONL path.
    state_dir: Optional path to ``.workflow/state``.

  Returns:
    Tuple of ``(allowed, deny_reason)``.
  """
  if (current_target, next_target) not in PAUSE_GATE_EXITS:
    return True, ""

  if (
      (current_target, next_target) in _AUTOPILOT_ELIGIBLE_EXIT_PAIRS
      and state_dir
      and is_verified_autopilot_armed(state_dir, transcript_path=transcript_path)
  ):
    return True, ""

  gate = current_target
  entry = read_gate_entry(state_dir) if state_dir else None
  eff_transcript = transcript_path or (
      entry.get("transcriptPath", "") if entry else ""
  )
  steps = load_transcript_steps(eff_transcript)
  if steps:
    eff_state_dir = state_dir or ""
    last_user_idx = -1
    last_entry_idx = -1
    for idx, st in enumerate(steps):
      if is_human_approval_step(st, gate):
        last_user_idx = idx
      if step_enters_gate(st, gate, default_state_dir=eff_state_dir):
        last_entry_idx = idx

    approved_via_t50_ask = False
    t50_after_entry_step = False
    if gate == "T50":
      last_user_idx, approved_via_t50_ask, t50_declined, t50_after_entry_step = (
          _resolve_t50_approval_state(
              steps, last_entry_idx, entry, transcript_path=eff_transcript
          )
      )
      if t50_declined:
        return (
            False,
            f"BLOCKED: Transition {current_target} -> {next_target} denied"
            " because the Target 50 ask_question response declined or did not"
            " approve committing (SCAR-PROC-0102). Revise and obtain explicit"
            " human approval before exiting Target 50.",
        )

    if last_user_idx == -1:
      return (
          False,
          f"BLOCKED: Transition {current_target} -> {next_target} denied because"
          " no human USER_INPUT turn exists in the transcript"
          " (SCAR-PROC-0102). Stop tool calls and wait for explicit human"
          " approval.",
      )

    if last_entry_idx != -1 and last_user_idx <= last_entry_idx:
      return (
          False,
          f"BLOCKED: Cannot exit pause gate {current_target} -> {next_target}"
          " in the same autonomous turn that entered"
          f" {current_target} without an intervening human USER_INPUT step"
          " (SCAR-PROC-0102). Stop tool calls and wait for human approval.",
      )

    for st in steps[last_user_idx + 1 :]:
      if step_enters_gate(st, gate, default_state_dir=eff_state_dir):
        return (
            False,
            f"BLOCKED: Cannot bundle pause gate {current_target} entry"
            f" and exit transition {current_target} -> {next_target} in the"
            " same autonomous turn without an intervening human USER_INPUT"
            " step (SCAR-PROC-0102).",
        )
      for adv in _extract_effective_advance_calls(
          st.get("tool_calls") or [], default_state_dir=eff_state_dir
      ):
        if (adv["currentTarget"], adv["nextTarget"]) != (
            current_target,
            next_target,
        ):
          return (
              False,
              f"BLOCKED: Cannot chain {adv['currentTarget']} ->"
              f" {adv['nextTarget']} and pause gate exit {current_target} ->"
              f" {next_target} in a single autonomous turn without an"
              " intervening human USER_INPUT step (SCAR-PROC-0102).",
          )

    if (
        entry
        and entry.get("gate") == gate
        and not entry.get("humanTurnVerified")
        and not (approved_via_t50_ask and t50_after_entry_step)
        and not _has_user_turn_since_entry(
            steps, gate, entry, default_state_dir=eff_state_dir
        )
    ):
      return (
          False,
          f"BLOCKED: Cannot exit pause gate {current_target} -> {next_target}"
          " without a new human USER_INPUT turn after gate entry"
          " (SCAR-PROC-0102).",
      )

    return True, ""

  if entry and entry.get("gate") == gate and not entry.get("humanTurnVerified"):
    return (
        False,
        f"BLOCKED: Cannot exit pause gate {current_target} -> {next_target} in"
        " the same turn it was entered without an intervening human approval"
        " turn (SCAR-PROC-0102).",
    )

  return True, ""


def _resolve_workspace_from_state_dir(state_dir, workspace_dir=None):
  """Derives the workspace root directory from explicit workspace_dir or state_dir."""
  if workspace_dir and isinstance(workspace_dir, str) and workspace_dir.strip():
    return workspace_dir.strip()
  if not state_dir or not isinstance(state_dir, str):
    return ""
  abs_state = os.path.abspath(state_dir)
  parent = os.path.dirname(abs_state)
  if (
      os.path.basename(abs_state) == "state"
      and os.path.basename(parent) == ".workflow"
  ):
    return os.path.dirname(parent)
  return ""


def _load_full_planner_content_map(transcript_path):
  """Loads step_index -> content for PLANNER_RESPONSE records in transcript_full.jsonl."""
  full_path = os.path.join(
      os.path.dirname(os.path.abspath(transcript_path)),
      "transcript_full.jsonl",
  )
  if os.path.abspath(full_path) == os.path.abspath(transcript_path):
    return {}
  if not os.path.isfile(full_path):
    return {}
  contents = {}
  try:
    with open(full_path, "r", encoding="utf-8", errors="replace") as fh:
      for raw_line in fh:
        stripped = raw_line.strip()
        if not stripped:
          continue
        try:
          rec = json.loads(stripped)
        except (ValueError, TypeError):
          continue
        if not isinstance(rec, dict) or rec.get("type") != "PLANNER_RESPONSE":
          continue
        s_idx = rec.get("step_index")
        if isinstance(s_idx, int) and not isinstance(s_idx, bool) and s_idx >= 0:
          contents[s_idx] = str(rec.get("content") or "")
  except OSError:
    return {}
  return contents


def evaluate_review_chat_template_boundary(
    current_target,
    next_target,
    transcript_path,
    state_dir=None,
    workspace_dir=None,
):
  """Verifies Target 42 or Target 45 chat presentation conforms before gate exit (GH-410).

  Enforces Section 5.2 (four-section Blocker Digest) on ``T42 -> T30`` and
  Sections 6.2-6.3 (six canonical headings, ``40_critic_review.md`` link, and
  ``review.nboDisplayFormat``) on ``T45 -> T50``, whether Target 45 was entered
  via ``approved-review`` or ``relock-nbo-remediation`` (including when all
  ``Apply`` NBOs were auto-applied and zero unapplied NBOs remain). Inspects
  all ``PLANNER_RESPONSE`` steps at or after gate entry so a compliant recovery
  presentation unlocks exit without deadlocking the operator. Fails open when
  no readable transcript exists.

  Args:
    current_target: Active canonical target ID (checks ``"T42"`` and ``"T45"``).
    next_target: Requested next canonical target ID (checks ``"T30"`` and ``"T50"``).
    transcript_path: Active session transcript JSONL path.
    state_dir: Optional path to ``.workflow/state``.
    workspace_dir: Optional workspace root directory override.

  Returns:
    Tuple ``(allowed, deny_reason)`` with a formatted ``SCAR-HCI-0008``
    ``REVIEW_CHAT_TEMPLATE_VIOLATION`` Vector 4 Reflex when denied.
  """
  if (current_target, next_target) not in (("T42", "T30"), ("T45", "T50")):
    return True, ""

  if (
      (current_target, next_target) == ("T45", "T50")
      and state_dir
      and is_verified_autopilot_armed(state_dir, transcript_path=transcript_path)
  ):
    return True, ""

  entry = read_gate_entry(state_dir) if state_dir else None
  eff_transcript = transcript_path or (
      str(entry.get("transcriptPath") or "") if entry else ""
  )
  if (
      not eff_transcript
      or not isinstance(eff_transcript, str)
      or not os.path.isfile(eff_transcript)
  ):
    return True, ""

  steps = load_transcript_steps(eff_transcript)
  if not steps:
    return True, ""

  eff_state_dir = state_dir or ""
  ws_dir = _resolve_workspace_from_state_dir(eff_state_dir, workspace_dir)
  nbo_fmt = "list"
  try:
    from lib.config import resolve_workflow_config

    cfg = resolve_workflow_config(
        workspace_dir=ws_dir if ws_dir and os.path.isdir(ws_dir) else None
    )
    review_cfg = cfg.get("review") if isinstance(cfg, dict) else None
    if isinstance(review_cfg, dict):
      nbo_fmt = normalize_nbo_display_format(review_cfg.get("nboDisplayFormat"))
  except (ImportError, OSError, ValueError):
    nbo_fmt = "list"

  has_nbos = None
  if eff_state_dir and os.path.isdir(eff_state_dir):
    review_path = os.path.join(eff_state_dir, "40_critic_review.json")
    if os.path.isfile(review_path):
      try:
        with open(review_path, "r", encoding="utf-8") as fh:
          review_json = json.load(fh)
        if isinstance(review_json, dict):
          verdict = str(review_json.get("verdict") or "").strip().upper()
          raw_nbos = review_json.get("non_blocking_observations")
          if isinstance(raw_nbos, list) and (
              (current_target == "T42" and verdict == "REJECTED")
              or (current_target == "T45" and verdict == "APPROVED")
          ):
            has_nbos = len(raw_nbos) > 0
      except (OSError, UnicodeDecodeError, ValueError, TypeError):
        has_nbos = None

  start_pos = -1
  for pos, st in enumerate(steps):
    if step_enters_gate(st, current_target, default_state_dir=eff_state_dir):
      start_pos = pos

  if start_pos == -1 and entry and entry.get("gate") == current_target:
    entry_tr = str(entry.get("transcriptPath") or "").strip()
    same_transcript = (
        not entry_tr
        or os.path.abspath(entry_tr) == os.path.abspath(eff_transcript)
    )
    raw_idx = entry.get("entryStepIndex")
    if (
        same_transcript
        and isinstance(raw_idx, int)
        and not isinstance(raw_idx, bool)
        and raw_idx >= 0
    ):
      for pos, st in enumerate(steps):
        if _step_effective_index(st, pos) >= raw_idx:
          start_pos = pos
          break

  if start_pos == -1:
    return True, ""

  scan_steps = steps[start_pos:]
  full_content_map = None
  last_res = None

  for st in scan_steps:
    if not _is_planner_response_step(st):
      continue
    raw_content = _unwrap_json_val(st.get("content"))
    text = raw_content if isinstance(raw_content, str) else str(raw_content or "")
    truncated = st.get("truncated_fields")
    if isinstance(truncated, list) and "content" in truncated:
      if full_content_map is None:
        full_content_map = _load_full_planner_content_map(eff_transcript)
      s_idx = st.get("step_index")
      if (
          isinstance(s_idx, int)
          and not isinstance(s_idx, bool)
          and s_idx in full_content_map
      ):
        text = full_content_map[s_idx]
    if not text.strip():
      continue
    res = validate_review_chat_response(
        current_target, text, nbo_display_format=nbo_fmt, has_nbos=has_nbos
    )
    if res.valid:
      return True, ""
    last_res = res

  if last_res is None:
    last_res = validate_review_chat_response(
        current_target, "", nbo_display_format=nbo_fmt, has_nbos=has_nbos
    )

  section_ref = (
      "Section 5.2 four-section Blocker Digest (Blocker Manifest with Wound, "
      "Trap, Diagnostic Invariant; Proposed Remediation Strategy; Documentation "
      "Impact; Non-Blocking Observations (NBO) Summary)"
      if current_target == "T42"
      else "Sections 6.2-6.3 six canonical headings, 40_critic_review.md link, "
      "and Non-Blocking Observations format"
  )
  errors_str = " ".join(last_res.errors)
  buf = io.StringIO()
  emit_reflex(
      stream=buf,
      scar_id="SCAR-HCI-0008",
      violation_code="REVIEW_CHAT_TEMPLATE_VIOLATION",
      trigger=(
          f"Transition {current_target} -> {next_target} was invoked without a "
          f"conforming {current_target} chat presentation "
          f"(review.nboDisplayFormat={nbo_fmt}): {errors_str}"
      ),
      rejected=(
          f"Exiting {current_target} after emitting an ad-hoc summary instead of "
          f"the required {section_ref} from 04_six_pillars_adversarial_review.md."
      ),
      reflex=(
          f"Present the complete {section_ref} matching "
          f"review.nboDisplayFormat='{nbo_fmt}' in chat (see "
          ".workflow/state/99_next_action.md or "
          "skills/makeflow/references/04_six_pillars_adversarial_review.md), "
          f"then re-run the {current_target} -> {next_target} transition."
      ),
  )
  return False, buf.getvalue().strip()


def is_autonomous_review_remediation_context(state_dir, transcript_path=""):
  """Returns True when workflow is in an autonomous review or auto-remediation turn.

  Enforces ``SCAR-PROC-0108`` by detecting Target 40, Target 42, Target 45, or
  an active auto-remediation pass in Target 30 where no intervening human
  ``USER_INPUT`` turn has occurred since entering Target 40, Target 42, or
  Target 45, transitioning ``T40 -> T30``, or receiving a critic subagent
  wakeup. Allows escalating to ``force_ask`` on compacted or rotated Target 42
  and Target 45 transcripts once explicit human ``USER_INPUT`` follows any
  same-transcript ``gate_entry.json`` anchor.

  Args:
    state_dir: Path to ``.workflow/state``.
    transcript_path: Optional session transcript JSONL path.

  Returns:
    True when autonomous GitHub issue creation must be denied, otherwise False.
  """
  if not state_dir or not isinstance(state_dir, str) or not os.path.isdir(state_dir):
    return False
  active = ActiveStateStore(state_dir).load()
  if active is None or active.is_terminal():
    return False
  target = active.target
  in_review_phase = target in ("T40", "T42", "T45")
  in_auto_remediate_t30 = False
  if target == "T30":
    ar_path = os.path.join(state_dir, "40_auto_remediate_state.json")
    if os.path.isfile(ar_path):
      try:
        with open(ar_path, "r", encoding="utf-8") as fh:
          ar_data = json.load(fh)
        raw_used = ar_data.get("roundsUsed", 0) if isinstance(ar_data, dict) else 0
        if isinstance(raw_used, int) and not isinstance(raw_used, bool) and raw_used > 0:
          in_auto_remediate_t30 = True
      except (OSError, UnicodeDecodeError, ValueError, TypeError):
        in_auto_remediate_t30 = False
  if not (in_review_phase or in_auto_remediate_t30):
    return False

  entry = read_gate_entry(state_dir)
  eff_transcript = str(transcript_path or "").strip() or (
      str(entry.get("transcriptPath") or "").strip() if entry else ""
  )
  steps = load_transcript_steps(eff_transcript) if eff_transcript else []
  if not steps:
    return True

  last_user_pos = -1
  last_user_eff_idx = -1
  last_autonomous_review_pos = -1
  for pos, st in enumerate(steps):
    if is_human_user_input_step(st):
      last_user_pos = pos
      last_user_eff_idx = _step_effective_index(st, pos)
    if is_subagent_wakeup_step(st):
      last_autonomous_review_pos = pos
    if not isinstance(st, dict) or st.get("type") != "PLANNER_RESPONSE":
      continue
    for adv in _extract_effective_advance_calls(
        st.get("tool_calls") or [], default_state_dir=state_dir
    ):
      next_t = adv.get("nextTarget")
      curr_t = adv.get("currentTarget")
      if next_t in ("T40", "T42", "T45") or (
          curr_t == "T40" and next_t == "T30"
      ):
        last_autonomous_review_pos = pos

  if last_autonomous_review_pos != -1:
    return last_user_pos <= last_autonomous_review_pos

  # Rotated or compacted transcript at T42/T45 without an in-transcript review entry:
  # allow escalating to force_ask when explicit human USER_INPUT follows any
  # same-transcript gate_entry.json anchor (SCAR-PROC-0108).
  if target in ("T42", "T45") and last_user_pos != -1:
    if entry and entry.get("gate") == target:
      entry_tr = str(entry.get("transcriptPath") or "").strip()
      same_transcript = (not entry_tr) or (
          os.path.abspath(entry_tr) == os.path.abspath(eff_transcript)
      )
      if same_transcript:
        if entry.get("humanTurnVerified"):
          return False
        raw_entry_idx = entry.get("entryStepIndex", -1)
        if (
            isinstance(raw_entry_idx, int)
            and not isinstance(raw_entry_idx, bool)
            and raw_entry_idx >= 0
        ):
          return last_user_eff_idx <= raw_entry_idx
    return False
  return True


def evaluate_command_turn_boundary(cmd_gate, transcript_path, state_dir=None):
  """Verifies that a pause-gated command is not run in the same turn as gate entry.

  Args:
    cmd_gate: Canonical pause-gate target ID guarding the command.
    transcript_path: Active transcript JSONL path.
    state_dir: Optional path to ``.workflow/state``.

  Returns:
    Tuple of ``(allowed, deny_reason)``.
  """
  if cmd_gate not in PAUSE_GATE_TARGETS:
    return True, ""

  if (
      cmd_gate in _AUTOPILOT_ELIGIBLE_CMD_GATES
      and state_dir
      and is_verified_autopilot_armed(state_dir, transcript_path=transcript_path)
  ):
    return True, ""

  entry = read_gate_entry(state_dir) if state_dir else None
  eff_transcript = transcript_path or (
      entry.get("transcriptPath", "") if entry else ""
  )
  steps = load_transcript_steps(eff_transcript)

  latest_target = detect_latest_target(steps, state_dir=state_dir)
  if latest_target in ("T80", "T90") and cmd_gate in ("T50", "T60"):
    return True, ""

  eff_state_dir = state_dir or ""
  last_user_idx = -1
  last_entry_idx = -1
  approved_via_t50_ask = False
  t50_declined = False
  t50_after_entry_step = False
  if steps:
    for idx, st in enumerate(steps):
      if is_human_approval_step(st, cmd_gate):
        last_user_idx = idx
      if step_enters_gate(st, cmd_gate, default_state_dir=eff_state_dir):
        last_entry_idx = idx
    if cmd_gate == "T50":
      last_user_idx, approved_via_t50_ask, t50_declined, t50_after_entry_step = (
          _resolve_t50_approval_state(
              steps, last_entry_idx, entry, transcript_path=eff_transcript
          )
      )
      if t50_declined:
        return (
            False,
            "BLOCKED: Pause-gated command at T50 denied because the Target 50"
            " ask_question response declined or did not approve committing"
            " (SCAR-PROC-0102). Revise and obtain explicit human approval"
            " before running git commit.",
        )

  if entry and entry.get("gate") == cmd_gate and not entry.get("humanTurnVerified"):
    if not steps or (
        not (approved_via_t50_ask and t50_after_entry_step)
        and not _has_user_turn_since_entry(
            steps, cmd_gate, entry, default_state_dir=eff_state_dir
        )
    ):
      return (
          False,
          f"BLOCKED: Cannot execute pause-gated command for {cmd_gate} in the"
          f" same autonomous turn that entered {cmd_gate} without an"
          " intervening human USER_INPUT step (SCAR-PROC-0102). Stop tool calls"
          " and wait for human approval.",
      )

  if not steps:
    return True, ""

  if last_user_idx == -1:
    return (
        False,
        f"BLOCKED: Pause-gated command at {cmd_gate} denied because no human"
        " USER_INPUT turn exists in the transcript (SCAR-PROC-0102). Stop tool"
        " calls and wait for explicit human approval.",
    )

  if last_entry_idx != -1 and last_user_idx <= last_entry_idx:
    return (
        False,
        f"BLOCKED: Cannot execute pause-gated command for {cmd_gate} in the"
        f" same autonomous turn that entered {cmd_gate} without an intervening"
        " human USER_INPUT step (SCAR-PROC-0102). Stop tool calls and wait for"
        " human approval.",
    )

  return True, ""


def _active_pause_gate_for_state_dir(state_dir):
  """Returns active pause gate ID from active_target.json or fallback gate_entry.json.

  Follows the canonical workflow-state precedence order used by
  ``infer_current_target`` and ``detect_latest_target``: consults
  ``active_target.json`` first, and only falls back to ``gate_entry.json``
  when ``active_target.json`` is missing, unreadable, or lacks a valid
  canonical ``"target"`` string.

  Args:
    state_dir: Path to ``.workflow/state`` directory, or None.

  Returns:
    Canonical pause-gate ID (for example ``"T20"``) when sitting at a pause
    gate, or empty string otherwise.
  """
  if not state_dir or not isinstance(state_dir, str) or not os.path.isdir(state_dir):
    return ""
  active_state = ActiveStateStore(state_dir).load()
  if active_state is not None:
    if active_state.is_terminal():
      return ""
    if active_state.target and active_state.target in TARGETS_CONFIG:
      return (
          active_state.target
          if active_state.target in PAUSE_GATE_TARGETS
          else ""
      )
  entry = read_gate_entry(state_dir)
  if entry:
    gate_id = str(entry.get("gate") or "").strip()
    if gate_id in PAUSE_GATE_TARGETS:
      return gate_id
  return ""


def _pause_gate_entered_in_turn(turn_steps, default_state_dir=""):
  """Returns the pause gate ID entered during the current autonomous turn, if any.

  Scans ``turn_steps`` and each step's tool calls chronologically so writing a
  pause-gate entry card (such as ``20_plan.md``) or advancing into a pause gate
  records that gate, while a subsequent recovery advance to a non-pause target
  (such as ``T20 -> T15``) clears it. Excludes self-denied bundled tool calls
  while extracting advance calls once per tool call.

  Args:
    turn_steps: Transcript steps emitted since the latest human USER_INPUT step.
    default_state_dir: Optional fallback ``.workflow/state`` directory path.

  Returns:
    Canonical pause-gate ID entered in this turn, or empty string.
  """
  entered = ""
  for st in turn_steps:
    if not isinstance(st, dict) or st.get("type") != "PLANNER_RESPONSE":
      continue
    for tc in st.get("tool_calls") or []:
      if not isinstance(tc, dict):
        continue
      raw_adv_calls = extract_advance_target_calls(
          [tc], default_state_dir=default_state_dir
      )
      if raw_adv_calls:
        if _is_self_denied_advance_tool_call(tc, raw_adv_calls):
          continue
        for adv in raw_adv_calls:
          nxt = adv.get("nextTarget") or ""
          if nxt in PAUSE_GATE_TARGETS:
            entered = nxt
          elif nxt:
            entered = ""
        continue
      for gate_id in sorted(PAUSE_GATE_TARGETS):
        entry_cards = tuple(
            TARGETS_CONFIG.get(gate_id, {}).get("entryCards", ())
        )
        if _tool_call_writes_entry_card(tc, entry_cards):
          entered = gate_id
          break
  return entered


def _format_ask_question_pause_gate_reflex(violation_code, trigger):
  """Formats a SCAR-PROC-0161 Vector 4 Reflex denying ask_question at a pause gate.

  Args:
    violation_code: Machine-readable reflex violation code.
    trigger: Concrete trigger message naming the active or entered pause gate.

  Returns:
    Formatted Vector 4 Reflex string.
  """
  buf = io.StringIO()
  emit_reflex(
      stream=buf,
      scar_id="SCAR-PROC-0161",
      violation_code=violation_code,
      trigger=trigger,
      rejected=(
          "Calling ask_question at a human pause gate captures CLI/UI focus,"
          " blocks artifact inspection, and risks misinterpreting answers as"
          " gate approval (SCAR-PROC-0161)."
      ),
      reflex=(
          "Do not call ask_question at pause gates (T20, T42, T45, T60, T75),"
          " and restrict Target 50 ask_question strictly to the structured"
          " commit-and-autopilot picker with fresh commit-proposal context"
          " (SCAR-HCI-0008). At non-T50 pause gates, present the proposal with"
          " file:// links in plain chat and stop tool calls (`tool_calls: []`)."
          " Complete pre-plan discovery questions in Target 15 (or recover"
          " T20 -> T15) before writing .workflow/state/20_plan.md."
      ),
  )
  return buf.getvalue().strip()


def _is_planner_response_step(step):
  """Returns True only for explicit assistant PLANNER_RESPONSE steps.

  In Antigravity transcripts, tool-result steps carry ``type: "GENERIC"`` or
  ``"TOOL_RESULT"`` alongside ``source: "MODEL"`` and non-empty command output
  in ``content``. Requiring ``type == "PLANNER_RESPONSE"`` prevents tool
  outputs and typeless entries from spoofing visible assistant chat prose
  (GH-322, SCAR-ARCH-0007).

  Args:
    step: Parsed transcript step dictionary.

  Returns:
    True when ``step`` has ``type == "PLANNER_RESPONSE"``, otherwise False.
  """
  if not isinstance(step, dict):
    return False
  return str(step.get("type") or "").strip() == "PLANNER_RESPONSE"


def _step_has_non_empty_content(step):
  """Returns True when a transcript step carries non-whitespace string content.

  Args:
    step: Parsed transcript step dictionary.

  Returns:
    True when unwrapped ``step["content"]`` is a non-empty string after strip.
  """
  if not isinstance(step, dict):
    return False
  raw_content = _unwrap_json_val(step.get("content"))
  return isinstance(raw_content, str) and bool(raw_content.strip())


def _step_tool_call_names(step, default_state_dir=""):
  """Extracts effective tool names invoked by a transcript step.

  Skips self-denied bundled pause-gate advance tool calls (GH-316) so commands
  denied before execution never spoof fresh-context or non-``ask_question``
  tool-execution state.

  Args:
    step: Parsed transcript step dictionary.
    default_state_dir: Optional fallback ``.workflow/state`` directory path.

  Returns:
    List of non-empty effective tool name strings from ``step["tool_calls"]``.
  """
  if not isinstance(step, dict):
    return []
  names = []
  for tc in step.get("tool_calls") or []:
    if not isinstance(tc, dict):
      continue
    name = str(_unwrap_json_val(tc.get("name") or "")).strip()
    if not name:
      continue
    adv_calls = extract_advance_target_calls(
        [tc], default_state_dir=default_state_dir
    )
    if adv_calls and _is_self_denied_advance_tool_call(tc, adv_calls):
      continue
    names.append(name)
  return names


def _has_fresh_ask_question_chat_context(steps, last_user_idx, default_state_dir=""):
  """Returns True when fresh assistant chat prose precedes the active ask_question call.

  Allows ``ask_question`` only when non-empty assistant markdown content appears:
  1. On the active ``ask_question`` ``PLANNER_RESPONSE`` step itself,
  2. On an earlier uninterrupted ``PLANNER_RESPONSE`` step in the same turn
     with zero intervening non-``ask_question`` tool calls (such as chained
     follow-up ``ask_question`` prompts), or
  3. On the finalized plain-chat ``PLANNER_RESPONSE`` (``tool_calls == []``)
     immediately preceding ``steps[last_user_idx]`` when zero non-``ask_question``
     tool calls have run since ``last_user_idx`` (two-turn print-before-prompt).

  Args:
    steps: Ordered list of parsed transcript step dictionaries.
    last_user_idx: Index of the latest ``USER_INPUT`` step, or ``-1`` if absent.
    default_state_dir: Optional fallback ``.workflow/state`` directory path.

  Returns:
    True when fresh chat context is present for ``ask_question``, otherwise False.
  """
  turn_steps = steps[last_user_idx + 1 :] if last_user_idx != -1 else steps
  seen_planner = False

  for st in reversed(turn_steps):
    if not isinstance(st, dict):
      continue
    if is_subagent_wakeup_step(st):
      return False
    if not _is_planner_response_step(st):
      continue

    tool_names = _step_tool_call_names(st, default_state_dir=default_state_dir)
    has_content = _step_has_non_empty_content(st)
    has_non_ask_tool = any(
        name not in _ASK_QUESTION_TOOL_NAMES for name in tool_names
    )

    if not seen_planner and any(
        name in _ASK_QUESTION_TOOL_NAMES for name in tool_names
    ):
      seen_planner = True
      if has_content:
        return True
      if has_non_ask_tool:
        return False
      continue

    seen_planner = True
    if has_non_ask_tool:
      return False
    if has_content:
      return True

  if last_user_idx > 0:
    for prev_st in reversed(steps[:last_user_idx]):
      if not isinstance(prev_st, dict):
        continue
      if is_human_user_input_step(prev_st) or is_subagent_wakeup_step(prev_st):
        break
      if _is_planner_response_step(prev_st):
        return (
            not _step_tool_call_names(
                prev_st, default_state_dir=default_state_dir
            )
            and _step_has_non_empty_content(prev_st)
        )

  return False


def evaluate_ask_question_turn_boundary(
    transcript_path, state_dir=None, tool_call=None
):
  """Verifies ask_question respects pause-gate rules and has fresh chat context.

  Enforces SCAR-PROC-0161 (prohibiting ``ask_question`` at pause gates
  ``T20``, ``T42``, ``T45``, ``T60``, ``T75``, prohibiting arbitrary
  ``ask_question`` calls at ``T50``, and allowing only the structured Target 50
  commit/autopilot picker at ``T50``) and SCAR-HCI-0008 (requiring fresh
  assistant markdown content on the active ``ask_question`` step or in an
  uninterrupted prior chat step, excluding ``GENERIC`` tool outputs and stale
  pre-tool narration). Preserves optional ``state_dir=None`` and
  ``tool_call=None`` defaults for backward compatibility (SCAR-API-0002).

  Args:
    transcript_path: Path to the session JSONL transcript file.
    state_dir: Optional path to ``.workflow/state`` directory.
    tool_call: Optional serialized tool call mapping for the active
      ``ask_question`` or ``question`` invocation.

  Returns:
    Tuple ``(allowed, deny_reason)`` where ``deny_reason`` is empty when
    allowed and contains a formatted Vector 4 Reflex when denied.
  """
  is_t50_commit_picker = is_t50_commit_autopilot_ask_question_call(tool_call)
  active_gate = _active_pause_gate_for_state_dir(state_dir)
  if active_gate and not (active_gate == "T50" and is_t50_commit_picker):
    return (
        False,
        _format_ask_question_pause_gate_reflex(
            "ASK_QUESTION_AT_PAUSE_GATE",
            f"ask_question was invoked while workflow state is at pause gate {active_gate}.",
        ),
    )

  if not transcript_path or not isinstance(transcript_path, str):
    return True, ""
  if not os.path.isfile(transcript_path):
    return True, ""

  steps = load_transcript_steps(transcript_path)
  if not steps:
    return True, ""

  last_user_idx = -1
  for idx, st in enumerate(steps):
    if is_human_user_input_step(st):
      last_user_idx = idx

  turn_steps = steps[last_user_idx + 1 :] if last_user_idx != -1 else steps
  entered_gate = _pause_gate_entered_in_turn(
      turn_steps, default_state_dir=state_dir or ""
  )
  if entered_gate and not (entered_gate == "T50" and is_t50_commit_picker):
    return (
        False,
        _format_ask_question_pause_gate_reflex(
            "ASK_QUESTION_BUNDLED_WITH_PAUSE_GATE",
            f"ask_question was invoked in the same turn after entering pause gate"
            f" {entered_gate} or writing its entry card.",
        ),
    )

  if _has_fresh_ask_question_chat_context(
      steps, last_user_idx, default_state_dir=state_dir or ""
  ):
    return True, ""

  buf = io.StringIO()
  emit_reflex(
      stream=buf,
      scar_id="SCAR-HCI-0008",
      violation_code="ASK_QUESTION_WITHOUT_CHAT_CONTEXT",
      trigger=(
          "ask_question was invoked without fresh assistant markdown content"
          " explaining the options on this PLANNER_RESPONSE step (or in an"
          " uninterrupted prior finalized chat turn)."
      ),
      rejected=(
          "Opening a blocking ask_question selector with empty content, stale"
          " pre-tool narration, or tool output only, deferring option"
          " explanations until after the user answers."
      ),
      reflex=(
          "Include descriptive markdown explaining the options and clickable"
          " file:// links in the content field of the PLANNER_RESPONSE step"
          " calling ask_question. For complex decisions or long drafts, print"
          " the full details in plain chat and stop tool calls"
          " (`tool_calls: []`) instead."
      ),
  )
  return False, buf.getvalue().strip()


_RELEASE_PROMPT_TOKENS = frozenset({"unreleased", "patch", "minor", "major"})


def _is_release_ask_question_call(tool_call):
  """Returns True when a tool call invokes ``ask_question`` or ``question`` with SemVer release choices."""
  if not isinstance(tool_call, dict):
    return False
  if (
      str(_unwrap_json_val(tool_call.get("name") or "")).strip()
      not in _ASK_QUESTION_TOOL_NAMES
  ):
    return False
  raw_args = _unwrap_json_val(tool_call.get("args"))
  if not isinstance(raw_args, dict):
    return False
  questions = _unwrap_json_val(raw_args.get("questions"))
  if not isinstance(questions, list):
    return False
  matched_tokens = set()
  for q_item in questions:
    if not isinstance(q_item, dict):
      continue
    options = _unwrap_json_val(q_item.get("options"))
    if not isinstance(options, list):
      continue
    for opt in options:
      opt_text = _extract_question_option_text(opt)
      if not opt_text:
        continue
      lowered = opt_text.lower()
      for tok in _RELEASE_PROMPT_TOKENS:
        if tok in lowered:
          matched_tokens.add(tok)
  if "unreleased" in matched_tokens and (
      matched_tokens & {"patch", "minor", "major"}
  ):
    return True
  return len(matched_tokens & {"patch", "minor", "major"}) >= 3


_T90_TRIAGE_SIGNAL_TOKENS = (
    "dismiss",
    "axis1",
    "axis2",
    "axis3a",
    "axis3b",
    "axis 1",
    "axis 2",
    "axis 3",
    "one-off ai slip",
    "real coding or workflow mistake",
    "makeflow tool or workflow bug",
    "test or setup issue",
    "how should we classify",
    "regret signal",
)
_T90_CONFIG_SCOPE_TOKENS = ("user-global", "project-local", "both")
_T90_STORAGE_TIER_TOKENS = (
    "project-local",
    "user-wide",
    "custom",
    "scars_registry.db",
    "custom-db",
    "project",
    "user",
)
_T90_STORAGE_CONTEXT_TOKENS = (
    "tier",
    "database",
    "scars_registry",
    "where to save",
    "where should makeflow store",
    "storage",
    "semgrep rule",
)
_T90_AUTOMATION_FORMAT_TOKENS = (
    "semgrep yaml",
    "native language linter",
    "project test or guard script",
    "keep as prose",
)


def _is_step2b_non_triage_ask_question_call(tool_call):
  """Returns True for Target 90 Step 2b non-triage pickers (storage tier, config scope, upstream)."""
  if not isinstance(tool_call, dict):
    return False
  if (
      str(_unwrap_json_val(tool_call.get("name") or "")).strip()
      not in _ASK_QUESTION_TOOL_NAMES
  ):
    return False
  raw_args = _unwrap_json_val(tool_call.get("args"))
  if not isinstance(raw_args, dict):
    return False
  questions = _unwrap_json_val(raw_args.get("questions"))
  if not isinstance(questions, list) or not questions:
    return False

  question_texts = []
  option_texts = []
  for q_item in questions:
    if not isinstance(q_item, dict):
      continue
    q_str = str(_unwrap_json_val(q_item.get("question") or "")).strip().lower()
    if q_str:
      question_texts.append(q_str)
    options = _unwrap_json_val(q_item.get("options"))
    if isinstance(options, list):
      for opt in options:
        opt_text = _extract_question_option_text(opt)
        if opt_text:
          option_texts.append(opt_text.lower())

  combined = " ".join(question_texts + option_texts)
  if not combined:
    return False

  if any(tok in combined for tok in _T90_TRIAGE_SIGNAL_TOKENS):
    return False

  scope_hits = sum(
      1
      for tok in _T90_CONFIG_SCOPE_TOKENS
      if any(tok in opt for opt in option_texts)
  )
  if (
      scope_hits >= 2
      or "scars.databases" in combined
      or "semgrep.extraruledirs" in combined
      or ".workflow/rules/" in combined
      or "save-config" in combined
  ):
    return True

  format_hits = sum(
      1
      for tok in _T90_AUTOMATION_FORMAT_TOKENS
      if any(tok in opt for opt in option_texts)
  )
  if format_hits >= 2:
    return True

  if any(ctx in combined for ctx in _T90_STORAGE_CONTEXT_TOKENS):
    tier_hits = sum(
        1
        for tok in _T90_STORAGE_TIER_TOKENS
        if any(tok in opt for opt in option_texts)
    )
    if tier_hits >= 2:
      return True

  if any(
      tok in combined
      for tok in (
          "upstream-submit",
          "upstream-feedback",
          "hedges333/makeflow-skill",
      )
  ):
    return True
  if "upstream" in combined and any(
      tok in combined for tok in ("issue", "share", "submit", "feedback", "github")
  ):
    return True

  return False


def _is_non_release_ask_question_call(tool_call):
  """Returns True when a tool call invokes a Target 90 lesson-triage ``ask_question`` or ``question`` prompt."""
  if not isinstance(tool_call, dict):
    return False
  if (
      str(_unwrap_json_val(tool_call.get("name") or "")).strip()
      not in _ASK_QUESTION_TOOL_NAMES
  ):
    return False
  if _is_release_ask_question_call(tool_call):
    return False
  return not _is_step2b_non_triage_ask_question_call(tool_call)


def _count_ask_question_items(tool_call):
  """Returns the number of structured question entries inside an ``ask_question`` call."""
  if not isinstance(tool_call, dict):
    return 0
  raw_args = _unwrap_json_val(tool_call.get("args"))
  if not isinstance(raw_args, dict):
    return 0
  questions = _unwrap_json_val(raw_args.get("questions"))
  if not isinstance(questions, list):
    return 0
  return sum(1 for item in questions if isinstance(item, dict))


def _is_completed_ask_question_response(step):
  """Returns True when a transcript step represents a completed non-denied ask_question response."""
  if not isinstance(step, dict):
    return False
  if is_human_user_input_step(step):
    return True
  step_type = str(step.get("type") or "").strip()
  if step_type not in ("GENERIC", "TOOL_RESULT"):
    return False
  raw_content = _unwrap_json_val(step.get("content"))
  text = raw_content if isinstance(raw_content, str) else str(raw_content or "")
  stripped = text.strip()
  if not stripped:
    return False
  if (
      stripped.startswith("BLOCKED:")
      or '"decision": "deny"' in stripped
      or "[SCAR-ID:" in stripped
      or "TRIGGER (THIS):" in stripped
      or "REJECTED (TRAP):" in stripped
  ):
    return False
  return True


def summarize_completed_ask_question_steps(
    steps, entry_step_idx, predicate=None
):
  """Summarizes completed post-entry ``ask_question`` calls and plain human replies.

  Reuses ``_is_planner_response_step``, ``_is_completed_ask_question_response``,
  and ``is_human_user_input_step`` so Target 90 closeout verification shares one
  canonical transcript parser (GH-414). By default, excludes both SemVer release
  prompts and Step 2b non-triage pickers (storage-tier, config-scope, and
  upstream-sharing prompts) from triage counts while still pairing their
  ``USER_INPUT`` responses so excluded prompts never spoof ``hasPlainHumanReply``.

  Args:
    steps: Ordered list of parsed transcript step dictionaries.
    entry_step_idx: Effective step index of gate entry, or ``-1`` to scan all steps.
    predicate: Optional callable ``(tool_call) -> bool`` selecting matching
      ``ask_question`` tool calls. Defaults to Target 90 lesson-triage calls
      (excluding SemVer release prompts and Step 2b storage-tier, config-scope,
      and upstream-sharing pickers).

  Returns:
    Dictionary with integer keys ``completedCalls`` and ``answeredQuestions``
    and boolean key ``hasPlainHumanReply``.
  """
  eff_predicate = predicate or _is_non_release_ask_question_call
  completed_calls = 0
  answered_questions = 0
  paired_user_positions = set()

  for pos, st in enumerate(steps):
    if not _is_planner_response_step(st):
      continue
    eff_idx = _step_effective_index(st, pos)
    if entry_step_idx >= 0 and eff_idx <= entry_step_idx:
      continue
    tool_calls = st.get("tool_calls") or []
    pending_all_ask_slots = {
        slot_idx
        for slot_idx, tc in enumerate(tool_calls)
        if isinstance(tc, dict)
        and str(_unwrap_json_val(tc.get("name") or "")).strip()
        in _ASK_QUESTION_TOOL_NAMES
    }
    pending_slots = {
        slot_idx: _count_ask_question_items(tc)
        for slot_idx, tc in enumerate(tool_calls)
        if eff_predicate(tc)
    }
    if not pending_all_ask_slots and not pending_slots:
      continue

    resp_idx = 0
    for later_pos in range(pos + 1, len(steps)):
      later_st = steps[later_pos]
      if not isinstance(later_st, dict):
        continue
      if _is_planner_response_step(later_st):
        break
      later_type = str(later_st.get("type") or "").strip()
      if later_type in ("GENERIC", "TOOL_RESULT"):
        pending_all_ask_slots.discard(resp_idx)
        if resp_idx in pending_slots:
          q_count = pending_slots.pop(resp_idx)
          if _is_completed_ask_question_response(later_st):
            completed_calls += 1
            answered_questions += q_count
        resp_idx += 1
      elif is_human_user_input_step(later_st):
        if pending_all_ask_slots or pending_slots:
          paired_user_positions.add(later_pos)
          if pending_slots:
            completed_calls += len(pending_slots)
            answered_questions += sum(pending_slots.values())
            pending_slots.clear()
          pending_all_ask_slots.clear()
        break

  has_plain_human_reply = False
  for pos, st in enumerate(steps):
    if not isinstance(st, dict):
      continue
    eff_idx = _step_effective_index(st, pos)
    if entry_step_idx >= 0 and eff_idx <= entry_step_idx:
      continue
    if pos not in paired_user_positions and is_human_user_input_step(st):
      has_plain_human_reply = True
      break

  return {
      "completedCalls": completed_calls,
      "answeredQuestions": answered_questions,
      "hasPlainHumanReply": has_plain_human_reply,
  }


def _has_completed_ask_question_in_steps(steps, entry_step_idx, predicate):
  """Returns True when a post-entry ask_question matching ``predicate`` has a completed paired response."""
  summary = summarize_completed_ask_question_steps(
      steps, entry_step_idx, predicate=predicate
  )
  return summary["completedCalls"] > 0


def resolve_t90_entry_step_index(steps, state_dir=None, entry=None):
  """Resolves the transcript step index where Target 90 (or T80->T90) began.

  Uses ``gate_entry.json`` when its ``gate`` is ``"T90"`` and carries a valid
  non-negative integer ``entryStepIndex``. Otherwise scans ``steps`` for the
  latest non-complete advance into ``T90`` or ``T80``.

  Args:
    steps: Ordered list of parsed transcript step dictionaries.
    state_dir: Optional path to ``.workflow/state``.
    entry: Optional preloaded ``gate_entry.json`` dictionary.

  Returns:
    Non-negative integer step index of Target 90 entry, or ``-1`` when unknown.
  """
  entry_step_idx = -1
  if isinstance(entry, dict) and entry.get("gate") == "T90":
    raw_idx = entry.get("entryStepIndex")
    if (
        isinstance(raw_idx, int)
        and not isinstance(raw_idx, bool)
        and raw_idx >= 0
    ):
      entry_step_idx = raw_idx

  if entry_step_idx < 0:
    eff_state_dir = state_dir or ""
    for idx, st in enumerate(steps):
      if not isinstance(st, dict) or st.get("type") != "PLANNER_RESPONSE":
        continue
      for adv in _extract_effective_advance_calls(
          st.get("tool_calls") or [], default_state_dir=eff_state_dir
      ):
        ev = adv.get("evidence") if isinstance(adv.get("evidence"), dict) else {}
        nxt = adv.get("nextTarget")
        if (nxt == "T90" and not bool(ev.get("complete"))) or nxt == "T80":
          entry_step_idx = _step_effective_index(st, idx)

  return entry_step_idx


def evaluate_t90_release_prompt_boundary(
    transcript_path, state_dir=None, workspace_dir=None, from_target=""
):
  """Verifies Target 90 ``make finish`` follows a completed SemVer release ``ask_question``.

  Inspects ``release.promptOnFinish`` configuration (default ``True``). When
  enabled and Target 90 (or direct ``T80 -> T90 --complete``) is active,
  requires a post-entry ``PLANNER_RESPONSE`` calling ``ask_question`` with
  SemVer release choices (``Unreleased``, ``patch``, ``minor``, ``major``)
  followed by its completed non-denied response or explicit human
  ``USER_INPUT`` turn before allowing ``make finish`` (GH-402).

  Args:
    transcript_path: Active session transcript JSONL path.
    state_dir: Optional path to ``.workflow/state``.
    workspace_dir: Optional workspace root directory override.
    from_target: Optional source target ID for the ``finish`` transition.

  Returns:
    Tuple ``(allowed, deny_reason)`` with a formatted ``SCAR-HCI-0008`` Vector 4
    Reflex when denied.
  """
  ws_dir = workspace_dir or ""
  if not ws_dir and state_dir and isinstance(state_dir, str):
    abs_state = os.path.abspath(state_dir)
    parent = os.path.dirname(abs_state)
    if (
        os.path.basename(abs_state) == "state"
        and os.path.basename(parent) == ".workflow"
    ):
      ws_dir = os.path.dirname(parent)

  try:
    from lib.config import resolve_workflow_config

    cfg = resolve_workflow_config(workspace_dir=ws_dir)
    if not bool((cfg.get("release") or {}).get("promptOnFinish", True)):
      return True, ""
  except (ImportError, OSError, ValueError):
    pass

  active_state = ActiveStateStore(state_dir).load() if state_dir else None
  entry = read_gate_entry(state_dir) if state_dir else None
  is_t90 = (active_state is not None and active_state.is_target_90()) or (
      entry is not None and entry.get("gate") == "T90"
  )
  is_t80_direct = (
      active_state is not None
      and active_state.target == "T80"
      and not active_state.is_terminal()
  ) or str(from_target or "").strip() in ("T80", "T90")
  if not (is_t90 or is_t80_direct):
    return True, ""

  if state_dir and is_verified_autopilot_armed(
      state_dir, transcript_path=transcript_path
  ):
    return True, ""

  eff_transcript = transcript_path or (
      str(entry.get("transcriptPath") or "") if entry else ""
  )
  if (
      not eff_transcript
      or not isinstance(eff_transcript, str)
      or not os.path.isfile(eff_transcript)
  ):
    return True, ""

  steps = load_transcript_steps(eff_transcript)
  entry_step_idx = resolve_t90_entry_step_index(
      steps, state_dir=state_dir, entry=entry
  )

  if _has_completed_ask_question_in_steps(
      steps, entry_step_idx, _is_release_ask_question_call
  ):
    return True, ""

  buf = io.StringIO()
  emit_reflex(
      stream=buf,
      scar_id="SCAR-HCI-0008",
      violation_code="TARGET90_RELEASE_PROMPT_REQUIRED",
      trigger=(
          "Target 90 make finish was invoked without a completed post-T90"
          " ask_question release prompt (Unreleased, patch, minor, major)."
      ),
      rejected=(
          "Completing Target 90 before prompting the operator via ask_question"
          " for a SemVer release decision (SCAR-HCI-0008, or opting out via"
          " release.promptOnFinish=false)."
      ),
      reflex=(
          "Call ask_question with SemVer release choices (Unreleased, patch,"
          " minor, major) and wait for the operator response before running"
          " make -f .workflow/state/Makefile finish. Set"
          " release.promptOnFinish=false in config for headless or unversioned"
          " repositories."
      ),
  )
  return False, buf.getvalue().strip()


def verify_mcp_gate_exit(
    state_dir, current_target, next_target, transcript_path=""
):
  """Server-side verification for ``workflow_advance_target`` pause-gate exits.

  Args:
    state_dir: Path to ``.workflow/state``.
    current_target: Active canonical target ID.
    next_target: Requested next canonical target ID.
    transcript_path: Optional active transcript JSONL path.

  Returns:
    Tuple of ``(allowed, deny_reason)``.
  """
  if (current_target, next_target) not in PAUSE_GATE_EXITS:
    return True, ""

  return evaluate_advance_target_turn_boundary(
      current_target,
      next_target,
      transcript_path,
      state_dir=state_dir,
  )


def _step_effective_index(step, fallback_idx):
  """Returns validated integer step_index from step, rejecting bool values.

  Args:
    step: Transcript step dictionary.
    fallback_idx: Zero-based list index fallback when step_index is absent.

  Returns:
    Integer step index for ordering comparisons.
  """
  s_idx = step.get("step_index") if isinstance(step, dict) else None
  if isinstance(s_idx, int) and not isinstance(s_idx, bool):
    return s_idx
  return fallback_idx


def read_active_subagent(state_dir):
  """Reads .workflow/state/active_subagent.json if present and valid.

  Args:
    state_dir: Path to .workflow/state directory.

  Returns:
    Parsed active subagent lock dictionary, or None when absent or invalid.
  """
  if not state_dir or not isinstance(state_dir, str):
    return None
  path = os.path.join(state_dir, ACTIVE_SUBAGENT_FILENAME)
  if not os.path.isfile(path):
    return None
  try:
    with open(path, "r", encoding="utf-8") as f:
      data = json.load(f)
    return data if isinstance(data, dict) else None
  except (
      OSError,
      UnicodeDecodeError,
      json.JSONDecodeError,
      ValueError,
      TypeError,
  ):
    return None


def record_active_subagent(
    state_dir, supervisor_cid, worker_type, transcript_path=""
):
  """Records Makeflow phase subagent dispatch in .workflow/state/active_subagent.json.

  Args:
    state_dir: Path to existing .workflow/state directory.
    supervisor_cid: Supervisor conversationId string.
    worker_type: Dispatched subagent TypeName string.
    transcript_path: Optional supervisor transcript.jsonl path.
  """
  if (
      not state_dir
      or not isinstance(state_dir, str)
      or not os.path.isdir(state_dir)
      or worker_type not in MAKEFLOW_PHASE_WORKERS
  ):
    return

  steps = load_transcript_steps(transcript_path) if transcript_path else []
  last_step_idx = -1
  for idx, st in enumerate(steps):
    last_step_idx = _step_effective_index(st, idx)

  payload = {
      "supervisorConversationId": str(supervisor_cid or "").strip(),
      "typeName": str(worker_type).strip(),
      "dispatchedStepIdx": last_step_idx,
      "dispatchedAt": time.time(),
      "transcriptPath": str(transcript_path or ""),
  }
  path = os.path.join(state_dir, ACTIVE_SUBAGENT_FILENAME)
  try:
    with open(path, "w", encoding="utf-8") as f:
      json.dump(payload, f, indent=2, sort_keys=True)
      f.write("\n")
  except OSError:
    pass


def clear_active_subagent(state_dir):
  """Unlinks .workflow/state/active_subagent.json when present.

  Args:
    state_dir: Path to .workflow/state directory.
  """
  if not state_dir or not isinstance(state_dir, str):
    return
  path = os.path.join(state_dir, ACTIVE_SUBAGENT_FILENAME)
  if os.path.isfile(path):
    try:
      os.unlink(path)
    except OSError:
      pass


def is_subagent_wakeup_step(step):
  """Returns True when step represents a reactive subagent completion wakeup.

  Excludes system "Reminder:" nudges so reminder injections do not prematurely
  unlock an active phase subagent airlock.

  Args:
    step: Transcript step dictionary.

  Returns:
    True when step is a non-reminder SYSTEM_MESSAGE or SYSTEM message delivery.
  """
  if not isinstance(step, dict):
    return False
  step_type = str(step.get("type") or "").strip()
  source = str(step.get("source") or "").strip()
  raw_content = _unwrap_json_val(step.get("content"))
  content = (
      raw_content.strip()
      if isinstance(raw_content, str)
      else str(raw_content or "").strip()
  )
  if content.startswith("Reminder:") or _is_makeflow_hook_system_message(
      content
  ):
    return False
  if step_type == "SYSTEM_MESSAGE":
    return True
  if source == "SYSTEM" and (
      "[Message]" in content or "<SYSTEM_MESSAGE>" in content
  ):
    return True
  return False


def is_human_user_input_step(step):
  """Returns True when step represents an explicit human operator USER_INPUT turn.

  Args:
    step: Transcript step dictionary.

  Returns:
    True when step is USER_EXPLICIT or non-SYSTEM USER_INPUT.
  """
  if not isinstance(step, dict):
    return False
  source = str(step.get("source") or "").strip()
  if source == "USER_EXPLICIT":
    return True
  step_type = str(step.get("type") or "").strip()
  return step_type == "USER_INPUT" and source != "SYSTEM"


def _maybe_record_phase_dispatch(
    tool_name, args, state_dir, caller_cid, transcript_path
):
  """Records active_subagent.json when invoke_subagent or OpenCode/Grok task/subagent starts a phase worker."""
  if tool_name == "invoke_subagent":
    worker_type = str(
        _unwrap_json_val(args.get("TypeName") or args.get("typeName") or "")
    ).strip()
  elif tool_name in ("task", "Task", "subagent"):
    worker_type = str(
        _unwrap_json_val(
            args.get("subagent_type")
            or args.get("subagentType")
            or args.get("agent")
            or args.get("TypeName")
            or ""
        )
    ).strip()
  else:
    return
  if worker_type in MAKEFLOW_PHASE_WORKERS:
    record_active_subagent(
        state_dir, caller_cid, worker_type, transcript_path=transcript_path
    )


def evaluate_subagent_airlock(payload, state_dir):
  """Enforces SCAR-PROC-0095 deterministic supervisory halt while phase subagents run.

  Args:
    payload: PreToolUse hook payload dictionary.
    state_dir: Resolved .workflow/state directory path.

  Returns:
    Tuple of (allowed, reason_string).
  """
  if not isinstance(payload, dict):
    return True, ""

  raw_tc = payload.get("toolCall")
  tool_call = raw_tc if isinstance(raw_tc, dict) else {}
  tool_name = str(_unwrap_json_val(tool_call.get("name") or "")).strip()
  raw_args = _unwrap_json_val(tool_call.get("args") or {})
  args = raw_args if isinstance(raw_args, dict) else {}

  read_only = bool(payload.get("readOnly") or payload.get("checkOnly"))
  active = read_active_subagent(state_dir)
  if active is None:
    if not read_only:
      _maybe_record_phase_dispatch(
          tool_name,
          args,
          state_dir,
          str(payload.get("conversationId") or "").strip(),
          str(payload.get("transcriptPath") or "").strip(),
      )
    return True, ""

  caller_cid = str(payload.get("conversationId") or "").strip()
  sup_cid = str(active.get("supervisorConversationId") or "").strip()
  if caller_cid and caller_cid != sup_cid:
    return True, ""

  transcript_path = str(payload.get("transcriptPath") or "").strip()
  eff_transcript = transcript_path or str(
      active.get("transcriptPath") or ""
  ).strip()
  raw_disp = active.get("dispatchedStepIdx", -1)
  dispatched_idx = (
      raw_disp
      if (isinstance(raw_disp, int) and not isinstance(raw_disp, bool))
      else -1
  )

  has_wakeup = False
  has_human_override = False
  for idx, st in enumerate(load_transcript_steps(eff_transcript)):
    if not isinstance(st, dict):
      continue
    if _step_effective_index(st, idx) <= dispatched_idx:
      continue
    if is_subagent_wakeup_step(st):
      has_wakeup = True
      break
    if is_human_user_input_step(st):
      has_human_override = True

  if has_wakeup:
    if not read_only:
      clear_active_subagent(state_dir)
      _maybe_record_phase_dispatch(
          tool_name, args, state_dir, caller_cid, eff_transcript
      )
    return True, ""

  if has_human_override and (
      tool_name in _ALL_SUPERVISOR_INSPECTION_TOOLS
      or _is_readonly_makeflow_mcp_tool(tool_name)
  ):
    if tool_name == "manage_subagents" and not read_only:
      action = str(
          _unwrap_json_val(args.get("Action") or args.get("action") or "")
      ).strip().lower()
      if action in ("kill", "kill_all"):
        clear_active_subagent(state_dir)
    return True, ""

  active_worker = str(active.get("typeName") or "subagent").strip()
  buf = io.StringIO()
  emit_reflex(
      stream=buf,
      scar_id="SCAR-PROC-0095",
      violation_code="CONCURRENT_SUPERVISOR_TOOL_CALL",
      trigger=(
          f"Supervisor invoked '{tool_name}' while Makeflow phase subagent"
          f" '{active_worker}' is still active"
          f" (dispatchedStepIdx={dispatched_idx}, no completion"
          " <SYSTEM_MESSAGE> wakeup recorded)."
      ),
      rejected=(
          "Bundling or running concurrent Depth-0 supervisor tool calls"
          " alongside an active phase subagent, duplicating worker scans"
          " and inflating supervisor context (SCAR-PROC-0095)."
      ),
      reflex=(
          "Halt supervisor tool execution immediately (`tool_calls: []`) and"
          " wait for the reactive <SYSTEM_MESSAGE> wakeup from"
          f" '{active_worker}' before calling further tools."
      ),
  )
  return False, buf.getvalue().strip()
