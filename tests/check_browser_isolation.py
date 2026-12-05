"""Standalone owned browser isolation and shared bounded Windows observations.

Use only a disposable extraction and owned loopback fixtures; no real user
accounts or devices. Sampling is not an exhaustive write trace.
"""
import argparse
from collections import Counter
import hashlib
import importlib.util
import json
import os
import re
from pathlib import Path
import stat
import shutil
import subprocess
import sys
import threading
import time
import uuid

ROOT = Path(__file__).absolute().parents[1]
_TEMP_CONTRACT = None


def load_temp_contract():
    global _TEMP_CONTRACT
    if _TEMP_CONTRACT is None:
        spec = importlib.util.spec_from_file_location(
            'winps_temp_observation', ROOT / 'tests/winps_temp_observation.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        _TEMP_CONTRACT = module
    return _TEMP_CONTRACT


def snapshot(root, exclude=None, limit=12000):
    """Read metadata only, refuse links and report incomplete observations."""
    root = Path(root)
    if not root.is_absolute():
        return {}, {'not-absolute'}
    def linked(info):
        return stat.S_ISLNK(info.st_mode) or bool(getattr(info, 'st_file_attributes', 0) & 0x400)
    for p in reversed(root.parents):
        try:
            info = p.lstat()
        except FileNotFoundError:
            return {}, set()
        except OSError:
            return {}, {'ancestor-access'}
        if linked(info) or not stat.S_ISDIR(info.st_mode):
            return {}, {'unsafe-ancestor'}
    result, incomplete, pending = {}, set(), [root]
    while pending:
        p = pending.pop()
        if exclude is not None and p == exclude:
            continue
        try:
            info = p.lstat()
        except FileNotFoundError:
            if p != root:
                incomplete.add('disappeared-during-sample')
            continue
        except OSError:
            incomplete.add('access')
            continue
        if linked(info):
            incomplete.add('reparse')
            continue
        identity = (info.st_dev, info.st_ino, getattr(info, 'st_birthtime_ns', None), info.st_mtime_ns)
        name = p.relative_to(root).as_posix()
        if stat.S_ISREG(info.st_mode):
            result[name] = ('file', info.st_size, *identity)
        elif stat.S_ISDIR(info.st_mode):
            result[name] = ('directory', *identity)
            try:
                with os.scandir(p) as children:
                    for child in children:
                        if len(pending) + len(result) >= limit:
                            incomplete.add('limit')
                            break
                        pending.append(Path(child.path))
            except OSError:
                incomplete.add('enumeration')
        else:
            incomplete.add('unsupported')
        if len(result) >= limit and pending:
            incomplete.add('limit')
            break
    return result, incomplete


def delta(before, after):
    old, a = before
    new, b = after
    changed = {n for n in new if new[n] != old.get(n)}
    removed = old.keys() - new.keys()
    return {'files_changed': sum(new[n][0] == 'file' or old.get(n, ('',))[0] == 'file' for n in changed),
            'directories_changed': sum(new[n][0] == 'directory' for n in changed),
            'removed': len(removed), 'incomplete': sorted(a | b)}


def root_aliases(roots):
    # Lexical aliases only: do not resolve or follow a junction.
    representatives = {}
    return {label: representatives.setdefault(os.path.normcase(os.path.normpath(path)), label)
            for label, path in sorted(roots.items())}


def change_kind(old, new):
    if old is None:
        return 'added'
    if new is None:
        return 'removed'
    if old[0] != new[0]:
        return 'type-changed'
    offset = 2 if old[0] == 'file' else 1
    if old[offset:-1] != new[offset:-1]:
        return 'identity-changed'
    if old[0] == 'file' and old[1] != new[1]:
        return 'size-changed'
    return 'mtime-changed'


class ChangeEvidence:
    """Bounded metadata evidence, not file-write or process attribution."""
    def __init__(self, aliases, limit=64, identity_limit=128):
        self.aliases, self.limit, self.identity_limit = aliases, limit, identity_limit
        self.ids = {}
        self.begin_group()

    def begin_group(self):
        self.rows, self.truncated = {}, False

    def record(self, label, before, after, elapsed_ms, root_alive):
        old, _ = before
        new, _ = after
        for name in sorted(old.keys() | new.keys()):
            a, b = old.get(name), new.get(name)
            if a == b:
                continue
            kind = change_kind(a, b)
            key = (label, name, kind)
            if key in self.rows:
                self.rows[key]['last_seen_ms'] = elapsed_ms
                self.rows[key]['root_alive_at_last_seen'] = root_alive
                self.rows[key]['last_after_mtime_ns'] = b[-1] if b else None
                continue
            identity = (self.aliases[label], name)
            if len(self.rows) >= self.limit or (identity not in self.ids and len(self.ids) >= self.identity_limit):
                self.truncated = True
                continue
            # Never disclose arbitrary host names or hashes of those names.
            # Only the root itself and a fixed public PowerShell cache name are safe.
            public = name if name == '.' or (label == 'PowerShell' and name in ('ModuleAnalysisCache', *JIT_NAMES)) else None
            token = self.ids.setdefault(identity, 'p' + str(len(self.ids) + 1))
            self.rows[key] = {'root': label, 'alias_of': self.aliases[label], 'path_id': token,
                              'relative_path': public, 'change': kind,
                              'before_type': a[0] if a else None, 'after_type': b[0] if b else None,
                              'before_mtime_ns': a[-1] if a else None, 'last_after_mtime_ns': b[-1] if b else None,
                              'first_seen_ms': elapsed_ms, 'last_seen_ms': elapsed_ms,
                              'root_alive_at_first_seen': root_alive, 'root_alive_at_last_seen': root_alive}

    def result(self):
        return {'changes': list(self.rows.values()), 'details_truncated': self.truncated,
                'writer_attribution': 'NOT_ESTABLISHED'}


def host_roots(include_shell=False):
    home, local, roaming = (Path(os.environ[k]) for k in ('USERPROFILE', 'LOCALAPPDATA', 'APPDATA'))
    roots = {'LocalLow': home / 'AppData/LocalLow', 'Android': home / '.android', 'SSH': home / '.ssh',
             'Codex': home / '.codex', 'NpmHome': home / '.npm', 'Npmrc': home / '.npmrc',
             'NodeHistory': home / '.node_repl_history', 'Pip': local / 'pip', 'PythonUser': roaming / 'Python',
             'NpmCache': local / 'npm-cache', 'NpmRoaming': roaming / 'npm', 'Corepack': local / 'node/corepack',
             'Chrome': local / 'Google/Chrome', 'Chromium': local / 'Chromium', 'Playwright': local / 'ms-playwright',
             'CrashDumps': local / 'CrashDumps', 'PowerShell': local / 'Microsoft/Windows/PowerShell',
             'TEMP': Path(os.environ['TEMP']), 'TMP': Path(os.environ['TMP'])}
    # The native Windows profile may differ from USERPROFILE. Reuse the shipped
    # read-only API helper; never call adb.exe or read any key/config contents.
    spec = importlib.util.spec_from_file_location('profile_guard', ROOT / 'tool/portable-adb.py')
    guard = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(guard)
    known, native_tmp = guard.windows_paths()
    roots['NativeProfileAndroid'] = known / '.android'
    roots['NativeTEMP'] = native_tmp
    # The original trusted WinPS shell may return a different native TEMP
    # path from the existing helper. Preserve both, never treat disagreement
    # as permission to ignore a host write.
    if include_shell:
        if 'R4_RELEASE_WINPS_SHA256' not in os.environ:
            raise ValueError('Trusted original WinPS shell identity missing')
        shell_temp = Path(os.environ['R4_RELEASE_SHELL_TEMP'])
        shell_profile = Path(os.environ['R4_RELEASE_SHELL_PROFILE'])
        if (not shell_temp.is_absolute() or not shell_profile.is_absolute()
                or os.path.normcase(os.path.normpath(known)) !=
                   os.path.normcase(os.path.normpath(shell_profile))):
            raise ValueError('Original trusted shell host paths differ')
        roots['ShellNativeTEMP'] = shell_temp
    return roots


def observe(roots):
    return {label: snapshot(p, exclude=ROOT) for label, p in roots.items()}


# Public JIT profile names from PowerShell ConsoleHost (v7.4.6) and
# Microsoft startup-cache documentation; not a claim about the old p2.
JIT_NAMES = ('StartupProfileData-Interactive', 'StartupProfileData-NonInteractive')
JIT_GROUPS = frozenset(('control-winps-readonly', 'npm-corepack-entries',
                        'test_launcher_smoke.ps1', 'test_browser_smoke.ps1'))
JIT_LIMIT = 8 * 1024 * 1024
# These additional samples are diagnostic only; no new host exceptions.
STRICT_STARTUP_GROUPS = frozenset(('r4-safety', 'control-winps-r4-safety', 'control-winps-smoke-host'))


class CacheUnavailable(Exception):
    pass


def cache_stat(info):
    attrs = getattr(info, 'st_file_attributes', None)
    birth = getattr(info, 'st_birthtime_ns', None)
    if (attrs is None or attrs & 0x1400 or not stat.S_ISREG(info.st_mode)
            or info.st_nlink != 1 or not info.st_ino or birth is None):
        raise CacheUnavailable('not-verified-single-link-file')
    if not 0 <= info.st_size <= JIT_LIMIT:
        raise CacheUnavailable('size-out-of-scope')
    return ('file', info.st_size, info.st_dev, info.st_ino, birth, info.st_mtime_ns)


def checked_cache_path(path):
    if (not path.is_absolute() or len(path.drive) != 2 or path.drive[1] != ':'
            or not path.drive[0].isascii() or not path.drive[0].isalpha()
            or any(p == '..' or ':' in p or p.endswith(('.', ' ')) for p in path.parts[1:])):
        raise CacheUnavailable('not-local-path')
    for parent in reversed(path.parents):
        info = parent.lstat()
        attrs = getattr(info, 'st_file_attributes', None)
        if attrs is None or attrs & 0x400 or not stat.S_ISDIR(info.st_mode):
            raise CacheUnavailable('unsafe-ancestor')
    return cache_stat(path.lstat())


def cache_digest(path, expected):
    # Open only a previously sampled, exact public cache name. Validate the
    # actual handle before reading; never follow a leaf reparse point or
    # accept a handle resolved to a different path. Do not lock out writers.
    import ctypes
    from ctypes import wintypes
    import msvcrt
    if checked_cache_path(path) != expected:
        raise CacheUnavailable('metadata-changed-before-open')
    kernel = ctypes.WinDLL('kernel32.dll', winmode=0x800, use_last_error=True)
    create = kernel.CreateFileW
    create.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                       wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE)
    create.restype = wintypes.HANDLE
    final_path = kernel.GetFinalPathNameByHandleW
    final_path.argtypes = (wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD, wintypes.DWORD)
    final_path.restype = wintypes.DWORD
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    kernel.CloseHandle.restype = wintypes.BOOL
    # GENERIC_READ, all share modes, OPEN_EXISTING, OPEN_REPARSE_POINT.
    handle = create(str(path), 0x80000000, 7, None, 3, 0x00200000, None)
    if handle == wintypes.HANDLE(-1).value:
        raise CacheUnavailable('open-failed')
    fd = None
    try:
        buf = ctypes.create_unicode_buffer(32768)
        n = final_path(handle, buf, len(buf), 0)
        if not 0 < n < len(buf) or os.path.normcase(buf.value) != os.path.normcase('\\\\?\\' + str(path)):
            raise CacheUnavailable('handle-path-mismatch')
        fd = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY | os.O_NOINHERIT)
        if cache_stat(os.fstat(fd)) != expected or checked_cache_path(path) != expected:
            raise CacheUnavailable('metadata-changed-before-read')
        digest = hashlib.sha256()
        count = 0
        while True:
            chunk = os.read(fd, min(65536, JIT_LIMIT + 1 - count))
            if not chunk:
                break
            count += len(chunk)
            if count > JIT_LIMIT:
                raise CacheUnavailable('size-out-of-scope')
            digest.update(chunk)
        if count != expected[1] or cache_stat(os.fstat(fd)) != expected or checked_cache_path(path) != expected:
            raise CacheUnavailable('metadata-changed-during-read')
        return expected[2:5], digest.digest()
    finally:
        if fd is None:
            kernel.CloseHandle(handle)
        else:
            os.close(fd)


def sample_public_caches(root, sampled):
    observed, incomplete = sampled
    result = {}
    for name in JIT_NAMES:
        if incomplete:
            result[name] = ('snapshot-incomplete', None, None)
        elif os.environ.get('RUNNER_ENVIRONMENT') != 'github-hosted':
            result[name] = ('not-github-hosted', None, None)
        elif name not in observed:
            result[name] = ('not-observed', None, None)
        elif observed[name][0] != 'file':
            result[name] = ('not-ordinary-file', None, None)
        else:
            try:
                identity, digest = cache_digest(root / name, observed[name])
                result[name] = ('compared-endpoint', identity, digest)
            except CacheUnavailable as error:
                result[name] = (str(error), None, None)
            except (OSError, ValueError, AttributeError):
                result[name] = ('read-or-stat-failed', None, None)
    return result


def cache_report(before, after, evidence):
    rows, unmatched, changed = [], [], False
    for name in JIT_NAMES:
        a, b = before[name], after[name]
        identity = content = 'NOT_ESTABLISHED'
        if a[0] == b[0] == 'compared-endpoint':
            identity = 'SAME' if a[1] == b[1] else 'DIFFERENT'
            if identity == 'SAME':
                content = 'SAME' if a[2] == b[2] else 'DIFFERENT'
            changed |= identity == 'DIFFERENT' or content == 'DIFFERENT'
        matches = sorted({row['path_id'] for (root, path, _), row in evidence.rows.items()
                          if root == 'PowerShell' and path == name})
        rows.append({'relative_path': name, 'before': a[0], 'after': b[0],
                     'identity': identity, 'sha256_equal': content, 'observed_path_ids': matches,
                     'before_sha256': a[2].hex() if a[0] == 'compared-endpoint' else None,
                     'after_sha256': b[2].hex() if b[0] == 'compared-endpoint' else None})
    for (root, name, _), row in evidence.rows.items():
        if root == 'PowerShell' and name not in JIT_NAMES and 'file' in (row['before_type'], row['after_type']):
            unmatched.append({'path_id': row['path_id'], 'reason': 'not-a-fixed-public-jit-cache-name'})
    return {'candidates': rows, 'unmatched': unmatched, 'details_truncated': evidence.truncated,
            'writer_attribution': 'NOT_ESTABLISHED', 'complete_transient_trace': False}, changed


# Current-run comparison of observed metadata only; never a write trace.
# Do not inherit permission from a historical job or a previous control.
TEMP_ROOTS = frozenset(('TEMP', 'TMP', 'NativeTEMP'))
STARTUP_CACHE = 'StartupProfileData-NonInteractive'
WINPS_CONTROL = 'control-winps-readonly'


def bounded_winps_baseline(label, before, after, maximum, evidence, cache_before,
                           cache_after, control, finished, cache_changed, hosted):
    if label == WINPS_CONTROL:
        control.clear()
    events = set(evidence.rows)
    raw_delta = any(any(v[k] for k in ('files_changed', 'directories_changed', 'removed', 'incomplete'))
                    for v in maximum.values())
    reasons, matched, signatures = [], set(), {}
    # Ordinary Windows hosts have no GitHub-specific exception. A complete
    # zero-delta observation is nevertheless a valid success.
    if not hosted and (raw_delta or events):
        reasons.append('non-hosted-unexplained-change')
    if not finished:
        reasons.append('process-not-successful')
    if evidence.truncated:
        reasons.append('details-truncated')
    if any(v['incomplete'] for v in maximum.values()):
        reasons.append('snapshot-incomplete')
    if cache_changed:
        reasons.append('cache-content-or-identity-changed')
    # Every nonzero raw count must be backed by retained event details.
    for root, row in maximum.items():
        files = {(k[0], k[1]) for k, v in evidence.rows.items() if k[0] == root and
                 'file' in (v['before_type'], v['after_type']) and k[2] != 'removed'}
        dirs = {(k[0], k[1]) for k, v in evidence.rows.items() if k[0] == root and
                v['after_type'] == 'directory' and k[2] != 'removed'}
        removed = {k[1] for k in events if k[0] == root and k[2] == 'removed'}
        if (row['files_changed'] > len(files) or row['directories_changed'] > len(dirs) or
                row['removed'] > len(removed) or
                bool(row['files_changed']) != bool(files) or
                bool(row['directories_changed']) != bool(dirs) or bool(row['removed']) != bool(removed)):
            reasons.append('raw-count-not-covered')
            break
    if hosted:
        for name in JIT_NAMES:
            a, b = cache_before[name], cache_after[name]
            if (a[0], b[0]) not in (('not-observed', 'not-observed'),
                                    ('compared-endpoint', 'compared-endpoint')):
                reasons.append('cache-endpoint-not-verified')
                break
            if a[0] == 'compared-endpoint' and (a[1] is None or a[2] is None or a[1:] != b[1:]):
                reasons.append('cache-endpoints-differ')
                break

    def mtime_pair(root, name, kind):
        a = before[root][0].get(name)
        b = after[root][0].get(name)
        key = (root, name, 'mtime-changed')
        if (a is None or b is None or a[0] != kind or b[0] != kind or a == b or
                a[:-1] != b[:-1] or key not in events or
                any(k[:2] == key[:2] and k != key for k in events)):
            return None
        row = evidence.rows[key]
        if row['before_type'] != kind or row['after_type'] != kind:
            return None
        identity = a[-4:-1]
        if not identity[1] or identity[2] is None:
            return None
        return identity

    if hosted and not reasons:
        # Only the three lexical aliases of one TEMP root itself. If any child
        # event was seen (even once and later absent), do not classify this trio.
        temp_keys = {(root, '.', 'mtime-changed') for root in TEMP_ROOTS}
        temp_events = {k for k in events if k[0] in TEMP_ROOTS}
        if (TEMP_ROOTS <= before.keys() and temp_events == temp_keys and
                all(evidence.aliases.get(root) == 'NativeTEMP' for root in TEMP_ROOTS)):
            identities = [mtime_pair(root, '.', 'directory') for root in TEMP_ROOTS]
            if all(i is not None and i == identities[0] for i in identities):
                signatures['temp-root'] = identities[0]
                if label == WINPS_CONTROL or control.get('temp-root') == identities[0]:
                    matched.update(temp_keys)
        # Only the specific public NonInteractive JIT cache evidenced by the
        # current read-only control. Match identity AND endpoint bytes in memory.
        key = ('PowerShell', STARTUP_CACHE, 'mtime-changed')
        identity = mtime_pair('PowerShell', STARTUP_CACHE, 'file')
        a, b = cache_before[STARTUP_CACHE], cache_after[STARTUP_CACHE]
        if (identity is not None and a[0] == b[0] == 'compared-endpoint' and
                a[1] == b[1] == identity and a[2] == b[2] and a[2] is not None):
            signatures['startup-cache'] = (identity, a[2])
            if label == WINPS_CONTROL or control.get('startup-cache') == signatures['startup-cache']:
                matched.add(key)

    residual = events - matched
    failed = bool(reasons or residual or (raw_delta and not matched))
    if label == WINPS_CONTROL:
        # A failed or incomplete control never enables a product exception.
        if not failed:
            control.update(signatures)
        else:
            matched.clear()
            residual = events
    def public_row(key, approved):
        row = evidence.rows[key]
        return {'root': row['root'], 'path_id': row['path_id'], 'change': row['change'],
                'relative_path': key[1] if approved else row['relative_path'],
                'before': row['before_type'] or 'ABSENT', 'after': row['after_type'] or 'ABSENT',
                'presence_before': 'PRESENT' if row['before_type'] else 'ABSENT',
                'presence_after': 'PRESENT' if row['after_type'] else 'ABSENT'}
    return {'matched': [public_row(k, True) for k in sorted(matched)],
            'residual': [public_row(k, False) for k in sorted(residual)],
            'reasons': sorted(set(reasons)), 'current_control': sorted(control),
            'writer_attribution': 'NOT_ESTABLISHED', 'complete_transient_trace': False}, failed


