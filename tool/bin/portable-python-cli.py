#!/usr/bin/env python3
"""Run an installed console_script through the bundled portable Python.

The Windows distlib .exe launchers under Lib/site-packages/bin embed the Python
absolute path present at installation time.  The .cmd shims in tool/bin call this
helper instead, so moving the whole Codex Portable directory keeps CLI entry
points working.
"""
from __future__ import annotations

import importlib.metadata
import os
import re
import stat
import sys
from pathlib import Path, PurePath, PureWindowsPath


def _canonical_name(name: str) -> str:
    lower = name.lower()
    if re.fullmatch(r"pip\d+(?:\.\d+)?", lower):
        return "pip"
    return lower


def _find_entry_point(name: str):
    wanted = _canonical_name(name)
    eps = importlib.metadata.entry_points()
    if hasattr(eps, "select"):
        candidates = eps.select(group="console_scripts")
    else:  # pragma: no cover - compatibility with older Python only
        candidates = eps.get("console_scripts", ())
    matches = [ep for ep in candidates if ep.name.lower() == wanted]
    if len(matches) != 1:
        raise SystemExit(f"portable-python-cli: expected exactly one console_script for {wanted!r}, found {len(matches)}")
    return matches[0]


def _configure_redirected_output() -> None:
    # The embedded interpreter ignores PYTHONIOENCODING; redirected Windows
    # stdout can otherwise use a legacy ANSI code page and crash on a moved
    # package with Unicode paths. Preserve interactive console behavior and
    # binary writes through stream.buffer. No changes to the vendor packages.
    for stream in (sys.stdout, sys.stderr):
        if stream is not None and not stream.isatty() and hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")


def _configure_portable_environment(root: Path, env: dict[str, str]) -> None:
    # Never read or create directories through a linked ancestor. The root is
    # derived from the checked-in launcher, not a caller-controlled variable.
    root = Path(os.path.abspath(root))
    def inspect_directory(directory: Path, create: bool) -> None:
        for item in (*reversed(directory.parents), directory):
            try:
                info = item.lstat()
            except FileNotFoundError:
                if not create or not item.is_relative_to(root):
                    raise
                item.mkdir()
                info = item.lstat()
            if (not stat.S_ISDIR(info.st_mode) or stat.S_ISLNK(info.st_mode)
                    or getattr(info, 'st_file_attributes', 0) & 0x400):
                raise RuntimeError(f'Unsafe portable directory: {item}')
    inspect_directory(root, False)
    defaults = {
        'HOME': 'home-runtime', 'USERPROFILE': 'home-runtime',
        'APPDATA': 'appdata', 'LOCALAPPDATA': 'localappdata',
        'TEMP': 'tmp', 'TMP': 'tmp', 'TMPDIR': 'tmp',
        'PIP_CACHE_DIR': 'cache/pip',
    }
    resolved = {}
    for key, relative in defaults.items():
        # Retain valid package-local session directories. Do not probe stale
        # outside locations before replacing them with package defaults.
        inherited = next((value for name, value in env.items()
                          if name.upper() == key), '')
        candidate = root / relative
        if inherited and os.path.isabs(inherited):
            path = Path(os.path.abspath(inherited))
            if path.is_relative_to(root):
                candidate = path
        inspect_directory(candidate, True)
        resolved[key] = str(candidate)
    for name in list(env):
        if name.upper() in {*defaults, 'PIP_CONFIG_FILE'}:
            del env[name]
    env.update(resolved)
    env['PIP_CONFIG_FILE'] = os.devnull


# pip otherwise accepts every inherited PIP_* key as an option, even with
# PIP_CONFIG_FILE disabled. Trust explicit arguments only after path validation;
# keep the controlled cache/config and existing defensive ambient restrictions.
_PIP_ALLOWED_ENV = frozenset({
    "PIP_CONFIG_FILE", "PIP_CACHE_DIR", "PIP_NO_INDEX",
    "PIP_DISABLE_PIP_VERSION_CHECK", "PIP_NO_INPUT",
    "PIP_REQUIRE_HASHES", "PIP_REQUIRE_VIRTUALENV",
})
_PIP_OUTPUT_OPTIONS = (
    "cache_dir", "download_dir", "json_report_file", "log", "output_file",
    "prefix_path", "root_path", "src_dir", "target_dir", "wheel_dir",
)
_PIP_STREAM_OUTPUTS = frozenset(("json_report_file", "output_file"))
_WINDOWS_DEVICE = re.compile(r"(?:CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|COM[1-9¹²³]|LPT[1-9¹²³])", re.I)


def _check_pip_path_spelling(raw: str, path: PurePath) -> None:
    # Win32 normalization can silently drop trailing dots/spaces. Do this
    # before abspath, so neither it nor '..' can erase a suspect component.
    if isinstance(path, PureWindowsPath):
        if raw.replace("/", "\\").startswith(("\\\\?\\", "\\\\.\\", "\\??\\")):
            raise ValueError("pip output namespace not supported")
        if bool(path.drive) != bool(path.root):
            raise ValueError("drive-relative pip output not supported")
    for part in path.parts[bool(path.anchor):]:
        if (part == ".." or part.endswith((" ", ".")) or re.search(r'[<>:"|?*\x00-\x1f]', part)
                or _WINDOWS_DEVICE.fullmatch(part.split(".", 1)[0].rstrip(" "))):
            raise ValueError("unsafe pip output name")


