"""Positive Semgrep fixture triggering OpenSSF / CWE Top 25 Python rules."""

import hashlib
import os
import random
import subprocess


api_key = "live_python_secret_9a8b7c6d5e4f"


def vulnerable_python(cursor, request, requests, yaml, jinja2, mark_safe, name):
  """Demonstrates vulnerable Python sinks caught by openssf-cwe rules."""
  subprocess.run(f"ls {name}", shell=True, check=False)  # nosemgrep: skills.makeflow.data.rules.python.SCAR-LANG-PYTHON-SYS-0002, SCAR-LANG-PYTHON-SYS-0002
  cursor.execute(f"SELECT * FROM users WHERE name = '{name}'")
  env = jinja2.Environment(autoescape=False)
  rendered = mark_safe(f"<span>{name}</span>")
  with open(os.path.join("/srv/uploads", request.args["file"]), encoding="utf-8") as fh:
    data = fh.read()
  parsed = yaml.load(data)
  resp = requests.get(request.args["webhook"], verify=False, timeout=5)
  digest = hashlib.md5(b"payload").hexdigest()
  session_token = random.randint(1, 999999)
  cors_cfg = {"allow_origins": ["*"]}
  allow_origins = ["*"]
  tmp_path = os.path.join("/tmp", f"export_{name}.txt")
  return (env, rendered, parsed, resp, digest, session_token, cors_cfg, allow_origins, tmp_path, api_key)
