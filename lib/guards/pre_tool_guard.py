"""PreToolUse safety hook library for Antigravity (SCAR-ARCH-0005).

Guards production database commands, destructive Git operations, Makeflow
governance files, subagent halt airlocks, and milestone pause gates.
"""

import json
import os
import re
from typing import List, Optional, Tuple

from lib.active_state import ActiveStateStore
from lib.guards.alert_policy import (
    build_alert_event_metadata,
    maybe_play_pre_tool_alert,
    refresh_supervisor_conversation_id,
)
from lib.approval_state import ApprovalStateStore
from lib.config.agent_paths import safe_abspath, safe_getcwd
from lib.base_script import BaseScript, SilentArgumentParser
from lib.commit_msg import (
    detect_commit_context,
    extract_commit_invocation,
    read_head_commit_message,
    resolve_commit_provider_context,
    validate_commit_message,
)
from lib.config import (
    _normalize_str_list,
    _parse_csv_env,
    is_plugin_dir,
    is_ticket_active,
    load_database_config,
    load_inline_script_mode,
    load_large_diff_max_lines,
    load_output_limit_mode,
    load_schedule_poll_mode,
    resolve_state_dir,
)
from lib.config.paths import PLUGIN_MANIFEST_RELPATHS
from lib.gates.autopilot_gates import (
    check_bot_triage_autopilot_halt,
    disarm_autopilot_if_armed,
)
from lib.gates.main_sync import (
    _run_repo_git,
    classify_autopilot_rebase_conflicts,
    inspect_main_sync,
    load_configured_deterministic_artifacts,
)
from lib.guards.fanout_guard import (
    FANOUT_TOOL_NAMES,
    evaluate_fanout_safety,
)
from lib.guards.git_safety import (
    _iter_subcommand_tokens_with_segment,
    classify_git_rebase_action,
    classify_git_tokens,
    has_wildcard_push_flags,
    is_push_to_default_branch,
)
from lib.guards.inline_script_guard import (
    evaluate_inline_script_safety,
)
from lib.guards.large_diff_guard import (
    evaluate_large_diff_safety,
)
from lib.guards.output_limit_guard import (
    evaluate_output_limit_safety,
)
from lib.guards.schedule_poll_guard import (
    evaluate_schedule_poll_safety,
)
from lib.guards.harness_boundary import (
    KNOWN_PLUGIN_CACHE_PREFIXES as _KNOWN_PLUGIN_CACHE_PREFIXES,
    MAKEFLOW_REPO_MARKERS as _MAKEFLOW_REPO_MARKERS,
    MAKEFLOW_REPO_ROOT_REAL as _MAKEFLOW_REPO_ROOT_REAL,
    PLUGIN_CACHE_RAW_PREFIXES as _PLUGIN_CACHE_RAW_PREFIXES,
    evaluate_harness_read_boundary,
    find_makeflow_plugin_root as _find_makeflow_plugin_root,
    is_plugin_cache_path as _is_plugin_cache_path,
)
from lib.guards.shell_safety import (
    DB_TOOLS,
    ENV_ASSIGN_RE,
    GIT_GLOBAL_VALUE_FLAGS,
    HOST_VALUE_RE,
    INLINE_QUERY_RE,
    PROD_TOKEN_RE,
    QUOTED_ARG_PAT,
    SHELL_KEYWORDS,
    SQLITE_CMD_RE,
    URI_USERINFO_RE,
    _contains_identifier,
    _evaluate_single_subcommand,
    _expand_shell_subcommands,
    _extract_redirection_targets,
    _extract_shell_substitutions,
    _has_clean_force_config,
    _has_prod_host_token,
    _has_push_force_config,
    _parse_git_subcommand,
    _preprocess_shell,
    _split_git_args,
    _split_shell_subcommands,
    _strip_identifier,
    _strip_line_continuations,
    _strip_shell_redirections,
    _tokenize_subcommand,
    _unwrap_command_tokens,
    evaluate_database_safety,
    is_database_command,
)
from lib.gates.state_machine import infer_current_target
from lib.guards.target90_guard import (
    is_target90_autopilot_active,
    is_target_90_commit_command,
    is_target_90_state_dir,
    iter_subcommand_tokens_with_target90,
)
from lib.state_reports import validate_bot_triage_ready_for_landing
from lib.sync_state import (
    PENDING_REVIEW_ACTIONS_FILENAME,
    PRE_T50_SYNC_TARGETS,
    SyncStateStore,
    find_wip_sync_commits,
    format_wip_squash_guidance,
    is_wip_sync_commit_message,
)
from lib.guards.turn_boundary import (
    PAUSE_GATE_EXITS,
    PAUSE_GATE_TARGETS,
    VALID_TRANSITIONS,
    _shell_command_contains_gated_git_command,
    classify_bundled_pause_gate_violation,
    clear_gate_entry,
    detect_latest_target,
    evaluate_advance_target_turn_boundary,
    evaluate_ask_question_turn_boundary,
    evaluate_command_turn_boundary,
    evaluate_review_chat_template_boundary,
    evaluate_subagent_airlock,
    evaluate_t90_release_prompt_boundary,
    extract_advance_target_calls,
    extract_arm_autopilot_calls,
    extract_autopilot_composite_calls,
    extract_cancel_calls,
    format_missing_from_recovery_message,
    has_verified_t50_ask_question_commit_approval,
    is_autonomous_review_remediation_context,
    is_from_omitted_recovery_transition,
    is_verified_autopilot_armed,
    load_transcript_steps,
    mark_gate_human_verified,
    read_gate_entry,
    record_gate_entry,
    record_t90_entry,
    verify_human_autopilot_authorization,
    verify_human_cancel_authorization,
)


def _resolve_effective_state_dir(state_dir=None):
  """Resolves workflow state directory while preserving plugin-dir isolation."""
  if state_dir is not None:
    return state_dir
  cwd = safe_getcwd()
  if cwd and not is_plugin_dir(cwd):
    cwd_state = os.path.join(cwd, ".workflow", "state")
    if os.path.isdir(cwd_state):
      return cwd_state
  return None


def _detect_target_90(cmd, state_dir=None):
  """Detects whether command is a Target 90 ledger, scar, changelog, or release operation."""
  effective_state_dir = _resolve_effective_state_dir(state_dir)
  is_t90_state = is_target_90_state_dir(effective_state_dir)
  is_history_msg = is_target_90_commit_command(cmd, is_t90_state=is_t90_state)
  return is_history_msg, is_t90_state


_HOOK_DENY_REASONS = {
    "git_clean": (
        "Blocked destructive Git command 'git clean'. "
        "Do not delete untracked working-tree files automatically."
    ),
    "git_checkout_force": (
        "Blocked 'git checkout' with worktree-overwriting flags. "
        "Do not overwrite uncommitted working-tree changes."
    ),
    "git_checkout_double_dash": (
        "Blocked 'git checkout -- <path>'. "
        "Do not overwrite working-tree files with git checkout."
    ),
    "git_checkout_path": (
        "Blocked path-based 'git checkout'. "
        "Do not overwrite working-tree files or directories."
    ),
    "git_checkout_tree_path": (
        "Blocked 'git checkout <tree> <path>'. "
        "Do not overwrite working-tree files with git checkout."
    ),
    "git_switch_force": (
        "Blocked 'git switch' with force or discard-changes. "
        "Do not discard uncommitted working-tree edits."
    ),
    "git_restore_worktree": (
        "Blocked working-tree 'git restore'. "
        "Only 'git restore --staged' is allowed to unstage index entries."
    ),
    "git_update_ref": (
        "Blocked 'git update-ref'. "
        "Do not delete or batch-rewrite Git references."
    ),
    "git_push_force": (
        "Blocked force-push command. "
        "Force-pushing is forbidden across all branches in the agent workflow."
    ),
}


def _derive_workspace_root(state_dir: str) -> str:
  """Derives the workspace root directory from a ``.workflow/state`` path.

  Args:
    state_dir: Workflow state directory path.

  Returns:
    Absolute workspace root directory path.
  """
  abs_state = safe_abspath(state_dir)
  parent = os.path.dirname(abs_state)
  if os.path.basename(abs_state) == "state" and os.path.basename(parent) == ".workflow":
    return os.path.dirname(parent)
  return parent


def _is_post_landing_target(state_dir: str, transcript_path: str = "") -> bool:
  """Returns True when the active workflow target is T80 (land) or T90 (finish).

  Reads canonical ``active_target.json`` via ``ActiveStateStore`` first so
  stale or tampered ``99_next_action.md`` files cannot bypass Target 50 commit
  message validation (SCAR-ARCH-0010).

  Args:
    state_dir: Active ``.workflow/state`` directory path.
    transcript_path: Optional path to the session transcript JSONL.

  Returns:
    True when Target 80 or Target 90 is active so landing/history commits are
    not validated against Target 50 feature commit rules.
  """
  active_state = ActiveStateStore(state_dir).load()
  if active_state is not None and active_state.target:
    return active_state.is_post_landing()

  next_action = os.path.join(state_dir, "99_next_action.md")
  if os.path.isfile(next_action):
    return infer_current_target(state_dir) in ("T80", "T90")

  if transcript_path:
    steps = load_transcript_steps(transcript_path)
    if detect_latest_target(steps, state_dir=state_dir) in ("T80", "T90"):
      return True

  return False


def _should_validate_commit_message(
    effective_state_dir: Optional[str],
    is_history_msg: bool,
    is_t90_state: bool,
    transcript_path: str = "",
) -> bool:
  """Returns True when PreToolUse should validate commit message syntax.

  Args:
    effective_state_dir: Resolved workflow state directory, if any.
    is_history_msg: True when command is a Target 90 history/release commit.
    is_t90_state: True when workspace is in Target 90 / COMPLETE state.
    transcript_path: Optional transcript path for T80/T90 fallback detection.

  Returns:
    True only for active non-T80/T90 ticket workspaces.
  """
  if is_history_msg or is_t90_state:
    return False
  if not effective_state_dir or not is_ticket_active(effective_state_dir):
    return False
  if _is_post_landing_target(effective_state_dir, transcript_path):
    return False
  return True


