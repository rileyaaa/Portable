"""Fresh hosted Windows runner only. Never forward a provider's output or credentials."""
import os
import re
import runpy
import socket
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from urllib.parse import parse_qs, urlsplit


def codex(root, ready, release):
    helper = runpy.run_path(str(root / "tool/codex-manual-login.py"))
    received = False

    def display(line):
        nonlocal received
        if line.startswith("https://"):
            callback = urlsplit(parse_qs(urlsplit(line).query)["redirect_uri"][0])
            with socket.create_connection(("127.0.0.1", callback.port), timeout=3):
                received = True
                ready.set()

    try:
        helper["login_attempt"]([str(root / "codex.exe"), "app-server", "--listen", "stdio://"],
                                display, key=lambda: "q" if received and release.is_set() else "")
    except KeyboardInterrupt:
        if received:
            return
    raise RuntimeError("No cancellable authorization")


def google(root, ready, release, env):
    child = subprocess.Popen([str(root / "bin/agy.exe"), "login", "--no-browser"],
                             env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    observed = threading.Event()

    def consume():
        buf = b""
        while chunk := child.stdout.read1(8192):
            buf = (buf + chunk)[-65536:]
            if re.search(rb"https://accounts\.google\.com/\S+", buf):
                observed.set()

    thread = threading.Thread(target=consume, daemon=True)
    thread.start()
    try:
        until = time.monotonic() + 45
        while child.poll() is None and time.monotonic() < until:
            if observed.wait(.2):
                ready.set()
                while not release.wait(.1):
                    if child.poll() is not None or time.monotonic() > until + 60:
                        raise RuntimeError("Google left before cancellation")
                break
        if not observed.is_set():
            raise RuntimeError("No Google link observed")
    finally:
        if child.poll() is None:
            child.kill()
        child.wait(timeout=5)
        thread.join(timeout=3)
        child.stdin.close()
        child.stdout.close()


def main():
    if os.environ.get("GITHUB_ACTIONS") != "true" or os.name != "nt":
        raise RuntimeError("Requires a disposable runner")
    root = Path(os.environ["AI_ROOT"])
    minimal = {k: os.environ[k] for k in ("SystemRoot", "WINDIR", "ComSpec", "SystemDrive", "OS",
                                          "USERNAME", "PROCESSOR_ARCHITECTURE")}
    minimal["PATH"] = str(Path(minimal["SystemRoot"]) / "System32")
    from concurrent.futures import ThreadPoolExecutor
    for first in ("codex", "google"):
        with tempfile.TemporaryDirectory(dir=root / "tmp") as work:
            def isolated(name):
                path = Path(work) / name
                path.mkdir()
                env = minimal.copy()
                for k in ("HOME", "USERPROFILE", "TEMP", "TMP", "APPDATA", "LOCALAPPDATA"):
                    env[k] = str(path)
                return env
            os.environ.clear()
            os.environ.update(isolated("codex"))
            os.environ["CODEX_HOME"] = os.environ["HOME"]
            env = isolated("google")
            env.update(AGY_CLI_DISABLE_AUTO_UPDATE="true", AGY_CLI_FORCE_FILE_TOKEN_STORAGE="1",
                       GEMINI_HOME=str(Path(env["HOME"]) / ".gemini"))
            os.chdir(work)
            second = "google" if first == "codex" else "codex"
            ready = {name: threading.Event() for name in (first, second)}
            release = {name: threading.Event() for name in (first, second)}
            pool = ThreadPoolExecutor(2)
            futures = {}
            try:
                for name in (first, second):
                    print("Starting official login:", name, flush=True)
                    task = codex if name == "codex" else google
                    extra = () if name == "codex" else (env,)
                    futures[name] = pool.submit(task, root, ready[name], release[name], *extra)
                    until = time.monotonic() + 50
                    while not ready[name].wait(.2):
                        if futures[name].done() or time.monotonic() > until:
                            raise RuntimeError("No authorization URL")
                    print("PASS official URL observed:", name, flush=True)
                if any(f.done() for f in futures.values()):
                    raise RuntimeError("No overlap")
                release[first].set()
                futures[first].result(timeout=10)
                if futures[second].done():
                    raise RuntimeError("Other core stopped")
                release[second].set()
                futures[second].result(timeout=10)
                if (Path(os.environ["CODEX_HOME"]) / "auth.json").exists():
                    raise RuntimeError("Unexpected credential")
                print("PASS simultaneous login waits and independent cancellation, first:", first)
            except BaseException:
                print("FAIL authorization probe, first:", first, flush=True)
                return 1
            finally:
                for event in release.values():
                    event.set()
                pool.shutdown()
                os.chdir(root)
    return 0


if __name__ == "__main__":
    sys.exit(main())
