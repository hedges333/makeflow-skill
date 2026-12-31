"""Pure workflow configuration normalizers, parsers, and env override helpers (GH-317).

Normalizes workers, CI, review, testing, planning, and scars configuration
sections deterministically without mutating inputs. Environment override
helpers accept an optional ``env`` mapping so unit tests run hermetically
without touching ``os.environ``.
"""

import copy
import math
import os
import re
from typing import Mapping, Optional

from lib.config.defaults import (
    CI_BOOL_ENV_MAPPINGS,
    CI_ENV_MAPPINGS,
    CI_STR_ENV_MAPPINGS,
    DEFAULT_CI_HUMAN_COMMENT_POLICY,
    DEFAULT_GUARDS_INLINE_SCRIPT_MODE,
    DEFAULT_GUARDS_LARGE_DIFF_MAX_LINES,
    DEFAULT_GUARDS_OUTPUT_LIMIT_MODE,
    DEFAULT_GUARDS_SCHEDULE_POLL_MODE,
    DEFAULT_NOTIFICATIONS_FINISH_SOUND_FILE,
    DEFAULT_NOTIFICATIONS_FLASH_TERMINAL,
    DEFAULT_NOTIFICATIONS_LOG_FILE,
    DEFAULT_NOTIFICATIONS_SOUND_FILE,
    DEFAULT_PACKS_ENFORCEMENT,
    DEFAULT_REVIEW_AUTO_REMEDIATE,
    DEFAULT_REVIEW_AUTO_REMEDIATE_MAX_ROUNDS,
    DEFAULT_REVIEW_INCREMENTAL_MAX_DELTA_RATIO,
    DEFAULT_REVIEW_INCREMENTAL_REAUDIT,
    DEFAULT_REVIEW_MIRROR_ARTIFACT,
    DEFAULT_REVIEW_SKIP_CRITIC_REAUDIT_FOR_NBO_ONLY,
    DEFAULT_SCAR_AUTOMATION_EXPOSURE_THRESHOLD,
    DEFAULT_SCAR_DATABASES,
    DEFAULT_SCAR_INCLUDE_DORMANT,
    DEFAULT_SCAR_QUERY_LIMIT,
    DEFAULT_SEMGREP_JOBS,
    DEFAULT_SEMGREP_LOCK_WAIT_SECONDS,
    DEFAULT_SEMGREP_MAX_CONCURRENT_RUNS,
    DEFAULT_SEMGREP_RULE_TIMEOUT_SECONDS,
    DEFAULT_SYNC_AUTO_FF_BEFORE_REGRESSION,
    DEFAULT_SYNC_TRIAL_MERGE_BEFORE_REGRESSION,
    DEFAULT_TESTING_HOST_MAX_WORKERS,
    DEFAULT_TESTING_JOBS,
    DEFAULT_TESTING_SERIALIZE_HOST_TESTS,
    DEFAULT_TESTING_TEST_LOCK_WAIT_SECONDS,
    DEFAULT_WORKFLOW_CONFIG,
    ENV_MAPPINGS,
    FORGE_STR_ENV_MAPPINGS,
    GUARDS_INLINE_SCRIPT_MODE_ENV_VAR,
    GUARDS_LARGE_DIFF_MAX_LINES_ENV_VAR,
    GUARDS_OUTPUT_LIMIT_MODE_ENV_VAR,
    GUARDS_SCHEDULE_POLL_MODE_ENV_VAR,
    NOTIFICATIONS_BOOL_ENV_MAPPINGS,
    NOTIFICATIONS_FINISH_SOUND_FILE_ENV_VAR,
    NOTIFICATIONS_LOG_FILE_ENV_VAR,
    NOTIFICATIONS_SOUND_FILE_ENV_VAR,
    PACKS_DISABLED_ENV_VAR,
    PACKS_ENABLED_ENV_VAR,
    PACKS_ENFORCEMENT_ENV_VAR,
    PACKS_GATE_ENV_ALLOWLIST_ENV_VAR,
    PACKS_PATHS_ENV_VAR,
    RELEASE_PROMPT_ON_FINISH_ENV_VAR,
    REVIEW_AUTO_REMEDIATE_ENV_VAR,
    REVIEW_AUTO_REMEDIATE_MAX_ROUNDS_ENV_VAR,
    REVIEW_INCREMENTAL_MAX_DELTA_RATIO_ENV_VAR,
    REVIEW_INCREMENTAL_REAUDIT_ENV_VAR,
    REVIEW_MIRROR_ARTIFACT_ENV_VAR,
    REVIEW_NBO_DISPLAY_FORMAT_ENV_VAR,
    REVIEW_SKIP_CRITIC_REAUDIT_FOR_NBO_ONLY_ENV_VAR,
    SCARS_AUTOMATION_EXPOSURE_THRESHOLD_ENV_VAR,
    SCARS_INCLUDE_DORMANT_ENV_VAR,
    SCARS_QUERY_LIMIT_ENV_VAR,
    SEMGREP_ENABLE_PRO_ENV_VAR,
    SEMGREP_EXTRA_CONFIGS_ENV_VAR,
    SEMGREP_EXTRA_RULE_DIRS_ENV_VAR,
    SEMGREP_JOBS_ENV_VAR,
    SEMGREP_LOCK_WAIT_ENV_VAR,
    SEMGREP_MAX_CONCURRENT_ENV_VAR,
    SEMGREP_RULE_TIMEOUT_ENV_VAR,
    SYNC_BOOL_ENV_MAPPINGS,
    TESTING_HOST_MAX_WORKERS_ENV_VAR,
    TESTING_JOBS_ENV_VAR,
    TESTING_SERIALIZE_HOST_TESTS_ENV_VAR,
    TESTING_TEST_LOCK_WAIT_SECONDS_ENV_VAR,
    TRACKER_BOOL_ENV_MAPPINGS,
    TRACKER_STR_ENV_MAPPINGS,
    VALID_CI_HUMAN_COMMENT_POLICIES,
    VALID_GUARDS_INLINE_SCRIPT_MODES,
    VALID_GUARDS_OUTPUT_LIMIT_MODES,
    VALID_GUARDS_SCHEDULE_POLL_MODES,
    VALID_PACKS_ENFORCEMENT_MODES,
    VALID_PLANNING_BDD_MODES,
    VALID_REVIEW_AUTO_REMEDIATE_MODES,
    VALID_REVIEW_NBO_DISPLAY_FORMATS,
    VALID_WORKER_MODES,
    WORKER_MODE_ENV_MAPPINGS,
    _CI_BOOL_DEFAULTS,
    _CI_FIELD_SPECS,
    _CI_STR_DEFAULTS,
    _SANITIZED_MAKE_ENV_VARS,
)

VALID_ENV_VAR_NAME_RE = re.compile(r"\A[A-Za-z_][A-Za-z0-9_]*\Z")


def _normalize_env_var_allowlist(*lists):
  """Unions valid exact environment variable names while rejecting wildcards and Make vars."""
  result = []
  seen = set()
  for raw_list in lists:
    if not isinstance(raw_list, (list, tuple)):
      continue
    for item in raw_list:
      if not isinstance(item, str):
        continue
      cleaned = item.strip()
      if (
          not cleaned
          or not VALID_ENV_VAR_NAME_RE.fullmatch(cleaned)
          or cleaned in _SANITIZED_MAKE_ENV_VARS
      ):
        continue
      if cleaned not in seen:
        seen.add(cleaned)
        result.append(cleaned)
  return result