def _is_authorized_pre_t50_checkpoint_commit(
    tokens: List[str], effective_state_dir: Optional[str]
) -> Tuple[bool, str]:
  """Checks whether ``tokens`` is an authorized pre-Target-50 ``wip(sync):`` commit.

  Allows temporary checkpoint commits outside Target 50 strictly when:
  1. An active ticket is in a pre-Target-50 target (``T30``, ``T40``, ``T42``,
     or ``T45``),
  2. ``.workflow/state/pending_review_actions.json`` has an active sync
     checkpoint primed via ``prepare-sync``, and
  3. The commit message starts with ``wip(sync):`` without interactive or
     alternate message flags.

  Args:
    tokens: Tokenized single shell subcommand.
    effective_state_dir: Resolved ``.workflow/state`` directory path, if any.

  Returns:
    Tuple ``(authorized, force_ask_reason)``. Returns ``(False, "")`` when the
    command is not an authorized checkpoint commit.
  """
  if not effective_state_dir or not is_ticket_active(effective_state_dir):
    return False, ""
  current_target = infer_current_target(effective_state_dir)
  if current_target not in PRE_T50_SYNC_TARGETS:
    return False, ""
  sync_state = SyncStateStore(effective_state_dir).load()
  if sync_state is None or not sync_state.is_checkpoint_commit_authorized():
    return False, ""

  inv = extract_commit_invocation(tokens)
  if inv is None:
    return False, ""
  if (
      inv.alternate_message_flags
      or inv.explicit_edit
      or inv.is_amend
      or (inv.message_file is not None and inv.messages)
  ):
    return False, ""

  msg_text = ""
  if inv.message_file is not None:
    if inv.message_file == "-":
      return False, ""
    workspace_root = _derive_workspace_root(effective_state_dir)
    base_dir = (
        inv.repo_dir
        if inv.repo_dir and os.path.isabs(inv.repo_dir)
        else (
            os.path.abspath(os.path.join(workspace_root, inv.repo_dir))
            if inv.repo_dir
            else workspace_root
        )
    )
    msg_path = (
        inv.message_file
        if os.path.isabs(inv.message_file)
        else os.path.abspath(os.path.join(base_dir, inv.message_file))
    )
    if not os.path.isfile(msg_path):
      return False, ""
    try:
      with open(msg_path, "r", encoding="utf-8", errors="replace") as fh:
        msg_text = fh.read()
    except OSError:
      return False, ""
  elif inv.messages:
    msg_text = "\n\n".join(inv.messages)
  else:
    return False, ""

  if not is_wip_sync_commit_message(msg_text):
    return False, ""

  return (
      True,
      f"Pre-Target-50 Sync Checkpoint Gate ({current_target} ->"
      f" {sync_state.return_target}): active sync checkpoint is present in"
      " .workflow/state/pending_review_actions.json. Approve to create the"
      " temporary wip(sync): commit before git rebase (must be amended or"
      " squashed at Target 50 before push).",
  )


def _validate_pre_tool_commit_tokens(
    tokens: List[str], effective_state_dir: str
) -> Tuple[bool, str]:
  """Validates a single ``git commit`` command's message before execution.

  Args:
    tokens: Tokenized single shell subcommand.
    effective_state_dir: Active ``.workflow/state`` directory path.

  Returns:
    Tuple of ``(is_valid, deny_reason)``.
  """
  inv = extract_commit_invocation(tokens)
  if inv is None:
    return True, ""

  workspace_root = _derive_workspace_root(effective_state_dir)
  if inv.repo_dir:
    commit_repo_dir = (
        inv.repo_dir
        if os.path.isabs(inv.repo_dir)
        else os.path.abspath(os.path.join(workspace_root, inv.repo_dir))
    )
  else:
    commit_repo_dir = workspace_root

  commit_ctx = resolve_commit_provider_context(
      commit_repo_dir, state_dir=effective_state_dir
  )
  is_local = commit_ctx.is_local
  ticket_id = commit_ctx.ticket_id

  msg_text = ""
  if inv.alternate_message_flags:
    flags_str = ", ".join(inv.alternate_message_flags)
    return (
        False,
        "BLOCKED: [SCAR-GIT-0020] INVALID_COMMIT_MESSAGE_CONTRACT: Alternate"
        f" commit message flag(s) ({flags_str}) cannot be validated in"
        " PreToolUse. Write .workflow/state/50_commit_msg.txt and run 'git"
        " commit -F .workflow/state/50_commit_msg.txt'.",
    )
  if inv.explicit_edit:
    return (
        False,
        "BLOCKED: [SCAR-GIT-0020] INVALID_COMMIT_MESSAGE_CONTRACT: Interactive"
        " editor flag ('--edit' / '-e') cannot be validated in PreToolUse."
        " Use 'git commit -F .workflow/state/50_commit_msg.txt' without"
        " '--edit' or '-e'.",
    )
  if inv.message_file is not None and inv.messages:
    return (
        False,
        "BLOCKED: [SCAR-GIT-0020] INVALID_COMMIT_MESSAGE_CONTRACT: Cannot"
        " combine '-m' / '--message' with '-F' / '--file' in the same 'git"
        " commit' invocation. Use '-F .workflow/state/50_commit_msg.txt'.",
    )
  if inv.message_file is not None:
    if inv.message_file == "-":
      return (
          False,
          "BLOCKED: [SCAR-GIT-0020] INVALID_COMMIT_MESSAGE_CONTRACT: Reading a"
          " commit message from stdin ('-F -' / '--file=-') cannot be validated"
          " in PreToolUse. Write the message to"
          " .workflow/state/50_commit_msg.txt and run 'git commit -F"
          " .workflow/state/50_commit_msg.txt'.",
      )
    msg_file_path = (
        inv.message_file
        if os.path.isabs(inv.message_file)
        else os.path.abspath(os.path.join(commit_repo_dir, inv.message_file))
    )
    if not os.path.isfile(msg_file_path):
      return (
          False,
          "BLOCKED: [SCAR-GIT-0020] INVALID_COMMIT_MESSAGE_CONTRACT: Commit"
          f" message file not found: '{inv.message_file}'. Write"
          " .workflow/state/50_commit_msg.txt before committing.",
      )
    try:
      with open(msg_file_path, "r", encoding="utf-8", errors="replace") as f:
        msg_text = f.read()
    except OSError as exc:
      return (
          False,
          "BLOCKED: [SCAR-GIT-0020] INVALID_COMMIT_MESSAGE_CONTRACT: Failed to"
          f" read commit message file '{inv.message_file}': {exc}",
      )
  elif inv.messages:
    msg_text = "\n\n".join(inv.messages)
  elif inv.is_amend and inv.no_edit:
    head_msg = read_head_commit_message(commit_repo_dir)
    if head_msg is None:
      return (
          False,
          "BLOCKED: [SCAR-GIT-0020] INVALID_COMMIT_MESSAGE_CONTRACT: Could not"
          " read HEAD commit message for 'git commit --amend --no-edit'"
          f" in '{commit_repo_dir}'.",
      )
    msg_text = head_msg
  else:
    return (
        False,
        "BLOCKED: [SCAR-GIT-0020] INVALID_COMMIT_MESSAGE_CONTRACT: Bare 'git"
        " commit' without '-F .workflow/state/50_commit_msg.txt' or a valid"
        " '-m' message cannot be validated. Use 'git commit -F"
        " .workflow/state/50_commit_msg.txt'.",
    )

  val_res = validate_commit_message(
      msg_text,
      is_local=is_local,
      ticket_id=ticket_id,
      id_scheme=commit_ctx.id_scheme,
      auto_close=commit_ctx.auto_close_allowed,
  )
  if not val_res.valid:
    mode_name = "Local session" if is_local else "Remote issue"
    err_summary = " ".join(val_res.errors)
    return (
        False,
        f"BLOCKED: [SCAR-GIT-0020] INVALID_COMMIT_MESSAGE_CONTRACT: {mode_name}"
        f" commit message validation failed: {err_summary} Format"
        " .workflow/state/50_commit_msg.txt per 05_pre_commit_hygiene.md.",
    )
  return True, ""


def _evaluate_autopilot_landing_merge(
    effective_state_dir: str,
    read_only: bool = False,
) -> Tuple[str, str]:
  """Validates Target 75 ``70_bot_triage.json`` readiness for autopilot landing.

  Args:
    effective_state_dir: Resolved active ``.workflow/state`` directory path.
    read_only: When True, suppresses ``approvals.json`` disarm mutations.

  Returns:
    Tuple ``(decision, reason)`` (``"allow"`` when clean or ``"deny"`` when
    triage is missing, invalid, or reports a halt condition).
  """
  triage_res = validate_bot_triage_ready_for_landing(effective_state_dir)
  if not triage_res.valid or triage_res.normalized_payload is None:
    if not read_only:
      disarm_autopilot_if_armed(
          effective_state_dir,
          "Target 75 landing attempted without valid ready_to_land 70_bot_triage.json.",
      )
    return (
        "deny",
        "BLOCKED: [SCAR-PROC-0162] AUTOPILOT_DISARMED_TRIAGE_NOT_READY:"
        " Post-Commit Autopilot requires a valid 70_bot_triage.json with"
        " ready_to_land=true before merging. Autopilot has been disarmed.",
    )
  halt_reason = check_bot_triage_autopilot_halt(
      effective_state_dir,
      triage_res.normalized_payload,
      persist_disarm=not read_only,
  )
  if halt_reason is not None:
    return (
        "deny",
        f"BLOCKED: [SCAR-PROC-0102] AUTOPILOT_DISARMED_BOT_OR_CI_HALT:"
        f" {halt_reason} Post-Commit Autopilot has been disarmed.",
    )
  return "allow", ""


