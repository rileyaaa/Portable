"""Windows release smoke. Use --root on a fresh, disposable extracted ZIP with bin/agy.exe prepared."""
import argparse
import contextlib
import ctypes
from ctypes import wintypes
import hashlib
import http.server
import json
import tomllib
import os
from pathlib import Path
import subprocess
import tempfile
import shutil
import zipfile
import threading
import time


MENU = b"Google Antigravity CLI"
REPLY = "local-parallel-response-ok"
MODEL = "gpt-6-sol"
BROWSER_TASK = """
const fs = require('node:fs');
const path = require('node:path');
module.exports = async ({page, workspace}) => {
  await page.setContent('<title>portable-browser-ok</title>');
  fs.writeFileSync(path.join(workspace, 'ready'), await page.title());
  const end = Date.now() + 90000;
  while (!fs.existsSync(path.join(workspace, 'release'))) {
    if (Date.now() > end) throw new Error('Browser release timed out');
    await new Promise(resolve => setTimeout(resolve, 100));
  }
  return await page.title();
};
"""


def require(condition, message):
    if not condition:
        raise AssertionError(message)


class Child:
    """Continuous pipe draining plus time limits; kill only this owned process tree on failure."""
    def __init__(self, command, root, env):
        self.proc = subprocess.Popen(command, cwd=root, env=env, stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.output = bytearray()
        self.thread = threading.Thread(target=self.drain, daemon=True)
        self.thread.start()

    def drain(self):
        while chunk := self.proc.stdout.read1(16384):
            self.output.extend(chunk)
            if len(self.output) > 256 * 1024:
                del self.output[:-128 * 1024]

    def send(self, data):
        self.proc.stdin.write(data)
        self.proc.stdin.flush()

    def until(self, predicate, description, timeout=90):
        deadline = time.monotonic() + timeout
        while not predicate():
            if self.proc.poll() is not None or time.monotonic() >= deadline:
                raise AssertionError(f"Failed waiting for {description}. Exit {self.proc.poll()}. "
                                     + self.output[-1500:].decode("utf-8", "replace"))
            time.sleep(0.12)

    def finish(self, expected=0, timeout=90):
        rc = self.proc.wait(timeout=timeout)
        self.thread.join(timeout=10)
        require(not self.thread.is_alive(), "Child stdout stayed open after completion")
        require(rc == expected, f"Expected exit {expected}, got {rc}. "
                + self.output[-1500:].decode("utf-8", "replace"))
        return bytes(self.output)

    def close(self):
        if self.proc.poll() is None:
            subprocess.run([str(Path(os.environ["SystemRoot"]) / "System32/taskkill.exe"),
                            "/PID", str(self.proc.pid), "/T", "/F"], stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, timeout=20, check=False)
            self.proc.wait(timeout=20)
        self.proc.stdin.close()
        self.thread.join(timeout=5)
        self.proc.stdout.close()


@contextlib.contextmanager
def model_server():
    received, release = threading.Event(), threading.Event()

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            data = json.dumps({"data": [{"id": MODEL, "object": "model"}]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_POST(self):
            if self.path != "/v1/responses":
                self.send_error(404)
                return
            size = int(self.headers.get("Content-Length", 0))
            if not 0 < size <= 16 * 1024 * 1024:
                self.send_error(400)
                return
            self.rfile.read(size)
            item = {"id": "msg_parallel", "type": "message", "role": "assistant", "status": "completed",
                    "content": [{"type": "output_text", "text": REPLY, "annotations": []}]}
            response = {"id": "resp_parallel", "object": "response", "model": MODEL, "status": "completed",
                        "output": [item], "usage": {"input_tokens": 1, "output_tokens": 1, "total_tokens": 2}}
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()

            def emit(event):
                self.wfile.write(f"event: {event['type']}\ndata: {json.dumps(event)}\n\n".encode())
                self.wfile.flush()

            emit({"type": "response.created", "response": dict(response, status="in_progress", output=[])})
            received.set()
            deadline = time.monotonic() + 300
            while not release.wait(3):
                if time.monotonic() >= deadline:
                    return
                self.wfile.write(b": holding local response\n\n")
                self.wfile.flush()
            emit({"type": "response.output_item.done", "output_index": 0, "item": item})
            emit({"type": "response.completed", "response": response})

    with http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield server.server_port, received, release
        finally:
            release.set()
            server.shutdown()
            thread.join(timeout=10)


def exclusive_lock_held(path):
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    create = kernel.CreateFileW
    create.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                       wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE)
    create.restype = wintypes.HANDLE
    handle = create(str(path), 0x80000000, 0, None, 3, 0x80, None)  # read, no sharing, OPEN_EXISTING
    if handle == ctypes.c_void_p(-1).value:
        error = ctypes.get_last_error()
        if error in (32, 33):
            return True
        if error == 2:
            return False
        raise ctypes.WinError(error)
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle(handle)
    return False


def local_env(path, port):
    settings = {"CODEX_AUTH_MODE": "api", "CODEX_PROXY_ENABLED": "false", "CODEX_DISABLE_WEBSOCKET": "true",
                "CODEX_MODEL": MODEL, "CODEX_PROVIDER_MODE": "custom_provider",
                "CODEX_BASE_URL": f"http://127.0.0.1:{port}/v1", "OPENAI_API_KEY": "synthetic-fixture-only"}
    with path.open("x", encoding="utf-8") as stream:
        for key, value in settings.items():
            stream.write(f'$env:{key} = "{value}"\n')


def check_scenario(root, env, browser_work, start_first, close_first, check_browser):
    windows = Path(env["SystemRoot"]) / "System32"
    cmd = str(windows / "cmd.exe")
    ai = [cmd, "/d", "/v:off", "/c", "启动AI.bat"]
    cleanup = [cmd, "/d", "/v:off", "/c", "清理缓存.bat", "-WhatIf"]
    locks = {name: root / file for name, file in (("codex", ".codex-portable.instance.lock"),
                                                  ("google", ".antigravity.instance.lock"))}
    google_args = ai + ["--antigravity"]
    codex_args = ai + ["--codex", "--portable-auth=api", "exec", "--skip-git-repo-check",
                       "--json", "Return the synthetic text."]
    with model_server() as (port, received, release), contextlib.ExitStack() as stack:
        settings = root / "env.local.ps1"
        local_env(settings, port)
        stack.callback(settings.unlink)
        stack.callback(release.set)

        def launch(args):
            child = Child(args, root, env)
            stack.callback(child.close)
            # Codex exec reads extra prompt bytes up to EOF even when the
            # prompt was supplied as argv. Only the menu needs live input.
            if args != google_args:
                child.proc.stdin.close()
            return child

        def preview(code):
            output = launch(cleanup).finish(code)
            if code == 0:
                require(b"CLEANUP_PREVIEW" in output, "Idle cleanup never reached its preview")

        clients = {}
        for name in (start_first, "google" if start_first == "codex" else "codex"):
            child = launch(google_args if name == "google" else codex_args)
            clients[name] = child
            if name == "google":
                child.until(lambda: MENU in child.output, "Google menu")
            else:
                child.until(received.is_set, "real Codex request to loopback Responses")
                config = (root / "home/config.toml").read_text(encoding="utf-8-sig")
                cfg = tomllib.loads(config)
                provider = cfg["model_providers"][cfg["model_provider"]]
                for key, expected in {
                    "model": MODEL, "check_for_update_on_startup": False,
                    "sandbox_mode": "workspace-write", "approval_policy": "on-request",
                    "cli_auth_credentials_store": "file", "mcp_oauth_credentials_store": "file",
                }.items():
                    require(cfg.get(key) == expected, "Generated setting mismatch " + key)
                require(cfg["sandbox_workspace_write"]["network_access"] is False, "Sandbox network drift")
                require(provider["base_url"].rstrip("/") == f"http://127.0.0.1:{port}/v1" and
                        provider["wire_api"] == "responses" and provider["supports_websockets"] is False,
                        "Provider settings did not reach generated TOML")
                for flag in ("apps", "plugins", "plugin_sharing", "in_app_voice", "in_app_dictation"):
                    require(cfg["features"][flag] is False, "Unexpected feature " + flag)
            require(exclusive_lock_held(locks[name]), f"{name} did not hold its own lock")
        require(all(exclusive_lock_held(p) for p in locks.values()), "Client locks are not held simultaneously")
        preview(2)

        if check_browser:
            task = browser_work / "hold.cjs"
            task.write_text(BROWSER_TASK, encoding="ascii")
            args = [str(windows / "WindowsPowerShell/v1.0/powershell.exe"), "-NoProfile", "-NonInteractive",
                    "-ExecutionPolicy", "Bypass", "-File", str(root / "tool/automation/start-browser.ps1"),
                    "-TaskAuthorized", "-Workspace", str(browser_work), "-TaskScript", str(task),
                    "-TaskTimeoutSec", "150"]
            owner = launch(args)
            owner.until(lambda: (browser_work / "ready").is_file(), "shared Chromium task", timeout=120)
            require((browser_work / "ready").read_text() == "portable-browser-ok", "Chromium page did not run")
            require(exclusive_lock_held(root / ".codex-browser.instance.lock"), "Browser lock was not held")
            contender = launch(args)
            refused = contender.finish(1, timeout=35)
            require(b"Browser state is in use" in refused, "Second browser failed outside the shared lock")
            (browser_work / "release").touch()
            require(b"portable-browser-ok" in owner.finish(), "Original browser did not finish")
            require(not exclusive_lock_held(root / ".codex-browser.instance.lock"), "Browser lock leaked")

        for name in (close_first, "google" if close_first == "codex" else "codex"):
            child = clients[name]
            if name == "google":
                # Exercise the running menu and its real package tool/hash verification.
                before = child.output.count(MENU)
                child.send(b"i\r\n")
                child.until(lambda: child.output.count(MENU) > before, "Google offline tools check")
                require(b"bin/agy.exe" in child.output, "Google did not verify the prepared official core")
                child.send(b"q\r\n")
                child.finish()
            else:
                release.set()
                require(REPLY.encode() in child.finish(), "Real Codex did not consume the released response")
            require(not exclusive_lock_held(locks[name]), f"Closed {name} leaked its lock")
            if name == close_first:
                other = "google" if name == "codex" else "codex"
                require(clients[other].proc.poll() is None and exclusive_lock_held(locks[other]),
                        f"Closing {name} affected the surviving {other}")
                preview(2)
        preview(0)
        print(f"PASS start={start_first} first_close={close_first} browser_contention={check_browser}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    root = parser.parse_args().root.absolute()
    require(os.name == "nt", "Native Windows x64 required")
    require(not (root / ".git").exists() and not (root / "env.local.ps1").exists(),
            "--root must be a fresh disposable extraction (no checkout or personal configuration)")
    if os.environ.get("GITHUB_ACTIONS") == "true":
        # Exercise only untouched archive members, including the Google executable.
        base = Path(os.environ["RUNNER_TEMP"])
        archive = base / "readback/AI-Portable-r1-windows-x64.zip"
        dest = base / "双开 验收"
        dest.mkdir()
        with zipfile.ZipFile(archive) as package:
            package.extractall(dest)
        pristine = dest / "AI-Portable"
        root = pristine
    for path in ("home/auth.json", "home/auth-browser.json", "home/auth-account-json.json",
                 "antigravity/home/.gemini", "antigravity/home/menu.json"):
        require(not (root / path).exists(), "The smoke test needs unused AI profiles")
    pin = json.loads((root / "tool/antigravity-core.json").read_bytes())
    with (root / "bin/agy.exe").open("rb") as exe:
        require(hashlib.file_digest(exe, "sha512").hexdigest() == pin["sha512"], "Prepare official bin/agy.exe first")
    keep = ("SystemRoot", "SystemDrive", "WINDIR", "ComSpec", "PATHEXT", "OS", "PROCESSOR_ARCHITECTURE",
            "USERNAME", "COMPUTERNAME", "NUMBER_OF_PROCESSORS")
    env = {key: os.environ[key] for key in keep if key in os.environ}
    env["PATH"] = str(Path(env["SystemRoot"]) / "System32")
    (root / "work").mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="parallel-smoke-", dir=root / "work") as tmp:
        work = Path(tmp)
        for key in ("TEMP", "TMP", "TMPDIR", "HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA"):
            env[key] = str(work)
        env["PSModulePath"] = str(Path(env["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/Modules")
        env["PSModuleAnalysisCachePath"] = str(work / "module-analysis")
        for start in ("codex", "google"):
            for close in ("codex", "google"):
                check_scenario(root, env, work, start, close, start == close == "codex")


if __name__ == "__main__":
    main()