def _parse_int_min(val, default, min_val):
  """Parses a non-boolean integer or ASCII digit string >= min_val."""
  if isinstance(val, int) and not isinstance(val, bool) and val >= min_val:
    return val
  if isinstance(val, str):
    stripped = val.strip()
    if stripped.isascii() and stripped.isdigit():
      num = int(stripped)
      if num >= min_val:
        return num
  return default


def _parse_non_negative_int(val, default):
  """Parses an integer >= 0 while rejecting booleans and non-ASCII digits."""
  return _parse_int_min(val, default, 0)


def _parse_positive_int(val, default):
  """Parses an integer >= 1 while rejecting booleans and non-ASCII digits."""
  return _parse_int_min(val, default, 1)


def _parse_auto_or_positive_int(val, default):
  """Parses ``"auto"`` (case-insensitive) or a positive integer ``>= 1``."""
  if isinstance(val, str) and val.strip().lower() == "auto":
    return "auto"
  parsed = _parse_positive_int(val, None)
  if parsed is not None:
    return parsed
  return default


def _parse_finite_float(val, default, *, min_val=0.0, strict_gt=False):
  """Parses a finite numeric value or float string satisfying bounds while rejecting bools."""
  if isinstance(val, bool) or val is None:
    return default
  try:
    if not isinstance(val, bool) and isinstance(val, (int, float)):
      numeric = float(val)
    elif isinstance(val, str) and val.strip():
      numeric = float(val.strip())
    else:
      return default
  except ValueError:
    return default
  if not math.isfinite(numeric):
    return default
  if strict_gt:
    return numeric if numeric > min_val else default
  return numeric if numeric >= min_val else default


_UNLIMITED_SCAR_QUERY_LIMIT_TOKENS = frozenset({"none", "null", "unlimited"})
_SCAR_QUERY_LIMIT_UNSET = object()


def _parse_scar_query_limit_raw(val: object) -> object:
  """Parses a raw scar query limit into ``int >= 1``, ``None`` (unlimited), or sentinel."""
  if val is None:
    return None
  if isinstance(val, bool):
    return _SCAR_QUERY_LIMIT_UNSET
  if isinstance(val, int):
    if val == 0:
      return None
    return val if val >= 1 else _SCAR_QUERY_LIMIT_UNSET
  if isinstance(val, str):
    stripped = val.strip()
    if not stripped:
      return _SCAR_QUERY_LIMIT_UNSET
    if stripped.lower() in _UNLIMITED_SCAR_QUERY_LIMIT_TOKENS:
      return None
    if stripped.isascii() and stripped.isdigit():
      num = int(stripped)
      return None if num == 0 else num
  return _SCAR_QUERY_LIMIT_UNSET


def parse_scar_query_limit(
    val: object,
    default: Optional[int] = DEFAULT_SCAR_QUERY_LIMIT,
) -> Optional[int]:
  """Parses an optional scar query limit into a positive integer or ``None`` (unlimited).

  Accepts ``None``, ``0``, ``"0"``, ``"none"``, ``"null"``, and ``"unlimited"``
  as unlimited (``None``). Accepts integers ``>= 1`` and ASCII digit strings
  representing integers ``>= 1``. Rejects booleans, negative values, floats, and
  unrecognized strings by returning ``default``.

  Args:
    val: Raw configuration, environment, or per-call limit value.
    default: Fallback limit returned when ``val`` is invalid.

  Returns:
    Positive integer result cap, or ``None`` for unlimited results.
  """
  parsed = _parse_scar_query_limit_raw(val)
  if parsed is _SCAR_QUERY_LIMIT_UNSET:
    return default
  return parsed


def _parse_bool_env(raw_val: Optional[str]) -> Optional[bool]:
  """Parses a boolean environment variable string."""
  if raw_val is None:
    return None
  lowered = raw_val.strip().lower()
  if lowered in ("1", "true", "yes"):
    return True
  if lowered in ("0", "false", "no"):
    return False
  return None


def _normalize_str_list(items):
  """Normalizes an arbitrary list into trimmed non-empty strings."""
  if not isinstance(items, list):
    return []
  return [x.strip() for x in items if isinstance(x, str) and x.strip()]


def _union_str_lists(*lists):
  """Computes an order-preserving deduplicated union of string lists."""
  merged = []
  seen = set()
  for items in lists:
    for item in _normalize_str_list(items):
      if item not in seen:
        seen.add(item)
        merged.append(item)
  return merged


def expand_user_path(path: str, home_dir: Optional[str] = None) -> str:
  """Expands a leading tilde against ``home_dir`` when injected or ``os.path.expanduser``.

  Args:
    path: Filesystem path string that may start with ``~``.
    home_dir: Optional home directory override for hermetic testing.

  Returns:
    Path string with any leading tilde expanded.
  """
  cleaned = path.strip()
  if home_dir and (
      cleaned == "~"
      or cleaned.startswith("~/")
      or cleaned.startswith("~" + os.sep)
  ):
    base_home = os.path.abspath(os.path.expanduser(home_dir))
    if cleaned == "~":
      return base_home
    return os.path.join(base_home, cleaned[2:])
  return os.path.expanduser(cleaned)


def _union_path_lists(*lists, home_dir=None):
  """Computes an order-preserving deduplicated union of filesystem path lists."""
  merged = []
  seen = set()
  for items in lists:
    for item in _normalize_str_list(items):
      norm_key = os.path.normpath(expand_user_path(item, home_dir=home_dir))
      if norm_key not in seen:
        seen.add(norm_key)
        merged.append(item)
  return merged


def _parse_csv_env(
    env_name: str, env: Optional[Mapping[str, str]] = None
):
  """Parses a comma-separated environment variable into trimmed items."""
  source = os.environ if env is None else env
  raw = source.get(env_name, "")
  if not raw:
    return []
  return [item.strip() for item in raw.split(",") if item.strip()]


def deep_merge(base, override):
  """Recursively merges override dictionary into base dictionary without mutating base.

  Args:
    base: Base dictionary providing default keys.
    override: Override dictionary merged recursively on top of ``base``.

  Returns:
    New deep-merged dictionary.
  """
  result = copy.deepcopy(base) if isinstance(base, dict) else {}
  if not isinstance(override, dict):
    return result
  for key, val in override.items():
    if key in result and isinstance(result[key], dict) and isinstance(val, dict):
      result[key] = deep_merge(result[key], val)
    else:
      result[key] = copy.deepcopy(val)
  return result


def _normalize_workers_config(raw_workers):
  """Normalizes worker execution mode and model settings without mutating defaults."""
  workers_dict = raw_workers if isinstance(raw_workers, dict) else {}
  normalized = {}
  for role, default_spec in DEFAULT_WORKFLOW_CONFIG["workers"].items():
    entry = dict(default_spec)
    raw_entry = workers_dict.get(role)
    if isinstance(raw_entry, dict):
      raw_mode = raw_entry.get("mode")
      if isinstance(raw_mode, str):
        cleaned_mode = raw_mode.strip().lower()
        if cleaned_mode in VALID_WORKER_MODES:
          entry["mode"] = cleaned_mode
      if "model" in raw_entry:
        raw_model = raw_entry.get("model")
        if isinstance(raw_model, str) and raw_model.strip():
          entry["model"] = raw_model.strip()
        else:
          entry["model"] = default_spec.get("model", "inherit")
    normalized[role] = entry
  return normalized