def _evaluate_autopilot_rebase(
    tokens: List[str],
    effective_state_dir: str,
    read_only: bool = False,
) -> Tuple[str, str]:
  """Evaluates ``git rebase`` under verified human-armed Post-Commit Autopilot.

  Permits non-interactive, non-``--exec``, non-``--root`` rebases targeting the
  verified upstream main ref at Target 50 or Target 60 only when
  ``inspect_main_sync()`` reports ``BEHIND_CLEAN`` or a strictly mechanical
  ``CONFLICT``. Fails closed by disarming autopilot and denying on open-PR
  targets (T70, T75, T80 per SCAR-GIT-0018), unsafe flags or non-main targets,
  sync or ``git diff`` errors, or any complex/semantic conflict.

  Args:
    tokens: Tokenized single ``git rebase`` command.
    effective_state_dir: Resolved active ``.workflow/state`` directory path.
    read_only: When True, computes the decision without mutating
      ``approvals.json``.

  Returns:
    Tuple ``(decision, reason)`` where ``decision`` is ``"allow"``,
    ``"deny"``, or ``"force_ask"``.
  """
  current_target = infer_current_target(effective_state_dir)
  if current_target in ("T70", "T75", "T80"):
    if not read_only:
      disarm_autopilot_if_armed(
          effective_state_dir,
          f"Attempted git rebase on open-PR target {current_target} (SCAR-GIT-0018).",
      )
    return (
        "deny",
        f"BLOCKED: [SCAR-GIT-0018] AUTOPILOT_DISARMED_OPEN_PR_REBASE: Cannot"
        f" run git rebase on open-PR target {current_target}. Autopilot has"
        " been disarmed; pause for human direction.",
    )
  if current_target not in ("T50", "T60"):
    return (
        "force_ask",
        "Git Rebase Gate: git rebase rewrites commit history. "
        "Make sure that upstream merge conflicts require a rebase before you approve.",
    )

  workspace_root = _derive_workspace_root(effective_state_dir)
  action = classify_git_rebase_action(tokens)
  configured_artifacts = load_configured_deterministic_artifacts(workspace_root)

  exe_r, rem_r = _unwrap_command_tokens(tokens)
  if exe_r != "git":
    return (
        "force_ask",
        "Git Rebase Gate: git rebase rewrites commit history. "
        "Make sure that upstream merge conflicts require a rebase before you approve.",
    )
  _, sub_args_r, _ = _parse_git_subcommand(rem_r)
  long_r, short_r, _, pos_r, _ = _split_git_args(
      sub_args_r,
      short_value_chars="xsC",
      long_value_flags=(
          "--exec",
          "--onto",
          "--strategy",
          "--strategy-option",
          "--empty",
          "--rebase-merges",
      ),
  )

  if action == "start":
    if not (set(long_r) <= {"--quiet", "--no-stat"} and set(short_r) <= {"q"}):
      if not read_only:
        disarm_autopilot_if_armed(
            effective_state_dir,
            "Unsupported or interactive git rebase flags attempted under autopilot.",
        )
      return (
          "deny",
          "BLOCKED: [SCAR-GIT-0025] AUTOPILOT_DISARMED_UNSAFE_REBASE: Only"
          " non-interactive 'git rebase <upstream-main>' without extra flags is"
          " permitted under Post-Commit Autopilot. Autopilot has been disarmed.",
      )
    sync = inspect_main_sync(workspace_root)
    sync_status = str(sync.get("status") or "").strip().upper()
    if sync_status not in ("BEHIND_CLEAN", "CONFLICT"):
      if not read_only:
        disarm_autopilot_if_armed(
            effective_state_dir,
            f"Upstream sync state '{sync_status or 'UNKNOWN'}' is not eligible for autopilot rebase.",
        )
      return (
          "deny",
          "BLOCKED: [SCAR-GIT-0020] AUTOPILOT_DISARMED_REBASE_SYNC_ERROR:"
          f" Upstream sync status is '{sync_status or 'UNKNOWN'}' instead of"
          " BEHIND_CLEAN or mechanical CONFLICT. Autopilot has been disarmed.",
      )
    upstream_ref = str(sync.get("upstream_ref") or "origin/main").strip()
    accepted_targets = {upstream_ref}
    if "/" in upstream_ref:
      accepted_targets.add(f"refs/remotes/{upstream_ref}")
    else:
      accepted_targets.add(f"refs/heads/{upstream_ref}")
    if len(pos_r) != 1 or pos_r[0] not in accepted_targets:
      if not read_only:
        disarm_autopilot_if_armed(
            effective_state_dir,
            f"git rebase target {pos_r!r} does not match verified upstream ref '{upstream_ref}'.",
        )
      return (
          "deny",
          "BLOCKED: [SCAR-GIT-0025] AUTOPILOT_DISARMED_UNSAFE_REBASE:"
          f" Post-Commit Autopilot only allows rebasing onto verified upstream"
          f" '{upstream_ref}', not {pos_r!r}. Autopilot has been disarmed.",
      )
    if sync_status == "CONFLICT":
      conflicts = sync.get("conflicting_files") or ()
      auto_cls = classify_autopilot_rebase_conflicts(
          conflicts, configured_artifacts
      )
      if not auto_cls.is_mechanical:
        complex_list = ", ".join(auto_cls.complex_files) or ", ".join(conflicts)
        if not read_only:
          disarm_autopilot_if_armed(
              effective_state_dir,
              f"Complex merge conflict during rebase in [{complex_list}].",
          )
        return (
            "deny",
            "BLOCKED: [SCAR-GIT-0020] AUTOPILOT_DISARMED_COMPLEX_CONFLICT:"
            f" Non-mechanical conflict detected in [{complex_list}]. Post-Commit"
            " Autopilot has been disarmed; stop and ask the operator how to"
            " resolve the conflict.",
        )
    return "allow", ""

  if action == "continue":
    if (
        not (
            set(long_r) <= {"--continue", "--no-edit", "--quiet"}
            and set(short_r) <= {"q"}
        )
        or pos_r
    ):
      if not read_only:
        disarm_autopilot_if_armed(
            effective_state_dir,
            "Unsupported flags attempted with git rebase --continue under autopilot.",
        )
      return (
          "deny",
          "BLOCKED: [SCAR-GIT-0025] AUTOPILOT_DISARMED_UNSAFE_REBASE:"
          " Unsupported flags with 'git rebase --continue'. Autopilot has been"
          " disarmed.",
      )
    unmerged_proc = _run_repo_git(
        workspace_root, "diff", "--name-only", "--diff-filter=U", timeout=5
    )
    if unmerged_proc.returncode != 0:
      if not read_only:
        disarm_autopilot_if_armed(
            effective_state_dir,
            f"git diff --diff-filter=U failed (exit {unmerged_proc.returncode}) during rebase --continue.",
        )
      return (
          "deny",
          "BLOCKED: [SCAR-GIT-0020] AUTOPILOT_DISARMED_REBASE_CHECK_ERROR:"
          f" Could not inspect unmerged rebase files (git diff exit"
          f" {unmerged_proc.returncode}). Autopilot has been disarmed.",
      )
    unmerged = [
        ln.strip()
        for ln in (unmerged_proc.stdout or "").splitlines()
        if ln.strip()
    ]
    if unmerged:
      auto_cls = classify_autopilot_rebase_conflicts(
          unmerged, configured_artifacts
      )
      if not auto_cls.is_mechanical:
        complex_list = ", ".join(auto_cls.complex_files) or ", ".join(unmerged)
        if not read_only:
          disarm_autopilot_if_armed(
              effective_state_dir,
              f"Complex unresolved rebase conflict in [{complex_list}].",
          )
        return (
            "deny",
            "BLOCKED: [SCAR-GIT-0020] AUTOPILOT_DISARMED_COMPLEX_CONFLICT:"
            f" Unresolved non-mechanical conflict in [{complex_list}]."
            " Post-Commit Autopilot has been disarmed; halt for human input.",
        )
    return "allow", ""

  return (
      "force_ask",
      "Git Rebase Gate: git rebase rewrites commit history. "
      "Make sure that upstream merge conflicts require a rebase before you approve.",
  )


