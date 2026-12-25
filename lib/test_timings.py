"""Timing manifest I/O, fallback weight estimation, and greedy LPT sharding (GH-679).

Provides stdlib helpers for optional per-module JSON timing manifests.
Loads manifests fail-safely and writes sorted 2-decimal files atomically.
Estimates fallback weights for unrecorded files and assigns balanced LPT shards.
"""

import heapq
import json
import logging
import math
from pathlib import Path
import statistics
from typing import Dict, List, Mapping, Optional, Sequence, Tuple, Union

from lib.active_state import atomic_write_text

logger = logging.getLogger(__name__)
logger.addHandler(logging.NullHandler())


def _is_valid_duration(value: object) -> bool:
  """Returns True when ``value`` is a finite non-negative non-bool number."""
  if isinstance(value, bool) or not isinstance(value, (int, float)):
    return False
  try:
    numeric = float(value)
  except OverflowError:
    return False
  return math.isfinite(numeric) and numeric >= 0.0


def _relative_posix_label(module_path: Path, resolved_root: Path) -> str:
  """Returns the POSIX path of ``module_path`` relative to ``resolved_root``."""
  try:
    return Path(module_path).resolve().relative_to(resolved_root).as_posix()
  except ValueError:
    return Path(module_path).as_posix()


def load_test_timings(timings_file: Union[str, Path]) -> Dict[str, float]:
  """Loads an optional JSON mapping of relative POSIX test paths to float seconds.

  Returns an empty dict when the file is missing, empty, unreadable, or invalid.
  Skips entries with empty keys, booleans, non-numeric, non-finite, or negative values.
  Enforces ``SCAR-LANG-PYTHON-I18N-0001``, ``SCAR-LANG-PYTHON-MATH-0001``, and ``SCAR-DATA-0008``.

  Args:
    timings_file: Path to the JSON timing manifest file.

  Returns:
    Dictionary mapping non-empty relative POSIX path keys to finite non-negative
    float durations in seconds.
  """
  path = Path(timings_file)
  try:
    raw = path.read_text(encoding="utf-8")
  except (OSError, UnicodeDecodeError) as exc:
    logger.debug("Skipping unreadable timings manifest %s: %s", path, exc)
    return {}

  if not raw.strip():
    return {}

  try:
    parsed = json.loads(raw)
  except (ValueError, json.JSONDecodeError) as exc:
    logger.debug("Ignoring malformed timings manifest %s: %s", path, exc)
    return {}

  if not isinstance(parsed, dict):
    logger.debug("Ignoring non-object timings manifest %s", path)
    return {}

  sanitized: Dict[str, float] = {}
  for key, value in parsed.items():
    if not isinstance(key, str) or not key:
      continue
    if not _is_valid_duration(value):
      continue
    sanitized[key] = float(value)
  return sanitized


def write_test_timings(
    timings_file: Union[str, Path],
    timings: Mapping[str, float],
) -> Dict[str, float]:
  """Atomically writes a deterministic sorted 2-decimal JSON timing manifest.

  Strictly validates keys and finite non-negative numeric values before writing
  via temporary file, fsync, and ``os.replace`` (SCAR-ARCH-0024, SCAR-TOOL-0013,
  SCAR-LANG-PYTHON-WIRE-0001).

  Args:
    timings_file: Destination path for the JSON timing manifest.
    timings: Mapping of relative POSIX test paths to duration values in seconds.

  Returns:
    Sorted dictionary of persisted path keys and rounded 2-decimal float seconds.

  Raises:
    ValueError: If ``timings`` is not a mapping or contains invalid keys or values.
  """
  if not isinstance(timings, Mapping):
    raise ValueError(f"timings must be a mapping, got {type(timings).__name__}")

  normalized: Dict[str, float] = {}
  for key, value in timings.items():
    if not isinstance(key, str) or not key:
      raise ValueError(f"Timing manifest key must be a non-empty string, got {key!r}")
    if not _is_valid_duration(value):
      raise ValueError(
          f"Timing duration for {key!r} must be a finite non-negative number, got {value!r}"
      )
    normalized[key] = round(float(value), 2) + 0.0

  sorted_payload = dict(sorted(normalized.items()))
  serialized = (
      json.dumps(sorted_payload, indent=2, sort_keys=True, allow_nan=False) + "\n"
  )
  atomic_write_text(
      str(Path(timings_file)),
      serialized,
      prefix=".tmp_timings_",
      suffix=".json",
  )
  return sorted_payload


