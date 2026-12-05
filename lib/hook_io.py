"""Zero-dependency leaf helpers for Antigravity hook stdin/stdout payloads (GH-392).

Provides JSON payload decoding, workspace context extraction, and
``injectSteps`` systemMessage formatting shared by ``SessionStart`` and
``PreInvocation`` hooks without importing Makeflow state or gate modules.
"""

import json
from typing import Any, Dict, List, TextIO, Tuple


def read_hook_payload(stream: TextIO) -> Dict[str, Any]:
  """Reads and decodes a JSON hook payload dictionary from ``stream``.

  Args:
    stream: Input text stream supplying the Antigravity hook stdin payload.

  Returns:
    Decoded dictionary payload, or an empty dictionary when input is blank or
    decodes to a non-dict JSON value.

  Raises:
    json.JSONDecodeError: If non-empty input is not valid JSON.
  """
  input_text = stream.read()
  payload = json.loads(input_text) if input_text.strip() else {}
  if not isinstance(payload, dict):
    return {}
  return payload


def extract_hook_workspace_context(
    payload: Dict[str, Any],
) -> Tuple[List[str], str]:
  """Extracts validated workspace paths and artifact directory from a hook payload.

  Args:
    payload: Decoded Antigravity hook JSON dictionary.

  Returns:
    Tuple of ``(workspace_paths, artifact_dir)`` containing only non-empty
    strings.
  """
  raw_paths = payload.get("workspacePaths")
  if isinstance(raw_paths, list):
    workspace_paths = [p for p in raw_paths if isinstance(p, str) and p]
  else:
    workspace_paths = []

  raw_artifact_dir = payload.get("artifactDirectoryPath", "")
  artifact_dir = raw_artifact_dir if isinstance(raw_artifact_dir, str) else ""
  return workspace_paths, artifact_dir


def format_system_message_payload(message: str) -> Dict[str, Any]:
  """Builds an Antigravity ``injectSteps`` payload carrying one system message.

  Args:
    message: System message text injected into the conversation trajectory.

  Returns:
    Hook stdout dictionary ready for ``json.dumps``.
  """
  return {"injectSteps": [{"systemMessage": {"systemMessage": message}}]}
