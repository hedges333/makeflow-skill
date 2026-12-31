#!/usr/bin/env python3
"""Makefile Workflow MCP Server.

Implements Model Context Protocol (MCP) JSON-RPC 2.0 over standard input/output.
Provides state queries, DAG transition checks, Git tree checks, safety checks,
and user configuration lookup.
"""

import json
import os
import sqlite3
import subprocess
import sys
import uuid

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
  sys.path.insert(0, _REPO_ROOT)

_STANDALONE_MCP_SESSION_ID = uuid.uuid4().hex[:16]


def reset_standalone_mcp_session_id(session_id=None):
  """Resets the per-process standalone MCP telemetry session identifier.

  Args:
    session_id: Optional explicit non-empty session token string. When omitted,
      allocates a fresh random 16-character hexadecimal token.

  Returns:
    Active standalone session identifier string.
  """
  global _STANDALONE_MCP_SESSION_ID
  if isinstance(session_id, str) and session_id.strip():
    _STANDALONE_MCP_SESSION_ID = session_id.strip()
  else:
    _STANDALONE_MCP_SESSION_ID = uuid.uuid4().hex[:16]
  return _STANDALONE_MCP_SESSION_ID


def _is_active_git_ticket_session(state_dir):
  """Returns True when ``state_dir`` contains an active non-terminal ticket session."""
  if not state_dir or not os.path.isdir(state_dir):
    return False
  active_record = ActiveStateStore(state_dir).load()
  if active_record is not None:
    if active_record.is_canceled() or active_record.is_complete():
      return False
    return True
  if is_ticket_active(state_dir):
    return True
  ticket_summary = _summarize_ticket_json(state_dir)
  return bool(ticket_summary and ticket_summary.get("ticketId"))


def _is_application_mcp_pack_db(db_path):
  """Returns True when ``db_path`` belongs to an ``application_mcp`` Scar Pack."""
  from lib.scars.sanitizer import is_pack_db_path

  if not db_path or not is_pack_db_path(db_path, plugin_root=_REPO_ROOT):
    return False
  pack_dir = os.path.dirname(os.path.abspath(db_path))
  manifest_path = os.path.join(pack_dir, "pack.json")
  if not os.path.isfile(manifest_path):
    return False
  try:
    with open(manifest_path, "r", encoding="utf-8") as fh:
      raw = json.load(fh)
    return isinstance(raw, dict) and str(raw.get("kind") or "").strip().lower() == "application_mcp"
  except (OSError, ValueError, TypeError):
    return False


def _record_standalone_application_mcp_exposures(
    *,
    db_paths,
    returned_entries,
    workspace_dir,
    state_dir,
):
  """Idempotently records mounted ``application_mcp`` pack exposures outside active tickets."""
  if str(os.environ.get("MAKEFLOW_DISABLE_STANDALONE_TELEMETRY", "")).strip().lower() in (
      "1",
      "true",
      "yes",
      "on",
  ):
    return
  if _is_active_git_ticket_session(state_dir):
    return
  if not db_paths or not returned_entries:
    return

  try:
    from lib.scars.sanitizer import (
        _read_pack_db_scar_ids_readonly,
        is_bundled_pack_db_path,
    )
    from lib.scars.telemetry import (
        ScarTelemetryStore,
        compute_repo_fingerprint,
        resolve_telemetry_db_path,
    )
  except ImportError:
    return

  tier_by_scar_id = {}
  for p_db in db_paths:
    if not _is_application_mcp_pack_db(p_db):
      continue
    tier = (
        "pack-bundled"
        if is_bundled_pack_db_path(p_db, plugin_root=_REPO_ROOT)
        else "pack-local"
    )
    for sid in _read_pack_db_scar_ids_readonly(p_db):
      if sid not in tier_by_scar_id:
        tier_by_scar_id[sid] = tier

  if not tier_by_scar_id:
    return

  exposed_rows = []
  seen_ids = set()
  for entry in returned_entries:
    if not isinstance(entry, dict):
      continue
    sid = str(entry.get("id") or "").strip().upper()
    if not sid or sid in seen_ids or sid not in tier_by_scar_id:
      continue
    seen_ids.add(sid)
    exposed_rows.append({"scarId": sid, "sourceTier": tier_by_scar_id[sid]})

  if not exposed_rows:
    return

  try:
    telemetry_db = resolve_telemetry_db_path()
    repo_fp = (
        compute_repo_fingerprint(workspace_dir)
        if workspace_dir and os.path.isdir(workspace_dir)
        else "standalone-mcp"
    )
    ScarTelemetryStore(
        telemetry_db, plugin_root=_REPO_ROOT
    ).record_standalone_mcp_exposures(
        exposed_rows,
        session_id=_STANDALONE_MCP_SESSION_ID,
        repo_fingerprint=repo_fp,
        makeflow_version=get_plugin_version(_REPO_ROOT),
    )
  except (OSError, sqlite3.Error, ValueError):
    return

try:
  from lib.scars.metadata import _normalize_workflow_phases
  from lib.scars.db import (
      VALID_QUERY_LIFECYCLES,
      format_mcp_scar,
      format_mcp_scar_reminder,
      load_session_scars,
      normalize_lifecycle,
      partition_session_scars,
      query_scars,
      resolve_scar_include_dormant,
      resolve_scar_query_limit,
      resolve_scars_db_path,
      resolve_scars_db_paths,
      save_session_scars,
  )
except ImportError:
  VALID_QUERY_LIFECYCLES = ("active", "hybrid", "automated", "dormant", "all")
  _normalize_workflow_phases = None
  format_mcp_scar = None
  format_mcp_scar_reminder = None
  normalize_lifecycle = None
  query_scars = None
  resolve_scar_include_dormant = None
  resolve_scar_query_limit = None
  resolve_scars_db_path = None
  resolve_scars_db_paths = None
  load_session_scars = None
  save_session_scars = None
  partition_session_scars = None

from lib.active_state import ActiveStateStore, list_state_card_files
from lib.config.agent_paths import safe_abspath
from lib.config.normalizers import parse_scar_query_limit
from lib.approval_state import ApprovalState, ApprovalStateStore
from lib.config import (
    DEFAULT_SCAR_INCLUDE_DORMANT,
    DEFAULT_SCAR_QUERY_LIMIT,
    PathContext,
    _normalize_str_list,
    _parse_csv_env,
    deep_merge,
    is_plugin_dir,
    is_ticket_active,
    load_default_config,
    resolve_workflow_config,
    resolve_workspace_dir,
)
from lib.ci_polling import (
    detect_hosting_mode,
    poll_ci_status,
)
from lib.forges.registry import detect_forge_from_remote_url
from lib.trackers.registry import (
    get_tracker_provider_class,
    resolve_tracker_provider,
)
from lib.guards.git_safety import (
    _evaluate_git_tokens_safety,
    evaluate_git_safety,
)
from lib.guards.inline_script_guard import (
    evaluate_inline_script_safety,
)
from lib.config.defaults import DEFAULT_GUARDS_LARGE_DIFF_MAX_LINES
from lib.guards.large_diff_guard import (
    evaluate_large_diff_safety,
)
from lib.guards.output_limit_guard import (
    evaluate_output_limit_safety,
)
from lib.parking_state import (
    ParkingStateStore,
    format_parking_status_label,
)
from lib.state_reports import (
    CANONICAL_REPORT_FILENAMES,
    DEFAULT_REPORT_REGISTRY,
    StateReportStore,
    load_json_report,
)
from lib.sync_state import SyncStateStore
from lib.ticket_state import TICKET_JSON_FILENAME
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
    _evaluate_mcp_single_subcommand as _evaluate_single_subcommand,
    _expand_shell_subcommands,
    _extract_shell_substitutions,
    _has_clean_force_config,
    _has_prod_host_token,
    _has_push_force_config,
    _parse_git_subcommand,
    _preprocess_shell,
    _split_git_args,
    _split_shell_subcommands,
    _strip_identifier,
    _strip_shell_redirections,
    _tokenize_subcommand,
    _unwrap_command_tokens,
    evaluate_mcp_database_safety as evaluate_database_safety,
    is_database_command,
)
from lib.gates.autopilot_gates import (
    check_poll_ci_autopilot_halt,
)
from lib.gates.state_machine import (
    ALL_TARGETS,
    GATE_EVIDENCE_KEYS,
    REQUIRED_STATE_CARDS,
    VALID_TRANSITIONS,
    advance_workflow_target,
    infer_current_target,
    run_makefile_advance,
)
from lib.reference_manuals import (
    extract_critic_mode,
    resolve_target_breadcrumbs,
)
from lib.git_ancestry import (
    DEFAULT_MAX_PATCH_BYTES,
    DEFAULT_ONELINE_LIMIT,
    DEFAULT_PATCH_LIMIT,
    DEFAULT_TIMEOUT_SECONDS,
    GitAncestryError,
    MAX_ONELINE_LIMIT,
    MAX_PATCH_BYTES_CEILING,
    MAX_PATCH_LIMIT,
    MAX_TIMEOUT_SECONDS,
    MIN_PATCH_BYTES,
    VALID_ANCESTRY_MODES,
    run_git_ancestry_query,
)
from lib.repo_grep import (
    DEFAULT_TIMEOUT_SECONDS as DEFAULT_GREP_TIMEOUT_SECONDS,
    MAX_TIMEOUT_SECONDS as MAX_GREP_TIMEOUT_SECONDS,
    RepoGrepError,
    run_repo_grep_query,
)
from lib.repo_tree import (
    RepoTreeCollector,
    RepoTreeError,
)
from lib.gates.workflow_gates import (
    inspect_main_sync,
)

DEFAULT_PLUGIN_VERSION = "1.0.3"


def get_plugin_version(plugin_path=None):
  """Return plugin version from ``plugin.json`` with safe fallback when unreadable.

  Args:
    plugin_path: Optional path to ``plugin.json`` (defaults to repository root).

  Returns:
    SemVer version string from ``plugin.json``, or ``DEFAULT_PLUGIN_VERSION``.
  """
  target = plugin_path or os.path.join(_REPO_ROOT, "plugin.json")
  try:
    with open(target, "r", encoding="utf-8") as f:
      data = json.load(f)
    if isinstance(data, dict):
      version = data.get("version")
      if isinstance(version, str) and version.strip():
        return version.strip()
  except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError, TypeError):
    pass
  return DEFAULT_PLUGIN_VERSION


def get_server_info():
  """Return dynamic MCP ``serverInfo`` metadata backed by ``plugin.json``.

  Returns:
    Dictionary containing ``name`` and ``version`` strings.
  """
  return {
      "name": "makeflow-guard",
      "version": get_plugin_version(),
  }


SERVER_INFO = get_server_info()

MCP_2026_07_28_VERSION = "2026-07-28"
SUPPORTED_PROTOCOL_VERSIONS = (
    MCP_2026_07_28_VERSION,
    "2025-11-25",
    "2025-06-18",
    "2025-03-26",
    "2024-11-05",
)