def resolve_module_weights(
    modules: Sequence[Path],
    tests_dir: Union[str, Path],
    timings: Mapping[str, float],
) -> Dict[Path, float]:
  """Resolves deterministic duration weights in seconds for discovered modules.

  Recorded modules keep their measured timing from ``timings``.
  Unrecorded modules use ``size_bytes * median(duration / size_bytes)`` across matched positive-size files.
  Zero-byte matched files fall back to median matched duration.
  Returns ``{}`` when zero modules match so callers use byte-size serpentine order.

  Args:
    modules: Sequence of discovered test module paths.
    tests_dir: Root tests directory used to compute relative POSIX path keys.
    timings: Mapping of relative POSIX test paths to recorded durations in seconds.

  Returns:
    Dictionary mapping each ``Path`` in ``modules`` to its resolved float weight
    in seconds, or ``{}`` when no module matches ``timings``.
  """
  if not modules or not timings:
    return {}

  sanitized: Dict[str, float] = {
      key: float(val)
      for key, val in timings.items()
      if isinstance(key, str) and key and _is_valid_duration(val)
  }
  if not sanitized:
    return {}

  resolved_root = Path(tests_dir).resolve()
  labels: List[str] = []
  sizes: List[int] = []
  matched_durations: List[float] = []
  matched_rates: List[float] = []

  for module_path in modules:
    rel_posix = _relative_posix_label(module_path, resolved_root)
    labels.append(rel_posix)
    try:
      size_bytes = Path(module_path).stat().st_size
    except OSError:
      size_bytes = 0
    sizes.append(size_bytes)

    if rel_posix in sanitized:
      duration = sanitized[rel_posix]
      matched_durations.append(duration)
      if size_bytes > 0:
        matched_rates.append(duration / size_bytes)

  if not matched_durations:
    return {}

  median_rate: Optional[float] = (
      statistics.median(matched_rates) if matched_rates else None
  )
  median_duration: float = statistics.median(matched_durations)

  weights: Dict[Path, float] = {}
  for module_path, rel_posix, size_bytes in zip(modules, labels, sizes):
    if rel_posix in sanitized:
      weights[module_path] = sanitized[rel_posix]
    elif median_rate is not None:
      weights[module_path] = float(size_bytes) * median_rate
    else:
      weights[module_path] = median_duration
  return weights


def select_lpt_shard_indices(
    weighted_items: Sequence[Tuple[str, float]],
    shard_index: int,
    shard_total: int,
) -> List[int]:
  """Selects item indices for one shard using greedy LPT bin-packing.

  Processes items in descending weight order with label and index tie-breaking.
  Assigns each item to the shard bin with the lowest accumulated load and lowest index.
  Guarantees an exact partition across ``1..shard_total`` with zero duplicates or drops.

  Args:
    weighted_items: Sequence of ``(label, weight_seconds)`` tuples.
    shard_index: 1-based shard index to select (``1 <= shard_index <= shard_total``).
    shard_total: Total number of shards (``>= 1``).

  Returns:
    List of 0-based indices into ``weighted_items`` assigned to ``shard_index``,
    ordered in descending weight execution order.

  Raises:
    ValueError: If shard bounds are invalid or any item weight is invalid.
  """
  if isinstance(shard_index, bool) or not isinstance(shard_index, int):
    raise ValueError(f"shard_index must be an integer, got {shard_index!r}")
  if isinstance(shard_total, bool) or not isinstance(shard_total, int):
    raise ValueError(f"shard_total must be an integer, got {shard_total!r}")
  if shard_total < 1 or shard_index < 1 or shard_index > shard_total:
    raise ValueError(
        f"shard_index/shard_total must satisfy 1 <= index <= total, got {shard_index}/{shard_total}"
    )

  if not weighted_items:
    return []

  ordered: List[Tuple[float, str, int]] = []
  for idx, (label, weight) in enumerate(weighted_items):
    if not isinstance(label, str):
      raise ValueError(f"Item label at index {idx} must be a string, got {label!r}")
    if not _is_valid_duration(weight):
      raise ValueError(
          f"Item weight for {label!r} must be a finite non-negative number, got {weight!r}"
      )
    ordered.append((-float(weight), label, idx))

  ordered.sort()

  heap: List[Tuple[float, int]] = [(0.0, slot) for slot in range(shard_total)]
  target_slot = shard_index - 1
  selected: List[int] = []
  for neg_weight, _label, orig_idx in ordered:
    load, slot = heapq.heappop(heap)
    if slot == target_slot:
      selected.append(orig_idx)
    heapq.heappush(heap, (load + (-neg_weight), slot))
  return selected