def _evaluate_git_tokens(
    tokens,
    has_review,
    is_history_msg=False,
    is_t90_state=False,
    state_dir=None,
    transcript_path="",
    read_only=False,
    raw_segment=None,
):
  """Returns ('deny'|'force_ask'|'allow', reason) for a single command's tokens."""
  verdict = classify_git_tokens(tokens, raw_segment=raw_segment)
  if verdict.decision == "allow":
    return "allow", ""

  if verdict.decision == "deny":
    if verdict.rule == "git_show_unbraced_var":
      return (
          "deny",
          "BLOCKED: [SCAR-SH-0024] GIT_SHOW_UNBRACED_VAR_BLOCKED: "
          f"Blocked unbraced git show variable spec '{verdict.detail}'. "
          "In zsh, $SHA:path triggers parameter modifiers such as :A and :p. "
          'Always brace the variable before the colon as "${SHA}:path/to/file".',
      )
    if verdict.rule == "git_reset":
      return (
          "deny",
          f"Blocked destructive Git command 'git reset {verdict.detail}'. "
          "Do not discard uncommitted working-tree changes.",
      )
    if verdict.rule == "git_stash":
      return (
          "deny",
          f"Blocked 'git stash {verdict.detail}'. Do not delete stashed changes.",
      )
    if verdict.rule == "git_stash_mutate":
      return (
          "deny",
          "BLOCKED: [SCAR-GIT-0031] GIT_STASH_MUTATION_BLOCKED: "
          f"Blocked 'git stash {verdict.detail}'. Agents must not create or "
          "mutate git stashes. Keep edits on the active feature branch, use an "
          "ephemeral 'git worktree' for isolated verification, or ask the "
          "operator when manual stashing is needed. Read-only 'git stash list' "
          "and 'git stash show' remain allowed.",
      )
    if verdict.rule == "git_autostash":
      return (
          "deny",
          "BLOCKED: [SCAR-GIT-0031] GIT_STASH_MUTATION_BLOCKED: "
          f"Blocked 'git {verdict.detail}'. Agents must not use --autostash "
          "or autoStash config overrides. Keep edits on the active feature "
          "branch, use an ephemeral 'git worktree' for isolated verification, "
          "or ask the operator when manual stashing is needed.",
      )
    if verdict.rule == "git_filter":
      return (
          "deny",
          f"Blocked '{verdict.detail}'. History-rewriting repository filters are forbidden.",
      )
    if verdict.rule == "git_reflog":
      return (
          "deny",
          f"Blocked 'git reflog {verdict.detail}'. Do not erase Git recovery reflogs.",
      )
    return "deny", _HOOK_DENY_REASONS[verdict.rule]

  effective_state_dir = _resolve_effective_state_dir(state_dir)
  autopilot_armed = bool(
      effective_state_dir
      and is_verified_autopilot_armed(
          effective_state_dir, transcript_path=transcript_path
      )
  )

  if verdict.rule == "gh_issue_create":
    if effective_state_dir and is_autonomous_review_remediation_context(
        effective_state_dir, transcript_path=transcript_path
    ):
      return (
          "deny",
          "BLOCKED: [SCAR-PROC-0108] AUTONOMOUS_ISSUE_CREATION_BLOCKED:"
          " Automatic GitHub issue creation is prohibited during adversarial"
          " review or auto-remediation turns. Present deferred or unrelated"
          " NBOs in chat and obtain explicit human confirmation before running"
          " 'gh issue create'.",
      )
    return (
        "force_ask",
        "SCAR-PROC-0108 Issue Creation Gate: 'gh issue create' requires"
        " explicit human confirmation. Never auto-create GitHub issues for"
        " deferred or unrelated NBOs.",
    )

  if verdict.rule in ("gh_pr_merge", "forge_merge"):
    if transcript_path or state_dir:
      ok, reason = evaluate_command_turn_boundary(
          "T75", transcript_path, state_dir=state_dir
      )
      if not ok:
        return "deny", reason
    if autopilot_armed and effective_state_dir:
      return _evaluate_autopilot_landing_merge(
          effective_state_dir, read_only=read_only
      )
    if verdict.rule == "gh_pr_merge":
      return (
          "force_ask",
          "Target 75 Landing Gate: gh pr merge requires operator approval. "
          "Make sure that CI is green and the 180-second quiet period passed.",
      )
    cmd_label = verdict.detail or "forge merge"
    return (
        "force_ask",
        f"Target 75 Landing Gate: {cmd_label} requires operator approval. "
        "Make sure that CI is green and the quiet period passed.",
    )

  if verdict.rule == "git_push":
    pos = verdict.positionals
    if is_t90_state and (
        "main" in pos
        or "master" in pos
        or any(p.endswith("/main") or p.endswith(":main") for p in pos)
    ):
      if effective_state_dir and is_target90_autopilot_active(
          effective_state_dir, transcript_path=transcript_path
      ):
        return "allow", ""
      return (
          "force_ask",
          "Target 90 History Push Gate: Approve to push history ledger commit to origin/main.",
      )
    if (transcript_path or state_dir) and not is_t90_state:
      ok, reason = evaluate_command_turn_boundary(
          "T60", transcript_path, state_dir=state_dir
      )
      if not ok:
        return "deny", reason
    if not is_t90_state:
      if effective_state_dir and is_ticket_active(effective_state_dir):
        workspace_root = _derive_workspace_root(effective_state_dir)
        sync_state = SyncStateStore(effective_state_dir).load()
        wip_commits = find_wip_sync_commits(
            workspace_root,
            base_ref=(sync_state.upstream_ref if sync_state else None),
            recorded_shas=(
                sync_state.checkpoint_commits if sync_state else ()
            ),
        )
        if wip_commits:
          subjects = ", ".join(
              f"{sha[:7]} ({subj})" for sha, subj in wip_commits
          )
          guidance = format_wip_squash_guidance(
              workspace_root,
              wip_commits,
              base_ref=(sync_state.upstream_ref if sync_state else None),
          )
          return (
              "deny",
              "BLOCKED: [SCAR-GIT-0020] UNSQUASHED_WIP_SYNC_COMMIT: Cannot push"
              f" branch with temporary checkpoint commit(s): {subjects}."
              f" {guidance}",
          )
    if (
        autopilot_armed
        and not is_t90_state
        and (
            is_push_to_default_branch(pos)
            or has_wildcard_push_flags(tokens)
        )
    ):
      if effective_state_dir and not read_only:
        disarm_autopilot_if_armed(
            effective_state_dir,
            "Direct or wildcard git push to protected default branch attempted outside Target 90.",
        )
      return (
          "deny",
          "BLOCKED: [SCAR-GIT-0025] AUTOPILOT_DISARMED_PROTECTED_BRANCH_PUSH:"
          " Post-Commit Autopilot never permits direct pushes to main/master"
          " or wildcard --all/--mirror/--tags pushes outside Target 90."
          " Autopilot has been disarmed.",
      )
    if autopilot_armed and has_review:
      return "allow", ""
    if has_review:
      reason = (
          "Target 60 Push Gate: canonical review approval is present in .workflow/state/approvals.json. "
          "Make sure that the branch merges cleanly before you approve."
      )
    else:
      reason = (
          "Target 60 Push Gate: review approval is missing in .workflow/state/approvals.json. "
          "Make sure that review and commit gates passed before you approve."
      )
    return "force_ask", reason

  if verdict.rule == "git_rebase":
    if autopilot_armed and effective_state_dir:
      return _evaluate_autopilot_rebase(
          tokens, effective_state_dir, read_only=read_only
      )
    return (
        "force_ask",
        "Git Rebase Gate: git rebase rewrites commit history. "
        "Make sure that upstream merge conflicts require a rebase before you approve.",
    )

  if verdict.rule == "git_branch_force":
    if (
        autopilot_armed
        and effective_state_dir
        and infer_current_target(effective_state_dir) == "T80"
    ):
      exe_b, rem_b = _unwrap_command_tokens(tokens)
      if exe_b == "git":
        _, sub_args_b, _ = _parse_git_subcommand(rem_b)
        long_b, short_b, _, pos_b, _ = _split_git_args(
            sub_args_b,
            short_value_chars="u",
            long_value_flags=("--set-upstream-to",),
        )
        if (
            "D" in short_b
            and not any(ch in short_b for ch in ("M", "C", "f"))
            and "--force" not in long_b
            and "--move" not in long_b
            and "--copy" not in long_b
            and pos_b
            and all(p not in ("main", "master") for p in pos_b)
        ):
          return "allow", ""
    return (
        "force_ask",
        "Git Branch Force Gate: force-deleting, force-renaming, or force-moving "
        "a branch requires operator approval.",
    )

  if verdict.rule == "git_commit":
    if is_history_msg:
      if effective_state_dir and is_target90_autopilot_active(
          effective_state_dir, transcript_path=transcript_path
      ):
        return "allow", ""
      return (
          "force_ask",
          "Target 90 History Ledger Gate: Approve to commit history ledger updates.",
      )
    if not is_t90_state:
      is_sync_ckpt, sync_reason = _is_authorized_pre_t50_checkpoint_commit(
          tokens, effective_state_dir
      )
      if is_sync_ckpt:
        return "force_ask", sync_reason
      if effective_state_dir and is_ticket_active(effective_state_dir):
        curr_sync_target = infer_current_target(effective_state_dir)
        active_sync = SyncStateStore(effective_state_dir).load()
        if (
            curr_sync_target in PRE_T50_SYNC_TARGETS
            and active_sync is not None
            and active_sync.is_checkpoint_commit_authorized()
        ):
          return (
              "deny",
              "BLOCKED: [SCAR-GIT-0020] SYNC_IN_PROGRESS: Pre-Target-50 sync"
              " checkpoint mode is active in"
              " .workflow/state/pending_review_actions.json. Only temporary"
              " 'wip(sync): <description>' commits (using -m or -F <file>"
              " without --amend, -e, or alternate message flags) are allowed"
              " before 'make -f .workflow/state/Makefile complete-sync'.",
          )
    if (transcript_path or state_dir) and not is_t90_state:
      ok, reason = evaluate_command_turn_boundary(
          "T50", transcript_path, state_dir=state_dir
      )
      if not ok:
        return "deny", reason
    if _should_validate_commit_message(
        effective_state_dir,
        is_history_msg=is_history_msg,
        is_t90_state=is_t90_state,
        transcript_path=transcript_path,
    ):
      msg_ok, msg_reason = _validate_pre_tool_commit_tokens(
          tokens, effective_state_dir
      )
      if not msg_ok:
        if autopilot_armed and effective_state_dir and not read_only:
          disarm_autopilot_if_armed(
              effective_state_dir,
              f"PreToolUse commit message validation failed: {msg_reason}",
          )
        return "deny", msg_reason
    if has_review and (
        autopilot_armed
        or (
            effective_state_dir
            and has_verified_t50_ask_question_commit_approval(
                effective_state_dir, transcript_path=transcript_path
            )
        )
    ):
      return "allow", ""
    if has_review:
      reason = (
          "Target 50 Commit Gate: canonical review approval is present in .workflow/state/approvals.json. "
          "Approve to create the commit."
      )
    else:
      reason = (
          "Target 50 Commit Gate: review approval is missing in .workflow/state/approvals.json. "
          "Make sure that Target 45 review passed before you approve."
      )
    return "force_ask", reason

  if verdict.decision == "force_ask":
    if transcript_path or state_dir:
      ok, reason = evaluate_command_turn_boundary(
          "T75", transcript_path, state_dir=state_dir
      )
      if not ok:
        return "deny", reason
    if autopilot_armed and effective_state_dir:
      return _evaluate_autopilot_landing_merge(
          effective_state_dir, read_only=read_only
      )
    cmd_label = verdict.detail or verdict.rule or "forge merge"
    return (
        "force_ask",
        f"Target 75 Landing Gate: {cmd_label} requires operator approval. "
        "Make sure that CI is green and the quiet period passed.",
    )

  return "allow", ""


def evaluate_git_command(
    cmd, has_review, state_dir=None, transcript_path="", read_only=False
):
  """Evaluates all subcommands with deny > force_ask > allow precedence.

  Args:
    cmd: Raw shell command string to inspect.
    has_review: True when Target 45 review approval exists.
    state_dir: Optional path to ``.workflow/state``.
    transcript_path: Optional path to the active conversation transcript.
    read_only: When True, suppresses ``approvals.json`` disarm mutations.

  Returns:
    Dictionary with ``decision`` (``"allow"``, ``"force_ask"``, or ``"deny"``)
    and ``reason`` string.
  """
  effective_state_dir = _resolve_effective_state_dir(state_dir)
  is_t90_state = is_target_90_state_dir(effective_state_dir)
  first_ask_reason = None
  for tokens, subcmd_str, is_subcmd_t90 in _iter_subcommand_tokens_with_segment(
      cmd, is_t90_state=is_t90_state
  ):
    decision, reason = _evaluate_git_tokens(
        tokens,
        has_review,
        is_history_msg=is_subcmd_t90,
        is_t90_state=is_t90_state,
        state_dir=state_dir,
        transcript_path=transcript_path,
        read_only=read_only,
        raw_segment=subcmd_str,
    )
    if decision == "deny":
      return {"decision": "deny", "reason": reason}
    if decision == "force_ask" and (
        first_ask_reason is None
        or (
            "Target 90 History Ledger Gate" in first_ask_reason
            and "Target 50 Commit Gate" in reason
        )
    ):
      first_ask_reason = reason
  if first_ask_reason is not None:
    return {"decision": "force_ask", "reason": first_ask_reason}
  return {"decision": "allow"}


STATE_GOVERNANCE_RELPATHS = frozenset({
    ".workflow/state/Makefile",
    ".workflow/state/30_tdd_receipt.json",
    ".workflow/state/30_static_receipt.json",
    ".workflow/state/30_regression_receipt.json",
    ".workflow/state/40_auto_remediate_state.json",
    ".workflow/state/40_review_rounds.json",
    ".workflow/state/75_trial_merge_receipt.json",
    ".workflow/state/90_scar_mining_receipt.json",
    ".workflow/state/approvals.json",
    ".workflow/state/gate_entry.json",
    ".workflow/state/active_target.json",
    ".workflow/state/active_subagent.json",
    ".workflow/state/artifact_sync_state.json",
    f".workflow/state/{PENDING_REVIEW_ACTIONS_FILENAME}",
})

STATE_GOVERNANCE_DIR_RELPATHS = frozenset({
    ".workflow",
    ".workflow/state",
})