DEFAULT_INITIALIZE_PROTOCOL_VERSION = "2025-11-25"
UNSUPPORTED_PROTOCOL_VERSION_CODE = -32022
MCP_PROTOCOL_VERSION_META_KEY = "io.modelcontextprotocol/protocolVersion"
MCP_SERVER_INFO_META_KEY = "io.modelcontextprotocol/serverInfo"
_MCP_2026_COMPLETE_RESULT_METHODS = frozenset({
    "server/discover",
    "tools/list",
    "tools/call",
    "resources/list",
    "resources/templates/list",
    "prompts/list",
})
_MCP_2026_CACHEABLE_METHODS = frozenset({
    "server/discover",
    "tools/list",
    "resources/list",
    "resources/templates/list",
    "prompts/list",
})


class McpSessionState:
  """Tracks negotiated stateful MCP protocol state for one connection."""

  def __init__(self, protocol_version=None):
    """Initializes per-session negotiated MCP protocol state.

    Args:
      protocol_version: Optional initial negotiated MCP protocol version string.
    """
    self.protocol_version = protocol_version

  def record_initialize(self, negotiated_version):
    """Records the protocol version negotiated by ``handle_initialize``.

    Args:
      negotiated_version: Negotiated MCP protocol version string.
    """
    self.protocol_version = negotiated_version

  def resolve_protocol_version(self, requested_version):
    """Resolves the effective protocol version for a request.

    Args:
      requested_version: Optional per-request version extracted from ``_meta``.

    Returns:
      Per-request version when supplied, otherwise the negotiated session version.
    """
    if requested_version is not None:
      return requested_version
    return self.protocol_version


def _decorate_protocol_response(method, response, protocol_version):
  """Shapes JSON-RPC result envelopes for active MCP 2026-07-28 responses."""
  if protocol_version != MCP_2026_07_28_VERSION:
    return response
  if method not in _MCP_2026_COMPLETE_RESULT_METHODS:
    return response
  if not isinstance(response, dict):
    return response
  raw_result = response.get("result")
  if not isinstance(raw_result, dict):
    return response
  shaped_result = dict(raw_result)
  shaped_result.setdefault("resultType", "complete")
  if method in _MCP_2026_CACHEABLE_METHODS:
    shaped_result.setdefault("ttlMs", 0)
    shaped_result.setdefault("cacheScope", "private")
  shaped_response = dict(response)
  shaped_response["result"] = shaped_result
  return shaped_response


def handle_server_discover(request_id):
  """Returns stateless MCP 2026-07-28 discovery metadata.

  Args:
    request_id: Valid JSON-RPC 2.0 string or integer request identifier.

  Returns:
    JSON-RPC 2.0 response dictionary containing resultType, ttlMs, cacheScope,
    supportedVersions, capabilities, and serverInfo metadata.
  """
  return {
      "jsonrpc": "2.0",
      "id": request_id,
      "result": {
          "resultType": "complete",
          "ttlMs": 0,
          "cacheScope": "private",
          "supportedVersions": list(SUPPORTED_PROTOCOL_VERSIONS),
          "capabilities": {"tools": {}},
          "_meta": {
              MCP_SERVER_INFO_META_KEY: get_server_info(),
          },
      },
  }


def handle_initialize(request_id, params=None):
  """Negotiates a legacy stateful MCP protocol version with the client.

  Args:
    request_id: Valid JSON-RPC 2.0 string or integer request identifier.
    params: Optional initialize request parameters dictionary.

  Returns:
    JSON-RPC 2.0 response dictionary echoing a supported protocolVersion or
    falling back to DEFAULT_INITIALIZE_PROTOCOL_VERSION.
  """
  requested = (
      params.get("protocolVersion") if isinstance(params, dict) else None
  )
  negotiated = (
      requested
      if isinstance(requested, str) and requested in SUPPORTED_PROTOCOL_VERSIONS
      else DEFAULT_INITIALIZE_PROTOCOL_VERSION
  )
  return {
      "jsonrpc": "2.0",
      "id": request_id,
      "result": {
          "protocolVersion": negotiated,
          "capabilities": {"tools": {}},
          "serverInfo": get_server_info(),
      },
  }


