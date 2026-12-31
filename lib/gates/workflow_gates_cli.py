"""CLI parser builder and GNU Make environment hydration for workflow_gates (GH-274).

Constructs the 20-subcommand ``SilentArgumentParser`` for ``WorkflowGatesScript``
and hydrates unset gate options from exported GNU Make and parking environment
variables.
"""

import argparse
import os
import shlex
from typing import Any, List, Mapping, Optional, Tuple

from lib.base_script import ReflexArgumentError, SilentArgumentParser
from lib.gates.autopilot_gates import (
    ArmAutopilotRequest,
    AutopilotCommitPushRequest,
    AutopilotFinalizeRequest,
    AutopilotLandRequest,
    DisarmAutopilotRequest,
)
from lib.gates.cancel_gates import CancelTicketRequest
from lib.gates.parking_gates import ParkSessionRequest, ResumeParkedRequest
from lib.gates.plugin_gates import DEFAULT_AGENTS_MAX_BYTES, DEFAULT_SKILL_MAX_BYTES
from lib.gates.sync_gates import CompleteSyncRequest, PrepareSyncRequest
from lib.git_ancestry import (
    DEFAULT_MAX_PATCH_BYTES,
    DEFAULT_TIMEOUT_SECONDS,
    GitAncestryRequest,
    VALID_ANCESTRY_MODES,
)


def _env_truthy(
    name: str, environ: Optional[Mapping[str, str]] = None
) -> bool:
  """Returns True when environment variable name has a non-falsey value."""
  env = os.environ if environ is None else environ
  return env.get(name, "").strip().lower() not in (
      "",
      "0",
      "false",
      "no",
  )


def _register_promote_review_subparser(subparsers: Any) -> None:
  """Registers the promote-review subparser for Target 40 review promotion."""
  p_prom = subparsers.add_parser(
      "promote-review",
      help="Validate 40_critic_review_round<N>.md and promote it to 40_critic_review.md.",
      description="Validate Six-Pillar headings and binary verdict syntax, then copy the round card via safe_copy_file.",
      epilog="Example:\n  python3 scripts/workflow_gates.py --repo-root . promote-review --round 1",
      formatter_class=argparse.RawDescriptionHelpFormatter,
  )
  p_prom.add_argument(
      "--round",
      dest="review_round",
      default="",
      help="Positive integer critic review round number (for example 1).",
  )
  p_prom.add_argument(
      "--json",
      action="store_true",
      dest="sub_json",
      help="Emit output or Vector 4 Reflex errors as JSON.",
  )


def _register_parking_subparsers(subparsers: Any) -> None:
  """Registers park-session and resume-parked subparsers for Target 70."""
  p_park = subparsers.add_parser(
      "park-session",
      help="Persist structured PARKED state at Target 70 and emit a Parking Receipt.",
      description="Save 70_parking_state.json, persist canonical 70_bot_triage.json (rendering 70_bot_triage.md), update 99_next_action.md, and print a Parking Receipt.",
      epilog="Example:\n  python3 scripts/workflow_gates.py --repo-root . park-session --pr 47 --reason 'Awaiting peer review'",
      formatter_class=argparse.RawDescriptionHelpFormatter,
  )
  p_park.add_argument(
      "--pr", dest="park_pr", type=int, default=0, help="Pull request number."
  )
  p_park.add_argument(
      "--pr-url", dest="park_pr_url", default="", help="Pull request URL."
  )
  p_park.add_argument(
      "--branch", dest="park_branch", default="", help="PR head branch name."
  )
  p_park.add_argument(
      "--reason",
      dest="park_reason",
      default="",
      help="Concise reason for parking.",
  )
  p_park.add_argument(
      "--ci-status", dest="park_ci_status", default="", help="Latest CI status."
  )
  p_park.add_argument(
      "--review-decision",
      dest="park_review_decision",
      default="",
      help="Latest GitHub reviewDecision.",
  )
  p_park.add_argument(
      "--approvals",
      dest="park_approvals",
      type=int,
      default=None,
      help="Valid approval count.",
  )
  p_park.add_argument(
      "--required-approvals",
      dest="park_required_approvals",
      type=int,
      default=None,
      help="Effective required approval count.",
  )
  p_park.add_argument(
      "--require-codeowners",
      action="store_true",
      dest="park_require_codeowners",
      help="Indicate CODEOWNERS reviews are required.",
  )
  p_park.add_argument(
      "--pending-reviewers",
      dest="park_pending_reviewers",
      default="",
      help="Comma-separated pending reviewers.",
  )
  p_park.add_argument(
      "--changes-requested-by",
      dest="park_changes_requested_by",
      default="",
      help="Comma-separated reviewers requesting changes.",
  )
  p_park.add_argument(
      "--unresolved-threads",
      dest="park_unresolved_threads",
      type=int,
      default=None,
      help="Count of unresolved review threads.",
  )
  p_park.add_argument(
      "--cron",
      dest="park_cron",
      default="",
      help="Optional background polling cron expression.",
  )
  p_park.add_argument(
      "--from-env",
      action="store_true",
      dest="park_from_env",
      help="Hydrate PR, branch, reason, and cron from MF_PARK_* environment variables.",
  )
  p_park.add_argument(
      "--json",
      action="store_true",
      dest="sub_json",
      help="Emit output or errors as JSON.",
  )

  p_resume = subparsers.add_parser(
      "resume-parked",
      help="Re-check a parked PR once and advance to T75, return to T30, or stay parked.",
      description="Query PR status once without sleeping and reconcile 70_parking_state.json and Target 70/75 state.",
      epilog="Example:\n  python3 scripts/workflow_gates.py --repo-root . resume-parked",
      formatter_class=argparse.RawDescriptionHelpFormatter,
  )
  p_resume.add_argument(
      "--pr",
      dest="park_pr",
      type=int,
      default=0,
      help="Optional PR number override.",
  )
  p_resume.add_argument(
      "--branch",
      dest="park_branch",
      default="",
      help="Optional expected PR head branch override.",
  )
  p_resume.add_argument(
      "--from-env",
      action="store_true",
      dest="park_from_env",
      help="Hydrate PR and branch from MF_PARK_* environment variables.",
  )
  p_resume.add_argument(
      "--json",
      action="store_true",
      dest="sub_json",
      help="Emit output or errors as JSON.",
  )


def _register_repo_tree_subparser(subparsers: Any) -> None:
  """Registers the repo-tree subparser for Target 15 Git file tree exploration."""
  p_tree_idx = subparsers.add_parser(
      "repo-tree",
      help="List repository Git file tree index or top-level counts on demand.",
      description="Collect tracked and non-ignored untracked Git paths for Target 15 archaeology exploration.",
      epilog="Example:\n  python3 scripts/workflow_gates.py --repo-root . repo-tree --count-only",
      formatter_class=argparse.RawDescriptionHelpFormatter,
  )
  p_tree_idx.add_argument(
      "--prefix",
      dest="tree_prefix",
      default="",
      help="Optional repository-relative path prefix filter.",
  )
  p_tree_idx.add_argument(
      "--approved-limit",
      dest="tree_approved_limit",
      type=int,
      default=None,
      help="Explicit user-approved maximum number of file paths to display.",
  )
  p_tree_idx.add_argument(
      "--count-only",
      action="store_true",
      dest="tree_count_only",
      help="Print file counts and top-level directory breakdown without listing file paths.",
  )
  p_tree_idx.add_argument(
      "--json",
      action="store_true",
      dest="sub_json",
      help="Emit output or Vector 4 Reflex errors as JSON.",
  )
  p_tree_idx.add_argument(
      "--make-env",
      action="store_true",
      dest="sub_make_env",
      help="Hydrate PATH_PREFIX, TREE_LIMIT, and COUNT_ONLY from environment.",
  )


def _register_git_ancestry_subparser(subparsers: Any) -> None:
  """Registers the git-ancestry subparser for Target 15 temporal archaeology."""
  p_anc = subparsers.add_parser(
      "git-ancestry",
      help="Inspect bounded read-only Git commit and patch ancestry for Target 15 archaeology.",
      description="Collect bounded Git commit summaries or unified patches on repository-relative paths.",
      epilog="Example:\n  python3 scripts/workflow_gates.py --repo-root . git-ancestry --path lib/repo_tree.py",
      formatter_class=argparse.RawDescriptionHelpFormatter,
  )
  p_anc.add_argument(
      "--path",
      action="append",
      dest="ancestry_paths",
      default=None,
      help="Repository-relative file or directory path to inspect (repeatable).",
  )
  p_anc.add_argument(
      "--mode",
      dest="ancestry_mode",
      choices=VALID_ANCESTRY_MODES,
      default="",
      help="Ancestry output mode: 'oneline' (default) or 'patch'.",
  )
  p_anc.add_argument(
      "--limit",
      dest="ancestry_limit",
      type=int,
      default=None,
      help="Maximum commits to inspect (bounded by mode ceiling).",
  )
  p_anc.add_argument(
      "--max-patch-bytes",
      dest="ancestry_max_patch_bytes",
      type=int,
      default=DEFAULT_MAX_PATCH_BYTES,
      help=f"Maximum UTF-8 bytes returned in patch mode (default {DEFAULT_MAX_PATCH_BYTES}).",
  )
  p_anc.add_argument(
      "--timeout",
      dest="ancestry_timeout",
      type=int,
      default=DEFAULT_TIMEOUT_SECONDS,
      help=f"Git subprocess timeout in seconds (default {DEFAULT_TIMEOUT_SECONDS}).",
  )
  p_anc.add_argument(
      "--json",
      action="store_true",
      dest="sub_json",
      help="Emit output or Vector 4 Reflex errors as JSON.",
  )
  p_anc.add_argument(
      "--make-env",
      action="store_true",
      dest="sub_make_env",
      help="Hydrate ANCESTRY_PATHS, ANCESTRY_MODE, and ANCESTRY_LIMIT from environment.",
  )