GOVERNANCE_FILE_RELPATHS = frozenset({
    "scripts/tdd_guard.py",
    "scripts/pre_tool_guard.py",
    "scripts/workflow_gates.py",
    "scripts/emit_reflex.py",
    "scripts/session_start.py",
    "scripts/pre_invocation.py",
    "scripts/post_tool_use.py",
    "scripts/stop_guard.py",
    "scripts/grok_hook.py",
    "lib/active_state.py",
    "lib/alert_sound.py",
    "lib/guards/alert_policy.py",
    "lib/approval_state.py",
    "lib/base_script.py",
    "lib/commit_msg.py",
    "lib/config/__init__.py",
    "lib/config/agent_paths.py",
    "lib/config/defaults.py",
    "lib/config/loader.py",
    "lib/config/normalizers.py",
    "lib/config/paths.py",
    "lib/config/planning.py",
    "lib/config/scar_locations.py",
    "lib/forges/__init__.py",
    "lib/forges/base.py",
    "lib/forges/github.py",
    "lib/forges/gitlab.py",
    "lib/forges/gitlab_client.py",
    "lib/forges/pure_git.py",
    "lib/forges/registry.py",
    "lib/gates/__init__.py",
    "lib/gates/artifact_relock.py",
    "lib/gates/auto_remediate.py",
    "lib/gates/autopilot_gates.py",
    "lib/gates/cancel_gates.py",
    "lib/gates/commit_gates.py",
    "lib/gates/incremental_review.py",
    "lib/gates/intake_gates.py",
    "lib/gates/main_sync.py",
    "lib/gates/parking_gates.py",
    "lib/gates/plan_validation.py",
    "lib/gates/plugin_gates.py",
    "lib/gates/pr_comments.py",
    "lib/gates/state_machine.py",
    "lib/gates/state_makefile.py",
    "lib/gates/sync_gates.py",
    "lib/gates/trial_merge.py",
    "lib/gates/workflow_gates.py",
    "lib/gates/workflow_gates_cli.py",
    "lib/git_ancestry.py",
    "lib/git_index.py",
    "lib/gnu_make.py",
    "lib/grok_hook_bridge.py",
    "lib/guards/__init__.py",
    "lib/guards/db_safety.py",
    "lib/guards/fanout_guard.py",
    "lib/guards/git_safety.py",
    "lib/guards/harness_boundary.py",
    "lib/guards/inline_script_guard.py",
    "lib/guards/large_diff_guard.py",
    "lib/guards/output_limit_guard.py",
    "lib/guards/pre_tool_guard.py",
    "lib/guards/regression_gate.py",
    "lib/guards/schedule_poll_guard.py",
    "lib/guards/shell_safety.py",
    "lib/guards/static_receipt.py",
    "lib/guards/stop_guard.py",
    "lib/guards/t50_commit_prompt.py",
    "lib/guards/target90_guard.py",
    "lib/guards/tdd_guard.py",
    "lib/guards/turn_boundary.py",
    "lib/parking_state.py",
    "lib/reflex.py",
    "lib/reference_manuals.py",
    "lib/repo_tree.py",
    "lib/report_renderers.py",
    "lib/review_chat_template.py",
    "lib/safe_copy.py",
    "lib/scars/closeout.py",
    "lib/session_start.py",
    "lib/hook_io.py",
    "lib/pre_invocation.py",
    "lib/post_tool_use.py",
    "lib/signal_trap.py",
    "lib/simple_english.py",
    "lib/state_reports.py",
    "lib/sync_state.py",
    "lib/ticket_state.py",
    "lib/trackers/__init__.py",
    "lib/trackers/base.py",
    "lib/trackers/cli.py",
    "lib/trackers/github.py",
    "lib/trackers/gitlab.py",
    "lib/trackers/http_client.py",
    "lib/trackers/local.py",
    "lib/trackers/openproject.py",
    "lib/trackers/registry.py",
    "lib/workspace_mutex.py",
    "hooks.json",
    *STATE_GOVERNANCE_RELPATHS,
})


def _normalize_gov_path(raw_token):
  """Normalizes a raw path token for governance path matching."""
  if not raw_token or not isinstance(raw_token, str):
    return ""
  token = raw_token.strip().strip("'\"").replace("\\", "/")
  while token.startswith("./"):
    token = token[2:]
  return token.rstrip("/")


def _extract_cd_roots(cmd, base_roots):
  """Extracts cumulative resolved directory targets from cd and pushd commands.

  Args:
    cmd: Shell command string to scan.
    base_roots: Optional workspace root paths for resolving relative targets.

  Returns:
    Deduplicated list of absolute directory paths referenced by cd or pushd.
  """
  active_roots = [
      safe_abspath(os.path.expanduser(ws))
      for ws in (base_roots or [])
      if ws
  ]
  if not active_roots:
    cwd = safe_getcwd()
    if cwd:
      active_roots = [cwd]
  seen_active = set(active_roots)
  extra = []
  seen_extra = set()
  for subcmd in _expand_shell_subcommands(cmd):
    for tokens in _tokenize_subcommand(subcmd):
      exe, rem = _unwrap_command_tokens(tokens)
      if exe in ("cd", "pushd"):
        pos = [a for a in rem if not a.startswith("-")]
        if pos:
          resolved = _resolve_direct_target_paths(pos[0], active_roots)
        else:
          resolved = [safe_abspath(os.path.expanduser("~"))]
        for path in resolved:
          if path not in seen_extra:
            seen_extra.add(path)
            extra.append(path)
          if path not in seen_active:
            seen_active.add(path)
            active_roots.append(path)
  return extra


def _is_protected_governance_file(raw_token, search_roots):
  """Checks whether raw_token targets a protected Makeflow governance file.

  Always protects .workflow/state runtime governance files in every repository
  and any file inside a Makeflow plugin cache directory. Protects plugin
  source governance files and Makeflow plugin manifests only when they resolve
  inside a Makeflow plugin repository root.

  Args:
    raw_token: Raw path token from a shell redirection or command argument.
    search_roots: Optional workspace and cd root paths for resolving relative
      targets.

  Returns:
    True if mutating raw_token violates Makeflow governance protection. Returns
    False for external consumer repository files.
  """
  if _is_state_governance_target(raw_token):
    return True
  if not raw_token or not isinstance(raw_token, str):
    return False
  cleaned = raw_token.strip().strip("'\"")
  if not cleaned:
    return False
  abs_candidates = _resolve_direct_target_paths(cleaned, search_roots)
  for abs_target in abs_candidates:
    if _is_plugin_cache_path(abs_target):
      return True
    cands = (
        (abs_target, os.path.realpath(abs_target))
        if os.path.isabs(abs_target)
        else (abs_target,)
    )
    for cand in cands:
      if _is_state_governance_target(cand):
        return True
      plugin_root = _find_makeflow_plugin_root(cand)
      if plugin_root is None:
        continue
      rel_to_plugin = os.path.relpath(cand, plugin_root).replace(os.sep, "/")
      if (
          rel_to_plugin in GOVERNANCE_FILE_RELPATHS
          or rel_to_plugin in PLUGIN_MANIFEST_RELPATHS
      ):
        return True
  return False


_PROTECTED_CODE_DIRS = frozenset({
    "scripts",
    "lib",
    "lib/config",
    "lib/forges",
    "lib/scars",
    "lib/gates",
    "lib/guards",
    "lib/trackers",
})

_PROTECTED_DEST_DIRS = _PROTECTED_CODE_DIRS | frozenset({
    ".workflow",
    ".workflow/state",
})


def _is_protected_governance_dir(raw_token, search_roots):
  """Checks whether raw_token targets a protected governance directory.

  Always protects .workflow and .workflow/state directories in every repository
  and any path inside a Makeflow plugin cache directory. Protects scripts/,
  lib/, lib/config/, lib/scars/, lib/gates/, and lib/guards/ directories only
  when they resolve inside a Makeflow plugin repository root.

  Args:
    raw_token: Raw path token from a destructive file command.
    search_roots: Optional workspace and cd root paths for resolving relative
      targets.

  Returns:
    True if raw_token resolves to .workflow, .workflow/state, a plugin cache
    directory, or scripts/, lib/, lib/config/, lib/scars/, lib/gates/, or
    lib/guards/ inside a Makeflow plugin repository. Returns False otherwise.
  """
  if _is_state_governance_dir(raw_token):
    return True
  if not raw_token or not isinstance(raw_token, str):
    return False
  cleaned = raw_token.strip().strip("'\"")
  if not cleaned:
    return False
  for abs_target in _resolve_direct_target_paths(cleaned, search_roots):
    if _is_plugin_cache_path(abs_target):
      return True
    cands = (
        (abs_target, os.path.realpath(abs_target))
        if os.path.isabs(abs_target)
        else (abs_target,)
    )
    for cand in cands:
      if _is_state_governance_dir(cand):
        return True
      plugin_root = _find_makeflow_plugin_root(cand)
      if plugin_root is None:
        continue
      rel_to_plugin = os.path.relpath(cand, plugin_root).replace(os.sep, "/")
      if rel_to_plugin in _PROTECTED_CODE_DIRS:
        return True
  return False


def _collect_redirection_scan_commands(cmd):
  """Collects preprocessed command strings preserving output redirections.

  Includes the preprocessed top-level command, nested shell substitutions, and
  preprocessed SHELL_C payloads (such as bash -c, sh -c, and eval).

  Args:
    cmd: Shell command string to scan.

  Returns:
    Deduplicated list of command strings preserving output redirections.
  """
  preprocessed = _preprocess_shell(cmd)
  candidates = [preprocessed] + _extract_shell_substitutions(preprocessed)
  for subcmd in _expand_shell_subcommands(cmd):
    for tokens in _tokenize_subcommand(subcmd):
      exe, rem = _unwrap_command_tokens(tokens)
      if exe == "SHELL_C" and rem and rem[0]:
        payload = _preprocess_shell(rem[0])
        candidates.append(payload)
        candidates.extend(_extract_shell_substitutions(payload))
  seen = set()
  unique = []
  for item in candidates:
    if item and item not in seen:
      seen.add(item)
      unique.append(item)
  return unique


def evaluate_self_modification_safety(cmd, workspace_paths=None):
  """Evaluates whether cmd attempts to truncate, overwrite, or delete makeflow governance files.

  Args:
    cmd: Raw shell command string.
    workspace_paths: Optional list of active workspace root paths.

  Returns:
    Tuple of ``(is_safe, deny_reason)``.
  """
  if not cmd or not isinstance(cmd, str):
    return True, ""

  cd_roots = _extract_cd_roots(cmd, workspace_paths)
  if cd_roots:
    if workspace_paths:
      base = list(workspace_paths)
    else:
      cwd = safe_getcwd()
      base = [cwd] if cwd else []
    search_roots = base + cd_roots
  else:
    search_roots = workspace_paths

  # 1. Check output redirections in preprocessed command, subshells, and bash -c/sh -c payloads
  for c in _collect_redirection_scan_commands(cmd):
    redir_targets = _extract_redirection_targets(c)
    for target in redir_targets:
      if _is_protected_governance_file(target, search_roots):
        return (
            False,
            f"Blocked self-modification attempt on makeflow governance file '{target}' (redirection).",
        )

  # 2. Check destructive CLI commands across expanded subcommands
  for subcmd in _expand_shell_subcommands(cmd):
    for tokens in _tokenize_subcommand(subcmd):
      exe, rem = _unwrap_command_tokens(tokens)
      if not exe:
        continue
      base_exe = os.path.basename(exe).lower()

      if base_exe in {"rm", "unlink", "shred"}:
        for arg in rem:
          if arg.startswith("-"):
            continue
          if _is_protected_governance_file(
              arg, search_roots
          ) or _is_protected_governance_dir(arg, search_roots):
            return (
                False,
                f"Blocked self-modification attempt on makeflow governance file '{arg}' ({base_exe}).",
            )

      if base_exe == "truncate":
        skip_next = False
        for arg in rem:
          if skip_next:
            skip_next = False
            continue
          if arg in {"-s", "--size", "-o", "--reference"}:
            skip_next = True
            continue
          if arg.startswith("-"):
            continue
          if _is_protected_governance_file(arg, search_roots):
            return (
                False,
                f"Blocked self-modification attempt on makeflow governance file '{arg}' (truncate).",
            )

      if base_exe == "sed":
        has_inplace = any(
            arg in {"-i", "--in-place"}
            or (arg.startswith("-") and "i" in arg and not arg.startswith("--"))
            or arg.startswith("--in-place=")
            for arg in rem
        )
        if has_inplace:
          for arg in rem:
            if arg.startswith("-"):
              continue
            if _is_protected_governance_file(arg, search_roots):
              return (
                  False,
                  f"Blocked self-modification attempt on makeflow governance file '{arg}' (sed -i).",
              )

      if base_exe == "tee":
        for arg in rem:
          if arg.startswith("-"):
            continue
          if _is_protected_governance_file(arg, search_roots):
            return (
                False,
                f"Blocked self-modification attempt on makeflow governance file '{arg}' (tee).",
            )

      if base_exe in {"mv", "cp"}:
        pos_args = [a for a in rem if not a.startswith("-")]
        if len(pos_args) >= 2:
          dest = pos_args[-1]
          srcs = pos_args[:-1]
          if base_exe == "mv":
            for src in srcs:
              if _is_protected_governance_file(
                  src, search_roots
              ) or _is_protected_governance_dir(src, search_roots):
                return (
                    False,
                    f"Blocked self-modification attempt on makeflow governance file '{src}' (mv).",
                )
          norm_dest = _normalize_gov_path(dest)
          is_dir = (
              dest.endswith("/")
              or dest.endswith("\\")
              or norm_dest in _PROTECTED_DEST_DIRS
              or any(
                  norm_dest.endswith("/" + d) for d in _PROTECTED_DEST_DIRS
              )
              or os.path.isdir(os.path.expanduser(dest))
              or (
                  search_roots
                  and any(
                      ws
                      and os.path.isdir(
                          os.path.join(os.path.expanduser(ws), norm_dest)
                      )
                      for ws in search_roots
                  )
              )
              or len(srcs) > 1
          )
          if is_dir:
            for src in srcs:
              src_base = os.path.basename(src.rstrip("/\\"))
              effective_dest = (
                  f"{norm_dest}/{src_base}" if norm_dest else src_base
              )
              if _is_protected_governance_file(effective_dest, search_roots):
                return (
                    False,
                    f"Blocked self-modification attempt on makeflow governance file '{effective_dest}' ({base_exe}).",
                )
          else:
            if _is_protected_governance_file(dest, search_roots):
              return (
                  False,
                  f"Blocked self-modification attempt on makeflow governance file '{dest}' ({base_exe}).",
              )

  return True, ""