def handle_tools_list(request_id):
  """Returns the JSON-RPC 2.0 response enumerating all Makeflow MCP tools.

  Args:
    request_id: Valid JSON-RPC 2.0 string or integer request identifier.

  Returns:
    JSON-RPC 2.0 response dictionary containing tool names, descriptions, and schemas.
  """
  tools = [
      {
          "name": "workflow_get_state",
          "description": (
              "Returns compact structured JSON summarizing workspace state"
              " (status, active target, ticket, approvals, canonical reports,"
              " parking state, main sync, and state files)."
          ),
          "inputSchema": {
              "type": "object",
              "properties": {
                  "workspaceDir": {
                      "type": "string",
                      "description": "Absolute path to the project repository root",
                  },
                  "stateDir": {
                      "type": "string",
                      "description": (
                          "Path to the state directory (defaults to"
                          " .workflow/state inside workspaceDir)"
                      ),
                  },
              },
          },
      },
      {
          "name": "workflow_advance_target",
          "description": (
              "Checks whether prerequisites pass to move from currentTarget to"
              " nextTarget in the Makefile DAG."
          ),
          "inputSchema": {
              "type": "object",
              "properties": {
                  "currentTarget": {
                      "type": "string",
                      "description": (
                          "Current target ID, for example T20, T30, T40, T50, T75"
                      ),
                  },
                  "nextTarget": {
                      "type": "string",
                      "description": (
                          "Next target ID, for example T30, T45, T60, T80"
                      ),
                  },
                  "evidence": {
                      "type": "object",
                      "description": (
                          "Proof of prerequisite completion: boolean gate keys"
                          " humanPlanApproved (T20->T30),"
                          " humanBlockerTriageApproved (T42->T30),"
                          " humanReviewApproved (T45->T50),"
                          " humanCommitApproved (T50->T60 or T50->T70 in Pure Git Mode),"
                          " humanPushApproved (T60->T70), and"
                          " humanLandingApproved (T75->T80), plus"
                          " integer blockersCount (T40->T42 and T40->T45) and"
                          " optional boolean allowMainConflict and skipMainFetch."
                      ),
                  },
                  "workspaceDir": {
                      "type": "string",
                      "description": "Optional project root directory",
                  },
                  "stateDir": {
                      "type": "string",
                      "description": (
                          "Path to the state directory (defaults to"
                          " .workflow/state inside workspaceDir)"
                      ),
                  },
              },
              "required": ["currentTarget", "nextTarget"],
          },
      },
      {
          "name": "workflow_verify_tree",
          "description": (
              "Computes the Git Merkle tree hash with 'git write-tree' in"
              " workspaceDir and compares it to expectedApprovedTree."
          ),
          "inputSchema": {
              "type": "object",
              "properties": {
                  "expectedApprovedTree": {
                      "type": "string",
                      "description": "Expected 40-character Git tree hash",
                  },
                  "workspaceDir": {
                      "type": "string",
                      "description": "Absolute path to the Git repository root",
                  },
              },
              "required": ["expectedApprovedTree"],
          },
      },
      {
          "name": "workflow_safety_check",
          "description": (
              "Checks a shell command or connection string to make sure that"
              " it does not connect to a production database, run a"
              " destructive Git command, or impose unapproved arbitrary"
              " output limits or truncation flags (SCAR-TOOL-0016)."
          ),
          "inputSchema": {
              "type": "object",
              "properties": {
                  "commandLine": {
                      "type": "string",
                      "description": "Shell command line to inspect",
                  },
                  "workspaceDir": {
                      "type": "string",
                      "description": "Optional project root directory",
                  },
              },
              "required": ["commandLine"],
          },
      },
      {
          "name": "workflow_get_config",
          "description": (
              "Reads active workflow configuration, worker execution modes, and"
              " model assignments from workspaceDir, user configuration, or"
              " environment variables."
          ),
          "inputSchema": {
              "type": "object",
              "properties": {
                  "workspaceDir": {
                      "type": "string",
                      "description": "Optional project root directory",
                  }
              },
          },
      },
      {
          "name": "workflow_poll_ci",
          "description": (
              "Polls GitHub pull request checks, bot comments, and non-author"
              " human PR comments/reviews until CI completes and quiescence"
              " passes. Returns botComments, humanComments, humanCommentsCount,"
              " humanCommentPolicy, pollIntervalSeconds, quiescenceSeconds, and"
              " (when pending) quiescenceRemainingSeconds and"
              " recommendedNextPollSeconds for timer-based wakeup."
          ),
          "inputSchema": {
              "type": "object",
              "properties": {
                  "prNumber": {
                      "type": "integer",
                      "description": "Pull request number to monitor",
                  },
                  "workspaceDir": {
                      "type": "string",
                      "description": "Optional project root directory",
                  },
                  "quiescenceSeconds": {
                      "type": "integer",
                      "description": (
                          "Seconds of silence with no new bot activity required"
                          " (0 disables quiescence wait; overrides config)"
                      ),
                  },
                  "pollIntervalSeconds": {
                      "type": "integer",
                      "description": (
                          "Seconds between status polls (>= 1; overrides config)"
                      ),
                  },
                  "maxWaitSeconds": {
                      "type": "integer",
                      "description": "Maximum seconds before polling timeout (default 600)",
                  },
                  "expectedBranch": {
                      "type": "string",
                      "description": (
                          "Optional expected PR head branch name for"
                          " multi-contributor PR-branch firewalling"
                      ),
                  },
              },
              "required": ["prNumber"],
          },
      },
      {
          "name": "workflow_query_scars",
          "description": (
              "Queries multi-tier synthetic scars across ordered SQLite scar"
              " databases configured in scars.databases (project-local,"
              " user-wide agent, custom, and bundled registries) using"
              " full-text search (FTS5) or keywords with category, language,"
              " framework, application, diagnostic code, and workflow phase"
              " filters. Returns"
              " compact slim JSON with essential scar fields by default; pass"
              " includeMetadata=true for full canonical snake_case metadata"
              " and searchedDatabases."
          ),
          "inputSchema": {
              "type": "object",
              "properties": {
                  "query": {
                      "type": "string",
                      "description": (
                          "Optional keyword or scar ID search query when at"
                          " least one filter is provided. Required unless"
                          " 'diagnosticCode' is provided for T15, T20, T30,"
                          " and T40 workflow phase queries. Pass 2 to 4"
                          " domain-specific keywords (e.g. 'sqlite locking',"
                          " 'SCAR-ARCH-0005'), or run multiple narrow queries."
                          " Avoid 8 to 10 word strings."
                      ),
                  },
                  "category": {
                      "type": "string",
                      "description": "Optional category or slug filter (e.g. 'Testing', 'Architecture')",
                  },
                  "excludeCategories": {
                      "type": "array",
                      "items": {"type": "string"},
                      "description": (
                          "Optional list of category codes, prose aliases, or"
                          " 'WORKFLOW' to exclude from results"
                      ),
                  },
                  "language": {
                      "type": "string",
                      "description": "Optional programming language filter (e.g. 'python', 'dart', 'go')",
                  },
                  "framework": {
                      "type": "string",
                      "description": "Optional framework or library filter (e.g. 'flutter', 'riverpod', 'pytest')",
                  },
                  "application": {
                      "type": "string",
                      "description": "Optional desktop application or external tool slug filter (e.g. 'blender', 'godot', 'kicad')",
                  },
                  "diagnosticCode": {
                      "type": "string",
                      "description": "Optional diagnostic, signal, or error code filter (e.g. 'StateError', 'SIGTERM')",
                  },
                  "workflowPhase": {
                      "type": "string",
                      "description": "Optional workflow phase filter (e.g. 'Target 30: tdd', 'T30')",
                  },
                  "mfTarget": {
                      "type": "integer",
                      "description": "Optional integer Makeflow workflow target filter (e.g. 15, 20, 30, 40)",
                  },
                  "limit": {
                      "type": "integer",
                      "description": (
                          "Optional maximum number of scars to return (>= 1 to"
                          " cap, 0 for unlimited, or omit to use"
                          " scars.queryLimit in config, default unlimited)"
                      ),
                  },
                  "source": {
                      "type": "string",
                      "description": "Optional source filter (e.g. 'makeflow', 'upstream', 'local', 'user', 'custom')",
                  },
                  "workspaceDir": {
                      "type": "string",
                      "description": "Optional project root directory",
                  },
                  "dbPath": {
                      "type": "string",
                      "description": "Optional explicit SQLite scars database path",
                  },
                  "refreshLoaded": {
                      "type": "boolean",
                      "description": "Set true to re-emit full scar text even if already loaded in this session",
                  },
                  "includeDormant": {
                      "type": "boolean",
                      "description": (
                          "Optional override controlling whether dormant scars"
                          " are included alongside active and hybrid scars"
                          " (defaults to scars.includeDormant in config,"
                          f" default {str(DEFAULT_SCAR_INCLUDE_DORMANT).lower()})."
                          " Still excludes automated scars."
                      ),
                  },
                  "lifecycle": {
                      "type": "string",
                      "enum": list(VALID_QUERY_LIFECYCLES),
                      "description": (
                          "Optional explicit scar lifecycle filter ('active',"
                          " 'hybrid', 'automated', 'dormant', or 'all'). Takes"
                          " precedence over includeDormant when set. Omitting"
                          " lifecycle honors scars.includeDormant (default"
                          f" {str(DEFAULT_SCAR_INCLUDE_DORMANT).lower()})"
                          " while excluding 'automated'."
                      ),
                  },
                  "includeMetadata": {
                      "type": "boolean",
                      "description": (
                          "Set true to include full canonical snake_case"
                          " taxonomy/provenance metadata fields and"
                          " searchedDatabases (defaults to false for slim"
                          " agent payloads)"
                      ),
                  },
              },
          },
      },
      {
          "name": "workflow_repo_tree",
          "description": (
              "Lists repository Git file paths or top-level directory counts on"
              " demand (tracked and non-ignored untracked files via"
              " git ls-files --cached --others --exclude-standard)."
          ),
          "inputSchema": {
              "type": "object",
              "properties": {
                  "workspaceDir": {
                      "type": "string",
                      "description": "Optional absolute path to the Git repository root",
                  },
                  "pathPrefix": {
                      "type": "string",
                      "description": "Optional repository-relative path prefix to filter returned files",
                  },
                  "approvedLimit": {
                      "type": "integer",
                      "description": "Optional user-approved maximum number of file paths to return (>= 1)",
                  },
                  "countOnly": {
                      "type": "boolean",
                      "description": "Set true to return only file counts and top-level directory counts without paths",
                  },
              },
          },
      },
      {
          "name": "workflow_repo_grep",
          "description": (
              "Searches repository files read-only via git grep with -e and --"
              " isolation, returning exact matches, matching files, or counts"
              " without silent default truncation."
          ),
          "inputSchema": {
              "type": "object",
              "required": ["pattern"],
              "properties": {
                  "pattern": {
                      "type": "string",
                      "description": "Required non-empty regex or literal search pattern",
                  },
                  "workspaceDir": {
                      "type": "string",
                      "description": "Optional absolute path to the Git repository root",
                  },
                  "pathPrefix": {
                      "type": "string",
                      "description": "Optional single repository-relative path prefix filter",
                  },
                  "paths": {
                      "type": "array",
                      "items": {"type": "string"},
                      "description": "Optional list of repository-relative file or directory path filters",
                  },
                  "fixedStrings": {
                      "type": "boolean",
                      "description": "Set true for literal string matching (git grep -F)",
                  },
                  "ignoreCase": {
                      "type": "boolean",
                      "description": "Set true for case-insensitive matching (git grep -i)",
                  },
                  "filesOnly": {
                      "type": "boolean",
                      "description": "Set true to return matching file paths only (git grep -l)",
                  },
                  "countOnly": {
                      "type": "boolean",
                      "description": "Set true to return total and per-file match counts without match lines (git grep -c)",
                  },
                  "approvedLimit": {
                      "type": "integer",
                      "description": "Optional user-approved maximum number of matches or files to return (>= 1, reports exact M of N coverage)",
                  },
                  "timeoutSeconds": {
                      "type": "integer",
                      "description": (
                          f"Git command timeout in seconds (1 to {MAX_GREP_TIMEOUT_SECONDS},"
                          f" default {DEFAULT_GREP_TIMEOUT_SECONDS})"
                      ),
                  },
              },
          },
      },
      {
          "name": "workflow_git_ancestry",
          "description": (
              "Inspects bounded read-only Git commit and patch ancestry for"
              " Target 15 temporal archaeology without shell execution."
          ),
          "inputSchema": {
              "type": "object",
              "properties": {
                  "workspaceDir": {
                      "type": "string",
                      "description": "Optional absolute path to the Git repository root",
                  },
                  "paths": {
                      "type": "array",
                      "items": {"type": "string"},
                      "description": (
                          "Optional repository-relative file or directory paths"
                          " (required non-empty when mode is 'patch')"
                      ),
                  },
                  "mode": {
                      "type": "string",
                      "enum": list(VALID_ANCESTRY_MODES),
                      "description": (
                          "Ancestry query mode: 'oneline' (default) for"
                          " structured commit metadata or 'patch' for bounded diffs"
                      ),
                  },
                  "limit": {
                      "type": "integer",
                      "description": (
                          f"Maximum commits to return (default {DEFAULT_ONELINE_LIMIT}"
                          f" up to {MAX_ONELINE_LIMIT} in oneline mode; default"
                          f" {DEFAULT_PATCH_LIMIT} up to {MAX_PATCH_LIMIT} in patch mode)"
                      ),
                  },
                  "maxPatchBytes": {
                      "type": "integer",
                      "description": (
                          f"Maximum UTF-8 patch bytes in patch mode ({MIN_PATCH_BYTES}"
                          f" to {MAX_PATCH_BYTES_CEILING}, default {DEFAULT_MAX_PATCH_BYTES})"
                      ),
                  },
                  "timeoutSeconds": {
                      "type": "integer",
                      "description": (
                          f"Git command timeout in seconds (1 to {MAX_TIMEOUT_SECONDS},"
                          f" default {DEFAULT_TIMEOUT_SECONDS})"
                      ),
                  },
              },
          },
      },
      {
          "name": "workflow_submit_report",
          "description": (
              "Validates a structured subagent JSON report against its"
              " canonical schema, atomically persists pretty-printed .json"
              " inside .workflow/state/, and renders the matching human .md"
              " view atomically."
          ),
          "inputSchema": {
              "type": "object",
              "properties": {
                  "reportType": {
                      "type": "string",
                      "enum": list(DEFAULT_REPORT_REGISTRY.supported_types()),
                      "description": (
                          "Canonical report type identifier derived from"
                          " ReportRegistry."
                      ),
                  },
                  "payload": {
                      "type": "object",
                      "description": (
                          "Structured JSON report matching reportType schema "
                          "(SCAR-PROC-0162). "
                          "archaeology: ticket_id, hosting_mode (GITHUB|GITLAB|PURE_GIT|registered forge), "
                          "subprojects (list[str]), belnap_facts (>=1 {claim, truth_state, evidence}), "
                          "testing_strategy ({failure_mechanism, burden_balance, scenarios (>=1)}), "
                          "consulted_references (>=1 str), applicable_scars ([{id, probe}]), "
                          "optional historical_precedents ([{path, commits (>=1 str), purpose_contract, disposition (preserve|renegotiate)}]), "
                          "optional scar_relevance ([{query, scar_id, relevant (bool)}]), notes. "
                          "tdd_report: ticket_id, changed_files (>=1 str), "
                          "test_commands_run (>=1 {command, exit_code, phase} with >=1 exit_code=0 green|regression), "
                          "applied_scars (list[str]), summary, optional scar_relevance ([{query, scar_id, relevant (bool)}]). "
                          "critic_review: round (>=1), verdict (APPROVED|REJECTED), "
                          "pillars ({intent, verification, architecture, blast_radius, reviewer_defense, immune_defenses}), "
                          "blockers ([{id, pillar, location, wound, trap, diagnostic_invariant}]), "
                          "non_blocking_observations ([{id, pillar, location, relationship, disposition, summary, recommended_action}]), "
                          "optional pillar_summaries, optional scar_relevance ([{query, scar_id, relevant (bool)}]), "
                          "optional auditScope (full|incremental), optional baseTreeSha, optional targetTreeSha. "
                          "bot_triage: hosting_mode, pr_number (int|null), ci_status (PASSING|FAILING|PENDING), "
                          "quiescence_satisfied (bool), checks ([{name, status, details}], >=1 when ready_to_land=true), "
                          "findings ([{source, location, summary, action, rationale, resolved}]), ready_to_land (bool), "
                          "optional reviewed_comment_ids (list[str]), "
                          "optional session_status (READY_TO_LAND|PARKED|REMEDIATION_REQUIRED|PR_MERGED|PR_CLOSED), "
                          "optional summary, optional parking."
                      ),
                  },
                  "workspaceDir": {
                      "type": "string",
                      "description": "Absolute path to the project repository root",
                  },
                  "stateDir": {
                      "type": "string",
                      "description": (
                          "Optional state directory inside workspaceDir"
                          " (defaults to .workflow/state)"
                      ),
                  },
              },
              "required": ["reportType", "payload"],
          },
      },
  ]
  return {"jsonrpc": "2.0", "id": request_id, "result": {"tools": tools}}


_SEARCH_REQUIRED_MF_TARGETS = frozenset({15, 20, 30, 40})
_SEARCH_REQUIRED_PHASE_LABELS = frozenset({
    "Target 15: archaeology",
    "Target 20: plan",
    "Target 30: tdd",
    "Target 40: review",
})


def _requires_search_query_for_phase(workflow_phase, mf_target):
  """Returns the matched phase label when T15-T40 requires a search query.

  Args:
    workflow_phase: Optional ``workflowPhase`` string argument.
    mf_target: Optional normalized integer ``mfTarget`` argument.

  Returns:
    Matched phase description string when ``mf_target`` or ``workflow_phase``
    targets ``T15``, ``T20``, ``T30``, or ``T40``, otherwise ``None``.
  """
  if mf_target in _SEARCH_REQUIRED_MF_TARGETS:
    return f"T{mf_target}"
  if isinstance(workflow_phase, str) and workflow_phase.strip():
    cleaned = workflow_phase.strip()
    if _normalize_workflow_phases is not None:
      normalized = _normalize_workflow_phases([cleaned], default_fallback=False)
      for phase_label in normalized:
        if phase_label in _SEARCH_REQUIRED_PHASE_LABELS:
          return phase_label
    lowered = cleaned.lower()
    for target_num in _SEARCH_REQUIRED_MF_TARGETS:
      if lowered in (f"t{target_num}", f"target {target_num}"):
        return cleaned
  return None


