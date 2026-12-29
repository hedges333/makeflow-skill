"""Default workflow configuration constants, Make env sanitizer, and model tier mapping (GH-169, GH-317).

Provides the anchored ``PLUGIN_ROOT`` constant, canonical workflow defaults,
environment override tables, ``MAKEFLAGS`` sanitization, and Antigravity model
tier classification with zero filesystem or environment mutation.
"""

import os
import re
from typing import Dict, Mapping, Optional

PLUGIN_ROOT = os.path.dirname(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
)

SCARS_ENV_VAR = "MAKEFILE_WORKFLOW_SCAR_DBS"
SCARS_QUERY_LIMIT_ENV_VAR = "MAKEFILE_WORKFLOW_SCAR_QUERY_LIMIT"
SCARS_INCLUDE_DORMANT_ENV_VAR = "MAKEFILE_WORKFLOW_SCARS_INCLUDE_DORMANT"
SCARS_AUTOMATION_EXPOSURE_THRESHOLD_ENV_VAR = (
    "MAKEFILE_WORKFLOW_SCARS_AUTOMATION_EXPOSURE_THRESHOLD"
)
DEFAULT_SCAR_QUERY_LIMIT: Optional[int] = None
DEFAULT_SCAR_INCLUDE_DORMANT = True
DEFAULT_SCAR_AUTOMATION_EXPOSURE_THRESHOLD = 3
DEFAULT_BUNDLED_SCAR_DB_TOKEN = (
    "{plugin_root}/skills/makeflow/data/scars_registry.db"
)