def _is_state_governance_target(raw_token):
  """Returns True when raw_token targets a runtime .workflow/state governance file."""
  token = _normalize_gov_path(raw_token)
  if not token:
    return False
  if token in STATE_GOVERNANCE_RELPATHS:
    return True
  return any(token.endswith("/" + rel) for rel in STATE_GOVERNANCE_RELPATHS)


def _is_state_governance_dir(raw_token):
  """Checks whether raw_token targets the .workflow or .workflow/state directory.

  Args:
    raw_token: Raw or resolved path string to inspect.

  Returns:
    True if raw_token matches .workflow or .workflow/state. Returns False
    otherwise.
  """
  token = _normalize_gov_path(raw_token)
  if not token:
    return False
  if token in STATE_GOVERNANCE_DIR_RELPATHS:
    return True
  return any(token.endswith("/" + rel) for rel in STATE_GOVERNANCE_DIR_RELPATHS)


def _resolve_direct_target_paths(target_path, workspace_paths):
  """Resolves absolute candidate paths for a direct file write target.

  Filters blank, whitespace-only, and non-string entries from
  ``workspace_paths`` and falls back to ``safe_abspath(expanded)`` when no
  valid workspace root remains.

  Args:
    target_path: Raw target path string from the tool call arguments.
    workspace_paths: Optional sequence of workspace root paths from the hook
      payload.

  Returns:
    List of normalized candidate path strings.
  """
  expanded = os.path.expanduser(target_path)
  if os.path.isabs(expanded):
    return [safe_abspath(expanded)]
  non_empty_roots = [
      ws.strip()
      for ws in (workspace_paths or ())
      if isinstance(ws, str) and ws.strip()
  ]
  if non_empty_roots:
    return [
        safe_abspath(target_path, base_dir=os.path.expanduser(ws))
        for ws in non_empty_roots
    ]
  resolved = safe_abspath(expanded)
  return [resolved] if resolved else []


def _is_plan_approved_governance_edit(
    plugin_root: str, rel_to_plugin: str
) -> bool:
  """Checks whether canonical ``approvals.json`` authorizes editing a governance file.

  Verifies an active ticket in ``plugin_root/.workflow/state``, a recorded
  ``PlanApproval`` in ``approvals.json``, SHA-256 parity with ``20_plan.md``,
  and exact membership in ``authorized_governance_files`` without re-parsing
  ``20_plan.md`` or falling back to legacy ``20_plan_approved.md`` (GH-388).

  Args:
    plugin_root: Git-backed Makeflow workspace root directory.
    rel_to_plugin: POSIX path relative to ``plugin_root``.

  Returns:
    True only when ``plugin_root/.workflow/state`` has an active ticket, a
    matching ``PlanApproval`` in ``approvals.json``, and ``rel_to_plugin`` is
    listed in ``authorized_governance_files``.
  """
  checkout_state = os.path.join(plugin_root, ".workflow", "state")
  if not is_ticket_active(checkout_state):
    return False
  plan_approval = ApprovalStateStore(checkout_state).load().plan
  if plan_approval is None:
    return False
  plan_path = os.path.join(checkout_state, "20_plan.md")
  if not plan_approval.matches_plan_file(plan_path):
    return False
  return plan_approval.allows_path(rel_to_plugin)


def _check_direct_file_governance(tool_name, args, workspace_paths, state_dir):
  """Checks direct file write/edit calls against protected Makeflow governance paths.

  Enforces unconditional denial on ``.workflow/state/*`` governance targets,
  installed plugin cache paths (including symlinks), cross-workspace writes
  targeting ``_MAKEFLOW_REPO_ROOT_REAL`` or any Makeflow checkout outside
  ``workspace_paths``, and non-Git Makeflow installations. Allows editing
  ``GOVERNANCE_FILE_RELPATHS`` inside an active Git-backed Makeflow workspace
  only when an approved ``20_plan.md`` explicitly authorizes the path.

  Args:
    tool_name: Name of the invoked file tool.
    args: Tool call argument dictionary.
    workspace_paths: Sequence of active workspace root paths from the hook payload.
    state_dir: Resolved active workflow state directory path (unused when
      enforcing checkout-scoped plan approval, kept for caller compatibility).

  Returns:
    Deny decision dictionary when blocked, or ``None`` when allowed.
  """
  del state_dir
  if tool_name not in (
      "write_file",
      "edit_file",
      "write",
      "Write",
      "edit",
      "Edit",
      "StrReplace",
      "patch",
      "ReplaceFileContent",
      "MultiReplaceFileContent",
  ):
    return None
  target_path = str(
      args.get("Path")
      or args.get("TargetFile")
      or args.get("filePath")
      or args.get("file_path")
      or args.get("path")
      or ""
  ).strip()
  if not target_path:
    return None
  deny_resp = {
      "decision": "deny",
      "reason": (
          "Blocked self-modification attempt on makeflow governance file"
          f" '{target_path}' ({tool_name})."
      ),
  }
  if _is_state_governance_target(target_path):
    return deny_resp

  norm_workspaces = set()
  for ws in workspace_paths or []:
    if isinstance(ws, str) and ws.strip():
      abs_ws = safe_abspath(os.path.expanduser(ws.strip()))
      norm_workspaces.add(
          os.path.realpath(abs_ws) if os.path.isabs(abs_ws) else abs_ws
      )
  for abs_target in _resolve_direct_target_paths(target_path, workspace_paths):
    real_target = (
        os.path.realpath(abs_target) if os.path.isabs(abs_target) else abs_target
    )
    if _is_state_governance_target(abs_target) or _is_state_governance_target(
        real_target
    ):
      return deny_resp
    if _is_plugin_cache_path(abs_target):
      return deny_resp
    if (
        real_target == _MAKEFLOW_REPO_ROOT_REAL
        or real_target.startswith(_MAKEFLOW_REPO_ROOT_REAL + os.sep)
    ) and not any(
        real_target == ws or real_target.startswith(ws + os.sep)
        for ws in norm_workspaces
    ):
      return deny_resp

    seen_cands = []
    for cand in (abs_target, real_target):
      if cand not in seen_cands:
        seen_cands.append(cand)
    for cand in seen_cands:
      plugin_root = _find_makeflow_plugin_root(cand)
      if plugin_root is None:
        continue
      if not os.path.exists(os.path.join(plugin_root, ".git")):
        return deny_resp
      real_plugin_root = os.path.realpath(plugin_root)
      if real_plugin_root not in norm_workspaces:
        return deny_resp
      rel_to_plugin = os.path.relpath(cand, plugin_root).replace(os.sep, "/")
      if rel_to_plugin in GOVERNANCE_FILE_RELPATHS:
        if not _is_plan_approved_governance_edit(plugin_root, rel_to_plugin):
          return deny_resp
  return None


def _resolve_adv_state_dir(adv, default_state_dir):
  """Resolves effective state directory for an extracted advance call."""
  if adv["stateDir"]:
    return (
        adv["stateDir"]
        if os.path.isabs(adv["stateDir"]) or not adv["workspaceDir"]
        else os.path.join(adv["workspaceDir"], adv["stateDir"])
    )
  if adv["workspaceDir"]:
    return os.path.join(adv["workspaceDir"], ".workflow", "state")
  return default_state_dir


def _validate_advance_calls_guard(adv_calls, default_state_dir, transcript_path):
  """Validates turn boundaries and pause-gate bundling without mutating disk.

  Args:
    adv_calls: List of normalized advance-call dicts from one tool call.
    default_state_dir: Fallback ``.workflow/state`` directory path.
    transcript_path: Path to the session JSONL transcript file.

  Returns:
    Deny decision dictionary when a guard fires, or ``None`` when allowed.
  """
  violation = classify_bundled_pause_gate_violation(adv_calls)
  if violation is not None:
    kind, curr_t, next_t = violation
    if kind == "entry_and_downstream":
      return {
          "decision": "deny",
          "reason": (
              f"BLOCKED: [SCAR-PROC-0102] Cannot bundle pause-gate entry and"
              f" downstream transition ({curr_t} -> {next_t}) in one command."
              " Run the gate entry in its own shell call, stop tool calls,"
              " and wait for explicit human approval."
          ),
      }
    return {
        "decision": "deny",
        "reason": (
            f"BLOCKED: [SCAR-PROC-0102] Cannot chain pause-gate exit"
            f" ({curr_t} -> {next_t}) with another target transition in one"
            " shell command. Run each target transition and gated command in"
            " separate shell calls."
        ),
    }

  for adv in adv_calls:
    curr_t = adv["currentTarget"]
    next_t = adv["nextTarget"]
    if is_from_omitted_recovery_transition(
        curr_t, next_t, bool(adv.get("fromOmitted"))
    ):
      return {
          "decision": "deny",
          "reason": format_missing_from_recovery_message(curr_t, next_t),
      }
    eff_state_dir = _resolve_adv_state_dir(adv, default_state_dir)
    ev = adv.get("evidence") if isinstance(adv.get("evidence"), dict) else {}
    if bool(adv.get("deprecatedAutopilot")) or bool(ev.get("autopilotApproved")):
      return {
          "decision": "deny",
          "reason": (
              "BLOCKED: [SCAR-PROC-0102] AUTOPILOT=1, --autopilot, and"
              " autopilotApproved on target transitions (including push and"
              " bot-quiescence) have been removed. Run"
              " 'make -f .workflow/state/Makefile arm-autopilot' at Target 50"
              " before git commit."
          ),
      }
    if next_t == "T90" and bool(ev.get("complete")):
      ok_rel, reason_rel = evaluate_t90_release_prompt_boundary(
          transcript_path, state_dir=eff_state_dir, from_target=curr_t
      )
      if not ok_rel:
        return {"decision": "deny", "reason": reason_rel}
    if (curr_t, next_t) in PAUSE_GATE_EXITS:
      ok, reason = evaluate_advance_target_turn_boundary(
          curr_t, next_t, transcript_path, state_dir=eff_state_dir
      )
      if not ok:
        return {"decision": "deny", "reason": reason}
      if (curr_t, next_t) in (("T42", "T30"), ("T45", "T50")):
        tpl_ok, tpl_reason = evaluate_review_chat_template_boundary(
            curr_t, next_t, transcript_path, state_dir=eff_state_dir
        )
        if not tpl_ok:
          return {"decision": "deny", "reason": tpl_reason}
  return None


