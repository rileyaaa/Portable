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
            public = name if name == '.' or (label == 'PowerShell' and name == 'ModuleAnalysisCache') else None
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


def host_roots():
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
    return roots


def observe(roots):
    return {label: snapshot(p, exclude=ROOT) for label, p in roots.items()}


# Public JIT profile names from PowerShell ConsoleHost (v7.4.6) and
# Microsoft startup-cache documentation; not a claim about the old p2.
JIT_NAMES = ('StartupProfileData-Interactive', 'StartupProfileData-NonInteractive')
JIT_GROUPS = frozenset(('control-winps-readonly', 'npm-corepack-entries',
                        'test_launcher_smoke.ps1', 'test_browser_smoke.ps1'))
JIT_LIMIT = 8 * 1024 * 1024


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
                     'identity': identity, 'sha256_equal': content, 'observed_path_ids': matches})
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


def browser_smoke_environment(root):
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
    env = os.environ.copy()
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
                changes[key] = {**row, 'windows_utc_ms': []}
            changes[key]['windows_utc_ms'].append(list(window))
    return True


WRAPPER_MARKERS = ('first-wrapper-begin', 'first-wrapper-end',
                   'second-wrapper-begin', 'second-wrapper-end')


def read_smoke_stdout(stream, markers, errors):
    # Forward the original bytes; only the existing fixed phase markers
    # are parsed. No process enumeration, new PID tracking or file tracing.
    try:
        with stream:
            for raw in stream:
                sys.stdout.buffer.write(raw)
                sys.stdout.buffer.flush()
                match = re.fullmatch(rb'R3_BROWSER_SMOKE_PHASE=(first-wrapper-begin|first-wrapper-end|second-wrapper-begin|second-wrapper-end) utc_ms=([0-9]+)\r?\n?', raw)
                if match:
                    if len(markers) >= len(WRAPPER_MARKERS):
                        if 'extra-wrapper-markers' not in errors:
                            errors.append('extra-wrapper-markers')
                    else:
                        markers.append((match[1].decode('ascii'), int(match[2])))
                elif raw.startswith(b'R3_BROWSER_SMOKE_PHASE=') and any(
                        raw.startswith(('R3_BROWSER_SMOKE_PHASE=' + name).encode('ascii')) for name in WRAPPER_MARKERS):
                    if 'invalid-wrapper-marker' not in errors:
                        errors.append('invalid-wrapper-marker')
    except (OSError, ValueError):
        errors.append('phase-output-read')


def wrapper_intervals(markers, errors, started_ms, ended_ms):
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

def monitored(label, argv, roots, evidence, control, smoke_reports, timeout=1200):
    isolated = label in ('control-winps-smoke-host', 'test_browser_smoke.ps1')
    if not isolated:
        return monitored_group(label, argv, roots, evidence, control, timeout)
    child_env, host, identity = browser_smoke_environment(ROOT)
    child_env['PORTABLE_BROWSER_ISOLATION_TRACE'] = '1'
    try:
        verify_smoke_host(host, identity)
        print('R3_BROWSER_SMOKE_HOST_ENV=PASS scope=child-only path=' +
              host.relative_to(ROOT).as_posix() + ' keys=7 fixture=separate group=' + label, flush=True)
        report = {}
        passed = monitored_group(label, argv, roots, evidence, control, timeout,
                                 child_env=child_env, smoke_host=(host, identity), smoke_report=report)
        if label != 'control-winps-smoke-host':
            if 'control' not in smoke_reports:
                raise ValueError('Missing successful isolated WinPS control')
            comparison = smoke_comparison(smoke_reports['control'], report)
            passed = passed and comparison['passed']
            print('R3_SMOKE_HOST_COMPARISON=' + json.dumps(comparison, sort_keys=True), flush=True)
    finally:
        primary = sys.exception()
        try:
            cleanup_smoke_host(host, identity)
        except Exception as error:
            if not note_cleanup_failure(primary, error, label):
                raise
    if label == 'control-winps-smoke-host':
        # A failed cleanup is a failed control, never a usable baseline.
        if passed:
            smoke_reports['control'] = report
    else:
        print('R3_SMOKE_HOST_GATE=' + ('PASS' if passed else 'FAIL'), flush=True)
    return passed