DEFAULT_SCAR_DATABASES = [
    ".workflow/scars/scars_registry.db",
    "{agent_data}/scars_registry.db",
    DEFAULT_BUNDLED_SCAR_DB_TOKEN,
]
PLANNING_BDD_MODE_ENV_VAR = "MAKEFILE_WORKFLOW_PLANNING_BDD_MODE"
RELEASE_PROMPT_ON_FINISH_ENV_VAR = "MAKEFILE_WORKFLOW_RELEASE_PROMPT_ON_FINISH"
REVIEW_NBO_DISPLAY_FORMAT_ENV_VAR = "MAKEFILE_WORKFLOW_REVIEW_NBO_DISPLAY_FORMAT"
REVIEW_AUTO_REMEDIATE_ENV_VAR = "MAKEFILE_WORKFLOW_REVIEW_AUTO_REMEDIATE"
REVIEW_AUTO_REMEDIATE_MAX_ROUNDS_ENV_VAR = (
    "MAKEFILE_WORKFLOW_REVIEW_AUTO_REMEDIATE_MAX_ROUNDS"
)
REVIEW_SKIP_CRITIC_REAUDIT_FOR_NBO_ONLY_ENV_VAR = (
    "MAKEFILE_WORKFLOW_REVIEW_SKIP_CRITIC_REAUDIT_FOR_NBO_ONLY"
)
REVIEW_MIRROR_ARTIFACT_ENV_VAR = "MAKEFILE_WORKFLOW_REVIEW_MIRROR_ARTIFACT"
REVIEW_INCREMENTAL_REAUDIT_ENV_VAR = (
    "MAKEFILE_WORKFLOW_REVIEW_INCREMENTAL_REAUDIT"
)
REVIEW_INCREMENTAL_MAX_DELTA_RATIO_ENV_VAR = (
    "MAKEFILE_WORKFLOW_REVIEW_INCREMENTAL_MAX_DELTA_RATIO"
)
GUARDS_OUTPUT_LIMIT_MODE_ENV_VAR = "MAKEFILE_WORKFLOW_GUARDS_OUTPUT_LIMIT_MODE"
GUARDS_SCHEDULE_POLL_MODE_ENV_VAR = (
    "MAKEFILE_WORKFLOW_GUARDS_SCHEDULE_POLL_MODE"
)
GUARDS_INLINE_SCRIPT_MODE_ENV_VAR = (
    "MAKEFILE_WORKFLOW_GUARDS_INLINE_SCRIPT_MODE"
)
SEMGREP_EXTRA_RULE_DIRS_ENV_VAR = "MAKEFILE_WORKFLOW_SEMGREP_EXTRA_RULE_DIRS"
SEMGREP_EXTRA_CONFIGS_ENV_VAR = "MAKEFILE_WORKFLOW_SEMGREP_EXTRA_CONFIGS"
SEMGREP_ENABLE_PRO_ENV_VAR = "MAKEFILE_WORKFLOW_SEMGREP_ENABLE_PRO"
SEMGREP_JOBS_ENV_VAR = "MAKEFLOW_SEMGREP_JOBS"
SEMGREP_MAX_CONCURRENT_ENV_VAR = "MAKEFLOW_SEMGREP_MAX_CONCURRENT"
SEMGREP_RULE_TIMEOUT_ENV_VAR = "MAKEFLOW_SEMGREP_RULE_TIMEOUT"
SEMGREP_LOCK_WAIT_ENV_VAR = "MAKEFLOW_SEMGREP_LOCK_WAIT"
PACKS_ENABLED_ENV_VAR = "MAKEFILE_WORKFLOW_PACKS_ENABLED"
PACKS_DISABLED_ENV_VAR = "MAKEFILE_WORKFLOW_PACKS_DISABLED"
PACKS_PATHS_ENV_VAR = "MAKEFILE_WORKFLOW_PACKS_PATHS"
PACKS_ENFORCEMENT_ENV_VAR = "MAKEFILE_WORKFLOW_PACKS_ENFORCEMENT"
PACKS_GATE_ENV_ALLOWLIST_ENV_VAR = (
    "MAKEFILE_WORKFLOW_PACKS_GATE_ENV_ALLOWLIST"
)
DEFAULT_PACKS_ENFORCEMENT = "advisory"
VALID_PACKS_ENFORCEMENT_MODES = ("strict", "advisory")
DEFAULT_PACKS_CONFIG = {
    "enabled": [],
    "disabled": [],
    "paths": [],
    "enforcement": DEFAULT_PACKS_ENFORCEMENT,
    "gateEnvAllowlist": [],
    "overrides": {},
}
TESTING_JOBS_ENV_VAR = "MAKEFLOW_TEST_JOBS"
TESTING_HOST_MAX_WORKERS_ENV_VAR = "MAKEFLOW_TEST_HOST_MAX_WORKERS"
TESTING_SERIALIZE_HOST_TESTS_ENV_VAR = (
    "MAKEFILE_WORKFLOW_TESTING_SERIALIZE_HOST_TESTS"
)
TESTING_TEST_LOCK_WAIT_SECONDS_ENV_VAR = (
    "MAKEFILE_WORKFLOW_TESTING_TEST_LOCK_WAIT_SECONDS"
)
NOTIFICATIONS_SOUND_FILE_ENV_VAR = (
    "MAKEFILE_WORKFLOW_NOTIFICATIONS_SOUND_FILE"
)
NOTIFICATIONS_FINISH_SOUND_FILE_ENV_VAR = (
    "MAKEFILE_WORKFLOW_NOTIFICATIONS_FINISH_SOUND_FILE"
)
NOTIFICATIONS_LOG_FILE_ENV_VAR = (
    "MAKEFILE_WORKFLOW_NOTIFICATIONS_LOG_FILE"
)
DISABLE_ALERTS_ENV_VAR = "MAKEFLOW_DISABLE_ALERTS"
DEFAULT_NOTIFICATIONS_SOUND_FILE = "ui_interaction_bell"
DEFAULT_NOTIFICATIONS_FINISH_SOUND_FILE = "horns_tada"
DEFAULT_NOTIFICATIONS_LOG_FILE = "~/.workflow/alerts.log"
DEFAULT_NOTIFICATIONS_FLASH_TERMINAL = True
DEFAULT_NOTIFICATIONS_CONFIG = {
    "soundFile": DEFAULT_NOTIFICATIONS_SOUND_FILE,
    "finishSoundFile": DEFAULT_NOTIFICATIONS_FINISH_SOUND_FILE,
    "logFile": DEFAULT_NOTIFICATIONS_LOG_FILE,
    "flashTerminal": DEFAULT_NOTIFICATIONS_FLASH_TERMINAL,
    "onAskQuestion": True,
    "onStop": True,
    "onError": True,
    "activeTicketOnly": True,
}
DEFAULT_SEMGREP_JOBS = "auto"
DEFAULT_SEMGREP_MAX_CONCURRENT_RUNS = "auto"
DEFAULT_SEMGREP_RULE_TIMEOUT_SECONDS = 30.0
DEFAULT_SEMGREP_LOCK_WAIT_SECONDS = 180.0
DEFAULT_TESTING_JOBS = "auto"
DEFAULT_TESTING_HOST_MAX_WORKERS = "auto"
DEFAULT_TESTING_SERIALIZE_HOST_TESTS = True
DEFAULT_TESTING_TEST_LOCK_WAIT_SECONDS = 1800
DEFAULT_SYNC_AUTO_FF_BEFORE_REGRESSION = True
DEFAULT_SYNC_TRIAL_MERGE_BEFORE_REGRESSION = True
DEFAULT_SEMGREP_CONFIG = {
    "extraRuleDirs": [],
    "extraConfigs": [],
    "enablePro": False,
    "jobs": DEFAULT_SEMGREP_JOBS,
    "maxConcurrentRuns": DEFAULT_SEMGREP_MAX_CONCURRENT_RUNS,
    "ruleTimeoutSeconds": DEFAULT_SEMGREP_RULE_TIMEOUT_SECONDS,
    "lockWaitSeconds": DEFAULT_SEMGREP_LOCK_WAIT_SECONDS,
}
DEFAULT_GUARDS_OUTPUT_LIMIT_MODE = "approve"
VALID_GUARDS_OUTPUT_LIMIT_MODES = ("approve", "reason", "strict")
DEFAULT_GUARDS_SCHEDULE_POLL_MODE = "approve"
VALID_GUARDS_SCHEDULE_POLL_MODES = ("approve", "reason", "strict", "allow")
DEFAULT_GUARDS_INLINE_SCRIPT_MODE = "deny"
VALID_GUARDS_INLINE_SCRIPT_MODES = ("deny", "warn", "allow")
CONCRETE_PLANNING_BDD_MODES = ("adaptive", "full_gherkin", "planning_only")
VALID_PLANNING_BDD_MODES = (*CONCRETE_PLANNING_BDD_MODES, "ask")
VALID_REVIEW_NBO_DISPLAY_FORMATS = ("list", "table")
DEFAULT_REVIEW_AUTO_REMEDIATE = "off"
VALID_REVIEW_AUTO_REMEDIATE_MODES = (
    "off",
    "blockers",
    "blockers_and_recommended_nbos",
)
DEFAULT_REVIEW_AUTO_REMEDIATE_MAX_ROUNDS = 1
DEFAULT_REVIEW_SKIP_CRITIC_REAUDIT_FOR_NBO_ONLY = False
DEFAULT_REVIEW_MIRROR_ARTIFACT = True
DEFAULT_REVIEW_INCREMENTAL_REAUDIT = True
DEFAULT_REVIEW_INCREMENTAL_MAX_DELTA_RATIO = 0.5
DEFAULT_CI_HUMAN_COMMENT_POLICY = "triage"
VALID_CI_HUMAN_COMMENT_POLICIES = frozenset({"triage", "advisory", "ignore"})
VALID_WORKER_MODES = ("supervisor", "subagent")