def checked_smoke_directory(path):
    """Require ordinary directories at every component of an owned path."""
    if not path.is_absolute() or '..' in path.parts:
        raise ValueError('Browser smoke path must be absolute and normalized')
    for component in (*reversed(path.parents), path):
        info = component.lstat()
        attrs = getattr(info, 'st_file_attributes', None)
        if (not stat.S_ISDIR(info.st_mode) or stat.S_ISLNK(info.st_mode) or
                (os.name == 'nt' and attrs is None) or (attrs or 0) & 0x400):
            raise ValueError('Browser smoke path is not an ordinary directory')
    resolved = path.resolve(strict=True)
    if resolved != path:
        raise ValueError('Browser smoke directory resolved to a different path')
    return resolved


def browser_smoke_environment(root, base_env=None):
    root = checked_smoke_directory(root)
    tmp = root / 'tmp'
    try:
        tmp.mkdir()
    except FileExistsError:
        pass
    tmp = checked_smoke_directory(tmp)
    if tmp.parent != root:
        raise ValueError('Browser smoke tmp is outside the package')
    # This is a sibling of browser-release-*/Portable relocated, not that fixture.
    host = tmp / ('smoke-host-' + uuid.uuid4().hex)
    host.mkdir()
    host = checked_smoke_directory(host)
    if host.parent != tmp or not host.is_relative_to(root):
        raise ValueError('Browser smoke environment escaped the package')
    env = os.environ.copy() if base_env is None else dict(base_env)
    for name in ('TEMP', 'TMP', 'TMPDIR', 'LOCALAPPDATA', 'USERPROFILE', 'HOME', 'APPDATA'):
        env[name] = str(host)
    return env, host, smoke_identity(host)


def smoke_identity(path):
    info = path.lstat()
    if not info.st_ino:
        raise ValueError('Cannot verify smoke host directory identity')
    return (info.st_dev, info.st_ino, getattr(info, 'st_birthtime_ns', None))


def verify_smoke_host(host, identity):
    root = checked_smoke_directory(ROOT)
    if (host.parent != root / 'tmp' or
            not re.fullmatch(r'smoke-host-[0-9a-f]{32}', host.name) or
            checked_smoke_directory(host) != host or smoke_identity(host) != identity):
        raise ValueError('Browser smoke host directory is no longer owned')


def remove_smoke_host_once(host, identity):
    verify_smoke_host(host, identity)
    # Validate the whole tree before removal. Do not traverse reparse points,
    # unsupported entries or aliases to existing files outside this test.
    pending = [host]
    while pending:
        current = pending.pop()
        info = current.lstat()
        if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 0x400:
            raise ValueError('Refuse linked smoke host cleanup')
        if stat.S_ISDIR(info.st_mode):
            with os.scandir(current) as children:
                pending.extend(Path(child.path) for child in children)
        elif not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError('Refuse nonordinary smoke host cleanup')
    verify_smoke_host(host, identity)
    shutil.rmtree(host)


def transient_windows_lock(error):
    return os.name == 'nt' and isinstance(error, OSError) and getattr(error, 'winerror', None) in (32, 33)


def cleanup_smoke_host(host, identity):
    # Only sharing/lock violations get two short retries; every attempt
    # revalidates the original directory identity and remaining tree.
    for attempt in range(3):
        try:
            remove_smoke_host_once(host, identity)
            break
        except OSError as error:
            if attempt == 2 or not transient_windows_lock(error):
                raise
            print('R3_BROWSER_SMOKE_HOST_CLEANUP_RETRY winerror=' + str(error.winerror)
                  + ' attempt=' + str(attempt + 2), flush=True)
            time.sleep(0.2 * (attempt + 1))
    print('R3_BROWSER_SMOKE_HOST_CLEANUP=PASS path=' + host.relative_to(ROOT).as_posix(), flush=True)


def note_cleanup_failure(primary, error, label):
    # No arbitrary host filenames or exception contents in CI evidence.
    note = 'cleanup=' + label + ':' + type(error).__name__
    if isinstance(error, OSError) and getattr(error, 'winerror', None) is not None:
        note += ' winerror=' + str(error.winerror)
    if primary is None:
        return False
    primary.add_note(note)
    print('R3_NATIVE_CLEANUP_SECONDARY=' + note, flush=True)
    return True


def smoke_observation(host, identity):
    verify_smoke_host(host, identity)
    state = snapshot(host)
    if '.' not in state[0] or state[0]['.'][0] != 'directory':
        raise ValueError('Missing smoke host observation root')
    return state


def smoke_signature(row):
    return (row['path'], row['change'], row['before'], row['after'], row['before_size'], row['size'])


def smoke_changes(previous, state, changes, window, limit=256):
    # Adjacent snapshots preserve a real later write/removal rather than
    # treating a persistent startup directory as a new wrapper event.
    old, _ = previous
    new, _ = state
    for name in sorted(old.keys() | new.keys()):
        a, b = old.get(name), new.get(name)
        if a != b:
            row = {'path': name, 'change': change_kind(a, b),
                   'before': a[0] if a else None, 'after': b[0] if b else None,
                   'before_size': a[1] if a and a[0] == 'file' else None,
                   'size': b[1] if b and b[0] == 'file' else None}
            key = smoke_signature(row)
            if sum(len(item['windows_utc_ms']) for item in changes.values()) >= limit:
                return False
            if key not in changes:
                if len(changes) >= limit:
                    return False
                changes[key] = {**row, 'windows_utc_ms': [], 'mtime_pairs_ns': []}
            changes[key]['windows_utc_ms'].append(list(window))
            changes[key]['mtime_pairs_ns'].append([a[-1] if a else None, b[-1] if b else None])
    return True


WRAPPER_MARKERS = ('first-wrapper-begin', 'first-wrapper-end',
                   'second-wrapper-begin', 'second-wrapper-end')
STARTUP_MARKERS = WRAPPER_MARKERS + ('cleaner-begin', 'cleaner-end')
CHILD_STARTUP_PHASES = ('first-wrapper', 'second-wrapper', 'cleaner')
CHILD_STARTUP_KEYS = {phase: 'PORTABLE_TEST_STARTUP_' + phase.upper().replace('-', '_')
                      for phase in CHILD_STARTUP_PHASES}
# Explicit WinPS profile prerequisites, already observed on both real and
# idle fresh hosts. These dirs are provisioned identically before sampling,
# recorded in the initial inventory, and never excluded from observation.
CHILD_STARTUP_INITIAL = frozenset(('.', 'AppData', 'AppData/Roaming'))


def read_smoke_stdout(stream, markers, errors, idle=False, boundaries=None, cleaner_preview_exits=None,
                      cleaner_contract_records=None):
    # Forward original bytes, and parse only the fixed phase markers. Idle
    # markers use a distinct prefix; they never claim a real wrapper ran.
    prefix = b'R4_STARTUP_IDLE_PHASE=' if idle else b'R3_BROWSER_SMOKE_PHASE='
    choices = b'|'.join(name.encode('ascii') for name in STARTUP_MARKERS)
    pattern = re.compile(prefix + b'(' + choices + rb') utc_ms=([0-9]+)\r?\n?')
    try:
        with stream:
            for raw in stream:
                sys.stdout.buffer.write(raw)
                sys.stdout.buffer.flush()
                if raw.startswith(b'R4_TEST_CLEANER_IO='):
                    match = re.fullmatch(rb'R4_TEST_CLEANER_IO=(source-tree-verify|fixture-copy|source-fingerprint|preview-fingerprint|preview-tree-verify|preview-launch-verify) begin_ticks=([0-9]{1,19}) end_ticks=([0-9]{1,19})\r?\n?', raw)
                    if cleaner_contract_records is None or not match:
                        errors.append('invalid-cleaner-io-timing')
                    else:
                        work = cleaner_contract_records.setdefault('io_work', {})
                        key = match[1].decode('ascii')
                        if key in work or int(match[2]) > int(match[3]):
                            errors.append('duplicate-or-reversed-cleaner-io-timing')
                        else:
                            work[key] = [int(match[2]), int(match[3])]
                    continue
                if raw.startswith(b'R4_CLEANER_CONTRACT_'):
                    match = re.fullmatch(rb'R4_CLEANER_CONTRACT_(INPUT|ENV|EXIT|PLAN)=([0-9a-f]+|PASS)\r?\n?', raw)
                    fields = {b'INPUT': 'input_sha256', b'ENV': 'environment',
                              b'EXIT': 'exit_ms', b'PLAN': 'plan_sha256'}
                    if cleaner_contract_records is None or not match:
                        errors.append('invalid-cleaner-contract-marker')
                    else:
                        key = fields[match[1]]
                        value = match[2].decode('ascii')
                        if key in cleaner_contract_records:
                            errors.append('duplicate-cleaner-contract-marker')
                        elif key == 'exit_ms' and re.fullmatch(r'[0-9]{1,16}', value):
                            cleaner_contract_records[key] = int(value)
                        elif key == 'environment' and value == 'PASS':
                            cleaner_contract_records[key] = value
                        elif key in ('input_sha256', 'plan_sha256') and re.fullmatch(r'[0-9a-f]{64}', value):
                            cleaner_contract_records[key] = value
                        else:
                            errors.append('invalid-cleaner-contract-value')
                    continue
                if raw.startswith(b'R4_CLEANER_READONLY_EXIT='):
                    match = re.fullmatch(rb'R4_CLEANER_READONLY_EXIT=PASS utc_ms=([0-9]+)\r?\n?', raw)
                    if cleaner_preview_exits is None or cleaner_preview_exits or not match:
                        errors.append('invalid-or-duplicate-cleaner-preview-exit')
                    else:
                        cleaner_preview_exits.append(int(match[1]))
                    continue
                if raw.startswith(b'R4_SMOKE_BOUNDARY='):
                    if boundaries is None or len(boundaries) >= len(STARTUP_MARKERS) or len(raw) > 2_000_000:
                        errors.append('unexpected-or-oversized-boundary')
                    else:
                        try:
                            boundaries.append(json.loads(raw[len(b'R4_SMOKE_BOUNDARY='):]))
                        except (ValueError, UnicodeError):
                            errors.append('invalid-startup-boundary')
                    continue
                match = pattern.fullmatch(raw)
                if match:
                    if len(markers) >= len(STARTUP_MARKERS):
                        if 'extra-startup-markers' not in errors:
                            errors.append('extra-startup-markers')
                    else:
                        markers.append((match[1].decode('ascii'), int(match[2])))
                elif raw.startswith(prefix) and any(
                        raw.startswith(prefix + name.encode('ascii')) for name in STARTUP_MARKERS):
                    if 'invalid-startup-marker' not in errors:
                        errors.append('invalid-startup-marker')
    except (OSError, ValueError):
        errors.append('phase-output-read')

def wrapper_intervals(markers, errors, started_ms, ended_ms):
    markers = [(name, stamp) for name, stamp in markers if name in WRAPPER_MARKERS]
    if errors or tuple(name for name, _ in markers) != WRAPPER_MARKERS:
        return None
    stamps = [stamp for _, stamp in markers]
    if stamps != sorted(stamps) or not started_ms <= stamps[0] < stamps[1] <= stamps[2] < stamps[3] <= ended_ms:
        return None
    return {'first-wrapper': [stamps[0], stamps[1]],
            'second-wrapper': [stamps[2], stamps[3]]}


def smoke_comparison(control_report, actual_report):
    def observations(report):
        counts = Counter()
        total = 0
        for row in report['changes']:
            windows = row['windows_utc_ms']
            if not windows or any(len(window) != 2 or window[0] > window[1] for window in windows):
                return None
            counts[smoke_signature(row)] += len(windows)
            total += len(windows)
        return counts if total <= 256 else None
    control_counts = observations(control_report)
    actual_counts = observations(actual_report)
    baseline = set(control_counts or {})
    actual = set(actual_counts or {})
    intervals = actual_report.get('wrapper_intervals_utc_ms')
    control_only = [row for row in control_report['changes'] if smoke_signature(row) not in actual]
    wrapper_only = [row for row in actual_report['changes'] if smoke_signature(row) not in baseline]
    excess = []
    if control_counts is not None and actual_counts is not None:
        for signature, count in actual_counts.items():
            allowed = control_counts[signature]
            if count > allowed:
                excess.append({'signature': signature, 'control_count': allowed,
                               'actual_count': count, 'excess_count': count - allowed})
    wrapper_phase = []
    for row in actual_report['changes']:
        phases = [name for name, (begin, end) in (intervals or {}).items()
                  if any(lo <= end and hi >= begin for lo, hi in row['windows_utc_ms'])]
        if phases:
            wrapper_phase.append({**row, 'possible_phases': phases,
                                  'matched_control_signature': smoke_signature(row) in baseline})
    complete = (control_counts is not None and actual_counts is not None
                and intervals is not None and set(intervals) == {'first-wrapper', 'second-wrapper'}
                and intervals['first-wrapper'][0] < intervals['first-wrapper'][1]
                <= intervals['second-wrapper'][0] < intervals['second-wrapper'][1]
                and all(not report['phase_errors'] and not report['observed_maximum']['incomplete']
                        and not report['pre_post']['incomplete'] for report in (control_report, actual_report)))
    def directory_metadata_row(row):
        return (row['before_size'] is None and row['size'] is None
                and row['after'] == 'directory'
                and (row['change'], row['before']) in (('added', None), ('mtime-changed', 'directory')))

    def directory_metadata_only(report):
        return (all(not report[key][field] for key in ('pre_post', 'observed_maximum')
                    for field in ('files_changed', 'removed'))
                and all(directory_metadata_row(row) for row in report['changes']))

    def control_directory_metadata_only():
        if directory_metadata_only(control_report):
            return True
        # A read-only control may itself observe a short-lived policy probe.
        # Recognize only the complete control-only 60-byte add/remove pair
        # inside its owned fixture, never a file change in the actual smoke.
        # Keep the raw rows and the original per-signature counts unchanged.
        if (control_counts is None or control_report['pre_post']['files_changed']
                or control_report['pre_post']['removed'] or control_report['observed_maximum']['removed']):
            return False
        probes = {}
        for row in control_report['changes']:
            if directory_metadata_row(row):
                continue
            if (row not in control_only or not re.fullmatch(
                    r'__PSScriptPolicyTest_[a-z0-9]{8}\.[a-z0-9]{3}\.ps(?:1|m1)', row['path'])
                    or len(row['windows_utc_ms']) != 1):
                return False
            signature = (row['change'], row['before'], row['after'], row['before_size'], row['size'])
            if signature not in (('added', None, 'file', None, 60), ('removed', 'file', None, 60, None)):
                return False
            pair = probes.setdefault(row['path'], {})
            if row['change'] in pair:
                return False
            pair[row['change']] = row['windows_utc_ms'][0]
        if not 0 < control_report['observed_maximum']['files_changed'] <= len(probes):
            return False
        return all(set(pair) == {'added', 'removed'}
                   and all(a <= b for a, b in zip(pair['added'], pair['removed']))
                   for pair in probes.values())

    directory_only = directory_metadata_only(actual_report) and control_directory_metadata_only()
    owned_scopes = (control_report['group'] == 'control-winps-smoke-host'
                    and actual_report['group'] == 'test_browser_smoke.ps1'
                    and control_report['path'] != actual_report['path']
                    and all(re.fullmatch(r'tmp/smoke-host-[0-9a-f]{32}', report['path'])
                            for report in (control_report, actual_report)))
    # Count every observation, including windows after the second wrapper.
    # The exact owned root mtime exception cannot consume any excess count.
    root_mtime = ('.', 'mtime-changed', 'directory', 'directory', None, None)
    matched_root_overlap = [row for row in wrapper_phase
                            if complete and directory_only and owned_scopes and not wrapper_only and not excess
                            and smoke_signature(row) == root_mtime and root_mtime in baseline]
    unresolved_phase = [row for row in wrapper_phase if row not in matched_root_overlap]
    passed = complete and directory_only and owned_scopes and not wrapper_only and not excess and not unresolved_phase
    return {'control_only': control_only,
            'wrapper_only': wrapper_only, 'wrapper_phase_changes': wrapper_phase,
            'matched_owned_root_mtime_overlap': matched_root_overlap,
            'unresolved_wrapper_phase_changes': unresolved_phase,
            'excess_observations': excess,
            'observation_counts': [{'signature': signature, 'control_count': (control_counts or Counter())[signature],
                                    'actual_count': count} for signature, count in (actual_counts or {}).items()],
            'directory_metadata_only': directory_only,
            'matching_signatures': len(baseline & actual),
            'phase_trace_complete': complete, 'passed': passed,
            'raw_reports_preserved': True, 'comparison_is_not_a_host_exception': True,
            'writer_attribution': 'NOT_ESTABLISHED'}

def startup_schedule(markers, errors, started_ms, ended_ms, with_children):
    if errors or not 0 < ended_ms - started_ms <= 1200000:
        return None
    expected = STARTUP_MARKERS if with_children else ()
    if tuple(name for name, _ in markers) != expected:
        return None
    offsets = [stamp - started_ms for _, stamp in markers]
    duration = ended_ms - started_ms
    if offsets != sorted(offsets) or any(not 0 <= x <= duration for x in offsets):
        return None
    if any(offsets[i] >= offsets[i + 1] for i in range(0, len(offsets), 2)):
        return None
    return [duration, *offsets]


def startup_window_comparison(actual, idle):
    # One same-environment idle invocation immediately after the real group.
    # The tolerance is for launch/exit sampling timing only: it never adds
    # a metadata observation allowance or changes either raw report.
    a, b = actual.get('startup_schedule_ms'), idle.get('startup_schedule_ms')
    passed = (a is not None and b is not None and len(a) == len(b)
              and all(abs(x - y) <= 1500 for x, y in zip(a, b)))
    return {'actual_ms': a, 'idle_ms': b, 'timing_tolerance_ms': 1500,
            'passed': passed, 'idle_repetitions': 1}