def _error_result(request_id, message):
  return {
      "jsonrpc": "2.0",
      "id": request_id,
      "result": {
          "isError": True,
          "content": [{"type": "text", "text": message}],
      },
  }


def _normalize_object_arg(raw_value, field_name):
  """Normalizes an optional dictionary or JSON-object string payload.

  Args:
    raw_value: Raw argument value (None, dict, JSON string, or invalid type).
    field_name: Human-readable parameter name for error messages.

  Returns:
    Tuple of (normalized_dict, error_message). On error, normalized_dict is
    None and error_message is a non-empty string.
  """
  if raw_value is None:
    return {}, None
  if isinstance(raw_value, dict):
    return raw_value, None
  if isinstance(raw_value, str):
    stripped = raw_value.strip()
    if not stripped:
      return {}, None
    try:
      parsed = json.loads(stripped)
    except (json.JSONDecodeError, ValueError, TypeError) as exc:
      return (
          None,
          f"Invalid '{field_name}': expected JSON object, got invalid JSON string ({exc}).",
      )
    if not isinstance(parsed, dict):
      return (
          None,
          f"Invalid '{field_name}': expected JSON object, got {type(parsed).__name__}.",
      )
    return parsed, None
  return (
      None,
      f"Invalid '{field_name}': expected JSON object, got {type(raw_value).__name__}.",
  )


def _parse_optional_positive_int_arg(arguments, field_name, default=None):
  """Validates an optional non-boolean positive integer argument."""
  raw = arguments.get(field_name)
  if raw is None:
    return default, None
  if isinstance(raw, bool) or not isinstance(raw, int) or raw < 1:
    return (
        None,
        f"Invalid '{field_name}' argument '{raw}'. Provide a positive integer >= 1.",
    )
  return raw, None


def _parse_optional_bool_arg(arguments, field_name):
  """Validates an optional boolean argument defaulting to False."""
  raw = arguments.get(field_name)
  if raw is None:
    return False, None
  if not isinstance(raw, bool):
    return None, f"Invalid '{field_name}' argument '{raw}'. Provide a boolean."
  return raw, None


def _handle_workflow_repo_tree(request_id, arguments):
  """Handles read-only workflow_repo_tree MCP calls for on-demand exploration."""
  ws = resolve_workspace_dir(arguments)
  if ws is None:
    return _error_result(
        request_id,
        "BLOCKED: Running inside plugin installation directory without a workspaceDir. "
        "Pass 'workspaceDir' with the absolute path to the Git repository.",
    )

  for removed_arg in ("threshold", "noLimit"):
    if removed_arg in arguments:
      return _error_result(
          request_id,
          f"Invalid argument '{removed_arg}': threshold triage was removed; "
          "use 'countOnly' and 'pathPrefix' for on-demand exploration.",
      )

  raw_prefix = arguments.get("pathPrefix")
  if raw_prefix is None:
    path_prefix = ""
  elif isinstance(raw_prefix, str):
    path_prefix = raw_prefix
  else:
    return _error_result(
        request_id,
        f"Invalid 'pathPrefix' argument '{raw_prefix}'. Provide a string.",
    )

  approved_limit, err = _parse_optional_positive_int_arg(
      arguments, "approvedLimit", default=None
  )
  if err is not None:
    return _error_result(request_id, err)

  count_only, err = _parse_optional_bool_arg(arguments, "countOnly")
  if err is not None:
    return _error_result(request_id, err)

  if count_only and approved_limit is not None:
    return _error_result(
        request_id,
        "Invalid arguments: 'countOnly' cannot be combined with 'approvedLimit'.",
    )

  try:
    index = RepoTreeCollector(ws).collect(prefix=path_prefix)
  except RepoTreeError as exc:
    return _error_result(request_id, str(exc))

  payload = index.to_dict(
      approved_limit=approved_limit,
      count_only=count_only,
  )
  return {
      "jsonrpc": "2.0",
      "id": request_id,
      "result": {
          "content": [{
              "type": "text",
              "text": json.dumps(payload, indent=2),
          }]
      },
  }


def _handle_workflow_repo_grep(request_id, arguments):
  """Handles read-only workflow_repo_grep MCP calls for targeted search."""
  ws = resolve_workspace_dir(arguments)
  if ws is None:
    return _error_result(
        request_id,
        "BLOCKED: Running inside plugin installation directory without a workspaceDir. "
        "Pass 'workspaceDir' with the absolute path to the Git repository.",
    )

  pattern = arguments.get("pattern")
  if not isinstance(pattern, str) or not pattern:
    return _error_result(
        request_id,
        "Invalid 'pattern' argument. Provide a non-empty search pattern string.",
    )

  raw_prefix = arguments.get("pathPrefix")
  if raw_prefix is None:
    path_prefix = ""
  elif isinstance(raw_prefix, str):
    path_prefix = raw_prefix
  else:
    return _error_result(
        request_id,
        f"Invalid 'pathPrefix' argument '{raw_prefix}'. Provide a string.",
    )

  raw_paths = arguments.get("paths")
  if raw_paths is None:
    paths = []
  elif isinstance(raw_paths, list) and all(isinstance(p, str) for p in raw_paths):
    paths = raw_paths
  else:
    return _error_result(
        request_id,
        "Invalid 'paths' argument. Provide a list of repository-relative path strings.",
    )

  fixed_strings, err = _parse_optional_bool_arg(arguments, "fixedStrings")
  if err is not None:
    return _error_result(request_id, err)

  ignore_case, err = _parse_optional_bool_arg(arguments, "ignoreCase")
  if err is not None:
    return _error_result(request_id, err)

  files_only, err = _parse_optional_bool_arg(arguments, "filesOnly")
  if err is not None:
    return _error_result(request_id, err)

  count_only, err = _parse_optional_bool_arg(arguments, "countOnly")
  if err is not None:
    return _error_result(request_id, err)

  approved_limit, err = _parse_optional_positive_int_arg(
      arguments, "approvedLimit", default=None
  )
  if err is not None:
    return _error_result(request_id, err)

  timeout_seconds, err = _parse_optional_positive_int_arg(
      arguments, "timeoutSeconds", default=DEFAULT_GREP_TIMEOUT_SECONDS
  )
  if err is not None:
    return _error_result(request_id, err)

  if files_only and count_only:
    return _error_result(
        request_id,
        "Invalid arguments: 'filesOnly' cannot be combined with 'countOnly'.",
    )
  if count_only and approved_limit is not None:
    return _error_result(
        request_id,
        "Invalid arguments: 'countOnly' cannot be combined with 'approvedLimit'.",
    )

  try:
    result = run_repo_grep_query(
        ws,
        pattern=pattern,
        path_prefix=path_prefix,
        paths=paths,
        fixed_strings=fixed_strings,
        ignore_case=ignore_case,
        files_only=files_only,
        count_only=count_only,
        timeout_seconds=timeout_seconds,
    )
    payload = result.to_dict(approved_limit=approved_limit)
  except (RepoGrepError, ValueError) as exc:
    return _error_result(request_id, str(exc))

  return {
      "jsonrpc": "2.0",
      "id": request_id,
      "result": {
          "content": [{
              "type": "text",
              "text": json.dumps(payload, indent=2),
          }]
      },
  }


def _handle_workflow_git_ancestry(request_id, arguments):
  """Handles read-only workflow_git_ancestry MCP calls with strict bounds."""
  ws = resolve_workspace_dir(arguments)
  if ws is None:
    return _error_result(
        request_id,
        "BLOCKED: Running inside plugin installation directory without a workspaceDir. "
        "Pass 'workspaceDir' with the absolute path to the Git repository.",
    )

  raw_paths = arguments.get("paths")
  if raw_paths is None:
    paths = []
  elif isinstance(raw_paths, list) and all(isinstance(p, str) for p in raw_paths):
    paths = raw_paths
  else:
    return _error_result(
        request_id,
        "Invalid 'paths' argument. Provide a list of repository-relative path strings.",
    )

  raw_mode = arguments.get("mode")
  if raw_mode is None:
    mode = "oneline"
  elif isinstance(raw_mode, str) and raw_mode.strip() in VALID_ANCESTRY_MODES:
    mode = raw_mode.strip()
  else:
    return _error_result(
        request_id,
        f"Invalid 'mode' argument '{raw_mode}'. Provide one of {list(VALID_ANCESTRY_MODES)}.",
    )

  limit, err = _parse_optional_positive_int_arg(arguments, "limit", default=None)
  if err is not None:
    return _error_result(request_id, err)

  max_patch_bytes, err = _parse_optional_positive_int_arg(
      arguments, "maxPatchBytes", default=DEFAULT_MAX_PATCH_BYTES
  )
  if err is not None:
    return _error_result(request_id, err)

  timeout_seconds, err = _parse_optional_positive_int_arg(
      arguments, "timeoutSeconds", default=DEFAULT_TIMEOUT_SECONDS
  )
  if err is not None:
    return _error_result(request_id, err)

  try:
    result = run_git_ancestry_query(
        ws,
        paths=paths,
        mode=mode,
        limit=limit,
        max_patch_bytes=max_patch_bytes,
        timeout_seconds=timeout_seconds,
    )
  except (GitAncestryError, ValueError) as exc:
    return _error_result(request_id, str(exc))

  return {
      "jsonrpc": "2.0",
      "id": request_id,
      "result": {
          "content": [{
              "type": "text",
              "text": json.dumps(result.to_dict(), indent=2),
          }]
      },
  }


def _resolve_confined_state_dir(workspace_dir, raw_state_dir):
  """Resolves and verifies that state_dir stays strictly inside workspace_dir.

  Args:
    workspace_dir: Resolved project workspace root directory.
    raw_state_dir: Optional relative or absolute stateDir argument.

  Returns:
    Tuple of ``(resolved_state_dir, error_message)``. On path traversal or
    symlink escape outside ``workspace_dir``, returns ``(None, error_str)``.
  """
  if raw_state_dir is None:
    candidate = safe_abspath(
        os.path.join(".workflow", "state"), base_dir=workspace_dir
    )
  elif isinstance(raw_state_dir, str) and raw_state_dir.strip():
    cleaned = raw_state_dir.strip()
    candidate = (
        safe_abspath(cleaned)
        if os.path.isabs(cleaned)
        else safe_abspath(cleaned, base_dir=workspace_dir)
    )
  else:
    return None, "Invalid 'stateDir' argument. Provide a non-empty path string."

  abs_ws = safe_abspath(workspace_dir)
  real_ws = os.path.realpath(abs_ws) if os.path.isabs(abs_ws) else abs_ws
  real_candidate = (
      os.path.realpath(candidate) if os.path.isabs(candidate) else candidate
  )
  try:
    if (
        os.path.commonpath([abs_ws, candidate]) != abs_ws
        or os.path.commonpath([real_ws, real_candidate]) != real_ws
    ):
      return (
          None,
          f"BLOCKED: stateDir '{raw_state_dir}' escapes workspaceDir '{workspace_dir}'.",
      )
  except ValueError:
    return (
        None,
        f"BLOCKED: stateDir '{raw_state_dir}' escapes workspaceDir '{workspace_dir}'.",
    )
  return real_candidate, None