DEFAULT_WORKFLOW_CONFIG = {
    "workers": {
        "adversarial-critic": {"mode": "subagent", "model": "inherit"},
        "archaeology-worker": {"mode": "supervisor"},
        "tdd-worker": {"mode": "supervisor"},
        "triage-worker": {"mode": "supervisor"},
    },
    "review": {
        "maxReviewRounds": 3,
        "strictSixPillars": True,
        "allowCriticHermeticTests": False,
        "nboDisplayFormat": "list",
        "autoRemediate": DEFAULT_REVIEW_AUTO_REMEDIATE,
        "autoRemediateMaxRounds": DEFAULT_REVIEW_AUTO_REMEDIATE_MAX_ROUNDS,
        "skipCriticReauditForNboOnly": (
            DEFAULT_REVIEW_SKIP_CRITIC_REAUDIT_FOR_NBO_ONLY
        ),
        "mirrorArtifact": DEFAULT_REVIEW_MIRROR_ARTIFACT,
        "incrementalReaudit": DEFAULT_REVIEW_INCREMENTAL_REAUDIT,
        "incrementalMaxDeltaRatio": DEFAULT_REVIEW_INCREMENTAL_MAX_DELTA_RATIO,
    },
    "planning": {
        "bddMode": "",
    },
    "testing": {
        "regressionCommand": "",
        "regressionTimeoutSeconds": 300,
        "trialMergeSymlinkPaths": [],
        "trialMergeSetupCommand": "",
        "jobs": DEFAULT_TESTING_JOBS,
        "hostMaxWorkers": DEFAULT_TESTING_HOST_MAX_WORKERS,
        "serializeHostTests": DEFAULT_TESTING_SERIALIZE_HOST_TESTS,
        "testLockWaitSeconds": DEFAULT_TESTING_TEST_LOCK_WAIT_SECONDS,
    },
    "sync": {
        "deterministicArtifacts": [],
        "autoFastForwardBeforeRegression": (
            DEFAULT_SYNC_AUTO_FF_BEFORE_REGRESSION
        ),
        "trialMergeBeforeRegressionOnSkip": (
            DEFAULT_SYNC_TRIAL_MERGE_BEFORE_REGRESSION
        ),
    },
    "ci": {
        "pollIntervalSeconds": 30,
        "quiescenceSeconds": 180,
        "enablePeerReviews": False,
        "minApprovals": 0,
        "requireCodeOwnerReviews": False,
        "enableSessionParking": False,
        "parkingCronExpression": "",
        "humanCommentPolicy": DEFAULT_CI_HUMAN_COMMENT_POLICY,
    },
    "forge": {
        "provider": "auto",
        "host": "",
        "edition": "ce",
        "tokenEnvVar": "",
    },
    "tracker": {
        "provider": "auto",
        "baseUrl": "",
        "project": "",
        "tokenEnvVar": "",
        "enableRemoteClaims": False,
        "options": {},
    },
    "database": {
        "prodDatabases": [],
        "testDatabases": [],
        "prodHosts": [],
    },
    "guards": {
        "outputLimitMode": DEFAULT_GUARDS_OUTPUT_LIMIT_MODE,
        "schedulePollMode": DEFAULT_GUARDS_SCHEDULE_POLL_MODE,
        "inlineScriptMode": DEFAULT_GUARDS_INLINE_SCRIPT_MODE,
    },
    "state": {
        "completedCardAction": "unlink",
    },
    "release": {
        "promptOnFinish": True,
    },
    "notifications": {
        "soundFile": DEFAULT_NOTIFICATIONS_SOUND_FILE,
        "finishSoundFile": DEFAULT_NOTIFICATIONS_FINISH_SOUND_FILE,
        "logFile": DEFAULT_NOTIFICATIONS_LOG_FILE,
        "flashTerminal": DEFAULT_NOTIFICATIONS_FLASH_TERMINAL,
        "onAskQuestion": True,
        "onStop": True,
        "onError": True,
        "activeTicketOnly": True,
    },
    "scars": {
        "databases": list(DEFAULT_SCAR_DATABASES),
        "queryLimit": DEFAULT_SCAR_QUERY_LIMIT,
        "includeDormant": DEFAULT_SCAR_INCLUDE_DORMANT,
        "automationExposureThreshold": DEFAULT_SCAR_AUTOMATION_EXPOSURE_THRESHOLD,
    },
    "semgrep": {
        "extraRuleDirs": [],
        "extraConfigs": [],
        "enablePro": False,
        "jobs": DEFAULT_SEMGREP_JOBS,
        "maxConcurrentRuns": DEFAULT_SEMGREP_MAX_CONCURRENT_RUNS,
        "ruleTimeoutSeconds": DEFAULT_SEMGREP_RULE_TIMEOUT_SECONDS,
        "lockWaitSeconds": DEFAULT_SEMGREP_LOCK_WAIT_SECONDS,
    },
    "packs": {
        "enabled": [],
        "disabled": [],
        "paths": [],
        "enforcement": DEFAULT_PACKS_ENFORCEMENT,
        "gateEnvAllowlist": [],
        "overrides": {},
    },
}