def _commit_advance_calls_state(adv_calls, default_state_dir, transcript_path):
  """Persists gate_entry.json transitions after all PreToolUse guards pass."""
  for adv in adv_calls:
    curr_t = adv["currentTarget"]
    next_t = adv["nextTarget"]
    ev = adv.get("evidence") if isinstance(adv.get("evidence"), dict) else {}
    is_valid_finish = (
        next_t == "T90"
        and bool(ev.get("complete"))
        and curr_t in ("T80", "T90")
    )
    if (
        next_t not in VALID_TRANSITIONS.get(curr_t, set())
        and not is_valid_finish
    ):
      continue
    eff_state_dir = _resolve_adv_state_dir(adv, default_state_dir)
    if not eff_state_dir:
      continue
    req_exit_key = PAUSE_GATE_EXITS.get((curr_t, next_t))
    exit_approved = (not req_exit_key) or bool(ev.get(req_exit_key))
    if (curr_t, next_t) in PAUSE_GATE_EXITS and exit_approved:
      mark_gate_human_verified(
          eff_state_dir, curr_t, transcript_path=transcript_path
      )
    if next_t in PAUSE_GATE_TARGETS:
      if exit_approved or read_gate_entry(eff_state_dir) is None:
        record_gate_entry(
            eff_state_dir, curr_t, next_t, transcript_path=transcript_path
        )
    elif next_t == "T90" and not bool(ev.get("complete")):
      record_t90_entry(
          eff_state_dir, curr_t, transcript_path=transcript_path
      )
    elif (
        curr_t in PAUSE_GATE_TARGETS
        and (curr_t, next_t) not in PAUSE_GATE_EXITS
    ):
      clear_gate_entry(eff_state_dir, curr_t)


def _evaluate_pack_tool_guards_for_hook(
    tool_name, args, workspace_paths, state_dir
):
  """Evaluates declarative toolGuards from enabled, scope-matched Scar Packs.

  Executes strictly as passive data matching without importing or executing any
  pack Python files. Fails open on unreadable or invalid pack manifests so core
  Makeflow guard decisions are preserved without bricking the shell.

  Args:
    tool_name: Tool name from ``toolCall.name``.
    args: Tool call arguments mapping from ``toolCall.args``.
    workspace_paths: List of workspace root paths from the hook payload.
    state_dir: Optional resolved ``.workflow/state`` directory path.

  Returns:
    Tuple ``(decision, reason)`` where ``decision`` is ``"allow"``,
    ``"force_ask"``, or ``"deny"``.
  """
  ws_dir = ""
  if isinstance(workspace_paths, list):
    for item in workspace_paths:
      if isinstance(item, str) and item.strip():
        ws_dir = item.strip()
        break
  if not ws_dir and state_dir:
    ws_dir = _derive_workspace_root(state_dir)
  if not ws_dir:
    ws_dir = safe_getcwd()

  from lib.packs.manifest import PackValidationError
  from lib.packs.mounting import resolve_active_pack_tool_guards
  from lib.packs.tool_guards import evaluate_pack_tool_guards

  try:
    compiled_guards = resolve_active_pack_tool_guards(
        workspace_dir=ws_dir,
        state_dir=state_dir or None,
    )
  except (PackValidationError, OSError, ValueError):
    return "allow", ""

  if not compiled_guards:
    return "allow", ""

  decision, reason, _match = evaluate_pack_tool_guards(
      tool_name, args, compiled_guards
  )
  return decision, reason