def _resolve_mcp_breadcrumbs(
    target, ws="", state_dir="", subprojects=None
):
  """Resolves PLUGIN_ROOT-anchored reference manual breadcrumbs for MCP tools."""
  critic_mode = None
  pack_critic_rubrics = ()
  if target == "T40":
    ctx = PathContext(workspace_dir=ws or None, plugin_root=_REPO_ROOT)
    cfg = resolve_workflow_config(context=ctx)
    critic_mode = extract_critic_mode(cfg)
    if ws and os.path.isdir(ws):
      try:
        from lib.packs.manifest import PackValidationError
        from lib.packs.mounting import resolve_active_pack_critic_rubrics

        pack_critic_rubrics = resolve_active_pack_critic_rubrics(
            workspace_dir=ws,
            state_dir=state_dir or None,
            config=cfg,
            plugin_root=_REPO_ROOT,
            phase="diff",
        )
      except (PackValidationError, OSError, ValueError):
        pack_critic_rubrics = ()

  detected_languages = []
  if subprojects is not None:
    detected_languages = [
        str(item) for item in subprojects if isinstance(item, str)
    ]
  elif target == "T15" and state_dir and os.path.isdir(state_dir):
    arch = load_json_report(state_dir, CANONICAL_REPORT_FILENAMES["archaeology"])
    if isinstance(arch, dict) and isinstance(arch.get("subprojects"), list):
      detected_languages = [
          str(item) for item in arch["subprojects"] if isinstance(item, str)
      ]

  return resolve_target_breadcrumbs(
      target,
      plugin_root=_REPO_ROOT,
      critic_mode=critic_mode,
      detected_languages=detected_languages,
      pack_critic_rubrics=pack_critic_rubrics,
  )


def _handle_workflow_submit_report(request_id, arguments):
  """Handles workflow_submit_report MCP calls with workspace containment."""
  ws = resolve_workspace_dir(arguments)
  if ws is None:
    return _error_result(
        request_id,
        "BLOCKED: Running inside plugin installation directory without a workspaceDir. "
        "Pass 'workspaceDir' with the absolute path to the project repository.",
    )

  state_dir, state_err = _resolve_confined_state_dir(
      ws, arguments.get("stateDir")
  )
  if state_err is not None or state_dir is None:
    return _error_result(request_id, state_err or "Invalid stateDir.")

  report_type = arguments.get("reportType")
  if not isinstance(report_type, str) or not report_type.strip():
    supported = ", ".join(DEFAULT_REPORT_REGISTRY.supported_types())
    return _error_result(
        request_id,
        f"Missing or invalid 'reportType'. Supported types: {supported}.",
    )

  if arguments.get("payload") is None:
    return _error_result(
        request_id,
        "Missing required argument 'payload'. Provide a JSON object.",
    )
  payload, payload_err = _normalize_object_arg(
      arguments.get("payload"), "payload"
  )
  if payload_err is not None or payload is None:
    return _error_result(request_id, payload_err or "Invalid payload.")

  clean_report_type = report_type.strip()
  result = StateReportStore(state_dir).submit(clean_report_type, payload)
  if not result.ok:
    return _error_result(
        request_id,
        "Report validation failed: " + "; ".join(result.errors),
    )

  response_payload = result.to_dict()
  if clean_report_type == "archaeology":
    raw_subprojects = payload.get("subprojects")
    subprojects = raw_subprojects if isinstance(raw_subprojects, list) else []
    bc = _resolve_mcp_breadcrumbs(
        "T15", ws=ws, state_dir=state_dir, subprojects=subprojects
    )
    response_payload.update(bc.to_dict(include_polyglot=True))

  return {
      "jsonrpc": "2.0",
      "id": request_id,
      "result": {
          "content": [{
              "type": "text",
              "text": json.dumps(response_payload, indent=2),
          }]
      },
  }


def _empty_reports_summary():
  """Returns an empty canonical stage reports presence mapping."""
  return {
      report_type: {"present": False}
      for report_type in CANONICAL_REPORT_FILENAMES
  }


def _summarize_ticket_json(state_dir):
  """Extracts a compact ticket summary dictionary from ``10_ticket.json``."""
  data = load_json_report(state_dir, TICKET_JSON_FILENAME)
  if data is None:
    return None
  ticket_id = str(data.get("ticket_id") or data.get("ticketId") or "").strip()
  summary = {"ticketId": ticket_id}
  for src_key, dst_key in (
      ("title", "title"),
      ("url", "url"),
      ("branch", "branch"),
  ):
    val = data.get(src_key)
    if isinstance(val, str) and val.strip():
      summary[dst_key] = val.strip()
  if not ticket_id and len(summary) == 1:
    return None
  return summary


def _summarize_canonical_reports(state_dir):
  """Summarizes canonical JSON stage reports without reading Markdown views."""
  summaries = _empty_reports_summary()

  arch = load_json_report(state_dir, CANONICAL_REPORT_FILENAMES["archaeology"])
  if arch is not None:
    subprojects = arch.get("subprojects")
    summaries["archaeology"] = {
        "present": True,
        "ticketId": str(arch.get("ticket_id") or "").strip(),
        "hostingMode": str(arch.get("hosting_mode") or "").strip(),
        "subprojects": list(subprojects) if isinstance(subprojects, list) else [],
    }

  tdd = load_json_report(state_dir, CANONICAL_REPORT_FILENAMES["tdd_report"])
  if tdd is not None:
    changed = tdd.get("changed_files")
    cmds = tdd.get("test_commands_run")
    summaries["tdd_report"] = {
        "present": True,
        "ticketId": str(tdd.get("ticket_id") or "").strip(),
        "changedFilesCount": len(changed) if isinstance(changed, list) else 0,
        "testCommandsCount": len(cmds) if isinstance(cmds, list) else 0,
        "summary": str(tdd.get("summary") or "").strip(),
    }

  critic = load_json_report(
      state_dir, CANONICAL_REPORT_FILENAMES["critic_review"]
  )
  if critic is not None:
    raw_round = critic.get("round")
    blockers = critic.get("blockers")
    nbos = critic.get("non_blocking_observations")
    summaries["critic_review"] = {
        "present": True,
        "round": (
            raw_round
            if isinstance(raw_round, int) and not isinstance(raw_round, bool)
            else None
        ),
        "verdict": str(critic.get("verdict") or "").strip(),
        "blockersCount": len(blockers) if isinstance(blockers, list) else 0,
        "nboCount": len(nbos) if isinstance(nbos, list) else 0,
    }
    raw_audit_scope = critic.get("auditScope")
    if isinstance(raw_audit_scope, str) and raw_audit_scope.strip():
      summaries["critic_review"]["auditScope"] = raw_audit_scope.strip().lower()

  triage = load_json_report(state_dir, CANONICAL_REPORT_FILENAMES["bot_triage"])
  if triage is not None:
    raw_pr = triage.get("pr_number")
    summaries["bot_triage"] = {
        "present": True,
        "hostingMode": str(triage.get("hosting_mode") or "").strip(),
        "prNumber": (
            raw_pr
            if isinstance(raw_pr, int) and not isinstance(raw_pr, bool)
            else None
        ),
        "ciStatus": str(triage.get("ci_status") or "").strip(),
        "readyToLand": triage.get("ready_to_land") is True,
        "sessionStatus": str(triage.get("session_status") or "").strip(),
    }

  return summaries


def _summarize_parking(parking):
  """Formats an active ``ParkingState`` record as a compact JSON dictionary."""
  if parking is None or not parking.parked:
    return None
  return {
      "parked": True,
      "statusLabel": format_parking_status_label(parking),
      "prNumber": parking.pr_number,
      "headBranch": parking.head_branch or "",
      "reason": parking.reason or "",
      "ciStatus": parking.ci_status or "",
      "approvalsCount": parking.approvals_count,
      "requiredApprovals": parking.required_approvals,
  }


def _summarize_main_sync(sync):
  """Formats ``inspect_main_sync`` output as a compact camelCase dictionary."""
  if not isinstance(sync, dict):
    return None
  return {
      "status": str(sync.get("status") or "NO_REMOTE"),
      "upstreamRef": str(sync.get("upstream_ref") or "origin/main"),
      "behindCount": int(sync.get("behind_count") or 0),
      "conflictingFiles": list(sync.get("conflicting_files") or []),
  }


def _summarize_pending_sync(sync_state):
  """Formats a persisted ``SyncCheckpointState`` as a compact dictionary."""
  if sync_state is None:
    return None
  return sync_state.summary_dict()


def _resolve_workspace_provider_modes(ws, state_dir):
  """Resolves decoupled ``(forgeMode, trackerMode)`` strings for ``workflow_get_state``.

  Uses configured ``forge`` and ``tracker`` settings first, then canonical JSON
  state (``15_archaeology_receipt.json`` and ``10_ticket.json``), and finally a
  fast read-only Git remote check without blocking on remote CLI network calls.

  Args:
    ws: Resolved workspace root directory path.
    state_dir: Resolved workflow state directory path.

  Returns:
    Tuple ``(forge_mode, tracker_mode)`` of lowercase provider identifiers.
  """
  ctx = PathContext(workspace_dir=ws, plugin_root=_REPO_ROOT)
  cfg = resolve_workflow_config(context=ctx)
  configured_forge = str(
      (cfg.get("forge") or {}).get("provider") or "auto"
  ).strip().lower()
  configured_tracker = str(
      (cfg.get("tracker") or {}).get("provider") or "auto"
  ).strip().lower()

  arch = (
      load_json_report(state_dir, CANONICAL_REPORT_FILENAMES["archaeology"])
      if state_dir and os.path.isdir(state_dir)
      else None
  )
  ticket_data = (
      load_json_report(state_dir, TICKET_JSON_FILENAME)
      if state_dir and os.path.isdir(state_dir)
      else None
  )

  if configured_forge and configured_forge != "auto":
    forge_mode = configured_forge
  elif isinstance(arch, dict) and str(arch.get("hosting_mode") or "").strip():
    forge_mode = str(arch["hosting_mode"]).strip().lower()
  elif ws and os.path.exists(os.path.join(ws, ".git")):
    try:
      proc = subprocess.run(
          ["git", "remote", "get-url", "origin"],
          cwd=ws,
          capture_output=True,
          text=True,
          check=False,
          timeout=3,
      )
      if proc.returncode == 0:
        forge_mode = detect_forge_from_remote_url(proc.stdout or "")
      else:
        forge_mode = "pure_git"
    except (subprocess.SubprocessError, OSError):
      forge_mode = "pure_git"
  else:
    forge_mode = "pure_git"

  if configured_tracker and configured_tracker != "auto":
    tracker_mode = configured_tracker
  elif (
      isinstance(ticket_data, dict)
      and str(ticket_data.get("source") or "").strip().lower()
      and get_tracker_provider_class(
          str(ticket_data["source"]).strip().lower()
      )
      is not None
  ):
    tracker_mode = str(ticket_data["source"]).strip().lower()
  else:
    try:
      tracker_mode = resolve_tracker_provider(
          repo_root=ws or ".",
          config=cfg,
          forge_provider=forge_mode,
      ).provider_name
    except ValueError:
      tracker_mode = "local"

  return forge_mode, tracker_mode