ENV_MAPPINGS = {
    "MAKEFILE_WORKFLOW_CRITIC_MODEL": "adversarial-critic",
    "MAKEFILE_WORKFLOW_WORKER_MODEL": "archaeology-worker",
    "MAKEFILE_WORKFLOW_ARCHAEOLOGY_MODEL": "archaeology-worker",
    "MAKEFILE_WORKFLOW_TDD_MODEL": "tdd-worker",
    "MAKEFILE_WORKFLOW_TRIAGE_MODEL": "triage-worker",
}

WORKER_MODE_ENV_MAPPINGS = {
    "MAKEFILE_WORKFLOW_CRITIC_MODE": "adversarial-critic",
    "MAKEFILE_WORKFLOW_WORKER_MODE": "archaeology-worker",
    "MAKEFILE_WORKFLOW_ARCHAEOLOGY_MODE": "archaeology-worker",
    "MAKEFILE_WORKFLOW_TDD_MODE": "tdd-worker",
    "MAKEFILE_WORKFLOW_TRIAGE_MODE": "triage-worker",
}

DB_ENV_MAPPINGS = {
    "MAKEFILE_WORKFLOW_PROD_DBS": "prodDatabases",
    "MAKEFILE_WORKFLOW_TEST_DBS": "testDatabases",
    "MAKEFILE_WORKFLOW_PROD_HOSTS": "prodHosts",
}

