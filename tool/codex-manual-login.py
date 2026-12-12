"""Manual console client for the pinned Codex app-server login protocol."""
import json
import os
import queue
import subprocess
import sys
import threading
import time
from urllib.parse import parse_qs, urlsplit


class LoginError(Exception):
    """A diagnostic safe to print without protocol contents."""


class RetryLogin(Exception):
    pass


def authorization_url(value):
    if not isinstance(value, str) or not value.isascii() or any(ord(c) <= 32 or ord(c) == 127 for c in value):
        raise LoginError("官方客户端返回的授权网址无效。")
    try:
        endpoint = urlsplit(value)
        redirects = parse_qs(endpoint.query).get("redirect_uri", [])
        callback = urlsplit(redirects[0]) if len(redirects) == 1 else None
        valid = (
            endpoint.scheme == "https" and endpoint.netloc == "auth.openai.com"
            and endpoint.path == "/oauth/authorize" and not endpoint.fragment
            and callback is not None and callback.scheme == "http"
            and callback.hostname in {"127.0.0.1", "localhost", "::1"} and callback.port
            and callback.username is None and callback.password is None
            and callback.path == "/auth/callback" and not (callback.query or callback.fragment)
        )
    except ValueError:
        valid = False
    if not valid:
        raise LoginError("官方客户端未返回带本机回调的 OpenAI 授权网址。")
    return value


def read_messages(stream, inbox, stopped):
    def deliver(message):
        while not stopped.is_set():
            try:
                inbox.put(message, timeout=0.1)
                return
            except queue.Full:
                pass

    try:
        while True:
            line = stream.readline(256 * 1024 + 1)
            if not line or len(line) > 256 * 1024:
                break
            message = json.loads(line)
            if not isinstance(message, dict):
                break
            deliver(message)
    except (OSError, ValueError, RecursionError):
        pass
    finally:
        deliver(None)


def send(stream, method, params=None, request_id=None):
    message = {"method": method}
    if params is not None:
        message["params"] = params
    if request_id is not None:
        message["id"] = request_id
    stream.write(json.dumps(message).encode("ascii") + b"\n")
    stream.flush()


def console_key():
    if os.name == "nt" and sys.stdin.isatty():
        import msvcrt
        if msvcrt.kbhit():
            return msvcrt.getwch().lower()
    return ""


def login_attempt(command, display, key=console_key, startup_timeout=45, login_timeout=600):
    # The helper and its descendants inherit the launcher's kill-on-close job.
    # The official process owns the callback, PKCE, token exchange and auth.json.
    child = subprocess.Popen(
        command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    inbox = queue.Queue(maxsize=32)
    stopped = threading.Event()
    reader = threading.Thread(target=read_messages, args=(child.stdout, inbox, stopped), daemon=True)
    reader.start()
    login_id = None
    success = False
    try:
        send(child.stdin, "initialize", {"clientInfo": {"name": "codex_portable", "version": "1"}}, 1)
        expected_id = 1
        deadline = time.monotonic() + startup_timeout
        while True:
            pressed = key()
            if pressed in {"q", "\x1b"}:
                raise KeyboardInterrupt
            if pressed == "r":
                raise RetryLogin
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                if login_id:
                    raise LoginError("等待本机授权回调超时，请重新登录并在同一台电脑打开新链接。")
                raise LoginError("官方登录服务启动超时，请检查本机回调端口和网络后重试。")
            try:
                message = inbox.get(timeout=min(0.1, remaining))
            except queue.Empty:
                continue
            if message is None:
                raise LoginError("官方登录服务提前退出或返回了无法读取的响应。")
            if expected_id is not None and message.get("id") == expected_id:
                result = message.get("result")
                if not isinstance(result, dict) or "error" in message:
                    raise LoginError("官方登录服务未能启动，请检查本机回调端口和网络后重试。")
                if expected_id == 1:
                    send(child.stdin, "initialized", {})
                    send(child.stdin, "account/login/start", {"type": "chatgpt"}, 2)
                    expected_id = 2
                    continue
                login_id = result.get("loginId")
                if result.get("type") != "chatgpt" or not isinstance(login_id, str) or not login_id:
                    raise LoginError("官方客户端未返回本次登录标识。")
                url = authorization_url(result.get("authUrl"))
                display("请复制下方完整网址，在这台电脑上自行选择浏览器打开。请保持此窗口开启。")
                display(url)
                display("等待官方本机回调，最长 10 分钟。按 Q 取消，按 R 获取新链接。")
                expected_id = None
                deadline = time.monotonic() + login_timeout
            elif login_id and message.get("method") == "account/login/completed":
                params = message.get("params")
                if isinstance(params, dict) and params.get("loginId") == login_id:
                    success = params.get("success") is True
                    if not success:
                        raise LoginError("官方授权未完成或已被取消，可重新登录获取新链接。")
                    return
    finally:
        if not success and isinstance(login_id, str) and login_id:
            try:
                send(child.stdin, "account/login/cancel", {"loginId": login_id}, 3)
            except OSError:
                pass
        try:
            child.stdin.close()
        except OSError:
            pass
        try:
            child.wait(timeout=2)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait(timeout=2)
        stopped.set()
        reader.join(timeout=1)
        child.stdout.close()


def main(executable):
    # Display the one-time URL only on the user's console, never a redirected log.
    console = sys.stdout
    if not console.isatty():
        if os.name != "nt":
            raise LoginError("请在交互终端运行手动登录。")
        try:
            console = open("CONOUT$", "w", encoding="utf-8")
        except OSError:
            raise LoginError("请在交互终端运行手动登录。") from None

    def display(message):
        print(message, file=console, flush=True)

    while True:
        try:
            login_attempt([executable, "app-server", "--listen", "stdio://"], display)
            return 0
        except RetryLogin:
            display("已结束上次登录，正在申请新链接。")
        except KeyboardInterrupt:
            display("已取消官方账号登录。")
            return 130
        except (OSError, subprocess.SubprocessError):
            raise LoginError("无法与包内官方登录服务通信，请重新启动登录。") from None


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1]))
    except LoginError as error:
        print(str(error), file=sys.stderr)
        sys.exit(1)
