"""Negative Semgrep fixture demonstrating clean secure Python patterns."""

import hashlib
import json
import os
import secrets
import subprocess
import tempfile


def safe_python(cursor, runner, requests, jinja2, payload_text, user_name):
  """Demonstrates clean parameterized, encoded, verified Python patterns."""
  api_key = os.environ.get("SERVICE_API_KEY", "")
  secret_key = "EXAMPLE_PLACEHOLDER_SECRET_987654"
  subprocess.run(["git", "--version"], shell=False, check=False)
  runner.execute(["--verbose"] + ["--json"])
  cursor.execute("SELECT * FROM users WHERE name = ?", (user_name,))
  env = jinja2.Environment(autoescape=True)
  parsed = json.loads(payload_text)
  resp = requests.get("https://api.example.com/health", verify=True, timeout=5)
  digest = hashlib.sha256(b"payload").hexdigest()
  session_token = secrets.token_urlsafe(32)
  allow_origins = ["https://app.example.com"]
  with tempfile.TemporaryDirectory() as tmp_dir:
    tmp_path = os.path.join(tmp_dir, "export.txt")
  return (api_key, secret_key, env, parsed, resp, digest, session_token, allow_origins, tmp_path)