def _apply_worker_env_overrides(
    workers_cfg, env: Optional[Mapping[str, str]] = None
):
  """Applies validated worker mode and model env overrides onto ``workers_cfg``."""
  source = os.environ if env is None else env
  applied = []
  for env_var, role in WORKER_MODE_ENV_MAPPINGS.items():
    raw_mode = source.get(env_var)
    if raw_mode is not None:
      cleaned_mode = raw_mode.strip().lower()
      if cleaned_mode in VALID_WORKER_MODES:
        workers_cfg.setdefault(
            role, dict(DEFAULT_WORKFLOW_CONFIG["workers"][role])
        )["mode"] = cleaned_mode
        applied.append((env_var, cleaned_mode))
  for env_var, role in ENV_MAPPINGS.items():
    raw_model = source.get(env_var)
    if raw_model and raw_model.strip():
      cleaned_model = raw_model.strip()
      workers_cfg.setdefault(
          role, dict(DEFAULT_WORKFLOW_CONFIG["workers"][role])
      )["model"] = cleaned_model
      applied.append((env_var, cleaned_model))
  return applied


def _normalize_ci_config(raw_ci):
  """Normalizes CI configuration values to validated bounds and types."""
  ci_dict = raw_ci if isinstance(raw_ci, dict) else {}
  normalized = {
      key: _parse_int_min(ci_dict.get(key), default_val, min_val)
      for key, (default_val, min_val) in _CI_FIELD_SPECS.items()
  }
  for key, default_bool in _CI_BOOL_DEFAULTS.items():
    raw_bool = ci_dict.get(key)
    normalized[key] = raw_bool if isinstance(raw_bool, bool) else default_bool
  for key, default_str in _CI_STR_DEFAULTS.items():
    raw_str = ci_dict.get(key)
    if key == "humanCommentPolicy":
      cleaned_policy = (
          raw_str.strip().lower() if isinstance(raw_str, str) else ""
      )
      normalized[key] = (
          cleaned_policy
          if cleaned_policy in VALID_CI_HUMAN_COMMENT_POLICIES
          else DEFAULT_CI_HUMAN_COMMENT_POLICY
      )
    else:
      normalized[key] = (
          raw_str.strip() if isinstance(raw_str, str) else default_str
      )
  return normalized


def _apply_ci_env_overrides(
    ci_cfg, env: Optional[Mapping[str, str]] = None
):
  """Applies validated CI environment overrides onto ``ci_cfg`` in place."""
  source = os.environ if env is None else env
  applied = []
  for env_var, ci_key in CI_ENV_MAPPINGS.items():
    _, min_val = _CI_FIELD_SPECS[ci_key]
    num = _parse_int_min(source.get(env_var), None, min_val)
    if num is not None:
      ci_cfg[ci_key] = num
      applied.append((env_var, num))
  for env_var, ci_key in CI_BOOL_ENV_MAPPINGS.items():
    parsed_bool = _parse_bool_env(source.get(env_var))
    if parsed_bool is not None:
      ci_cfg[ci_key] = parsed_bool
      applied.append((env_var, parsed_bool))
  for env_var, ci_key in CI_STR_ENV_MAPPINGS.items():
    raw_str = source.get(env_var)
    if raw_str is not None and raw_str.strip():
      cleaned = raw_str.strip()
      if ci_key == "humanCommentPolicy":
        lowered = cleaned.lower()
        if lowered in VALID_CI_HUMAN_COMMENT_POLICIES:
          ci_cfg[ci_key] = lowered
          applied.append((env_var, lowered))
      else:
        ci_cfg[ci_key] = cleaned
        applied.append((env_var, ci_cfg[ci_key]))
  return applied


def _normalize_review_config(raw_review):
  """Normalizes review configuration values with safe defaults."""
  review_dict = raw_review if isinstance(raw_review, dict) else {}
  raw_max_rounds = review_dict.get("maxReviewRounds")
  if (
      not isinstance(raw_max_rounds, int)
      or isinstance(raw_max_rounds, bool)
      or raw_max_rounds < 1
  ):
    max_rounds = 3
  else:
    max_rounds = raw_max_rounds
  raw_strict = review_dict.get("strictSixPillars")
  strict_six_pillars = raw_strict if isinstance(raw_strict, bool) else True
  raw_allow = review_dict.get("allowCriticHermeticTests")
  allow_hermetic = raw_allow if isinstance(raw_allow, bool) else False
  raw_fmt = review_dict.get("nboDisplayFormat")
  cleaned_fmt = raw_fmt.strip().lower() if isinstance(raw_fmt, str) else ""
  nbo_display_format = (
      cleaned_fmt if cleaned_fmt in VALID_REVIEW_NBO_DISPLAY_FORMATS else "list"
  )
  raw_auto = review_dict.get("autoRemediate")
  cleaned_auto = raw_auto.strip().lower() if isinstance(raw_auto, str) else ""
  auto_remediate = (
      cleaned_auto
      if cleaned_auto in VALID_REVIEW_AUTO_REMEDIATE_MODES
      else DEFAULT_REVIEW_AUTO_REMEDIATE
  )
  max_rounds_cap = max(1, max_rounds)
  parsed_auto_rounds = _parse_positive_int(
      review_dict.get("autoRemediateMaxRounds"),
      DEFAULT_REVIEW_AUTO_REMEDIATE_MAX_ROUNDS,
  )
  auto_remediate_max_rounds = min(parsed_auto_rounds, max_rounds_cap)
  raw_skip = review_dict.get("skipCriticReauditForNboOnly")
  skip_reaudit = (
      raw_skip
      if isinstance(raw_skip, bool)
      else DEFAULT_REVIEW_SKIP_CRITIC_REAUDIT_FOR_NBO_ONLY
  )
  raw_mirror = review_dict.get("mirrorArtifact")
  mirror_artifact = (
      raw_mirror
      if isinstance(raw_mirror, bool)
      else DEFAULT_REVIEW_MIRROR_ARTIFACT
  )
  raw_inc = review_dict.get("incrementalReaudit")
  incremental_reaudit = (
      raw_inc
      if isinstance(raw_inc, bool)
      else DEFAULT_REVIEW_INCREMENTAL_REAUDIT
  )
  raw_ratio = review_dict.get("incrementalMaxDeltaRatio")
  if (
      not isinstance(raw_ratio, bool)
      and isinstance(raw_ratio, (int, float))
      and math.isfinite(float(raw_ratio))
      and 0.0 < float(raw_ratio) <= 1.0
  ):
    incremental_max_delta_ratio = float(raw_ratio)
  else:
    incremental_max_delta_ratio = DEFAULT_REVIEW_INCREMENTAL_MAX_DELTA_RATIO
  return {
      "maxReviewRounds": max_rounds,
      "strictSixPillars": strict_six_pillars,
      "allowCriticHermeticTests": allow_hermetic,
      "nboDisplayFormat": nbo_display_format,
      "autoRemediate": auto_remediate,
      "autoRemediateMaxRounds": auto_remediate_max_rounds,
      "skipCriticReauditForNboOnly": skip_reaudit,
      "mirrorArtifact": mirror_artifact,
      "incrementalReaudit": incremental_reaudit,
      "incrementalMaxDeltaRatio": incremental_max_delta_ratio,
  }


