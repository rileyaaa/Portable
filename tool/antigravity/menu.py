"""Portable menu for the pinned Google Antigravity CLI. Credentials belong to agy."""
import contextlib
import ctypes
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from dataclasses import asdict, dataclass, replace
from pathlib import Path, PureWindowsPath
from urllib.parse import urlsplit


BACK = 80
LOGIN_SECONDS = 600
STATUS_SECONDS = 20
MODES = ("", "plan", "accept-edits", "auto")
EFFORTS = ("", "none", "low", "medium", "high", "xhigh", "max")
# As in Gp's fixed CLI argument parser, prompt/option values are opaque.
VALUE_FLAGS = set("""
    --agent --add-dir --conversation --resume -r --effort --input-format -i
    --prompt-interactive --json-schema --log-file --mode --model --output-format
    -p --print --prompt --print-timeout --project --settings
""".split())
HELP_FLAGS = {"-h", "--help", "--version", "-v"}


class PortableError(Exception):
    pass


def say(message):
    print(message, file=sys.stderr, flush=True)


def ordinary(path):
    for item in [*reversed(path.parents), path]:
        try:
            info = item.lstat()
        except FileNotFoundError:
            return
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise PortableError("便携路径含有符号链接或目录联接。")


@dataclass(frozen=True)
class Preferences:
    model: str = ""
    effort: str = ""
    mode: str = ""
    proxy: str = ""
    workspace: str = "."

    def validate(self):
        if not all(isinstance(value, str) for value in asdict(self).values()):
            raise PortableError("个人设置字段应为字符串。")
        if len(self.model) > 250 or self.model.startswith("-") or not all(c.isprintable() for c in self.model):
            raise PortableError("模型名称无效。")
        if self.mode not in MODES or self.effort not in EFFORTS:
            raise PortableError("执行模式或思考等级无效。")
        if self.proxy:
            try:
                valid = re.fullmatch(r"(?:https?|socks5)://(?:\[[0-9a-fA-F:]+\]|[a-zA-Z0-9.-]+):[0-9]+",
                                     self.proxy) and urlsplit(self.proxy).port
            except ValueError:
                valid = False
            if not valid:
                raise PortableError("代理应为 http、https 或 socks5 的 主机:端口。")
        return self

    @classmethod
    def read(cls, path):
        ordinary(path)
        try:
            with path.open(encoding="utf-8-sig") as stream:
                return cls(**json.load(stream)).validate()
        except FileNotFoundError:
            return cls()
        except (TypeError, UnicodeError, ValueError) as exc:
            raise PortableError("无法读取 antigravity/home/menu.json，请检查个人设置。") from exc

    def save(self, path):
        self.validate()
        ordinary(path)
        handle, name = tempfile.mkstemp(dir=path.parent, prefix=".menu-", suffix=".tmp")
        try:
            with os.fdopen(handle, "w", encoding="utf-8") as stream:
                json.dump(asdict(self), stream, ensure_ascii=False, indent=2)
                stream.write("\n")
            os.replace(name, path)
        finally:
            Path(name).unlink(missing_ok=True)


def flags_and_command(args):
    flags = set()
    index = 0
    while index < len(args):
        arg = args[index]
        if arg == "--":
            break
        if not arg.startswith("-"):
            return flags, index
        name, separator, _ = arg.partition("=")
        flags.add(name)
        if not separator and name in VALUE_FLAGS:
            index += 1
        index += 1
    return flags, None


def session_args(args, prefs):
    flags, command = flags_and_command(args)
    if command is not None or flags & HELP_FLAGS:
        return list(args)
    prefix = [] if "--sandbox" in flags else ["--sandbox"]
    for name in ("model", "effort", "mode"):
        option = "--" + name
        value = getattr(prefs, name)
        if value and option not in flags:
            prefix.extend([option, value])
    return prefix + list(args)


def interactive_console():
    return all(stream.isatty() for stream in (sys.stdin, sys.stdout, sys.stderr))