def _build_workflow_state_payload(ws, state_dir):
  """Builds the compact structured JSON payload returned by ``workflow_get_state``.

  Args:
    ws: Resolved workspace root directory path.
    state_dir: Resolved workflow state directory path.

  Returns:
    Compact JSON-serializable dictionary describing workspace workflow state.
  """
  forge_mode, tracker_mode = _resolve_workspace_provider_modes(ws, state_dir)
  if not os.path.isdir(state_dir):
    bc_t00 = _resolve_mcp_breadcrumbs("T00", ws=ws, state_dir=state_dir)
    return {
        "status": "MISSING_STATE_DIR",
        "stateDir": state_dir,
        "readyForIntake": True,
        "forgeMode": forge_mode,
        "trackerMode": tracker_mode,
        "active": None,
        "ticket": None,
        "approvals": ApprovalState().summary_dict(),
        "reports": _empty_reports_summary(),
        "parking": None,
        "pendingSync": None,
        "mainSync": None,
        "stateFiles": [],
        **bc_t00.to_dict(),
    }

  files = list_state_card_files(state_dir)
  active_record = ActiveStateStore(state_dir).load()
  active_dict = active_record.to_dict() if active_record is not None else None
  approvals_summary = ApprovalStateStore(state_dir).load().summary_dict()
  reports_summary = _summarize_canonical_reports(state_dir)
  ticket_summary = _summarize_ticket_json(state_dir)

  if not files and not is_ticket_active(state_dir):
    bc_t00 = _resolve_mcp_breadcrumbs("T00", ws=ws, state_dir=state_dir)
    return {
        "status": "CLEAN",
        "stateDir": state_dir,
        "readyForIntake": True,
        "forgeMode": forge_mode,
        "trackerMode": tracker_mode,
        "active": active_dict,
        "ticket": ticket_summary,
        "approvals": approvals_summary,
        "reports": reports_summary,
        "parking": None,
        "pendingSync": None,
        "mainSync": None,
        "stateFiles": [],
        **bc_t00.to_dict(),
    }

  if not is_ticket_active(state_dir):
    bc_t00 = _resolve_mcp_breadcrumbs("T00", ws=ws, state_dir=state_dir)
    terminal_status = (
        "CANCELED"
        if active_record is not None and active_record.is_canceled()
        else "COMPLETE"
    )
    return {
        "status": terminal_status,
        "stateDir": state_dir,
        "readyForIntake": True,
        "forgeMode": forge_mode,
        "trackerMode": tracker_mode,
        "active": active_dict,
        "ticket": ticket_summary,
        "approvals": approvals_summary,
        "reports": reports_summary,
        "parking": None,
        "pendingSync": None,
        "mainSync": None,
        "stateFiles": files,
        **bc_t00.to_dict(),
    }

  parking_summary = _summarize_parking(ParkingStateStore(state_dir).load())
  status = "PARKED" if parking_summary is not None else "ACTIVE"
  active_target = (
      active_record.target
      if active_record is not None and active_record.target
      else infer_current_target(state_dir)
  )
  bc_active = _resolve_mcp_breadcrumbs(
      active_target, ws=ws, state_dir=state_dir
  )
  return {
      "status": status,
      "stateDir": state_dir,
      "readyForIntake": False,
      "forgeMode": forge_mode,
      "trackerMode": tracker_mode,
      "active": active_dict,
      "ticket": ticket_summary,
      "approvals": approvals_summary,
      "reports": reports_summary,
      "parking": parking_summary,
      "pendingSync": _summarize_pending_sync(SyncStateStore(state_dir).load()),
      "mainSync": _summarize_main_sync(inspect_main_sync(ws)),
      "stateFiles": files,
      **bc_active.to_dict(),
  }


