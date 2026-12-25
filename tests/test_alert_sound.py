#!/usr/bin/env python3
"""Hermetic unit tests for audio alert notifications config, playback, and CLI (GH-641)."""

import json
import os
import sys
import tempfile
import unittest

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
  sys.path.insert(0, _REPO_ROOT)

from lib.config import (  # noqa: E402
    DEFAULT_NOTIFICATIONS_CONFIG,
    DEFAULT_NOTIFICATIONS_SOUND_FILE,
    DEFAULT_WORKFLOW_CONFIG,
    WorkflowConfigLoader,
    get_workflow_config,
    load_default_config,
    load_notifications_config,
    resolve_workflow_config,
)
from lib.config.agent_paths import AgentPathRegistry, PathContext  # noqa: E402


class TestNotificationsConfigCascade(unittest.TestCase):
  """Verifies notifications config defaults, cascading, env overrides, and base dir provenance."""

  def test_default_config_json_and_constants_define_ui_interaction_bell_default(
      self,
  ) -> None:
    """Default config sets soundFile to ui_interaction_bell and all toggles to True."""
    self.assertEqual(DEFAULT_NOTIFICATIONS_SOUND_FILE, "ui_interaction_bell")
    expected = {
        "soundFile": "ui_interaction_bell",
        "onAskQuestion": True,
        "onStop": True,
        "onError": True,
        "activeTicketOnly": True,
    }
    self.assertEqual(DEFAULT_NOTIFICATIONS_CONFIG, expected)
    self.assertEqual(DEFAULT_WORKFLOW_CONFIG["notifications"], expected)

    loaded = load_default_config(plugin_root=_REPO_ROOT)
    self.assertIn("notifications", loaded)
    for key, val in expected.items():
      self.assertEqual(loaded["notifications"][key], val)

  def test_resolve_and_get_workflow_config_cascade_layers_and_env_overrides(
      self,
  ) -> None:
    """Cascades default -> user-global -> project-local -> MAKEFILE_WORKFLOW_NOTIFICATIONS_*."""
    with tempfile.TemporaryDirectory() as tmpdir:
      home_dir = os.path.join(tmpdir, "home")
      ws_dir = os.path.join(tmpdir, "repo")
      os.makedirs(os.path.join(ws_dir, ".workflow"), exist_ok=True)
      profile = AgentPathRegistry(home_dir=home_dir).get_profile("gemini")
      os.makedirs(os.path.dirname(profile.global_config_path), exist_ok=True)

      with open(profile.global_config_path, "w", encoding="utf-8") as f:
        json.dump(
            {
                "notifications": {
                    "soundFile": "sounds/global.mp3",
                    "onStop": False,
                    "activeTicketOnly": False,
                }
            },
            f,
        )

      local_cfg_path = os.path.join(ws_dir, ".workflow", "config.json")
      with open(local_cfg_path, "w", encoding="utf-8") as f:
        json.dump(
            {
                "notifications": {
                    "onError": False,
                }
            },
            f,
        )

      # 1. File cascade without env overrides
      cfg = resolve_workflow_config(
          workspace_dir=ws_dir,
          home_dir=home_dir,
          agent="gemini",
          plugin_root=_REPO_ROOT,
          env={},
      )
      self.assertEqual(
          cfg["notifications"],
          {
              "soundFile": "sounds/global.mp3",
              "onAskQuestion": True,
              "onStop": False,
              "onError": False,
              "activeTicketOnly": False,
          },
      )
      self.assertEqual(cfg["envOverrides"], [])

      # 2. get_workflow_config returns identical normalized notifications block
      hook_cfg, _ = WorkflowConfigLoader(
          context=PathContext(
              workspace_dir=ws_dir,
              home_dir=home_dir,
              agent="gemini",
              plugin_root=_REPO_ROOT,
          ),
          env={},
      ).get_workflow_config([ws_dir])
      self.assertEqual(hook_cfg["notifications"], cfg["notifications"])

      # 3. Environment overrides including explicit empty string soundFile to silence
      env_overrides = {
          "MAKEFILE_WORKFLOW_NOTIFICATIONS_SOUND_FILE": "",
          "MAKEFILE_WORKFLOW_NOTIFICATIONS_ON_ASK_QUESTION": "false",
          "MAKEFILE_WORKFLOW_NOTIFICATIONS_ON_STOP": "true",
          "MAKEFILE_WORKFLOW_NOTIFICATIONS_ON_ERROR": "1",
          "MAKEFILE_WORKFLOW_NOTIFICATIONS_ACTIVE_TICKET_ONLY": "yes",
      }
      cfg_env = resolve_workflow_config(
          workspace_dir=ws_dir,
          home_dir=home_dir,
          agent="gemini",
          plugin_root=_REPO_ROOT,
          env=env_overrides,
      )
      self.assertEqual(
          cfg_env["notifications"],
          {
              "soundFile": "",
              "onAskQuestion": False,
              "onStop": True,
              "onError": True,
              "activeTicketOnly": True,
          },
      )
      self.assertIn(
          "MAKEFILE_WORKFLOW_NOTIFICATIONS_SOUND_FILE=",
          cfg_env["envOverrides"],
      )
      self.assertIn(
          "MAKEFILE_WORKFLOW_NOTIFICATIONS_ON_ASK_QUESTION=False",
          cfg_env["envOverrides"],
      )

  def test_invalid_notifications_values_fall_back_safely_to_defaults(
      self,
  ) -> None:
    """Non-string soundFile or non-bool toggles fall back to canonical defaults."""
    with tempfile.TemporaryDirectory() as tmpdir:
      home_dir = os.path.join(tmpdir, "home")
      ws_dir = os.path.join(tmpdir, "repo")
      os.makedirs(os.path.join(ws_dir, ".workflow"), exist_ok=True)
      with open(
          os.path.join(ws_dir, ".workflow", "config.json"),
          "w",
          encoding="utf-8",
      ) as f:
        json.dump(
            {
                "notifications": {
                    "soundFile": 12345,
                    "onAskQuestion": "maybe",
                    "onStop": 1,
                    "onError": None,
                    "activeTicketOnly": [],
                }
            },
            f,
        )

      cfg = resolve_workflow_config(
          workspace_dir=ws_dir,
          home_dir=home_dir,
          agent="gemini",
          plugin_root=_REPO_ROOT,
          env={},
      )
      self.assertEqual(cfg["notifications"], DEFAULT_NOTIFICATIONS_CONFIG)

  def test_load_notifications_config_tracks_declaring_layer_base_dir(
      self,
  ) -> None:
    """Declaring layer determines base dir: global config parent vs workspace root vs env."""
    with tempfile.TemporaryDirectory() as tmpdir:
      home_dir = os.path.join(tmpdir, "home")
      ws_dir = os.path.join(tmpdir, "repo")
      os.makedirs(os.path.join(ws_dir, ".workflow"), exist_ok=True)
      profile = AgentPathRegistry(home_dir=home_dir).get_profile("gemini")
      global_dir = os.path.dirname(profile.global_config_path)
      os.makedirs(global_dir, exist_ok=True)

      # Case A: default only -> plugin_root
      notif_a, base_a, src_a = load_notifications_config(
          {"workspacePaths": [ws_dir]},
          agent="gemini",
          home_dir=home_dir,
          plugin_root=_REPO_ROOT,
          env={},
      )
      self.assertEqual(notif_a["soundFile"], "ui_interaction_bell")
      self.assertEqual(os.path.normpath(base_a), os.path.normpath(_REPO_ROOT))
      self.assertEqual(src_a, "defaults")

      # Case B: user-global declares soundFile, project-local only changes onStop
      with open(profile.global_config_path, "w", encoding="utf-8") as f:
        json.dump({"notifications": {"soundFile": "sounds/ping.wav"}}, f)
      with open(
          os.path.join(ws_dir, ".workflow", "config.json"),
          "w",
          encoding="utf-8",
      ) as f:
        json.dump({"notifications": {"onStop": False}}, f)

      notif_b, base_b, _ = load_notifications_config(
          {"workspacePaths": [ws_dir]},
          agent="gemini",
          home_dir=home_dir,
          plugin_root=_REPO_ROOT,
          env={},
      )
      self.assertEqual(notif_b["soundFile"], "sounds/ping.wav")
      self.assertFalse(notif_b["onStop"])
      self.assertEqual(os.path.normpath(base_b), os.path.normpath(global_dir))

      # Case C: project-local overrides soundFile -> workspace root
      with open(
          os.path.join(ws_dir, ".workflow", "config.json"),
          "w",
          encoding="utf-8",
      ) as f:
        json.dump({"notifications": {"soundFile": "local/ding.wav"}}, f)

      notif_c, base_c, _ = load_notifications_config(
          {"workspacePaths": [ws_dir]},
          agent="gemini",
          home_dir=home_dir,
          plugin_root=_REPO_ROOT,
          env={},
      )
      self.assertEqual(notif_c["soundFile"], "local/ding.wav")
      self.assertEqual(os.path.normpath(base_c), os.path.normpath(ws_dir))

      # Case D: env var overrides soundFile -> workspace root
      notif_d, base_d, _ = load_notifications_config(
          {"workspacePaths": [ws_dir]},
          agent="gemini",
          home_dir=home_dir,
          plugin_root=_REPO_ROOT,
          env={"MAKEFILE_WORKFLOW_NOTIFICATIONS_SOUND_FILE": "env/chime.wav"},
      )
      self.assertEqual(notif_d["soundFile"], "env/chime.wav")
      self.assertEqual(os.path.normpath(base_d), os.path.normpath(ws_dir))


