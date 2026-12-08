"""Per-ticket synthetic scar session ledger and reminder formatting (GH-317).

Encapsulates in-memory and ``loaded_scars.json`` session state inside
``ScarSessionLedger`` so tests can instantiate isolated ledgers without global
state leakage while preserving module-level helper compatibility.
"""

import json
import os
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from lib.config.agent_paths import safe_abspath
from lib.config.defaults import DEFAULT_SCAR_QUERY_LIMIT
from lib.ticket_state import TicketStateStore


def detect_active_ticket_id(state_dir: Optional[str]) -> str:
  """Extracts the active ticket ID from ``<state_dir>/10_ticket.json`` if present.

  Args:
    state_dir: Path to ``.workflow/state`` directory.

  Returns:
    Active ticket identifier string, or empty string when absent.
  """
  if not state_dir or not os.path.isdir(state_dir):
    return ""
  meta = TicketStateStore(state_dir).load()
  return meta.ticket_id if meta is not None else ""


def _normalize_session_key(
    state_dir: Optional[str],
    session_key: Optional[str],
) -> str:
  """Normalizes the in-memory scar session ledger key without touching CWD."""
  if state_dir:
    return safe_abspath(state_dir)
  if session_key:
    return str(session_key)
  return "default"


class ScarSessionLedger:
  """Manages per-ticket loaded scar IDs in ``loaded_scars.json`` or isolated memory."""

  def __init__(
      self, store: Optional[Dict[str, Set[str]]] = None
  ) -> None:
    """Initializes a session ledger backed by an isolated in-memory mapping.

    Args:
      store: Optional external dictionary mapping normalized session keys to
        sets of loaded scar IDs.
    """
    self._memory_store: Dict[str, Set[str]] = (
        store if store is not None else {}
    )

  def load(
      self,
      state_dir: Optional[str] = None,
      session_key: Optional[str] = None,
  ) -> Set[str]:
    """Loads scar IDs already returned during the current ticket session.

    Args:
      state_dir: Optional ``.workflow/state`` directory for persistent ledger.
      session_key: Optional fallback logical key for in-memory session storage.

    Returns:
      Set of previously loaded scar IDs.
    """
    if state_dir and os.path.isdir(state_dir):
      ledger_path = os.path.join(state_dir, "loaded_scars.json")
      active_ticket = detect_active_ticket_id(state_dir)
      if os.path.isfile(ledger_path):
        try:
          with open(ledger_path, "r", encoding="utf-8") as f:
            data = json.load(f)
          if isinstance(data, dict):
            recorded_ticket = str(data.get("ticketId") or "")
            if recorded_ticket == active_ticket:
              ids = data.get("loadedIds")
              if isinstance(ids, list):
                return {str(x) for x in ids if str(x).strip()}
            return set()
        except (OSError, ValueError, TypeError):
          return set()
      return set()

    key = _normalize_session_key(state_dir, session_key)
    return set(self._memory_store.get(key, set()))

  def save(
      self,
      loaded_ids: Iterable[str],
      state_dir: Optional[str] = None,
      session_key: Optional[str] = None,
  ) -> None:
    """Persists loaded scar IDs to ``<state_dir>/loaded_scars.json`` or memory.

    Args:
      loaded_ids: Iterable of scar IDs loaded during the current ticket session.
      state_dir: Optional ``.workflow/state`` directory for disk persistence.
      session_key: Optional fallback logical key for in-memory session storage.
    """
    clean_ids = sorted({str(x).strip() for x in loaded_ids if str(x).strip()})
    key = _normalize_session_key(state_dir, session_key)
    self._memory_store[key] = set(clean_ids)

    if state_dir and os.path.isdir(state_dir):
      ledger_path = os.path.join(state_dir, "loaded_scars.json")
      payload = {
          "ticketId": detect_active_ticket_id(state_dir),
          "loadedIds": clean_ids,
      }
      try:
        with open(ledger_path, "w", encoding="utf-8") as f:
          json.dump(payload, f, indent=2)
      except OSError:
        pass


_IN_MEMORY_LOADED_SCARS: Dict[str, Set[str]] = {}
_DEFAULT_SESSION_LEDGER = ScarSessionLedger(_IN_MEMORY_LOADED_SCARS)


def load_session_scars(
    state_dir: Optional[str] = None,
    session_key: Optional[str] = None,
) -> Set[str]:
  """Loads scar IDs already returned during the current ticket session.

  Reads persistent ``<state_dir>/loaded_scars.json`` when ``state_dir`` exists;
  otherwise falls back to the in-memory session ledger keyed by normalized
  ``state_dir`` or verbatim logical ``session_key``.

  Args:
    state_dir: Optional ``.workflow/state`` directory for persistent ledger.
    session_key: Optional fallback logical key for in-memory session storage.

  Returns:
    Set of previously loaded scar IDs.
  """
  return _DEFAULT_SESSION_LEDGER.load(
      state_dir=state_dir, session_key=session_key
  )