def release_cleaner_window_comparison(actual, idle, *, maximum_window_limit_ms=150):
    # Only the formal real -Yes / exact -WhatIf cleaner pair has the
    # independent lifecycle proof. The old comparison remains unchanged
    # for r4-safety, the wrappers and legacy standalone invocations.
    # Input validation before -WhatIf can shift the whole cleaner phase
    # relative to the parent launch. Compare its span from its OWN begin,
    # not the two unrelated global offsets. Retain the original 1500-ms
    # tolerance on that span, the total run and all four wrapper offsets.
    if maximum_window_limit_ms not in (150, 500):
        raise ValueError('Unapproved cleaner sample window limit')
    result = startup_window_comparison(actual, idle)
    raw_absolute_pass = result['passed']
    errors, windows, aligned = [], {}, {}
    for role, group, report in (
            ('actual', 'test_browser_smoke.ps1', actual),
            ('control', 'control-winps-smoke-host', idle)):
        def require(ok, reason):
            if not ok:
                raise ValueError(reason)
        try:
            require(report['group'] == group, 'wrong-run-group')
            started, ended = report['startup_started_ms'], report['startup_ended_ms']
            marks = report['startup_phase_markers']
            require(type(started) is int and type(ended) is int and
                    all(type(stamp) is int for _, stamp in marks),
                    'invalid-phase-clock')
            schedule = startup_schedule(marks, report['phase_errors'], started, ended, True)
            require(schedule is not None and schedule == report['startup_schedule_ms'],
                    'missing-invalid-or-inconsistent-phase-schedule')
            # Reuse the existing six-snapshot/four-scope validation. Check
            # the exact cleaner envelope against its own second-wrapper
            # end, pre/post snapshots and real child exit as well.
            startup_boundary_sequence(report)
            before, after = report['startup_boundaries'][-2:]
            begin, end = marks[-2][1], marks[-1][1]
            proof = report['child_startup']['cleaner']['temp_proof']
            require(proof['passed'] is True and not proof['reasons'],
                    'cleaner-lifecycle-proof-failed')
            exit_ms = proof['real_child_exit_ms']
            require(type(exit_ms) is int and 0 < exit_ms - begin <= 90000 and
                    marks[-3][1] <= before['started_ms'] <= before['ended_ms'] <= begin
                    < exit_ms <= end <= after['started_ms'] <= after['ended_ms'] <= ended,
                    'cleaner-outside-own-bounded-phase')
            sample = proof['sampling']
            first, last = sample['first_sample_ms'], sample['last_sample_ms']
            require(sample['passed'] is True and sample['cleaner_phase_ms'] == [begin, end] and
                    type(sample['samples']) is int and sample['samples'] >= 2 and
                    type(first) is int and type(last) is int and
                    started <= first <= before['started_ms'] and after['ended_ms'] <= last <= ended and
                    type(sample['max_window_ms']) in (int, float) and
                    0 <= sample['max_window_ms'] <= maximum_window_limit_ms and
                    sample['target_interval_ms'] == 25 and
                    sample['maximum_window_limit_ms'] == maximum_window_limit_ms,
                    'cleaner-sample-window-incomplete')
            if role == 'control':
                preview = report['cleaner_readonly_proof']
                require(preview['passed'] is True and not preview['errors'] and
                        preview['input_unchanged'] is True and
                        preview['actual_preview_exit_ms'] == exit_ms and
                        preview['cleaner_stage_ms'] == [begin, end],
                        'preview-exit-or-readonly-window-mismatch')
            # Only these two coordinates change. The exact absolute
            # markers, raw observations and boundary snapshots survive;
            # no timestamp is shifted in the lifecycle/metadata evidence.
            aligned[role] = [*schedule[:5], 0, end - begin]
            windows[role] = {'phase_utc_ms': [begin, end], 'real_child_exit_ms': exit_ms,
                             'before_boundary_utc_ms': [before['started_ms'], before['ended_ms']],
                             'after_boundary_utc_ms': [after['started_ms'], after['ended_ms']],
                             'sample_coverage_utc_ms': [first, last],
                             'max_sample_window_ms': sample['max_window_ms'],
                             'phase_duration_ms': end - begin}
        except (KeyError, TypeError, ValueError, IndexError) as error:
            errors.append(role + ':' + startup_boundary_error_reason(error))
    if not errors:
        local = startup_window_comparison(
            {'startup_schedule_ms': aligned['actual']},
            {'startup_schedule_ms': aligned['control']})
        if not local['passed']:
            if not all(abs(x - y) <= 1500 for x, y in
                       zip(aligned['actual'][:5], aligned['control'][:5])):
                errors.append('total-or-wrapper-absolute-window-mismatch')
            if abs(aligned['actual'][-1] - aligned['control'][-1]) > 1500:
                errors.append('cleaner-relative-duration-mismatch')
    result.update({'passed': not errors, 'errors': errors,
                   'alignment': 'formal-cleaner-own-phase',
                   'raw_absolute_offsets_passed': raw_absolute_pass,
                   'aligned_actual_ms': aligned.get('actual'),
                   'aligned_idle_ms': aligned.get('control'),
                   'cleaner_windows': windows,
                   'total_and_wrapper_absolute_tolerance_unchanged': True,
                   'metadata_evidence_not_shifted': True})
    return result


def preview_schedule_proof(actual, idle):
    """Independently bind real preview preparation and phase to the original schedule.

    Work ticks are actual UTC measurements. Only the existing 1500-ms phase
    timing tolerance is used; preparation itself must finish by the exact
    planned start and the real preview child must exit by the original end.
    This gate adds no metadata allowance and changes no phase timestamps.
    """
    result = {'passed': False, 'errors': [], 'planned_phase_utc_ms': None,
              'actual_phase_utc_ms': None, 'real_child_exit_ms': None,
              'io_work_ticks': None, 'original_deadline_retained': True}
    epoch = 621355968000000000
    def tick(ms):
        return epoch + ms * 10000
    def need(ok, reason):
        if not ok:
            raise ValueError(reason)
    try:
        offsets = actual['startup_schedule_ms']
        anchor = idle['startup_started_ms']
        need(type(anchor) is int and len(offsets) == 7
             and all(type(x) is int for x in offsets)
             and 0 <= offsets[4] < offsets[5] < offsets[6] <= offsets[0] <= 1200000,
             'invalid-original-preview-schedule')
        planned_begin, planned_end = anchor + offsets[5], anchor + offsets[6]
        result['planned_phase_utc_ms'] = [planned_begin, planned_end]
        marks = idle['startup_phase_markers']
        boundaries = idle['startup_boundaries']
        need(tuple(name for name, _ in marks) == STARTUP_MARKERS and len(boundaries) == 6,
             'missing-preview-phase-or-boundaries')
        previous_end, begin, end = (stamp for _, stamp in marks[-3:])
        after_wrapper, before_cleaner = boundaries[3:5]
        wrapper_end = after_wrapper['ended_ms']
        boundary_start, boundary_end = before_cleaner['started_ms'], before_cleaner['ended_ms']
        exit_ms = idle['child_startup']['cleaner']['temp_proof']['real_child_exit_ms']
        result.update(actual_phase_utc_ms=[begin, end], real_child_exit_ms=exit_ms)
        need(all(type(x) is int for x in (previous_end, wrapper_end, boundary_start,
                                         boundary_end, begin, end, exit_ms))
             and previous_end <= wrapper_end <= boundary_start <= boundary_end <= begin
             < exit_ms <= end, 'invalid-preview-phase-boundary')
        work = idle['preview_schedule_io']
        result['io_work_ticks'] = work
        need(isinstance(work, dict) and set(work) == {'preview-tree-verify', 'preview-launch-verify'},
             'missing-or-extra-preview-preparation-evidence')
        tree, guard = work['preview-tree-verify'], work['preview-launch-verify']
        need(all(isinstance(pair, (list, tuple)) and len(pair) == 2
                 and all(type(x) is int for x in pair) for pair in (tree, guard)),
             'invalid-preview-preparation-ticks')
        need(tick(wrapper_end) <= tree[0] <= tree[1] <= tick(planned_begin),
             'preview-preparation-outside-original-idle-gap')
        # The boundary is measured in integer milliseconds, not ticks.
        # Its last representable tick may be inside that same millisecond.
        need(tick(planned_begin) <= guard[0] <= guard[1] < tick(boundary_start + 1)
             and tree[1] <= guard[0], 'preview-near-launch-check-outside-boundary')
        need(0 <= begin - planned_begin <= 1500, 'preview-start-outside-original-window')
        need(exit_ms <= planned_end, 'real-preview-child-over-original-deadline')
        need(0 <= end - planned_end <= 1500, 'preview-end-outside-original-window')
    except (KeyError, TypeError, ValueError, IndexError, OverflowError) as error:
        result['errors'].append(str(error) if isinstance(error, ValueError) else type(error).__name__)
    result['passed'] = not result['errors']
    return result


def owned_endpoint_evidence(host, before, after, changes):
    # A fresh owned tree starts empty. Hash only sampled ordinary files at
    # stable endpoints using the existing read-only handle verification.
    # Missing/transient files have no digest, not an inferred equal digest.
    rows, incomplete = [], set()
    for name in sorted({row['path'] for row in changes}):
        item = {'relative_path': name}
        for side, state in (('before', before), ('after', after)):
            value = state[0].get(name)
            item[side + '_type'] = value[0] if value else None
            item[side + '_mtime_ns'] = value[-1] if value else None
            item[side + '_sha256'] = None
            if value and value[0] == 'file':
                try:
                    _, digest = cache_digest(host / name, value)
                    item[side + '_sha256'] = digest.hex()
                except (CacheUnavailable, OSError, ValueError, AttributeError):
                    incomplete.add('owned-endpoint-hash-unavailable')
        rows.append(item)
    return rows, incomplete


def r4_startup_comparison(actual, idle):
    # This is an additional owned-scope gate, NOT a host baseline exception.
    # No files, removals, identity changes, incomplete samples, unknown
    # signatures or excess counts are accepted from the actual fixture.
    def counts(report):
        result = Counter()
        for field in ('pre_post', 'observed_maximum'):
            if any(report[field][key] for key in ('files_changed', 'removed', 'incomplete')):
                return None
        if report['phase_errors']:
            return None
        for row in report['changes']:
            windows = row['windows_utc_ms']
            if (row['after'] != 'directory' or
                    (row['change'], row['before']) not in (('added', None), ('mtime-changed', 'directory'))
                    or row['size'] is not None or row['before_size'] is not None
                    or not windows or any(len(w) != 2 or w[0] > w[1] for w in windows)):
                return None
            result[smoke_signature(row)] += len(windows)
        observed_dirs = {row['path'] for row in report['changes']}
        maximum_dirs = max(report[field]['directories_changed']
                           for field in ('pre_post', 'observed_maximum'))
        if maximum_dirs > len(observed_dirs) or bool(maximum_dirs) != bool(result):
            return None
        return result if sum(result.values()) <= 256 else None
    a, b = counts(actual), counts(idle)
    excess = [] if a is None or b is None else [
        {'signature': key, 'actual_count': value, 'control_count': b[key],
         'excess_count': value - b[key]} for key, value in a.items() if value > b[key]]
    owned = (actual['group'] == 'r4-safety' and idle['group'] == 'control-winps-r4-safety'
             and actual['path'] != idle['path']
             and all(re.fullmatch(r'tmp/smoke-host-[0-9a-f]{32}', x['path']) for x in (actual, idle)))
    return {'passed': owned and a is not None and b is not None and not excess,
            'excess_observations': excess, 'raw_reports_preserved': True,
            'comparison_is_not_a_host_exception': True,
            'writer_attribution': 'NOT_ESTABLISHED'}


class ChildStartupObservations:
    """Sample each independently owned child root over the ENTIRE run."""
    def __init__(self, hosts, temp_context=None):
        self.hosts = hosts
        self.temp_context = temp_context
        self.cleaner_snapshot_issues = []
        self.before = {}
        self.after = {}
        self.events = {}
        self.maximum = {}
        self.previous_ms = {}
        # The previous 500-ms whole-host scan cannot resolve two root
        # mtimes separated by 467 ms. Only the cleaner gets a dedicated
        # read-only sampler; its observations and ordinary periodic
        # samples use ONE locked history, never two additive counters.
        self.cleaner_lock = threading.Lock()
        self.cleaner_stop = threading.Event()
        self.cleaner_ready = threading.Event()
        self.cleaner_thread = None
        self.cleaner_samples = 0
        self.cleaner_first_ms = None
        self.cleaner_last_ms = None
        self.cleaner_last_begin_ns = None
        self.cleaner_max_window_ns = 0
        self.cleaner_file_hashes = {}
        self.cleaner_trace = None
        for phase, owned in hosts.items():
            initial = smoke_observation(*owned)
            expected = (CHILD_STARTUP_INITIAL | {'Temp'} if phase == 'cleaner' and temp_context is not None
                        else CHILD_STARTUP_INITIAL)
            if (set(initial[0]) != expected or initial[1]
                    or any(v[0] != 'directory' for v in initial[0].values())):
                raise ValueError('Child startup scaffold not ordinary and empty')
            self.before[phase] = self.after[phase] = initial
            self.events[phase] = {}
            self.maximum[phase] = {'files_changed': 0, 'directories_changed': 0,
                                   'removed': 0, 'incomplete': []}
            self.previous_ms[phase] = time.time_ns() // 1_000_000
        if temp_context is not None:
            temp_context.begin(hosts['cleaner'])
            # The exact Temp subtree is observed by the separate process;
            # every other part of this verified owned root retains its fine
            # cadence and independent history, with the scoped 500 ms bound.
            contract = load_temp_contract()
            self.cleaner_trace = contract.SampleTrace(contract.OWNED_TEMP_WINDOW_NS)
            self.cleaner_full_initial = self.before['cleaner']
            self.cleaner_temp_initial = ({'Temp': self.cleaner_full_initial[0]['Temp']}, set())
            profile = ({k: v for k, v in self.cleaner_full_initial[0].items() if k != 'Temp'},
                       set(self.cleaner_full_initial[1]))
            self.before['cleaner'] = self.after['cleaner'] = profile
            self.cleaner_ipc = None
            self.cleaner_profile_trace = None
            self.cleaner_merged = False
            self.cleaner_ipc_receipt = {'passed': False, 'errors': ['temp-ipc-not-started']}

    def sample_phase(self, phase, owned, due_ns=None):
        monotonic_begin = time.monotonic_ns()
        utc_begin = time.time_ns()
        begin = utc_begin // 1_000_000
        formal_cleaner = phase == 'cleaner' and self.temp_context is not None
        metrics = {}
        if formal_cleaner:
            cpu = time.thread_time_ns()
            started = time.monotonic_ns()
            verify_smoke_host(*owned)
            metrics['ownership_check_ns'] = time.monotonic_ns() - started
            started = time.monotonic_ns()
            state, issues = load_temp_contract().detailed_snapshot(
                owned[0], exclude=owned[0] / 'Temp', timing=metrics)
            metrics['snapshot_ns'] = time.monotonic_ns() - started
            started = time.monotonic_ns()
            for issue in issues:
                if len(self.cleaner_snapshot_issues) >= 256:
                    self.maximum[phase]['incomplete'].append('issue-detail-limit')
                    break
                self.cleaner_snapshot_issues.append({'sample_begin_ms': begin, **issue})
            metrics['issue_collection_ns'] = time.monotonic_ns() - started
        else:
            state = smoke_observation(*owned)
        end = time.time_ns() // 1_000_000
        started = time.monotonic_ns()
        maximum = self.maximum[phase]
        values = delta(self.before[phase], state)
        incomplete = set(maximum['incomplete']) | set(values['incomplete'])
        if begin < self.previous_ms[phase] or end < begin:
            incomplete.add('clock-reversed')
        if not smoke_changes(self.after[phase], state, self.events[phase],
                             (self.previous_ms[phase], end)):
            incomplete.add('change-detail-limit')
        for key in ('files_changed', 'directories_changed', 'removed'):
            maximum[key] = max(maximum[key], values[key])
        maximum['incomplete'] = sorted(incomplete)
        self.after[phase] = state
        self.previous_ms[phase] = begin
        if formal_cleaner:
            # Only the dedicated profile sampler writes this history.
            # The exact Temp process and auxiliary sampler have separate traces.
            metrics['delta_collection_ns'] = time.monotonic_ns() - started
            metrics['thread_cpu_ns'] = time.thread_time_ns() - cpu
            end_ns, utc_end = time.monotonic_ns(), time.time_ns()
            self.cleaner_trace.record(due_ns if due_ns is not None else monotonic_begin,
                                      monotonic_begin, utc_begin, end_ns, utc_end, metrics)
            self.cleaner_samples = self.cleaner_trace.samples
            self.cleaner_first_ms = self.cleaner_trace.first_ms
            self.cleaner_last_ms = self.cleaner_trace.last_ms
            self.cleaner_max_window_ns = self.cleaner_trace.max_window_ns
            if self.cleaner_trace.errors:
                maximum['incomplete'] = sorted(set(maximum['incomplete']) | self.cleaner_trace.errors)
            return
        if phase == 'cleaner':
            # Record the actual resolution of the combined history. The
            # old 256-detail bound and original smoke_changes are intact.
            end_ns = time.monotonic_ns()
            if self.cleaner_last_begin_ns is not None:
                self.cleaner_max_window_ns = max(
                    self.cleaner_max_window_ns, end_ns - self.cleaner_last_begin_ns)
            self.cleaner_last_begin_ns = monotonic_begin
            self.cleaner_samples += 1
            if self.cleaner_first_ms is None:
                self.cleaner_first_ms = begin
            self.cleaner_last_ms = end
            for name, value in state[0].items():
                if value[0] != 'file':
                    continue
                key = (name, value)
                if key in self.cleaner_file_hashes:
                    continue
                if len(self.cleaner_file_hashes) >= 256:
                    maximum['incomplete'] = sorted(set(maximum['incomplete']) |
                                                   {'cleaner-file-detail-limit'})
                    break
                row = {'relative_path': name, 'size': value[1], 'mtime_ns': value[-1],
                       'observed_ms': end, 'sha256': None}
                try:
                    _, digest = cache_digest(owned[0] / name, value)
                    row['sha256'] = digest.hex()
                except (CacheUnavailable, OSError, ValueError, AttributeError):
                    maximum['incomplete'] = sorted(set(maximum['incomplete']) |
                                                   {'cleaner-observed-file-hash-unavailable'})
                self.cleaner_file_hashes[key] = row

    def sample(self):
        for phase, owned in self.hosts.items():
            if phase == 'cleaner':
                if self.temp_context is not None:
                    # The formal sampler stays alive through the final
                    # broad observation; do not contend on its history.
                    continue
                with self.cleaner_lock:
                    self.sample_phase(phase, owned)
            else:
                self.sample_phase(phase, owned)

    def start_cleaner_sampling(self):
        if self.cleaner_thread is not None:
            raise ValueError('Cleaner sampler already started')

        def run():
            try:
                if self.temp_context is not None:
                    def sample(due_ns):
                        self.sample_phase('cleaner', self.hosts['cleaner'], due_ns)
                        self.cleaner_ready.set()
                    load_temp_contract().periodic_samples(self.cleaner_stop, sample)
                    return
                while not self.cleaner_stop.is_set():
                    with self.cleaner_lock:
                        self.sample_phase('cleaner', self.hosts['cleaner'])
                    self.cleaner_ready.set()
                    self.cleaner_stop.wait(0.025)
            except Exception:
                with self.cleaner_lock:
                    maximum = self.maximum['cleaner']
                    maximum['incomplete'] = sorted(set(maximum['incomplete']) |
                                                   {'cleaner-readonly-sampler-error'})
            finally:
                self.cleaner_ready.set()

        self.cleaner_thread = threading.Thread(target=run, daemon=True)
        self.cleaner_thread.start()
        if not self.cleaner_ready.wait(10):
            raise ValueError('Cleaner sampler failed to initialize')
        if self.temp_context is not None:
            if not self.cleaner_samples or self.maximum['cleaner']['incomplete']:
                raise ValueError('Formal cleaner sampler did not produce a complete first sample')
            self.temp_context.start_aux_sampling()
            self.cleaner_ipc = load_temp_contract().OwnedTempSampler(
                self.temp_context, self.hosts['cleaner'], self.cleaner_temp_initial)

    def finish_temp_history(self):
        if self.cleaner_merged:
            return
        self.cleaner_merged = True
        self.cleaner_profile_trace = self.cleaner_trace
        contract = load_temp_contract()
        self.cleaner_trace = contract.SampleTrace(contract.OWNED_TEMP_WINDOW_NS)
        maximum = self.maximum['cleaner']
        self.before['cleaner'] = self.cleaner_full_initial
        if self.cleaner_ipc is None:
            maximum['incomplete'] = sorted(set(maximum['incomplete']) | {'temp-ipc-not-started'})
            return
        result = self.cleaner_ipc.collect()
        self.cleaner_trace = result['trace']
        self.cleaner_ipc_receipt = result['receipt']
        profile, temp = self.after['cleaner'], result['after']
        if set(profile[0]) & set(temp[0]) or set(self.events['cleaner']) & set(result['changes']):
            maximum['incomplete'] = sorted(set(maximum['incomplete']) | {'temp-ipc-scope-overlap'})
        self.after['cleaner'] = ({**profile[0], **temp[0]}, profile[1] | temp[1])
        self.events['cleaner'].update(result['changes'])
        # Independent scopes, never sum repeated observations of one path.
        # Summing disjoint maxima is conservative, not a synthetic snapshot.
        for key in ('files_changed', 'directories_changed', 'removed'):
            maximum[key] += result['maximum'][key]
        maximum['incomplete'] = sorted(set(maximum['incomplete']) | set(result['maximum']['incomplete']))
        if len(self.cleaner_snapshot_issues) + len(result['issues']) > 256:
            maximum['incomplete'] = sorted(set(maximum['incomplete']) | {'issue-detail-limit'})
        self.cleaner_snapshot_issues.extend(result['issues'][:max(0, 256 - len(self.cleaner_snapshot_issues))])
        self.cleaner_samples = self.cleaner_trace.samples
        self.cleaner_first_ms = self.cleaner_trace.first_ms
        self.cleaner_last_ms = self.cleaner_trace.last_ms
        self.cleaner_max_window_ns = self.cleaner_trace.max_window_ns

    def stop_cleaner_sampling(self):
        self.cleaner_stop.set()
        if self.temp_context is not None:
            self.temp_context.aux_stop.set()
            if self.cleaner_ipc is not None:
                self.cleaner_ipc.stop()
        try:
            if self.cleaner_thread is not None:
                self.cleaner_thread.join(timeout=10)
                if self.cleaner_thread.is_alive():
                    raise ValueError('Cleaner sampler failed to stop')
        finally:
            if self.temp_context is not None:
                try:
                    self.temp_context.stop_aux_sampling()
                finally:
                    self.finish_temp_history()

    def cleaner_resolution(self, markers):
        begin, end = (dict(markers).get(key) for key in ('cleaner-begin', 'cleaner-end'))
        # Only the verified formal owned TEMP/profile context uses 500 ms.
        # The standalone bound, cadence and coverage checks are unchanged.
        maximum_window_limit_ms = (load_temp_contract().OWNED_TEMP_WINDOW_NS // 1000000
                                   if self.temp_context is not None else 150)
        max_window_ms = self.cleaner_max_window_ns / 1000000
        passed = (self.cleaner_samples >= 2 and type(begin) is int and type(end) is int
                  and self.cleaner_first_ms is not None and self.cleaner_last_ms is not None
                  and self.cleaner_first_ms <= begin < end <= self.cleaner_last_ms
                  and self.cleaner_max_window_ns <= maximum_window_limit_ms * 1000000
                  and not self.maximum['cleaner']['incomplete'])
        profile_sampling = None
        owned_temp_ipc = None
        if self.cleaner_trace is not None:
            profile_sampling = self.cleaner_profile_trace.report(begin, end)
            owned_temp_ipc = self.cleaner_ipc_receipt
            passed = (passed and self.cleaner_trace.report(begin, end)['passed']
                      and profile_sampling['passed'] and owned_temp_ipc['passed'])
        if not passed:
            maximum = self.maximum['cleaner']
            maximum['incomplete'] = sorted(set(maximum['incomplete']) |
                                           {'cleaner-resolution-incomplete'})
        return {'passed': passed, 'target_interval_ms': 25, 'maximum_window_limit_ms': maximum_window_limit_ms,
                'max_window_ms': round(max_window_ms, 3), 'samples': self.cleaner_samples,
                'first_sample_ms': self.cleaner_first_ms, 'last_sample_ms': self.cleaner_last_ms,
                'cleaner_phase_ms': [begin, end], 'shared_adjacent_snapshot_history': True,
                'single_fine_history_owner': self.temp_context is not None,
                'timing_trace': self.cleaner_trace.report(begin, end) if self.cleaner_trace is not None else None,
                'profile_sampling': profile_sampling, 'owned_temp_ipc': owned_temp_ipc,
                'observed_file_hashes': list(self.cleaner_file_hashes.values()),
                'complete_transient_trace': False, 'writer_attribution': 'NOT_ESTABLISHED'}

    def reports(self, parent):
        result = {}
        for phase, owned in self.hosts.items():
            host = owned[0]
            changes = list(self.events[phase].values())
            endpoints, incomplete = owned_endpoint_evidence(
                host, self.before[phase], self.after[phase], changes)
            maximum = self.maximum[phase]
            maximum['incomplete'] = sorted(set(maximum['incomplete']) | incomplete)
            result[phase] = {
                'group': parent['group'], 'path': host.relative_to(ROOT).as_posix(),
                'scope': 'package-owned-child-startup', 'phase': phase,
                'pre_post': delta(self.before[phase], self.after[phase]),
                'observed_maximum': maximum, 'changes': changes,
                'endpoints': endpoints,
                'samples': self.cleaner_samples if phase == 'cleaner' else parent['samples'],
                'wrapper_intervals_utc_ms': parent['wrapper_intervals_utc_ms'],
                'phase_errors': list(parent['phase_errors']),
                'initial_inventory': sorted(self.before[phase][0]),
                'complete_transient_trace': False, 'writer_attribution': 'NOT_ESTABLISHED'
            }
        return result