class TestBundledSoundsAndPathResolution(unittest.TestCase):
  """Verifies bundled CC0 sounds, CREDITS.md, and sound target resolution."""

  def test_bundled_cc0_sounds_and_credits_exist_without_school_bell(
      self,
  ) -> None:
    """All six CC0 MP3 sounds and CREDITS.md exist; CC BY 4.0 school_bell is excluded."""
    from lib.alert_sound import BUNDLED_SOUNDS

    expected_stems = (
        "bell_hit",
        "horns_tada",
        "satisfy_fx",
        "synth_trumpet_reverb",
        "ui_interaction_bell",
        "victory_fanfare",
    )
    self.assertEqual(BUNDLED_SOUNDS, expected_stems)
    sounds_dir = os.path.join(_REPO_ROOT, "assets", "sounds")
    self.assertTrue(os.path.isdir(sounds_dir))
    self.assertFalse(
        os.path.exists(os.path.join(sounds_dir, "school_bell.mp3"))
    )
    self.assertFalse(
        os.path.exists(os.path.join(sounds_dir, "school_bell.wav"))
    )

    for stem in expected_stems:
      mp3_path = os.path.join(sounds_dir, f"{stem}.mp3")
      self.assertTrue(os.path.isfile(mp3_path), f"Missing {mp3_path}")
      self.assertGreater(os.path.getsize(mp3_path), 1024)

    credits_path = os.path.join(sounds_dir, "CREDITS.md")
    self.assertTrue(os.path.isfile(credits_path))
    with open(credits_path, "r", encoding="utf-8") as f:
      credits_text = f.read()
    for stem in expected_stems:
      self.assertIn(stem, credits_text)
    self.assertIn("Creative Commons 0", credits_text)
    self.assertNotIn("school_bell", credits_text)

  def test_resolve_sound_target_handles_bundled_relative_tilde_abs_bell_and_off(
      self,
  ) -> None:
    """Resolves disabled tokens, bell, bundled stems, relative, tilde, and absolute paths."""
    from lib.alert_sound import resolve_sound_target

    with tempfile.TemporaryDirectory() as tmpdir:
      home_dir = os.path.join(tmpdir, "home")
      base_dir = os.path.join(tmpdir, "base")
      ws_dir = os.path.join(tmpdir, "ws")

      for off_token in ("", "   ", "off", "NONE", "Off"):
        target = resolve_sound_target(
            off_token,
            base_dir=base_dir,
            plugin_root=_REPO_ROOT,
            home_dir=home_dir,
            workspace_dir=ws_dir,
        )
        self.assertEqual(target.kind, "disabled")
        self.assertEqual(target.path, "")

      bell_target = resolve_sound_target(
          "BELL",
          base_dir=base_dir,
          plugin_root=_REPO_ROOT,
          home_dir=home_dir,
      )
      self.assertEqual(bell_target.kind, "bell")
      self.assertEqual(bell_target.path, "/dev/tty")

      bundled = resolve_sound_target(
          "ui_interaction_bell",
          base_dir=base_dir,
          plugin_root=_REPO_ROOT,
          home_dir=home_dir,
      )
      self.assertEqual(bundled.kind, "file")
      self.assertEqual(
          os.path.normpath(bundled.path),
          os.path.normpath(
              os.path.join(
                  _REPO_ROOT, "assets", "sounds", "ui_interaction_bell.mp3"
              )
          ),
      )

      rel_target = resolve_sound_target(
          "sounds/custom.wav",
          base_dir=base_dir,
          plugin_root=_REPO_ROOT,
          home_dir=home_dir,
      )
      self.assertEqual(rel_target.kind, "file")
      self.assertEqual(
          os.path.normpath(rel_target.path),
          os.path.normpath(os.path.join(base_dir, "sounds", "custom.wav")),
      )

      tilde_target = resolve_sound_target(
          "~/alerts/ping.mp3",
          base_dir=base_dir,
          plugin_root=_REPO_ROOT,
          home_dir=home_dir,
      )
      self.assertEqual(tilde_target.kind, "file")
      self.assertEqual(
          os.path.normpath(tilde_target.path),
          os.path.normpath(os.path.join(home_dir, "alerts", "ping.mp3")),
      )

      abs_path = os.path.join(tmpdir, "abs.ogg")
      abs_target = resolve_sound_target(
          abs_path,
          base_dir=base_dir,
          plugin_root=_REPO_ROOT,
          home_dir=home_dir,
      )
      self.assertEqual(abs_target.kind, "file")
      self.assertEqual(
          os.path.normpath(abs_target.path), os.path.normpath(abs_path)
      )