def _register_regression_subparsers(subparsers: Any) -> None:
  """Registers verify-regression and check-regression subparsers."""
  specs = (
      (
          "verify-regression",
          "Run the active subproject full regression suite and seal 30_regression_receipt.json.",
          "Example:\n  python3 scripts/workflow_gates.py --repo-root . verify-regression",
      ),
      (
          "verify-trial-merge",
          "Verify HEAD + origin/main in an ephemeral worktree and seal 75_trial_merge_receipt.json.",
          "Example:\n  python3 scripts/workflow_gates.py --repo-root . verify-trial-merge",
      ),
      (
          "check-regression",
          "Verify .workflow/state/30_regression_receipt.json against live tree and approved_tree.txt.",
          "Example:\n  python3 scripts/workflow_gates.py --repo-root . check-regression",
      ),
  )
  for name, desc, epilog in specs:
    p_reg = subparsers.add_parser(
        name,
        help=desc,
        description=desc,
        epilog=epilog,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p_reg.add_argument(
        "--regression-cmd",
        dest="regression_cmd",
        default="",
        help="Explicit full subproject regression test command.",
    )
    p_reg.add_argument(
        "--subproject",
        dest="subproject",
        default=None,
        help="Relative path to active subproject directory (default '.').",
    )
    p_reg.add_argument(
        "--timeout",
        dest="timeout",
        type=float,
        default=None,
        help="Regression command timeout in seconds.",
    )
    p_reg.add_argument(
        "--no-fetch",
        action="store_true",
        dest="no_fetch",
        help="Inspect local remote-tracking refs without fetching origin.",
    )
    p_reg.add_argument(
        "--json",
        action="store_true",
        dest="sub_json",
        help="Emit output or Vector 4 Reflex errors as JSON.",
    )
    p_reg.add_argument(
        "--make-env",
        action="store_true",
        dest="sub_make_env",
        help="Hydrate REGRESSION_CMD and SUBPROJECT from environment.",
    )


def _register_read_init_subparser(subparsers: Any) -> None:
  """Registers the Target 00 read-init-d inspection/reconciliation subparser."""
  p_init_d = subparsers.add_parser(
      "read-init-d",
      help="Inspect and reconcile Target 00 session state on disk.",
      description="Reconcile active session state without mutating clean or completed workspaces.",
      epilog="Example:\n  python3 scripts/workflow_gates.py --repo-root . read-init-d",
      formatter_class=argparse.RawDescriptionHelpFormatter,
  )
  p_init_d.add_argument(
      "--from", dest="adv_from", default="", help="Optional source target ID."
  )
  p_init_d.add_argument(
      "--json", action="store_true", dest="sub_json", help="Emit errors as JSON."
  )
  p_init_d.add_argument(
      "--make-env",
      action="store_true",
      dest="sub_make_env",
      help="Hydrate FROM from environment.",
  )


def _register_advance_subparser(subparsers: Any) -> None:
  """Registers the advance subcommand parser on subparsers."""
  p_adv = subparsers.add_parser(
      "advance",
      help="Validate and execute a Makefile DAG target transition.",
      description="Execute a deterministic Makefile DAG target transition and update 99_next_action.md.",
      epilog="Example:\n  python3 scripts/workflow_gates.py --repo-root . advance --to T15",
      formatter_class=argparse.RawDescriptionHelpFormatter,
  )
  p_adv.add_argument(
      "--from", dest="adv_from", default="", help="Source target ID."
  )
  p_adv.add_argument(
      "--to", dest="adv_to", default="", help="Destination target ID."
  )
  p_adv.add_argument(
      "--approved",
      dest="adv_approved",
      nargs="?",
      const="1",
      default=None,
      help="Human pause-gate approval flag (1/true or 0/false).",
  )
  p_adv.add_argument(
      "--blockers", dest="adv_blockers", default=None, help="Critic blocker count."
  )
  p_adv.add_argument(
      "--allow-main-conflict",
      action="store_true",
      dest="allow_main_conflict",
      help="Allow advancing despite upstream main conflicts.",
  )
  p_adv.add_argument(
      "--no-fetch",
      action="store_true",
      dest="no_fetch",
      help="Inspect local remote-tracking ref without running git fetch.",
  )
  p_adv.add_argument(
      "--transcript", dest="adv_transcript", default="", help="Transcript JSONL path."
  )
  p_adv.add_argument(
      "--complete",
      action="store_true",
      dest="adv_complete",
      help="Complete Target 90 (finish) and clean intermediate state cards.",
  )
  p_adv.add_argument(
      "--json", action="store_true", dest="sub_json", help="Emit errors as JSON."
  )
  p_adv.add_argument(
      "--make-env",
      action="store_true",
      dest="sub_make_env",
      help="Hydrate FROM, TO, APPROVED, BLOCKERS, and TRANSCRIPT from environment.",
  )


def _register_sync_subparsers(subparsers: Any) -> None:
  """Registers prepare-sync and complete-sync subparsers for pre-Target-50 rebase sync."""
  p_prep = subparsers.add_parser(
      "prepare-sync",
      help="Persist pending review actions and prime pre-Target-50 checkpoint rebase sync.",
      description="Save pending blocker or NBO actions to pending_review_actions.json and authorize operator-gated wip(sync): commits.",
      epilog="Example:\n  python3 scripts/workflow_gates.py --repo-root . prepare-sync --return-to T30",
      formatter_class=argparse.RawDescriptionHelpFormatter,
  )
  p_prep.add_argument(
      "--return-to",
      dest="sync_return_to",
      default="",
      help="Target destination after sync completes (T20 or T30; default T30).",
  )
  p_prep.add_argument(
      "--actions-json",
      dest="sync_actions_json",
      default="",
      help="Optional JSON array of pending review actions to persist.",
  )
  p_prep.add_argument(
      "--actions-file",
      dest="sync_actions_file",
      default="",
      help="Optional path to a JSON file containing pending review actions.",
  )
  p_prep.add_argument(
      "--upstream-ref",
      dest="sync_upstream_ref",
      default="",
      help="Optional upstream tracking branch reference override (default origin/main).",
  )
  p_prep.add_argument(
      "--no-fetch",
      action="store_true",
      dest="no_fetch",
      help="Inspect local remote-tracking refs without running git fetch.",
  )
  p_prep.add_argument(
      "--json",
      action="store_true",
      dest="sub_json",
      help="Emit output or Vector 4 Reflex errors as JSON.",
  )
  p_prep.add_argument(
      "--make-env",
      action="store_true",
      dest="sub_make_env",
      help="Hydrate RETURN_TO, ACTIONS_JSON, ACTIONS_FILE, UPSTREAM_REF, and NO_FETCH from environment.",
  )

  p_done = subparsers.add_parser(
      "complete-sync",
      help="Verify completed pre-Target-50 rebase and route back to Target 20 or Target 30.",
      description="Verify no rebase or merge conflicts remain, record wip(sync): commit SHAs, and transition to T20 or T30.",
      epilog="Example:\n  python3 scripts/workflow_gates.py --repo-root . complete-sync --return-to T30",
      formatter_class=argparse.RawDescriptionHelpFormatter,
  )
  p_done.add_argument(
      "--return-to",
      dest="sync_return_to",
      default="",
      help="Optional target destination override (T20 or T30).",
  )
  p_done.add_argument(
      "--approved",
      dest="adv_approved",
      nargs="?",
      const="1",
      default=None,
      help="Human approval flag (1/true) when exiting a pause gate such as T42 -> T30.",
  )
  p_done.add_argument(
      "--no-fetch",
      action="store_true",
      dest="no_fetch",
      help="Skip git fetch when routing the workflow target transition.",
  )
  p_done.add_argument(
      "--transcript",
      dest="adv_transcript",
      default="",
      help="Optional transcript JSONL path for pause-gate exit verification.",
  )
  p_done.add_argument(
      "--json",
      action="store_true",
      dest="sub_json",
      help="Emit output or Vector 4 Reflex errors as JSON.",
  )
  p_done.add_argument(
      "--make-env",
      action="store_true",
      dest="sub_make_env",
      help="Hydrate RETURN_TO, APPROVED, NO_FETCH, and TRANSCRIPT from environment.",
  )


def _register_artifact_subparsers(subparsers: Any) -> None:
  """Registers rebuild-artifacts and relock-artifacts subparsers (GH-506)."""
  p_reb = subparsers.add_parser(
      "rebuild-artifacts",
      help="Run configured rebuildCmd for active artifact-only merge or rebase conflicts.",
      description="Safely execute sync.deterministicArtifacts rebuildCmd entries only when every active unmerged path is a declared deterministic artifact.",
      epilog="Example:\n  python3 scripts/workflow_gates.py --repo-root . rebuild-artifacts",
      formatter_class=argparse.RawDescriptionHelpFormatter,
  )
  p_reb.add_argument(
      "--json",
      action="store_true",
      dest="sub_json",
      help="Emit output or Vector 4 Reflex errors as JSON.",
  )
  p_reb.add_argument(
      "--make-env",
      action="store_true",
      dest="sub_make_env",
      help="Hydrate Make environment variables when invoked via .workflow/state/Makefile.",
  )

  p_rel = subparsers.add_parser(
      "relock-artifacts",
      help="Verify all four deterministic artifact checks and re-lock approved_tree.txt in place.",
      description="Prove artifact-only conflict, zero non-artifact blob drift, passing artifact verifiers, and passing verify-regression before re-locking approved_tree.txt without Target 40 critic re-audit.",
      epilog="Example:\n  python3 scripts/workflow_gates.py --repo-root . relock-artifacts",
      formatter_class=argparse.RawDescriptionHelpFormatter,
  )
  p_rel.add_argument(
      "--cmd",
      dest="regression_cmd",
      default="",
      help="Optional explicit regression command override for verify-regression.",
  )
  p_rel.add_argument(
      "--subproject",
      dest="subproject",
      default="",
      help="Optional relative subproject path for verify-regression.",
  )
  p_rel.add_argument(
      "--timeout",
      dest="timeout",
      type=float,
      default=None,
      help="Optional timeout in seconds for verifiers and verify-regression.",
  )
  p_rel.add_argument(
      "--json",
      action="store_true",
      dest="sub_json",
      help="Emit output or Vector 4 Reflex errors as JSON.",
  )
  p_rel.add_argument(
      "--make-env",
      action="store_true",
      dest="sub_make_env",
      help="Hydrate REGRESSION_CMD and SUBPROJECT from environment.",
  )

  p_nbo = subparsers.add_parser(
      "relock-nbo-remediation",
      help="Verify NBO-only auto-remediation and re-lock approved_tree.txt directly into Target 45.",
      description="Verify APPROVED critic review, regression, and static checks for opt-in NBO-only auto-remediation, re-lock approved_tree.txt, and enter Target 45 pause gate.",
      epilog="Example:\n  python3 scripts/workflow_gates.py --repo-root . relock-nbo-remediation",
      formatter_class=argparse.RawDescriptionHelpFormatter,
  )
  p_nbo.add_argument(
      "--cmd",
      dest="regression_cmd",
      default="",
      help="Optional explicit regression command override for verify-regression.",
  )
  p_nbo.add_argument(
      "--subproject",
      dest="subproject",
      default="",
      help="Optional relative subproject path for verify-regression.",
  )
  p_nbo.add_argument(
      "--timeout",
      dest="timeout",
      type=float,
      default=None,
      help="Optional timeout in seconds for regression and static checks.",
  )
  p_nbo.add_argument(
      "--transcript",
      dest="adv_transcript",
      default="",
      help="Optional active transcript JSONL path recorded on Target 45 gate entry.",
  )
  p_nbo.add_argument(
      "--json",
      action="store_true",
      dest="sub_json",
      help="Emit output or Vector 4 Reflex errors as JSON.",
  )
  p_nbo.add_argument(
      "--make-env",
      action="store_true",
      dest="sub_make_env",
      help="Hydrate REGRESSION_CMD, SUBPROJECT, and TRANSCRIPT from environment.",
  )


def _register_autopilot_subparsers(subparsers: Any) -> None:
  """Registers arm-autopilot and disarm-autopilot subparsers (GH-590)."""
  p_arm = subparsers.add_parser(
      "arm-autopilot",
      help="Verify human Target 50 authorization and arm per-ticket Post-Commit Autopilot.",
      description="Verify an intervening human USER_INPUT turn at Target 50 explicitly opted into autopilot and persist it in approvals.json.",
      epilog="Example:\n  python3 scripts/workflow_gates.py --repo-root . arm-autopilot",
      formatter_class=argparse.RawDescriptionHelpFormatter,
  )
  p_arm.add_argument(
      "--transcript",
      dest="adv_transcript",
      default="",
      help="Optional active session transcript JSONL path.",
  )
  p_arm.add_argument(
      "--json",
      action="store_true",
      dest="sub_json",
      help="Emit output or Vector 4 Reflex errors as JSON.",
  )
  p_arm.add_argument(
      "--make-env",
      action="store_true",
      dest="sub_make_env",
      help="Hydrate TRANSCRIPT from environment.",
  )

  p_dis = subparsers.add_parser(
      "disarm-autopilot",
      help="Disarm per-ticket Post-Commit Autopilot in approvals.json.",
      description="Atomically disarm Post-Commit Autopilot with a recorded reason.",
      epilog="Example:\n  python3 scripts/workflow_gates.py --repo-root . disarm-autopilot --reason 'Complex conflict'",
      formatter_class=argparse.RawDescriptionHelpFormatter,
  )
  p_dis.add_argument(
      "--reason",
      dest="autopilot_reason",
      default="",
      help="Reason for disarming Post-Commit Autopilot.",
  )
  p_dis.add_argument(
      "--json",
      action="store_true",
      dest="sub_json",
      help="Emit output or errors as JSON.",
  )
  p_dis.add_argument(
      "--make-env",
      action="store_true",
      dest="sub_make_env",
      help="Hydrate REASON from environment.",
  )

  p_cp = subparsers.add_parser(
      "autopilot-commit-push",
      help="Composite armed-autopilot commit, check-post-commit, T50 advance, and non-TTY push.",
      description="Commit staged changes, verify post-commit invariants, advance T50, and push with --no-progress under armed Post-Commit Autopilot.",
      epilog="Example:\n  python3 scripts/workflow_gates.py --repo-root . autopilot-commit-push",
      formatter_class=argparse.RawDescriptionHelpFormatter,
  )
  p_cp.add_argument("--file", dest="commit_msg_file", default=None, help="Optional commit message file path override.")
  p_cp.add_argument("--no-fetch", action="store_true", dest="no_fetch", help="Skip remote fetch during upstream sync inspection.")
  p_cp.add_argument("--transcript", dest="adv_transcript", default="", help="Optional active session transcript JSONL path.")
  p_cp.add_argument("--json", action="store_true", dest="sub_json", help="Emit output or Vector 4 Reflex errors as JSON.")
  p_cp.add_argument("--make-env", action="store_true", dest="sub_make_env", help="Hydrate FILE, NO_FETCH, and TRANSCRIPT from environment.")

  p_land = subparsers.add_parser(
      "autopilot-land",
      help="Composite armed-autopilot triage check, T70->T80 advance, merge, worktree-safe sync, and T90 entry.",
      description="Validate 70_bot_triage.json, advance T70->T75->T80, merge non-TTY, sync HEAD safely in multi-worktree setups, delete feature branch, and enter T90.",
      epilog="Example:\n  python3 scripts/workflow_gates.py --repo-root . autopilot-land --pr 914",
      formatter_class=argparse.RawDescriptionHelpFormatter,
  )
  p_land.add_argument("--pr", dest="autopilot_pr", default="", help="Optional PR or MR number override.")
  p_land.add_argument("--branch", dest="autopilot_branch", default="", help="Optional feature branch override.")
  p_land.add_argument("--no-fetch", action="store_true", dest="no_fetch", help="Skip remote fetch during T70->T80 checks.")
  p_land.add_argument("--transcript", dest="adv_transcript", default="", help="Optional active session transcript JSONL path.")
  p_land.add_argument("--json", action="store_true", dest="sub_json", help="Emit output or Vector 4 Reflex errors as JSON.")
  p_land.add_argument("--make-env", action="store_true", dest="sub_make_env", help="Hydrate PR, BRANCH, NO_FETCH, and TRANSCRIPT from environment.")

  p_fin = subparsers.add_parser(
      "autopilot-finalize",
      help="Composite armed-autopilot T90 validation, ledger commit/push, lock release, and make finish.",
      description="Validate history, changelog, and docs-check, commit/push dirty ledger files, release locks idempotently, and complete make finish.",
      epilog="Example:\n  python3 scripts/workflow_gates.py --repo-root . autopilot-finalize",
      formatter_class=argparse.RawDescriptionHelpFormatter,
  )
  p_fin.add_argument("--ticket", dest="ticket", default=None, help="Optional explicit ticket identifier override.")
  p_fin.add_argument("--lock-dir", dest="sub_lock_dir", default=None, help="Optional workspace mutex lock directory override.")
  p_fin.add_argument("--transcript", dest="adv_transcript", default="", help="Optional active session transcript JSONL path.")
  p_fin.add_argument("--json", action="store_true", dest="sub_json", help="Emit output or Vector 4 Reflex errors as JSON.")
  p_fin.add_argument("--make-env", action="store_true", dest="sub_make_env", help="Hydrate TICKET and TRANSCRIPT from environment.")


def _register_cancel_subparser(subparsers: Any) -> None:
  """Registers the cancel subparser for clean ticket cancellation (GH-784)."""
  p_cancel = subparsers.add_parser(
      "cancel",
      help="Cleanly cancel an active or parked ticket without destructive Git actions.",
      description="Transition any ACTIVE or PARKED ticket to CANCELED, clean workflow state artifacts and locks, reset terminal title, and preserve dirty Git state.",
      epilog="Example:\n  python3 scripts/workflow_gates.py --repo-root . cancel --reason 'Converted to Epic'",
      formatter_class=argparse.RawDescriptionHelpFormatter,
  )
  p_cancel.add_argument(
      "--reason",
      dest="cancel_reason",
      default="",
      help="Optional human-readable cancellation reason.",
  )
  p_cancel.add_argument(
      "--lock-dir",
      dest="sub_lock_dir",
      default=None,
      help="Optional override directory for WorkspaceMutex locks.",
  )
  p_cancel.add_argument(
      "--json",
      action="store_true",
      dest="sub_json",
      help="Emit output or Vector 4 Reflex errors as JSON.",
  )
  p_cancel.add_argument(
      "--make-env",
      action="store_true",
      dest="sub_make_env",
      help="Hydrate REASON from environment.",
  )


def _register_sync_plan_subparser(subparsers: Any) -> None:
  """Registers the sync-plan subparser for Target 20 plan copy and validation."""
  p_sync_plan = subparsers.add_parser(
      "sync-plan",
      help="Validate a source plan file and copy it to .workflow/state/20_plan.md.",
      description="Validate SRC against the canonical 8-section Target 20 spec and copy it to .workflow/state/20_plan.md via safe_copy_file.",
      epilog="Example:\n  python3 scripts/workflow_gates.py --repo-root . sync-plan --src /path/to/plan.md",
      formatter_class=argparse.RawDescriptionHelpFormatter,
  )
  p_sync_plan.add_argument(
      "--src",
      dest="plan_src",
      default="",
      help="Path to the source Target 20 plan Markdown file (for example <brain>/plan.md).",
  )
  p_sync_plan.add_argument(
      "--json",
      action="store_true",
      dest="sub_json",
      help="Emit output or Vector 4 Reflex errors as JSON.",
  )
  p_sync_plan.add_argument(
      "--make-env",
      action="store_true",
      dest="sub_make_env",
      help="Hydrate SRC from environment.",
  )


def _register_check_plan_subparser(subparsers: Any) -> None:
  """Registers the check-plan subparser for Target 20 canonical plan validation."""
  p_plan = subparsers.add_parser(
      "check-plan",
      help="Validate .workflow/state/20_plan.md against the canonical 8-section spec.",
      description="Verify all 8 canonical headings, Section 3 subheadings, Section 2 Given-When-Then, and Section 7 table.",
      epilog="Example:\n  python3 scripts/workflow_gates.py --repo-root . check-plan",
      formatter_class=argparse.RawDescriptionHelpFormatter,
  )
  p_plan.add_argument(
      "--json",
      action="store_true",
      dest="sub_json",
      help="Emit output or Vector 4 Reflex errors as JSON.",
  )


def _register_pack_gates_subparser(subparsers: Any) -> None:
  """Registers the pack-gates subparser for custom deterministic Scar Pack gates."""
  p_pg = subparsers.add_parser(
      "pack-gates",
      help="Run active matching Scar Pack custom gates (strict fails closed, advisory non-blocking).",
      description="Execute pack-declared gates/ checks strictly for active packs matching ticket scope and includePaths globs.",
      epilog="Example:\n  python3 scripts/workflow_gates.py --repo-root . pack-gates",
      formatter_class=argparse.RawDescriptionHelpFormatter,
  )
  p_pg.add_argument(
      "--json",
      action="store_true",
      dest="sub_json",
      help="Emit output or Vector 4 Reflex errors as JSON.",
  )
  p_pg.add_argument(
      "--make-env",
      action="store_true",
      dest="sub_make_env",
      help="Hydrate Make environment variables when invoked via .workflow/state/Makefile.",
  )


def _register_run_test_static_subparser(subparsers: Any) -> None:
  """Registers the run-test-static subparser for unified static-check execution."""
  p_ts = subparsers.add_parser(
      "run-test-static",
      help="Run static analysis checks with cryptographically sealed 30_static_receipt.json reuse.",
      description="Execute requested static check profile and seal .workflow/state/30_static_receipt.json on unchanged trees.",
      epilog="Example:\n  python3 scripts/workflow_gates.py --repo-root . run-test-static --profile state",
      formatter_class=argparse.RawDescriptionHelpFormatter,
  )
  p_ts.add_argument(
      "--profile",
      dest="static_profile",
      default="state",
      help="Declarative static check profile (state, repo, or auto_remediate).",
  )
  p_ts.add_argument(
      "--checks",
      dest="static_checks",
      default="",
      help="Optional comma-separated explicit check names overriding --profile.",
  )
  p_ts.add_argument(
      "--src-dir",
      dest="src_dir",
      default="",
      help="Optional partial-scan directory; bypasses receipt reads and writes when non-empty.",
  )
  p_ts.add_argument(
      "--venv-python",
      dest="venv_python",
      default="",
      help="Optional Python executable path for Semgrep checks.",
  )
  p_ts.add_argument(
      "--plugin-root",
      dest="plugin_root",
      default="",
      help="Optional Makeflow plugin root directory.",
  )
  p_ts.add_argument(
      "--tests-dir",
      dest="tests_dir",
      default="",
      help="Optional tests directory for the repo profile.",
  )
  p_ts.add_argument(
      "--timeout",
      dest="static_timeout",
      type=float,
      default=None,
      help="Per-check subprocess timeout in seconds.",
  )
  p_ts.add_argument(
      "--json",
      action="store_true",
      dest="sub_json",
      help="Emit output as JSON.",
  )
  p_ts.add_argument(
      "--make-env",
      action="store_true",
      dest="sub_make_env",
      help="Hydrate SRC_DIR from Make environment when invoked via .workflow/state/Makefile.",
  )


def _register_check_report_subparser(subparsers: Any) -> None:
  """Registers the check-report subparser for canonical stage report JSON validation."""
  p_rep = subparsers.add_parser(
      "check-report",
      help="Validate a canonical JSON stage report against its GH-372 schema.",
      description="Verify 15_archaeology_receipt.json, 30_tdd_report.json, 40_critic_review.json, or 70_bot_triage.json.",
      epilog="Example:\n  python3 scripts/workflow_gates.py --repo-root . check-report --type archaeology",
      formatter_class=argparse.RawDescriptionHelpFormatter,
  )
  p_rep.add_argument(
      "--type",
      dest="report_type",
      default="",
      help="Canonical report type (archaeology, tdd_report, critic_review, bot_triage).",
  )
  p_rep.add_argument(
      "--json",
      action="store_true",
      dest="sub_json",
      help="Emit output or Vector 4 Reflex errors as JSON.",
  )
  p_rep.add_argument(
      "--make-env",
      action="store_true",
      dest="sub_make_env",
      help="Hydrate REPORT_TYPE from environment.",
  )


def build_workflow_gates_parser(
    default_repo_root: str,
) -> SilentArgumentParser:
  """Builds the 20-subcommand SilentArgumentParser for WorkflowGatesScript.

  Args:
    default_repo_root: Default value for the ``--repo-root`` CLI flag.

  Returns:
    Configured ``SilentArgumentParser`` covering all 20 workflow gate
    subcommands.
  """
  parser = SilentArgumentParser(
      prog="workflow_gates.py",
      description="Deterministic Makefile workflow gate checks emitting Vector 4 Reflexes (SCAR-ARCH-0006).",
      epilog=(
          "Examples:\n"
          "  python3 scripts/workflow_gates.py init-makefile\n"
          "  python3 scripts/workflow_gates.py intake --ticket GH-170\n"
          "  python3 scripts/workflow_gates.py approved-tree\n"
          "  python3 scripts/workflow_gates.py commit-msg --file .workflow/state/50_commit_msg.txt"
      ),
      formatter_class=argparse.RawDescriptionHelpFormatter,
  )
  parser.add_argument(
      "--repo-root",
      default=default_repo_root,
      help="Repository root directory to check.",
  )
  parser.add_argument(
      "--lock-dir",
      default=None,
      help="Optional directory for multi-workspace mutual exclusion locks.",
  )
  parser.add_argument(
      "--json",
      action="store_true",
      dest="as_json",
      help="Emit Vector 4 Reflex errors as JSON.",
  )
  parser.add_argument(
      "--make-env",
      action="store_true",
      dest="make_env",
      help="Hydrate gate arguments from exported GNU Make environment variables.",
  )

  subparsers = parser.add_subparsers(
      dest="gate",
      parser_class=SilentArgumentParser,
      help="Workflow gate subcommand to execute.",
  )

  p_init = subparsers.add_parser(
      "init-makefile",
      help="Synthesize .workflow/state/Makefile for the target workspace.",
      description="Synthesize deterministic .workflow/state/Makefile gate targets for the workspace.",
      epilog="Example:\n  python3 scripts/workflow_gates.py --repo-root . init-makefile",
      formatter_class=argparse.RawDescriptionHelpFormatter,
  )
  p_init.add_argument(
      "--json",
      action="store_true",
      dest="sub_json",
      help="Emit errors as JSON.",
  )

  p_files = subparsers.add_parser(
      "plugin-files",
      help="Verify all required Makeflow plugin manifests and core skill files exist.",
      description="Verify that required plugin manifests, hooks, MCP config, and SKILL.md exist.",
      epilog="Example:\n  python3 scripts/workflow_gates.py plugin-files",
      formatter_class=argparse.RawDescriptionHelpFormatter,
  )
  p_files.add_argument(
      "--json",
      action="store_true",
      dest="sub_json",
      help="Emit errors as JSON.",
  )

  p_budget = subparsers.add_parser(
      "skill-budget",
      help="Verify skills/makeflow/SKILL.md stays within the context byte budget.",
      description="Check that skills/makeflow/SKILL.md does not exceed the byte budget ceiling.",
      epilog="Example:\n  python3 scripts/workflow_gates.py skill-budget --max-bytes 24576",
      formatter_class=argparse.RawDescriptionHelpFormatter,
  )
  p_budget.add_argument(
      "--max-bytes",
      type=int,
      default=DEFAULT_SKILL_MAX_BYTES,
      help="Maximum allowed size in bytes for SKILL.md (default 24576).",
  )
  p_budget.add_argument(
      "--json",
      action="store_true",
      dest="sub_json",
      help="Emit errors as JSON.",
  )

  p_agents_budget = subparsers.add_parser(
      "agents-budget",
      help="Verify rules/AGENTS.md stays within the 24000-byte plugin budget.",
      description="Check that rules/AGENTS.md does not exceed the byte budget ceiling.",
      epilog="Example:\n  python3 scripts/workflow_gates.py agents-budget --max-bytes 24000",
      formatter_class=argparse.RawDescriptionHelpFormatter,
  )
  p_agents_budget.add_argument(
      "--max-bytes",
      type=int,
      default=DEFAULT_AGENTS_MAX_BYTES,
      help="Maximum allowed size in bytes for rules/AGENTS.md (default 24000).",
  )
  p_agents_budget.add_argument(
      "--json",
      action="store_true",
      dest="sub_json",
      help="Emit errors as JSON.",
  )

  p_intake = subparsers.add_parser(
      "intake",
      help="Run Target 10 intake hygiene, git exclude, and ticket collision checks.",
      description="Verify clean git status, .git/info/exclude rules, and multi-workspace ticket lock at Target 10.",
      epilog="Example:\n  python3 scripts/workflow_gates.py intake --ticket GH-170",
      formatter_class=argparse.RawDescriptionHelpFormatter,
  )
  p_intake.add_argument(
      "--ticket",
      default=None,
      help="Ticket identifier to acquire and check (for example GH-170 or LOCAL-1).",
  )
  p_intake.add_argument(
      "--lock-dir",
      default=None,
      dest="sub_lock_dir",
      help="Directory for workspace mutual exclusion locks.",
  )
  p_intake.add_argument(
      "--allow-blocked",
      action="store_true",
      dest="allow_blocked",
      help="Allow intake even when upstream blocking issues are open.",
  )
  p_intake.add_argument(
      "--json",
      action="store_true",
      dest="sub_json",
      help="Emit errors as JSON.",
  )
  p_intake.add_argument(
      "--make-env",
      action="store_true",
      dest="sub_make_env",
      help="Hydrate TICKET and ALLOW_BLOCKED from environment.",
  )

  p_rel = subparsers.add_parser(
      "release-intake",
      help="Release active ticket lock and restore terminal title when idle.",
      description="Release the workspace mutex lock for the active ticket and restore the terminal title when idle.",
      epilog="Example:\n  python3 scripts/workflow_gates.py release-intake --ticket GH-170",
      formatter_class=argparse.RawDescriptionHelpFormatter,
  )
  p_rel.add_argument(
      "--ticket",
      default=None,
      help="Ticket identifier whose lock should be released.",
  )
  p_rel.add_argument(
      "--lock-dir",
      default=None,
      dest="sub_lock_dir",
      help="Directory for workspace mutual exclusion locks.",
  )
  p_rel.add_argument(
      "--json",
      action="store_true",
      dest="sub_json",
      help="Emit errors as JSON.",
  )
  p_rel.add_argument(
      "--make-env",
      action="store_true",
      dest="sub_make_env",
      help="Hydrate TICKET from environment.",
  )

  p_rel_lock = subparsers.add_parser(
      "release-lock",
      help="Alias for release-intake to release active ticket and workspace locks.",
      description="Alias for release-intake to release active ticket and workspace locks.",
      epilog="Example:\n  python3 scripts/workflow_gates.py release-lock --ticket GH-170",
      formatter_class=argparse.RawDescriptionHelpFormatter,
  )
  p_rel_lock.add_argument(
      "--ticket",
      default=None,
      help="Ticket identifier whose lock should be released.",
  )
  p_rel_lock.add_argument(
      "--lock-dir",
      default=None,
      dest="sub_lock_dir",
      help="Directory for workspace mutual exclusion locks.",
  )
  p_rel_lock.add_argument(
      "--json",
      action="store_true",
      dest="sub_json",
      help="Emit errors as JSON.",
  )
  p_rel_lock.add_argument(
      "--make-env",
      action="store_true",
      dest="sub_make_env",
      help="Hydrate TICKET from environment.",
  )

  p_tree = subparsers.add_parser(
      "approved-tree",
      help="Verify staged git write-tree matches .workflow/state/approved_tree.txt.",
      description="Verify that the current git index matches the locked Merkle tree hash from Target 40.",
      epilog="Example:\n  python3 scripts/workflow_gates.py approved-tree",
      formatter_class=argparse.RawDescriptionHelpFormatter,
  )
  p_tree.add_argument(
      "--json",
      action="store_true",
      dest="sub_json",
      help="Emit errors as JSON.",
  )

  p_msg = subparsers.add_parser(
      "commit-msg",
      help="Validate .workflow/state/50_commit_msg.txt against Conventional Commits 1.0.0.",
      description="Validate the prepared commit message file for Target 50 against Conventional Commits and trailer rules.",
      epilog="Example:\n  python3 scripts/workflow_gates.py commit-msg --file .workflow/state/50_commit_msg.txt",
      formatter_class=argparse.RawDescriptionHelpFormatter,
  )
  p_msg.add_argument(
      "--file",
      dest="commit_msg_file",
      default=None,
      help="Path to commit message file (defaults to .workflow/state/50_commit_msg.txt).",
  )
  p_msg.add_argument(
      "--json",
      action="store_true",
      dest="sub_json",
      help="Emit errors as JSON.",
  )
  p_msg.add_argument(
      "--make-env",
      action="store_true",
      dest="sub_make_env",
      help="Hydrate FILE from environment.",
  )

  p_post = subparsers.add_parser(
      "post-commit",
      help="Verify HEAD commit message matches 50_commit_msg.txt and HEAD^{tree} matches approved_tree.txt.",
      description="Revalidate HEAD commit message and tree lock on Target 50 exit.",
      epilog="Example:\n  python3 scripts/workflow_gates.py post-commit",
      formatter_class=argparse.RawDescriptionHelpFormatter,
  )
  p_post.add_argument(
      "--file",
      dest="commit_msg_file",
      default=None,
      help="Path to approved commit message file (defaults to .workflow/state/50_commit_msg.txt).",
  )
  p_post.add_argument(
      "--json",
      action="store_true",
      dest="sub_json",
      help="Emit output or Vector 4 Reflex errors as JSON.",
  )
  p_post.add_argument(
      "--make-env",
      action="store_true",
      dest="sub_make_env",
      help="Hydrate FILE from environment.",
  )

  p_title = subparsers.add_parser(
      "terminal-title",
      help="Update the interactive terminal title for the active ticket and directory.",
      description="Detect terminal capability and set the terminal window title for the active ticket.",
      epilog="Example:\n  python3 scripts/workflow_gates.py terminal-title --ticket GH-170",
      formatter_class=argparse.RawDescriptionHelpFormatter,
  )
  p_title.add_argument(
      "--ticket",
      default=None,
      help="Ticket ID to display in the terminal title.",
  )
  p_title.add_argument(
      "--directory",
      default=None,
      help="Directory name to display in the terminal title.",
  )
  p_title.add_argument(
      "--title",
      default=None,
      help="Explicit full terminal title string override.",
  )
  p_title.add_argument(
      "--issue-tag",
      default=None,
      help="Short issue description tag for the terminal title.",
  )
  p_title.add_argument(
      "--json",
      action="store_true",
      dest="sub_json",
      help="Emit output as JSON.",
  )

  p_sync = subparsers.add_parser(
      "main-sync",
      help="Check upstream origin/main advancement and 3-way merge-tree conflicts.",
      description="Fetch origin/main (unless --no-fetch is set) and check for upstream commits and 3-way merge conflicts.",
      epilog="Example:\n  python3 scripts/workflow_gates.py --repo-root . main-sync",
      formatter_class=argparse.RawDescriptionHelpFormatter,
  )
  p_sync.add_argument(
      "--no-fetch",
      action="store_true",
      dest="no_fetch",
      help="Inspect local remote-tracking ref without running git fetch.",
  )
  p_sync.add_argument(
      "--fail-on-behind",
      action="store_true",
      dest="fail_on_behind",
      help="Exit 2 with UPSTREAM_MAIN_BEHIND when origin/main is ahead even without conflicts.",
  )
  p_sync.add_argument(
      "--allow-conflict",
      action="store_true",
      dest="allow_conflict",
      help="Exit 0 with warning when operator explicitly overrides upstream main conflicts.",
  )
  p_sync.add_argument(
      "--json",
      action="store_true",
      dest="sub_json",
      help="Emit output or Vector 4 Reflex errors as JSON.",
  )
  p_sync.add_argument(
      "--make-env",
      action="store_true",
      dest="sub_make_env",
      help="Hydrate NO_FETCH and ALLOW_MAIN_CONFLICT from environment.",
  )

  _register_advance_subparser(subparsers)
  _register_read_init_subparser(subparsers)
  _register_regression_subparsers(subparsers)
  _register_repo_tree_subparser(subparsers)
  _register_git_ancestry_subparser(subparsers)
  _register_promote_review_subparser(subparsers)
  _register_parking_subparsers(subparsers)
  _register_sync_subparsers(subparsers)
  _register_artifact_subparsers(subparsers)
  _register_autopilot_subparsers(subparsers)
  _register_cancel_subparser(subparsers)
  _register_sync_plan_subparser(subparsers)
  _register_check_plan_subparser(subparsers)
  _register_check_report_subparser(subparsers)
  _register_pack_gates_subparser(subparsers)
  _register_run_test_static_subparser(subparsers)
  return parser


def hydrate_from_make_env(
    target: Any, environ: Optional[Mapping[str, str]] = None
) -> None:
  """Populates unset gate fields on target from exported GNU Make environment variables.

  Args:
    target: Mutable runner instance (such as ``WorkflowGatesScript``) holding
      parsed CLI attributes.
    environ: Optional environment mapping. Defaults to ``os.environ``.

  Returns:
    ``None`` after updating unset attributes on ``target`` in place.

  Raises:
    ReflexArgumentError: When ``AUTOPILOT`` is passed to ``advance``,
      ``TREE_LIMIT`` or ``ANCESTRY_LIMIT`` is not a positive integer,
      ``ANCESTRY_PATHS`` has invalid shell quoting, or ``ANCESTRY_MODE`` is
      not in ``VALID_ANCESTRY_MODES``.
  """
  env = os.environ if environ is None else environ
  if not target.ticket and env.get("TICKET", "").strip():
    target.ticket = env["TICKET"].strip()
  if not target.allow_blocked and _env_truthy("ALLOW_BLOCKED", environ=env):
    target.allow_blocked = True
  if not target.commit_msg_file and env.get("FILE", "").strip():
    target.commit_msg_file = env["FILE"].strip()
  if not target.no_fetch and _env_truthy("NO_FETCH", environ=env):
    target.no_fetch = True
  if _env_truthy("ALLOW_MAIN_CONFLICT", environ=env):
    target.allow_main_conflict = True
    target.allow_conflict = True
  if not target.adv_from and env.get("FROM", "").strip():
    target.adv_from = env["FROM"].strip()
  if not target.adv_to and env.get("TO", "").strip():
    target.adv_to = env["TO"].strip()
  if target.adv_approved is None and env.get("APPROVED", "").strip():
    target.adv_approved = env["APPROVED"].strip()
  if (
      getattr(target, "gate", "") == "advance"
      and env.get("AUTOPILOT", "").strip()
  ):
    raise ReflexArgumentError(
        "AUTOPILOT=1 on target transitions has been removed (SCAR-PROC-0102). "
        "Run 'make -f .workflow/state/Makefile arm-autopilot' at Target 50 before git commit."
    )
  if not getattr(target, "autopilot_reason", "") and env.get("REASON", "").strip():
    target.autopilot_reason = env["REASON"].strip()
  if getattr(target, "gate", "") == "autopilot-land":
    if getattr(target, "autopilot_pr", None) is None and env.get("PR", "").strip():
      raw_pr = env["PR"].strip()
      if not raw_pr.isascii() or not raw_pr.isdigit() or int(raw_pr) <= 0:
        raise ReflexArgumentError("PR must be a positive integer.")
      target.autopilot_pr = int(raw_pr)
    if not getattr(target, "autopilot_branch", "") and env.get("BRANCH", "").strip():
      target.autopilot_branch = env["BRANCH"].strip()
  if not getattr(target, "cancel_reason", "") and env.get("REASON", "").strip():
    target.cancel_reason = env["REASON"].strip()
  if target.adv_blockers is None and env.get("BLOCKERS", "").strip():
    target.adv_blockers = env["BLOCKERS"].strip()
  if not target.adv_transcript and env.get("TRANSCRIPT", "").strip():
    target.adv_transcript = env["TRANSCRIPT"].strip()
  if not target.regression_cmd and env.get("REGRESSION_CMD", "").strip():
    target.regression_cmd = env["REGRESSION_CMD"].strip()
  if not target.subproject and env.get("SUBPROJECT", "").strip():
    target.subproject = env["SUBPROJECT"].strip()
  if not target.tree_prefix and env.get("PATH_PREFIX", "").strip():
    target.tree_prefix = env["PATH_PREFIX"].strip()
  if (
      target.tree_approved_limit is None
      and env.get("TREE_LIMIT", "").strip()
  ):
    raw_limit = env["TREE_LIMIT"].strip()
    if not raw_limit.isascii() or not raw_limit.isdigit() or int(raw_limit) <= 0:
      raise ReflexArgumentError("TREE_LIMIT must be a positive integer.")
    target.tree_approved_limit = int(raw_limit)
  if not target.tree_count_only and _env_truthy("COUNT_ONLY", environ=env):
    target.tree_count_only = True
  if not getattr(target, "report_type", "") and env.get("REPORT_TYPE", "").strip():
    target.report_type = env["REPORT_TYPE"].strip()
  if not getattr(target, "plan_src", "") and env.get("SRC", "").strip():
    target.plan_src = env["SRC"].strip()
  if not getattr(target, "src_dir", "") and env.get("SRC_DIR", "").strip():
    target.src_dir = env["SRC_DIR"].strip()
  if not getattr(target, "sync_return_to", "") and env.get("RETURN_TO", "").strip():
    target.sync_return_to = env["RETURN_TO"].strip()
  if not getattr(target, "sync_actions_json", "") and env.get("ACTIONS_JSON", "").strip():
    target.sync_actions_json = env["ACTIONS_JSON"].strip()
  if not getattr(target, "sync_actions_file", "") and env.get("ACTIONS_FILE", "").strip():
    target.sync_actions_file = env["ACTIONS_FILE"].strip()
  if not getattr(target, "sync_upstream_ref", "") and env.get("UPSTREAM_REF", "").strip():
    target.sync_upstream_ref = env["UPSTREAM_REF"].strip()
  if not getattr(target, "ancestry_paths", None) and env.get("ANCESTRY_PATHS", "").strip():
    raw_paths = env["ANCESTRY_PATHS"].strip()
    if "," in raw_paths:
      parsed_paths = [p.strip() for p in raw_paths.split(",") if p.strip()]
    else:
      try:
        parsed_paths = shlex.split(raw_paths)
      except ValueError as exc:
        raise ReflexArgumentError(
            f"Invalid ANCESTRY_PATHS quoting: {exc}"
        ) from exc
    target.ancestry_paths = parsed_paths
  if not getattr(target, "ancestry_mode", "") and env.get("ANCESTRY_MODE", "").strip():
    raw_mode = env["ANCESTRY_MODE"].strip().lower()
    if raw_mode not in VALID_ANCESTRY_MODES:
      raise ReflexArgumentError(
          f"ANCESTRY_MODE must be one of {list(VALID_ANCESTRY_MODES)}."
      )
    target.ancestry_mode = raw_mode
  if (
      getattr(target, "ancestry_limit", None) is None
      and env.get("ANCESTRY_LIMIT", "").strip()
  ):
    raw_anc_limit = env["ANCESTRY_LIMIT"].strip()
    if (
        not raw_anc_limit.isascii()
        or not raw_anc_limit.isdigit()
        or int(raw_anc_limit) <= 0
    ):
      raise ReflexArgumentError("ANCESTRY_LIMIT must be a positive integer.")
    target.ancestry_limit = int(raw_anc_limit)


def hydrate_parking_from_env(
    *,
    pr: int = 0,
    branch: str = "",
    reason: str = "",
    cron: str = "",
    environ: Optional[Mapping[str, str]] = None,
) -> Tuple[int, str, str, str]:
  """Hydrates unset park-session and resume-parked options from MF_PARK_* env vars.

  Args:
    pr: Parsed CLI pull request number (0 when unset).
    branch: Parsed CLI head branch override.
    reason: Parsed CLI parking reason.
    cron: Parsed CLI polling cron expression.
    environ: Optional environment mapping. Defaults to ``os.environ``.

  Returns:
    Tuple ``(pr, branch, reason, cron)`` hydrated from recipe-scoped
    ``MF_PARK_*`` environment variables when CLI values are unset.

  Raises:
    ReflexArgumentError: When ``MF_PARK_PR`` is non-empty and not a
      non-negative ASCII integer.
  """
  env = os.environ if environ is None else environ
  if not pr:
    raw_pr = env.get("MF_PARK_PR", "").strip()
    if raw_pr:
      if not raw_pr.isascii() or not raw_pr.isdigit():
        raise ReflexArgumentError("PR must be a non-negative integer.")
      pr = int(raw_pr)
  if not branch and env.get("MF_PARK_BRANCH", "").strip():
    branch = env["MF_PARK_BRANCH"].strip()
  if not reason and env.get("MF_PARK_REASON", "").strip():
    reason = env["MF_PARK_REASON"].strip()
  if not cron and env.get("MF_PARK_CRON", "").strip():
    cron = env["MF_PARK_CRON"].strip()
  return pr, branch, reason, cron


def parse_workflow_gates_args(
    target: Any, raw_args: List[str], default_repo_root: str
) -> None:
  """Parses CLI arguments and populates gate fields on target.

  Args:
    target: Mutable runner instance (such as ``WorkflowGatesScript``) receiving
      parsed attributes.
    raw_args: Raw CLI argument list excluding program name.
    default_repo_root: Default value for ``--repo-root``.

  Returns:
    ``None`` after populating validated CLI and Make environment fields on
    ``target``.

  Raises:
    ReflexArgumentError: When required subcommands, positive integer flags, or
      mutually exclusive ``repo-tree`` flags fail validation.
  """
  parser = build_workflow_gates_parser(default_repo_root)
  ns = parser.parse_args(raw_args)
  if not ns.gate:
    parser.error(
        "Specify a gate subcommand: init-makefile, plugin-files, skill-budget, "
        "agents-budget, intake, sync-plan, check-plan, check-report, approved-tree, commit-msg, post-commit, main-sync, "
        "prepare-sync, complete-sync, rebuild-artifacts, relock-artifacts, "
        "relock-nbo-remediation, arm-autopilot, disarm-autopilot, "
        "autopilot-commit-push, autopilot-land, autopilot-finalize, cancel, "
        "verify-regression, check-regression, verify-trial-merge, pack-gates, run-test-static, repo-tree, git-ancestry, promote-review, "
        "park-session, resume-parked, terminal-title, release-intake, "
        "release-lock, read-init-d, or advance."
    )

  target.repo_root = os.path.abspath(ns.repo_root)
  target.lock_dir = getattr(ns, "sub_lock_dir", None) or getattr(ns, "lock_dir", None)
  target.as_json = bool(ns.as_json or getattr(ns, "sub_json", False))
  target.make_env = bool(
      getattr(ns, "make_env", False) or getattr(ns, "sub_make_env", False)
  )
  target.gate = ns.gate
  if ns.gate in ("skill-budget", "agents-budget"):
    if ns.max_bytes <= 0:
      parser.error("--max-bytes must be a positive integer.")
    target.max_bytes = ns.max_bytes
  elif ns.gate in ("commit-msg", "post-commit"):
    target.commit_msg_file = ns.commit_msg_file
  elif ns.gate == "main-sync":
    target.no_fetch = bool(getattr(ns, "no_fetch", False))
    target.fail_on_behind = bool(getattr(ns, "fail_on_behind", False))
    target.allow_conflict = bool(getattr(ns, "allow_conflict", False))
  elif ns.gate == "prepare-sync":
    target.sync_return_to = str(getattr(ns, "sync_return_to", "") or "").strip()
    target.sync_actions_json = str(
        getattr(ns, "sync_actions_json", "") or ""
    ).strip()
    target.sync_actions_file = str(
        getattr(ns, "sync_actions_file", "") or ""
    ).strip()
    target.sync_upstream_ref = str(
        getattr(ns, "sync_upstream_ref", "") or ""
    ).strip()
    target.no_fetch = bool(getattr(ns, "no_fetch", False))
  elif ns.gate == "complete-sync":
    target.sync_return_to = str(getattr(ns, "sync_return_to", "") or "").strip()
    target.adv_approved = getattr(ns, "adv_approved", None)
    target.no_fetch = bool(getattr(ns, "no_fetch", False))
    target.adv_transcript = str(getattr(ns, "adv_transcript", "") or "").strip()
  elif ns.gate in (
      "verify-regression",
      "check-regression",
      "verify-trial-merge",
      "relock-artifacts",
      "relock-nbo-remediation",
  ):
    target.regression_cmd = str(getattr(ns, "regression_cmd", "") or "").strip()
    raw_sub = getattr(ns, "subproject", None)
    target.subproject = str(raw_sub).strip() if raw_sub is not None else ""
    target.regression_timeout = getattr(ns, "timeout", None)
    if ns.gate in ("verify-regression", "check-regression", "verify-trial-merge"):
      target.no_fetch = bool(getattr(ns, "no_fetch", False))
    if ns.gate == "relock-nbo-remediation":
      target.adv_transcript = str(
          getattr(ns, "adv_transcript", "") or ""
      ).strip()
  elif ns.gate == "repo-tree":
    if ns.tree_approved_limit is not None and ns.tree_approved_limit <= 0:
      parser.error("--approved-limit must be a positive integer.")
    target.tree_prefix = str(getattr(ns, "tree_prefix", "") or "").strip()
    target.tree_approved_limit = ns.tree_approved_limit
    target.tree_count_only = bool(getattr(ns, "tree_count_only", False))
  elif ns.gate == "git-ancestry":
    if ns.ancestry_limit is not None and ns.ancestry_limit <= 0:
      parser.error("--limit must be a positive integer.")
    target.ancestry_paths = list(ns.ancestry_paths or [])
    target.ancestry_mode = str(getattr(ns, "ancestry_mode", "") or "").strip()
    target.ancestry_limit = ns.ancestry_limit
    target.ancestry_max_patch_bytes = ns.ancestry_max_patch_bytes
    target.ancestry_timeout = ns.ancestry_timeout
  elif ns.gate == "promote-review":
    target.review_round = str(getattr(ns, "review_round", "") or "").strip()
  elif ns.gate == "sync-plan":
    target.plan_src = str(getattr(ns, "plan_src", "") or "").strip()
  elif ns.gate == "check-report":
    target.report_type = str(getattr(ns, "report_type", "") or "").strip()
  elif ns.gate == "run-test-static":
    target.static_profile = str(
        getattr(ns, "static_profile", "state") or "state"
    ).strip()
    raw_checks = str(getattr(ns, "static_checks", "") or "").strip()
    target.static_checks = tuple(
        c.strip() for c in raw_checks.split(",") if c.strip()
    )
    target.src_dir = str(getattr(ns, "src_dir", "") or "").strip()
    target.venv_python = str(getattr(ns, "venv_python", "") or "").strip()
    target.plugin_root = str(getattr(ns, "plugin_root", "") or "").strip()
    target.tests_dir = str(getattr(ns, "tests_dir", "") or "").strip()
    target.static_timeout = getattr(ns, "static_timeout", None)
  elif ns.gate in ("park-session", "resume-parked"):
    from_env = bool(getattr(ns, "park_from_env", False))
    pr = int(getattr(ns, "park_pr", 0) or 0)
    pr_url = str(getattr(ns, "park_pr_url", "") or "").strip()
    branch = str(getattr(ns, "park_branch", "") or "").strip()
    reason = str(getattr(ns, "park_reason", "") or "").strip()
    ci_status = str(getattr(ns, "park_ci_status", "") or "").strip()
    review_decision = str(
        getattr(ns, "park_review_decision", "") or ""
    ).strip()
    raw_approvals = getattr(ns, "park_approvals", None)
    raw_req_approvals = getattr(ns, "park_required_approvals", None)
    raw_threads = getattr(ns, "park_unresolved_threads", None)
    approvals = int(raw_approvals) if raw_approvals is not None else 0
    required_approvals = (
        int(raw_req_approvals) if raw_req_approvals is not None else 0
    )
    require_codeowners = bool(getattr(ns, "park_require_codeowners", False))
    pending_reviewers = str(
        getattr(ns, "park_pending_reviewers", "") or ""
    ).strip()
    changes_requested_by = str(
        getattr(ns, "park_changes_requested_by", "") or ""
    ).strip()
    unresolved_threads = int(raw_threads) if raw_threads is not None else 0
    cron = str(getattr(ns, "park_cron", "") or "").strip()
    has_explicit_status = any((
        bool(pr_url),
        bool(ci_status),
        bool(review_decision),
        raw_approvals is not None,
        raw_req_approvals is not None,
        require_codeowners,
        bool(pending_reviewers),
        bool(changes_requested_by),
        raw_threads is not None,
    ))
    if from_env:
      pr, branch, reason, cron = hydrate_parking_from_env(
          pr=pr, branch=branch, reason=reason, cron=cron
      )
    if ns.gate == "park-session":
      target.park_request = ParkSessionRequest(
          repo_root=target.repo_root,
          pr=pr,
          pr_url=pr_url,
          branch=branch,
          reason=reason,
          ci_status=ci_status,
          review_decision=review_decision,
          approvals=approvals,
          required_approvals=required_approvals,
          require_codeowners=require_codeowners,
          pending_reviewers=pending_reviewers,
          changes_requested_by=changes_requested_by,
          unresolved_threads=unresolved_threads,
          cron=cron,
          has_explicit_status=has_explicit_status,
      )
    else:
      target.resume_request = ResumeParkedRequest(
          repo_root=target.repo_root,
          pr=pr,
          branch=branch,
      )
  elif ns.gate == "read-init-d":
    target.adv_from = str(getattr(ns, "adv_from", "") or "").strip()
  elif ns.gate == "arm-autopilot":
    target.adv_transcript = str(getattr(ns, "adv_transcript", "") or "").strip()
  elif ns.gate == "disarm-autopilot":
    target.autopilot_reason = str(
        getattr(ns, "autopilot_reason", "") or ""
    ).strip()
  elif ns.gate == "autopilot-commit-push":
    target.commit_msg_file = getattr(ns, "commit_msg_file", None)
    target.no_fetch = bool(getattr(ns, "no_fetch", False))
    target.adv_transcript = str(getattr(ns, "adv_transcript", "") or "").strip()
  elif ns.gate == "autopilot-land":
    raw_pr = str(getattr(ns, "autopilot_pr", "") or "").strip()
    if raw_pr:
      if not raw_pr.isascii() or not raw_pr.isdigit() or int(raw_pr) <= 0:
        parser.error("--pr must be a positive integer.")
      target.autopilot_pr = int(raw_pr)
    else:
      target.autopilot_pr = None
    target.autopilot_branch = str(getattr(ns, "autopilot_branch", "") or "").strip()
    target.no_fetch = bool(getattr(ns, "no_fetch", False))
    target.adv_transcript = str(getattr(ns, "adv_transcript", "") or "").strip()
  elif ns.gate == "autopilot-finalize":
    target.ticket = getattr(ns, "ticket", None)
    target.adv_transcript = str(getattr(ns, "adv_transcript", "") or "").strip()
  elif ns.gate == "cancel":
    target.cancel_reason = str(
        getattr(ns, "cancel_reason", "") or ""
    ).strip()
  elif ns.gate == "advance":
    target.adv_from = str(getattr(ns, "adv_from", "") or "").strip()
    target.adv_to = str(getattr(ns, "adv_to", "") or "").strip()
    target.adv_approved = getattr(ns, "adv_approved", None)
    target.adv_blockers = getattr(ns, "adv_blockers", None)
    target.allow_main_conflict = bool(getattr(ns, "allow_main_conflict", False))
    target.no_fetch = bool(getattr(ns, "no_fetch", False))
    target.adv_transcript = str(getattr(ns, "adv_transcript", "") or "").strip()
    target.adv_complete = bool(getattr(ns, "adv_complete", False))
    target.subproject = ""
  elif ns.gate in ("terminal-title", "intake", "release-intake", "release-lock"):
    target.ticket = getattr(ns, "ticket", None)
    target.directory = getattr(ns, "directory", None)
    target.title = getattr(ns, "title", None)
    target.issue_tag = getattr(ns, "issue_tag", None)
    target.allow_blocked = bool(getattr(ns, "allow_blocked", False))

  if target.make_env:
    hydrate_from_make_env(target)

  if target.gate == "prepare-sync":
    target.prepare_sync_request = PrepareSyncRequest(
        repo_root=target.repo_root,
        return_target=getattr(target, "sync_return_to", ""),
        actions_json=getattr(target, "sync_actions_json", ""),
        actions_file=getattr(target, "sync_actions_file", ""),
        upstream_ref=getattr(target, "sync_upstream_ref", ""),
        no_fetch=bool(getattr(target, "no_fetch", False)),
    )
  elif target.gate == "arm-autopilot":
    target.arm_autopilot_request = ArmAutopilotRequest(
        repo_root=target.repo_root,
        transcript_path=getattr(target, "adv_transcript", ""),
    )
  elif target.gate == "disarm-autopilot":
    target.disarm_autopilot_request = DisarmAutopilotRequest(
        repo_root=target.repo_root,
        reason=getattr(target, "autopilot_reason", ""),
    )
  elif target.gate == "autopilot-commit-push":
    target.autopilot_composite_request = AutopilotCommitPushRequest(
        repo_root=target.repo_root,
        commit_msg_file=getattr(target, "commit_msg_file", None),
        no_fetch=bool(getattr(target, "no_fetch", False)),
        transcript_path=getattr(target, "adv_transcript", ""),
    )
  elif target.gate == "autopilot-land":
    target.autopilot_composite_request = AutopilotLandRequest(
        repo_root=target.repo_root,
        pr_number=getattr(target, "autopilot_pr", None),
        branch=getattr(target, "autopilot_branch", ""),
        no_fetch=bool(getattr(target, "no_fetch", False)),
        transcript_path=getattr(target, "adv_transcript", ""),
    )
  elif target.gate == "autopilot-finalize":
    target.autopilot_composite_request = AutopilotFinalizeRequest(
        repo_root=target.repo_root,
        ticket=getattr(target, "ticket", None),
        lock_dir=target.lock_dir,
        transcript_path=getattr(target, "adv_transcript", ""),
    )
  elif target.gate == "cancel":
    target.cancel_request = CancelTicketRequest(
        repo_root=target.repo_root,
        reason=getattr(target, "cancel_reason", ""),
        lock_dir=target.lock_dir,
    )
  elif target.gate == "complete-sync":
    approved_str = str(getattr(target, "adv_approved", "") or "").strip().lower()
    target.complete_sync_request = CompleteSyncRequest(
        repo_root=target.repo_root,
        return_target=getattr(target, "sync_return_to", ""),
        approved=approved_str in ("1", "true", "yes"),
        no_fetch=bool(getattr(target, "no_fetch", False)),
        transcript_path=getattr(target, "adv_transcript", ""),
    )

  if target.gate == "git-ancestry":
    if not getattr(target, "ancestry_mode", ""):
      target.ancestry_mode = "oneline"
    target.ancestry_request = GitAncestryRequest(
        repo_root=target.repo_root,
        paths=tuple(getattr(target, "ancestry_paths", ()) or ()),
        mode=target.ancestry_mode,
        limit=getattr(target, "ancestry_limit", None),
        max_patch_bytes=getattr(
            target, "ancestry_max_patch_bytes", DEFAULT_MAX_PATCH_BYTES
        ),
        timeout_seconds=getattr(
            target, "ancestry_timeout", DEFAULT_TIMEOUT_SECONDS
        ),
    )

  if target.gate == "repo-tree":
    if target.tree_count_only and target.tree_approved_limit is not None:
      parser.error("--count-only cannot be combined with --approved-limit.")