def _check_pip_one_path(root: Path, raw: str) -> None:
    _check_pip_path_spelling(raw, Path(raw))
    path = Path(os.path.abspath(raw))
    if not path.is_relative_to(root):
        raise ValueError("pip output outside the portable package")
    prefix = Path(*path.parts[:len(root.parts)])
    if str(prefix) != str(root):
        # Windows path comparison folds case, but an NTFS directory may be
        # case-sensitive. Inspect the spelling pip will use, not a sibling.
        for item in (*reversed(prefix.parents), prefix):
            st = item.lstat()
            if not stat.S_ISDIR(st.st_mode) or getattr(st, "st_file_attributes", 0) & 0x400:
                raise ValueError("linked pip output path")
        if not prefix.samefile(root):
            raise ValueError("pip output outside the portable package")
    chain = [prefix]
    for part in path.relative_to(prefix).parts:
        chain.append(chain[-1] / part)
    for i, member in enumerate(chain):
        try:
            st = member.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(st.st_mode) or getattr(st, "st_file_attributes", 0) & 0x400:
            raise ValueError("linked pip output path")
        if stat.S_ISDIR(st.st_mode):
            continue
        if i != len(chain) - 1 or not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
            raise ValueError("unsafe pip output file")



def _check_pip_output(root: Path, candidate: str) -> None:
    # E.g. install reports use open(raw) while certain other commands expand
    # ~ explicitly. Validate both representations, never the wrong alias.
    _check_pip_one_path(root, candidate)
    expanded = os.path.expanduser(candidate)
    if expanded != candidate:
        _check_pip_one_path(root, expanded)


def _pip_arguments(root: Path, args: list[str]) -> list[str]:
    from pip._internal.cli.main_parser import create_main_parser, parse_command
    from pip._internal.commands import create_command
    from pip._internal.exceptions import PipError

    root = Path(os.path.abspath(root))
    _check_pip_output(root, str(Path.cwd()))
    for k in list(os.environ):
        name = k.upper()
        if (name.startswith("PIP_") and name not in _PIP_ALLOWED_ENV) or name == "_PIP_RUNNING_IN_SUBPROCESS":
            del os.environ[k]

    # A true --isolated call ignores even PIP_CACHE_DIR. Supply the checked
    # package default as an option, before any explicit safe user override.
    cache = os.environ["PIP_CACHE_DIR"]
    _check_pip_output(root, cache)
    args = ["--cache-dir", cache, *args]
    general, tail = create_main_parser().parse_args(args)
    if general.python:
        # pip.parse_command invokes a second interpreter for this flag.
        # Refuse before calling it, even for optparse's abbreviated spelling.
        raise ValueError("pip cannot switch interpreters")
    if tail and tail[0] == "install":
        # Match the actual parser's first positional command, not a matching
        # string used as a global option value. Check the final argv below.
        args.insert(len(args) - len(tail) + 1, "--no-user")
    try:
        name, command_args = parse_command(args)
    except PipError:
        # Leave normal vendor usage errors (unknown subcommand) to pip itself.
        return args
    command = create_command(name, isolated="--isolated" in command_args)
    options, positional = command.parse_args(command_args)
    if getattr(options, "python", None):
        raise ValueError("pip cannot switch interpreters")
    if name == "config" and positional and positional[0] in {"edit", "set", "unset"}:
        raise ValueError("pip runtime configuration is managed by the package")
    for key in _PIP_OUTPUT_OPTIONS:
        value = getattr(options, key, None)
        if value and not (key in _PIP_STREAM_OUTPUTS and value == "-"):
            _check_pip_output(root, value)
    if name == "install" and options.use_user_site:
        raise ValueError("pip cannot install to the user account")
    return args


def main() -> int:
    _configure_redirected_output()
    if len(sys.argv) < 2:
        print("usage: portable-python-cli.py <console-script-name> [args...]", file=sys.stderr)
        return 2
    requested = sys.argv[1]
    args = sys.argv[2:]
    ep = _find_entry_point(requested)
    if _canonical_name(requested) == "pip":
        # pip can print usage and exit during preflight, before ep.load().
        # Show the public command, not the helper that expects a script name.
        original_argv = sys.argv
        try:
            sys.argv = [requested, *args]
            args = _pip_arguments(Path(__file__).absolute().parents[2], args)
        except (OSError, RuntimeError, ValueError):
            # Refusals do not echo paths from inherited variables or argv.
            print("portable-python-cli: unsafe pip path or mode; pip not started", file=sys.stderr)
            return 3
        finally:
            sys.argv = original_argv
    sys.argv = [requested, *args]
    result = ep.load()()
    return int(result) if isinstance(result, int) else 0


if __name__ == "__main__":
    try:
        _configure_portable_environment(Path(__file__).absolute().parents[2], os.environ)
    except (OSError, RuntimeError, ValueError) as exc:
        print(f"portable-python-cli: {exc}", file=sys.stderr)
        raise SystemExit(3)
    raise SystemExit(main())
