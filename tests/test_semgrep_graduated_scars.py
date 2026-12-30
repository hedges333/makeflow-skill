"""Hermetic unit and live offline runner tests for Semgrep automated-scar infrastructure (GH-525, GH-711)."""

import io
import json
import os
import signal
import sys
import tempfile
import unittest
from unittest import mock

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
  sys.path.insert(0, REPO_ROOT)

from tests.semgrep_test_helpers import (
    _write_executable,
    _write_text,
    make_host_lock_module_hooks,
)

setUpModule, tearDownModule = make_host_lock_module_hooks()


class TestSemgrepRunnerAndCli(unittest.TestCase):
  """Slice 3: Offline Semgrep BaseScript runner, language detection, and fallback UX (GH-525)."""

  def test_detect_repo_languages_and_select_rule_packs_skip_ignored_dirs(
      self,
  ) -> None:
    """Detects repo languages while skipping ignored dirs and selecting matching rule packs."""
    from lib.guards.semgrep_guard import (
        detect_repo_languages,
        select_rule_packs,
    )
    from lib.guards.semgrep_rules import DEFAULT_RULES_DIR

    with tempfile.TemporaryDirectory() as tmp_dir:
      _write_text(os.path.join(tmp_dir, "src", "app.py"), "x = 1\n")
      _write_text(os.path.join(tmp_dir, "bin", "run.sh"), "#!/usr/bin/env bash\n")
      _write_text(
          os.path.join(tmp_dir, "node_modules", "pkg", "index.js"),
          "console.log(1);\n",
      )
      _write_text(
          os.path.join(tmp_dir, ".venv", "lib", "ignored.rb"),
          "puts 1\n",
      )

      detected = detect_repo_languages(tmp_dir)
      self.assertEqual(detected, ("bash", "python"))

      packs = select_rule_packs(detected, rules_dir=DEFAULT_RULES_DIR)
      pack_names = [os.path.basename(p) for p in packs]
      self.assertEqual(pack_names, ["bash", "python"])

      empty_dir = os.path.join(tmp_dir, "empty_sub")
      os.makedirs(empty_dir)
      _write_text(os.path.join(empty_dir, "README.md"), "# docs\n")
      self.assertEqual(detect_repo_languages(empty_dir), ())
      self.assertEqual(select_rule_packs((), rules_dir=DEFAULT_RULES_DIR), ())

  def test_semgrep_runner_executes_offline_detects_violations_and_isolates_env(
      self,
  ) -> None:
    """Invokes .venv/bin/semgrep offline with allowlisted env, reports violations, and passes clean code."""
    from lib.guards.semgrep_guard import SemgrepCheckScript

    with tempfile.TemporaryDirectory() as tmp_dir:
      _write_text(
          os.path.join(tmp_dir, "src", "unsafe.py"),
          "import pickle\ndef load_it(raw):\n  return pickle.loads(raw)\n",
      )
      _write_text(
          os.path.join(tmp_dir, "scripts", "unsafe.sh"),
          "#!/usr/bin/env bash\neval \"$1\"\n",
      )

      log_path = os.path.join(tmp_dir, "semgrep_calls.jsonl")
      stub_semgrep = _write_executable(
          os.path.join(tmp_dir, ".venv", "bin", "semgrep"),
          (
              f"#!{sys.executable}\n"
              "import json, os, sys\n"
              f"with open({log_path!r}, 'a', encoding='utf-8') as fh:\n"
              "  fh.write(json.dumps({'argv': sys.argv[1:], 'env_keys': sorted(os.environ.keys()), "
              "'send_metrics': os.environ.get('SEMGREP_SEND_METRICS'), "
              "'disable_ver': os.environ.get('SEMGREP_ENABLE_VERSION_CHECK')}) + '\\n')\n"
              "findings = []\n"
              "if os.path.exists(os.path.join(os.getcwd(), 'src', 'unsafe.py')):\n"
              "  with open(os.path.join(os.getcwd(), 'src', 'unsafe.py'), encoding='utf-8') as f:\n"
              "    if 'pickle.loads(' in f.read():\n"
              "      findings.append({\n"
              "        'check_id': 'skills.makeflow.data.rules.python.SCAR-LANG-PYTHON-SEC-0001',\n"
              "        'path': 'src/unsafe.py',\n"
              "        'start': {'line': 3, 'col': 10},\n"
              "        'extra': {'severity': 'ERROR', 'message': 'Avoid pickle.loads', 'metadata': {'scar_id': 'SCAR-LANG-PYTHON-SEC-0001'}},\n"
              "      })\n"
              "if os.path.exists(os.path.join(os.getcwd(), 'scripts', 'unsafe.sh')):\n"
              "  with open(os.path.join(os.getcwd(), 'scripts', 'unsafe.sh'), encoding='utf-8') as f:\n"
              "    if 'eval ' in f.read():\n"
              "      findings.append({\n"
              "        'check_id': 'SCAR-LANG-BASH-SEC-0001',\n"
              "        'path': 'scripts/unsafe.sh',\n"
              "        'start': {'line': 2, 'col': 1},\n"
              "        'extra': {'severity': 'ERROR', 'message': 'Avoid eval', 'metadata': {'scar_id': 'SCAR-LANG-BASH-SEC-0001'}},\n"
              "      })\n"
              "print(json.dumps({'results': findings, 'errors': []}))\n"
              "sys.exit(0)\n"
          ),
      )
      self.assertTrue(os.path.isfile(stub_semgrep))

      from lib.signal_trap import SignalTrap
      self.addCleanup(SignalTrap.reset_instance)
      secret_env = dict(os.environ)
      secret_env["SUPER_SECRET_API_TOKEN"] = "do-not-leak-me"
      secret_env["WORKFLOW_LOCK_DIR"] = os.path.join(tmp_dir, "locks")
      secret_env.pop("MAKEFLOW_FORCE_NO_SEMGREP", None)

      with mock.patch.dict(os.environ, secret_env, clear=True):
        out_bad = io.StringIO()
        err_bad = io.StringIO()
        code_bad = SemgrepCheckScript().execute(
            ["--repo-root", tmp_dir, "--strict"],
            stdout=out_bad,
            stderr=err_bad,
        )
        self.assertEqual(code_bad, 2, f"STDOUT:{out_bad.getvalue()}\nSTDERR:{err_bad.getvalue()}")
        self.assertIn("SCAR-LANG-PYTHON-SEC-0001", err_bad.getvalue())
        self.assertIn("SCAR-LANG-BASH-SEC-0001", err_bad.getvalue())
        self.assertIn("src/unsafe.py:3", err_bad.getvalue())
        self.assertIn("scripts/unsafe.sh:2", err_bad.getvalue())
        self.assertIn("SEMGREP_SCAR_VIOLATION", err_bad.getvalue())

        # Replace unsafe fixtures with clean code -> passes with exit 0.
        _write_text(
            os.path.join(tmp_dir, "src", "unsafe.py"),
            "import json\ndef load_it(raw):\n  return json.loads(raw)\n",
        )
        _write_text(
            os.path.join(tmp_dir, "scripts", "unsafe.sh"),
            "#!/usr/bin/env bash\ncmd=(printf '%s\\n' \"$1\")\n\"${cmd[@]}\"\n",
        )
        out_ok = io.StringIO()
        err_ok = io.StringIO()
        code_ok = SemgrepCheckScript().execute(
            ["--repo-root", tmp_dir, "--strict"],
            stdout=out_ok,
            stderr=err_ok,
        )
        self.assertEqual(code_ok, 0, f"STDOUT:{out_ok.getvalue()}\nSTDERR:{err_ok.getvalue()}")
        self.assertIn("PASSED", out_ok.getvalue())

      with open(log_path, "r", encoding="utf-8") as handle:
        calls = [json.loads(line) for line in handle if line.strip()]
      self.assertGreaterEqual(len(calls), 2)
      first_call = calls[0]
      argv = first_call["argv"]
      self.assertEqual(argv[0], "scan")
      self.assertIn("--metrics=off", argv)
      self.assertIn("--disable-version-check", argv)
      self.assertIn("--json", argv)
      self.assertIn("--", argv)
      self.assertEqual(first_call["send_metrics"], "off")
      self.assertEqual(first_call["disable_ver"], "0")
      self.assertNotIn("SUPER_SECRET_API_TOKEN", first_call["env_keys"])

  def test_semgrep_missing_emits_warning_and_exits_zero(
      self,
  ) -> None:
    """When semgrep is absent (simulated hermetically), runner warns with install hints and exits 0."""
    from lib.guards.semgrep_guard import SemgrepCheckScript

    with tempfile.TemporaryDirectory() as tmp_dir:
      _write_text(os.path.join(tmp_dir, "app.py"), "x = 1\n")
      with mock.patch.dict(
          os.environ,
          {"PATH": "", "MAKEFLOW_FORCE_NO_SEMGREP": "1"},
          clear=True,
      ):
        out_warn = io.StringIO()
        err_warn = io.StringIO()
        code = SemgrepCheckScript().execute(
            ["--repo-root", tmp_dir],
            stdout=out_warn,
            stderr=err_warn,
        )
        self.assertEqual(code, 0)
        self.assertIn("semgrep", err_warn.getvalue().lower())
        self.assertIn("prose scars", err_warn.getvalue().lower())
        self.assertIn("python3 -m venv .venv", err_warn.getvalue())

        out_json = io.StringIO()
        err_json = io.StringIO()
        code_json = SemgrepCheckScript().execute(
            ["--repo-root", tmp_dir, "--json"],
            stdout=out_json,
            stderr=err_json,
        )
        self.assertEqual(code_json, 0)
        payload = json.loads(out_json.getvalue())
        self.assertEqual(payload["status"], "SKIPPED_MISSING_SEMGREP")
        self.assertIn("semgrep", payload["install_instructions"])

  def test_validate_rules_cli_validates_bundled_rules_when_yaml_parser_installed(
      self,
  ) -> None:
    """--validate-rules --strict reports VALID on bundled rules when ruamel.yaml or PyYAML is installed."""
    from lib.guards.semgrep_guard import SemgrepCheckScript
    from lib.guards.semgrep_rules import detect_yaml_parser
    from lib.signal_trap import SignalTrap

    if detect_yaml_parser() is None:
      self.skipTest("Neither ruamel.yaml nor PyYAML is installed")
    self.addCleanup(SignalTrap.reset_instance)

    out_val = io.StringIO()
    err_val = io.StringIO()
    code_val = SemgrepCheckScript().execute(
        ["--repo-root", REPO_ROOT, "--validate-rules", "--strict"],
        stdout=out_val,
        stderr=err_val,
    )
    self.assertEqual(code_val, 0, f"{out_val.getvalue()}\n{err_val.getvalue()}")
    self.assertIn("VALID", out_val.getvalue())

  def test_validate_rules_cli_skips_gracefully_when_yaml_parser_absent(
      self,
  ) -> None:
    """--validate-rules --strict warns and exits 0 when no YAML parser is installed (simulated hermetically)."""
    from lib.guards.semgrep_guard import SemgrepCheckScript

    with mock.patch.dict(
        sys.modules,
        {
            "ruamel": None,
            "ruamel.yaml": None,
            "ruamel.yaml.error": None,
            "yaml": None,
        },
    ):
      out_val = io.StringIO()
      err_val = io.StringIO()
      code_val = SemgrepCheckScript().execute(
          ["--repo-root", REPO_ROOT, "--validate-rules", "--strict"],
          stdout=out_val,
          stderr=err_val,
      )
      self.assertEqual(code_val, 0, f"{out_val.getvalue()}\n{err_val.getvalue()}")
      self.assertEqual(out_val.getvalue(), "")
      self.assertIn("WARNING:", err_val.getvalue())
      self.assertIn("make setup-venv", err_val.getvalue())

  def test_cli_error_paths_for_validate_rules_require_semgrep_and_engine_failures(
      self,
  ) -> None:
    """Covers --validate-rules failure codes, --require-semgrep, missing YAML parser skip, and engine/JSON errors."""
    import subprocess
    from lib.guards.semgrep_guard import SemgrepCheckScript, run_semgrep_scan
    from lib.guards.semgrep_rules import detect_yaml_parser

    with tempfile.TemporaryDirectory() as tmp_dir:
      _write_text(os.path.join(tmp_dir, "app.py"), "x = 1\n")

      # 1. --require-semgrep fails closed (exit 1 normal, exit 2 strict, prose + JSON).
      with mock.patch.dict(
          os.environ,
          {"PATH": "", "MAKEFLOW_FORCE_NO_SEMGREP": "1"},
          clear=True,
      ):
        self.assertEqual(
            SemgrepCheckScript().execute(
                ["--repo-root", tmp_dir, "--require-semgrep"],
                stdout=io.StringIO(),
                stderr=io.StringIO(),
            ),
            1,
        )
        err_req_strict = io.StringIO()
        self.assertEqual(
            SemgrepCheckScript().execute(
                ["--repo-root", tmp_dir, "--require-semgrep", "--strict"],
                stdout=io.StringIO(),
                stderr=err_req_strict,
            ),
            2,
        )
        self.assertIn("SEMGREP_REQUIRED_TOOL_MISSING", err_req_strict.getvalue())
        out_req_json = io.StringIO()
        code_req_json = SemgrepCheckScript().execute(
            ["--repo-root", tmp_dir, "--require-semgrep", "--strict", "--json"],
            stdout=out_req_json,
            stderr=io.StringIO(),
        )
        self.assertEqual(code_req_json, 2)
        self.assertEqual(
            json.loads(out_req_json.getvalue())["status"],
            "SKIPPED_MISSING_SEMGREP",
        )

      # 2. --validate-rules failure exit codes (1 normal, 2 strict, JSON INVALID).
      bad_rules_dir = os.path.join(tmp_dir, "bad_rules")
      _write_text(
          os.path.join(bad_rules_dir, "python", "SCAR-LANG-PYTHON-SEC-0001.yaml"),
          (
              "rules:\n"
              "  - id: SCAR-LANG-PYTHON-SEC-0001\n"
              "    languages: [python]\n"
              "    severity: ERROR\n"
              '    message: "Bad license"\n'
              "    pattern: pickle.loads(...)\n"
              "    metadata:\n"
              "      scar_id: SCAR-LANG-PYTHON-SEC-0001\n"
              "      license: LGPL-2.1\n"
          ),
      )
      if detect_yaml_parser() is not None:
        self.assertEqual(
            SemgrepCheckScript().execute(
                ["--repo-root", tmp_dir, "--rules-dir", bad_rules_dir, "--validate-rules"],
                stdout=io.StringIO(),
                stderr=io.StringIO(),
            ),
            1,
        )
        err_strict = io.StringIO()
        self.assertEqual(
            SemgrepCheckScript().execute(
                [
                    "--repo-root",
                    tmp_dir,
                    "--rules-dir",
                    bad_rules_dir,
                    "--validate-rules",
                    "--strict",
                ],
                stdout=io.StringIO(),
                stderr=err_strict,
            ),
            2,
        )
        self.assertIn("SEMGREP_RULE_VALIDATION_FAILED", err_strict.getvalue())
        out_inv_json = io.StringIO()
        self.assertEqual(
            SemgrepCheckScript().execute(
                [
                    "--repo-root",
                    tmp_dir,
                    "--rules-dir",
                    bad_rules_dir,
                    "--validate-rules",
                    "--json",
                ],
                stdout=out_inv_json,
                stderr=io.StringIO(),
            ),
            1,
        )
        self.assertEqual(json.loads(out_inv_json.getvalue())["status"], "INVALID")

      # 3. Missing YAML parser (Option B) warns and exits 0 unless --require-semgrep is set.
      with mock.patch.dict(
          sys.modules,
          {
              "ruamel": None,
              "ruamel.yaml": None,
              "ruamel.yaml.error": None,
              "yaml": None,
          },
      ):
        err_skip_yaml = io.StringIO()
        code_skip_yaml = SemgrepCheckScript().execute(
            ["--repo-root", tmp_dir, "--rules-dir", bad_rules_dir, "--validate-rules", "--strict"],
            stdout=io.StringIO(),
            stderr=err_skip_yaml,
        )
        self.assertEqual(code_skip_yaml, 0)
        self.assertIn("make setup-venv", err_skip_yaml.getvalue())

        err_req_yaml = io.StringIO()
        code_req_yaml = SemgrepCheckScript().execute(
            [
                "--repo-root",
                tmp_dir,
                "--rules-dir",
                bad_rules_dir,
                "--validate-rules",
                "--require-semgrep",
                "--strict",
            ],
            stdout=io.StringIO(),
            stderr=err_req_yaml,
        )
        self.assertEqual(code_req_yaml, 2)
        self.assertIn("SEMGREP_YAML_PARSER_MISSING", err_req_yaml.getvalue())

      # 4. Offline Semgrep rule compilation reports rule engine errors via --validate-rules.
      valid_rules_dir = os.path.join(tmp_dir, "valid_rules")
      _write_text(
          os.path.join(
              tmp_dir,
              "skills",
              "makeflow",
              "data",
              "scars",
              "python",
              "SCAR-LANG-PYTHON-SEC-0001.json",
          ),
          json.dumps({
              "id": "SCAR-LANG-PYTHON-SEC-0001",
              "languages": ["python"],
              "lifecycle": "active",
          }),
      )
      _write_text(
          os.path.join(valid_rules_dir, "python", "SCAR-LANG-PYTHON-SEC-0001.yaml"),
          (
              "rules:\n"
              "  - id: SCAR-LANG-PYTHON-SEC-0001\n"
              "    languages: [python]\n"
              "    severity: ERROR\n"
              '    message: "Avoid pickle.loads"\n'
              "    pattern: pickle.loads(...)\n"
              "    metadata:\n"
              "      scar_id: SCAR-LANG-PYTHON-SEC-0001\n"
              "      license: MIT\n"
          ),
      )
      failing_compile_stub = _write_executable(
          os.path.join(tmp_dir, ".venv", "bin", "semgrep"),
          (
              f"#!{sys.executable}\n"
              "import json, sys\n"
              "if '--dry-run' in sys.argv:\n"
              "  sys.stderr.write('Error: No such option: --dry-run\\n')\n"
              "  sys.exit(2)\n"
              f"if {valid_rules_dir!r} in sys.argv:\n"
              "  print(json.dumps({'results': [], 'errors': [{'message': 'invalid pattern syntax'}]}))\n"
              "  sys.exit(2)\n"
              "print('not-json-at-all')\n"
              "sys.exit(0)\n"
          ),
      )
      self.assertTrue(os.path.isfile(failing_compile_stub))

      from lib.signal_trap import SignalTrap
      self.addCleanup(SignalTrap.reset_instance)
      isolated_lock_dir = os.path.join(tmp_dir, "locks")
      if detect_yaml_parser() is not None:
        with mock.patch.dict(
            os.environ,
            {"PATH": "", "WORKFLOW_LOCK_DIR": isolated_lock_dir},
            clear=True,
        ):
          err_compile = io.StringIO()
          code_compile = SemgrepCheckScript().execute(
              [
                  "--repo-root",
                  tmp_dir,
                  "--rules-dir",
                  valid_rules_dir,
                  "--validate-rules",
                  "--strict",
              ],
              stdout=io.StringIO(),
              stderr=err_compile,
          )
          self.assertEqual(code_compile, 2, err_compile.getvalue())
          self.assertIn("invalid pattern syntax", err_compile.getvalue())
          self.assertNotIn("No such option: --dry-run", err_compile.getvalue())

      # Malformed JSON from semgrep scan returns ERROR and exit 2 under --strict.
      with mock.patch.dict(
          os.environ,
          {"PATH": "", "WORKFLOW_LOCK_DIR": isolated_lock_dir},
          clear=True,
      ):
        bad_json_res = run_semgrep_scan(
            tmp_dir, repo_root=tmp_dir, use_host_pool=False
        )
        self.assertEqual(bad_json_res.status, "ERROR")
        self.assertTrue(
            any("json" in e.lower() for e in bad_json_res.errors),
            bad_json_res.errors,
        )
        self.assertEqual(
            SemgrepCheckScript().execute(
                ["--repo-root", tmp_dir, "--strict"],
                stdout=io.StringIO(),
                stderr=io.StringIO(),
            ),
            2,
        )

      # Non-zero exit / engine errors and subprocess timeout return ERROR cleanly.
      err_stub = _write_executable(
          os.path.join(tmp_dir, ".venv", "bin", "semgrep"),
          (
              f"#!{sys.executable}\n"
              "import json, sys\n"
              "print(json.dumps({'results': [], 'errors': [{'message': 'engine crash'}]}))\n"
              "sys.exit(2)\n"
          ),
      )
      with mock.patch.dict(
          os.environ,
          {"PATH": "", "WORKFLOW_LOCK_DIR": isolated_lock_dir},
          clear=True,
      ):
        eng_res = run_semgrep_scan(
            tmp_dir,
            repo_root=tmp_dir,
            semgrep_path=err_stub,
            use_host_pool=False,
        )
        self.assertEqual(eng_res.status, "ERROR")
        self.assertIn("engine crash", " ".join(eng_res.errors))

      fake_timeout_proc = mock.MagicMock()
      fake_timeout_proc.poll.return_value = None
      fake_timeout_proc.communicate.side_effect = subprocess.TimeoutExpired(
          cmd=["semgrep"], timeout=1
      )
      fake_timeout_proc.wait.return_value = -signal.SIGTERM
      with mock.patch("subprocess.Popen", return_value=fake_timeout_proc):
        timeout_res = run_semgrep_scan(
            tmp_dir,
            repo_root=tmp_dir,
            semgrep_path=err_stub,
            use_host_pool=False,
        )
        self.assertEqual(timeout_res.status, "ERROR")
        self.assertTrue(
            any("failed to execute semgrep" in e.lower() for e in timeout_res.errors),
            timeout_res.errors,
        )
        fake_timeout_proc.terminate.assert_called_once()
        fake_timeout_proc.wait.assert_called()

  def test_offline_semgrep_rule_validation_and_live_seed_fixtures(self) -> None:
    """Runs real offline semgrep rule compilation and positive/negative fixtures when semgrep is installed."""
    from lib.guards.semgrep_guard import (
        run_semgrep_scan,
        validate_rules_with_semgrep,
    )
    from lib.guards.semgrep_rules import DEFAULT_RULES_DIR
    from lib.optional_tools import find_optional_tool

    live_semgrep = find_optional_tool("semgrep", repo_root=REPO_ROOT)
    if live_semgrep is None:
      self.skipTest("semgrep not installed on host or in .venv/bin")

    val_status, val_errors = validate_rules_with_semgrep(
        rules_dir=DEFAULT_RULES_DIR,
        repo_root=REPO_ROOT,
        semgrep_path=live_semgrep,
    )
    self.assertEqual(val_status, "PASSED", val_errors)
    self.assertEqual(val_errors, ())

    # Negative live falsification: broken Semgrep rule pattern must fail offline compilation.
    with tempfile.TemporaryDirectory() as broken_rules_dir:
      _write_text(
          os.path.join(broken_rules_dir, "python", "SCAR-LANG-PYTHON-SEC-9999.yaml"),
          (
              "rules:\n"
              "  - id: SCAR-LANG-PYTHON-SEC-9999\n"
              "    languages: [python]\n"
              "    severity: ERROR\n"
              '    message: "Broken pattern falsification."\n'
              "    pattern: 'def ((((broken'\n"
              "    metadata:\n"
              "      scar_id: SCAR-LANG-PYTHON-SEC-9999\n"
              "      license: MIT\n"
          ),
      )
      bad_status, bad_errors = validate_rules_with_semgrep(
          rules_dir=broken_rules_dir,
          repo_root=REPO_ROOT,
          semgrep_path=live_semgrep,
      )
      self.assertEqual(bad_status, "ERROR", (bad_status, bad_errors))
      self.assertTrue(len(bad_errors) >= 1, bad_errors)

    with tempfile.TemporaryDirectory() as tmp_dir:
      # Positive fixtures exercising all 4 Python patterns and Bash eval pattern.
      _write_text(
          os.path.join(tmp_dir, "bad_py.py"),
          (
              "import pickle, shelve\n"
              "def f1(b): return pickle.loads(b)\n"
              "def f2(fh): return pickle.load(fh)\n"
              "def f3(fh): return pickle.Unpickler(fh).load()\n"
              "def f4(p): return shelve.open(p)\n"
          ),
      )
      _write_text(
          os.path.join(tmp_dir, "bad_sh.sh"),
          '#!/usr/bin/env bash\neval "$1"\n',
      )
      pos_res = run_semgrep_scan(
          tmp_dir,
          repo_root=tmp_dir,
          rules_dir=DEFAULT_RULES_DIR,
          semgrep_path=live_semgrep,
      )
      self.assertEqual(pos_res.status, "VIOLATIONS", pos_res.errors)
      py_hits = [f for f in pos_res.findings if f.scar_id == "SCAR-LANG-PYTHON-SEC-0001"]
      sh_hits = [f for f in pos_res.findings if f.scar_id == "SCAR-LANG-BASH-SEC-0001"]
      self.assertGreaterEqual(len(py_hits), 4, py_hits)
      self.assertGreaterEqual(len(sh_hits), 1, sh_hits)

    with tempfile.TemporaryDirectory() as clean_dir:
      # Clean negative fixtures must yield zero false positives.
      _write_text(
          os.path.join(clean_dir, "clean_py.py"),
          (
              "import json, sqlite3\n"
              "def load_safe(raw): return json.loads(raw)\n"
              "def open_db(): return sqlite3.connect(':memory:')\n"
          ),
      )
      _write_text(
          os.path.join(clean_dir, "clean_sh.sh"),
          '#!/usr/bin/env bash\ncmd=(printf "%s\\n" "$1")\n"${cmd[@]}"\n',
      )
      neg_res = run_semgrep_scan(
          clean_dir,
          repo_root=clean_dir,
          rules_dir=DEFAULT_RULES_DIR,
          semgrep_path=live_semgrep,
      )
      self.assertEqual(neg_res.status, "PASSED", (neg_res.findings, neg_res.errors))
      self.assertEqual(neg_res.findings, ())

  def test_offline_python_automated_scar_rules_positive_and_negative_fixtures(
      self,
  ) -> None:
    """Verifies GH-601 Python MIT Semgrep rules offline against positive and negative fixtures."""
    from lib.guards.semgrep_guard import (
        run_semgrep_scan,
        validate_rules_with_semgrep,
    )
    from lib.guards.semgrep_rules import (
        DEFAULT_RULES_DIR,
        discover_semgrep_rule_files,
    )
    from lib.optional_tools import find_optional_tool

    expected_py_rules = (
        "python/SCAR-LANG-PYTHON-DATA-0005.yaml",
        "python/SCAR-LANG-PYTHON-ERR-0002.yaml",
        "python/SCAR-LANG-PYTHON-SYS-0002.yaml",
        "python/SCAR-LANG-PYTHON-TIME-0001.yaml",
    )
    rel_files = {
        os.path.relpath(path, DEFAULT_RULES_DIR).replace(os.sep, "/")
        for path in discover_semgrep_rule_files(DEFAULT_RULES_DIR)
    }
    for rel_rule in expected_py_rules:
      self.assertIn(rel_rule, rel_files)

    live_semgrep = find_optional_tool("semgrep", repo_root=REPO_ROOT)
    if live_semgrep is None:
      self.skipTest("semgrep not installed on host or in .venv/bin")

    val_status, val_errors = validate_rules_with_semgrep(
        rules_dir=DEFAULT_RULES_DIR,
        repo_root=REPO_ROOT,
        semgrep_path=live_semgrep,
    )
    self.assertEqual(val_status, "PASSED", val_errors)
    self.assertEqual(val_errors, ())

    with tempfile.TemporaryDirectory() as pos_dir:
      _write_text(
          os.path.join(pos_dir, "bad_data_0005.py"),
          (
              "def check_int(val):\n"
              "  return isinstance(val, int)\n"
              "def check_positive(count):\n"
              "  if isinstance(count, int) and count > 0:\n"
              "    return count\n"
              "  return 0\n"
              "def check_numeric(num):\n"
              "  return isinstance(num, (int, float))\n"
              "def check_port(port):\n"
              "  if not isinstance(port, int) or port < 1:\n"
              "    raise ValueError('bad port')\n"
              "def check_union_left(val):\n"
              "  return isinstance(val, int | float)\n"
              "def check_union_right(val):\n"
              "  return isinstance(val, str | int)\n"
          ),
      )
      _write_text(
          os.path.join(pos_dir, "bad_err_0002.py"),
          (
              "def f1():\n"
              "  try:\n"
              "    work()\n"
              "  except BaseException:\n"
              "    return None\n"
              "def f2():\n"
              "  try:\n"
              "    work()\n"
              "  except BaseException as exc:\n"
              "    print(exc)\n"
              "    return False\n"
              "def f3():\n"
              "  try:\n"
              "    work()\n"
              "  except (ValueError, BaseException):\n"
              "    return 0\n"
              "def f4():\n"
              "  try:\n"
              "    work()\n"
              "  except:\n"
              "    return 0\n"
              "def f5(flag):\n"
              "  try:\n"
              "    work()\n"
              "  except BaseException:\n"
              "    if flag:\n"
              "      return None\n"
              "    raise\n"
              "def f6():\n"
              "  try:\n"
              "    work()\n"
              "  except ValueError:\n"
              "    return 1\n"
              "  except BaseException:\n"
              "    return 2\n"
              "  finally:\n"
              "    done()\n"
          ),
      )
      _write_text(
          os.path.join(pos_dir, "bad_sys_0002.py"),
          (
              "import asyncio, os, subprocess\n"
              "def r1(c): return subprocess.run(c, shell=True)\n"
              "def r2(c): return subprocess.Popen(c, shell=True)\n"
              "def r3(c): return subprocess.call(c, shell=True)\n"
              "def r4(c): return subprocess.check_call(c, shell=True)\n"
              "def r5(c): return subprocess.check_output(c, shell=True)\n"
              "def r6(c): return os.system(c)\n"
              "def r7(c): return os.popen(c)\n"
              "def r8(c): return subprocess.getoutput(c)\n"
              "def r9(c): return subprocess.getstatusoutput(c)\n"
              "async def r10(c): return await asyncio.create_subprocess_shell(c)\n"
          ),
      )
      _write_text(
          os.path.join(pos_dir, "bad_time_0001.py"),
          (
              "import datetime\n"
              "from datetime import datetime as dt\n"
              "def t1(): return datetime.datetime.now()\n"
              "def t2(): return dt.now()\n"
              "def t3(): return datetime.datetime.utcnow()\n"
              "def t4(): return dt.utcnow()\n"
              "def t5(ts): return datetime.datetime.utcfromtimestamp(ts)\n"
              "def t6(ts): return dt.utcfromtimestamp(ts)\n"
              "def t7(ts): return datetime.datetime.fromtimestamp(ts)\n"
              "def t8(ts): return dt.fromtimestamp(ts)\n"
              "def t9(): return datetime.datetime.today()\n"
              "def t10(): return dt.today()\n"
              "def t11(): return dt.now(None)\n"
              "def t12(): return dt.now(tz=None)\n"
              "def t13(ts): return dt.fromtimestamp(ts, None)\n"
              "def t14(ts): return dt.fromtimestamp(ts, tz=None)\n"
          ),
      )

      pos_res = run_semgrep_scan(
          pos_dir,
          repo_root=pos_dir,
          rules_dir=DEFAULT_RULES_DIR,
          semgrep_path=live_semgrep,
      )
      self.assertEqual(pos_res.status, "VIOLATIONS", pos_res.errors)
      by_scar: dict[str, list] = {}
      for finding in pos_res.findings:
        by_scar.setdefault(finding.scar_id, []).append(finding)
      self.assertGreaterEqual(
          len(by_scar.get("SCAR-LANG-PYTHON-DATA-0005", [])), 6, pos_res.findings
      )
      self.assertGreaterEqual(
          len(by_scar.get("SCAR-LANG-PYTHON-ERR-0002", [])), 6, pos_res.findings
      )
      self.assertGreaterEqual(
          len(by_scar.get("SCAR-LANG-PYTHON-SYS-0002", [])), 10, pos_res.findings
      )
      self.assertGreaterEqual(
          len(by_scar.get("SCAR-LANG-PYTHON-TIME-0001", [])), 14, pos_res.findings
      )

    with tempfile.TemporaryDirectory() as neg_dir:
      _write_text(
          os.path.join(neg_dir, "clean_python.py"),
          (
              "import datetime\n"
              "from datetime import datetime as dt, timezone\n"
              "import subprocess\n"
              "\n"
              "def ok_data_1(v):\n"
              "  return isinstance(v, int) and not isinstance(v, bool)\n"
              "def ok_data_2(v):\n"
              "  return not isinstance(v, bool) and isinstance(v, int)\n"
              "def ok_data_3(v):\n"
              "  return isinstance(v, int) and not isinstance(v, bool) and v >= 0\n"
              "def ok_data_4(v):\n"
              "  if isinstance(v, bool) or not isinstance(v, int) or v < 1:\n"
              "    return 0\n"
              "  return v\n"
              "def ok_data_5(v):\n"
              "  if not isinstance(v, int) or isinstance(v, bool):\n"
              "    return 0\n"
              "  return v\n"
              "def ok_data_6(v):\n"
              "  if isinstance(v, bool):\n"
              "    return None\n"
              "  if isinstance(v, int):\n"
              "    return v\n"
              "  return None\n"
              "def ok_data_7(v):\n"
              "  if isinstance(v, bool):\n"
              "    return 1\n"
              "  elif isinstance(v, int):\n"
              "    return v\n"
              "  return 0\n"
              "def ok_data_8(v):\n"
              "  if isinstance(v, bool):\n"
              "    return False\n"
              "  return isinstance(v, (int, str))\n"
              "def ok_data_9(v):\n"
              "  return isinstance(v, (int, float)) and not isinstance(v, bool)\n"
              "def ok_data_10(v):\n"
              "  return isinstance(v, int | float) and not isinstance(v, bool)\n"
              "def ok_data_11(v):\n"
              "  if isinstance(v, bool):\n"
              "    return False\n"
              "  return isinstance(v, str | int)\n"
              "\n"
              "def ok_err_1():\n"
              "  try:\n"
              "    work()\n"
              "  except Exception as exc:\n"
              "    return str(exc)\n"
              "def ok_err_2():\n"
              "  try:\n"
              "    work()\n"
              "  except BaseException:\n"
              "    cleanup()\n"
              "    raise\n"
              "def ok_err_3():\n"
              "  try:\n"
              "    work()\n"
              "  except BaseException as exc:\n"
              "    cleanup(exc)\n"
              "    raise\n"
              "def ok_err_4():\n"
              "  try:\n"
              "    work()\n"
              "  except ValueError:\n"
              "    return 1\n"
              "  except BaseException:\n"
              "    cleanup()\n"
              "    raise\n"
              "  else:\n"
              "    ok()\n"
              "  finally:\n"
              "    done()\n"
              "\n"
              "def ok_sys_1(path):\n"
              "  return subprocess.run(['git', 'diff', '--', path], shell=False, check=False)\n"
              "def ok_sys_2():\n"
              "  return subprocess.Popen(['ls', '-la'])\n"
              "\n"
              "def ok_time_1():\n"
              "  return datetime.datetime.now(datetime.timezone.utc)\n"
              "def ok_time_2():\n"
              "  return dt.now(timezone.utc)\n"
              "def ok_time_3():\n"
              "  return dt.now(tz=timezone.utc)\n"
              "def ok_time_4(ts):\n"
              "  return datetime.datetime.fromtimestamp(ts, timezone.utc)\n"
              "def ok_time_5(ts):\n"
              "  return dt.fromtimestamp(ts, tz=timezone.utc)\n"
          ),
      )
      neg_res = run_semgrep_scan(
          neg_dir,
          repo_root=neg_dir,
          rules_dir=DEFAULT_RULES_DIR,
          semgrep_path=live_semgrep,
      )
      self.assertEqual(neg_res.status, "PASSED", (neg_res.findings, neg_res.errors))
      self.assertEqual(neg_res.findings, ())

  def test_offline_bash_scar_sh_0024_rule_positive_and_negative_fixtures(
      self,
  ) -> None:
    """Verifies GH-601 Bash MIT Semgrep rule SCAR-SH-0024 offline against positive and negative fixtures."""
    from lib.guards.semgrep_guard import (
        run_semgrep_scan,
        validate_rules_with_semgrep,
    )
    from lib.guards.semgrep_rules import (
        DEFAULT_RULES_DIR,
        discover_semgrep_rule_files,
    )
    from lib.optional_tools import find_optional_tool

    rel_files = {
        os.path.relpath(path, DEFAULT_RULES_DIR).replace(os.sep, "/")
        for path in discover_semgrep_rule_files(DEFAULT_RULES_DIR)
    }
    self.assertIn("bash/SCAR-SH-0024.yaml", rel_files)

    live_semgrep = find_optional_tool("semgrep", repo_root=REPO_ROOT)
    if live_semgrep is None:
      self.skipTest("semgrep not installed on host or in .venv/bin")

    val_status, val_errors = validate_rules_with_semgrep(
        rules_dir=DEFAULT_RULES_DIR,
        repo_root=REPO_ROOT,
        semgrep_path=live_semgrep,
    )
    self.assertEqual(val_status, "PASSED", val_errors)
    self.assertEqual(val_errors, ())

    with tempfile.TemporaryDirectory() as pos_dir:
      _write_text(
          os.path.join(pos_dir, "bad_git_show.sh"),
          (
              "#!/usr/bin/env bash\n"
              "git show $H:ARCHITECTURE.md\n"
              'git show "$SHA:pubspec.yaml"\n'
              'git -C "$REPO" show --no-patch $COMMIT:path/to/file.py\n'
          ),
      )
      pos_res = run_semgrep_scan(
          pos_dir,
          repo_root=pos_dir,
          rules_dir=DEFAULT_RULES_DIR,
          semgrep_path=live_semgrep,
      )
      self.assertEqual(pos_res.status, "VIOLATIONS", pos_res.errors)
      hits = [f for f in pos_res.findings if f.scar_id == "SCAR-SH-0024"]
      self.assertGreaterEqual(len(hits), 3, pos_res.findings)

    with tempfile.TemporaryDirectory() as neg_dir:
      _write_text(
          os.path.join(neg_dir, "clean_git_show.sh"),
          (
              "#!/usr/bin/env bash\n"
              "# git show $H:ARCHITECTURE.md\n"
              'git show "${H}:ARCHITECTURE.md"\n'
              'git show "${SHA}:path/to/file.py"\n'
              "git show HEAD:README.md\n"
              "git show '$H:ARCHITECTURE.md'\n"
              "git show --format=%H:%s HEAD\n"
          ),
      )
      neg_res = run_semgrep_scan(
          neg_dir,
          repo_root=neg_dir,
          rules_dir=DEFAULT_RULES_DIR,
          semgrep_path=live_semgrep,
      )
      self.assertEqual(neg_res.status, "PASSED", (neg_res.findings, neg_res.errors))
      self.assertEqual(neg_res.findings, ())

  def test_thin_cli_wrapper_and_no_shebang_in_lib_modules(self) -> None:
    """Enforces SCAR-ARCH-0005 layer separation across new lib/ and scripts/ modules."""
    import ast

    for rel_lib in (
        os.path.join("lib", "optional_tools.py"),
        os.path.join("lib", "guards", "semgrep_rules.py"),
        os.path.join("lib", "guards", "semgrep_guard.py"),
    ):
      abs_lib = os.path.join(REPO_ROOT, rel_lib)
      with open(abs_lib, "r", encoding="utf-8") as fh:
        first_line = fh.readline()
      self.assertFalse(
          first_line.startswith("#!"),
          f"{rel_lib} must not contain a shebang header",
      )

    wrapper_path = os.path.join(REPO_ROOT, "scripts", "semgrep_check.py")
    self.assertTrue(os.path.isfile(wrapper_path))
    with open(wrapper_path, "r", encoding="utf-8") as fh:
      wrapper_src = fh.read()
    self.assertIn("sys.exit(SemgrepCheckScript().execute())", wrapper_src)
    tree = ast.parse(wrapper_src, filename=wrapper_path)
    local_defs = [
        node.name
        for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
    ]
    self.assertEqual(local_defs, [])


if __name__ == "__main__":
  unittest.main()