class TestAudioPlayerSelectionAndPlayback(unittest.TestCase):
  """Verifies cross-platform player resolution, detached Popen flags, bell, and CLI."""

  def test_linux_extension_priority_and_wav_only_aplay_guard(self) -> None:
    """Linux picks extension-safe backends and restricts aplay strictly to .wav."""
    from lib.alert_sound import select_audio_command

    # .wav prefers pw-play over paplay/ffplay/aplay
    cmd_wav = select_audio_command(
        "/tmp/chime.wav",
        platform_name="linux",
        is_wsl=False,
        which_fn=lambda b: f"/usr/bin/{b}"
        if b in ("pw-play", "paplay", "ffplay", "aplay")
        else None,
    )
    self.assertIsNotNone(cmd_wav)
    self.assertEqual(cmd_wav.backend, "pw-play")
    self.assertEqual(cmd_wav.argv, ("/usr/bin/pw-play", "--", "/tmp/chime.wav"))

    # .wav falls back to aplay -q when only aplay exists
    cmd_aplay = select_audio_command(
        "/tmp/chime.wav",
        platform_name="linux",
        is_wsl=False,
        which_fn=lambda b: "/usr/bin/aplay" if b == "aplay" else None,
    )
    self.assertIsNotNone(cmd_aplay)
    self.assertEqual(cmd_aplay.backend, "aplay")
    self.assertEqual(
        cmd_aplay.argv, ("/usr/bin/aplay", "-q", "--", "/tmp/chime.wav")
    )

    # .mp3 and .ogg NEVER select aplay
    for compressed in ("/tmp/chime.mp3", "/tmp/chime.ogg", "/tmp/chime.m4a"):
      cmd_none = select_audio_command(
          compressed,
          platform_name="linux",
          is_wsl=False,
          which_fn=lambda b: "/usr/bin/aplay" if b == "aplay" else None,
      )
      self.assertIsNone(cmd_none)

    # .mp3 prefers ffplay over pw-play
    cmd_mp3 = select_audio_command(
        "/tmp/chime.mp3",
        platform_name="linux",
        is_wsl=False,
        which_fn=lambda b: f"/usr/bin/{b}"
        if b in ("ffplay", "pw-play", "mpv")
        else None,
    )
    self.assertIsNotNone(cmd_mp3)
    self.assertEqual(cmd_mp3.backend, "ffplay")
    self.assertEqual(
        cmd_mp3.argv,
        (
            "/usr/bin/ffplay",
            "-nodisp",
            "-autoexit",
            "-loglevel",
            "quiet",
            "-i",
            "/tmp/chime.mp3",
        ),
    )

    # .mp3 falls back to mpv then pw-play when ffplay missing
    cmd_mpv = select_audio_command(
        "/tmp/chime.mp3",
        platform_name="linux",
        is_wsl=False,
        which_fn=lambda b: f"/usr/bin/{b}" if b in ("mpv", "pw-play") else None,
    )
    self.assertIsNotNone(cmd_mpv)
    self.assertEqual(cmd_mpv.backend, "mpv")
    self.assertEqual(
        cmd_mpv.argv,
        ("/usr/bin/mpv", "--no-video", "--really-quiet", "--", "/tmp/chime.mp3"),
    )

  def test_macos_windows_and_wsl_player_selection(self) -> None:
    """Selects afplay on macOS, winsound/PowerShell on Windows, and WSL fallback."""
    from lib.alert_sound import select_audio_command

    # macOS prefers afplay
    cmd_mac = select_audio_command(
        "/tmp/chime.mp3",
        platform_name="darwin",
        is_wsl=False,
        which_fn=lambda b: f"/usr/bin/{b}" if b in ("afplay", "ffplay") else None,
    )
    self.assertIsNotNone(cmd_mac)
    self.assertEqual(cmd_mac.backend, "afplay")
    self.assertEqual(cmd_mac.argv, ("/usr/bin/afplay", "--", "/tmp/chime.mp3"))

    # Windows .wav selects PowerShell SoundPlayer for detached safety (BLOCKER-2)
    cmd_win_wav = select_audio_command(
        "C:\\alerts\\chime.wav",
        platform_name="win32",
        is_wsl=False,
        which_fn=lambda b: "C:\\Windows\\System32\\powershell.exe"
        if b == "powershell"
        else None,
    )
    self.assertIsNotNone(cmd_win_wav)
    self.assertEqual(cmd_win_wav.backend, "powershell-soundplayer")

    # Windows .mp3 uses PowerShell MediaPlayer with env var path (no raw injection)
    evil_path = "C:\\tmp\\a'b;calc.exe.mp3"
    cmd_win_mp3 = select_audio_command(
        evil_path,
        platform_name="win32",
        is_wsl=False,
        which_fn=lambda b: "C:\\Windows\\System32\\powershell.exe"
        if b == "powershell"
        else None,
    )
    self.assertIsNotNone(cmd_win_mp3)
    self.assertEqual(cmd_win_mp3.backend, "powershell-mediaplayer")
    self.assertEqual(
        cmd_win_mp3.extra_env.get("MAKEFLOW_ALERT_SOUND_PATH"), evil_path
    )
    self.assertNotIn("calc.exe", " ".join(cmd_win_mp3.argv))

    # WSL prefers Linux player when present, falls back to powershell.exe when absent
    cmd_wsl_linux = select_audio_command(
        "/tmp/chime.mp3",
        platform_name="linux",
        is_wsl=True,
        which_fn=lambda b: f"/usr/bin/{b}"
        if b in ("pw-play", "powershell.exe")
        else None,
    )
    self.assertIsNotNone(cmd_wsl_linux)
    self.assertEqual(cmd_wsl_linux.backend, "pw-play")

    cmd_wsl_ps = select_audio_command(
        "/tmp/chime.mp3",
        platform_name="linux",
        is_wsl=True,
        which_fn=lambda b: "/mnt/c/Windows/System32/powershell.exe"
        if b == "powershell.exe"
        else None,
        wslpath_fn=lambda p: "C:\\tmp\\chime.mp3",
    )
    self.assertIsNotNone(cmd_wsl_ps)
    self.assertEqual(cmd_wsl_ps.backend, "wsl-powershell-mediaplayer")
    self.assertEqual(
        cmd_wsl_ps.extra_env.get("MAKEFLOW_ALERT_SOUND_PATH"),
        "C:\\tmp\\chime.mp3",
    )
    self.assertEqual(
        cmd_wsl_ps.extra_env.get("WSLENV"), "MAKEFLOW_ALERT_SOUND_PATH/w"
    )

  def test_wsl_env_appends_w_flag_preserving_existing_wslenv(self) -> None:
    """WSL fallback appends MAKEFLOW_ALERT_SOUND_PATH/w without clobbering existing WSLENV (BLOCKER-1)."""
    from unittest import mock
    from lib.alert_sound import ResolvedSoundTarget, play_alert_detached

    with tempfile.TemporaryDirectory() as tmpdir:
      sound_file = os.path.join(tmpdir, "chime.mp3")
      with open(sound_file, "wb") as f:
        f.write(b"ID3dummy")

      captured = []

      def _fake_popen(argv, **kwargs):
        captured.append((argv, kwargs))
        return mock.MagicMock()

      outcome = play_alert_detached(
          ResolvedSoundTarget(kind="file", path=sound_file, raw_value=sound_file),
          env={"WSLENV": "USERPROFILE/up:PATH/l"},
          platform_name="linux",
          is_wsl=True,
          which_fn=lambda b: "/mnt/c/Windows/System32/powershell.exe"
          if b == "powershell.exe"
          else None,
          wslpath_fn=lambda p: "C:\\tmp\\chime.mp3",
          popen_fn=_fake_popen,
      )
      self.assertTrue(outcome.played)
      self.assertEqual(len(captured), 1)
      child_env = captured[0][1]["env"]
      self.assertEqual(
          child_env["WSLENV"],
          "USERPROFILE/up:PATH/l:MAKEFLOW_ALERT_SOUND_PATH/w",
      )
      self.assertEqual(child_env["MAKEFLOW_ALERT_SOUND_PATH"], "C:\\tmp\\chime.mp3")

  def test_win32_wav_detached_spawns_detached_child_process(self) -> None:
    """Detached win32 .wav playback spawns an out-of-process child so hook exit cannot truncate audio (BLOCKER-2)."""
    import subprocess
    from unittest import mock
    from lib.alert_sound import ResolvedSoundTarget, play_alert_detached

    with tempfile.TemporaryDirectory() as tmpdir:
      wav_file = os.path.join(tmpdir, "chime.wav")
      with open(wav_file, "wb") as f:
        f.write(b"RIFFdummy")

      # Case 1: PowerShell available -> detached PowerShell SoundPlayer
      captured = []

      def _fake_popen(argv, **kwargs):
        captured.append((argv, kwargs))
        return mock.MagicMock()

      outcome_ps = play_alert_detached(
          ResolvedSoundTarget(kind="file", path=wav_file, raw_value=wav_file),
          env={},
          platform_name="win32",
          is_wsl=False,
          which_fn=lambda b: "C:\\Windows\\System32\\powershell.exe"
          if b == "powershell"
          else None,
          popen_fn=_fake_popen,
      )
      self.assertTrue(outcome_ps.played)
      self.assertEqual(outcome_ps.backend, "powershell-soundplayer")
      self.assertEqual(len(captured), 1)
      self.assertEqual(captured[0][1]["stdin"], subprocess.DEVNULL)
      self.assertEqual(captured[0][1]["stdout"], subprocess.DEVNULL)
      self.assertEqual(captured[0][1]["stderr"], subprocess.DEVNULL)
      self.assertIn("creationflags", captured[0][1])

      # Case 2: PowerShell absent -> detached python winsound subprocess (never in-process SND_ASYNC)
      captured.clear()
      outcome_py = play_alert_detached(
          ResolvedSoundTarget(kind="file", path=wav_file, raw_value=wav_file),
          env={},
          platform_name="win32",
          is_wsl=False,
          which_fn=lambda b: None,
          popen_fn=_fake_popen,
      )
      self.assertTrue(outcome_py.played)
      self.assertEqual(outcome_py.backend, "python-winsound")
      self.assertEqual(len(captured), 1)
      self.assertEqual(
          captured[0][1]["env"]["MAKEFLOW_ALERT_SOUND_PATH"], wav_file
      )

  def test_leading_hyphen_filenames_guarded_across_all_backends_and_wslpath(
      self,
  ) -> None:
    """Prevents CLI option injection on leading-hyphen filenames across all players and wslpath (BLOCKER-3, SCAR-LANG-PYTHON-SYS-0002)."""
    import subprocess
    from unittest import mock
    from lib.alert_sound import _convert_wsl_path, select_audio_command

    for backend in ("pw-play", "paplay", "aplay"):
      cmd = select_audio_command(
          "-evil.wav",
          platform_name="linux",
          is_wsl=False,
          which_fn=lambda b, target=backend: f"/usr/bin/{b}"
          if b == target
          else None,
      )
      self.assertIsNotNone(cmd, f"Expected backend {backend}")
      self.assertIn("--", cmd.argv)
      self.assertEqual(cmd.argv[-1], "./-evil.wav")

    cmd_play = select_audio_command(
        "-evil.wav",
        platform_name="linux",
        is_wsl=False,
        which_fn=lambda b: "/usr/bin/play" if b == "play" else None,
    )
    self.assertIsNotNone(cmd_play)
    self.assertEqual(cmd_play.argv, ("/usr/bin/play", "-q", "./-evil.wav"))

    cmd_afplay = select_audio_command(
        "--volume=0.mp3",
        platform_name="darwin",
        is_wsl=False,
        which_fn=lambda b: "/usr/bin/afplay" if b == "afplay" else None,
    )
    self.assertIsNotNone(cmd_afplay)
    self.assertEqual(
        cmd_afplay.argv, ("/usr/bin/afplay", "--", "./--volume=0.mp3")
    )

    seen_wslpath_args = []

    def _fake_wslpath_run(argv, **kwargs):
      seen_wslpath_args.append(argv)
      return subprocess.CompletedProcess(argv, 0, stdout="C:\\tmp\\-evil.mp3\n")

    with mock.patch("lib.alert_sound.shutil.which", return_value="/usr/bin/wslpath"), \
         mock.patch("lib.alert_sound.subprocess.run", side_effect=_fake_wslpath_run):
      converted = _convert_wsl_path("-evil.mp3")
    self.assertEqual(converted, "C:\\tmp\\-evil.mp3")
    self.assertEqual(
        seen_wslpath_args[0], ["/usr/bin/wslpath", "-w", "./-evil.mp3"]
    )

  def test_write_terminal_bell_fails_open_when_posix_open_flags_absent(
      self,
  ) -> None:
    """_write_terminal_bell handles missing O_NOCTTY/O_NONBLOCK on non-POSIX hosts without AttributeError (NBO-1/NBO-2)."""
    import types
    from unittest import mock
    from lib.alert_sound import _write_terminal_bell

    seen_flags = []

    def _fake_open(_path: str, flags: int) -> int:
      seen_flags.append(flags)
      raise OSError("no tty")

    fake_os = types.SimpleNamespace(
        O_WRONLY=os.O_WRONLY,
        open=_fake_open,
        write=os.write,
        close=os.close,
    )
    self.assertFalse(hasattr(fake_os, "O_NOCTTY"))
    self.assertFalse(hasattr(fake_os, "O_NONBLOCK"))
    with mock.patch("lib.alert_sound.os", fake_os):
      self.assertFalse(_write_terminal_bell(b"\a"))
    self.assertEqual(seen_flags, [os.O_WRONLY])

  def test_play_alert_cli_survives_deleted_cwd_when_sound_file_given(
      self,
  ) -> None:
    """PlayAlertScript uses safe_getcwd() when --sound-file is passed without --workspace (NBO-1)."""
    import io
    import subprocess
    from unittest import mock
    from lib.alert_sound import PlayAlertScript

    with tempfile.TemporaryDirectory() as tmpdir:
      sound_file = os.path.join(tmpdir, "custom.wav")
      with open(sound_file, "wb") as f:
        f.write(b"RIFFdummy")

      out = io.StringIO()
      err = io.StringIO()
      with mock.patch("lib.config.agent_paths.os.getcwd", side_effect=FileNotFoundError("deleted cwd")), \
           mock.patch("lib.alert_sound.os.getcwd", side_effect=FileNotFoundError("deleted cwd")), \
           mock.patch("lib.alert_sound.shutil.which", side_effect=lambda b: "/usr/bin/pw-play" if b == "pw-play" else None), \
           mock.patch("lib.alert_sound.subprocess.run", return_value=subprocess.CompletedProcess([], 0)), \
           mock.patch("lib.alert_sound.sys.platform", "linux"), \
           mock.patch("lib.alert_sound._is_wsl", return_value=False), \
           mock.patch.dict(os.environ, {}, clear=False):
        os.environ.pop("MAKEFLOW_DISABLE_ALERTS", None)
        rc = PlayAlertScript().execute(
            args=["--test", "--sound-file", sound_file],
            stdout=out,
            stderr=err,
        )
      self.assertEqual(rc, 0, f"stderr={err.getvalue()}")
      self.assertIn(sound_file, out.getvalue())

  def test_play_alert_detached_uses_detached_popen_flags_and_fails_open(
      self,
  ) -> None:
    """Detached playback sets start_new_session, DEVNULL, close_fds, and never raises."""
    import subprocess
    from unittest import mock
    from lib.alert_sound import ResolvedSoundTarget, play_alert_detached

    with tempfile.TemporaryDirectory() as tmpdir:
      sound_file = os.path.join(tmpdir, "chime.mp3")
      with open(sound_file, "wb") as f:
        f.write(b"ID3dummy")

      captured = []

      def _fake_popen(argv, **kwargs):
        captured.append((argv, kwargs))
        return mock.MagicMock()

      outcome = play_alert_detached(
          ResolvedSoundTarget(kind="file", path=sound_file, raw_value=sound_file),
          env={},
          platform_name="linux",
          is_wsl=False,
          which_fn=lambda b: "/usr/bin/ffplay" if b == "ffplay" else None,
          popen_fn=_fake_popen,
      )
      self.assertTrue(outcome.played)
      self.assertEqual(outcome.backend, "ffplay")
      self.assertEqual(len(captured), 1)
      argv, kwargs = captured[0]
      self.assertEqual(
          argv,
          [
              "/usr/bin/ffplay",
              "-nodisp",
              "-autoexit",
              "-loglevel",
              "quiet",
              "-i",
              sound_file,
          ],
      )
      self.assertTrue(kwargs.get("start_new_session"))
      self.assertEqual(kwargs.get("stdin"), subprocess.DEVNULL)
      self.assertEqual(kwargs.get("stdout"), subprocess.DEVNULL)
      self.assertEqual(kwargs.get("stderr"), subprocess.DEVNULL)
      self.assertTrue(kwargs.get("close_fds"))
      self.assertFalse(kwargs.get("shell", False))

      # MAKEFLOW_DISABLE_ALERTS=1 suppresses spawn completely
      captured.clear()
      disabled_outcome = play_alert_detached(
          ResolvedSoundTarget(kind="file", path=sound_file, raw_value=sound_file),
          env={"MAKEFLOW_DISABLE_ALERTS": "1"},
          platform_name="linux",
          is_wsl=False,
          which_fn=lambda b: "/usr/bin/ffplay" if b == "ffplay" else None,
          popen_fn=_fake_popen,
      )
      self.assertFalse(disabled_outcome.played)
      self.assertEqual(captured, [])

      # Missing file fails open without spawning
      missing_outcome = play_alert_detached(
          ResolvedSoundTarget(
              kind="file",
              path=os.path.join(tmpdir, "nonexistent.mp3"),
              raw_value="nonexistent.mp3",
          ),
          env={},
          platform_name="linux",
          is_wsl=False,
          which_fn=lambda b: "/usr/bin/ffplay" if b == "ffplay" else None,
          popen_fn=_fake_popen,
      )
      self.assertFalse(missing_outcome.played)
      self.assertEqual(captured, [])

      # Popen OSError fails open cleanly
      def _boom(argv, **kwargs):
        raise OSError("audio device unavailable")

      err_outcome = play_alert_detached(
          ResolvedSoundTarget(kind="file", path=sound_file, raw_value=sound_file),
          env={},
          platform_name="linux",
          is_wsl=False,
          which_fn=lambda b: "/usr/bin/ffplay" if b == "ffplay" else None,
          popen_fn=_boom,
      )
      self.assertFalse(err_outcome.played)

  def test_bell_writes_bel_to_dev_tty_and_never_stdout(self) -> None:
    """Literal 'bell' writes \\a directly to /dev/tty and fails open on OSError."""
    from lib.alert_sound import ResolvedSoundTarget, play_alert_detached

    writes = []

    def _fake_tty_writer(data: bytes) -> bool:
      writes.append(data)
      return True

    outcome = play_alert_detached(
        ResolvedSoundTarget(kind="bell", path="/dev/tty", raw_value="bell"),
        env={},
        tty_writer=_fake_tty_writer,
    )
    self.assertTrue(outcome.played)
    self.assertEqual(outcome.backend, "tty-bell")
    self.assertEqual(writes, [b"\a"])

    # Fail-open when /dev/tty unavailable
    fail_outcome = play_alert_detached(
        ResolvedSoundTarget(kind="bell", path="/dev/tty", raw_value="bell"),
        env={},
        tty_writer=lambda _data: False,
    )
    self.assertFalse(fail_outcome.played)

  def test_play_alert_cli_test_flag_reports_source_path_and_backend(
      self,
  ) -> None:
    """scripts/play_alert.py --test plays synchronously and prints diagnostics."""
    import io
    import subprocess
    from unittest import mock
    from lib.alert_sound import PlayAlertScript

    with tempfile.TemporaryDirectory() as tmpdir:
      sound_file = os.path.join(tmpdir, "custom.wav")
      with open(sound_file, "wb") as f:
        f.write(b"RIFFdummy")

      out = io.StringIO()
      err = io.StringIO()
      ran_cmds = []

      def _fake_run(argv, **kwargs):
        ran_cmds.append((argv, kwargs))
        return subprocess.CompletedProcess(argv, 0)

      with mock.patch("lib.alert_sound.shutil.which", side_effect=lambda b: "/usr/bin/pw-play" if b == "pw-play" else None), \
           mock.patch("lib.alert_sound.subprocess.run", side_effect=_fake_run), \
           mock.patch("lib.alert_sound.sys.platform", "linux"), \
           mock.patch("lib.alert_sound._is_wsl", return_value=False), \
           mock.patch.dict(os.environ, {}, clear=False):
        os.environ.pop("MAKEFLOW_DISABLE_ALERTS", None)
        rc = PlayAlertScript().execute(
            args=["--test", "--sound-file", sound_file, "--workspace", tmpdir],
            stdout=out,
            stderr=err,
        )

      self.assertEqual(rc, 0, f"stderr={err.getvalue()}")
      self.assertEqual(len(ran_cmds), 1)
      text = out.getvalue()
      self.assertIn(sound_file, text)
      self.assertIn("pw-play", text)
      self.assertIn("Config source:", text)

  def test_play_alert_cli_list_sounds_prints_all_cc0_bundled_sounds(
      self,
  ) -> None:
    """--list-sounds lists all six CC0 sounds and excludes school_bell."""
    import io
    from lib.alert_sound import BUNDLED_SOUNDS, PlayAlertScript

    out = io.StringIO()
    err = io.StringIO()
    rc = PlayAlertScript().execute(args=["--list-sounds"], stdout=out, stderr=err)
    self.assertEqual(rc, 0)
    text = out.getvalue()
    for stem in BUNDLED_SOUNDS:
      self.assertIn(stem, text)
    self.assertNotIn("school_bell", text)


if __name__ == "__main__":
  unittest.main()