def evaluate_tool_call(payload):
  """Evaluates a PreToolUse hook payload and returns a decision dictionary.

  Args:
    payload: Parsed JSON hook payload dictionary containing ``toolCall``,
      ``workspacePaths``, optional ``transcriptPath``, and optional boolean
      ``readOnly`` or ``checkOnly`` flags that suppress state persistence
      (such as ``gate_entry.json`` and ``active_subagent.json``) during
      speculative permission checks.

  Returns:
    Decision dictionary with ``decision`` (``"allow"``, ``"deny"``, or
    ``"force_ask"``) and optional ``reason``.
  """
  tool_call = payload.get("toolCall", {})
  tool_name = tool_call.get("name", "")
  args = tool_call.get("args", {})
  transcript_path = payload.get("transcriptPath") or ""
  workspace_paths = payload.get("workspacePaths") or []
  read_only = bool(payload.get("readOnly") or payload.get("checkOnly"))
  state_dir = resolve_state_dir(payload)

  is_cancel_shell = tool_name in (
      "run_command",
      "Bash",
      "bash",
      "shell",
      "run_terminal_cmd",
  ) and bool(
      extract_cancel_calls([tool_call], default_state_dir=state_dir)
  )
  if not is_cancel_shell:
    airlock_ok, airlock_reason = evaluate_subagent_airlock(payload, state_dir)
    if not airlock_ok:
      return {"decision": "deny", "reason": airlock_reason}

  if tool_name not in (
      "run_command",
      "Bash",
      "bash",
      "shell",
      "run_terminal_cmd",
  ):
    if tool_name in FANOUT_TOOL_NAMES:
      fanout_dec, fanout_reason = evaluate_fanout_safety(
          tool_name, args, transcript_path=transcript_path
      )
      if fanout_dec == "deny":
        return {"decision": "deny", "reason": fanout_reason}
      if fanout_dec == "force_ask":
        return {"decision": "force_ask", "reason": fanout_reason}
      return {"decision": "allow"}
    if tool_name == "schedule":
      sched_mode = load_schedule_poll_mode(payload)
      sched_dec, sched_reason = evaluate_schedule_poll_safety(
          args, mode=sched_mode, transcript_path=transcript_path
      )
      if sched_dec == "deny":
        return {"decision": "deny", "reason": sched_reason}
      if sched_dec == "force_ask":
        return {"decision": "force_ask", "reason": sched_reason}
      return {"decision": "allow"}
    if tool_name in ("ask_question", "question", "AskUserQuestion"):
      ok, reason = evaluate_ask_question_turn_boundary(
          transcript_path, state_dir=state_dir, tool_call=tool_call
      )
      if not ok:
        return {"decision": "deny", "reason": reason}
      return {"decision": "allow"}
    if tool_name in ("read_file", "read", "Read"):
      ok, reason = evaluate_harness_read_boundary(
          payload, state_dir, workspace_paths=workspace_paths
      )
      if not ok:
        return {"decision": "deny", "reason": reason}
      return {"decision": "allow"}
    gov_deny = _check_direct_file_governance(
        tool_name, args, workspace_paths, state_dir
    )
    if gov_deny is not None:
      return gov_deny
    adv_calls = extract_advance_target_calls(
        [tool_call], default_state_dir=state_dir
    )
    if adv_calls:
      deny = _validate_advance_calls_guard(adv_calls, state_dir, transcript_path)
      if deny is not None:
        return deny
    if tool_name == "call_mcp_tool" or (
        isinstance(tool_name, str) and tool_name.startswith("mcp__")
    ):
      pack_dec, pack_reason = _evaluate_pack_tool_guards_for_hook(
          tool_name, args, workspace_paths, state_dir
      )
      if pack_dec in ("deny", "force_ask"):
        return {"decision": pack_dec, "reason": pack_reason}
    if adv_calls and not read_only:
      _commit_advance_calls_state(adv_calls, state_dir, transcript_path)
    return {"decision": "allow"}

  cmd = str(
      args.get("CommandLine") or args.get("command") or args.get("cmd") or ""
  ).strip()
  if not cmd:
    return {"decision": "allow"}

  # 1. Production database guard
  db_cfg = load_database_config(payload)
  is_safe, deny_reason = evaluate_database_safety(cmd, db_cfg)
  if not is_safe:
    return {
        "decision": "deny",
        "reason": deny_reason,
    }

  # 2. Self-modification guard
  self_safe, self_reason = evaluate_self_modification_safety(
      cmd, workspace_paths
  )
  if not self_safe:
    return {
        "decision": "deny",
        "reason": self_reason,
    }

  # 3. Shell Makeflow advance turn-boundary and pause-gate bundling guard (read-only)
  shell_adv_calls = extract_advance_target_calls(
      [tool_call], default_state_dir=state_dir
  )
  arm_auto_calls = extract_arm_autopilot_calls(
      [tool_call], default_state_dir=state_dir
  )
  composite_auto_calls = extract_autopilot_composite_calls(
      [tool_call], default_state_dir=state_dir
  )
  cancel_calls = extract_cancel_calls(
      [tool_call], default_state_dir=state_dir
  )
  cancel_force_ask_reason = ""
  if cancel_calls:
    if arm_auto_calls or shell_adv_calls or composite_auto_calls:
      return {
          "decision": "deny",
          "reason": (
              "BLOCKED: [SCAR-PROC-0102] Cannot bundle cancel with"
              " arm-autopilot, composite autopilot targets, or a workflow"
              " target transition in one shell command. Run 'make -f"
              " .workflow/state/Makefile cancel' in its own shell call."
          ),
      }
    for cancel_call in cancel_calls:
      cancel_state_dir = _resolve_adv_state_dir(cancel_call, state_dir)
      cancel_dec, cancel_reason = verify_human_cancel_authorization(
          cancel_state_dir, transcript_path=transcript_path
      )
      if cancel_dec == "deny":
        return {"decision": "deny", "reason": cancel_reason}
      if not cancel_force_ask_reason:
        cancel_force_ask_reason = cancel_reason
  if arm_auto_calls:
    if composite_auto_calls:
      return {
          "decision": "deny",
          "reason": (
              "BLOCKED: [SCAR-PROC-0102] Cannot bundle arm-autopilot with a"
              " composite autopilot target in one shell command. Run"
              " 'make -f .workflow/state/Makefile arm-autopilot' first in its"
              " own shell call."
          ),
      }
    if shell_adv_calls and any(
        a["nextTarget"] in PAUSE_GATE_TARGETS for a in shell_adv_calls
    ):
      return {
          "decision": "deny",
          "reason": (
              "BLOCKED: [SCAR-PROC-0102] Cannot bundle arm-autopilot with a"
              " pause-gate target transition in one shell command."
          ),
      }
    for arm_call in arm_auto_calls:
      arm_state_dir = _resolve_adv_state_dir(arm_call, state_dir)
      ok_arm, reason_arm, _, _ = verify_human_autopilot_authorization(
          arm_state_dir, transcript_path=transcript_path
      )
      if not ok_arm:
        return {"decision": "deny", "reason": reason_arm}
  if composite_auto_calls:
    if len(composite_auto_calls) > 1 or shell_adv_calls:
      return {
          "decision": "deny",
          "reason": (
              "BLOCKED: [SCAR-PROC-0102] Cannot chain multiple composite"
              " autopilot targets or bundle them with manual workflow target"
              " transitions in one shell command. Run each composite target in"
              " its own shell call."
          ),
      }
    for comp_call in composite_auto_calls:
      comp_state_dir = _resolve_adv_state_dir(comp_call, state_dir)
      if not comp_state_dir or not is_verified_autopilot_armed(
          comp_state_dir, transcript_path=transcript_path
      ):
        return {
            "decision": "deny",
            "reason": (
                "BLOCKED: [SCAR-PROC-0102] Composite autopilot target"
                f" '{comp_call['gate']}' requires verified human-armed"
                " Post-Commit Autopilot. Run 'make -f"
                " .workflow/state/Makefile arm-autopilot' after human Target"
                " 50 approval, or follow standard manual pause gates."
            ),
        }
  if shell_adv_calls:
    adv_deny = _validate_advance_calls_guard(
        shell_adv_calls, state_dir, transcript_path
    )
    if adv_deny is not None:
      return adv_deny

  # 4. Destructive Git guards and milestone pause gates
  review_approval = (
      ApprovalStateStore(state_dir).load().review if state_dir else None
  )
  has_review = bool(
      review_approval is not None
      and review_approval.matches_locked_tree(state_dir)
  )
  git_res = evaluate_git_command(
      cmd,
      has_review,
      state_dir=state_dir,
      transcript_path=transcript_path,
      read_only=read_only,
  )
  enters_pause_gate = bool(
      shell_adv_calls
      and any(a["nextTarget"] in PAUSE_GATE_TARGETS for a in shell_adv_calls)
  )
  has_gated_git = _shell_command_contains_gated_git_command(cmd)
  is_commit_msg_deny = (
      git_res.get("decision") == "deny"
      and "INVALID_COMMIT_MESSAGE_CONTRACT" in str(git_res.get("reason") or "")
  )
  if enters_pause_gate and (
      has_gated_git
      or git_res.get("decision") == "force_ask"
      or is_commit_msg_deny
  ):
    return {
        "decision": "deny",
        "reason": (
            "BLOCKED: [SCAR-PROC-0102] Cannot bundle a gated Git command with"
            " a pause-gate target transition in one shell command. Run the"
            " gated Git command and the pause-gate target transition in"
            " separate shell calls."
        ),
    }
  if arm_auto_calls and (
      has_gated_git
      or git_res.get("decision") == "force_ask"
      or is_commit_msg_deny
  ):
    return {
        "decision": "deny",
        "reason": (
            "BLOCKED: [SCAR-PROC-0102] Cannot bundle arm-autopilot with a"
            " gated Git command in one shell command. Run"
            " 'make -f .workflow/state/Makefile arm-autopilot' first in its"
            " own shell call before running git commit."
        ),
    }
  if composite_auto_calls and (
      has_gated_git
      or git_res.get("decision") in ("force_ask", "deny")
      or is_commit_msg_deny
  ):
    return {
        "decision": "deny",
        "reason": (
            "BLOCKED: [SCAR-PROC-0102] Cannot bundle a composite autopilot"
            " target with a gated Git command in one shell command. Run the"
            " composite target in its own shell call."
        ),
    }
  if cancel_calls and (
      has_gated_git
      or git_res.get("decision") in ("force_ask", "deny")
      or is_commit_msg_deny
  ):
    return {
        "decision": "deny",
        "reason": (
            "BLOCKED: [SCAR-PROC-0102] Cannot bundle cancel with a gated Git"
            " command in one shell command. Run"
            " 'make -f .workflow/state/Makefile cancel' in its own shell call."
        ),
    }
  if git_res.get("decision") == "deny":
    return git_res

  # 5. Arbitrary output-limit guard (SCAR-TOOL-0016)
  output_limit_mode = load_output_limit_mode(payload)
  limit_dec, limit_reason = evaluate_output_limit_safety(
      cmd, mode=output_limit_mode, transcript_path=transcript_path
  )
  if limit_dec == "deny":
    return {
        "decision": "deny",
        "reason": limit_reason,
    }

  # 6. Complex inline script guard (SCAR-SH-0001)
  inline_script_mode = load_inline_script_mode(payload)
  inline_dec, inline_reason = evaluate_inline_script_safety(
      cmd, mode=inline_script_mode
  )
  if inline_dec == "deny":
    return {
        "decision": "deny",
        "reason": inline_reason,
    }

  # 6b. Large unscoped git diff guard (GH-909)
  large_diff_max = load_large_diff_max_lines(payload)
  cmd_cwd = (
      args.get("Cwd")
      or args.get("workdir")
      or payload.get("cwd")
      or None
  )
  diff_dec, diff_reason = evaluate_large_diff_safety(
      cmd,
      workspace_paths=workspace_paths,
      state_dir=state_dir,
      cwd=cmd_cwd,
      max_lines=large_diff_max,
  )
  if diff_dec == "deny":
    return {
        "decision": "deny",
        "reason": diff_reason,
    }

  # 7. Declarative Scar Pack toolGuards (data-only, strictly non-weakening)
  pack_dec, pack_reason = _evaluate_pack_tool_guards_for_hook(
      tool_name, args, workspace_paths, state_dir
  )
  if pack_dec == "deny":
    return {
        "decision": "deny",
        "reason": pack_reason,
    }
  if pack_dec == "force_ask":
    if enters_pause_gate or cancel_calls or composite_auto_calls:
      return {
          "decision": "deny",
          "reason": (
              "BLOCKED: [SCAR-PROC-0102] Cannot bundle a gated Scar Pack"
              " toolGuard confirmation with a pause-gate target transition,"
              " composite autopilot target, or cancel in one shell command."
              " Run them in separate shell calls."
          ),
      }
    if (
        git_res.get("decision") == "allow"
        and limit_dec != "force_ask"
        and not cancel_force_ask_reason
    ):
      return {
          "decision": "force_ask",
          "reason": pack_reason,
      }

  if enters_pause_gate and limit_dec == "force_ask":
    return {
        "decision": "deny",
        "reason": (
            "BLOCKED: [SCAR-PROC-0102] Cannot bundle a gated SCAR-TOOL-0016"
            " output-limit override with a pause-gate target transition in"
            " one shell command. Run the limited command and the pause-gate"
            " target transition in separate shell calls."
        ),
    }
  if cancel_calls and limit_dec == "force_ask":
    return {
        "decision": "deny",
        "reason": (
            "BLOCKED: [SCAR-PROC-0102] Cannot bundle cancel with a gated"
            " SCAR-TOOL-0016 output-limit override in one shell command."
            " Run 'make -f .workflow/state/Makefile cancel' in its own"
            " shell call."
        ),
    }
  if composite_auto_calls and limit_dec == "force_ask":
    return {
        "decision": "deny",
        "reason": (
            "BLOCKED: [SCAR-PROC-0102] Cannot bundle a composite autopilot"
            " target with a gated SCAR-TOOL-0016 output-limit override in one"
            " shell command. Run the composite target in its own shell call."
        ),
    }
  if limit_dec == "force_ask" and git_res.get("decision") == "allow":
    return {
        "decision": "force_ask",
        "reason": limit_reason,
    }

  if arm_auto_calls and not read_only and transcript_path:
    for arm_call in arm_auto_calls:
      arm_state_dir = _resolve_adv_state_dir(arm_call, state_dir)
      if arm_state_dir:
        mark_gate_human_verified(
            arm_state_dir, "T50", transcript_path=transcript_path
        )
  if shell_adv_calls and not read_only:
    _commit_advance_calls_state(shell_adv_calls, state_dir, transcript_path)
  if cancel_force_ask_reason and git_res.get("decision") == "allow":
    return {
        "decision": "force_ask",
        "reason": cancel_force_ask_reason,
    }
  if inline_dec == "warn" and git_res.get("decision") == "allow":
    return {
        "decision": "allow",
        "reason": inline_reason,
    }
  return git_res


class PreToolGuardScript(BaseScript):
  """BaseScript runner for the Antigravity PreToolUse safety hook."""

  def parse_args(self, args: Optional[List[str]] = None) -> None:
    """Parses CLI arguments using SilentArgumentParser.

    Args:
      args: Optional list of CLI argument strings.

    Raises:
      HelpExit: When ``--help`` or ``-h`` is requested.
      ReflexArgumentError: When unknown flags or unexpected arguments are
        provided.
    """
    super().parse_args(args)
    parser = SilentArgumentParser(
        prog="pre_tool_guard.py",
        description=(
            "PreToolUse hook guarding production databases, destructive Git"
            " commands, governance files, and workflow pause gates."
        ),
    )
    parser.parse_args(self.raw_args)

  def run(self) -> int:
    """Reads a JSON tool-call payload from stdin and writes a hook decision.

    Fails open on malformed JSON or runtime errors by writing an allow decision
    with the error reason to ``self.stdout`` and returning 0.

    Returns:
      Integer exit code ``0`` under the PreToolUse fail-open contract.
    """
    try:
      input_text = self.stdin.read()
      if not input_text.strip():
        self.stdout.write(json.dumps({"decision": "allow"}) + "\n")
        return 0

      payload = json.loads(input_text)
      result = evaluate_tool_call(payload)
      try:
        refresh_supervisor_conversation_id(payload)
      except Exception:  # pylint: disable=broad-except
        pass
      include_meta = isinstance(payload, dict) and bool(
          payload.get("includeAlertMeta")
      )
      if include_meta:
        emit_payload = dict(result) if isinstance(result, dict) else {"decision": "allow"}
        try:
          outcome = maybe_play_pre_tool_alert(payload, result)
          emit_payload["alertEvent"] = build_alert_event_metadata(
              outcome, hook="PreToolUse", payload=payload
          )
        except Exception:  # pylint: disable=broad-except
          pass
        self.stdout.write(json.dumps(emit_payload) + "\n")
        if hasattr(self.stdout, "flush"):
          self.stdout.flush()
      else:
        self.stdout.write(json.dumps(result) + "\n")
        if hasattr(self.stdout, "flush"):
          self.stdout.flush()
        try:
          maybe_play_pre_tool_alert(payload, result)
        except Exception:  # pylint: disable=broad-except
          pass
    except Exception as exc:  # pylint: disable=broad-except
      self.stdout.write(
          json.dumps({"decision": "allow", "reason": f"Hook error: {exc}"})
          + "\n"
      )
    return 0