CI_ENV_MAPPINGS = {
    "MAKEFILE_WORKFLOW_CI_QUIESCENCE_SECONDS": "quiescenceSeconds",
    "MAKEFILE_WORKFLOW_CI_POLL_INTERVAL": "pollIntervalSeconds",
    "MAKEFILE_WORKFLOW_CI_MIN_APPROVALS": "minApprovals",
}

CI_BOOL_ENV_MAPPINGS = {
    "MAKEFILE_WORKFLOW_CI_ENABLE_PEER_REVIEWS": "enablePeerReviews",
    "MAKEFILE_WORKFLOW_CI_REQUIRE_CODEOWNER_REVIEWS": "requireCodeOwnerReviews",
    "MAKEFILE_WORKFLOW_CI_ENABLE_SESSION_PARKING": "enableSessionParking",
}

CI_STR_ENV_MAPPINGS = {
    "MAKEFILE_WORKFLOW_CI_PARKING_CRON": "parkingCronExpression",
    "MAKEFILE_WORKFLOW_CI_HUMAN_COMMENT_POLICY": "humanCommentPolicy",
}

FORGE_STR_ENV_MAPPINGS = {
    "MAKEFILE_WORKFLOW_FORGE_PROVIDER": "provider",
    "MAKEFILE_WORKFLOW_FORGE_HOST": "host",
    "MAKEFILE_WORKFLOW_FORGE_EDITION": "edition",
    "MAKEFILE_WORKFLOW_FORGE_TOKEN_ENV_VAR": "tokenEnvVar",
}

TRACKER_STR_ENV_MAPPINGS = {
    "MAKEFILE_WORKFLOW_TRACKER_PROVIDER": "provider",
    "MAKEFILE_WORKFLOW_TRACKER_BASE_URL": "baseUrl",
    "MAKEFILE_WORKFLOW_TRACKER_PROJECT": "project",
    "MAKEFILE_WORKFLOW_TRACKER_TOKEN_ENV_VAR": "tokenEnvVar",
}

TRACKER_BOOL_ENV_MAPPINGS = {
    "MAKEFILE_WORKFLOW_TRACKER_ENABLE_REMOTE_CLAIMS": "enableRemoteClaims",
}

SYNC_BOOL_ENV_MAPPINGS = {
    "MAKEFILE_WORKFLOW_SYNC_AUTO_FF_BEFORE_REGRESSION": (
        "autoFastForwardBeforeRegression"
    ),
    "MAKEFILE_WORKFLOW_SYNC_TRIAL_MERGE_BEFORE_REGRESSION": (
        "trialMergeBeforeRegressionOnSkip"
    ),
}

