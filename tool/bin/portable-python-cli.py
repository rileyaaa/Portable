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
from pathlib import Path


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


def main() -> int:
    _configure_redirected_output()
    if len(sys.argv) < 2:
        print("usage: portable-python-cli.py <console-script-name> [args...]", file=sys.stderr)
        return 2
    requested = sys.argv[1]
    ep = _find_entry_point(requested)
    sys.argv = [requested, *sys.argv[2:]]
    result = ep.load()()
    return int(result) if isinstance(result, int) else 0


if __name__ == "__main__":
    try:
        _configure_portable_environment(Path(__file__).absolute().parents[2], os.environ)
    except (OSError, RuntimeError, ValueError) as exc:
        print(f"portable-python-cli: {exc}", file=sys.stderr)
        raise SystemExit(3)
    raise SystemExit(main())