def startup_boundary_map(record):
    # These rows come only from the parent's synchronous read-only
    # snapshots of its four owned roots. No arbitrary host file reads.
    rows = record.get('entries')
    if not isinstance(rows, list) or not 0 < len(rows) <= 12000:
        raise ValueError('Invalid startup boundary row count')
    result = {}
    for row in rows:
        scope, name, kind = row['scope'], row['relative_path'], row['kind']
        size, digest = row['size'], row['sha256']
        if (scope not in ('parent', *CHILD_STARTUP_PHASES) or not isinstance(name, str)
                or not name or (name != '.' and (':' in name or '\\' in name or
                    any(part in ('', '.', '..') for part in name.split('/'))))
                or (scope, name) in result or kind not in ('file', 'directory')
                or type(row['birth_ticks']) is not int or type(row['mtime_ticks']) is not int
                or row['birth_ticks'] <= 0 or row['mtime_ticks'] <= 0
                or (kind == 'directory' and (size is not None or digest is not None))
                or (kind == 'file' and (type(size) is not int or not 0 <= size <= JIT_LIMIT
                                       or not isinstance(digest, str)
                                       or not re.fullmatch(r'[0-9a-f]{64}', digest)))):
            raise ValueError('Invalid or duplicate startup boundary entry')
        result[scope, name] = (kind, size, row['birth_ticks'], row['mtime_ticks'], digest)
    for scope in ('parent', *CHILD_STARTUP_PHASES):
        if result.get((scope, '.'), (None,))[0] != 'directory':
            raise ValueError('Missing owned startup boundary root')
    return result


class StartupBoundaryEvidenceError(ValueError):
    """An incomplete owned-startup report cannot supply boundary evidence."""


def startup_boundary_error_reason(error):
    if isinstance(error, KeyError):
        return 'startup-boundary-missing-field:' + str(error.args[0])
    return str(error) if isinstance(error, ValueError) else type(error).__name__