NOTIFICATIONS_BOOL_ENV_MAPPINGS = {
    "MAKEFILE_WORKFLOW_NOTIFICATIONS_FLASH_TERMINAL": "flashTerminal",
    "MAKEFILE_WORKFLOW_NOTIFICATIONS_ON_ASK_QUESTION": "onAskQuestion",
    "MAKEFILE_WORKFLOW_NOTIFICATIONS_ON_STOP": "onStop",
    "MAKEFILE_WORKFLOW_NOTIFICATIONS_ON_ERROR": "onError",
    "MAKEFILE_WORKFLOW_NOTIFICATIONS_ACTIVE_TICKET_ONLY": "activeTicketOnly",
}

_CI_FIELD_SPECS = {
    "pollIntervalSeconds": (30, 1),
    "quiescenceSeconds": (180, 0),
    "minApprovals": (0, 0),
}

_CI_BOOL_DEFAULTS = {
    "enablePeerReviews": False,
    "requireCodeOwnerReviews": False,
    "enableSessionParking": False,
}

_CI_STR_DEFAULTS = {
    "parkingCronExpression": "",
    "humanCommentPolicy": DEFAULT_CI_HUMAN_COMMENT_POLICY,
}

MAKE_RECURSION_ENV_VARS = (
    "MAKEFLAGS",
    "MFLAGS",
    "MAKEOVERRIDES",
    "MAKELEVEL",
    "GNUMAKEFLAGS",
)

MAKEFLOW_EXPORTED_ENV_VARS = (
    "TICKET",
    "ALLOW_BLOCKED",
    "FROM",
    "TO",
    "APPROVED",
    "BLOCKERS",
    "ALLOW_MAIN_CONFLICT",
    "NO_FETCH",
    "TRANSCRIPT",
    "FILE",
    "TEST_DIR",
    "TEST_CMD",
    "ALLOW_HEAD_MOVE",
    "CITE",
    "REGRESSION_CMD",
    "SUBPROJECT",
    "PATH_PREFIX",
    "TREE_LIMIT",
    "COUNT_ONLY",
    "REPORT_TYPE",
)

_SANITIZED_MAKE_ENV_VARS = frozenset(MAKE_RECURSION_ENV_VARS) | frozenset(
    MAKEFLOW_EXPORTED_ENV_VARS
)


def sanitize_make_subprocess_env(
    base_env: Optional[Mapping[str, str]] = None,
) -> Dict[str, str]:
  """Returns a copied environment stripped of GNU Make and Makeflow exports.

  Removes GNU Make recursion variables (``MAKEFLAGS``, ``MFLAGS``,
  ``MAKEOVERRIDES``, ``MAKELEVEL``, ``GNUMAKEFLAGS``) and all Makeflow
  ``.workflow/state/Makefile`` exported variables so child processes and
  nested Make invocations do not inherit parent overrides.

  Args:
    base_env: Optional source environment mapping. Defaults to ``os.environ``.

  Returns:
    Fresh dictionary containing all other environment entries unchanged.
  """
  source = os.environ if base_env is None else base_env
  env = dict(source)
  for key in _SANITIZED_MAKE_ENV_VARS:
    env.pop(key, None)
  return env


def map_to_agy_tier(model_value):
  """Maps a concrete model identifier to an Antigravity subagent tier.

  Args:
    model_value: Model tier or concrete model ID string.

  Returns:
    One of ``"inherit"``, ``"flash_lite"``, ``"flash"``, or ``"pro"``.
  """
  if not model_value:
    return "inherit"
  val = str(model_value).strip().lower()
  if val in {"inherit", "flash_lite", "flash", "pro"}:
    return val
  tokens = set(re.split(r"[-_./\s]+", val))
  if (
      "flash-lite" in val
      or "flash_lite" in val
      or any(tok in tokens for tok in ("lite", "haiku", "mini", "nano"))
  ):
    return "flash_lite"
  if any(
      tok in tokens or tok in val
      for tok in ("pro", "argon", "opus", "high", "o1", "o3")
  ):
    return "pro"
  if any(tok in tokens or tok in val for tok in ("flash", "fast", "low")):
    return "flash"
  return "inherit"
