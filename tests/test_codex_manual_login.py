"""Offline tests of the console helper against a deterministic app-server peer."""
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import urlencode

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("manual_login", ROOT / "tool/codex-manual-login.py")
login = importlib.util.module_from_spec(spec)
spec.loader.exec_module(login)

URL = "https://auth.openai.com/oauth/authorize?" + urlencode({
    "redirect_uri": "http://127.0.0.1:1455/auth/callback",
    "state": "synthetic", "code_challenge": "synthetic",
})
FAKE = r'''
import json, pathlib, sys
url, mode, path = sys.argv[1:]
def emit(**message):
    print(json.dumps(message), flush=True)
def received():
    message = json.loads(input())
    with pathlib.Path(path).open("a", encoding="utf-8") as record:
        record.write(json.dumps(message) + "\n")
    return message
assert received()["method"] == "initialize"
emit(id=1, result={"userAgent":"fixture"})
assert received()["method"] == "initialized"
assert received() == {"method":"account/login/start", "params":{"type":"chatgpt"}, "id":2}
if mode == "failed-start":
    emit(id=2, error={"message":"synthetic-sensitive-error-value"})
    sys.exit(0)
if mode == "early-exit":
    sys.exit(0)
emit(id=2, result={"type":"chatgpt", "authUrl":url, "loginId":"fixture-id"})
if mode in {"cancel", "retry", "timeout", "invalid-url"}:
    assert received() == {"method":"account/login/cancel", "params":{"loginId":"fixture-id"}, "id":3}
    sys.exit(0)
emit(method="account/login/completed", params={"loginId":"another-id","success":True})
emit(method="account/login/completed", params={"loginId":"fixture-id","success":mode=="success",
                                              "error":"synthetic-sensitive-error-value"})
if mode != "success":
    received()
'''


class ManualLoginTests(unittest.TestCase):
    def run_peer(self, mode, url=URL, **options):
        with tempfile.TemporaryDirectory() as temp:
            receipt = Path(temp) / "messages"
            output = []
            def key():
                if url in output:
                    return {"cancel": "q", "retry": "r"}.get(mode, "")
                return ""
            try:
                login.login_attempt([sys.executable, "-I", "-c", FAKE, url, mode, str(receipt)],
                                    output.append, key, **options)
            finally:
                self.output = output
                self.messages = [json.loads(line) for line in receipt.read_text().splitlines()]

    def test_prints_verbatim_url_and_only_accepts_matching_success(self):
        self.run_peer("success")
        self.assertEqual(self.output.count(URL), 1)
        self.assertEqual([m["method"] for m in self.messages],
                         ["initialize", "initialized", "account/login/start"])

    def test_decline_and_startup_errors_do_not_leak_data(self):
        for mode in ("declined", "failed-start", "early-exit"):
            with self.subTest(mode=mode), self.assertRaises(login.LoginError) as failure:
                self.run_peer(mode)
            self.assertNotIn("synthetic-sensitive", str(failure.exception) + str(self.output))
            if mode == "declined":
                self.assertEqual(self.messages[-1]["method"], "account/login/cancel")

    def test_timeout_cancel_and_retry_release_the_outstanding_attempt(self):
        for mode, error in (("cancel", KeyboardInterrupt), ("retry", login.RetryLogin), ("timeout", login.LoginError)):
            with self.subTest(mode=mode), self.assertRaises(error):
                self.run_peer(mode, login_timeout=0.2)
            self.assertEqual(self.messages[-1]["method"], "account/login/cancel")
            self.assertEqual(self.messages[-1]["params"], {"loginId": "fixture-id"})

    def test_rejects_unexpected_issuer_and_callback(self):
        candidates = [URL.replace("auth.openai.com", "example.test"), URL.replace("127.0.0.1", "example.test"),
                      URL.replace("/oauth/authorize", "/oauth/other"), URL.replace("1455", "0")]
        for url in candidates:
            with self.subTest(url=url), self.assertRaises(login.LoginError):
                self.run_peer("invalid-url", url)
            self.assertNotIn(url, self.output)
            self.assertEqual(self.messages[-1]["method"], "account/login/cancel")

    def test_retry_restarts_only_the_official_stdio_flow(self):
        with patch.object(login.sys.stdout, "isatty", return_value=True), \
                patch("builtins.print"), patch.object(login, "login_attempt", side_effect=[login.RetryLogin, None]) as run:
            self.assertEqual(login.main("pinned-codex"), 0)
        self.assertEqual(run.call_count, 2)
        for call in run.call_args_list:
            self.assertEqual(call.args[0], ["pinned-codex", "app-server", "--listen", "stdio://"])


if __name__ == "__main__":
    unittest.main()