def save_session_scars(
    loaded_ids: Iterable[str],
    state_dir: Optional[str] = None,
    session_key: Optional[str] = None,
) -> None:
  """Persists loaded scar IDs to ``<state_dir>/loaded_scars.json`` or memory.

  Preserves logical ``session_key`` tokens verbatim when ``state_dir`` is not
  supplied so in-memory persistence remains resilient under deleted CWDs.

  Args:
    loaded_ids: Iterable of scar IDs loaded during the current ticket session.
    state_dir: Optional ``.workflow/state`` directory for disk persistence.
    session_key: Optional fallback logical key for in-memory session storage.
  """
  _DEFAULT_SESSION_LEDGER.save(
      loaded_ids, state_dir=state_dir, session_key=session_key
  )


def format_loaded_scar_reminder(scar: Dict[str, Any]) -> Dict[str, Any]:
  """Formats a compact reminder dictionary for an already-loaded scar.

  Args:
    scar: Full structured scar dictionary.

  Returns:
    Compact reminder dictionary retaining IDs, targets, and ``socratic_probe``.
  """
  scar_id = str(scar.get("id", ""))
  title = str(scar.get("title", ""))
  probe = str(scar.get("socraticProbe") or scar.get("socratic_probe") or "")
  return {
      "id": scar_id,
      "ssId": scar.get("ssId") if "ssId" in scar else scar.get("ss_id"),
      "ss_id": scar.get("ss_id") if "ss_id" in scar else scar.get("ssId"),
      "title": title,
      "category": scar.get("category", ""),
      "categorySlug": scar.get("categorySlug", ""),
      "source": scar.get("source", "upstream"),
      "originalId": scar.get("originalId"),
      "original_id": scar.get("original_id"),
      "workflowPhases": scar.get("workflowPhases", []),
      "workflow_phases": scar.get("workflow_phases", []),
      "ssTargets": scar.get("ssTargets", []),
      "ss_targets": scar.get("ss_targets", []),
      "mfTargets": scar.get("mfTargets", []),
      "mf_targets": scar.get("mf_targets", []),
      "keywords": scar.get("keywords", []),
      "languages": scar.get("languages", []),
      "frameworks": scar.get("frameworks", []),
      "diagnosticCodes": scar.get("diagnosticCodes", []),
      "diagnostic_codes": scar.get("diagnostic_codes", []),
      "alreadyLoaded": True,
      "reminder": (
          f"Scar {scar_id} ({title}) was already loaded in this session. "
          "Refer to its reflex and socratic_probe in your context or .workflow/state/ cards."
      ),
      "socraticProbe": probe,
      "socratic_probe": probe,
  }


def partition_session_scars(
    matches: Sequence[Dict[str, Any]],
    loaded_ids: Set[str],
    limit: int = DEFAULT_SCAR_QUERY_LIMIT,
    refresh_loaded: bool = False,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], Set[str]]:
  """Partitions query matches into newly loaded scars and already-loaded reminders.

  Args:
    matches: Ordered list of matching scar dictionaries.
    loaded_ids: Set of scar IDs already returned in this session.
    limit: Maximum number of results to emit (default 25).
    refresh_loaded: When True, emit full scar payloads even if previously loaded.

  Returns:
    Tuple of ``(selected_scars, already_loaded_reminders, updated_loaded_ids)``.
  """
  eff_limit = max(1, limit)
  if refresh_loaded:
    selected = list(matches[:eff_limit])
    updated = set(loaded_ids) | {
        str(m["id"]) for m in selected if m.get("id")
    }
    return selected, [], updated

  new_scars: List[Dict[str, Any]] = []
  already_loaded: List[Dict[str, Any]] = []
  for m in matches:
    m_id = str(m.get("id", ""))
    if m_id in loaded_ids:
      already_loaded.append(format_loaded_scar_reminder(m))
    else:
      new_scars.append(m)

  selected_new = new_scars[:eff_limit]
  updated_loaded = set(loaded_ids) | {
      str(m["id"]) for m in selected_new if m.get("id")
  }
  if selected_new:
    return selected_new, already_loaded, updated_loaded
  if already_loaded:
    rem_slice = already_loaded[:eff_limit]
    return rem_slice, rem_slice, updated_loaded
  return [], [], updated_loaded