def monitored_group(label, argv, roots, evidence, control, timeout, child_env=None, smoke_host=None, smoke_report=None):
    evidence.begin_group()
    before = observe(roots)
    cache_before = sample_public_caches(roots['PowerShell'], before['PowerShell']) if label in JIT_GROUPS else None
    maximum = {name: {'files_changed': 0, 'directories_changed': 0, 'removed': 0, 'incomplete': []} for name in roots}
    smoke_previous_ms = time.time_ns() // 1_000_000
    smoke_before = smoke_observation(*smoke_host) if smoke_host is not None else None
    smoke_maximum = {'files_changed': 0, 'directories_changed': 0, 'removed': 0, 'incomplete': []}
    smoke_events = {}
    smoke_after = smoke_before
    phase_markers, phase_errors = [], []
    phase_reader = None
    phase_trace = label == 'test_browser_smoke.ps1'
    if smoke_before is not None and (set(smoke_before[0]) != {'.'} or smoke_before[1]):
        raise ValueError('Browser smoke host must start empty and completely observed')
    def sample():
        nonlocal smoke_after, smoke_previous_ms
        if smoke_host is not None:
            sample_start_ms = time.time_ns() // 1_000_000
            state = smoke_observation(*smoke_host)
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
        state = observe(roots)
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
    proc = subprocess.Popen([str(x) for x in argv], cwd=ROOT, env=child_env, shell=False,
                            stdout=subprocess.PIPE if phase_trace else None)
    completed = False
    try:
        if phase_trace:
            phase_reader = threading.Thread(target=read_smoke_stdout,
                                            args=(proc.stdout, phase_markers, phase_errors), daemon=True)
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
            after = sample()
            count += 1
            gap = max(gap, time.monotonic() - previous)
            final = {name: delta(before[name], after[name]) for name in roots}
            raw_unresolved = any(any(row[k] for k in ('files_changed', 'directories_changed', 'removed', 'incomplete')) for row in maximum.values())
            unresolved = raw_unresolved
            if cache_before is not None:
                cache_after = sample_public_caches(roots['PowerShell'], after['PowerShell'])
                report, content_changed = cache_report(cache_before, cache_after, evidence)
                raw_unresolved = raw_unresolved or content_changed
                print('R3_PS_STARTUP_CACHE=' + json.dumps({'group': label, **report}, sort_keys=True), flush=True)
                baseline_report, unresolved = bounded_winps_baseline(
                    label, before, after, maximum, evidence, cache_before, cache_after,
                    control, completed and proc.returncode == 0, content_changed,
                    os.environ.get('RUNNER_ENVIRONMENT') == 'github-hosted')
                print('R3_HOST_BASELINE=' + json.dumps({'group': label, **baseline_report}, sort_keys=True), flush=True)
            if smoke_host is not None:
                # The in-package wrapper directory is an additional observation,
                # not part of the host baseline exception. Keep both raw reports.
                smoke_report.update({
                    'group': label, 'path': smoke_host[0].relative_to(ROOT).as_posix(),
                    'pre_post': delta(smoke_before, smoke_after), 'observed_maximum': smoke_maximum,
                    'changes': list(smoke_events.values()), 'samples': count,
                    'wrapper_intervals_utc_ms': wrapper_intervals(
                        phase_markers, phase_errors, started_unix_ns // 1_000_000,
                        time.time_ns() // 1_000_000) if phase_trace else None,
                    'phase_errors': list(phase_errors),
                    'complete_transient_trace': False, 'writer_attribution': 'NOT_ESTABLISHED'
                })
                print('R3_SMOKE_HOST_METADATA=' + json.dumps(smoke_report, sort_keys=True), flush=True)
                unresolved = unresolved or bool(smoke_maximum['incomplete']) or (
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
    # Match the four WinPS starts in the real smoke: parent, first wrapper,
    # second wrapper, cleaner. Each child is empty and inherits the same seven
    # isolated paths. The sleep only separates real startup observations.
    # Never touch metadata or inflate a control count synthetically.
    idle = ("if ($PSVersionTable.PSVersion.Major -ne 5 -or $PSVersionTable.PSVersion.Minor -ne 1) { exit 3 }; "
            "$engine=Join-Path $PSHOME 'powershell.exe'; Start-Sleep -Milliseconds 1200; "
            "foreach ($n in 1..3) { & $engine -NoProfile -ExecutionPolicy Bypass -Command "
            "'Start-Sleep -Milliseconds 1200'; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }; "
            "Start-Sleep -Milliseconds 750 }; exit 0")
    # Standalone must create its own outer-host and isolated smoke controls.
    return [winps_readonly_control(ps),
            ('control-winps-smoke-host', [ps, '-NoProfile', '-ExecutionPolicy', 'Bypass', '-Command', idle]),
            ('test_browser_smoke.ps1', [ps, '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', tests / 'test_browser_smoke.ps1'])]


def run_groups(groups):
    roots = host_roots()
    aliases = root_aliases(roots)
    evidence = ChangeEvidence(aliases)
    print('R3_HOST_ROOT_ALIASES=' + json.dumps(aliases, sort_keys=True), flush=True)
    failures = []
    control = {}
    smoke_reports = {}
    for label, argv in groups:
        try:
            if not monitored(label, argv, roots, evidence, control, smoke_reports, timeout=30 if label.startswith('control-') else 1200):
                failures.append(label)
        except (OSError, subprocess.SubprocessError, ValueError) as error:
            print('R3_NATIVE_UNRESOLVED=' + label + ' ' + type(error).__name__, flush=True)
            for note in getattr(error, '__notes__', ()):
                if note.startswith('cleanup='):
                    print('R3_NATIVE_PRIMARY_RETAINED=' + label + ' ' + note, flush=True)
            failures.append(label)
    return failures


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
            WINPS_CONTROL, 'control-winps-smoke-host', 'test_browser_smoke.ps1']:
        raise ValueError('Standalone must include its own two controls before real smoke')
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
    failures = run_groups(browser_isolation_groups(ps, ROOT / 'tests'))
    print('BROWSER_ISOLATION_FAILURES=' + json.dumps(failures), flush=True)
    return 1 if failures else 0


if __name__ == '__main__':
    raise SystemExit(main())
