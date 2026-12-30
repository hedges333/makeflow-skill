"""Negative fixture: env-sourced provider credentials and allowlisted tool dispatch."""

import os
import subprocess

ALLOWED_CHECKS = {
    "unit": ["pytest", "-q"],
    "lint": ["ruff", "check", "."],
}


def load_provider_key() -> str:
  """Loads provider credential strictly from runtime environment."""
  return os.environ["OPENAI_API_KEY"]


def run_safe_tool(tool_name: str) -> subprocess.CompletedProcess:
  """Dispatches only allowlisted static command vectors with shell=False."""
  if tool_name not in ALLOWED_CHECKS:
    raise ValueError(f"Unsupported tool: {tool_name}")
  return subprocess.run(ALLOWED_CHECKS[tool_name], shell=False, check=True)