def _apply_review_env_overrides(
    review_cfg, env: Optional[Mapping[str, str]] = None
):
  """Applies validated review environment overrides onto ``review_cfg``."""
  source = os.environ if env is None else env
  applied = []
  raw_fmt = source.get(REVIEW_NBO_DISPLAY_FORMAT_ENV_VAR)
  if raw_fmt is not None:
    cleaned_fmt = raw_fmt.strip().lower()
    if cleaned_fmt in VALID_REVIEW_NBO_DISPLAY_FORMATS:
      review_cfg["nboDisplayFormat"] = cleaned_fmt
      applied.append((REVIEW_NBO_DISPLAY_FORMAT_ENV_VAR, cleaned_fmt))
  raw_auto = source.get(REVIEW_AUTO_REMEDIATE_ENV_VAR)
  if raw_auto is not None:
    cleaned_auto = raw_auto.strip().lower()
    if cleaned_auto in VALID_REVIEW_AUTO_REMEDIATE_MODES:
      review_cfg["autoRemediate"] = cleaned_auto
      applied.append((REVIEW_AUTO_REMEDIATE_ENV_VAR, cleaned_auto))
  raw_auto_rounds = _parse_positive_int(
      source.get(REVIEW_AUTO_REMEDIATE_MAX_ROUNDS_ENV_VAR), None
  )
  if raw_auto_rounds is not None:
    raw_cap = review_cfg.get("maxReviewRounds", 3)
    max_rounds_cap = (
        raw_cap
        if isinstance(raw_cap, int)
        and not isinstance(raw_cap, bool)
        and raw_cap >= 1
        else 3
    )
    clamped_rounds = min(raw_auto_rounds, max_rounds_cap)
    review_cfg["autoRemediateMaxRounds"] = clamped_rounds
    applied.append(
        (REVIEW_AUTO_REMEDIATE_MAX_ROUNDS_ENV_VAR, clamped_rounds)
    )
  parsed_skip = _parse_bool_env(
      source.get(REVIEW_SKIP_CRITIC_REAUDIT_FOR_NBO_ONLY_ENV_VAR)
  )
  if parsed_skip is not None:
    review_cfg["skipCriticReauditForNboOnly"] = parsed_skip
    applied.append(
        (REVIEW_SKIP_CRITIC_REAUDIT_FOR_NBO_ONLY_ENV_VAR, parsed_skip)
    )
  parsed_mirror = _parse_bool_env(source.get(REVIEW_MIRROR_ARTIFACT_ENV_VAR))
  if parsed_mirror is not None:
    review_cfg["mirrorArtifact"] = parsed_mirror
    applied.append((REVIEW_MIRROR_ARTIFACT_ENV_VAR, parsed_mirror))
  parsed_inc = _parse_bool_env(source.get(REVIEW_INCREMENTAL_REAUDIT_ENV_VAR))
  if parsed_inc is not None:
    review_cfg["incrementalReaudit"] = parsed_inc
    applied.append((REVIEW_INCREMENTAL_REAUDIT_ENV_VAR, parsed_inc))
  raw_ratio_env = source.get(REVIEW_INCREMENTAL_MAX_DELTA_RATIO_ENV_VAR)
  if isinstance(raw_ratio_env, str) and raw_ratio_env.strip():
    try:
      parsed_ratio = float(raw_ratio_env.strip())
    except ValueError:
      parsed_ratio = float("nan")
    if math.isfinite(parsed_ratio) and 0.0 < parsed_ratio <= 1.0:
      review_cfg["incrementalMaxDeltaRatio"] = parsed_ratio
      applied.append(
          (REVIEW_INCREMENTAL_MAX_DELTA_RATIO_ENV_VAR, parsed_ratio)
      )
  return applied


def _normalize_testing_config(raw_testing):
  """Normalizes testing regression and trial-merge hardening settings."""
  testing_dict = raw_testing if isinstance(raw_testing, dict) else {}
  raw_cmd = testing_dict.get("regressionCommand")
  reg_cmd = raw_cmd.strip() if isinstance(raw_cmd, str) else ""

  raw_timeout = testing_dict.get("regressionTimeoutSeconds")
  if (
      not isinstance(raw_timeout, bool)
      and isinstance(raw_timeout, (int, float))
      and math.isfinite(float(raw_timeout))
      and float(raw_timeout) >= 1
  ):
    reg_timeout = raw_timeout
  else:
    reg_timeout = 300

  symlink_paths = _union_str_lists(testing_dict.get("trialMergeSymlinkPaths"))
  raw_setup_cmd = testing_dict.get("trialMergeSetupCommand")
  setup_cmd = raw_setup_cmd.strip() if isinstance(raw_setup_cmd, str) else ""
  jobs = _parse_auto_or_positive_int(
      testing_dict.get("jobs"), DEFAULT_TESTING_JOBS
  )
  host_max_workers = _parse_auto_or_positive_int(
      testing_dict.get("hostMaxWorkers"), DEFAULT_TESTING_HOST_MAX_WORKERS
  )
  raw_serialize = testing_dict.get("serializeHostTests")
  serialize_host_tests = (
      raw_serialize
      if isinstance(raw_serialize, bool)
      else DEFAULT_TESTING_SERIALIZE_HOST_TESTS
  )
  raw_lock_wait = testing_dict.get("testLockWaitSeconds")
  if (
      not isinstance(raw_lock_wait, bool)
      and isinstance(raw_lock_wait, (int, float))
      and math.isfinite(float(raw_lock_wait))
      and float(raw_lock_wait) >= 0
  ):
    test_lock_wait = raw_lock_wait
  else:
    test_lock_wait = DEFAULT_TESTING_TEST_LOCK_WAIT_SECONDS

  return {
      "regressionCommand": reg_cmd,
      "regressionTimeoutSeconds": reg_timeout,
      "trialMergeSymlinkPaths": symlink_paths,
      "trialMergeSetupCommand": setup_cmd,
      "jobs": jobs,
      "hostMaxWorkers": host_max_workers,
      "serializeHostTests": serialize_host_tests,
      "testLockWaitSeconds": test_lock_wait,
  }


def _apply_testing_env_overrides(
    testing_cfg, env: Optional[Mapping[str, str]] = None
):
  """Applies validated ``testing`` concurrency environment overrides onto ``testing_cfg``."""
  source = os.environ if env is None else env
  applied = []
  raw_jobs = source.get(TESTING_JOBS_ENV_VAR)
  if raw_jobs is not None:
    parsed_jobs = _parse_auto_or_positive_int(raw_jobs, None)
    if parsed_jobs is not None:
      testing_cfg["jobs"] = parsed_jobs
      applied.append((TESTING_JOBS_ENV_VAR, parsed_jobs))
  raw_host_workers = source.get(TESTING_HOST_MAX_WORKERS_ENV_VAR)
  if raw_host_workers is not None:
    parsed_host = _parse_auto_or_positive_int(raw_host_workers, None)
    if parsed_host is not None:
      testing_cfg["hostMaxWorkers"] = parsed_host
      applied.append((TESTING_HOST_MAX_WORKERS_ENV_VAR, parsed_host))
  parsed_serialize = _parse_bool_env(
      source.get(TESTING_SERIALIZE_HOST_TESTS_ENV_VAR)
  )
  if parsed_serialize is not None:
    testing_cfg["serializeHostTests"] = parsed_serialize
    applied.append((TESTING_SERIALIZE_HOST_TESTS_ENV_VAR, parsed_serialize))
  raw_lock_wait = source.get(TESTING_TEST_LOCK_WAIT_SECONDS_ENV_VAR)
  if raw_lock_wait is not None:
    parsed_wait = _parse_finite_float(
        raw_lock_wait, None, min_val=0.0, strict_gt=False
    )
    if parsed_wait is not None:
      testing_cfg["testLockWaitSeconds"] = parsed_wait
      applied.append((TESTING_TEST_LOCK_WAIT_SECONDS_ENV_VAR, parsed_wait))
  return applied


