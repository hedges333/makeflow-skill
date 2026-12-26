#!/usr/bin/env python3
"""Hermetic unit tests for the SCAR-SH-0001 inline script guard (GH-673).

Verifies multiline, length (>240 chars), and fragile Python quote-escape
detection across python/python3, bash/sh/zsh/dash/ksh, node, ruby, and perl,
safe one-line probe allowlisting, script-file argument immunity, and
deny/warn/allow mode evaluation.
"""

import json
import os
import subprocess
import sys
import tempfile
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
  sys.path.insert(0, REPO_ROOT)

from lib.guards.inline_script_guard import (  # noqa: E402
    MAX_INLINE_SCRIPT_CHARS,
    VIOLATION_CODE,
    classify_inline_script,
    evaluate_inline_script_safety,
    format_inline_script_reflex,
    format_inline_script_warning,
)


class TestInlineScriptGuard(unittest.TestCase):
  """Tests SCAR-SH-0001 inline script classification and mode enforcement (GH-673)."""

  def test_allows_short_one_line_probes_and_non_inline_commands(self) -> None:
    """Short one-line probes and script file invocations remain allowed."""
    allowed_commands = (
        'python3 -c "import sys; print(sys.version)"',
        "python -c 'print(1 + 2)'",
        "python3.13 -u -c 'import json; print(json.dumps({\"ok\": True}))'",
        'bash -c "echo ok"',
        "sh -lc 'pwd'",
        'zsh -c "printf hello"',
        'node -e "console.log(process.version)"',
        'ruby -e "puts RUBY_VERSION"',
        'perl -e "print qq(ok\\n)"',
        # Two-line inline script below threshold (<3 non-empty lines, <2 newlines)
        "python3 -c 'import sys\nprint(sys.version)'",
        # Script file invocations where -c / -e belong to the script, not interpreter
        "python3 scripts/check.py -c 'line1\nline2\nline3\nline4'",
        "python3 -m unittest -v tests/test_config_cascade.py -c",
        "node tools/run.js -e 'line1\nline2\nline3\nline4'",
        "ruby tools/run.rb -e 'line1\nline2\nline3\nline4'",
        "perl tools/run.pl -e 'line1\nline2\nline3\nline4'",
        "bash scripts/deploy.sh -c 'line1\nline2\nline3'",
        # Regular non-interpreter commands
        "git status -sb && pytest -v -x",
        "",
    )
    for cmd in allowed_commands:
      with self.subTest(cmd=cmd):
        verdict = classify_inline_script(cmd)
        self.assertEqual(verdict.decision, "allow", f"Unexpected deny: {verdict}")
        dec, reason = evaluate_inline_script_safety(cmd, mode="deny")
        self.assertEqual(dec, "allow")
        self.assertEqual(reason, "")

  def test_denies_multiline_inline_scripts_across_interpreters(self) -> None:
    """Inline scripts with >=3 non-empty lines or >=2 newlines are denied."""
    multiline_cases = (
        ("python3", "python3 -c 'a = 1\nb = 2\nprint(a + b)'"),
        ("python", "python -B -c 'x = 1\n\nprint(x)'"),
        ("python3", "env FOO=1 /usr/bin/python3 -uc 'a = 1\nb = 2\nprint(a)'"),
        ("bash", "bash -c 'echo one\necho two\necho three'"),
        ("sh", "sh -ec 'a=1\nb=2\necho $a $b'"),
        ("zsh", "zsh -c 'x=1\ny=2\necho $x'"),
        ("node", "node -e 'const a = 1;\nconst b = 2;\nconsole.log(a + b);'"),
        ("node", "node --eval='const a = 1;\nconst b = 2;\nconsole.log(a);'"),
        ("node", "node -p -e 'const a = 1;\nconst b = 2;\nconsole.log(a + b);'"),
        (
            "node",
            "node --print --eval 'const a = 1;\nconst b = 2;\nconsole.log(a);'",
        ),
        (
            "node",
            "node -p --eval='const a = 1;\nconst b = 2;\nconsole.log(a);'",
        ),
        ("ruby", "ruby -e 'a = 1\nb = 2\nputs a + b'"),
        ("ruby", "ruby -e 'a = 1' -e 'b = 2' -e 'puts a + b'"),
        ("perl", "perl -e 'my $a = 1;\nmy $b = 2;\nprint $a + $b;'"),
        ("perl", "perl -E 'say 1;' -E 'say 2;' -E 'say 3;'"),
        # Nested inside command chain or wrapper
        ("python3", "echo start && timeout 30 python3 -c 'a=1\nb=2\nprint(a)'"),
    )
    for expected_interp, cmd in multiline_cases:
      with self.subTest(interpreter=expected_interp, cmd=cmd):
        verdict = classify_inline_script(cmd)
        self.assertEqual(verdict.decision, "deny")
        self.assertEqual(verdict.trigger_kind, "multiline")
        self.assertEqual(verdict.interpreter, expected_interp)

  def test_denies_oversized_inline_scripts_above_240_chars(self) -> None:
    """Single-line inline scripts exceeding 240 characters are denied."""
    self.assertEqual(MAX_INLINE_SCRIPT_CHARS, 240)
    ok_payload = "x = '" + ("a" * 234) + "'"
    self.assertEqual(len(ok_payload), 240)
    self.assertEqual(
        classify_inline_script(f'python3 -c "{ok_payload}"').decision, "allow"
    )

    long_payload = "x = '" + ("a" * 235) + "'"
    self.assertEqual(len(long_payload), 241)
    verdict = classify_inline_script(f'python3 -c "{long_payload}"')
    self.assertEqual(verdict.decision, "deny")
    self.assertEqual(verdict.trigger_kind, "length")
    self.assertIn("241", verdict.detail)

    long_node = "console.log('" + ("z" * 240) + "')"
    node_verdict = classify_inline_script(f'node -e "{long_node}"')
    self.assertEqual(node_verdict.decision, "deny")
    self.assertEqual(node_verdict.trigger_kind, "length")

  def test_denies_helium_single_quoted_python_escape_trap(self) -> None:
    """Exact Helium single-quoted python3 -c f-string escape reproducer is denied."""
    # Exact one-line reproducer under 240 chars so escape_trap triggers directly
    helium_one_line = (
        """python3 -c 'c = {"scarId": "SCAR-1"}; print(f"id={c[\\"scarId\\"]}")'"""
    )
    verdict = classify_inline_script(helium_one_line)
    self.assertEqual(verdict.decision, "deny")
    self.assertEqual(verdict.trigger_kind, "escape_trap")
    self.assertEqual(verdict.interpreter, "python3")

    # Multiline Helium reproducer
    helium_multiline = (
        "python3 -c 'import json\n"
        "c = {\"scarId\": \"SCAR-1\"}\n"
        "print(f\"... {c[\\\"scarId\\\"]} ...\")'"
    )
    verdict_multi = classify_inline_script(helium_multiline)
    self.assertEqual(verdict_multi.decision, "deny")

    # Single-quoted literal backslash-quote outside string literal
    bad_outer_escape = """python3 -c 'x = \\"hello\\"; print(x)'"""
    verdict_outer = classify_inline_script(bad_outer_escape)
    self.assertEqual(verdict_outer.decision, "deny")
    self.assertEqual(verdict_outer.trigger_kind, "escape_trap")

    # Valid escaped quote inside a normal Python string literal stays allowed
    valid_escaped = """python3 -c 'print("a\\"b")'"""
    self.assertEqual(classify_inline_script(valid_escaped).decision, "allow")

    # Plain string literal containing f-string escape text stays allowed (NBO-2)
    valid_plain_str = 'python3 -c "print(\'f\\"{c[\\\\\\"scarId\\\\\\"]}\\"\')"'
    self.assertEqual(classify_inline_script(valid_plain_str).decision, "allow")

    # Python 3.12+ (PEP 701) allows escaped quotes inside f-string expressions;
    # Python < 3.12 raises SyntaxError and triggers escape_trap fail-closed.
    valid_pep701 = 'python3 -c "print(f\'{\\"a\\\\\\"b\\"}\')"'
    pep701_verdict = classify_inline_script(valid_pep701)
    if sys.version_info >= (3, 12):
      self.assertEqual(pep701_verdict.decision, "allow")
    else:
      self.assertEqual(pep701_verdict.decision, "deny")
      self.assertEqual(pep701_verdict.trigger_kind, "escape_trap")

  def test_modes_deny_warn_allow_and_reflex_message_contract(self) -> None:
    """Evaluates deny, warn, allow, invalid fallback, and verifies Dart-free reflex text."""
    cmd = "python3 -c 'a = 1\nb = 2\nprint(a + b)'"

    dec_deny, msg_deny = evaluate_inline_script_safety(cmd, mode="deny")
    self.assertEqual(dec_deny, "deny")
    self.assertIn("SCAR-ID: SH-0001", msg_deny)
    self.assertIn(VIOLATION_CODE, msg_deny)
    self.assertIn("<brain>/scratch/", msg_deny)
    self.assertIn("python3 /path/to/script.py", msg_deny)
    self.assertNotIn("dart", msg_deny.lower())

    dec_warn, msg_warn = evaluate_inline_script_safety(cmd, mode="warn")
    self.assertEqual(dec_warn, "warn")
    self.assertIn("SCAR-SH-0001", msg_warn)
    self.assertIn("<brain>/scratch/", msg_warn)
    self.assertNotIn("dart", msg_warn.lower())

    dec_allow, msg_allow = evaluate_inline_script_safety(cmd, mode="allow")
    self.assertEqual(dec_allow, "allow")
    self.assertEqual(msg_allow, "")

    # Invalid mode falls back fail-closed to deny
    dec_bad, msg_bad = evaluate_inline_script_safety(cmd, mode="invalid_mode")
    self.assertEqual(dec_bad, "deny")
    self.assertIn(VIOLATION_CODE, msg_bad)

    verdict = classify_inline_script(cmd)
    self.assertEqual(format_inline_script_reflex(verdict), msg_deny)
    self.assertEqual(format_inline_script_warning(verdict), msg_warn)

  def test_governance_harness_registration_and_mcp_safety_check_parity(
      self,
  ) -> None:
    """inline_script_guard.py is registered in governance/harness lists and wired in MCP workflow_safety_check."""
    from lib.guards.harness_boundary import HARNESS_INTERNAL_RELPATHS
    from lib.guards.pre_tool_guard import GOVERNANCE_FILE_RELPATHS
    import mcp.server as mcp_server

    self.assertIn("lib/guards/inline_script_guard.py", GOVERNANCE_FILE_RELPATHS)
    self.assertIn(
        "lib/guards/inline_script_guard.py", HARNESS_INTERNAL_RELPATHS
    )

    helium_cmd = (
        """python3 -c 'c = {"scarId": "SCAR-1"}; print(f"id={c[\\"scarId\\"]}")'"""
    )
    with tempfile.TemporaryDirectory() as ws_dir:
      cfg_path = os.path.join(ws_dir, ".workflow", "config.json")
      os.makedirs(os.path.dirname(cfg_path), exist_ok=True)
      with open(cfg_path, "w", encoding="utf-8") as fh:
        json.dump({"guards": {"inlineScriptMode": "deny"}}, fh)

      resp_deny = mcp_server.handle_tools_call(
          1,
          "workflow_safety_check",
          {"commandLine": helium_cmd, "workspaceDir": ws_dir},
      )
      data_deny = json.loads(resp_deny["result"]["content"][0]["text"])
      self.assertFalse(data_deny["safe"])
      self.assertIn(VIOLATION_CODE, data_deny["reason"])

      with open(cfg_path, "w", encoding="utf-8") as fh:
        json.dump({"guards": {"inlineScriptMode": "warn"}}, fh)
      resp_warn = mcp_server.handle_tools_call(
          2,
          "workflow_safety_check",
          {"commandLine": helium_cmd, "workspaceDir": ws_dir},
      )
      data_warn = json.loads(resp_warn["result"]["content"][0]["text"])
      self.assertTrue(data_warn["safe"])
      self.assertIn("SCAR-SH-0001", data_warn["reason"])

      with open(cfg_path, "w", encoding="utf-8") as fh:
        json.dump({"guards": {"inlineScriptMode": "allow"}}, fh)
      resp_allow = mcp_server.handle_tools_call(
          3,
          "workflow_safety_check",
          {"commandLine": helium_cmd, "workspaceDir": ws_dir},
      )
      data_allow = json.loads(resp_allow["result"]["content"][0]["text"])
      self.assertTrue(data_allow["safe"])
      self.assertEqual(data_allow["reason"], "OK")

  def test_pre_tool_guard_subprocess_denies_complex_inline_and_allows_probe(
      self,
  ) -> None:
    """Thin scripts/pre_tool_guard.py subprocess enforces SCAR-SH-0001 end-to-end."""
    hook_script = os.path.join(REPO_ROOT, "scripts", "pre_tool_guard.py")
    with tempfile.TemporaryDirectory() as ws_dir:
      deny_payload = {
          "workspacePaths": [ws_dir],
          "toolCall": {
              "name": "run_command",
              "args": {
                  "CommandLine": "python3 -c 'a = 1\nb = 2\nprint(a + b)'"
              },
          },
      }
      env = dict(os.environ)
      env.pop("MAKEFILE_WORKFLOW_GUARDS_INLINE_SCRIPT_MODE", None)
      env["MAKEFLOW_DISABLE_ALERTS"] = "1"
      proc_deny = subprocess.run(
          [sys.executable, hook_script],
          input=json.dumps(deny_payload),
          text=True,
          capture_output=True,
          env=env,
          check=False,
      )
      self.assertEqual(proc_deny.returncode, 0)
      res_deny = json.loads(proc_deny.stdout)
      self.assertEqual(res_deny["decision"], "deny")
      self.assertIn(VIOLATION_CODE, res_deny["reason"])

      allow_payload = {
          "workspacePaths": [ws_dir],
          "toolCall": {
              "name": "run_command",
              "args": {
                  "CommandLine": 'python3 -c "import sys; print(sys.version)"'
              },
          },
      }
      proc_allow = subprocess.run(
          [sys.executable, hook_script],
          input=json.dumps(allow_payload),
          text=True,
          capture_output=True,
          env=env,
          check=False,
      )
      self.assertEqual(proc_allow.returncode, 0)
      self.assertEqual(json.loads(proc_allow.stdout)["decision"], "allow")


if __name__ == "__main__":
  unittest.main()