def startup_sample_map(states):
    # Exact endpoint metadata from the independent periodic observer.
    # Files at a boundary are disallowed by the existing actual directory
    # gate; retain their SHA evidence in the original reports rather than
    # silently claiming a matching digest.
    result = {}
    for scope, (entries, incomplete) in states.items():
        if incomplete:
            raise StartupBoundaryEvidenceError('startup-endpoint-incomplete:' + scope + ':' +
                                               ','.join(sorted(incomplete)))
        if any(row[0] != 'directory' or row[-2] is None
               or row[-2] % 100 or row[-1] % 100 for row in entries.values()):
            raise StartupBoundaryEvidenceError('startup-endpoint-invalid:' + scope)
        for name, row in entries.items():
            result[scope, name] = ('directory', None,
                                   row[-2] // 100 + 621355968000000000,
                                   row[-1] // 100 + 621355968000000000, None)
    return result


def record_startup_boundaries(report, initial, final):
    # Preserve only endpoints that were really converted. A failed final
    # sample must not be replaced by an empty or earlier snapshot.
    for key in ('startup_initial', 'startup_final', 'startup_boundary_error'):
        report.pop(key, None)
    stage = 'startup_initial'
    try:
        report[stage] = startup_sample_map(initial)
        stage = 'startup_final'
        report[stage] = startup_sample_map(final)
        stage = 'startup_boundaries'
        startup_boundary_sequence(report)
    except (KeyError, TypeError, ValueError, IndexError) as error:
        report['startup_boundary_error'] = stage + ':' + startup_boundary_error_reason(error)
        return False
    return True


def startup_boundary_sequence(report):
    # Consumers must not lose the original rejection when an endpoint was
    # never assigned. Successful reports keep their exact original maps.
    if 'startup_boundary_error' in report:
        reason = report['startup_boundary_error']
        raise StartupBoundaryEvidenceError(reason if isinstance(reason, str) and reason
                                           else 'startup-boundary-invalid-error-state')
    for key in ('startup_initial', 'startup_final'):
        if key not in report:
            raise StartupBoundaryEvidenceError('startup-boundary-missing:' + key)
        if not isinstance(report[key], dict) or not report[key]:
            raise StartupBoundaryEvidenceError('startup-boundary-invalid:' + key)
    try:
        return _startup_boundary_sequence(report)
    except KeyError as error:
        raise StartupBoundaryEvidenceError(startup_boundary_error_reason(error)) from error


def _startup_boundary_sequence(report):
    records = report['startup_boundaries']
    markers = report['startup_phase_markers']
    expected = [(phase, side) for phase in CHILD_STARTUP_PHASES for side in ('before', 'after')]
    if (len(records) != 6 or [(r['phase'], r['side']) for r in records] != expected
            or tuple(name for name, _ in markers) != STARTUP_MARKERS):
        raise ValueError('Incomplete startup boundary sequence')
    stamps = dict(markers)
    maps = [startup_boundary_map(r) for r in records]
    previous = report['startup_started_ms']
    for record in records:
        start, end = record['started_ms'], record['ended_ms']
        stamp = stamps[record['phase'] + ('-begin' if record['side'] == 'before' else '-end')]
        if (type(start) is not int or type(end) is not int or
                not previous <= start <= end <= report['startup_ended_ms']
                or (record['side'] == 'before' and end > stamp)
                or (record['side'] == 'after' and start < stamp)):
            raise ValueError('Startup boundary time order invalid')
        previous = end
    # Initial/final observer endpoints plus all six synchronous snapshots.
    # Compare every scope in every stage, including gaps and cleanup.
    return [report['startup_initial'], *maps, report['startup_final']]


def startup_boundary_counts(before, after):
    result = Counter()
    for key in before.keys() | after.keys():
        a, b = before.get(key), after.get(key)
        if a == b:
            continue
        if a is None:
            kind = 'added'
        elif b is None:
            kind = 'removed'
        elif a[0] != b[0]:
            kind = 'type-changed'
        elif a[2] != b[2]:
            kind = 'identity-changed'
        elif a[1] != b[1]:
            kind = 'size-changed'
        elif a[4] != b[4]:
            kind = 'content-changed'
        else:
            kind = 'mtime-changed'
        result[(*key, kind, a[0] if a else None, b[0] if b else None,
                a[1] if a else None, b[1] if b else None)] += 1
    return result


def child_startup_comparison(control, actual, temp_context=None, same_environment=False):
    # Apply the ORIGINAL comparator separately to the parent and each
    # physical child root. No scope may borrow another scope's count.
    scopes = ('parent', *CHILD_STARTUP_PHASES)
    c_reports = {'parent': control, **control['child_startup']}
    a_reports = {'parent': actual, **actual['child_startup']}
    if (set(c_reports) != set(scopes) or set(a_reports) != set(scopes) or
            len({r['path'] for r in (*c_reports.values(), *a_reports.values())}) != 8):
        raise ValueError('Startup scope identities are not independent')
    comparisons = {scope: smoke_comparison(c_reports[scope], a_reports[scope])
                   for scope in scopes if scope != 'cleaner' or temp_context is None}
    matched_temp_paths = set()
    if temp_context is not None:
        compared = temp_context.compare(actual, control, same_environment)
        comparisons['cleaner'] = compared
        if compared['passed']:
            matched_temp_paths = {
                pair['actual_path'] for group in compared['matched_lifecycles']
                for pair in group['one_to_one']}
    def exact_matched_temp(scope, name):
        return (scope == 'cleaner' and name in matched_temp_paths
                and load_temp_contract().temp_file_name(name))

    def all_counts(reports):
        counts = Counter()
        for scope, report in reports.items():
            for row in report['changes']:
                counts[(scope, *smoke_signature(row))] += len(row['windows_utc_ms'])
        return counts

    a_counts, c_counts = all_counts(a_reports), all_counts(c_reports)
    raw_aggregate_excess = [{'signature': key, 'actual_count': n, 'control_count': c_counts[key],
                             'excess_count': n - c_counts[key]} for key, n in a_counts.items()
                            if n > c_counts[key] and not exact_matched_temp(key[0], key[1])]
    resolved_directory = []
    if temp_context is not None and compared['passed']:
        # Only the SAME exact Temp directory signature, already proved
        # against both complete raw notification and sampled tick chains.
        for item in raw_aggregate_excess:
            key = item['signature']
            if (key == ('cleaner', 'Temp', 'mtime-changed', 'directory', 'directory', None, None)
                    and any(row['source'] == 'directory_counts' and tuple(row['signature']) == key[1:]
                            and row['actual'] == item['actual_count']
                            and row['control'] == item['control_count']
                            for row in compared['resolved_directory_excess'])):
                resolved_directory.append(item)
    aggregate_excess = [row for row in raw_aggregate_excess if row not in resolved_directory]
    # Preserve the original 256 observation bound over the complete set,
    # not 256 per child. Every existing per-root bound remains enforced.
    complete = sum(a_counts.values()) <= 256 and sum(c_counts.values()) <= 256
    boundary_excess, boundary_unexpected, boundary_errors = [], [], []
    boundary_role = 'actual'
    try:
        a_seq = startup_boundary_sequence(actual)
        boundary_role = 'control'
        c_seq = startup_boundary_sequence(control)
        # Boundary observations are an independent check, not extra
        # allowance. Every boundary transition must also be covered by
        # the retained periodic detail in that same scope.
        for group, sequence, observed in (('actual', a_seq, a_counts),
                                          ('control', c_seq, c_counts)):
            totals = Counter()
            for old, new in zip(sequence, sequence[1:]):
                totals.update(startup_boundary_counts(old, new))
            if sum(totals.values()) > 256:
                boundary_errors.append('boundary-detail-limit:' + group)
            for signature, n in totals.items():
                if n > observed[signature]:
                    boundary_errors.append('boundary-not-covered:' + group + ':' +
                                           signature[0] + ':' + signature[1] + ':' + signature[2])
        stage_names = ('before-first', 'first-wrapper', 'between-wrappers', 'second-wrapper',
                       'before-cleaner', 'cleaner', 'after-cleaner')
        for stage, a, b, c, d in zip(stage_names, a_seq, a_seq[1:], c_seq, c_seq[1:]):
            aa, cc = startup_boundary_counts(a, b), startup_boundary_counts(c, d)
            for key, n in aa.items():
                if n > cc[key]:
                    boundary_excess.append({'stage': stage, 'signature': key,
                                            'actual_count': n, 'control_count': cc[key]})
                scope, name, change, before_kind, after_kind, _, _ = key
                # The child profile scaffolds exist before observation.
                # No new nonroot child metadata/file or out-of-phase root
                # change is accepted, even if an idle run happens to match.
                allowed_name = 'Temp' if temp_context is not None and scope == 'cleaner' else '.'
                if (scope != 'parent' and (name != allowed_name or scope != stage or
                        change != 'mtime-changed' or before_kind != 'directory' or after_kind != 'directory')):
                    boundary_unexpected.append({'stage': stage, 'signature': key})
                if 'file' in (before_kind, after_kind):
                    boundary_unexpected.append({'stage': stage, 'signature': key})
            # A file observed at a boundary is not an unobserved temporary
            # control probe; no new exception even on the control side.
            if any(row[0] == 'file' for state in (a, b, c, d) for row in state.values()):
                boundary_errors.append('file-present-at-stage-boundary:' + stage)
        # Every observed child root change must occur in its own real phase
        # (including that phase's synchronous before/after read window).
        for phase in CHILD_STARTUP_PHASES:
            records = [r for r in actual['startup_boundaries'] if r['phase'] == phase]
            lo, hi = records[0]['started_ms'], records[1]['ended_ms']
            for row in a_reports[phase]['changes']:
                allowed_name = 'Temp' if temp_context is not None and phase == 'cleaner' else '.'
                allowed = (smoke_signature(row) == (allowed_name, 'mtime-changed', 'directory', 'directory', None, None)
                           or exact_matched_temp(phase, row['path']))
                if (not allowed or any(end < lo or begin > hi for begin, end in row['windows_utc_ms'])):
                    boundary_unexpected.append({'stage': phase, 'path': row['path'],
                                                'reason': 'nonroot-or-out-of-phase-observation'})
    except StartupBoundaryEvidenceError as error:
        boundary_errors.append(boundary_role + ':' + str(error))
    except (KeyError, TypeError, ValueError, IndexError) as error:
        boundary_errors.append(type(error).__name__)
    passed = (complete and all(row['passed'] for row in comparisons.values()) and
              not aggregate_excess and not boundary_excess and not boundary_unexpected and not boundary_errors)
    return {'passed': passed, 'scope_comparisons': comparisons,
            'aggregate_excess_observations': aggregate_excess,
            'raw_aggregate_excess_observations': raw_aggregate_excess,
            'proved_exact_temp_directory_reconciliation': resolved_directory,
            'aggregate_counts': {'actual': sum(a_counts.values()), 'control': sum(c_counts.values())},
            'boundary_excess': boundary_excess, 'boundary_unexpected': boundary_unexpected,
            'boundary_errors': boundary_errors, 'phase_trace_complete': complete and not boundary_errors
            and all(row['phase_trace_complete'] for row in comparisons.values()),
            'raw_reports_preserved': True, 'comparison_is_not_a_host_exception': True,
            'writer_attribution': 'NOT_ESTABLISHED'}


def create_cleaner_preview_fixture(root):
    # The single cleaner control exercises the exact shipped script and
    # helper, including both locks and real enumeration up to -WhatIf.
    # It is not another browser run, an artificially written mtime, a
    # modified source, or an additional count allowance.
    _, fixture, identity = browser_smoke_environment(root)
    try:
        sources = ('\u6e05\u7406\u7f13\u5b58.ps1', 'env.ps1', 'run-codex.ps1',
                   'tool/automation/portable-automation.ps1')
        source_hashes = {}
        for name in sources:
            source, target = root / name, fixture / name
            expected = checked_cache_path(source)
            _, digest = cache_digest(source, expected)
            data = source.read_bytes()
            if hashlib.sha256(data).digest() != digest or checked_cache_path(source) != expected:
                raise ValueError('Cleaner preview source changed during verified copy')
            target.parent.mkdir(parents=True, exist_ok=True)
            checked_smoke_directory(target.parent)
            with target.open('xb') as stream:
                stream.write(data)
            _, copied = cache_digest(target, checked_cache_path(target))
            if copied != digest:
                raise ValueError('Cleaner preview copy differs from exact ZIP source')
            source_hashes[name] = digest.hex()
        inputs = {'codex.exe': b'synthetic root marker; never executable',
                  '.codex-portable.instance.lock': b'',
                  '.codex-browser.instance.lock': b'',
                  'work/browser-smoke/smoke.png': b'synthetic preserved work',
                  'cache/browser/profile/state': b'synthetic browser profile',
                  'cache/browser/cache/entry': b'synthetic browser cache',
                  'cache/browser/crashes/entry': b'synthetic browser crash residue',
                  'cache/browser/downloads/entry': b'synthetic browser download',
                  'cache/browser/runtime/entry': b'synthetic browser runtime',
                  'tmp/process-build-synthetic/entry': b'synthetic compiler residue'}
        for name, data in inputs.items():
            target = fixture / name
            target.parent.mkdir(parents=True, exist_ok=True)
            checked_smoke_directory(target.parent)
            with target.open('xb') as stream:
                stream.write(data)
        verify_smoke_host(fixture, identity)
        print('R4_CLEANER_READONLY_INPUT=' + json.dumps({
            'path': fixture.relative_to(ROOT).as_posix(), 'source_sha256': source_hashes,
            'synthetic_only': True, 'preexisting_locks': 2,
            'real_whatif': True, 'created_before_sampling': True}, sort_keys=True), flush=True)
        return fixture, identity
    except Exception:
        primary = sys.exception()
        try:
            cleanup_smoke_host(fixture, identity)
        except Exception as error:
            note_cleanup_failure(primary, error, 'cleaner-preview-fixture')
        raise


def cleaner_preview_inventory(owned):
    # Ordinary owned input only. Hash every file at both stable endpoints
    # using the existing exact-file, single-link, read-only handle guard.
    state = smoke_observation(*owned)
    if state[1]:
        raise ValueError('Incomplete cleaner preview input inventory')
    hashes = {}
    for name, value in state[0].items():
        if value[0] == 'file':
            _, digest = cache_digest(owned[0] / name, value)
            hashes[name] = digest.hex()
    if smoke_observation(*owned) != state:
        raise ValueError('Cleaner preview input changed during inventory')
    return state, hashes


def cleaner_preview_proof(exits, markers, cleaner_report, input_unchanged, input_fingerprint=None):
    # Keep the existing whole-stage clock window, but prove that all
    # control cleaner observations came from its actual read-only child
    # BEFORE exit. The remaining parent wait cannot supply count credit.
    errors = []
    stamps = dict(markers)
    begin, end = stamps.get('cleaner-begin'), stamps.get('cleaner-end')
    exit_ms = exits[0] if len(exits) == 1 else None
    if (type(exit_ms) is not int or type(begin) is not int or type(end) is not int
            or not begin <= exit_ms <= end):
        errors.append('missing-or-invalid-readonly-exit')
    if not input_unchanged:
        errors.append('readonly-input-changed-or-incomplete')
    if input_fingerprint is not None:
        # The actual child EXIT, not the end of its later idle wait,
        # bounds the full same-input TEMP lifecycle assessment.
        proof = cleaner_report.get('temp_proof', {})
        if (not proof.get('passed') or proof.get('real_child_exit_ms') != exit_ms
                or proof.get('input_sha256') != input_fingerprint):
            errors.append('readonly-temp-or-input-proof-incomplete')
        return {'passed': not errors, 'errors': sorted(set(errors)),
                'actual_preview_exit_ms': exit_ms, 'cleaner_stage_ms': [begin, end],
                'observations': proof.get('periodic_total'),
                'input_unchanged': input_unchanged, 'input_fingerprint': input_fingerprint,
                'real_cleanup_replaced': False, 'writer_attribution': 'NOT_ESTABLISHED'}
    if any(cleaner_report[field][key] for field in ('pre_post', 'observed_maximum')
           for key in ('files_changed', 'removed', 'incomplete')):
        errors.append('readonly-startup-file-or-incomplete')
    count = 0
    for row in cleaner_report['changes']:
        windows, pairs = row['windows_utc_ms'], row.get('mtime_pairs_ns', [])
        count += len(windows)
        if (smoke_signature(row) != ('.', 'mtime-changed', 'directory', 'directory', None, None)
                or len(pairs) != len(windows) or not windows):
            errors.append('unexplained-readonly-startup-signature')
            continue
        for window, pair in zip(windows, pairs):
            if (len(window) != 2 or len(pair) != 2 or type(pair[1]) is not int
                    or begin is None or exit_ms is None
                    or not begin * 1000000 <= pair[1] < (exit_ms + 1) * 1000000
                    or window[1] < begin or window[0] > exit_ms):
                errors.append('readonly-event-outside-actual-child-window')
    if count > 256:
        errors.append('readonly-detail-limit')
    if cleaner_report.get('phase_errors') or any(
            cleaner_report[field]['directories_changed'] > int(bool(count))
            for field in ('pre_post', 'observed_maximum')):
        errors.append('readonly-observation-coverage-incomplete')
    return {'passed': not errors, 'errors': sorted(set(errors)),
            'actual_preview_exit_ms': exit_ms, 'cleaner_stage_ms': [begin, end],
            'observations': count, 'root_observations_before_exit': count if not errors else None,
            'input_unchanged': input_unchanged, 'real_cleanup_replaced': False,
            'writer_attribution': 'NOT_ESTABLISHED'}


def monitored(label, argv, roots, evidence, control, timeout=1200, temp_context=None):
    if label not in ('r4-safety', 'test_browser_smoke.ps1'):
        return monitored_group(label, argv, roots, evidence, control, timeout,
                               child_env=temp_context.base_env if temp_context is not None else None)
    shared_preview = None
    actual_input_fingerprint = None
    if temp_context is not None:
        if label != 'test_browser_smoke.ps1':
            raise ValueError('TEMP contract is restricted to real browser cleaner')
        _, preview, preview_id = browser_smoke_environment(ROOT, temp_context.base_env)
        shared_preview = (preview, preview_id)

    def isolated(group, command, budget):
        child_env, host, identity = browser_smoke_environment(ROOT)
        child_env['PORTABLE_BROWSER_ISOLATION_TRACE'] = '1'
        # Check in memory only: no inherited secrets or host path values
        # are printed. Compare the two complete child environments after
        # replacing their fresh owned path by a common symbolic value.
        normalized_env = {key: value.replace(str(host), '<owned-startup>')
                          for key, value in child_env.items()}
        try:
            verify_smoke_host(host, identity)
            print('R3_BROWSER_SMOKE_HOST_ENV=PASS scope=child-only path=' +
                  host.relative_to(ROOT).as_posix() + ' keys=7 fixture=separate group=' + group, flush=True)
            report = {}
            passed = monitored_group(group, command, roots, evidence, control, budget,
                                     child_env=child_env, smoke_host=(host, identity), smoke_report=report)
        finally:
            primary = sys.exception()
            try:
                cleanup_smoke_host(host, identity)
            except Exception as error:
                if not note_cleanup_failure(primary, error, group):
                    raise
        return passed, report, normalized_env

    def isolated_browser(group, command, budget):
        nonlocal actual_input_fingerprint
        base_env = temp_context.base_env if temp_context is not None else None
        child_env, host, identity = browser_smoke_environment(ROOT, base_env)
        children = {}
        preview_fixture = None
        try:
            for phase in CHILD_STARTUP_PHASES:
                _, directory, directory_id = browser_smoke_environment(ROOT, base_env)
                children[phase] = (directory, directory_id)
                (directory / 'AppData' / 'Roaming').mkdir(parents=True)
                if phase == 'cleaner' and temp_context is not None:
                    (directory / 'Temp').mkdir()
                    checked_smoke_directory(directory / 'Temp')
                verify_smoke_host(directory, directory_id)
                child_env[CHILD_STARTUP_KEYS[phase]] = str(directory)
            child_env['PORTABLE_BROWSER_ISOLATION_TRACE'] = '1'
            if temp_context is not None:
                child_env['PORTABLE_TEST_CLEANER_TEMP_CONTRACT'] = '1'
                child_env['PORTABLE_TEST_CLEANER_PREVIEW_ROOT'] = str(shared_preview[0])
                verify_smoke_host(*shared_preview)
            normalized_env = child_env.copy()
            for scope, owned in {'parent': (host, identity), **children}.items():
                normalized_env = {key: value.replace(str(owned[0]), '<owned-' + scope + '>')
                                  for key, value in normalized_env.items()}
            verify_smoke_host(host, identity)
            print('R4_BROWSER_CHILD_STARTUP_LAYOUT=' + json.dumps({
                'group': group, 'parent': host.relative_to(ROOT).as_posix(),
                'children': {phase: {'path': owned[0].relative_to(ROOT).as_posix(),
                                     'initial_inventory': sorted(CHILD_STARTUP_INITIAL | ({'Temp'} if phase == 'cleaner' and temp_context is not None else set()))}
                             for phase, owned in children.items()},
                'created_before_sampling': True, 'same_child_environment_keys': 7,
                'all_roots_observed_for_full_window': True}, sort_keys=True), flush=True)
            if group == 'control-winps-smoke-host':
                if temp_context is None:
                    preview_fixture = create_cleaner_preview_fixture(ROOT)
                    command = [*command, '-StartupCleanerFixture', preview_fixture[0]]
                else:
                    if not actual_input_fingerprint:
                        raise ValueError('Actual cleaner input fingerprint missing')
                    preview_fixture = shared_preview
                    command = [*command, '-StartupCleanerFixture', preview_fixture[0],
                               '-StartupCleanerInputFingerprint', actual_input_fingerprint]
            report = {}
            passed = monitored_group(group, command, roots, evidence, control, budget,
                                     child_env=child_env, smoke_host=(host, identity),
                                     smoke_report=report, child_startup_hosts=children,
                                     cleaner_preview_fixture=preview_fixture, temp_context=temp_context,
                                     cleaner_expected_fingerprint=actual_input_fingerprint)
            if temp_context is not None and group == 'test_browser_smoke.ps1':
                actual_input_fingerprint = report.get('child_startup', {}).get('cleaner', {}).get(
                    'temp_proof', {}).get('input_sha256')
        finally:
            primary = sys.exception()
            cleanup_failure = None
            if temp_context is not None and temp_context.active is not None:
                temp_context.close_active()
            # Same original ownership checks and cleanup routine for all
            # four independent roots; do not stop on the first secondary error.
            owned_roots = [*children.values(), (host, identity)]
            if preview_fixture is not None and temp_context is None:
                owned_roots.append(preview_fixture)
            for directory, directory_id in owned_roots:
                try:
                    cleanup_smoke_host(directory, directory_id)
                except Exception as error:
                    if not note_cleanup_failure(primary or cleanup_failure, error, group):
                        cleanup_failure = error
            if cleanup_failure is not None:
                raise cleanup_failure
        return passed, report, normalized_env

    # The real test runs exactly once. The subsequent no-work control uses
    # the same -File host, fresh environment and observed launch schedule.
    # No extra starts or repeated controls are used to raise the baseline.
    try:
        launch = isolated_browser if label == 'test_browser_smoke.ps1' else isolated
        actual_ok, actual, actual_env = launch(label, argv, timeout)
        schedule = actual.get('startup_schedule_ms')
        if schedule is None:
            print('R4_STARTUP_WINDOW=FAIL missing-real-schedule group=' + label, flush=True)
            return False
        idle_label = ('control-winps-r4-safety' if label == 'r4-safety' else 'control-winps-smoke-host')
        idle_command = [argv[0], '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File',
                        ROOT / 'tests/test_browser_smoke.ps1', '-StartupControlSchedule',
                        ','.join(map(str, schedule))]
        idle_ok, idle, idle_env = launch(idle_label, idle_command, min(1230, schedule[0] / 1000 + 30))
        timing = (release_cleaner_window_comparison(actual, idle,
                    maximum_window_limit_ms=load_temp_contract().OWNED_TEMP_WINDOW_NS // 1000000)
                  if label == 'test_browser_smoke.ps1' and temp_context is not None
                  else startup_window_comparison(actual, idle))
        if label == 'test_browser_smoke.ps1' and temp_context is not None:
            preparation = preview_schedule_proof(actual, idle)
            timing['preview_schedule'] = preparation
            timing['passed'] = timing['passed'] and preparation['passed']
            timing['errors'].extend('control:' + reason for reason in preparation['errors'])
        timing['same_normalized_startup_environment'] = actual_env == idle_env
        timing['passed'] = timing['passed'] and timing['same_normalized_startup_environment']
        print('R4_STARTUP_WINDOW=' + json.dumps({'group': label, **timing}, sort_keys=True), flush=True)
        comparison = (r4_startup_comparison(actual, idle) if label == 'r4-safety'
                      else child_startup_comparison(idle, actual, temp_context,
                                                    timing['same_normalized_startup_environment']))
        print(('R4_SAFETY_STARTUP_COMPARISON=' if label == 'r4-safety' else 'R3_SMOKE_HOST_COMPARISON=') +
              json.dumps(comparison, sort_keys=True), flush=True)
        passed = actual_ok and idle_ok and timing['passed'] and comparison['passed']
        print(('R4_SAFETY_STARTUP_GATE=' if label == 'r4-safety' else 'R3_SMOKE_HOST_GATE=') +
              ('PASS' if passed else 'FAIL'), flush=True)
        return passed
    finally:
        if shared_preview is not None:
            cleanup_smoke_host(*shared_preview)


def monitored_group(label, argv, roots, evidence, control, timeout, child_env=None, smoke_host=None,
                    smoke_report=None, child_startup_hosts=None, cleaner_preview_fixture=None,
                    temp_context=None, cleaner_expected_fingerprint=None):
    evidence.begin_group()
    host_monitor = load_temp_contract().HostEvidence(roots) if temp_context is not None else None
    before = ({label: host_monitor.previous[rep] for label, rep in host_monitor.aliases.items()}
              if host_monitor is not None else observe(roots))
    cache_before = (sample_public_caches(roots['PowerShell'], before['PowerShell'])
                    if label in JIT_GROUPS | STRICT_STARTUP_GROUPS else None)
    maximum = {name: {'files_changed': 0, 'directories_changed': 0, 'removed': 0, 'incomplete': []} for name in roots}
    smoke_previous_ms = time.time_ns() // 1_000_000
    smoke_before = smoke_observation(*smoke_host) if smoke_host is not None else None
    smoke_maximum = {'files_changed': 0, 'directories_changed': 0, 'removed': 0, 'incomplete': []}
    smoke_events = {}
    smoke_after = smoke_before
    phase_markers, phase_errors = [], []
    startup_boundaries = [] if child_startup_hosts is not None else None
    preview_exits = [] if cleaner_preview_fixture is not None else None
    preview_reader = (load_temp_contract().fixture_inventory if temp_context is not None
                      else cleaner_preview_inventory)
    preview_before = (preview_reader(cleaner_preview_fixture)
                      if cleaner_preview_fixture is not None else None)
    preview_fingerprint = None
    if temp_context is not None and preview_before is not None:
        preview_fingerprint = load_temp_contract().fixture_fingerprint(preview_before)
        if preview_fingerprint != cleaner_expected_fingerprint:
            raise ValueError('Read-only preview is not the actual cleaner input')
    preview_changed_paths, preview_incomplete = set(), set()
    cleaner_contract_records = {} if temp_context is not None else None
    temp_rows, temp_errors = [], []
    child_observer = (ChildStartupObservations(child_startup_hosts, temp_context)
                      if child_startup_hosts is not None else None)
    phase_reader = None
    phase_trace = label in ('test_browser_smoke.ps1', 'control-winps-smoke-host')
    idle_trace = label == 'control-winps-smoke-host'
    if smoke_before is not None and (set(smoke_before[0]) != {'.'} or smoke_before[1]):
        raise ValueError('Browser smoke host must start empty and completely observed')
    def measured(label, function, *args):
        if temp_context is not None and child_observer is not None:
            return temp_context.measure_work(label, function, *args)
        return function(*args)

    def sample():
        nonlocal smoke_after, smoke_previous_ms
        if smoke_host is not None:
            sample_start_ms = time.time_ns() // 1_000_000
            state = measured('parent-metadata', smoke_observation, *smoke_host)
            sample_end_ms = time.time_ns() // 1_000_000
            values = delta(smoke_before, state)
            if sample_start_ms < smoke_previous_ms or sample_end_ms < sample_start_ms:
                smoke_maximum['incomplete'] = sorted(set(smoke_maximum['incomplete']) | {'clock-reversed'})
            if not smoke_changes(smoke_after, state, smoke_events, (smoke_previous_ms, sample_end_ms)):
                smoke_maximum['incomplete'] = sorted(set(smoke_maximum['incomplete']) | {'change-detail-limit'})
            for key in ('files_changed', 'directories_changed', 'removed'):
                smoke_maximum[key] = max(smoke_maximum[key], values[key])
            smoke_maximum['incomplete'] = sorted(set(smoke_maximum['incomplete']) | set(values['incomplete']))
            smoke_after = state
            smoke_previous_ms = sample_start_ms
        if child_observer is not None:
            measured('wrapper-metadata', child_observer.sample)
        if preview_before is not None:
            observed, incomplete = measured('preview-metadata', smoke_observation, *cleaner_preview_fixture)
            initial = preview_before[0][0]
            preview_incomplete.update(incomplete)
            for name in sorted(initial.keys() | observed.keys()):
                if initial.get(name) == observed.get(name) or name in preview_changed_paths:
                    continue
                if len(preview_changed_paths) >= 256:
                    preview_incomplete.add('preview-input-detail-limit')
                    break
                preview_changed_paths.add(name)
        state = measured('host-metadata', host_monitor.sample) if host_monitor is not None else observe(roots)
        elapsed_ms = round((time.monotonic() - start) * 1000)
        root_alive = proc.poll() is None
        for name, initial in before.items():
            values = delta(initial, state[name])
            if any(values[k] for k in ('files_changed', 'directories_changed', 'removed')):
                evidence.record(name, initial, state[name], elapsed_ms, root_alive)
            for key in ('files_changed', 'directories_changed', 'removed'):
                maximum[name][key] = max(maximum[name][key], values[key])
            maximum[name]['incomplete'] = sorted(set(maximum[name]['incomplete']) | set(values['incomplete']))
        return state
    start = previous = time.monotonic()
    started_unix_ns = time.time_ns()
    count, gap = 0, 0.0
    print('R3_NATIVE_BEGIN=' + label, flush=True)
    if label in ('control-winps-r4-safety', 'control-winps-smoke-host'):
        child_env['PORTABLE_TEST_CONTROL_START_MS'] = str(started_unix_ns // 1_000_000)
    try:
        if child_observer is not None and temp_context is not None:
            child_observer.start_cleaner_sampling()
        launched_ns = time.monotonic_ns()
        proc = subprocess.Popen([str(x) for x in argv], cwd=ROOT, env=child_env, shell=False,
                                stdout=subprocess.PIPE if phase_trace else None)
    except BaseException:
        if child_observer is not None and temp_context is not None:
            child_observer.stop_cleaner_sampling()
            temp_context.close_active()
        raise
    completed = False
    try:
        if child_observer is not None and temp_context is None:
            child_observer.start_cleaner_sampling()
        if phase_trace:
            phase_reader = threading.Thread(target=read_smoke_stdout,
                                            args=(proc.stdout, phase_markers, phase_errors, idle_trace,
                                                  startup_boundaries, preview_exits, cleaner_contract_records), daemon=True)
            phase_reader.start()
        while proc.poll() is None:
            now = time.monotonic()
            if now - start > timeout:
                raise subprocess.TimeoutExpired(label, timeout)
            time.sleep(0.5)
            sample()
            count += 1
            now = time.monotonic()
            gap = max(gap, now - previous)
            previous = now
        completed = True
    finally:
        primary = sys.exception()
        try:
            if proc.poll() is None:
                subprocess.run([str(Path(os.environ['SystemRoot']) / 'System32/taskkill.exe'), '/PID', str(proc.pid), '/T', '/F'],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30, check=False)
                proc.wait(timeout=30)
            if phase_reader is not None:
                phase_reader.join(timeout=10)
                if phase_reader.is_alive():
                    phase_errors.append('phase-output-timeout')
            if child_observer is not None and temp_context is not None:
                try:
                    temp_rows, temp_errors = temp_context.close_active()
                    # Both dedicated streams remain under observation
                    # through the final broad host/preview scan. Stop
                    # requests take an immediate final bounded snapshot.
                    after = sample()
                    final_broad_ns = time.monotonic_ns()
                finally:
                    child_observer.stop_cleaner_sampling()
            else:
                if child_observer is not None:
                    child_observer.stop_cleaner_sampling()
                after = sample()
            observed_end_ms = time.time_ns() // 1_000_000
            count += 1
            gap = max(gap, time.monotonic() - previous)
            final = {name: delta(before[name], after[name]) for name in roots}
            raw_unresolved = any(any(row[k] for k in ('files_changed', 'directories_changed', 'removed', 'incomplete')) for row in maximum.values())
            unresolved = raw_unresolved
            host_report = host_monitor.report() if host_monitor is not None else None
            if host_report is not None:
                print('R4_RELEASE_HOST_EVIDENCE=' + json.dumps({'group': label, **host_report}, sort_keys=True), flush=True)
            if cache_before is not None:
                cache_after = sample_public_caches(roots['PowerShell'], after['PowerShell'])
                report, content_changed = cache_report(cache_before, cache_after, evidence)
                raw_unresolved = raw_unresolved or content_changed
                print('R3_PS_STARTUP_CACHE=' + json.dumps({'group': label, **report}, sort_keys=True), flush=True)
                if label in JIT_GROUPS:
                    baseline_report, unresolved = bounded_winps_baseline(
                        label, before, after, maximum, evidence, cache_before, cache_after,
                        control, completed and proc.returncode == 0, content_changed,
                        os.environ.get('RUNNER_ENVIRONMENT') == 'github-hosted')
                    print('R3_HOST_BASELINE=' + json.dumps({'group': label, **baseline_report}, sort_keys=True), flush=True)
                else:
                    # Extra endpoint reads give evidence only; no new host
                    # baseline allowance for the isolated r4/control groups.
                    unresolved = raw_unresolved or evidence.truncated
                    if os.environ.get('RUNNER_ENVIRONMENT') == 'github-hosted':
                        for name in JIT_NAMES:
                            a, b = cache_before[name], cache_after[name]
                            if (a[0], b[0]) not in (('not-observed', 'not-observed'),
                                                       ('compared-endpoint', 'compared-endpoint')) or a != b:
                                unresolved = True
            if host_report is not None:
                unresolved = unresolved or not host_report['passed']
            if smoke_host is not None:
                # The in-package wrapper directory is an additional observation,
                # not part of the host baseline exception. Keep both raw reports.
                schedule = startup_schedule(phase_markers, phase_errors, started_unix_ns // 1_000_000,
                                            observed_end_ms, phase_trace)
                endpoint_rows, endpoint_incomplete = owned_endpoint_evidence(
                    smoke_host[0], smoke_before, smoke_after, smoke_events.values())
                smoke_maximum['incomplete'] = sorted(set(smoke_maximum['incomplete']) | endpoint_incomplete)
                smoke_report.update({
                    'group': label, 'path': smoke_host[0].relative_to(ROOT).as_posix(),
                    'scope': 'package-owned-startup',
                    'startup_schedule_ms': schedule, 'endpoints': endpoint_rows,
                    'pre_post': delta(smoke_before, smoke_after), 'observed_maximum': smoke_maximum,
                    'changes': list(smoke_events.values()), 'samples': count,
                    'wrapper_intervals_utc_ms': wrapper_intervals(
                        phase_markers, phase_errors, started_unix_ns // 1_000_000,
                        observed_end_ms) if phase_trace else None,
                    'phase_errors': list(phase_errors),
                    'complete_transient_trace': False, 'writer_attribution': 'NOT_ESTABLISHED'
                })
                print('R3_SMOKE_HOST_METADATA=' + json.dumps(smoke_report, sort_keys=True), flush=True)
                if child_observer is not None:
                    resolution = child_observer.cleaner_resolution(phase_markers)
                    if temp_context is not None:
                        resolution = temp_context.sampling_diagnostics(
                            resolution, temp_rows, phase_markers, launched_ns, final_broad_ns,
                            cleaner_contract_records, idle_trace)
                    print('R4_CLEANER_SAMPLE_RESOLUTION=' + json.dumps(
                        {'group': label, **resolution}, sort_keys=True), flush=True)
                    unresolved = unresolved or not resolution['passed']
                    children = child_observer.reports(smoke_report)
                    if temp_context is not None:
                        cleaner = children['cleaner']
                        proof = temp_context.assess_cleaner(
                            temp_rows, [*temp_errors, *phase_errors, *sorted(temp_context.aux_errors)],
                            child_observer.before['cleaner'], child_observer.after['cleaner'],
                            cleaner['observed_maximum'], host_monitor.changed,
                            cleaner['changes'], phase_markers, cleaner_contract_records,
                            resolution, child_observer.cleaner_snapshot_issues)
                        cleaner['temp_proof'] = proof
                        unresolved = unresolved or not proof['passed']
                        print('R4_RELEASE_CLEANER_TEMP_CASE=' + json.dumps(
                            {'group': label, **proof}, sort_keys=True), flush=True)
                    for phase, report in children.items():
                        print('R4_BROWSER_CHILD_STARTUP_METADATA=' + json.dumps(report, sort_keys=True), flush=True)
                    smoke_report.update({'child_startup': children,
                                         'startup_boundaries': list(startup_boundaries),
                                         'startup_phase_markers': list(phase_markers),
                                         'startup_started_ms': started_unix_ns // 1_000_000,
                                         'startup_ended_ms': observed_end_ms})
                    if not record_startup_boundaries(smoke_report,
                            {'parent': smoke_before, **child_observer.before},
                            {'parent': smoke_after, **child_observer.after}):
                        unresolved = True
                        print('R4_BROWSER_STARTUP_BOUNDARY=FAIL group=' + label +
                              ' reason=' + smoke_report['startup_boundary_error'], flush=True)
                    else:
                        print('R4_BROWSER_STARTUP_BOUNDARY=PASS group=' + label + ' snapshots=6 scopes=4', flush=True)
                    unresolved = unresolved or any(report['observed_maximum']['incomplete'] or
                                                   report['pre_post']['incomplete'] for report in children.values())
                    if preview_before is not None:
                        if temp_context is not None:
                            smoke_report['preview_schedule_io'] = dict(cleaner_contract_records.get('io_work', {}))
                        try:
                            preview_after = preview_reader(cleaner_preview_fixture)
                            unchanged = (preview_after == preview_before and not preview_changed_paths
                                         and not preview_incomplete)
                            after_hashes = preview_after[1]
                        except (OSError, ValueError, CacheUnavailable):
                            unchanged, after_hashes = False, {}
                            preview_incomplete.add('preview-endpoint-hash-unavailable')
                        proof = cleaner_preview_proof(preview_exits, phase_markers, children['cleaner'],
                                                      unchanged, preview_fingerprint)
                        hash_evidence = ({'before_sha256': preview_before[1], 'after_sha256': after_hashes}
                                         if temp_context is None else {
                                             'before_fingerprint': preview_fingerprint,
                                             'after_fingerprint': load_temp_contract().fixture_fingerprint(preview_after)
                                                 if unchanged else None,
                                             'before_file_count': len(preview_before[1]),
                                             'after_file_count': len(after_hashes)})
                        print('R4_CLEANER_READONLY_PROOF=' + json.dumps({
                            **proof, **hash_evidence,
                            'observed_changed_paths': sorted(preview_changed_paths)[:256],
                            'input_incomplete': sorted(preview_incomplete)}, sort_keys=True), flush=True)
                        smoke_report['cleaner_readonly_proof'] = proof
                        unresolved = unresolved or not proof['passed']
                unresolved = unresolved or bool(smoke_maximum['incomplete']) or schedule is None or (
                    phase_trace and smoke_report['wrapper_intervals_utc_ms'] is None)
            gate_status = ('UNRESOLVED' if unresolved or not completed or proc.returncode != 0 else
                           'MATCHED_CURRENT_WINPS_BASELINE' if raw_unresolved else 'NO_DELTA_OBSERVED')
            print('R3_HOST_METADATA=' + json.dumps({'group': label, 'samples': count, 'max_sample_gap_sec': round(gap, 3),
                  'pre_post': final, 'observed_maximum': maximum, 'status': 'UNRESOLVED' if raw_unresolved else 'NO_DELTA_OBSERVED', 'gate_status': gate_status,
                  'attribution': 'NOT_ESTABLISHED', 'complete_transient_trace': False}, sort_keys=True), flush=True)
            print('R3_HOST_CHANGE_EVIDENCE=' + json.dumps({'group': label, 'started_unix_ns': started_unix_ns,
                  'root_process': {'pid': proc.pid, 'image': Path(argv[0]).name},
                  'elapsed_ms': round((time.monotonic() - start) * 1000), **evidence.result()}, sort_keys=True), flush=True)
        except Exception as error:
            if not note_cleanup_failure(primary, error, label + '-final-observation'):
                raise
    print('R3_NATIVE_EXIT=' + label + ' ' + str(proc.returncode), flush=True)
    return completed and proc.returncode == 0 and not unresolved


def winps_readonly_control(ps):
    # Current-run outer host baseline, shared by both entry points.
    return (WINPS_CONTROL, [ps, '-NoProfile', '-ExecutionPolicy', 'Bypass', '-Command',
                            '$null = Get-Item -LiteralPath .; Start-Sleep -Seconds 2'])


def browser_isolation_groups(ps, tests):
    # Keep the existing true-host read-only baseline. The isolated control
    # is now launched once from monitored() using the real current -File
    # phase schedule rather than a short, differently launched -Command.
    return [winps_readonly_control(ps),
            ('test_browser_smoke.ps1', [ps, '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', tests / 'test_browser_smoke.ps1'])]

def run_groups(groups, temp_context=None):
    roots = temp_context.roots if temp_context is not None else host_roots()
    aliases = root_aliases(roots)
    evidence = ChangeEvidence(aliases)
    print('R3_HOST_ROOT_ALIASES=' + json.dumps(aliases, sort_keys=True), flush=True)
    # Host roots are derived from the unchanged parent's environment and
    # native profile API, before any owned child startup paths are created.
    # Do not silently treat a package-internal root as an external host.
    inside = sorted(label for label, path in roots.items()
                    if Path(os.path.abspath(path)).is_relative_to(ROOT))
    print('R4_ISOLATION_SCOPES=' + json.dumps({
        'host_root_labels': sorted(roots), 'package_internal_host_labels': inside,
        'owned_startup_observations_separate': True, 'host_roots_unchanged': True},
        sort_keys=True), flush=True)
    if inside:
        raise ValueError('Cannot distinguish actual host from package-internal environment')
    failures = []
    control = {}
    for label, argv in groups:
        try:
            # The old read-only host baseline retains its exact original
            # scope. The new independent shell TEMP is mandatory on both
            # real cleaner/preview browser groups, with no new host exception.
            group_roots = ({name: path for name, path in roots.items() if name != 'ShellNativeTEMP'}
                           if temp_context is not None and label == WINPS_CONTROL else roots)
            group_evidence = (ChangeEvidence(root_aliases(group_roots))
                              if group_roots is not roots else evidence)
            if not monitored(label, argv, group_roots, group_evidence, control,
                             timeout=30 if label.startswith('control-') else 1200, temp_context=temp_context):
                failures.append(label)
        except (OSError, subprocess.SubprocessError, ValueError) as error:
            print('R3_NATIVE_UNRESOLVED=' + label + ' ' + type(error).__name__, flush=True)
            for note in getattr(error, '__notes__', ()):
                if note.startswith('cleanup='):
                    print('R3_NATIVE_PRIMARY_RETAINED=' + label + ' ' + note, flush=True)
            failures.append(label)
    return failures


def startup_boundary_state_self_tests(fa, fc, a, c):
    # Use the existing complete timing/scope fixtures; only their failure
    # state is varied. The over-limit reason is from run 47514458437 attempt 2,
    # job 145664780963 L1102/L1106. Never claim a reconstructed endpoint.
    from copy import deepcopy
    epoch = 621355968000000000
    def states(endpoint):
        result = {}
        for index, ((scope, name), row) in enumerate(endpoint.items(), 1):
            result.setdefault(scope, ({}, set()))[0][name] = (
                'directory', 1, index, (row[2] - epoch) * 100, (row[3] - epoch) * 100)
        return result
    cases = 0
    def check(ok, label):
        nonlocal cases
        if not ok:
            raise ValueError('Startup boundary state self-test failed: ' + label)
        cases += 1
    for report in (fa, fc, a, c):
        copy = deepcopy(report)
        check(record_startup_boundaries(copy, states(report['startup_initial']),
                                        states(report['startup_final'])) and copy == report,
              'complete-endpoints-unchanged')
    check(release_cleaner_window_comparison(fa, fc)['passed'] and
          child_startup_comparison(c, a)['passed'], 'complete-consumers')
    def rejected(role, formal, scoped, reason):
        before = deepcopy((formal, scoped, fa, fc, a, c))
        timing = release_cleaner_window_comparison(formal, fc) if role == 'actual' else (
            release_cleaner_window_comparison(fa, formal))
        scopes = child_startup_comparison(c, scoped) if role == 'actual' else (
            child_startup_comparison(scoped, a))
        check(not timing['passed'] and not scopes['passed'] and not scopes['phase_trace_complete']
              and role + ':' + reason in timing['errors']
              and role + ':' + reason in scopes['boundary_errors']
              and (formal, scoped, fa, fc, a, c) == before, role + ':' + reason)
    for role, formal0, scoped0 in (('actual', fa, a), ('control', fc, c)):
        for key in ('startup_initial', 'startup_final'):
            formal, scoped = deepcopy(formal0), deepcopy(scoped0)
            for report in (formal, scoped):
                del report[key]
            rejected(role, formal, scoped, 'startup-boundary-missing:' + key)
            for report in (formal, scoped):
                report[key] = None
            rejected(role, formal, scoped, 'startup-boundary-invalid:' + key)
            for report in (formal, scoped):
                report[key] = {}
            rejected(role, formal, scoped, 'startup-boundary-invalid:' + key)
        formal, scoped = deepcopy(formal0), deepcopy(scoped0)
        for report in (formal, scoped):
            del report['startup_boundaries'][0]['entries'][0]['sha256']
        rejected(role, formal, scoped, 'startup-boundary-missing-field:sha256')
        for stage in ('startup_initial', 'startup_final'):
            formal, scoped = deepcopy(formal0), deepcopy(scoped0)
            reason = stage + ':startup-endpoint-incomplete:cleaner:temp-ipc-sampling-over-limit'
            for report in (formal, scoped):
                initial, final = states(report['startup_initial']), states(report['startup_final'])
                (initial if stage == 'startup_initial' else final)['cleaner'][1].add(
                    'temp-ipc-sampling-over-limit')
                check(not record_startup_boundaries(report, initial, final)
                      and stage not in report and 'startup_final' not in report
                      and report['startup_boundary_error'] == reason
                      and ('startup_initial' in report) == (stage == 'startup_final'),
                      'producer-' + role + '-' + stage)
            rejected(role, formal, scoped, reason)
            # Even if a later consumer happens to have an endpoint map,
            # known failed evidence must not become a successful report.
            for report, original in ((formal, formal0), (scoped, scoped0)):
                report['startup_initial'] = deepcopy(original['startup_initial'])
                report['startup_final'] = deepcopy(original['startup_final'])
            rejected(role, formal, scoped, reason)
    print('R4_STARTUP_BOUNDARY_STATE_SELF_TEST=PASS cases=' + str(cases), flush=True)
    return cases


def self_test():
    from copy import deepcopy
    root = {'path': '.', 'change': 'mtime-changed', 'before': 'directory', 'after': 'directory',
            'before_size': None, 'size': None, 'windows_utc_ms': [[1, 2]]}
    def report(group, letter, windows):
        row = deepcopy(root)
        row['windows_utc_ms'] = windows
        delta = {'files_changed': 0, 'directories_changed': 1, 'removed': 0, 'incomplete': []}
        return {'group': group, 'path': 'tmp/smoke-host-' + letter * 32,
                'changes': [row], 'pre_post': deepcopy(delta), 'observed_maximum': deepcopy(delta),
                'phase_errors': [], 'wrapper_intervals_utc_ms': None if letter == 'a' else
                {'first-wrapper': [10, 20], 'second-wrapper': [30, 40]}}
    control = report('control-winps-smoke-host', 'a', [[1, 2]])
    actual = report('test_browser_smoke.ps1', 'b', [[11, 12]])
    cases = 0
    def check(label, c, a, expected):
        nonlocal cases
        before = deepcopy((c, a))
        result = smoke_comparison(c, a)
        if result['passed'] != expected or (c, a) != before:
            raise ValueError('Browser isolation self-test failed: ' + label)
        cases += 1
        return result
    check('equal-count-owned-root-overlap', control, actual, True)
    twice = deepcopy(actual)
    twice['changes'][0]['windows_utc_ms'].append([41, 42])
    result = check('extra-observation-after-wrapper', control, twice, False)
    if (result['excess_observations'][0]['control_count'], result['excess_observations'][0]['actual_count'],
            result['excess_observations'][0]['excess_count']) != (1, 2, 1) or result['matched_owned_root_mtime_overlap']:
        raise ValueError('Extra observation did not survive root mtime exception')
    doubled = deepcopy(control)
    doubled['changes'][0]['windows_utc_ms'].append([3, 4])
    check('two-real-control-observations', doubled, twice, True)
    repeated = deepcopy(actual)
    repeated['changes'].append(deepcopy(root))
    repeated['changes'][1]['windows_utc_ms'] = [[41, 42]]
    check('duplicate-signature-rows-still-count', control, repeated, False)
    unmatched = deepcopy(actual)
    unmatched['changes'][0]['path'] = 'other'
    check('unmatched-directory', control, unmatched, False)
    c, a = deepcopy(control), deepcopy(actual)
    c['changes'][0]['path'] = a['changes'][0]['path'] = 'AppData'
    check('matched-nonroot-wrapper-change', c, a, False)
    for change, before, after, old_size, size in (('size-changed', 'file', 'file', 10, 20),
            ('mtime-changed', 'file', 'file', 10, 10), ('type-changed', 'directory', 'file', None, 10),
            ('identity-changed', 'directory', 'directory', None, None)):
        c, a = deepcopy(control), deepcopy(actual)
        for item in (c, a):
            item['changes'][0].update(change=change, before=before, after=after, before_size=old_size, size=size)
        check('matched-' + change + '-' + after, c, a, False)
    missing = deepcopy(actual)
    missing['wrapper_intervals_utc_ms'] = None
    check('missing-markers', control, missing, False)
    incomplete = deepcopy(actual)
    incomplete['observed_maximum']['incomplete'] = ['change-detail-limit']
    check('incomplete-sample', control, incomplete, False)
    excessive = deepcopy(actual)
    excessive['changes'][0]['windows_utc_ms'] = [[11, 12]] * 257
    check('over-256', control, excessive, False)
    wrong_scope = deepcopy(actual)
    wrong_scope['path'] = 'Windows/TEMP'
    check('host-not-owned', control, wrong_scope, False)
    # Replay the observation shape of integration run 46932563353 L799/L842:
    # control root=5, actual root=4; AppData/Roaming=1 each, plus two complete
    # 60-byte control-only policy-probe pairs. Relative timestamps preserve
    # the original window ordering/overlap; no filesystem writes are mocked.
    c = report('control-winps-smoke-host', 'a',
               [[738, 1242], [1758, 2276], [2275, 2805], [4356, 4873], [6422, 6943]])
    a = report('test_browser_smoke.ps1', 'b',
               [[9059, 9563], [12148, 12666], [19971, 20490], [24669, 25206]])
    a['wrapper_intervals_utc_ms'] = {'first-wrapper': [12309, 18754], 'second-wrapper': [20116, 24795]}
    for item in (c, a):
        for path in ('AppData', 'AppData/Roaming'):
            item['changes'].append({'path': path, 'change': 'added', 'before': None, 'after': 'directory',
                                    'before_size': None, 'size': None,
                                    'windows_utc_ms': deepcopy(item['changes'][0]['windows_utc_ms'][:1])})
        for key in ('pre_post', 'observed_maximum'):
            item[key]['directories_changed'] = 3
    probes = []
    for path in ('__PSScriptPolicyTest_bypkoopt.yc5.psm1', '__PSScriptPolicyTest_khik1wd0.fkj.ps1'):
        probes.extend([
            {'path': path, 'change': 'added', 'before': None, 'after': 'file', 'before_size': None,
             'size': 60, 'windows_utc_ms': [[1758, 2276]]},
            {'path': path, 'change': 'removed', 'before': 'file', 'after': None, 'before_size': 60,
             'size': None, 'windows_utc_ms': [[2275, 2805]]},
        ])
    c['changes'].extend(deepcopy(probes))
    c['observed_maximum']['files_changed'] = 2
    result = check('control-only-policy-probes-with-matched-directory-metadata', c, a, True)
    if (result['control_only'] != probes or result['wrapper_only'] or result['excess_observations']
            or len(result['matched_owned_root_mtime_overlap']) != 1
            or not result['phase_trace_complete'] or not result['raw_reports_preserved']
            or [(row['actual_count'], row['control_count']) for row in result['observation_counts']]
            != [(4, 5), (1, 1), (1, 1)]):
        raise ValueError('Control-only probe replay lost original evidence or observation counts')
    for label, name, windows in (
            ('actual-only-probe-inside-wrapper', '__PSScriptPolicyTest_abcdefgh.ijk.ps1', [[13000, 13100], [13100, 13200]]),
            ('actual-only-probe-after-wrapper', '__PSScriptPolicyTest_abcdefgh.ijk.psm1', [[26000, 26100], [26100, 26200]]),
            ('actual-probe-even-with-matching-control-signature', probes[0]['path'], [[13000, 13100], [13100, 13200]])):
        bad = deepcopy(a)
        for probe, window in zip(probes[:2], windows):
            row = deepcopy(probe)
            row.update(path=name, windows_utc_ms=[window])
            bad['changes'].append(row)
        bad['observed_maximum']['files_changed'] = 1
        check(label, c, bad, False)
    for label, window in (('extra-root-inside-wrapper', [14000, 14100]),
                          ('extra-root-after-wrapper', [26000, 26100])):
        bad = deepcopy(a)
        bad['changes'][0]['windows_utc_ms'].extend([[11000, 11100], window])
        result = check(label, c, bad, False)
        if (len(result['excess_observations']) != 1 or result['excess_observations'][0]['excess_count'] != 1
                or result['matched_owned_root_mtime_overlap']):
            raise ValueError('Control-only probes expanded the real root observation allowance')
    bad = deepcopy(a)
    bad['changes'][1]['windows_utc_ms'] = [[13000, 13100]]
    check('matched-nonroot-wrapper-with-control-probes', c, bad, False)
    for label, change in (
            ('control-incomplete', lambda x: x['observed_maximum']['incomplete'].append('change-detail-limit')),
            ('control-truncated', lambda x: x['changes'][0].update(windows_utc_ms=[[1, 2]] * 257)),
            ('control-unpaired-probe', lambda x: x['changes'].pop()),
            ('control-persistent-file', lambda x: x['pre_post'].update(files_changed=1)),
            ('control-unexplained-file', lambda x: x['changes'][-1].update(path='other.ps1')),
            ('control-unexplained-file-count', lambda x: x['observed_maximum'].update(files_changed=3))):
        bad = deepcopy(c)
        change(bad)
        check(label, bad, a, False)
    for label, change in (
            ('actual-incomplete-with-control-probes', lambda x: x['pre_post']['incomplete'].append('enumeration')),
            ('actual-truncated-with-control-probes', lambda x: x['changes'][0].update(windows_utc_ms=[[11, 12]] * 257))):
        bad = deepcopy(a)
        change(bad)
        check(label, c, bad, False)
    # Exercise the exact outer host gate on both policies; no fake OS writes.
    # The hosted control may explain only the existing narrow signatures.
    host_before = {name: ({'.': ('directory', 7, 11, 13, 15)}, set())
                   for name in ('NativeTEMP', 'TEMP', 'TMP')}
    host_before['PowerShell'] = ({}, set())
    host_after = deepcopy(host_before)
    for name in TEMP_ROOTS:
        host_after[name][0]['.'] = ('directory', 7, 11, 13, 16)
    aliases = {name: 'NativeTEMP' if name in TEMP_ROOTS else name for name in host_before}
    current_control = {}

    def host_check(label, group, after, hosted, expected, *, incomplete=False,
                   truncated=False, finished=True, cache_changed=False):
        nonlocal cases
        maximum = {name: delta(host_before[name], after[name]) for name in host_before}
        evidence = ChangeEvidence(aliases)
        for name in host_before:
            evidence.record(name, host_before[name], after[name], 1, False)
        if incomplete:
            maximum['PowerShell']['incomplete'] = ['enumeration']
        evidence.truncated = truncated
        cache = {name: ('not-observed' if hosted else 'not-github-hosted', None, None)
                 for name in JIT_NAMES}
        _, failed = bounded_winps_baseline(
            group, host_before, after, maximum, evidence, cache, cache,
            current_control, finished, cache_changed, hosted)
        if (not failed) != expected:
            raise ValueError('Standalone host gate self-test failed: ' + label)
        cases += 1

    host_check('local-control-zero', WINPS_CONTROL, host_before, False, True)
    host_check('local-actual-zero', 'test_browser_smoke.ps1', host_before, False, True)
    host_check('local-unexplained-change', 'test_browser_smoke.ps1', host_after, False, False)
    host_check('local-incomplete-zero', 'test_browser_smoke.ps1', host_before, False, False, incomplete=True)
    host_check('local-truncated-zero', 'test_browser_smoke.ps1', host_before, False, False, truncated=True)
    host_check('local-failed-child-zero', 'test_browser_smoke.ps1', host_before, False, False, finished=False)
    host_check('hosted-without-control', 'test_browser_smoke.ps1', host_after, True, False)
    host_check('hosted-current-control', WINPS_CONTROL, host_after, True, True)
    host_check('hosted-current-match', 'test_browser_smoke.ps1', host_after, True, True)
    host_check('local-no-hosted-exception', 'test_browser_smoke.ps1', host_after, False, False)
    host_check('hosted-incomplete', 'test_browser_smoke.ps1', host_after, True, False, incomplete=True)
    host_check('hosted-content-change', 'test_browser_smoke.ps1', host_before, True, False, cache_changed=True)
    host_check('hosted-failed-control', WINPS_CONTROL, host_after, True, False, finished=False)
    host_check('hosted-failed-control-not-inherited', 'test_browser_smoke.ps1', host_after, True, False)

    c, a = deepcopy(control), deepcopy(actual)
    for report_item in (c, a):
        report_item['changes'] = []
        for key in ('pre_post', 'observed_maximum'):
            report_item[key]['directories_changed'] = 0
    check('complete-zero-isolated-smoke', c, a, True)
    a['pre_post']['incomplete'] = ['enumeration']
    check('incomplete-zero-isolated-smoke', c, a, False)
    if [label for label, _ in browser_isolation_groups(Path('powershell.exe'), Path('tests'))] != [
            WINPS_CONTROL, 'test_browser_smoke.ps1']:
        raise ValueError('Standalone must include its own true-host control and real smoke')
    cases += 1
    # New paired startup gates must reject extra events, incomplete windows
    # and timing mismatch without altering any existing comparator result.
    c, a = deepcopy(control), deepcopy(actual)
    c['group'], a['group'] = 'control-winps-r4-safety', 'r4-safety'
    if not r4_startup_comparison(a, c)['passed']:
        raise ValueError('Equal isolated r4 startup control rejected')
    a['changes'][0]['windows_utc_ms'].append([41, 42])
    if r4_startup_comparison(a, c)['passed']:
        raise ValueError('Extra r4 startup observation accepted')
    a = deepcopy(c)
    a['group'], a['path'] = 'r4-safety', 'tmp/smoke-host-' + 'b' * 32
    a['observed_maximum']['incomplete'] = ['enumeration']
    if r4_startup_comparison(a, c)['passed']:
        raise ValueError('Incomplete r4 startup observation accepted')
    a['observed_maximum']['incomplete'] = []
    a['observed_maximum']['directories_changed'] = 2
    if r4_startup_comparison(a, c)['passed']:
        raise ValueError('Uncovered r4 startup directory count accepted')
    cases += 4
    schedule = [54000, 5000, 12000, 15000, 22000, 23000, 49000]
    if not startup_window_comparison({'startup_schedule_ms': schedule},
                                     {'startup_schedule_ms': schedule})['passed']:
        raise ValueError('Equal timed -File control rejected')
    for bad in ([8600], [8600, 1000, 2000, 3000, 4000, 5000, 6000], None):
        if startup_window_comparison({'startup_schedule_ms': schedule},
                                     {'startup_schedule_ms': bad})['passed']:
            raise ValueError('Unmatched idle schedule accepted')
    cases += 4

    # Synthetic proof of the independent-scope and complete-stage gates.
    # These fixtures are metadata only: no filesystem mtime is ever written.
    def four_scope_report(group, start, offset):
        parent = report(group, 'a' if offset == 0 else 'b', [[start + 1, start + 2]])
        parent['path'] = 'tmp/smoke-host-' + format(offset + 1, '032x')
        intervals = {'first-wrapper': [start + 20, start + 30],
                     'second-wrapper': [start + 50, start + 60]}
        parent['wrapper_intervals_utc_ms'] = intervals
        parent['child_startup'] = {}
        parent['startup_started_ms'] = start
        parent['startup_ended_ms'] = start + 100
        parent['startup_phase_markers'] = []
        initial = {('parent', '.'): ('directory', None, 1, 1, None)}
        for index, phase in enumerate(CHILD_STARTUP_PHASES):
            child = report(group, 'b', [[start + 21 + 30 * index, start + 22 + 30 * index]])
            child['path'] = 'tmp/smoke-host-' + format(offset + index + 2, '032x')
            child['wrapper_intervals_utc_ms'] = intervals
            parent['child_startup'][phase] = child
            for name in CHILD_STARTUP_INITIAL:
                initial[phase, name] = ('directory', None, 1, 1, None)
        current = dict(initial)
        current['parent', '.'] = ('directory', None, 1, 2, None)
        parent['startup_initial'] = initial
        boundaries = []
        for index, phase in enumerate(CHILD_STARTUP_PHASES):
            begin, end = start + 20 + 30 * index, start + 30 + 30 * index
            parent['startup_phase_markers'] += [(phase + '-begin', begin), (phase + '-end', end)]
            for side, stamp in (('before', begin - 1), ('after', end + 1)):
                if side == 'after':
                    current[phase, '.'] = ('directory', None, 1, 2, None)
                entries = [{'scope': scope, 'relative_path': name, 'kind': value[0], 'size': value[1],
                            'birth_ticks': value[2], 'mtime_ticks': value[3], 'sha256': value[4]}
                           for (scope, name), value in current.items()]
                boundaries.append({'phase': phase, 'side': side, 'started_ms': stamp,
                                   'ended_ms': stamp, 'entries': entries})
        parent['startup_boundaries'] = boundaries
        parent['startup_final'] = current
        return parent
    # Replay the actual failed timing coordinates from 47248878731.
    # These are synthetic reports, not a replacement for the live
    # exact-checked ZIP invocation or for the original contract tests.
    def formal_window_report(group, started, offset, offsets, exit_offset):
        result = four_scope_report(group, started, offset)
        result['startup_schedule_ms'] = list(offsets)
        result['startup_ended_ms'] = started + offsets[0]
        result['startup_phase_markers'] = [
            (name, started + value) for name, value in zip(STARTUP_MARKERS, offsets[1:])]
        result['wrapper_intervals_utc_ms'] = {
            'first-wrapper': [started + offsets[1], started + offsets[2]],
            'second-wrapper': [started + offsets[3], started + offsets[4]]}
        for index, record in enumerate(result['startup_boundaries']):
            stamp = started + offsets[index + 1] + (-1 if index % 2 == 0 else 1)
            record['started_ms'] = record['ended_ms'] = stamp
        begin, end = started + offsets[5], started + offsets[6]
        exit_ms = started + exit_offset
        result['child_startup']['cleaner']['temp_proof'] = {
            'passed': True, 'reasons': [], 'real_child_exit_ms': exit_ms,
            'sampling': {'passed': True, 'cleaner_phase_ms': [begin, end],
                         'samples': 1000, 'first_sample_ms': started,
                         'last_sample_ms': started + offsets[0],
                         'max_window_ms': 92.086, 'target_interval_ms': 25,
                         'maximum_window_limit_ms': 150}}
        if group == 'control-winps-smoke-host':
            result['cleaner_readonly_proof'] = {
                'passed': True, 'errors': [], 'input_unchanged': True,
                'actual_preview_exit_ms': exit_ms, 'cleaner_stage_ms': [begin, end]}
        return result

    fa = formal_window_report('test_browser_smoke.ps1', 1000000, 10,
                              [65231, 3835, 10571, 12357, 17132, 40862, 60946], 60934)
    fc = formal_window_report('control-winps-smoke-host', 2000000, 0,
                              [65885, 4220, 10705, 12499, 17251, 45743, 64708], 64678)
    timing_cases = 0
    def formal_check(label, a, c, expected):
        nonlocal timing_cases
        before = deepcopy((a, c))
        result = release_cleaner_window_comparison(a, c)
        if result['passed'] != expected or (a, c) != before:
            raise ValueError('Formal cleaner timing self-test failed: ' + label)
        timing_cases += 1
        return result

    timing = formal_check('47248878731-real-phase-offsets-replay', fa, fc, True)
    if (timing['raw_absolute_offsets_passed'] or startup_window_comparison(fa, fc)['passed'] or
            timing['aligned_actual_ms'] != [65231, 3835, 10571, 12357, 17132, 0, 20084] or
            timing['aligned_idle_ms'] != [65885, 4220, 10705, 12499, 17251, 0, 18965]):
        raise ValueError('Original absolute gate or phase-local replay differs')
    timing_cases += 1
    faster = formal_window_report('control-winps-smoke-host', 2000000, 0,
                                  [65000, 4000, 10600, 12400, 17200, 42900, 62000], 61980)
    formal_check('same-phase-normal-speed-variation', fa, faster, True)
    bad = deepcopy(fc)
    bad['startup_phase_markers'].pop(4)
    formal_check('missing-cleaner-marker', fa, bad, False)
    bad = deepcopy(fc)
    bad['startup_phase_markers'].insert(4, bad['startup_phase_markers'][4])
    formal_check('duplicate-cleaner-marker', fa, bad, False)
    bad = deepcopy(fc)
    bad['startup_phase_markers'][4], bad['startup_phase_markers'][2] = (
        bad['startup_phase_markers'][2], bad['startup_phase_markers'][4])
    formal_check('wrong-stage-order', fa, bad, False)
    bad = deepcopy(fc)
    bad['startup_schedule_ms'][5] += 1
    formal_check('schedule-does-not-match-real-marker', fa, bad, False)
    bad = deepcopy(fc)
    bad['phase_errors'].append('invalid-startup-marker')
    formal_check('phase-parse-error', fa, bad, False)
    bad = deepcopy(fc)
    bad['startup_boundaries'].pop(4)
    formal_check('missing-cleaner-boundary', fa, bad, False)
    bad = deepcopy(fc)
    bad['startup_boundaries'][4]['phase'] = 'second-wrapper'
    formal_check('wrong-stage-boundary', fa, bad, False)
    bad = deepcopy(fc)
    bad['startup_boundaries'][4]['ended_ms'] += 2
    formal_check('boundary-crosses-phase-begin', fa, bad, False)
    bad = deepcopy(fc)
    bad['startup_boundaries'][5]['started_ms'] -= 2
    formal_check('boundary-before-phase-end', fa, bad, False)
    for label, change in (
            ('exit-after-phase', lambda proof: proof.update(real_child_exit_ms=2064709)),
            ('exit-before-phase', lambda proof: proof.update(real_child_exit_ms=2045742)),
            ('proof-failed', lambda proof: proof.update(passed=False, reasons=['outside-exact-temp'])),
            ('sample-wrong-stage', lambda proof: proof['sampling'].update(cleaner_phase_ms=[2012499, 2017251])),
            ('sample-gap', lambda proof: proof['sampling'].update(max_window_ms=150.001)),
            ('late-first-sample', lambda proof: proof['sampling'].update(first_sample_ms=2045744)),
            ('early-last-sample', lambda proof: proof['sampling'].update(last_sample_ms=2064707)),
            ('sample-incomplete', lambda proof: proof['sampling'].update(passed=False)),
            ('missing-sample', lambda proof: proof['sampling'].pop('samples'))):
        bad = deepcopy(fc)
        change(bad['child_startup']['cleaner']['temp_proof'])
        formal_check(label, fa, bad, False)
    bad = deepcopy(fc)
    bad['cleaner_readonly_proof']['actual_preview_exit_ms'] += 1
    formal_check('preview-exit-mismatch', fa, bad, False)
    bad = deepcopy(fc)
    bad['cleaner_readonly_proof']['input_unchanged'] = False
    formal_check('preview-input-changed', fa, bad, False)
    for label, offsets, exit_offset in (
            ('wrapper-absolute-limit-unchanged',
             [65885, 5500, 10705, 12499, 17251, 45743, 64708], 64678),
            ('total-absolute-limit-unchanged',
             [66732, 4220, 10705, 12499, 17251, 45743, 64708], 64678),
            ('cleaner-local-duration-limit-unchanged',
             [65885, 4220, 10705, 12499, 17251, 46000, 64000], 63970),
            ('real-child-over-90-seconds',
             [130000, 4220, 10705, 12499, 17251, 30000, 125000], 124999),
            ('whole-run-over-20-minutes',
             [1200001, 4220, 10705, 12499, 17251, 45743, 64708], 64678),
            ('cleaner-overlaps-second-wrapper',
             [65885, 4220, 10705, 12499, 17251, 17000, 37000], 36970)):
        bad = formal_window_report('control-winps-smoke-host', 2000000, 0,
                                   offsets, exit_offset)
        formal_check(label, fa, bad, False)
    # Scoped limit must travel through the producer and the formal consumer.
    # The legacy/default comparison and its 1500-ms phase tolerance stay fixed.
    owned_a, owned_c = deepcopy(fa), deepcopy(fc)
    for owned_report in (owned_a, owned_c):
        owned_report['child_startup']['cleaner']['temp_proof']['sampling'].update(
            maximum_window_limit_ms=500, max_window_ms=500)
    if (not release_cleaner_window_comparison(owned_a, owned_c, maximum_window_limit_ms=500)['passed']
            or release_cleaner_window_comparison(owned_a, owned_c)['passed']):
        raise ValueError('Scoped formal sample limit or legacy comparison changed')
    timing_cases += 2
    bad = deepcopy(owned_c)
    bad['child_startup']['cleaner']['temp_proof']['sampling']['max_window_ms'] = 500.001
    if release_cleaner_window_comparison(owned_a, bad, maximum_window_limit_ms=500)['passed']:
        raise ValueError('Over-limit owned formal sample accepted')
    timing_cases += 1
    bad = deepcopy(owned_c)
    bad['child_startup']['cleaner']['temp_proof']['sampling']['passed'] = False
    if release_cleaner_window_comparison(owned_a, bad, maximum_window_limit_ms=500)['passed']:
        raise ValueError('Incomplete owned formal sample accepted')
    timing_cases += 1
    bad = deepcopy(owned_c)
    bad['cleaner_readonly_proof']['input_unchanged'] = False
    if release_cleaner_window_comparison(owned_a, bad, maximum_window_limit_ms=500)['passed']:
        raise ValueError('Changed WhatIf input accepted under scoped limit')
    timing_cases += 1
    print('R4_FORMAL_CLEANER_TIMING_SELF_TEST=PASS cases=' + str(timing_cases), flush=True)
    cases += timing_cases

    # Real 47261873999 offsets/UTC ticks are replayed as evidence of the old
    # late preparation. The positive is synthetic scheduling, not a claim
    # that the corrected Windows pair has been run.
    preview_actual = {'startup_schedule_ms': [59140, 4240, 10123, 11503, 15536, 34182, 55867]}
    preview_anchor = 1796356325166
    preview_epoch = 621355968000000000
    def ptick(ms):
        return preview_epoch + ms * 10000
    preview_plan_start = preview_anchor + preview_actual['startup_schedule_ms'][5]
    preview_plan_end = preview_anchor + preview_actual['startup_schedule_ms'][6]
    old_preview = {
        'startup_started_ms': preview_anchor,
        'startup_phase_markers': list(zip(STARTUP_MARKERS, [
            1796356329774, 1796356335418, 1796356336784,
            1796356340819, 1796356363165, 1796356381040])),
        'startup_boundaries': [{}, {}, {}, {'ended_ms': 1796356340906},
                               {'started_ms': 1796356363088, 'ended_ms': 1796356363164}, {}],
        'child_startup': {'cleaner': {'temp_proof': {'real_child_exit_ms': 1796356377992}}},
        'preview_schedule_io': {'preview-tree-verify': [639319531593836833, 639319531630566359]},
    }
    preparation_cases = 0
    def preview_check(a, c, passed, reason=None):
        nonlocal preparation_cases
        before = deepcopy((a, c))
        result = preview_schedule_proof(a, c)
        if (result['passed'] is not passed or (a, c) != before
                or (reason is not None and reason not in result['errors'])):
            raise ValueError('Preview schedule self-test failed: ' + str(result))
        preparation_cases += 1
    preview_check(preview_actual, old_preview, False, 'missing-or-extra-preview-preparation-evidence')
    late = deepcopy(old_preview)
    late['preview_schedule_io']['preview-launch-verify'] = [ptick(1796356363058), ptick(1796356363070)]
    preview_check(preview_actual, late, False, 'preview-preparation-outside-original-idle-gap')
    good = deepcopy(old_preview)
    good['startup_phase_markers'][-2] = ('cleaner-begin', preview_plan_start + 200)
    good['startup_phase_markers'][-1] = ('cleaner-end', preview_plan_end + 7)
    good['startup_boundaries'][4] = {'started_ms': preview_plan_start + 100,
                                     'ended_ms': preview_plan_start + 199}
    good['child_startup']['cleaner']['temp_proof']['real_child_exit_ms'] = preview_plan_end - 3000
    good['preview_schedule_io'] = {
        'preview-tree-verify': [ptick(1796356340907), ptick(1796356344700)],
        'preview-launch-verify': [ptick(preview_plan_start), ptick(preview_plan_start + 40)]}
    preview_check(preview_actual, good, True)
    for reason, mutate in (
            ('preview-preparation-outside-original-idle-gap',
             lambda r: r['preview_schedule_io']['preview-tree-verify'].__setitem__(1, ptick(preview_plan_start) + 1)),
            ('preview-preparation-outside-original-idle-gap',
             lambda r: r['preview_schedule_io']['preview-tree-verify'].__setitem__(0, ptick(1796356340905))),
            ('preview-near-launch-check-outside-boundary',
             lambda r: r['preview_schedule_io']['preview-launch-verify'].__setitem__(0, ptick(preview_plan_start) - 1)),
            ('preview-near-launch-check-outside-boundary',
             lambda r: r['preview_schedule_io']['preview-launch-verify'].__setitem__(1, ptick(preview_plan_start + 101))),
            ('preview-start-outside-original-window',
             lambda r: r['startup_phase_markers'].__setitem__(-2, ('cleaner-begin', preview_plan_start + 1501))),
            ('real-preview-child-over-original-deadline',
             lambda r: r['child_startup']['cleaner']['temp_proof'].update(real_child_exit_ms=preview_plan_end + 1)),
            ('preview-end-outside-original-window',
             lambda r: r['startup_phase_markers'].__setitem__(-1, ('cleaner-end', preview_plan_end + 1501))),
            ('preview-end-outside-original-window',
             lambda r: r['startup_phase_markers'].__setitem__(-1, ('cleaner-end', preview_plan_end - 1))),
            ('invalid-preview-preparation-ticks',
             lambda r: r['preview_schedule_io']['preview-tree-verify'].__setitem__(0, True)),
            ('missing-or-extra-preview-preparation-evidence',
             lambda r: r['preview_schedule_io'].update(extra=[0, 1]))):
        bad = deepcopy(good)
        mutate(bad)
        preview_check(preview_actual, bad, False, reason)
    print('R4_PREVIEW_SCHEDULE_SELF_TEST=PASS cases=' + str(preparation_cases), flush=True)
    cases += preparation_cases

    c = four_scope_report('control-winps-smoke-host', 1000, 0)
    a = four_scope_report('test_browser_smoke.ps1', 2000, 10)
    def scope_check(label, c, a, expected):
        nonlocal cases
        before = deepcopy((c, a))
        result = child_startup_comparison(c, a)
        if result['passed'] != expected or (c, a) != before:
            raise ValueError('Child startup self-test failed: ' + label)
        cases += 1
        return result
    scope_check('all-four-matched', c, a, True)
    bad, extra_control = deepcopy(a), deepcopy(c)
    bad['child_startup']['first-wrapper']['changes'][0]['windows_utc_ms'].append([2023, 2024])
    extra_control['child_startup']['cleaner']['changes'][0]['windows_utc_ms'].append([1083, 1084])
    result = scope_check('no-cross-scope-count-borrowing', extra_control, bad, False)
    if len(result['aggregate_excess_observations']) != 1:
        raise ValueError('Independent child excess was lost')
    bad = deepcopy(a)
    bad['child_startup']['first-wrapper']['changes'][0]['windows_utc_ms'] = [[2095, 2096]]
    scope_check('out-of-phase-root-event', c, bad, False)
    bad = deepcopy(a)
    bad['startup_boundaries'].pop(2)
    scope_check('missing-boundary', c, bad, False)
    bad = deepcopy(a)
    bad['startup_boundaries'][0]['entries'].append(deepcopy(bad['startup_boundaries'][0]['entries'][0]))
    scope_check('duplicate-boundary-path', c, bad, False)
    bad = deepcopy(a)
    bad['startup_boundaries'][1]['entries'].append(
        {'scope': 'first-wrapper', 'relative_path': 'unexpected.txt', 'kind': 'file',
         'size': 1, 'birth_ticks': 1, 'mtime_ticks': 1, 'sha256': '0' * 64})
    scope_check('boundary-only-file-not-hidden', c, bad, False)
    bad = deepcopy(a)
    bad['startup_boundaries'][4]['entries'][0]['mtime_ticks'] = 9
    scope_check('unmatched-stage-endpoint', c, bad, False)
    bad = deepcopy(a)
    bad['child_startup']['second-wrapper']['observed_maximum']['incomplete'] = ['enumeration']
    scope_check('child-sample-incomplete', c, bad, False)
    missing_a, missing_c = deepcopy(a), deepcopy(c)
    for x in (missing_a, missing_c):
        row = x['child_startup']['cleaner']
        row['changes'] = []
        row['observed_maximum']['directories_changed'] = 0
        row['pre_post']['directories_changed'] = 0
    scope_check('boundary-observation-cannot-replace-periodic-detail', missing_c, missing_a, False)
    large_a, large_c = deepcopy(a), deepcopy(c)
    for x in (large_a, large_c):
        for phase in CHILD_STARTUP_PHASES:
            rows = x['child_startup'][phase]['changes'][0]['windows_utc_ms']
            rows[:] = rows * 90
    scope_check('aggregate-detail-limit-still-256', large_c, large_a, False)
    # The one exact read-only control cannot borrow its later idle wait or
    # change the fixture to manufacture a matched count.
    readonly = deepcopy(c['child_startup']['cleaner'])
    readonly['changes'][0]['windows_utc_ms'] = [[1080, 1082], [1082, 1084]]
    readonly['changes'][0]['mtime_pairs_ns'] = [[1070000000, 1081000000],
                                               [1081000000, 1083000000]]
    marks = c['startup_phase_markers']
    if not cleaner_preview_proof([1084], marks, readonly, True)['passed']:
        raise ValueError('Exact read-only cleaner control rejected')
    if cleaner_preview_proof([1082], marks, readonly, True)['passed']:
        raise ValueError('Post-preview wait supplied an observation allowance')
    if cleaner_preview_proof([1084], marks, readonly, False)['passed']:
        raise ValueError('Changed read-only input accepted')
    if cleaner_preview_proof([], marks, readonly, True)['passed']:
        raise ValueError('Missing real preview result accepted')
    if cleaner_preview_proof([1084, 1084], marks, readonly, True)['passed']:
        raise ValueError('Duplicate preview exit accepted')
    for label, mutate in (
            ('incomplete', lambda row: row['observed_maximum']['incomplete'].append('limit')),
            ('unknown-file', lambda row: row['changes'][0].update(path='unexpected.ps1', after='file', size=60)),
            ('missing-mtime', lambda row: row['changes'][0].pop('mtime_pairs_ns')),
            ('missing-detail', lambda row: row['changes'].clear())):
        invalid = deepcopy(readonly)
        mutate(invalid)
        if cleaner_preview_proof([1084], marks, invalid, True)['passed']:
            raise ValueError('Invalid cleaner preview accepted: ' + label)
    cases += 9
    excess_cleaner = deepcopy(a)
    excess_cleaner['child_startup']['cleaner']['changes'][0]['windows_utc_ms'].append([2083, 2084])
    result = scope_check('cleaner-two-versus-one-still-fails', c, excess_cleaner, False)
    if result['aggregate_excess_observations'] != [{
            'signature': ('cleaner', '.', 'mtime-changed', 'directory', 'directory', None, None),
            'actual_count': 2, 'control_count': 1, 'excess_count': 1}]:
        raise ValueError('Cleaner exact 2/1 excess was lost')
    cases += startup_boundary_state_self_tests(fa, fc, a, c)
    # Validate the strengthened observer with synthetic metadata, not
    # artificial filesystem timestamps or a fabricated idle allowance.
    from unittest.mock import patch
    observer_globals = ChildStartupObservations.sample_phase.__globals__
    initial = {name: ('directory', 1, i + 1, 1, 100)
               for i, name in enumerate(sorted(CHILD_STARTUP_INITIAL))}
    first, second = dict(initial), dict(initial)
    first['.'] = (*initial['.'][:-1], 200)
    second['.'] = (*initial['.'][:-1], 300)
    # Both ordinary and dedicated calls are serialized through the same
    # history. Repeated equal metadata must never inflate either count.
    with patch.dict(observer_globals, {'smoke_observation': lambda *_: (initial, set())}):
        observed = ChildStartupObservations({'cleaner': (Path('synthetic'), None)})
    states = iter(((first, set()), (first, set()), (second, set()), (second, set())))
    with patch.dict(observer_globals, {'smoke_observation': lambda *_: next(states)}):
        for _ in range(4):
            observed.sample()
    changes = list(observed.events['cleaner'].values())
    if (len(changes) != 1 or changes[0]['mtime_pairs_ns'] != [[100, 200], [200, 300]]
            or len(changes[0]['windows_utc_ms']) != 2):
        raise ValueError('Shared adjacent cleaner history lost or duplicated a transition')
    cases += 1
    # Use metadata-only test values to cover each completeness boundary.
    observed.cleaner_first_ms, observed.cleaner_last_ms = 1000, 2000
    observed.cleaner_max_window_ns = 150000000
    marks = [('cleaner-begin', 1100), ('cleaner-end', 1900)]
    if not observed.cleaner_resolution(marks)['passed']:
        raise ValueError('Complete fine cleaner sample coverage rejected')
    cases += 1
    for field, value in (('cleaner_max_window_ns', 150000001),
                         ('cleaner_first_ms', 1101), ('cleaner_last_ms', 1899),
                         ('cleaner_samples', 1)):
        old_value = getattr(observed, field)
        setattr(observed, field, value)
        try:
            if observed.cleaner_resolution(marks)['passed']:
                raise ValueError('Incomplete fine cleaner sample coverage accepted: ' + field)
        finally:
            setattr(observed, field, old_value)
            observed.maximum['cleaner']['incomplete'] = []
        cases += 1
    with patch.dict(observer_globals, {'smoke_observation': lambda *_: (initial, {'enumeration'})}):
        observed.sample()
    if observed.cleaner_resolution(marks)['passed']:
        raise ValueError('Incomplete cleaner enumeration accepted')
    cases += 1
    print('BROWSER_ISOLATION_SELF_TEST=PASS cases=' + str(cases), flush=True)


def main():
    parser = argparse.ArgumentParser(description='Owned Windows browser isolation regression')
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--self-test', action='store_true')
    mode.add_argument('--owned-extraction', action='store_true',
                      help='Run real WinPS/Chromium only in an explicitly owned disposable extraction')
    args = parser.parse_args()
    self_test()
    if args.self_test:
        return 0
    if os.name != 'nt' or Path(sys.executable).absolute() != ROOT / 'tool/python/python.exe':
        raise SystemExit('Use the package Windows Python in the owned disposable extraction.')
    checked_smoke_directory(ROOT)
    ps = Path(os.environ['SystemRoot']) / 'System32/WindowsPowerShell/v1.0/powershell.exe'
    context = None
    if 'R4_RELEASE_CONTEXT_JSON' in os.environ:
        context = load_temp_contract().ReleaseContext(sys.modules[__name__])
    elif os.environ.get('GITHUB_ACTIONS') == 'true' and 'R4_RELEASE_WINPS_SHA256' in os.environ:
        raise SystemExit('Formal release browser entry requires the verified TEMP observation context.')
    try:
        if context is not None:
            context.setup()
            if ps != context.engine:
                raise ValueError('Formal browser engine differs from verified WinPS')
        failures = run_groups(browser_isolation_groups(ps, ROOT / 'tests'), context)
        if context is not None and not context.finish(failures):
            failures.append('release-cleaner-temp-contract')
        print('BROWSER_ISOLATION_FAILURES=' + json.dumps(failures), flush=True)
        return 1 if failures else 0
    finally:
        if context is not None:
            context.cleanup()


if __name__ == '__main__':
    raise SystemExit(main())