_RESERVED_ARTIFACT_PREFIXES = (".git", ".workflow/state")


def _normalize_repo_artifact_path(raw_path) -> str:
  """Normalizes a repo-relative POSIX artifact path or returns empty string if invalid."""
  if not isinstance(raw_path, str):
    return ""
  cleaned = raw_path.strip()
  if not cleaned or "\x00" in cleaned or "\n" in cleaned or "\r" in cleaned:
    return ""
  drive, _ = os.path.splitdrive(cleaned)
  if drive or os.path.isabs(cleaned) or cleaned.startswith(("/", "\\")):
    return ""
  posix = cleaned.replace("\\", "/")
  parts = [part for part in posix.split("/") if part and part != "."]
  if not parts or any(part == ".." for part in parts):
    return ""
  norm = "/".join(parts)
  for reserved in _RESERVED_ARTIFACT_PREFIXES:
    if (
        norm == reserved
        or norm.startswith(reserved + "/")
        or reserved.startswith(norm + "/")
    ):
      return ""
  return norm


def _normalize_single_line_cmd(raw_cmd) -> Optional[str]:
  """Normalizes an optional single-line shell command or returns None if malformed."""
  if raw_cmd is None:
    return ""
  if not isinstance(raw_cmd, str):
    return None
  if "\x00" in raw_cmd or "\n" in raw_cmd or "\r" in raw_cmd:
    return None
  return raw_cmd.strip()


def _normalize_sync_config(raw_sync):
  """Normalizes ``sync`` configuration block with validated deterministic artifacts and regression sync flags."""
  sync_dict = raw_sync if isinstance(raw_sync, dict) else {}
  raw_auto_ff = sync_dict.get("autoFastForwardBeforeRegression")
  auto_ff = (
      raw_auto_ff
      if isinstance(raw_auto_ff, bool)
      else DEFAULT_SYNC_AUTO_FF_BEFORE_REGRESSION
  )
  raw_trial_merge = sync_dict.get("trialMergeBeforeRegressionOnSkip")
  trial_merge_on_skip = (
      raw_trial_merge
      if isinstance(raw_trial_merge, bool)
      else DEFAULT_SYNC_TRIAL_MERGE_BEFORE_REGRESSION
  )
  raw_artifacts = sync_dict.get("deterministicArtifacts")
  if not isinstance(raw_artifacts, list):
    return {
        "deterministicArtifacts": [],
        "autoFastForwardBeforeRegression": auto_ff,
        "trialMergeBeforeRegressionOnSkip": trial_merge_on_skip,
    }

  order = []
  by_path = {}
  for entry in raw_artifacts:
    if not isinstance(entry, dict):
      continue
    norm_path = _normalize_repo_artifact_path(entry.get("path"))
    if not norm_path:
      continue
    verify_cmd = _normalize_single_line_cmd(entry.get("verifyCmd"))
    if not verify_cmd:
      continue
    rebuild_cmd = _normalize_single_line_cmd(entry.get("rebuildCmd"))
    if rebuild_cmd is None:
      continue
    if norm_path not in by_path:
      order.append(norm_path)
    by_path[norm_path] = {
        "path": norm_path,
        "rebuildCmd": rebuild_cmd,
        "verifyCmd": verify_cmd,
    }
  return {
      "deterministicArtifacts": [by_path[p] for p in order],
      "autoFastForwardBeforeRegression": auto_ff,
      "trialMergeBeforeRegressionOnSkip": trial_merge_on_skip,
  }


def _apply_sync_env_overrides(
    sync_cfg, env: Optional[Mapping[str, str]] = None
):
  """Applies validated ``sync`` boolean environment overrides onto ``sync_cfg``."""
  source = os.environ if env is None else env
  applied = []
  for env_var, sync_key in SYNC_BOOL_ENV_MAPPINGS.items():
    parsed_bool = _parse_bool_env(source.get(env_var))
    if parsed_bool is not None:
      sync_cfg[sync_key] = parsed_bool
      applied.append((env_var, parsed_bool))
  return applied


def _normalize_scars_config(raw_scars, home_dir=None):
  """Normalizes ``scars`` config to ``databases``, ``queryLimit``, ``includeDormant``, and ``automationExposureThreshold``."""
  scars_dict = raw_scars if isinstance(raw_scars, dict) else {}
  raw_dbs = scars_dict.get("databases")
  if isinstance(raw_dbs, list):
    databases = _union_path_lists(raw_dbs, home_dir=home_dir)
  else:
    databases = list(DEFAULT_SCAR_DATABASES)
  query_limit = parse_scar_query_limit(
      scars_dict.get("queryLimit"), DEFAULT_SCAR_QUERY_LIMIT
  )
  raw_include_dormant = scars_dict.get("includeDormant")
  include_dormant = (
      raw_include_dormant
      if isinstance(raw_include_dormant, bool)
      else DEFAULT_SCAR_INCLUDE_DORMANT
  )
  automation_threshold = _parse_positive_int(
      scars_dict.get("automationExposureThreshold"),
      DEFAULT_SCAR_AUTOMATION_EXPOSURE_THRESHOLD,
  )
  return {
      "databases": databases,
      "queryLimit": query_limit,
      "includeDormant": include_dormant,
      "automationExposureThreshold": automation_threshold,
  }


def _apply_scars_env_overrides(
    scars_cfg, env: Optional[Mapping[str, str]] = None
):
  """Applies validated scars scalar environment overrides onto ``scars_cfg``."""
  source = os.environ if env is None else env
  applied = []
  raw_limit = source.get(SCARS_QUERY_LIMIT_ENV_VAR)
  if raw_limit is not None:
    parsed_limit = _parse_scar_query_limit_raw(raw_limit)
    if parsed_limit is not _SCAR_QUERY_LIMIT_UNSET:
      scars_cfg["queryLimit"] = parsed_limit
      applied_label = "unlimited" if parsed_limit is None else parsed_limit
      applied.append((SCARS_QUERY_LIMIT_ENV_VAR, applied_label))
  parsed_dormant = _parse_bool_env(source.get(SCARS_INCLUDE_DORMANT_ENV_VAR))
  if parsed_dormant is not None:
    scars_cfg["includeDormant"] = parsed_dormant
    applied.append((SCARS_INCLUDE_DORMANT_ENV_VAR, parsed_dormant))
  auto_threshold = _parse_positive_int(
      source.get(SCARS_AUTOMATION_EXPOSURE_THRESHOLD_ENV_VAR), None
  )
  if auto_threshold is not None:
    scars_cfg["automationExposureThreshold"] = auto_threshold
    applied.append((SCARS_AUTOMATION_EXPOSURE_THRESHOLD_ENV_VAR, auto_threshold))
  return applied


