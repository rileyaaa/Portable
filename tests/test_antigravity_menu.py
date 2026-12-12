"""Offline adapter regressions, including synthetic upstream status and URL handling."""
import contextlib
import importlib.util
import io
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, call, patch


MODULE = Path(__file__).resolve().parents[1] / "tool/antigravity/menu.py"
SPEC = importlib.util.spec_from_file_location("portable_google_menu", MODULE)
menu = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = menu
SPEC.loader.exec_module(menu)


class GoogleMenuTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.home = self.root / "antigravity/home"
        self.home.mkdir(parents=True)
        self.work = self.root / "work"
        self.work.mkdir()
        self.session = menu.Session(self.root, self.home, self.work)
        self.enterContext(contextlib.redirect_stderr(io.StringIO()))
        self.output = self.enterContext(contextlib.redirect_stdout(io.StringIO()))

    def test_cold_menu_and_navigation_do_not_download(self):
        with patch.object(self.session, "prepare", side_effect=AssertionError), patch("builtins.input", return_value="0"):
            self.assertEqual(self.session.menu(), 80)
        with patch("builtins.input", return_value="q"):
            self.assertEqual(self.session.menu(), 0)
        self.assertIn("Google Antigravity CLI", self.output.getvalue())

    def test_restore_and_continue_use_same_profile(self):
        self.session.native = Mock(side_effect=[0, 9])
        with patch("builtins.input", return_value="2"):
            self.assertEqual(self.session.menu(), 9)
        self.assertEqual(self.session.native.call_args_list,
                         [call(["login", "--status"], quiet=True, timeout=menu.STATUS_SECONDS),
                          call(["--sandbox", "--continue"])])
        self.assertEqual(self.session.environment()["GEMINI_HOME"], str(self.home / ".gemini"))

    def test_history_passes_one_selected_id(self):
        self.session.native = Mock(side_effect=[0, 0, 0])
        with patch("builtins.input", side_effect=["3", "id A"]):
            self.assertEqual(self.session.menu(), 0)
        self.assertEqual(self.session.native.call_args_list[0], call(["conversations", "list"]))
        self.assertEqual(self.session.native.call_args_list[-1], call(["--sandbox", "--conversation", "id A"]))

    def test_sensitive_auth_actions_are_not_logged_or_forwarded(self):
        self.session.native = Mock(return_value=5)
        with patch.object(self.session, "login", return_value=43) as login:
            self.assertEqual(self.session.dispatch(["login"]), 43)
            self.assertEqual(self.session.dispatch(["login", "--no-browser"]), 43)
            self.assertEqual(login.call_count, 2)
        for args in (["--antigravity-auth", "api"], ["login", "--browser"], ["login", "--log-file", "x"],
                     ["--model", "g", "login"], ["update"], ["--sandbox", "install"]):
            with self.subTest(args=args), self.assertRaises(menu.PortableError):
                self.session.dispatch(args)
        self.session.native.assert_not_called()

    def test_commands_values_do_not_enter_menu_or_request_a_login(self):
        self.session.native = Mock(return_value=7)
        for argv in (["--help"], ["--version"], ["help", "login"], ["conversations", "list"], ["login", "-h"]):
            self.assertEqual(self.session.dispatch(argv), 7)
            self.session.native.assert_called_with(argv)
        prefs = menu.Preferences(model="default", effort="medium", mode="plan")
        self.session.prefs = prefs
        argv = ["-p", "login", "--model", "other", "--effort=low", "--output-format", "json"]
        self.session.native.side_effect = [0, 17]
        self.assertEqual(self.session.dispatch(argv), 17)
        self.session.native.assert_called_with(["--sandbox", "--mode", "plan", *argv])

    def test_noninteractive_signed_out_and_unknown_fail_closed(self):
        self.session.native = Mock()
        with patch.object(menu, "interactive_console", return_value=False):
            self.assertEqual(self.session.dispatch(["login"]), 2)
            self.session.native.assert_not_called()
        for reply, expected in [(1, 1), (42, 2), (subprocess.TimeoutExpired("agy", 1), 2)]:
            self.session.native.side_effect = [reply]
            self.assertEqual(self.session.dispatch(["-p", "prompt"]), expected)
            self.session.native.assert_called_with(["login", "--status"], quiet=True, timeout=menu.STATUS_SECONDS)

    def test_failed_logout_never_starts_other_login(self):
        self.session.native = Mock(side_effect=[0, 0])
        with patch("builtins.input", side_effect=["6", "y", "q"]), patch.object(self.session, "login") as login:
            self.assertEqual(self.session.menu(), 0)
            login.assert_not_called()

    def test_account_switch_checks_logout_and_login_in_order(self):
        self.session.native = Mock(side_effect=[0, 1, 0, 0])
        with (patch("builtins.input", side_effect=["6", "y", "q"]),
              patch.object(self.session, "prepare"),
              patch.object(menu, "hidden_input", contextlib.nullcontext),
              patch.object(menu, "interactive_console", return_value=True)):
            self.assertEqual(self.session.menu(), 0)
        self.assertEqual([args.args[0] for args in self.session.native.call_args_list],
                         [["logout"], ["login", "--status"], ["login", "--no-browser"], ["login", "--status"]])

    def test_timeout_redoes_native_flow_without_buffering_url_or_code(self):
        self.session.native = Mock(side_effect=[subprocess.TimeoutExpired("agy", 1), 0, 0])
        with (patch.object(self.session, "prepare"), patch.object(menu, "hidden_input", contextlib.nullcontext),
              patch.object(menu, "interactive_console", return_value=True), patch("builtins.input", return_value="r")):
            self.assertEqual(self.session.login(), 0)
        self.assertEqual(self.session.native.call_args_list,
                         [call(["login", "--no-browser"], timeout=menu.LOGIN_SECONDS)] * 2 +
                         [call(["login", "--status"], quiet=True, timeout=menu.STATUS_SECONDS)])
        self.assertEqual(list(self.home.iterdir()), [])

    def test_project_save_and_restore(self):
        with patch("builtins.input", side_effect=["w", "子目录 A/一期", "q"]):
            self.assertEqual(self.session.menu(), 0)
        expected = self.work / "子目录 A/一期"
        self.assertTrue(expected.is_dir())
        restored = menu.Session(self.root, self.home, self.work)
        self.assertEqual(restored.work, expected)
        self.assertEqual(restored.environment()["ANTIGRAVITY_PORTABLE_WORK"], str(expected))
        expected.rmdir()
        stale = menu.Session(self.root, self.home, self.work)
        with self.assertRaises(menu.PortableError):
            stale.native(["--continue"])
        with patch("builtins.input", side_effect=["w", "", "q"]):
            self.assertEqual(stale.menu(), 0)
        self.assertEqual(stale.work, self.work)

    def test_project_boundaries(self):
        for unsafe in ("../outside", r"C:\external", r"\\host\share", "p:alt", "a/NUL", "a/b."):
            with self.subTest(path=unsafe), self.assertRaises(menu.PortableError):
                menu.project(self.work, unsafe, create=True)

    def test_cancel_returns_without_running_a_session(self):
        self.session.native = Mock(side_effect=KeyboardInterrupt)
        with (patch.object(self.session, "prepare"), patch.object(menu, "hidden_input", contextlib.nullcontext),
              patch.object(menu, "interactive_console", return_value=True)):
            self.assertEqual(self.session.login(), 130)
        self.assertEqual(self.session.native.call_count, 1)

    def test_preferences_roundtrip_without_changing_upstream_state(self):
        self.session.save(menu.Preferences("example model", "high", "plan", "socks5://[::1]:1080"))
        self.assertEqual(menu.Preferences.read(self.session.config), self.session.prefs)
        for invalid in ("https://a:b@example.com:443", "https://example.com:443/", "http://x:99999", "ftp://x:443"):
            with self.subTest(invalid=invalid), self.assertRaises(menu.PortableError):
                menu.Preferences(proxy=invalid).save(self.session.config)
        self.assertEqual(menu.Preferences.read(self.session.config).proxy, "socks5://[::1]:1080")
        with patch.dict(os.environ, {"GEMINI_API_KEY": "test", "GOOGLE_GEMINI_BASE_URL": "test",
                                     "NO_PROXY": "*", "ALL_PROXY": "http://ambient:1080"}, clear=True):
            child = self.session.environment()
            self.assertEqual(child["ANTIGRAVITY_PORTABLE_PROXY_ENABLED"], "1")
            self.assertEqual(child["HTTPS_PROXY"], self.session.prefs.proxy)
            self.assertEqual(child["ALL_PROXY"], self.session.prefs.proxy)
            self.assertEqual(child["AGY_CLI_FORCE_FILE_TOKEN_STORAGE"], "1")
            self.assertEqual(child["AGY_CLI_DISABLE_AUTO_UPDATE"], "true")
            self.assertNotIn("GEMINI_API_KEY", child)
            self.assertNotIn("GOOGLE_GEMINI_BASE_URL", child)
            self.assertNotEqual(child["NO_PROXY"], "*")

    def test_offline_check_never_fetches_missing_cli(self):
        env = {"PATH": str(self.root), **dict.fromkeys(("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "TEMP", "TMP"),
                                                       str(self.home))}
        env["GEMINI_HOME"] = str(self.home / ".gemini")
        with (patch.object(self.session, "environment", return_value=env),
              patch.object(self.session, "prepare") as prepare,
              patch.object(menu.shutil, "which", side_effect=[str(self.root / "tool/python/python.exe"),
                                                             str(self.root / "tool/node/node.exe")]),
              patch.object(menu.subprocess, "run", return_value=Mock(returncode=0))):
            with self.assertRaisesRegex(menu.PortableError, "bin/agy.exe"):
                self.session.dispatch(["--antigravity-check"])
            prepare.assert_not_called()
        with patch.object(self.session, "environment", return_value={**env, "CODEX_HOME": str(self.home)}):
            with self.assertRaises(menu.PortableError):
                self.session.check()


if __name__ == "__main__":
    unittest.main()