def handle_tools_call(request_id, tool_name, arguments):
  """Executes a named MCP tool call and returns a JSON-RPC 2.0 response.

  Args:
    request_id: Valid JSON-RPC 2.0 string or integer request identifier.
    tool_name: Registered MCP tool name.
    arguments: Optional dictionary or JSON-encoded object string of arguments.

  Returns:
    JSON-RPC 2.0 response dictionary correlated with request_id.
  """
  arguments, arg_err = _normalize_object_arg(arguments, "arguments")
  if arg_err is not None:
    return _error_result(request_id, arg_err)

  if tool_name == "workflow_get_state":
    ws = resolve_workspace_dir(arguments)
    if ws is None:
      return _error_result(
          request_id,
          "BLOCKED: Running inside plugin installation directory without a workspaceDir. "
          "Pass 'workspaceDir' with the absolute path to your project workspace.",
      )
    raw_state_dir = arguments.get("stateDir", ".workflow/state")
    state_dir = (
        raw_state_dir
        if os.path.isabs(raw_state_dir)
        else os.path.join(ws, raw_state_dir)
    )
    payload = _build_workflow_state_payload(ws, state_dir)
    return {
        "jsonrpc": "2.0",
        "id": request_id,
        "result": {
            "content": [{"type": "text", "text": json.dumps(payload, indent=2)}]
        },
    }

  elif tool_name == "workflow_advance_target":
    current = str(arguments.get("currentTarget") or "").strip()
    next_t = str(arguments.get("nextTarget") or "").strip()
    evidence, evidence_err = _normalize_object_arg(
        arguments.get("evidence"), "evidence"
    )
    if evidence_err is not None:
      return _error_result(request_id, evidence_err)

    ev = dict(evidence)
    ev.pop("allowInit", None)
    ev.pop("explicitFrom", None)
    transcript_path = (
        arguments.get("transcriptPath")
        or ev.get("transcriptPath")
        or ""
    ).strip()
    if transcript_path:
      ev["transcriptPath"] = transcript_path

    ws = ""
    state_dir = ""
    if arguments.get("workspaceDir") or arguments.get("stateDir"):
      resolved_ws = resolve_workspace_dir(arguments)
      if resolved_ws is None:
        return _error_result(
            request_id,
            "BLOCKED: Missing workspaceDir when running in plugin directory.",
        )
      ws = resolved_ws
      raw_state_dir = arguments.get("stateDir", ".workflow/state")
      state_dir = (
          raw_state_dir
          if os.path.isabs(raw_state_dir)
          else os.path.join(ws, raw_state_dir)
      )

    if state_dir and os.path.isfile(os.path.join(state_dir, "Makefile")):
      ok, msg = run_makefile_advance(
          current,
          next_t,
          evidence=ev,
          workspace_dir=ws,
          state_dir=state_dir,
      )
    else:
      ok, msg = advance_workflow_target(
          current,
          next_t,
          evidence=ev,
          workspace_dir=ws,
          state_dir=state_dir,
      )

    if not ok:
      return _error_result(request_id, msg)
    bc_next = _resolve_mcp_breadcrumbs(next_t, ws=ws, state_dir=state_dir)
    adv_payload = {
        "ok": True,
        "currentTarget": current,
        "nextTarget": next_t,
        "message": msg,
        **bc_next.to_dict(),
    }
    return {
        "jsonrpc": "2.0",
        "id": request_id,
        "result": {
            "content": [{"type": "text", "text": json.dumps(adv_payload, indent=2)}]
        },
    }

  elif tool_name == "workflow_verify_tree":
    expected = arguments.get("expectedApprovedTree", "").strip()
    ws = resolve_workspace_dir(arguments)
    if ws is None:
      return _error_result(
          request_id,
          "BLOCKED: Running inside plugin installation directory without a workspaceDir. "
          "Pass 'workspaceDir' with the path to the Git repository.",
      )
    try:
      res = subprocess.run(
          ["git", "write-tree"],
          cwd=ws,
          capture_output=True,
          text=True,
          check=True,
      )
      actual = res.stdout.strip()
      return {
          "jsonrpc": "2.0",
          "id": request_id,
          "result": {
              "content": [{
                  "type": "text",
                  "text": json.dumps({
                      "matched": actual == expected,
                      "actualTree": actual,
                      "expectedTree": expected,
                      "workspaceDir": ws,
                  }),
              }]
          },
      }
    except subprocess.CalledProcessError as exc:
      stderr = (exc.stderr or "").strip()
      return _error_result(
          request_id,
          f"git write-tree failed in '{ws}': {stderr}. Pass workspaceDir with"
          " the path to the Git repository.",
      )
    except Exception as exc:
      return _error_result(request_id, f"git write-tree error in '{ws}': {exc}")

  elif tool_name == "workflow_safety_check":
    cmd = arguments.get("commandLine", "")
    ws = resolve_workspace_dir(arguments)
    ctx = PathContext(workspace_dir=ws, plugin_root=_REPO_ROOT)
    cfg = resolve_workflow_config(context=ctx)
    is_safe, reason = evaluate_database_safety(cmd, cfg.get("database"))
    state_dir = None
    if is_safe:
      explicit_ws = arguments.get("workspaceDir")
      state_dir = (
          os.path.join(ws, ".workflow", "state")
          if ws and (explicit_ws or not is_plugin_dir(ws))
          else None
      )
      git_safe, git_reason = evaluate_git_safety(cmd, state_dir=state_dir)
      if not git_safe:
        is_safe, reason = False, git_reason
      elif reason == "OK" and git_reason != "OK":
        reason = git_reason
    if is_safe:
      output_limit_mode = cfg.get("guards", {}).get(
          "outputLimitMode", "approve"
      )
      limit_dec, limit_reason = evaluate_output_limit_safety(
          cmd, mode=output_limit_mode
      )
      if limit_dec == "deny":
        is_safe, reason = False, limit_reason
      elif limit_dec == "force_ask" and reason == "OK":
        reason = limit_reason
    if is_safe:
      inline_script_mode = cfg.get("guards", {}).get(
          "inlineScriptMode", "deny"
      )
      inline_dec, inline_reason = evaluate_inline_script_safety(
          cmd, mode=inline_script_mode
      )
      if inline_dec == "deny":
        is_safe, reason = False, inline_reason
      elif inline_dec == "warn" and reason == "OK":
        reason = inline_reason
    if is_safe:
      large_diff_max = cfg.get("guards", {}).get(
          "largeDiffMaxLines", DEFAULT_GUARDS_LARGE_DIFF_MAX_LINES
      )
      diff_dec, diff_reason = evaluate_large_diff_safety(
          cmd,
          workspace_paths=[ws] if ws else None,
          state_dir=state_dir,
          max_lines=large_diff_max,
      )
      if diff_dec == "deny":
        is_safe, reason = False, diff_reason
    return {
        "jsonrpc": "2.0",
        "id": request_id,
        "result": {
            "content": [
                {
                    "type": "text",
                    "text": json.dumps({"safe": is_safe, "reason": reason}),
                }
            ]
        },
    }

  elif tool_name == "workflow_get_config":
    ws = resolve_workspace_dir(arguments)
    ctx = PathContext(workspace_dir=ws, plugin_root=_REPO_ROOT)
    cfg = resolve_workflow_config(context=ctx)
    return {
        "jsonrpc": "2.0",
        "id": request_id,
        "result": {
            "content": [{
                "type": "text",
                "text": json.dumps(cfg, indent=2),
            }]
        },
    }

  elif tool_name == "workflow_poll_ci":
    pr_num = arguments.get("prNumber", 0)
    ws = resolve_workspace_dir(arguments)
    if ws is None:
      return _error_result(
          request_id,
          "BLOCKED: Running inside plugin installation directory without a workspaceDir. "
          "Pass 'workspaceDir' with the path to the Git repository.",
      )
    q_sec = arguments.get("quiescenceSeconds")
    p_sec = arguments.get("pollIntervalSeconds")
    for field_name, field_val, min_val, hint in (
        (
            "quiescenceSeconds",
            q_sec,
            0,
            "Provide an integer >= 0 (0 disables quiescence wait).",
        ),
        ("pollIntervalSeconds", p_sec, 1, "Provide an integer >= 1."),
    ):
      if field_val is not None and (
          isinstance(field_val, bool)
          or not isinstance(field_val, int)
          or field_val < min_val
      ):
        return _error_result(
            request_id,
            f"Invalid '{field_name}' argument '{field_val}'. {hint}",
        )
    max_wait = arguments.get("maxWaitSeconds", 600)
    raw_expected_branch = arguments.get("expectedBranch")
    if raw_expected_branch is not None and not isinstance(
        raw_expected_branch, str
    ):
      return _error_result(
          request_id,
          f"Invalid 'expectedBranch' argument '{raw_expected_branch}'. Provide a string.",
      )
    ctx = PathContext(workspace_dir=ws, plugin_root=_REPO_ROOT)
    res = poll_ci_status(
        pr_number=pr_num,
        ws=ws,
        quiescence_sec=q_sec,
        poll_interval_sec=p_sec,
        max_wait_sec=max_wait,
        expected_branch=raw_expected_branch,
        context=ctx,
    )
    poll_state_dir = os.path.join(ws, ".workflow", "state")
    if os.path.isdir(poll_state_dir) and ApprovalStateStore(
        poll_state_dir
    ).load().has_armed_autopilot():
      halt_reason = check_poll_ci_autopilot_halt(poll_state_dir, res)
      if halt_reason is not None and isinstance(res, dict):
        res = {
            **res,
            "autopilotDisarmed": True,
            "autopilotDisarmedReason": halt_reason,
        }
    return {
        "jsonrpc": "2.0",
        "id": request_id,
        "result": {
            "content": [{
                "type": "text",
                "text": json.dumps(res, indent=2),
            }]
        },
    }

  elif tool_name == "workflow_query_scars":
    query = (arguments.get("query") or "").strip()
    category = arguments.get("category")
    language = arguments.get("language")
    source = arguments.get("source")
    framework = arguments.get("framework")
    application = arguments.get("application")
    if application is not None and not isinstance(application, str):
      return _error_result(
          request_id,
          f"Invalid 'application' argument '{application}'. Provide a lowercase application slug string (e.g. 'blender').",
      )
    diagnostic_code = arguments.get("diagnosticCode") or arguments.get(
        "diagnostic_code"
    )
    workflow_phase = arguments.get("workflowPhase") or arguments.get(
        "workflow_phase"
    )
    mf_target_raw = arguments.get("mfTarget")
    if mf_target_raw is None:
      mf_target_raw = arguments.get("mf_target")
    mf_target = None
    if mf_target_raw is not None and mf_target_raw != "":
      if isinstance(mf_target_raw, bool):
        return _error_result(
            request_id,
            f"Invalid 'mfTarget' argument '{mf_target_raw}'. Provide an integer workflow target (e.g. 15, 20, 30).",
        )
      try:
        mf_target = int(mf_target_raw)
      except (ValueError, TypeError):
        return _error_result(
            request_id,
            f"Invalid 'mfTarget' argument '{mf_target_raw}'. Provide an integer workflow target (e.g. 15, 20, 30).",
        )
    if "excludeCategories" in arguments:
      exclude_categories_raw = arguments.get("excludeCategories")
    elif "exclude_categories" in arguments:
      exclude_categories_raw = arguments.get("exclude_categories")
    else:
      exclude_categories_raw = None
    exclude_categories = None
    if exclude_categories_raw is not None:
      if not isinstance(exclude_categories_raw, list) or any(
          not isinstance(item, str) for item in exclude_categories_raw
      ):
        return _error_result(
            request_id,
            "Invalid 'excludeCategories' argument. Provide a list of category"
            " strings (for example ['WORKFLOW'] or ['PROC', 'GIT']).",
        )
      exclude_categories = [
          item.strip() for item in exclude_categories_raw if item.strip()
      ]
    if "includeDormant" in arguments:
      include_dormant_raw = arguments.get("includeDormant")
    elif "include_dormant" in arguments:
      include_dormant_raw = arguments.get("include_dormant")
    else:
      include_dormant_raw = None
    if include_dormant_raw is None:
      include_dormant = None
    elif isinstance(include_dormant_raw, bool):
      include_dormant = include_dormant_raw
    else:
      return _error_result(
          request_id,
          f"Invalid 'includeDormant' argument '{include_dormant_raw}'. Provide a boolean.",
      )

    if "includeMetadata" in arguments:
      include_metadata_raw = arguments.get("includeMetadata")
    elif "include_metadata" in arguments:
      include_metadata_raw = arguments.get("include_metadata")
    else:
      include_metadata_raw = None
    if include_metadata_raw is None:
      include_metadata = False
    elif isinstance(include_metadata_raw, bool):
      include_metadata = include_metadata_raw
    else:
      return _error_result(
          request_id,
          f"Invalid 'includeMetadata' argument '{include_metadata_raw}'. Provide a boolean.",
      )

    lifecycle_raw = arguments.get("lifecycle")
    lifecycle = None
    if lifecycle_raw is not None:
      if not isinstance(lifecycle_raw, str):
        return _error_result(
            request_id,
            f"Invalid 'lifecycle' argument '{lifecycle_raw}'. Expected one of: {', '.join(VALID_QUERY_LIFECYCLES)}.",
        )
      lifecycle_trimmed = lifecycle_raw.strip()
      if lifecycle_trimmed:
        if normalize_lifecycle is not None:
          try:
            lifecycle = normalize_lifecycle(lifecycle_trimmed, allow_all=True)
          except ValueError as exc:
            return _error_result(request_id, str(exc))
        else:
          lifecycle = lifecycle_trimmed.lower()
          if lifecycle not in VALID_QUERY_LIFECYCLES:
            return _error_result(
                request_id,
                f"Invalid lifecycle '{lifecycle_raw}'. Expected one of: {', '.join(VALID_QUERY_LIFECYCLES)}.",
            )

    if (
        not query
        and not any(
            val
            for val in (
                category,
                language,
                source,
                framework,
                application,
                diagnostic_code,
                workflow_phase,
            )
        )
        and mf_target is None
        and not exclude_categories
        and lifecycle is None
    ):
      return _error_result(
          request_id,
          "Missing required argument 'query' or filter. Provide a search query"
          " or at least one filter (category, language, source, framework,"
          " application, diagnosticCode, workflowPhase, mfTarget).",
      )

    required_phase = _requires_search_query_for_phase(
        workflow_phase, mf_target
    )
    if (
        required_phase is not None
        and not query
        and not (isinstance(diagnostic_code, str) and diagnostic_code.strip())
    ):
      return _error_result(
          request_id,
          f"Missing required argument 'query' (or 'diagnosticCode') for"
          f" workflow phase '{required_phase}'. Provide task-specific FTS5"
          " search keywords (for example 'sqlite locking', 'event loop', or"
          " 'cache invalidation') instead of an unfiltered phase scan.",
      )

    ws = resolve_workspace_dir(arguments)
    if resolve_scars_db_path is None or query_scars is None:
      return _error_result(
          request_id,
          "Scars query engine is unavailable. Ensure lib/scars/db.py is present.",
      )

    ctx = PathContext(workspace_dir=ws, plugin_root=_REPO_ROOT)
    cfg = resolve_workflow_config(context=ctx)
    configured_limit = (
        resolve_scar_query_limit(cfg)
        if resolve_scar_query_limit is not None
        else DEFAULT_SCAR_QUERY_LIMIT
    )
    configured_include_dormant = (
        resolve_scar_include_dormant(cfg)
        if resolve_scar_include_dormant is not None
        else DEFAULT_SCAR_INCLUDE_DORMANT
    )
    effective_include_dormant = (
        include_dormant
        if include_dormant is not None
        else configured_include_dormant
    )
    if "limit" not in arguments:
      limit = configured_limit
    else:
      limit = parse_scar_query_limit(arguments.get("limit"), configured_limit)

    explicit_db = arguments.get("dbPath") or arguments.get("db_path")
    explicit_abs = None
    if explicit_db:
      explicit_abs = safe_abspath(
          os.path.expanduser(explicit_db), base_dir=ws
      )
      if not os.path.isfile(explicit_abs):
        return {
            "jsonrpc": "2.0",
            "id": request_id,
            "result": {
                "content": [{
                    "type": "text",
                    "text": json.dumps({
                        "status": "UNINITIALIZED",
                        "message": (
                            f"Scars database not found at '{explicit_abs}'. "
                            "Bundled registry database is missing from skill package. "
                            "Reinstall makeflow plugin or run 'make sync-scars' (maintainer) to generate."
                        ),
                        "scars": [],
                    }, separators=(",", ":")),
                }]
            },
        }
      db_paths = [explicit_abs]
    else:
      phase_lower = str(workflow_phase or "").strip().lower()
      scope_phase = (
          "plan"
          if (
              mf_target in (15, 20)
              or any(tok in phase_lower for tok in ("15", "20", "archaeology", "plan"))
          )
          else "auto"
      )
      target_langs = (language,) if language else None
      target_apps = (
          (application.strip().lower(),)
          if isinstance(application, str) and application.strip()
          else None
      )
      try:
        db_paths = (
            resolve_scars_db_paths(
                db_path=None,
                config=cfg,
                context=ctx,
                scope_phase=scope_phase,
                target_languages=target_langs,
                target_applications=target_apps,
            )
            if resolve_scars_db_paths is not None
            else []
        )
      except ValueError as exc:
        return _error_result(request_id, str(exc))

    if not db_paths:
      fallback_path = resolve_scars_db_path(
          db_path=explicit_db,
          context=ctx,
      )
      return {
          "jsonrpc": "2.0",
          "id": request_id,
          "result": {
              "content": [{
                  "type": "text",
                  "text": json.dumps({
                      "status": "UNINITIALIZED",
                      "message": (
                          f"Scars database not found at '{fallback_path}'. "
                          "Bundled registry database is missing from skill package. "
                          "Reinstall makeflow plugin or run 'make sync-scars' (maintainer) to generate."
                      ),
                      "scars": [],
                  }, separators=(",", ":")),
              }]
          },
      }

    has_explicit_ws = bool(
        arguments.get("workspaceDir") or arguments.get("workspace_dir")
    )
    if ws and not explicit_db and (has_explicit_ws or not is_plugin_dir(ws)):
      state_dir = os.path.join(ws, ".workflow", "state")
    else:
      state_dir = None
    session_key = (
        f"explicit:{explicit_abs}"
        if explicit_abs
        else f"ws:{ws or ''}"
    )
    loaded_ids = (
        load_session_scars(state_dir=state_dir, session_key=session_key)
        if load_session_scars is not None
        else set()
    )
    refresh_loaded = bool(
        arguments.get("refreshLoaded") or arguments.get("refresh_loaded")
    )

    missing_enforcers = ()
    format_install_fn = None
    is_checkout_fn = None
    if lifecycle in (None, "active"):
      try:
        from lib.optional_tools import (
            detect_missing_scar_enforcers as _detect_missing_enforcers,
            format_tool_install_instructions as _format_install,
            is_makeflow_checkout as _is_checkout,
        )

        missing_enforcers = _detect_missing_enforcers(repo_root=ws)
        format_install_fn = _format_install
        is_checkout_fn = _is_checkout
      except ImportError:
        missing_enforcers = ()

    query_limit = None if limit is None else (limit + len(loaded_ids))
    raw_results = query_scars(
        db_path=db_paths,
        query=query,
        category=category,
        language=language,
        limit=query_limit,
        source=source,
        framework=framework,
        application=application,
        diagnostic_code=diagnostic_code,
        workflow_phase=workflow_phase,
        mf_target=mf_target,
        exclude_categories=exclude_categories,
        include_dormant=effective_include_dormant,
        lifecycle=lifecycle,
        missing_enforcers=missing_enforcers,
    )

    if not raw_results:
      all_empty = True
      for p_db in db_paths:
        conn = None
        try:
          conn = sqlite3.connect(p_db)
          cur = conn.cursor()
          cur.execute("SELECT COUNT(*) FROM scars")
          row = cur.fetchone()
          if row and row[0] > 0:
            all_empty = False
            break
        except sqlite3.Error:
          pass
        finally:
          if conn:
            conn.close()

      if all_empty:
        empty_target = db_paths[0] if db_paths else ""
        return {
            "jsonrpc": "2.0",
            "id": request_id,
            "result": {
                "content": [{
                    "type": "text",
                    "text": json.dumps({
                        "status": "EMPTY",
                        "message": (
                            f"Scars database at '{empty_target}' contains 0 scars. "
                            "Bundled registry database is unpopulated. "
                            "Run 'make sync-scars' (maintainer) to rebuild."
                        ),
                        "scars": [],
                    }, separators=(",", ":")),
                }]
            },
        }

    if partition_session_scars is not None:
      scars_out, already_loaded_out, updated_loaded = partition_session_scars(
          raw_results,
          loaded_ids,
          limit=limit,
          refresh_loaded=refresh_loaded,
      )
      if save_session_scars is not None:
        save_session_scars(
            updated_loaded, state_dir=state_dir, session_key=session_key
        )
    else:
      scars_out = (
          list(raw_results) if limit is None else raw_results[: max(1, limit)]
      )
      already_loaded_out = []

    formatted_scars = []
    for entry in scars_out:
      if isinstance(entry, dict) and entry.get("alreadyLoaded") is True:
        formatted_scars.append(
            format_mcp_scar_reminder(entry, include_metadata=include_metadata)
            if format_mcp_scar_reminder is not None
            else entry
        )
      else:
        formatted_scars.append(
            format_mcp_scar(entry, include_metadata=include_metadata)
            if format_mcp_scar is not None
            else entry
        )

    formatted_already_loaded = [
        format_mcp_scar_reminder(rem, include_metadata=include_metadata)
        if format_mcp_scar_reminder is not None
        else rem
        for rem in already_loaded_out
    ]

    if not explicit_db:
      _record_standalone_application_mcp_exposures(
          db_paths=db_paths,
          returned_entries=list(scars_out) + list(already_loaded_out),
          workspace_dir=ws,
          state_dir=state_dir,
      )

    response_payload = {
        "status": "OK",
        "totalResults": len(formatted_scars),
        "scars": formatted_scars,
        "alreadyLoaded": formatted_already_loaded,
    }
    if missing_enforcers:
      returned_ids = {
          row.get("id")
          for row in (scars_out + already_loaded_out)
          if isinstance(row, dict) and row.get("id")
      }
      fallback_enforcers = sorted({
          enf
          for row in raw_results
          if row.get("id") in returned_ids
          and str(row.get("lifecycle") or "").strip().lower() == "automated"
          for enf in missing_enforcers
          if str(row.get("enforced_by") or "").strip().lower().startswith(f"{enf}:")
      })
      if fallback_enforcers:
        checkout_flag = bool(is_checkout_fn(ws)) if is_checkout_fn else False
        response_payload["warnings"] = [
            (
                f"{enf} is not installed; {enf}-automated scars remain active "
                f"as prose in workflow_query_scars. Install {enf} ("
                f"{format_install_fn(enf, is_makeflow_checkout=checkout_flag) if format_install_fn else enf})."
            )
            for enf in fallback_enforcers
        ]
    if include_metadata:
      response_payload["searchedDatabases"] = db_paths

    return {
        "jsonrpc": "2.0",
        "id": request_id,
        "result": {
            "content": [{
                "type": "text",
                "text": json.dumps(response_payload, separators=(",", ":")),
            }]
        },
    }

  elif tool_name == "workflow_repo_tree":
    return _handle_workflow_repo_tree(request_id, arguments)

  elif tool_name == "workflow_repo_grep":
    return _handle_workflow_repo_grep(request_id, arguments)

  elif tool_name == "workflow_git_ancestry":
    return _handle_workflow_git_ancestry(request_id, arguments)

  elif tool_name == "workflow_submit_report":
    return _handle_workflow_submit_report(request_id, arguments)

  return {
      "jsonrpc": "2.0",
      "id": request_id,
      "error": {"code": -32601, "message": f"Method {tool_name} not found"},
  }