@contextlib.contextmanager
def hidden_input():
    # Let agy read the code directly from the native console. Keep input
    # private and restore its previous mode even when agy is terminated.
    import msvcrt
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    handle = wintypes.HANDLE(msvcrt.get_osfhandle(sys.stdin.fileno()))
    mode = wintypes.DWORD()
    if not kernel.GetConsoleMode(handle, ctypes.byref(mode)) or not kernel.SetConsoleMode(handle, mode.value & ~4):
        raise PortableError("无法关闭输入回显，请使用 Windows 交互终端登录。")
    try:
        yield
    finally:
        if not kernel.SetConsoleMode(handle, mode.value):
            raise PortableError("无法恢复输入模式，请重新打开启动器。")


def project(base, relative, *, create=False):
    path = PureWindowsPath(relative)
    if not relative or path.anchor or any(
        part == ".." or part.endswith((" ", ".")) or re.search(r'[<>:"|?*\x00-\x1f]', part)
        or re.fullmatch(r"(?:con|prn|aux|nul|com[1-9¹²³]|lpt[1-9¹²³])(?:\..*)?", part, re.I)
        for part in path.parts
    ):
        raise PortableError("请填写 work 下的相对项目目录。")
    target = base.joinpath(*path.parts)
    ordinary(target)
    if create:
        target.mkdir(parents=True, exist_ok=True)
        ordinary(target)
    if not target.is_dir():
        raise PortableError("项目目录不存在。")
    return target