def _normalize_planning_config(raw_planning):
  """Normalizes ``planning`` configuration block to a validated ``bddMode``."""
  planning_dict = raw_planning if isinstance(raw_planning, dict) else {}
  raw_mode = planning_dict.get("bddMode")
  cleaned = raw_mode.strip().lower() if isinstance(raw_mode, str) else ""
  return {
      "bddMode": cleaned if cleaned in VALID_PLANNING_BDD_MODES else "",
  }


def _normalize_release_config(raw_release):
  """Normalizes ``release`` configuration block with safe defaults."""
  release_dict = raw_release if isinstance(raw_release, dict) else {}
  raw_prompt = release_dict.get("promptOnFinish")
  return {
      "promptOnFinish": raw_prompt if isinstance(raw_prompt, bool) else True,
  }


def _apply_release_env_overrides(
    release_cfg, env: Optional[Mapping[str, str]] = None
):
  """Applies validated release environment overrides onto ``release_cfg``."""
  source = os.environ if env is None else env
  applied = []
  parsed_bool = _parse_bool_env(source.get(RELEASE_PROMPT_ON_FINISH_ENV_VAR))
  if parsed_bool is not None:
    release_cfg["promptOnFinish"] = parsed_bool
    applied.append((RELEASE_PROMPT_ON_FINISH_ENV_VAR, parsed_bool))
  return applied


def _normalize_forge_edition(raw_edition) -> str:
  """Normalizes ``forge.edition`` to ``'ce'`` (default) or ``'ee'``."""
  if isinstance(raw_edition, str):
    cleaned = raw_edition.strip().lower()
    if cleaned in ("ce", "ee"):
      return cleaned
  return "ce"


def _normalize_forge_config(raw_forge):
  """Normalizes ``forge`` provider settings to validated strings."""
  forge_dict = raw_forge if isinstance(raw_forge, dict) else {}
  raw_provider = forge_dict.get("provider")
  provider = (
      raw_provider.strip().lower()
      if isinstance(raw_provider, str) and raw_provider.strip()
      else "auto"
  )
  raw_host = forge_dict.get("host")
  host = raw_host.strip() if isinstance(raw_host, str) else ""
  edition = _normalize_forge_edition(forge_dict.get("edition"))
  raw_token = forge_dict.get("tokenEnvVar")
  token_env_var = raw_token.strip() if isinstance(raw_token, str) else ""
  return {
      "provider": provider,
      "host": host,
      "edition": edition,
      "tokenEnvVar": token_env_var,
  }


def _apply_forge_env_overrides(
    forge_cfg, env: Optional[Mapping[str, str]] = None
):
  """Applies validated forge environment overrides onto ``forge_cfg``."""
  source = os.environ if env is None else env
  applied = []
  for env_var, forge_key in FORGE_STR_ENV_MAPPINGS.items():
    raw_val = source.get(env_var)
    if raw_val is not None and raw_val.strip():
      if forge_key == "edition":
        lowered = raw_val.strip().lower()
        if lowered not in ("ce", "ee"):
          continue
        cleaned = lowered
      elif forge_key == "provider":
        cleaned = raw_val.strip().lower()
      else:
        cleaned = raw_val.strip()
      forge_cfg[forge_key] = cleaned
      applied.append((env_var, cleaned))
  return applied


def _normalize_tracker_options(raw_options):
  """Normalizes ``tracker.options`` into a flat dict of scalar option values."""
  if not isinstance(raw_options, dict):
    return {}
  normalized = {}
  for raw_key, raw_val in raw_options.items():
    if not isinstance(raw_key, str):
      continue
    key = raw_key.strip()
    if not key or key.startswith("$comment"):
      continue
    if isinstance(raw_val, str):
      cleaned = raw_val.strip()
      if cleaned:
        normalized[key] = cleaned
    elif isinstance(raw_val, bool):
      normalized[key] = raw_val
    elif isinstance(raw_val, int):
      normalized[key] = raw_val
    elif isinstance(raw_val, float) and math.isfinite(raw_val):
      normalized[key] = raw_val
  return normalized


def _normalize_tracker_config(raw_tracker):
  """Normalizes ``tracker`` provider settings to validated strings, booleans, and options."""
  tracker_dict = raw_tracker if isinstance(raw_tracker, dict) else {}
  raw_provider = tracker_dict.get("provider")
  provider = (
      raw_provider.strip().lower()
      if isinstance(raw_provider, str) and raw_provider.strip()
      else "auto"
  )
  raw_base_url = tracker_dict.get("baseUrl")
  base_url = raw_base_url.strip() if isinstance(raw_base_url, str) else ""
  raw_project = tracker_dict.get("project")
  project = raw_project.strip() if isinstance(raw_project, str) else ""
  raw_token = tracker_dict.get("tokenEnvVar")
  token_env_var = raw_token.strip() if isinstance(raw_token, str) else ""
  raw_remote_claims = tracker_dict.get("enableRemoteClaims")
  enable_remote_claims = (
      raw_remote_claims if isinstance(raw_remote_claims, bool) else False
  )
  options = _normalize_tracker_options(tracker_dict.get("options"))
  return {
      "provider": provider,
      "baseUrl": base_url,
      "project": project,
      "tokenEnvVar": token_env_var,
      "enableRemoteClaims": enable_remote_claims,
      "options": options,
  }


def _apply_tracker_env_overrides(
    tracker_cfg, env: Optional[Mapping[str, str]] = None
):
  """Applies validated tracker environment overrides onto ``tracker_cfg``."""
  source = os.environ if env is None else env
  applied = []
  for env_var, tracker_key in TRACKER_STR_ENV_MAPPINGS.items():
    raw_val = source.get(env_var)
    if raw_val is not None and raw_val.strip():
      cleaned = (
          raw_val.strip().lower()
          if tracker_key == "provider"
          else raw_val.strip()
      )
      tracker_cfg[tracker_key] = cleaned
      applied.append((env_var, cleaned))
  for env_var, tracker_key in TRACKER_BOOL_ENV_MAPPINGS.items():
    parsed_bool = _parse_bool_env(source.get(env_var))
    if parsed_bool is not None:
      tracker_cfg[tracker_key] = parsed_bool
      applied.append((env_var, parsed_bool))
  return applied


def _normalize_guards_config(raw_guards):
  """Normalizes ``guards`` configuration block to validated guard modes."""
  guards_dict = raw_guards if isinstance(raw_guards, dict) else {}
  raw_mode = guards_dict.get("outputLimitMode")
  cleaned = raw_mode.strip().lower() if isinstance(raw_mode, str) else ""
  raw_sched_mode = guards_dict.get("schedulePollMode")
  cleaned_sched = (
      raw_sched_mode.strip().lower() if isinstance(raw_sched_mode, str) else ""
  )
  raw_inline_mode = guards_dict.get("inlineScriptMode")
  cleaned_inline = (
      raw_inline_mode.strip().lower()
      if isinstance(raw_inline_mode, str)
      else ""
  )
  raw_large_diff_max = guards_dict.get("largeDiffMaxLines")
  large_diff_max = _parse_non_negative_int(
      raw_large_diff_max, DEFAULT_GUARDS_LARGE_DIFF_MAX_LINES
  )
  return {
      "outputLimitMode": (
          cleaned
          if cleaned in VALID_GUARDS_OUTPUT_LIMIT_MODES
          else DEFAULT_GUARDS_OUTPUT_LIMIT_MODE
      ),
      "schedulePollMode": (
          cleaned_sched
          if cleaned_sched in VALID_GUARDS_SCHEDULE_POLL_MODES
          else DEFAULT_GUARDS_SCHEDULE_POLL_MODE
      ),
      "inlineScriptMode": (
          cleaned_inline
          if cleaned_inline in VALID_GUARDS_INLINE_SCRIPT_MODES
          else DEFAULT_GUARDS_INLINE_SCRIPT_MODE
      ),
      "largeDiffMaxLines": large_diff_max,
  }


