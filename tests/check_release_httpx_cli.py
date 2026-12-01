"""Release-only test of the actual relocated HTTPX console-script shim.

Loopback only; copied into the audited ZIP extraction, never shipped.
CLI probe adapted from the proven candidate test at 1fb25369.
"""
import http.server
import importlib.metadata
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile
import threading


def ordinary_directory(path):
    info = path.lstat()
    assert stat.S_ISDIR(info.st_mode)
    assert not getattr(info, "st_file_attributes", 0) & 0x400


def run_cli(root, control):
    bin_dir = root / "tool/bin"
    work = control / "work"
    work.mkdir()
    runtime = control / "tmp"
    runtime.mkdir()
    modules = control / "cache/powershell/modules"
    modules.mkdir(parents=True)
    win = Path(os.environ["SystemRoot"])
    cmd = win / "System32/cmd.exe"
    env = {k: os.environ[k] for k in ("SystemRoot","WINDIR","SystemDrive","ComSpec","PATHEXT",
           "OS","PROCESSOR_ARCHITECTURE","USERNAME","COMPUTERNAME") if k in os.environ}
    env.update({k: str(runtime) for k in ("HOME","USERPROFILE","APPDATA","LOCALAPPDATA",
               "TEMP","TMP","TMPDIR","PROGRAMDATA","ALLUSERSPROFILE","XDG_CACHE_HOME",
               "XDG_CONFIG_HOME","XDG_DATA_HOME","XDG_STATE_HOME")})
    env.update(PATH=str(win / "System32"), PSModulePath=str(modules),
               PSModuleAnalysisCachePath=str(runtime / "module-cache"), PIP_CONFIG_FILE="nul",
               PYTHONDONTWRITEBYTECODE="1", CODEX_INSTALL_DIR=str(root), NO_PROXY="127.0.0.1")
    script = bin_dir / "httpx.cmd"
    assert not any(c in str(script) for c in '"%!\r\n&|<>^')

    def call(*args):
        assert all(re.fullmatch(r"[A-Za-z0-9_./:-]+", a) for a in args)
        command = f'"{cmd}" /d /s /c ""{script}"' + "".join(" " + a for a in args) + '"'
        return subprocess.run(command, executable=str(cmd), cwd=work, env=env,
                              stdin=subprocess.DEVNULL, capture_output=True, timeout=35, check=False)

    result = call("--help")
    assert result.returncode == 0 and b"--download" in result.stdout
    hits = []
    marker = b"portable-httpx-control-verified\n"

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            hits.append(self.path)
            self.send_response(200 if self.path == "/owned" else 404)
            self.send_header("Content-Length", str(len(marker)))
            self.end_headers()
            self.wfile.write(marker)

        def log_message(self, *args):
            pass

    with http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            url = f"http://127.0.0.1:{server.server_port}"
            result = call(url + "/owned", "--download", "owned.txt")
            assert result.returncode == 0 and (work / "owned.txt").read_bytes() == marker
            bad = call(url + "/missing")
            assert bad.returncode == 1 and hits == ["/owned", "/missing"]
        finally:
            server.shutdown()
            thread.join(10)
            assert not thread.is_alive()
    print("HTTPX_RELEASE_CLI=PASS help=1 get=1 download=1 negative404=1", flush=True)



if __name__ == "__main__":
    root = Path(__file__).absolute().parents[1]
    assert os.name == "nt" and sys.flags.isolated and sys.flags.dont_write_bytecode
    assert Path(sys.executable).resolve() == (root / "tool/python/python.exe").resolve()
    distribution = importlib.metadata.distribution("httpx")
    assert distribution.version == "0.29.0"
    assert Path(distribution.locate_file("")).resolve() == (root / "tool/python/Lib/site-packages").resolve()
    entries = [entry for entry in importlib.metadata.entry_points(group="console_scripts") if entry.name == "httpx"]
    assert len(entries) == 1 and entries[0].value == "httpx:main"
    scratch = root / "tmp"
    scratch.mkdir(exist_ok=True)
    for part in (*reversed(scratch.parents), scratch):
        ordinary_directory(part)
    with tempfile.TemporaryDirectory(prefix="httpx-release-", dir=scratch) as owned:
        run_cli(root, Path(owned))