def _is_valid_request_id(request_id):
  """Checks whether request_id is a non-boolean integer or string."""
  if isinstance(request_id, bool):
    return False
  return isinstance(request_id, (int, str))


def _jsonrpc_error(request_id, code, message, data=None):
  """Builds a JSON-RPC 2.0 error response correlated with request_id."""
  err_obj = {"code": code, "message": message}
  if data is not None:
    err_obj["data"] = data
  return {
      "jsonrpc": "2.0",
      "id": request_id,
      "error": err_obj,
  }


def _extract_requested_protocol_version(req, params):
  """Extracts per-request MCP protocol version from params or top-level _meta."""
  params_meta = params.get("_meta") if isinstance(params, dict) else None
  if isinstance(params_meta, dict):
    version = params_meta.get(MCP_PROTOCOL_VERSION_META_KEY)
    if version is not None:
      return version
  req_meta = req.get("_meta") if isinstance(req, dict) else None
  if isinstance(req_meta, dict):
    return req_meta.get(MCP_PROTOCOL_VERSION_META_KEY)
  return None


def dispatch_jsonrpc_line(line, stderr=None, session=None):
  """Parses and dispatches a single JSON-RPC 2.0 line without null-id frames.

  Args:
    line: Raw single-line text read from standard input.
    stderr: Optional text stream for parse, framing, and internal diagnostics.
    session: Optional ``McpSessionState`` tracking stateful ``initialize``
      negotiation across requests.

  Returns:
    JSON-RPC 2.0 response dictionary for valid requests, or None for blank
    lines, notifications, malformed payloads, and invalid request identifiers.
  """
  err_stream = stderr if stderr is not None else sys.stderr
  active_session = session if session is not None else McpSessionState()
  if not line or not line.strip():
    return None

  try:
    req = json.loads(line)
  except (json.JSONDecodeError, ValueError, TypeError) as exc:
    err_stream.write(f"[makeflow-mcp] Invalid JSON frame ignored: {exc}\n")
    err_stream.flush()
    return None

  if not isinstance(req, dict):
    err_stream.write(
        f"[makeflow-mcp] Non-object JSON-RPC frame ignored: {type(req).__name__}\n"
    )
    err_stream.flush()
    return None

  method = req.get("method")
  if isinstance(method, str) and method.startswith("notifications/"):
    return None

  if "id" not in req:
    return None

  req_id = req.get("id")
  if req_id is None:
    err_stream.write("[makeflow-mcp] Null request id ignored\n")
    err_stream.flush()
    return None

  if not _is_valid_request_id(req_id):
    err_stream.write(
        f"[makeflow-mcp] Invalid request id type ignored: {type(req_id).__name__}\n"
    )
    err_stream.flush()
    return None

  if not isinstance(method, str) or not method.strip():
    return _jsonrpc_error(
        req_id, -32600, "Invalid Request: method must be a non-empty string"
    )

  try:
    raw_params = req.get("params", {})
    if raw_params is None:
      params = {}
    elif not isinstance(raw_params, dict):
      return _jsonrpc_error(
          req_id, -32602, "Invalid params: expected JSON object"
      )
    else:
      params = raw_params

    if method == "server/discover":
      return handle_server_discover(req_id)

    if method == "initialize":
      init_resp = handle_initialize(req_id, params)
      negotiated_ver = init_resp.get("result", {}).get("protocolVersion")
      if isinstance(negotiated_ver, str):
        active_session.record_initialize(negotiated_ver)
      return init_resp

    requested_version = _extract_requested_protocol_version(req, params)
    if requested_version is not None and (
        not isinstance(requested_version, str)
        or requested_version not in SUPPORTED_PROTOCOL_VERSIONS
    ):
      return _jsonrpc_error(
          req_id,
          UNSUPPORTED_PROTOCOL_VERSION_CODE,
          "Unsupported protocol version",
          data={
              "supported": list(SUPPORTED_PROTOCOL_VERSIONS),
              "requested": requested_version,
          },
      )

    effective_version = active_session.resolve_protocol_version(
        requested_version
    )

    if method == "ping":
      return {"jsonrpc": "2.0", "id": req_id, "result": {}}

    if method == "tools/list":
      return _decorate_protocol_response(
          method, handle_tools_list(req_id), effective_version
      )

    if method == "resources/list":
      return _decorate_protocol_response(
          method,
          {"jsonrpc": "2.0", "id": req_id, "result": {"resources": []}},
          effective_version,
      )

    if method == "resources/templates/list":
      return _decorate_protocol_response(
          method,
          {
              "jsonrpc": "2.0",
              "id": req_id,
              "result": {"resourceTemplates": []},
          },
          effective_version,
      )

    if method == "prompts/list":
      return _decorate_protocol_response(
          method,
          {"jsonrpc": "2.0", "id": req_id, "result": {"prompts": []}},
          effective_version,
      )

    if method == "tools/call":
      name = params.get("name")
      if not isinstance(name, str) or not name.strip():
        return _jsonrpc_error(
            req_id,
            -32602,
            "Invalid params: tools/call requires a non-empty string 'name'",
        )
      args = params.get("arguments", {})
      return _decorate_protocol_response(
          method, handle_tools_call(req_id, name, args), effective_version
      )

    return _jsonrpc_error(req_id, -32601, f"Unknown method: {method}")
  except Exception as exc:
    err_stream.write(
        f"[makeflow-mcp] Internal error handling method '{method}' (id={req_id!r}): {exc}\n"
    )
    err_stream.flush()
    return _jsonrpc_error(req_id, -32603, f"Internal error: {exc}")


def main():
  """Reads JSON-RPC 2.0 requests from stdin and writes responses to stdout."""
  session = McpSessionState()
  for line in sys.stdin:
    resp = dispatch_jsonrpc_line(line, stderr=sys.stderr, session=session)
    if resp is not None:
      sys.stdout.write(json.dumps(resp) + "\n")
      sys.stdout.flush()


if __name__ == "__main__":
  main()