def _apply_guards_env_overrides(
    guards_cfg, env: Optional[Mapping[str, str]] = None
):
  """Applies validated guards environment overrides onto ``guards_cfg``."""
  source = os.environ if env is None else env
  applied = []
  raw_mode = source.get(GUARDS_OUTPUT_LIMIT_MODE_ENV_VAR)
  if raw_mode is not None:
    cleaned = raw_mode.strip().lower()
    if cleaned in VALID_GUARDS_OUTPUT_LIMIT_MODES:
      guards_cfg["outputLimitMode"] = cleaned
      applied.append((GUARDS_OUTPUT_LIMIT_MODE_ENV_VAR, cleaned))
  raw_sched_mode = source.get(GUARDS_SCHEDULE_POLL_MODE_ENV_VAR)
  if raw_sched_mode is not None:
    cleaned_sched = raw_sched_mode.strip().lower()
    if cleaned_sched in VALID_GUARDS_SCHEDULE_POLL_MODES:
      guards_cfg["schedulePollMode"] = cleaned_sched
      applied.append((GUARDS_SCHEDULE_POLL_MODE_ENV_VAR, cleaned_sched))
  raw_inline_mode = source.get(GUARDS_INLINE_SCRIPT_MODE_ENV_VAR)
  if raw_inline_mode is not None:
    cleaned_inline = raw_inline_mode.strip().lower()
    if cleaned_inline in VALID_GUARDS_INLINE_SCRIPT_MODES:
      guards_cfg["inlineScriptMode"] = cleaned_inline
      applied.append((GUARDS_INLINE_SCRIPT_MODE_ENV_VAR, cleaned_inline))
  raw_large_diff_max = source.get(GUARDS_LARGE_DIFF_MAX_LINES_ENV_VAR)
  if raw_large_diff_max is not None:
    parsed_large_diff = _parse_non_negative_int(raw_large_diff_max, None)
    if parsed_large_diff is not None:
      guards_cfg["largeDiffMaxLines"] = parsed_large_diff
      applied.append((GUARDS_LARGE_DIFF_MAX_LINES_ENV_VAR, parsed_large_diff))
  return applied


def _normalize_semgrep_config(raw_semgrep, home_dir=None):
  """Normalizes ``semgrep`` configuration block to validated rule lists, Pro toggle, and concurrency settings."""
  semgrep_dict = raw_semgrep if isinstance(raw_semgrep, dict) else {}
  extra_rule_dirs = _union_path_lists(
      semgrep_dict.get("extraRuleDirs"), home_dir=home_dir
  )
  extra_configs = _union_str_lists(semgrep_dict.get("extraConfigs"))
  raw_pro = semgrep_dict.get("enablePro")
  enable_pro = raw_pro if isinstance(raw_pro, bool) else False
  jobs = _parse_auto_or_positive_int(
      semgrep_dict.get("jobs"), DEFAULT_SEMGREP_JOBS
  )
  max_concurrent = _parse_auto_or_positive_int(
      semgrep_dict.get("maxConcurrentRuns"), DEFAULT_SEMGREP_MAX_CONCURRENT_RUNS
  )
  rule_timeout = _parse_finite_float(
      semgrep_dict.get("ruleTimeoutSeconds"),
      DEFAULT_SEMGREP_RULE_TIMEOUT_SECONDS,
      min_val=0.0,
      strict_gt=True,
  )
  lock_wait = _parse_finite_float(
      semgrep_dict.get("lockWaitSeconds"),
      DEFAULT_SEMGREP_LOCK_WAIT_SECONDS,
      min_val=0.0,
      strict_gt=False,
  )
  return {
      "extraRuleDirs": extra_rule_dirs,
      "extraConfigs": extra_configs,
      "enablePro": enable_pro,
      "jobs": jobs,
      "maxConcurrentRuns": max_concurrent,
      "ruleTimeoutSeconds": rule_timeout,
      "lockWaitSeconds": lock_wait,
  }


def _apply_semgrep_env_overrides(
    semgrep_cfg, env: Optional[Mapping[str, str]] = None, home_dir=None
):
  """Applies validated ``semgrep`` environment overrides onto ``semgrep_cfg``."""
  source = os.environ if env is None else env
  applied = []
  extra_dirs = _parse_csv_env(SEMGREP_EXTRA_RULE_DIRS_ENV_VAR, env=source)
  if extra_dirs:
    semgrep_cfg["extraRuleDirs"] = _union_path_lists(
        semgrep_cfg.get("extraRuleDirs"), extra_dirs, home_dir=home_dir
    )
    applied.append((SEMGREP_EXTRA_RULE_DIRS_ENV_VAR, ",".join(extra_dirs)))
  extra_configs = _parse_csv_env(SEMGREP_EXTRA_CONFIGS_ENV_VAR, env=source)
  if extra_configs:
    semgrep_cfg["extraConfigs"] = _union_str_lists(
        semgrep_cfg.get("extraConfigs"), extra_configs
    )
    applied.append((SEMGREP_EXTRA_CONFIGS_ENV_VAR, ",".join(extra_configs)))
  parsed_pro = _parse_bool_env(source.get(SEMGREP_ENABLE_PRO_ENV_VAR))
  if parsed_pro is not None:
    semgrep_cfg["enablePro"] = parsed_pro
    applied.append((SEMGREP_ENABLE_PRO_ENV_VAR, parsed_pro))
  raw_jobs = source.get(SEMGREP_JOBS_ENV_VAR)
  if raw_jobs is not None:
    parsed_jobs = _parse_auto_or_positive_int(raw_jobs, None)
    if parsed_jobs is not None:
      semgrep_cfg["jobs"] = parsed_jobs
      applied.append((SEMGREP_JOBS_ENV_VAR, parsed_jobs))
  raw_max_conc = source.get(SEMGREP_MAX_CONCURRENT_ENV_VAR)
  if raw_max_conc is not None:
    parsed_max_conc = _parse_auto_or_positive_int(raw_max_conc, None)
    if parsed_max_conc is not None:
      semgrep_cfg["maxConcurrentRuns"] = parsed_max_conc
      applied.append((SEMGREP_MAX_CONCURRENT_ENV_VAR, parsed_max_conc))
  raw_rule_timeout = source.get(SEMGREP_RULE_TIMEOUT_ENV_VAR)
  if raw_rule_timeout is not None:
    parsed_timeout = _parse_finite_float(
        raw_rule_timeout, None, min_val=0.0, strict_gt=True
    )
    if parsed_timeout is not None:
      semgrep_cfg["ruleTimeoutSeconds"] = parsed_timeout
      applied.append((SEMGREP_RULE_TIMEOUT_ENV_VAR, parsed_timeout))
  raw_lock_wait = source.get(SEMGREP_LOCK_WAIT_ENV_VAR)
  if raw_lock_wait is not None:
    parsed_wait = _parse_finite_float(
        raw_lock_wait, None, min_val=0.0, strict_gt=False
    )
    if parsed_wait is not None:
      semgrep_cfg["lockWaitSeconds"] = parsed_wait
      applied.append((SEMGREP_LOCK_WAIT_ENV_VAR, parsed_wait))
  return applied