class Session:
    def __init__(self, root, home, work):
        self.root = root
        self.home = home
        self.base = work
        self.work = work
        self.config = home / "menu.json"
        self.prefs = Preferences.read(self.config)
        try:
            self.work = project(self.base, self.prefs.workspace)
            self.unavailable = False
        except PortableError:
            self.unavailable = True
        self.exe = root / "bin" / "agy.exe"
        self.verified = False

    def environment(self):
        # The entry point supplies an isolated environment. Ensure that a proxy
        # or an alternate provider from the parent cannot change this profile.
        drop = {"antigravity_portable_proxy_enabled", "http_proxy", "https_proxy", "all_proxy", "no_proxy", "google_application_credentials",
                "google_genai_use_vertexai", "google_cloud_project", "google_cloud_location",
                "cloudsdk_auth_access_token", "google_api_key", "openai_api_key", "anthropic_api_key",
                "google_gemini_base_url", "gemini_api_key", "ps_executionpolicypreference"}
        env = {key: value for key, value in os.environ.items() if key.lower() not in drop}
        env.update(ANTIGRAVITY_PORTABLE_WORK=str(self.work), HOME=str(self.home), USERPROFILE=str(self.home), GEMINI_HOME=str(self.home / ".gemini"),
                   AGY_CLI_FORCE_FILE_TOKEN_STORAGE="1",
                   AGY_CLI_DISABLE_AUTO_UPDATE="true")
        if self.prefs.proxy:
            env.update(ANTIGRAVITY_PORTABLE_PROXY_ENABLED="1", HTTP_PROXY=self.prefs.proxy, HTTPS_PROXY=self.prefs.proxy, ALL_PROXY=self.prefs.proxy,
                       NO_PROXY="localhost,127.0.0.1,::1")
        return env

    def prepare(self, *, offline=False):
        if self.verified and not offline:
            return
        script = self.root / "tool" / "install-antigravity.ps1"
        ordinary(script)
        shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
        command = [str(shell), "-NoLogo", "-NoProfile", "-NonInteractive", "-ExecutionPolicy",
                   "Bypass", "-File", str(script)]
        command.append("-Offline")
        result = subprocess.run(command, env=self.environment(), cwd=self.root,
                                stdin=subprocess.DEVNULL, stdout=sys.stderr)
        if result.returncode:
            raise PortableError("内置 Google CLI 缺失或校验失败，请重新解压完整便携包。")
        ordinary(self.exe)
        if not self.exe.is_file():
            raise PortableError("缺少已校验的 bin/agy.exe。")
        self.verified = True

    def native(self, args, *, quiet=False, timeout=None):
        if self.unavailable:
            raise PortableError("保存的项目不可用，请在菜单按 W 重新选择。")
        ordinary(self.work)
        self.prepare()
        kwargs = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL,
                  "stderr": subprocess.DEVNULL} if quiet else {}
        return subprocess.run([str(self.exe), *args], cwd=self.work, env=self.environment(),
                              timeout=timeout, **kwargs).returncode

    def status(self):
        try:
            rc = self.native(["login", "--status"], quiet=True, timeout=STATUS_SECONDS)
        except (subprocess.TimeoutExpired, OSError):
            return 2
        return rc if rc in (0, 1) else 2

    def show_status(self):
        rc = self.status()
        say(("Google 官方账号已登录。", "尚未登录 Google 官方账号。",
             "无法确认 Google 登录状态，请检查网络或代理后重试。")[rc])
        return rc

    def login(self):
        if not interactive_console():
            say("Google 手动登录需要交互终端。打开 Antigravity 菜单，选择 Google 登录。")
            return 2
        self.prepare()
        while True:
            say("复制下方完整网址，在你选择的浏览器中打开。将授权码粘贴回此窗口后按 Enter。"
                "10 分钟后超时，按 Ctrl+C 取消。")
            try:
                with hidden_input():
                    rc = self.native(["login", "--no-browser"], timeout=LOGIN_SECONDS)
            except subprocess.TimeoutExpired:
                say("本次授权已超时。")
            except KeyboardInterrupt:
                say("\n已取消 Google 登录。")
                return 130
            else:
                if rc == 0 and self.show_status() == 0:
                    return 0
                if rc in (130, 0xC000013A, -1073741510):
                    return 130
                say("Google 未确认本次登录。")
            try:
                retry = input("[R] 重新获取授权网址 / Enter 返回 > ").strip().lower()
            except EOFError:
                retry = ""
            if retry != "r":
                return 1

    def logout(self):
        try:
            rc = self.native(["logout"], quiet=True, timeout=STATUS_SECONDS)
        except subprocess.TimeoutExpired:
            rc = 2
        if rc == 0 and self.status() == 1:
            say("已退出 Google 账号。")
            return 0
        say("无法确认已退出 Google 账号，请检查登录状态后重试。")
        return 2

    def authorized(self, interactive):
        status = self.status()
        if status == 1 and interactive:
            return self.login()
        if status:
            say("尚未登录，请在 Antigravity 菜单中登录 Google。" if status == 1 else
                "无法确认 Google 登录状态，请检查网络或代理后重试。")
        return status

    def dispatch(self, args):
        if args == ["--antigravity-check"]:
            return self.check()
        if args[0].startswith(("--antigravity-", "--gp-")):
            raise PortableError("未知 Antigravity 启动选项。")
        flags, position = flags_and_command(args)
        cmd = args[position] if position is not None else ""
        if cmd in ("install", "update"):
            raise PortableError("此便携包使用固定版本，请通过便携包更新程序。")
        if cmd in ("login", "logout"):
            if position != 0:
                raise PortableError("请直接使用 login、login --status 或 logout。")
            if args[1:] in (["--help"], ["-h"]):
                return self.native(args)
            if cmd == "logout" and len(args) == 1:
                return self.logout()
            if cmd == "login":
                if args[1:] == ["--status"]:
                    return self.show_status()
                if args[1:] in ([], ["--no-browser"]):
                    return self.login()
            raise PortableError("支持 login、login --no-browser、login --status 和 logout。")
        local = cmd in ("help", "changelog", "conversations")
        if not local and not flags & HELP_FLAGS and args[1:] not in (["--help"], ["-h"]):
            rc = self.authorized(False)
            if rc:
                return rc
        return self.native(session_args(args, self.prefs))

    def check(self):
        """Offline diagnostics never starts agy or accesses an account."""
        env = self.environment()
        if any(key.upper().startswith("CODEX_") for key in env):
            raise PortableError("Antigravity 子进程仍含 Codex 专属环境变量。")
        ordinary(self.exe)
        if not self.exe.is_file():
            raise PortableError("缺少内置 bin/agy.exe，请重新解压完整便携包。")
        private = self.root / "antigravity"
        paths = """HOME USERPROFILE GEMINI_HOME APPDATA LOCALAPPDATA PROGRAMDATA ALLUSERSPROFILE
            TEMP TMP TMPDIR XDG_CONFIG_HOME XDG_DATA_HOME XDG_STATE_HOME XDG_CACHE_HOME
            NPM_CONFIG_CACHE NPM_CONFIG_PREFIX PYTHONUSERBASE PYTHONPYCACHEPREFIX PIP_CACHE_DIR
            NODE_COMPILE_CACHE COREPACK_HOME PLAYWRIGHT_BROWSERS_PATH ANDROID_USER_HOME
            GRADLE_USER_HOME ANDROID_SDK_HOME ANTIGRAVITY_PORTABLE_HOME""".split()
        for key in paths:
            path = Path(env.get(key, ""))
            if not path.is_relative_to(private) or ".." in path.parts or not path.is_dir():
                raise PortableError(f"{key} 未指向有效的 Antigravity 专属目录。")
            ordinary(path)
        for key in ("ADB_VENDOR_KEYS", "ANDROID_ADB_LOG_PATH", "NPM_CONFIG_USERCONFIG",
                    "NPM_CONFIG_GLOBALCONFIG", "NODE_REPL_HISTORY", "GIT_CONFIG_GLOBAL"):
            path = Path(env.get(key, ""))
            if not path.is_relative_to(private) or ".." in path.parts or not path.parent.is_dir():
                raise PortableError(f"{key} 指向无效的状态文件位置。")
            ordinary(path)
        required = {
            "AGY_CLI_DISABLE_AUTO_UPDATE": "true", "AGY_CLI_FORCE_FILE_TOKEN_STORAGE": "1",
            "PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD": "1", "NPM_CONFIG_UPDATE_NOTIFIER": "false",
            "GIT_CONFIG_NOSYSTEM": "1", "PIP_CONFIG_FILE": "nul", "PYTHONUTF8": "1",
            "PYTHONNOUSERSITE": "1", "PYTHONDONTWRITEBYTECODE": "1",
            "GIT_CEILING_DIRECTORIES": str(self.root), "ANTIGRAVITY_PORTABLE_ROOT": str(self.root),
            "ANTIGRAVITY_PORTABLE_WORK": str(self.work),
        }
        for key, expected in required.items():
            if env.get(key) != expected:
                raise PortableError(f"{key} 设置异常。")
        for key, rel in (("CHROME", "b01/chrome.exe"), ("SKILLS", "home/skills"),
                         ("PLAYWRIGHT", "tool/automation/playwright/node_modules/playwright"),
                         ("ANDROID_TOOLS", "tool/android/platform-tools")):
            path = Path(env.get("ANTIGRAVITY_PORTABLE_" + key, ""))
            ordinary(path)
            if path != self.root / rel or not path.exists():
                raise PortableError(f"共享资源路径异常 {key}")
        for program, expected in (("python.exe", self.root / "tool/python/python.exe"),
                                  ("node.exe", self.root / "tool/node/node.exe")):
            ordinary(expected)
            found = shutil.which(program, path=env["PATH"])
            if not found or Path(found) != expected:
                raise PortableError(f"{program} 未解析至包内工具。")
            if subprocess.run([str(expected), "--version"], cwd=self.work, env=env,
                              stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, timeout=STATUS_SECONDS).returncode:
                raise PortableError(f"{program} 版本检查失败。")
        self.prepare(offline=True)
        print("bin/agy.exe 官方摘要已校验。")
        print("Antigravity 专属目录、工具变量、共享资源及 Python 和 Node 离线检查通过。")
        return 0

    def menu(self):
        while True:
            prefs = self.prefs
            print("\nGoogle Antigravity CLI  |  Google 官方账号")
            print(f"模型 {prefs.model or '官方默认'}    思考 {prefs.effort or '官方默认'}    "
                  f"模式 {prefs.mode or '官方默认'}    代理 {prefs.proxy or '关闭'}")
            print("[1] 开始会话    [2] 继续上次    [3] 历史会话")
            print("[4] Google 登录    [5] 登录状态    [6] 切换账号    [7] 退出账号")
            print("[8] 模型与模式    [9] 网络代理    [0] 返回客户端选择    [Q] 退出")
            print(f"[W] 工作目录 work/{prefs.workspace}    [I] 离线检查")
            if self.unavailable:
                say("原工作目录已移动或不可用，请按 W 重新选择。")
            action = input("选择 [1] > ").strip().lower()
            try:
                if action in ("", "1", "2"):
                    if self.authorized(True) == 0:
                        return self.native(session_args(["--continue"] if action == "2" else [], prefs))
                elif action == "3":
                    if self.native(["conversations", "list"]) == 0:
                        session_id = input("要继续的会话 ID（回车返回）> ").strip()
                        if session_id and self.authorized(True) == 0:
                            return self.native(session_args(["--conversation", session_id], prefs))
                elif action == "4":
                    self.login()
                elif action == "5":
                    self.show_status()
                elif action in ("6", "7"):
                    if input("退出当前 Google 账号？ [y/N] > ").strip().lower() == "y":
                        if self.logout() == 0 and action == "6":
                            self.login()
                elif action == "8":
                    model = input("模型名称（回车使用官方默认）> ").strip()
                    effort = input("思考等级 none / low / medium / high / xhigh / max（回车默认）> ").strip()
                    mode = input("执行模式 plan / accept-edits / auto（回车默认）> ").strip()
                    self.save(replace(prefs, model=model, effort=effort, mode=mode))
                elif action == "9":
                    proxy = input("代理地址，如 http://127.0.0.1:10808（回车关闭）> ").strip()
                    self.save(replace(prefs, proxy=proxy))
                elif action == "w":
                    name = input("work 下的项目目录（回车返回 work，缺少时创建）> ").strip() or "."
                    destination = project(self.base, name, create=True)
                    self.save(replace(prefs, workspace=name))
                    self.work = destination
                    self.unavailable = False
                elif action == "i":
                    self.check()
                elif action in ("0", "q"):
                    return BACK if action == "0" else 0
                else:
                    say("请输入菜单中的选项。")
            except PortableError as exc:
                say(str(exc))
            except OSError:
                say("系统调用失败，请检查便携包后重试。")

    def save(self, prefs):
        prefs.save(self.config)
        self.prefs = prefs
        say("已保存设置。")


def main(args):
    root = Path(__file__).resolve().parents[2]
    home = root / "antigravity/home"
    work = Path(os.environ.get("ANTIGRAVITY_PORTABLE_WORK", ""))
    if (os.name != "nt" or Path(os.environ.get("ANTIGRAVITY_PORTABLE_ROOT", "")) != root
            or Path(os.environ.get("HOME", "")) != home or not work.is_relative_to(root / "work")
            or ".." in work.parts):
        raise PortableError("请从便携包客户端选择入口启动 Antigravity。")
    ordinary(home)
    ordinary(work)
    session = Session(root, home, work)
    return session.dispatch(args) if args else session.menu()


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except EOFError:
        sys.exit(0)
    except KeyboardInterrupt:
        sys.exit(130)
    except PortableError as exc:
        say(str(exc))
        sys.exit(2)
    except OSError:
        say("Windows 无法启动便携组件或保存设置。")
        sys.exit(2)