def _normalize_notifications_config(raw_notifications):
  """Normalizes ``notifications`` configuration block to validated audio alert settings."""
  notif_dict = (
      raw_notifications if isinstance(raw_notifications, dict) else {}
  )
  raw_sound = notif_dict.get("soundFile")
  sound_file = (
      raw_sound.strip()
      if isinstance(raw_sound, str)
      else DEFAULT_NOTIFICATIONS_SOUND_FILE
  )
  raw_finish = notif_dict.get("finishSoundFile")
  finish_sound_file = (
      raw_finish.strip()
      if isinstance(raw_finish, str)
      else DEFAULT_NOTIFICATIONS_FINISH_SOUND_FILE
  )
  raw_log = notif_dict.get("logFile")
  log_file = (
      raw_log.strip()
      if isinstance(raw_log, str)
      else DEFAULT_NOTIFICATIONS_LOG_FILE
  )
  raw_flash = notif_dict.get("flashTerminal")
  flash_terminal = (
      raw_flash
      if isinstance(raw_flash, bool)
      else DEFAULT_NOTIFICATIONS_FLASH_TERMINAL
  )
  normalized = {
      "soundFile": sound_file,
      "finishSoundFile": finish_sound_file,
      "logFile": log_file,
      "flashTerminal": flash_terminal,
  }
  for key in ("onAskQuestion", "onStop", "onError", "activeTicketOnly"):
    raw_flag = notif_dict.get(key)
    normalized[key] = raw_flag if isinstance(raw_flag, bool) else True
  return normalized


def _apply_notifications_env_overrides(
    notifications_cfg, env: Optional[Mapping[str, str]] = None
):
  """Applies validated ``notifications`` environment overrides onto ``notifications_cfg``."""
  source = os.environ if env is None else env
  applied = []
  for env_var, key in (
      (NOTIFICATIONS_SOUND_FILE_ENV_VAR, "soundFile"),
      (NOTIFICATIONS_FINISH_SOUND_FILE_ENV_VAR, "finishSoundFile"),
      (NOTIFICATIONS_LOG_FILE_ENV_VAR, "logFile"),
  ):
    if env_var in source:
      raw_val = source.get(env_var)
      if isinstance(raw_val, str):
        cleaned = raw_val.strip()
        notifications_cfg[key] = cleaned
        applied.append((env_var, cleaned))
  for env_var, key in NOTIFICATIONS_BOOL_ENV_MAPPINGS.items():
    parsed = _parse_bool_env(source.get(env_var))
    if parsed is not None:
      notifications_cfg[key] = parsed
      applied.append((env_var, parsed))
  return applied


def _normalize_packs_overrides(raw_overrides):
  """Normalizes per-pack ``packs.overrides`` mapping without mutating inputs."""
  if not isinstance(raw_overrides, dict):
    return {}
  normalized = {}
  for pack_id, raw_entry in raw_overrides.items():
    if not isinstance(pack_id, str):
      continue
    cleaned_id = pack_id.strip()
    if not cleaned_id or cleaned_id.startswith("$comment"):
      continue
    if not isinstance(raw_entry, dict):
      continue
    entry = {}
    raw_enf = raw_entry.get("enforcement")
    if isinstance(raw_enf, str):
      cleaned_enf = raw_enf.strip().lower()
      if cleaned_enf in VALID_PACKS_ENFORCEMENT_MODES:
        entry["enforcement"] = cleaned_enf
    if "includePaths" in raw_entry:
      inc_paths = _union_str_lists(raw_entry.get("includePaths"))
      if inc_paths:
        entry["includePaths"] = inc_paths
    if "gateEnvAllowlist" in raw_entry:
      env_allow = _normalize_env_var_allowlist(raw_entry.get("gateEnvAllowlist"))
      if env_allow:
        entry["gateEnvAllowlist"] = env_allow
    if entry:
      normalized[cleaned_id] = copy.deepcopy(entry)
  return normalized


def _normalize_packs_config(raw_packs, home_dir=None):
  """Normalizes ``packs`` configuration block to validated opt-in pack settings."""
  packs_dict = raw_packs if isinstance(raw_packs, dict) else {}
  enabled = _union_str_lists(packs_dict.get("enabled"))
  disabled = _union_str_lists(packs_dict.get("disabled"))
  paths = _union_path_lists(packs_dict.get("paths"), home_dir=home_dir)
  raw_enf = packs_dict.get("enforcement")
  enforcement = DEFAULT_PACKS_ENFORCEMENT
  if isinstance(raw_enf, str):
    cleaned_enf = raw_enf.strip().lower()
    if cleaned_enf in VALID_PACKS_ENFORCEMENT_MODES:
      enforcement = cleaned_enf
  gate_env_allowlist = _normalize_env_var_allowlist(
      packs_dict.get("gateEnvAllowlist")
  )
  overrides = _normalize_packs_overrides(packs_dict.get("overrides"))
  return {
      "enabled": enabled,
      "disabled": disabled,
      "paths": paths,
      "enforcement": enforcement,
      "gateEnvAllowlist": gate_env_allowlist,
      "overrides": overrides,
  }


def _apply_packs_env_overrides(
    packs_cfg, env: Optional[Mapping[str, str]] = None, home_dir=None
):
  """Applies validated ``packs`` environment overrides onto ``packs_cfg``."""
  source = os.environ if env is None else env
  applied = []
  env_enabled = _parse_csv_env(PACKS_ENABLED_ENV_VAR, env=source)
  if env_enabled:
    packs_cfg["enabled"] = _union_str_lists(
        env_enabled, packs_cfg.get("enabled")
    )
    applied.append((PACKS_ENABLED_ENV_VAR, ",".join(env_enabled)))
  env_disabled = _parse_csv_env(PACKS_DISABLED_ENV_VAR, env=source)
  if env_disabled:
    packs_cfg["disabled"] = _union_str_lists(
        env_disabled, packs_cfg.get("disabled")
    )
    applied.append((PACKS_DISABLED_ENV_VAR, ",".join(env_disabled)))
  env_paths = _parse_csv_env(PACKS_PATHS_ENV_VAR, env=source)
  if env_paths:
    packs_cfg["paths"] = _union_path_lists(
        env_paths, packs_cfg.get("paths"), home_dir=home_dir
    )
    applied.append((PACKS_PATHS_ENV_VAR, ",".join(env_paths)))
  raw_enf = source.get(PACKS_ENFORCEMENT_ENV_VAR)
  if raw_enf is not None:
    cleaned_enf = raw_enf.strip().lower()
    if cleaned_enf in VALID_PACKS_ENFORCEMENT_MODES:
      packs_cfg["enforcement"] = cleaned_enf
      applied.append((PACKS_ENFORCEMENT_ENV_VAR, cleaned_enf))
  env_gate_allow = _normalize_env_var_allowlist(
      _parse_csv_env(PACKS_GATE_ENV_ALLOWLIST_ENV_VAR, env=source)
  )
  if env_gate_allow:
    packs_cfg["gateEnvAllowlist"] = _normalize_env_var_allowlist(
        env_gate_allow, packs_cfg.get("gateEnvAllowlist")
    )
    applied.append(
        (PACKS_GATE_ENV_ALLOWLIST_ENV_VAR, ",".join(env_gate_allow))
    )
  return applied
