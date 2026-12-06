"""Release-test-only owned TEMP observation, extracted from the real green
a1e1ede4fc0efacb4d131687d1a637b4bed2438a / run 47246848776.
The actual browser cleaner and its exact preview use the same contract.
No new native APIs, process tracing, filename allowance or host exception.
The customer ZIP excludes this harness.
"""
import base64
from collections import Counter
from copy import deepcopy
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import ctypes
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import threading
import time

ROOT = Path(__file__).absolute().parents[1]

def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def emit(tag, value):
    print(tag + "=" + json.dumps(value, ensure_ascii=True, sort_keys=True), flush=True)


def owned_dir(path):
    path.mkdir(parents=True, exist_ok=False)
    require(ISO.checked_smoke_directory(path) == path, "Nonordinary owned directory")
    return path


def put(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    ISO.checked_smoke_directory(path.parent)
    with path.open("xb") as stream:
        stream.write(data)


def env_for(startup, layout):
    # Precreate all required profile dirs before any sample, and monitor
    # them as well as TEMP; nothing is redirected to an unobserved root.
    if layout == "temp-only":
        home = local = roaming = startup
        owned_dir(startup / "AppData/Roaming")
        temp = owned_dir(startup / "Temp")
    elif layout == "split":
        # Used only by the managed observer/compiler, not the WinPS pair.
        # Retain the already verified observer startup environment.
        temp = None
    else:
        raise ValueError("Unapproved startup layout")
    if layout == "split":
        temp = owned_dir(startup / "Temp")
        home = owned_dir(startup / "Profile")
        local = owned_dir(home / "AppData/Local")
        roaming = owned_dir(home / "AppData/Roaming")
    env = BASE_ENV.copy()
    if layout == "split":
        env["HOMEDRIVE"], env["HOMEPATH"] = home.drive, str(home)[len(home.drive):]
    for name, path in {"TEMP": temp, "TMP": temp, "TMPDIR": temp,
                       "HOME": home, "USERPROFILE": home,
                       "LOCALAPPDATA": local, "APPDATA": roaming}.items():
        env[name] = str(path)
    env["PSModuleAnalysisCachePath"] = "NUL"
    if layout == "temp-only":
        require(temp.parent == startup and ISO.checked_smoke_directory(temp) == temp
                and not any(temp.iterdir())
                and all(Path(env[key]) == temp for key in ("TEMP", "TMP", "TMPDIR"))
                and all(Path(env[key]) == startup for key in ("HOME", "USERPROFILE", "LOCALAPPDATA", "APPDATA")),
                "TEMP must be separate from all original profile aliases")
    return env


def relative_name(encoded):
    name = base64.b64decode(encoded, validate=True).decode("utf-8").replace("\\", "/")
    if not name or any(p in ("", ".", "..") or ":" in p or p.endswith((".", " "))
                       for p in name.split("/")):
        raise ValueError("unsafe notification path")
    return name


class NotificationReader:
    """Retain unfiltered raw notifications and opportunistic verified reads.

    The managed observer does no file reads. Workers use the existing
    guarded read-only opener with all share modes (including deletion).
    Only an explicit, independently confirmed missing leaf can make the
    optional digest UNKNOWN. Other read failures remain fatal.
    """
    def __init__(self, exe, watched, env, initial, phase_activity=False):
        self.phase_activity = phase_activity
        self.watched = watched
        self.initial = initial
        self.rows = []
        self.errors = []
        self.ready = threading.Event()
        self.done = None
        self.pool = ThreadPoolExecutor(max_workers=4)
        # Start the read workers before the watched phase; no sleep, no
        # delay to the cleaner and no second startup invocation.
        barrier = threading.Barrier(5, timeout=5)
        try:
            warmed = [self.pool.submit(barrier.wait) for _ in range(4)]
            barrier.wait()
            for future in warmed:
                future.result(timeout=5)
            runtime = ISO.checked_smoke_directory(Path(env["USERPROFILE"]).parent)
            self.proc = subprocess.Popen([str(exe), str(watched)], cwd=runtime,
                                         env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                         stderr=subprocess.PIPE, text=True, encoding="ascii",
                                         shell=False)
        except BaseException:
            self.pool.shutdown(wait=True, cancel_futures=True)
            raise
        self.reader = threading.Thread(target=self.read, daemon=True)
        self.reader.start()
        if not self.ready.wait(10) or self.errors or self.proc.poll() is not None:
            if self.proc.poll() is None:
                self.proc.kill()
                self.proc.wait(timeout=10)
            self.reader.join(10)
            self.pool.shutdown(wait=True)
            raise RuntimeError("Managed directory observer did not start")

    def timed_hash_event(self, name, queued_ns):
        # The reader/worker arrangement and guarded read are unchanged.
        # Wall/CPU and queue timing are observations, not attribution.
        started = time.monotonic_ns()
        cpu = time.thread_time_ns()
        metrics = {}
        try:
            result = self.hash_event(name, metrics)
        except Exception:
            result = {"status": "unsafe-or-read-error", "reason": "worker-error"}
        ended = time.monotonic_ns()
        result["timing"] = {"queued_ns": queued_ns, "started_ns": started,
                            "ended_ns": ended, "thread_cpu_ns": time.thread_time_ns() - cpu,
                            "queue_wait_ns": started - queued_ns, **metrics}
        return result

    def hash_event(self, name, metrics=None):
        # The new scope is the exact, direct file child of the precreated
        # TEMP directory. Never read profile or arbitrary sibling content.
        if not temp_file_name(name):
            return {"status": "not-read-outside-temp"}
        path = self.watched / name
        value = None
        try:
            if self.phase_activity and (ISO.checked_smoke_directory(path.parent) != path.parent
                    or ISO.smoke_identity(path.parent) != self.initial[0][TEMP_ROOT][1:-1]):
                raise ValueError("Owned TEMP parent identity changed")
            started = time.monotonic_ns()
            try:
                value = ISO.checked_cache_path(path)
            finally:
                if metrics is not None:
                    metrics["guarded_path_ns"] = time.monotonic_ns() - started
            metadata = {"size": value[1], "birth_ticks": value[-2] // 100 + EPOCH_TICKS,
                        "mtime_ticks": value[-1] // 100 + EPOCH_TICKS,
                        "identity": list(value[2:5])}
            if self.phase_activity:
                if (ISO.checked_smoke_directory(path.parent) != path.parent
                        or ISO.smoke_identity(path.parent) != self.initial[0][TEMP_ROOT][1:-1]):
                    raise ValueError("Owned TEMP parent identity changed")
                # Optional content sampling only. Do not chase fresh millisecond
                # lifetimes with a second content open. Use the existing sampling
                # cadence, without sleeping or granting any timing tolerance.
                age = time.time_ns() - max(value[-2:])
                if age < 0:
                    raise ValueError("Future TEMP metadata")
                if age < SAMPLE_INTERVAL_NS:
                    return {"status": "ordinary-metadata", **metadata,
                            "ordinary_temp_identity_unchanged": True,
                            "age_ns": age, "metadata_only_reason": "fresh-at-sample-cadence"}
            started = time.monotonic_ns()
            try:
                _, sha = ISO.cache_digest(path, value)
            finally:
                if metrics is not None:
                    metrics["guarded_hash_read_ns"] = time.monotonic_ns() - started
            return {"status": "verified", **metadata, "sha256": sha.hex()}
        except (OSError, ValueError, ISO.CacheUnavailable, AttributeError) as error:
            # Unknown content is permitted ONLY for disappearance, not
            # access denial, unsafe attributes, link/identity or read error.
            # Preserve any independently obtained file metadata.
            # cache_digest uses WinDLL(use_last_error=True). Preserve its
            # thread-local error immediately, before any further filesystem call.
            cache_reason = str(error) if isinstance(error, ISO.CacheUnavailable) else None
            winerror = ctypes.get_last_error() if cache_reason == "open-failed" else getattr(error, "winerror", None)
            gone = parent_same = False
            try:
                path.lstat()
            except FileNotFoundError:
                gone = True
            except OSError:
                pass
            try:
                parent_same = (ISO.checked_smoke_directory(path.parent) == path.parent
                               and ISO.smoke_identity(path.parent) == self.initial[0][TEMP_ROOT][1:-1])
            except (OSError, ValueError, KeyError):
                pass
            unknown = explicit_disappearance(error, cache_reason, winerror, gone, parent_same)
            record = {"status": "unknown-disappeared" if unknown else "unsafe-or-read-error",
                      "reason": type(error).__name__, "cache_reason": cache_reason,
                      "winerror": winerror, "leaf_absent": gone,
                      "ordinary_temp_identity_unchanged": parent_same}
            if value is not None:
                record.update(size=value[1], birth_ticks=value[-2] // 100 + EPOCH_TICKS,
                              mtime_ticks=value[-1] // 100 + EPOCH_TICKS, identity=list(value[2:5]))
            return record

    def read(self):
        try:
            with self.proc.stdout:
                for line in self.proc.stdout:
                    fields = line.rstrip("\r\n").split("\t")
                    if fields == ["READY"]:
                        self.ready.set()
                    elif len(fields) == 2 and fields[0] == "DONE":
                        self.done = int(fields[1])
                    elif len(fields) == 2 and fields[0] == "ERROR":
                        self.errors.append(fields[1])
                    elif len(fields) == 15 and fields[0] == "E":
                        seq, ticks, kind = int(fields[1]), int(fields[2]), fields[3]
                        name = relative_name(fields[4])
                        status = fields[5]
                        def number(raw):
                            return None if raw == "-" else int(raw)
                        metadata = {"status": status, "size": number(fields[6]),
                                    "birth_ticks": number(fields[7]), "mtime_ticks": number(fields[8])}
                        if status not in ("file", "directory", "gone", "absent", "unsafe", "error"):
                            self.errors.append("unknown-event-metadata")
                        if status in ("file", "directory") and (
                                not metadata["birth_ticks"] or not metadata["mtime_ticks"]
                                or (status == "file" and (type(metadata["size"]) is not int or metadata["size"] < 0))
                                or (status == "directory" and metadata["size"] is not None)):
                            self.errors.append("invalid-event-metadata")
                        if status in ("gone", "absent", "unsafe", "error") and any(
                                metadata[k] is not None for k in ("size", "birth_ticks", "mtime_ticks")):
                            self.errors.append("invalid-absent-event-metadata")
                        if seq != len(self.rows) + 1 or len(self.rows) >= 256:
                            self.errors.append("notification-sequence-or-limit")
                            continue
                        if kind not in ("Created", "Changed", "Deleted", "RenamedFrom", "RenamedTo"):
                            self.errors.append("unknown-notification-kind")
                        parent = {"status": fields[9], "size": number(fields[10]),
                                  "birth_ticks": number(fields[11]), "mtime_ticks": number(fields[12]),
                                  "capture_begin_ticks": number(fields[13]), "capture_end_ticks": number(fields[14])}
                        namespace = kind in ("Created", "Deleted") and temp_file_name(name)
                        if namespace:
                            if (parent["status"] != "directory" or parent["size"] is not None
                                    or not parent["birth_ticks"] or not parent["mtime_ticks"]
                                    or type(parent["capture_begin_ticks"]) is not int
                                    or type(parent["capture_end_ticks"]) is not int
                                    or not ticks <= parent["capture_begin_ticks"] <= parent["capture_end_ticks"]):
                                self.errors.append("missing-or-unsafe-namespace-parent-metadata")
                        elif parent != {"status": "not-applicable", "size": None,
                                        "birth_ticks": None, "mtime_ticks": None,
                                        "capture_begin_ticks": None, "capture_end_ticks": None}:
                            self.errors.append("unexpected-namespace-parent-metadata")
                        row = {"sequence": seq, "received_utc_ticks": ticks, "kind": kind,
                               "relative_path": name, "event_metadata": metadata,
                               "namespace_parent_metadata": parent}
                        self.rows.append(row)
                        if kind in ("Created", "Changed", "RenamedTo") and temp_file_name(name):
                            row["future"] = self.pool.submit(self.timed_hash_event, name, time.monotonic_ns())
                    else:
                        self.errors.append("invalid-notification-record")
        except Exception:
            self.errors.append("notification-reader-failed")
        finally:
            self.ready.set()

    def close(self):
        # A bounded drain of queued notifications, not an additional
        # baseline invocation. The receipt time is NOT the write time.
        time.sleep(0.25)
        if self.proc.poll() is None:
            self.proc.stdin.write("STOP\n")
            self.proc.stdin.flush()
            self.proc.stdin.close()
        try:
            self.proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait(timeout=10)
            self.errors.append("observer-exit-timeout")
        self.reader.join(10)
        self.pool.shutdown(wait=True)
        for row in self.rows:
            future = row.pop("future", None)
            if future is not None:
                try:
                    row["read"] = future.result()
                except Exception:
                    row["read"] = {"status": "unsafe-or-read-error", "reason": "worker-error"}
        if self.reader.is_alive() or self.done != len(self.rows) or self.proc.returncode != 0:
            self.errors.append("notification-incomplete")
        if self.proc.stderr.read():
            self.errors.append("observer-stderr")
        self.proc.stderr.close()
        return self.rows, sorted(set(self.errors))


EPOCH_TICKS = 621355968000000000
TEMP_PREFIX = "Temp/"
TEMP_ROOT = "Temp"
MAX_WINDOW_NS = 150_000_000
DETAIL_LIMIT = 256
ISOLATION_KEYS = ("TEMP", "TMP", "TMPDIR", "HOME", "USERPROFILE", "LOCALAPPDATA",
                  "APPDATA", "HOMEDRIVE", "HOMEPATH", "PSModuleAnalysisCachePath")


def explicit_disappearance(error, cache_reason, winerror, gone, parent_same):
    # A later missing path alone cannot excuse a read/identity/link error.
    return bool(gone and parent_same and (
        isinstance(error, FileNotFoundError) and winerror in (2, 3)
        or cache_reason == "open-failed" and winerror == 2))


SAMPLE_INTERVAL_NS = 25_000_000
# Generic/legacy sampling retains its original 150 ms bound. Only the
# verified owned cleaner TEMP/profile/auxiliary context opts into 500 ms.
SAMPLE_WINDOW_NS = MAX_WINDOW_NS
OWNED_TEMP_WINDOW_NS = 500_000_000
# One 20-minute bounded run, including a final sample and bounded drain.
SAMPLE_TRACE_LIMIT = 50_000


class SampleTrace:
    """Bounded timing evidence. No files/log writes on the sampling hot path."""
    def __init__(self, window_limit_ns=SAMPLE_WINDOW_NS):
        require(window_limit_ns in (SAMPLE_WINDOW_NS, OWNED_TEMP_WINDOW_NS),
                "Unapproved sample window limit")
        self.window_limit_ns = window_limit_ns
        self.previous = None
        self.first_ms = self.last_ms = None
        self.samples = 0
        self.max_window_ns = 0
        self.worst = None
        self.over_limit = []
        self.errors = set()
        self.max_stage_ns = {}
        self.intervals = []

    def record(self, due_ns, begin_ns, begin_utc_ns, end_ns, end_utc_ns, stages):
        prior = self.previous
        window_begin_ns = prior["begin_ns"] if prior is not None else begin_ns
        window_begin_utc_ns = prior["begin_utc_ns"] if prior is not None else begin_utc_ns
        window_ns = end_ns - window_begin_ns
        item = {"sample": self.samples + 1, "begin_ns": begin_ns, "end_ns": end_ns,
                "begin_utc_ns": begin_utc_ns, "end_utc_ns": end_utc_ns,
                "window_begin_ns": window_begin_ns, "window_end_ns": end_ns,
                "window_begin_utc_ns": window_begin_utc_ns, "window_end_utc_ns": end_utc_ns,
                "window_ns": window_ns, "due_ns": due_ns,
                "wake_late_ns": max(0, begin_ns - due_ns),
                "between_samples_ns": begin_ns - prior["end_ns"] if prior else 0,
                "previous_sample_wall_ns": (prior["end_ns"] - prior["begin_ns"]) if prior else 0,
                "previous_stages": prior["stages"] if prior else None,
                "sample_wall_ns": end_ns - begin_ns, "stages": dict(stages)}
        self.samples += 1
        if (end_ns < begin_ns or end_utc_ns < begin_utc_ns
                or (prior and (begin_ns < prior["end_ns"] or begin_utc_ns < prior["end_utc_ns"]))):
            self.errors.add("sampling-clock-reversed")
        if self.first_ms is None:
            self.first_ms = begin_utc_ns // 1000000
        self.last_ms = end_utc_ns // 1000000
        if len(self.intervals) >= SAMPLE_TRACE_LIMIT:
            self.errors.add("sample-timing-detail-limit")
        else:
            self.intervals.append((begin_ns, end_ns))
        if self.worst is None or window_ns > self.max_window_ns:
            self.max_window_ns = window_ns
            self.worst = item
        if window_ns > self.window_limit_ns:
            if len(self.over_limit) >= DETAIL_LIMIT:
                self.errors.add("sample-over-limit-detail-limit")
            else:
                self.over_limit.append(item)
        for key, value in {**stages, "wake_late_ns": item["wake_late_ns"],
                           "sample_wall_ns": item["sample_wall_ns"],
                           "between_samples_ns": item["between_samples_ns"]}.items():
            if key.endswith("_ns"):
                self.max_stage_ns[key] = max(self.max_stage_ns.get(key, 0), value)
        self.previous = item

    def report(self, begin_ms, end_ms):
        passed = (self.samples >= 2 and self.first_ms is not None and self.last_ms is not None
                  and type(begin_ms) is int and type(end_ms) is int
                  and self.first_ms <= begin_ms < end_ms <= self.last_ms
                  and self.max_window_ns <= self.window_limit_ns
                  and not self.errors)
        return {"passed": passed, "samples": self.samples, "first_sample_ms": self.first_ms,
                "last_sample_ms": self.last_ms, "max_window_ns": self.max_window_ns,
                "max_window_ms": round(self.max_window_ns / 1000000, 3),
                "target_interval_ms": 25, "maximum_window_limit_ms": self.window_limit_ns // 1000000,
                "first_monotonic_interval_ns": list(self.intervals[0]) if self.intervals else None,
                "last_monotonic_interval_ns": list(self.intervals[-1]) if self.intervals else None,
                "worst_window": self.worst, "over_limit_windows": self.over_limit,
                "max_stage_ns": self.max_stage_ns, "errors": sorted(self.errors),
                "phase_ms": [begin_ms, end_ms]}


def periodic_samples(stop, sample):
    """One owner per history. Absolute cadence, immediate final snapshot.

    A late wake/sample is recorded, not repaired with fabricated samples.
    """
    due = time.monotonic_ns()
    while True:
        final = stop.is_set()
        started = time.monotonic_ns()
        sample(due if not final else started)
        if final:
            return
        due = started + SAMPLE_INTERVAL_NS
        stop.wait(max(0, due - time.monotonic_ns()) / 1000000000)


@contextmanager
def measured_scandir(directory, timing):
    if timing is None:
        with os.scandir(directory) as entries:
            yield entries
        return
    started = time.monotonic_ns()
    try:
        entries = os.scandir(directory)
    finally:
        timing["scandir_open_ns"] = timing.get("scandir_open_ns", 0) + time.monotonic_ns() - started
    def measured_next():
        while True:
            started = time.monotonic_ns()
            try:
                entry = next(entries)
            except StopIteration:
                return
            finally:
                timing["scandir_next_ns"] = timing.get("scandir_next_ns", 0) + time.monotonic_ns() - started
                timing["scandir_next_calls"] = timing.get("scandir_next_calls", 0) + 1
            yield entry
    try:
        yield measured_next()
    finally:
        started = time.monotonic_ns()
        entries.close()
        timing["scandir_close_ns"] = timing.get("scandir_close_ns", 0) + time.monotonic_ns() - started


def detailed_snapshot(root, exclude=None, limit=12000, lstat=None, timing=None):
    """Same metadata/refusal boundary as ISO.snapshot, with exact fault paths.

    Stat entries immediately as enumerated rather than queueing file paths
    for a later lstat. Directory identity and reparse checks are retained.
    A race that still loses an entry is an incomplete sample, never noise.
    """
    root = Path(root)
    lstat = lstat or Path.lstat
    if timing is not None:
        raw_lstat = lstat
        def lstat(path):
            started = time.monotonic_ns()
            try:
                return raw_lstat(path)
            finally:
                timing["lstat_ns"] = timing.get("lstat_ns", 0) + time.monotonic_ns() - started
                timing["lstat_calls"] = timing.get("lstat_calls", 0) + 1
    result, incomplete, issues, directories = {}, set(), [], []
    visited = 0

    def fault(path, reason, error=None):
        incomplete.add(reason)
        if len(issues) < DETAIL_LIMIT:
            issues.append({"path": path.relative_to(root).as_posix() if path.is_relative_to(root) else ".",
                           "reason": reason, "error_type": type(error).__name__ if error else None,
                           "winerror": getattr(error, "winerror", None)})
        else:
            incomplete.add("issue-detail-limit")

    def linked(info):
        return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0) & 0x400)

    if not root.is_absolute():
        fault(root, "not-absolute")
        return (result, incomplete), issues
    for ancestor in reversed(root.parents):
        try:
            info = lstat(ancestor)
        except FileNotFoundError:
            return (result, incomplete), issues
        except OSError as error:
            fault(root, "ancestor-access", error)
            return (result, incomplete), issues
        if linked(info) or not stat.S_ISDIR(info.st_mode):
            fault(root, "unsafe-ancestor")
            return (result, incomplete), issues

    def inspect(path):
        nonlocal visited
        if path == exclude:
            return
        visited += 1
        if visited > limit:
            fault(path, "limit")
            return
        try:
            info = lstat(path)
        except FileNotFoundError as error:
            if path != root:
                fault(path, "disappeared-during-sample", error)
            return
        except OSError as error:
            fault(path, "access", error)
            return
        if linked(info):
            fault(path, "reparse")
            return
        identity = (info.st_dev, info.st_ino, getattr(info, "st_birthtime_ns", None), info.st_mtime_ns)
        name = path.relative_to(root).as_posix()
        if stat.S_ISREG(info.st_mode):
            result[name] = ("file", info.st_size, *identity)
        elif stat.S_ISDIR(info.st_mode):
            result[name] = ("directory", *identity)
            directories.append((path, identity[:-1]))
        else:
            fault(path, "unsupported")

    inspect(root)
    while directories and visited <= limit:
        directory, expected_identity = directories.pop()
        # A queued directory must still be ordinary and the same identity
        # immediately before traversal. Never follow a replacement junction.
        try:
            info = lstat(directory)
            actual_identity = (info.st_dev, info.st_ino, getattr(info, "st_birthtime_ns", None))
            if linked(info) or not stat.S_ISDIR(info.st_mode) or actual_identity != expected_identity:
                fault(directory, "directory-identity-or-type-changed")
                continue
            result[directory.relative_to(root).as_posix()] = ("directory", *actual_identity, info.st_mtime_ns)
        except FileNotFoundError as error:
            fault(directory, "disappeared-during-sample", error)
            continue
        except OSError as error:
            fault(directory, "access", error)
            continue
        try:
            with measured_scandir(directory, timing) as children:
                for child in children:
                    inspect(Path(child.path))
                    if visited > limit:
                        break
        except OSError as error:
            fault(directory, "enumeration", error)
    if directories and visited > limit:
        incomplete.add("limit")
    return (result, incomplete), issues


def public_host_relative(label, name):
    # Disclosure only, NOT a permitted-change whitelist. Arbitrary host
    # names are represented by a run-local opaque path ID, not a hash.
    if name == "." or label == "PowerShell" and name in ("ModuleAnalysisCache", *ISO.JIT_NAMES):
        return name
    if label == "LocalLow" and name in (
            "Microsoft", "Microsoft/Windows", "Microsoft/Windows/PowerShell",
            "Microsoft/CryptnetUrlCache", "Microsoft/CryptnetUrlCache/Content",
            "Microsoft/CryptnetUrlCache/MetaData"):
        return name
    if label in ("NativeTEMP", "TEMP", "TMP", "ShellNativeTEMP") and re.fullmatch(
            r"__PSScriptPolicyTest_[a-zA-Z0-9]{8}\.[a-zA-Z0-9]{3}\.(?:ps1|psm1)", name):
        return name
    return None


class HostEvidence:
    """Observe each lexical root once, retaining all aliases and all failures."""
    def __init__(self, roots, window_limit=4096):
        self.window_limit = window_limit
        self.roots = roots
        self.aliases = ISO.root_aliases(roots)
        self.previous = {}
        self.changed = set()
        self.rows, self.issues, self.ids = [], [], {}
        self.truncated = False
        self.samples = 0
        self.sample_windows = []
        self.sample()

    def path_fields(self, rep, path):
        key = (rep, path)
        if key not in self.ids and len(self.ids) >= DETAIL_LIMIT:
            self.truncated = True
            token = None
        else:
            token = self.ids.setdefault(key, "p" + str(len(self.ids) + 1))
        return {"root": rep, "aliases": sorted(k for k, v in self.aliases.items() if v == rep),
                "path_id": token,
                "relative_path": public_host_relative(rep, path)}

    def record(self, target, row):
        if len(self.rows) + len(self.issues) >= DETAIL_LIMIT:
            self.truncated = True
        else:
            target.append(row)

    def sample(self):
        self.samples += 1
        begin = time.time_ns() // 1000000
        for rep in sorted(set(self.aliases.values())):
            current, issues = detailed_snapshot(self.roots[rep], exclude=ROOT)
            previous = self.previous.get(rep)
            if current[1]:
                self.changed.update(k for k, v in self.aliases.items() if v == rep)
                for issue in issues:
                    self.record(self.issues, {**self.path_fields(rep, issue["path"]),
                                **{k: v for k, v in issue.items() if k != "path"},
                                "sample": self.samples})
                if not issues:
                    self.record(self.issues, {**self.path_fields(rep, "."),
                                "reason": "missing-issue-detail", "sample": self.samples})
                if "issue-detail-limit" in current[1]:
                    self.truncated = True
            if previous is not None:
                a, b = previous[0], current[0]
                for path in sorted(a.keys() | b.keys()):
                    old, new = a.get(path), b.get(path)
                    if old == new:
                        continue
                    self.changed.update(k for k, v in self.aliases.items() if v == rep)
                    self.record(self.rows, {**self.path_fields(rep, path),
                                "change": ISO.change_kind(old, new), "before": old, "after": new,
                                "before_complete": not previous[1], "after_complete": not current[1],
                                "sample": self.samples})
            self.previous[rep] = current
        end = time.time_ns() // 1000000
        if len(self.sample_windows) >= self.window_limit:
            self.truncated = True
        else:
            self.sample_windows.append([begin, end])
        return {label: self.previous[rep] for label, rep in self.aliases.items()}

    def report(self):
        return {"root_aliases": self.aliases, "unique_root_count": len(set(self.aliases.values())),
                "host_changed_labels": sorted(self.changed), "metadata_deltas": self.rows,
                "snapshot_issues": self.issues, "detail_truncated": self.truncated,
                "samples": self.samples, "sample_windows_utc_ms": self.sample_windows,
                "passed": not self.changed and not self.truncated,
                "writer_attribution": "NOT_ESTABLISHED", "host_content_read": False}


# The new process reads the existing exact Temp child only. The parent keeps
# the original fine profile and auxiliary guards, with their own 150ms gates.
TEMP_IPC_FRAME_LIMIT = 256 * 1024
TEMP_IPC_TOTAL_LIMIT = 32 * 1024 * 1024


def temp_capture(owned, expected):
    ISO.verify_smoke_host(*owned)
    temp = owned[0] / TEMP_ROOT
    reads = []
    metrics = {}
    def measured_root(path):
        if path != temp:
            return path.lstat()
        begin = time.time_ns()
        info = path.lstat()
        end = time.time_ns()
        ordinary = (stat.S_ISDIR(info.st_mode) and not stat.S_ISLNK(info.st_mode)
                    and not getattr(info, "st_file_attributes", 0) & 0x400)
        root = ["directory", info.st_dev, info.st_ino,
                getattr(info, "st_birthtime_ns", None), info.st_mtime_ns]
        reads.append({"utc_ns": [begin, end], "root": root, "ordinary": ordinary})
        require(ordinary and tuple(root[:-1]) == expected[:-1], "Temp identity changed during read")
        return info
    state, issues = detailed_snapshot(temp, limit=DETAIL_LIMIT + 1,
                                      lstat=measured_root, timing=metrics)
    def name(path):
        return TEMP_ROOT if path == "." else TEMP_PREFIX + path
    return {"state": {name(k): list(v) for k, v in state[0].items()},
            "incomplete": sorted(state[1]),
            "issues": [{**r, "path": name(r["path"])} for r in issues],
            "root_reads": reads, "stages": metrics}


def temp_stream(capture, incoming, outgoing):
    """Bounded IPC, exact sample sequence, digest and explicit final receipt."""
    stop, command_errors = threading.Event(), []
    def command():
        try:
            if incoming.readline(16) != b"STOP\n":
                command_errors.append("missing-stop-command")
        except Exception:
            command_errors.append("stop-read-error")
        finally:
            stop.set()
    reader = threading.Thread(target=command, daemon=True)
    reader.start()
    digest = hashlib.sha256()
    count = total = 0
    due = time.monotonic_ns()
    while True:
        final = stop.is_set()
        begin, utc_begin = time.monotonic_ns(), time.time_ns()
        data = capture()
        end, utc_end = time.monotonic_ns(), time.time_ns()
        count += 1
        row = {"kind": "sample", "sequence": count, "due_ns": due if not final else begin,
               "monotonic_ns": [begin, end], "utc_ns": [utc_begin, utc_end], **data}
        raw = json.dumps(row, separators=(",", ":"), ensure_ascii=True).encode("ascii") + b"\n"
        total += len(raw)
        require(count <= SAMPLE_TRACE_LIMIT and len(raw) <= TEMP_IPC_FRAME_LIMIT
                and total <= TEMP_IPC_TOTAL_LIMIT, "Temp IPC producer bound exceeded")
        digest.update(raw)
        outgoing.write(raw)
        outgoing.flush()
        if final:
            break
        due = begin + SAMPLE_INTERVAL_NS
        stop.wait(max(0, due - time.monotonic_ns()) / 1000000000)
    require(not command_errors, "Temp IPC stop command invalid")
    outgoing.write(json.dumps({"kind": "done", "count": count,
                               "sha256": digest.hexdigest()}, separators=(",", ":")).encode("ascii") + b"\n")
    outgoing.flush()


def temp_worker_main():
    source = os.environ.get("GITHUB_SHA", "")
    require(re.fullmatch(r"[0-9a-f]{40}", source)
            and (release_scope(source) or targeted_scope(source))
            and Path.cwd() == ROOT and Path(sys.executable).absolute() == ROOT / "tool/python/python.exe",
            "Unapproved owned TEMP sampler execution")
    raw = sys.stdin.buffer.readline(16385)
    require(len(raw) <= 16384 and raw.endswith(b"\n"), "Invalid TEMP sampler request")
    request = json.loads(raw)
    require(set(request) == {"owner", "identity", "initial", "scope"}
            and request["scope"] == ("TARGETED_SOURCE_NO_ZIP" if targeted_scope(source)
                                     else "EXACT_CUSTOMER_ZIP"),
            "Invalid TEMP sampler scope")
    spec = importlib.util.spec_from_file_location("check_browser_isolation", ROOT / "tests/check_browser_isolation.py")
    iso = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(iso)
    configure(iso, os.environ)
    owner = Path(request["owner"])
    owned = (owner, tuple(request["identity"]))
    expected = tuple(request["initial"])
    ISO.verify_smoke_host(*owned)
    require(len(expected) == 5 and expected[0] == "directory"
            and all(type(x) is int and x > 0 for x in expected[1:])
            and ISO.checked_smoke_directory(owner / TEMP_ROOT) == owner / TEMP_ROOT,
            "Unproved exact TEMP worker scope")
    # Use the already isolated orchestrator environment. No new runtime
    # root, writes, host enumeration, process inspection or child tracking.
    temp_stream(lambda: temp_capture(owned, expected), sys.stdin.buffer, sys.stdout.buffer)


def exact_read_record(row, expected_identity):
    """Validate two actual root lstat calls, not a clock estimate."""
    seq, utc, mono, reads = (row[k] for k in ("sequence", "utc_ns", "monotonic_ns", "root_reads"))
    require(type(seq) is int and seq > 0 and len(utc) == len(mono) == 2
            and all(type(x) is int and x > 0 for x in utc + mono)
            and utc[0] <= utc[1] and mono[0] <= mono[1] and len(reads) == 2,
            "invalid-root-read-interval")
    last = utc[0]
    for read in reads:
        bounds, value = read["utc_ns"], read["root"]
        require(len(bounds) == 2 and all(type(x) is int for x in bounds)
                and last <= bounds[0] <= bounds[1] <= utc[1]
                and read["ordinary"] is True and len(value) == 5
                and tuple(value[:-1]) == expected_identity
                and type(value[-1]) is int and 0 < value[-1] <= bounds[1],
                "invalid-root-read-identity-or-time")
        last = bounds[1]
    return {"sequence": seq, "utc_ns": utc, "monotonic_ns": mono, "root_reads": reads}


def exact_transition_window(pair, window, mtimes, identity):
    a = exact_read_record(pair["previous"], identity)
    b = exact_read_record(pair["current"], identity)
    require(a["sequence"] + 1 == b["sequence"]
            and a["utc_ns"][1] <= b["utc_ns"][0]
            and a["monotonic_ns"][1] <= b["monotonic_ns"][0]
            and [a["utc_ns"][0] // 1000000, b["utc_ns"][1] // 1000000] == window
            and [a["root_reads"][-1]["root"][-1], b["root_reads"][-1]["root"][-1]] == mtimes,
            "nonadjacent-or-inconsistent-root-read-pair")
    old, new = mtimes
    first, final = b["root_reads"]
    # Do not discard a third independently read intermediate state.
    require(first["root"][-1] in (old, new), "uncovered-extra-root-read-state")
    prior = first if first["root"][-1] == old else a["root_reads"][-1]
    current = first if first["root"][-1] == new else final
    require(prior["utc_ns"][1] <= current["utc_ns"][0], "overlapping-root-state-reads")
    return prior["utc_ns"], current["utc_ns"]


def bounded_state_time(ns, state, rows, old_read, new_read):
    # The metadata timestamp is not the time the observing API returned
    # the state. An earlier timestamp needs actual ordered parent reads
    # *between* the last old-state read and the first new-state read. No
    # tolerance, fabricated bound or reliance on adjacent timestamps.
    if ns > new_read[1]:
        return False
    if ns >= old_read[0]:
        return True
    for sequence in state["namespace_sequences"]:
        event = rows[sequence - 1]
        parent = event["namespace_parent_metadata"]
        if (event["sequence"] != sequence or event["kind"] not in ("Created", "Deleted")
                or (parent["mtime_ticks"] - EPOCH_TICKS) * 100 != ns
                or not old_read[1] <= (parent["capture_begin_ticks"] - EPOCH_TICKS) * 100
                <= (parent["capture_end_ticks"] - EPOCH_TICKS) * 100 <= new_read[0]):
            return False
    return bool(state["namespace_sequences"])


class TempIPC:
    """Transport only. Never synthesizes, drops or retries a sample."""
    def __init__(self, argv, cwd, env, request):
        self.frames, self.errors = [], set()
        self.ready = threading.Event()
        self.started_ns = time.monotonic_ns()
        self.ready_ns = self.stop_ns = None
        self.proc = subprocess.Popen(argv, cwd=cwd, env=env, shell=False,
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.STDOUT)
        self.reader = threading.Thread(target=self.read, daemon=True)
        self.reader.start()
        try:
            self.proc.stdin.write(json.dumps(request, ensure_ascii=True).encode("ascii") + b"\n")
            self.proc.stdin.flush()
            require(self.ready.wait(10) and self.frames and not self.errors,
                    "TEMP IPC first sample missing")
            self.ready_ns = time.monotonic_ns()
        except BaseException:
            if self.proc.poll() is None:
                self.proc.kill()
            self.proc.wait(timeout=10)
            self.reader.join(10)
            self.proc.stdin.close()
            self.proc.stdout.close()
            raise

    def read(self):
        total = 0
        try:
            while True:
                raw = self.proc.stdout.readline(TEMP_IPC_FRAME_LIMIT + 1)
                if not raw:
                    break
                total += len(raw)
                if (len(raw) > TEMP_IPC_FRAME_LIMIT or not raw.endswith(b"\n")
                        or total > TEMP_IPC_TOTAL_LIMIT + TEMP_IPC_FRAME_LIMIT
                        or len(self.frames) >= SAMPLE_TRACE_LIMIT + 1):
                    self.errors.add("temp-ipc-consumer-bound")
                elif not self.errors:
                    self.frames.append(raw)
                self.ready.set()
        except Exception:
            self.errors.add("temp-ipc-read-error")
        finally:
            self.ready.set()

    def stop(self):
        if self.stop_ns is not None:
            return
        self.stop_ns = time.monotonic_ns()
        try:
            self.proc.stdin.write(b"STOP\n")
            self.proc.stdin.flush()
        except (OSError, ValueError):
            self.errors.add("temp-ipc-stop-error")
        finally:
            self.proc.stdin.close()

    def collect(self):
        self.stop()
        try:
            if self.proc.wait(timeout=10):
                self.errors.add("temp-ipc-worker-exit")
        except subprocess.TimeoutExpired:
            self.errors.add("temp-ipc-worker-timeout")
            self.proc.kill()
            self.proc.wait(timeout=10)
        self.reader.join(10)
        if self.reader.is_alive():
            self.errors.add("temp-ipc-reader-timeout")
        self.proc.stdout.close()
        return self.frames, set(self.errors)


def replay_temp_ipc(frames, errors, initial, started_ns, ready_ns, stop_ns,
                    window_limit_ns=SAMPLE_WINDOW_NS):
    """Replay actual adjacent snapshots; exact read pairs travel with changes."""
    trace, changes, issues = SampleTrace(window_limit_ns), {}, []
    before = (dict(initial[0]), set(initial[1]))
    previous = before
    prior = None
    maximum = {"files_changed": 0, "directories_changed": 0, "removed": 0, "incomplete": []}
    digest, done = hashlib.sha256(), False
    identity = tuple(before[0][TEMP_ROOT][:-1])
    first = last = invalid_record = None
    try:
        require(len(frames) <= SAMPLE_TRACE_LIMIT + 1
                and sum(len(raw) for raw in frames) <= TEMP_IPC_TOTAL_LIMIT + TEMP_IPC_FRAME_LIMIT,
                "temp-ipc-count-or-byte-limit")
        for raw in frames:
            require(not done and len(raw) <= TEMP_IPC_FRAME_LIMIT and raw.endswith(b"\n"), "temp-ipc-extra-or-invalid-frame")
            row = json.loads(raw)
            if row.get("kind") == "done":
                require(set(row) == {"kind", "count", "sha256"} and type(row["count"]) is int
                        and row["count"] == trace.samples and row["sha256"] == digest.hexdigest(),
                        "temp-ipc-terminal-mismatch")
                done = True
                continue
            require(row.get("kind") == "sample" and row["sequence"] == trace.samples + 1
                    and type(row["due_ns"]) is int and len(row["state"]) <= DETAIL_LIMIT + 1
                    and not row["incomplete"] and not row["issues"], "temp-ipc-sample-incomplete")
            evidence = exact_read_record(row, identity)
            utc, mono = evidence["utc_ns"], evidence["monotonic_ns"]
            state = ({k: tuple(v) for k, v in row["state"].items()}, set())
            require(state[0].get(TEMP_ROOT) == tuple(evidence["root_reads"][-1]["root"])
                    and all(k == TEMP_ROOT or temp_file_name(k) and len(v) == 6 and v[0] == "file"
                            for k, v in state[0].items()), "temp-ipc-snapshot-scope-or-root-read")
            if prior is None:
                require(state == before and started_ns <= mono[0] <= mono[1] <= ready_ns
                        and all(tuple(r["root"]) == before[0][TEMP_ROOT] for r in evidence["root_reads"]),
                        "temp-ipc-first-sample-or-baseline")
                first = evidence
            else:
                require(prior["sequence"] + 1 == evidence["sequence"], "temp-ipc-sequence-gap")
                old, new = previous[0][TEMP_ROOT][-1], state[0][TEMP_ROOT][-1]
                require(evidence["root_reads"][0]["root"][-1] in (old, new), "uncovered-extra-root-read-state")
                window = [prior["utc_ns"][0] // 1000000, utc[1] // 1000000]
                require(ISO.smoke_changes(previous, state, changes, window), "temp-ipc-change-detail-limit")
                if old != new:
                    pair = {"previous": prior, "current": evidence}
                    exact_transition_window(pair, window, [old, new], identity)
                    changes[TEMP_DIR_SIGNATURE].setdefault("root_read_pairs", []).append(pair)
            trace.record(row["due_ns"], mono[0], utc[0], mono[1], utc[1], row["stages"])
            for key, count in ISO.delta(before, state).items():
                if key != "incomplete":
                    maximum[key] = max(maximum[key], count)
            previous, prior, last = state, evidence, evidence
            digest.update(raw)
        require(done and first is not None and last is not None and trace.samples >= 2
                and stop_ns <= last["monotonic_ns"][0], "temp-ipc-final-sample-missing")
    except (KeyError, IndexError, TypeError, ValueError, RuntimeError, AttributeError) as error:
        errors.add(str(error) if isinstance(error, RuntimeError) else "temp-ipc-invalid-record:" + type(error).__name__)
        if "row" in locals() and isinstance(row, dict):
            issues = row.get("issues", [])[:DETAIL_LIMIT] if isinstance(row.get("issues"), list) else []
            invalid_record = {key: row[key] for key in ("sequence", "utc_ns", "monotonic_ns",
                             "root_reads", "state", "incomplete", "issues") if key in row}
    errors.update(trace.errors)
    if trace.max_window_ns > trace.window_limit_ns:
        errors.add("temp-ipc-sampling-over-limit")
    maximum["incomplete"] = sorted(errors)
    final = (previous[0], set(previous[1]) | errors) if last is not None else ({}, {"temp-ipc-no-sample"})
    return {"trace": trace, "after": final, "changes": changes, "maximum": maximum,
            "issues": issues, "receipt": {"passed": not errors, "errors": sorted(errors),
                "samples": trace.samples, "stream_sha256": digest.hexdigest(), "terminal_received": done,
                "first_root_reads": first, "last_root_reads": last,
                "received_frames": len(frames), "invalid_record": invalid_record,
                "scope": "exact-owned-Temp", "complete_transient_trace": False}}


class OwnedTempSampler:
    def __init__(self, context, owned, initial):
        ISO.verify_smoke_host(*owned)
        self.initial = initial
        require(set(initial[0]) == {TEMP_ROOT} and not initial[1], "Unproved TEMP sampler baseline")
        request = {"owner": str(owned[0]), "identity": list(owned[1]),
                   "initial": list(initial[0][TEMP_ROOT]), "scope": context.scope}
        # The inherited environment is the already verified test-only
        # orchestrator launch, itself covered by the unchanged aux sampler.
        self.ipc = TempIPC([sys.executable, "-I", "-B", str(Path(__file__).absolute()), "--owned-temp-sampler"],
                           ROOT, os.environ.copy(), request)
        try:
            first = json.loads(self.ipc.frames[0])
            evidence = exact_read_record(first, initial[0][TEMP_ROOT][:-1])
            require(first["kind"] == "sample" and first["sequence"] == 1
                    and first["state"] == {TEMP_ROOT: list(initial[0][TEMP_ROOT])}
                    and not first["incomplete"] and not first["issues"]
                    and all(tuple(r["root"]) == initial[0][TEMP_ROOT] for r in evidence["root_reads"]),
                    "TEMP sampler initial observation not proved")
        except BaseException:
            self.ipc.collect()
            raise

    def stop(self):
        self.ipc.stop()

    def collect(self):
        frames, errors = self.ipc.collect()
        return replay_temp_ipc(frames, errors, self.initial, self.ipc.started_ns,
                               self.ipc.ready_ns, self.ipc.stop_ns, OWNED_TEMP_WINDOW_NS)


def temp_ipc_self_tests():
    # Pure synthetic IPC replay. These are never substituted for live samples.
    def frame(seq, mono, utc, mt):
        root = ["directory", 10, 11, 100, mt]
        return {"kind": "sample", "sequence": seq, "due_ns": mono,
                "monotonic_ns": [mono, mono + 1000000], "utc_ns": [utc, utc + 1000000],
                "state": {TEMP_ROOT: root}, "incomplete": [], "issues": [], "stages": {},
                "root_reads": [{"utc_ns": [utc + 100000, utc + 200000], "root": list(root), "ordinary": True},
                               {"utc_ns": [utc + 300000, utc + 400000], "root": list(root), "ordinary": True}]}
    def encode(rows):
        frames = [json.dumps(row, separators=(",", ":")).encode("ascii") + b"\n" for row in rows]
        return frames + [json.dumps({"kind": "done", "count": len(rows),
                          "sha256": hashlib.sha256(b"".join(frames)).hexdigest()}).encode("ascii") + b"\n"]
    a = frame(1, 100000000, 1000000000, 900000000)
    b = frame(2, 125000000, 1025000000, 1010000000)
    c = frame(3, 150000000, 1050000000, 1010000000)
    initial = ({TEMP_ROOT: tuple(a["state"][TEMP_ROOT])}, set())
    def replay(frames, errors=None, stop=140000000, limit=SAMPLE_WINDOW_NS):
        return replay_temp_ipc(frames, set(errors or ()), initial, 90000000, 110000000, stop, limit)
    good = encode([a, b, c])
    result = replay(good)
    require(result["receipt"]["passed"] and len(result["changes"][TEMP_DIR_SIGNATURE]["root_read_pairs"]) == 1,
            "Valid exact TEMP IPC trace rejected")
    cases = 1
    def reject(label, frames, errors=None, stop=140000000):
        nonlocal cases
        require(not replay(frames, errors, stop)["receipt"]["passed"], "TEMP IPC negative accepted: " + label)
        cases += 1
    reject("sample-drop", encode([a, c]))
    reject("reorder", encode([b, a, c]))
    reject("duplicate", encode([a, b, b, c]))
    reject("missing-done", good[:-1])
    reject("after-done", good + good[:1])
    reject("transport-error", good, {"temp-ipc-read-error"})
    reject("stop-not-covered", good, stop=160000000)
    reject("bad-digest", good[:-1] + [b'{"kind":"done","count":3,"sha256":"bad"}\n'])
    for label, mutate in (
            ("wrong-root", lambda x: x["root_reads"][0]["root"].__setitem__(2, 999)),
            ("missing-read", lambda x: x["root_reads"].pop()),
            ("unsafe-read", lambda x: x["root_reads"][0].__setitem__("ordinary", False)),
            ("third-root-state", lambda x: x["root_reads"][0]["root"].__setitem__(-1, 999000000)),
            ("foreign-path", lambda x: x["state"].__setitem__("profile/x", ["file", 1, 1, 1, 1, 1])),
            ("snapshot-incomplete", lambda x: x["incomplete"].append("race")),
            ("clock-reversed", lambda x: x["monotonic_ns"].__setitem__(0, 1))):
        bad = deepcopy(b)
        mutate(bad)
        reject(label, encode([a, bad, c]))
    reject("150ms-exceeded", encode([a, frame(2, 250000001, 1025000000, 1010000000),
                                    frame(3, 275000001, 1050000000, 1010000000)]))
    reject("oversize-frame", [b"x" * (TEMP_IPC_FRAME_LIMIT + 1)])
    exact500 = encode([a, frame(2, 599000000, 1499000000, 1010000000),
                       frame(3, 624000000, 1524000000, 1010000000)])
    over500 = encode([a, frame(2, 599000001, 1499000001, 1010000000),
                      frame(3, 624000001, 1524000001, 1010000000)])
    result = replay(exact500, limit=OWNED_TEMP_WINDOW_NS)
    require(result["receipt"]["passed"] and result["trace"].max_window_ns == OWNED_TEMP_WINDOW_NS
            and not result["trace"].over_limit, "Owned IPC exact 500 ms rejected")
    require(not replay(exact500)["receipt"]["passed"], "Legacy IPC bound changed")
    result = replay(over500, limit=OWNED_TEMP_WINDOW_NS)
    require(not result["receipt"]["passed"] and "temp-ipc-sampling-over-limit" in result["receipt"]["errors"]
            and result["trace"].over_limit[0]["window_ns"] == OWNED_TEMP_WINDOW_NS + 1,
            "Owned IPC 500 ms plus one ns accepted")
    require(not replay(exact500[:-1], limit=OWNED_TEMP_WINDOW_NS)["receipt"]["passed"],
            "Owned IPC missing terminal accepted at new limit")
    require(not replay(exact500, {"temp-ipc-read-error"}, limit=OWNED_TEMP_WINDOW_NS)["receipt"]["passed"],
            "Owned IPC transport error accepted at new limit")
    cases += 5
    # Real seq7/8 from 47292052235 job 144902547911 L470. No historical
    # lstat bounds were logged, so the old record is not repaired here.
    mtime = 1796370575186907200
    old_read = [1796370575187000000, 1796370575187100000]  # synthetic bounds only
    new_read = [1796370575218000000, 1796370575218100000]
    rows = [{} for _ in range(9)]
    for i, tick in ((7, 639319673751869072), (8, 639319673751889217)):
        rows[i - 1] = {"sequence": i, "kind": "Deleted", "namespace_parent_metadata": {
            "mtime_ticks": EPOCH_TICKS + mtime // 100, "capture_begin_ticks": tick, "capture_end_ticks": tick}}
    state = {"namespace_sequences": [7, 8]}
    require(not bounded_state_time(mtime, state, rows, old_read, new_read),
            "Earlier real parent capture falsely explained by synthetic bounds")
    # A distinct synthetic positive: both actual-parent-capture fields
    # would lie strictly between measured old and new state reads.
    for i, ns in ((7, 1796370575187200000), (8, 1796370575187300000)):
        rows[i - 1]["namespace_parent_metadata"].update(capture_begin_ticks=EPOCH_TICKS + ns // 100,
                                                        capture_end_ticks=EPOCH_TICKS + ns // 100)
    require(bounded_state_time(mtime, state, rows, old_read, new_read)
            and not bounded_state_time(new_read[1] + 1, state, rows, old_read, new_read)
            and not bounded_state_time(mtime, {"namespace_sequences": []}, rows, old_read, new_read),
            "Exact observation-bound positive or negative failed")
    emit("R4_TEMP_IPC_SELF_TEST", {"passed": True, "cases": cases + 4,
         "old_92800ns_discrepancy_not_repaired": True, "no_time_tolerance": True,
         "synthetic_only": True, "release_gate_credit": False})


def temp_file_name(name):
    return (isinstance(name, str) and name.startswith(TEMP_PREFIX)
            and bool(name[len(TEMP_PREFIX):])
            and "/" not in name[len(TEMP_PREFIX):]
            and "\\" not in name[len(TEMP_PREFIX):]
            and ":" not in name[len(TEMP_PREFIX):]
            and name[len(TEMP_PREFIX):] not in (".", "..")
            and not name.endswith((".", " ")))


def assessment(rows, errors, before, after, maximum, host_changed, changes,
               phase_begin_ms, phase_end_ms, sampling, phase_activity=False):
    """Approved TEMP-only contract evidence. No name/size whitelist.

    Every event is retained. Only a direct ordinary TEMP file with a
    complete observed create->delete lifecycle and known observed size
    can be paired. Under the live phase-activity contract, guarded ordinary
    metadata and confirmed disappearance need not carry a digest. UNKNOWN
    is not content equality. No unsafe or ambiguous read error is reclassified.
    """
    reasons = set(errors)
    known_dirs = {name for name, row in before[0].items()
                  if row[0] == "directory" and name in after[0]
                  and after[0][name][0] == "directory"
                  and row[:-1] == after[0][name][:-1]}
    if (set(before[0]) != set(after[0]) or set(before[0]) != known_dirs
            or TEMP_ROOT not in known_dirs
            or any(name.startswith(TEMP_PREFIX) for name in before[0] | after[0])):
        reasons.add("startup-residue-or-directory-identity-changed")
    if any(before[0][name] != after[0][name] for name in known_dirs if name != TEMP_ROOT):
        reasons.add("outside-exact-temp-directory-change")
    if before[1] or after[1] or maximum["incomplete"] or not sampling["passed"]:
        reasons.add("snapshot-incomplete")
    if host_changed:
        reasons.add("host-observation-changed-or-incomplete")
    if not (type(phase_begin_ms) is int and type(phase_end_ms) is int
            and 0 < phase_end_ms - phase_begin_ms <= 90000):
        reasons.add("invalid-child-phase")
    lo = EPOCH_TICKS + phase_begin_ms * 10000
    hi = EPOCH_TICKS + (phase_end_ms + 1) * 10000
    file_events = {}
    dir_notices = Counter()
    previous_ticks = lo
    if len(rows) > DETAIL_LIMIT:
        reasons.add("notification-detail-limit")
    for number, row in enumerate(rows, 1):
        name, kind = row["relative_path"], row["kind"]
        ticks = row["received_utc_ticks"]
        if (row["sequence"] != number or type(ticks) is not int
                or not lo <= ticks < hi or ticks < previous_ticks):
            reasons.add("notification-sequence-or-phase")
        previous_ticks = ticks
        meta = row.get("event_metadata", {})
        status = meta.get("status")
        read = row.get("read", {})
        if status in ("unsafe", "error", None) or read.get("status") == "unsafe-or-read-error":
            reasons.add("unsafe-or-missing-event-evidence")
        if name in known_dirs:
            if name != TEMP_ROOT:
                reasons.add("outside-exact-temp-directory-change")
            if kind != "Changed" or status != "directory":
                reasons.add("unexpected-directory-change")
            dir_notices[(name, kind)] += 1
            continue
        if not temp_file_name(name):
            reasons.add("outside-exact-temp")
            continue
        file_events.setdefault(name, []).append(row)

    # Keep the periodic observer's exact directory signatures and counts.
    # Every periodically observed file must be backed by the raw lifecycle
    # for that SAME path. Periodic absence of a millisecond-lived file is
    # not proof it never existed, and notifications never erase raw rows.
    file_samples = {}
    dir_counts = Counter()
    total = 0
    for row in changes:
        name = row["path"]
        windows = row["windows_utc_ms"]
        count = len(windows)
        total += count
        if (not windows or any(len(w) != 2 or w[0] > w[1] for w in windows)
                or len(row.get("mtime_pairs_ns", [])) != count):
            reasons.add("periodic-detail-incomplete")
        if name in known_dirs:
            if name != TEMP_ROOT:
                reasons.add("outside-exact-temp-directory-change")
            if ISO.smoke_signature(row) != (name, "mtime-changed", "directory", "directory", None, None):
                reasons.add("unexpected-directory-transition")
            dir_counts[ISO.smoke_signature(row)] += count
        elif name in file_events:
            file_samples.setdefault(name, []).append(row)
            if any(w[1] < phase_begin_ms or w[0] > phase_end_ms for w in windows):
                reasons.add("periodic-file-outside-phase")
        else:
            reasons.add("uncovered-periodic-observation")
    if (total > DETAIL_LIMIT or maximum["removed"]
            or maximum["files_changed"] > len(file_events)
            or maximum["directories_changed"] > len({key[0] for key in dir_counts})):
        reasons.add("periodic-count-uncovered-or-limit")

    pairs = []
    seen_identities = set()
    for name, group in sorted(file_events.items()):
        counts = Counter(row["kind"] for row in group)
        valid = (counts["Created"] == counts["Deleted"] == 1
                 and group[0]["kind"] == "Created" and group[-1]["kind"] == "Deleted"
                 and set(counts) <= {"Created", "Changed", "Deleted"}
                 and name not in before[0] and name not in after[0])
        sizes, births, identities, hashes = set(), set(), set(), set()
        zero_after_positive = False
        event_positive_seen = False
        for row in group:
            meta, read = row.get("event_metadata", {}), row.get("read", {})
            kind = row["kind"]
            if kind == "Deleted":
                if meta.get("status") != "absent" or read:
                    valid = False
                continue
            if meta.get("status") not in ("file", "gone"):
                valid = False
            allowed_reads = ("verified", "unknown-disappeared", "ordinary-metadata") if phase_activity else (
                "verified", "unknown-disappeared")
            if read.get("status") not in allowed_reads:
                valid = False
            if phase_activity:
                read_status = read.get("status")
                identity = read.get("identity")
                if read_status in ("verified", "ordinary-metadata") and not (
                        isinstance(identity, list) and len(identity) == 3
                        and all(type(x) is int and x > 0 for x in identity)
                        and identity[2] // 100 + EPOCH_TICKS == read.get("birth_ticks")
                        and type(read.get("size")) is int):
                    valid = False
                if read_status == "ordinary-metadata" and not (
                        read.get("ordinary_temp_identity_unchanged") is True
                        and read.get("metadata_only_reason") == "fresh-at-sample-cadence"
                        and type(read.get("age_ns")) is int and 0 <= read["age_ns"] < SAMPLE_INTERVAL_NS):
                    valid = False
                if read_status == "unknown-disappeared" and not (
                        read.get("leaf_absent") is True and read.get("ordinary_temp_identity_unchanged") is True
                        and (read.get("reason") == "FileNotFoundError" and read.get("winerror") in (2, 3)
                             or read.get("cache_reason") == "open-failed" and read.get("winerror") == 2)):
                    valid = False
                if read_status != "verified" and read.get("sha256") is not None:
                    valid = False
            for value in (meta, read):
                size = value.get("size")
                if size is None:
                    continue
                if (type(size) is not int or size < 0 or size > ISO.JIT_LIMIT
                        or type(value.get("birth_ticks")) is not int or value["birth_ticks"] <= 0
                        or type(value.get("mtime_ticks")) is not int or value["mtime_ticks"] <= 0):
                    valid = False
                    continue
                births.add(value["birth_ticks"])
                if size:
                    sizes.add(size)
                    if value is meta:
                        event_positive_seen = True
                elif value is meta and event_positive_seen:
                    zero_after_positive = True
                if value.get("identity") is not None:
                    identity = value["identity"]
                    if not isinstance(identity, list) or len(identity) != 3 or any(
                            type(part) is not int or part <= 0 for part in identity):
                        valid = False
                    else:
                        identities.add(tuple(identity))
            if read.get("status") == "verified":
                digest = read.get("sha256")
                if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
                    valid = False
                elif type(read.get("size")) is not int or read["size"] < 0:
                    valid = False
                elif phase_activity or read["size"] > 0:
                    hashes.add(digest)
        sampled_counts = Counter()
        for row in file_samples.get(name, []):
            kind = row["change"]
            sampled_counts[kind] += len(row["windows_utc_ms"])
            if (kind, row["before"], row["after"]) not in (
                    ("added", None, "file"), ("removed", "file", None),
                    ("size-changed", "file", "file"), ("mtime-changed", "file", "file")):
                valid = False
            if kind == "size-changed" and not (row["before_size"] == 0 and row["size"] > 0):
                valid = False
            for size in (row["before_size"], row["size"]):
                if size is not None:
                    if type(size) is not int or not 0 <= size <= ISO.JIT_LIMIT:
                        valid = False
                    elif size:
                        sizes.add(size)
        if sampled_counts and (sampled_counts["added"] != 1 or sampled_counts["removed"] != 1
                               or sampled_counts["size-changed"] + sampled_counts["mtime-changed"] > counts["Changed"]):
            valid = False
        # Require at least one actual ordinary event/read metadata value.
        # A known filename, another file's size, or an equal total never
        # establishes a size. Multiple positive sizes/births/identities or
        # any known hash mismatch are ambiguous and remain red.
        valid = (valid and len(births) == 1 and len(sizes) == 1
                 and len(identities) <= 1 and len(hashes) <= 1 and not zero_after_positive)
        if phase_activity:
            if identities & seen_identities:
                valid = False
            seen_identities.update(identities)
        if not valid:
            reasons.add("temp-file-lifecycle-or-metadata-unproven")
        digest = next(iter(hashes)) if len(hashes) == 1 else None
        size = next(iter(sizes)) if len(sizes) == 1 else None
        file_type = Path(name).suffix.lower()
        pairs.append({"relative_path": name, "type": "ordinary-file", "suffix": file_type,
                      "size": size, "event_counts": dict(counts),
                      "sha256": digest, "content_status": "VERIFIED_READ" if digest else "UNKNOWN",
                      "complete_observed_lifecycle": bool(valid),
                      "raw_periodic_counts": dict(sampled_counts)})
    return {"passed": not reasons, "reasons": sorted(reasons), "observed_file_pairs": pairs,
            "directory_counts": [{"signature": list(k), "count": n} for k, n in sorted(dir_counts.items())],
            "directory_notifications": [{"signature": list(k), "count": n} for k, n in sorted(dir_notices.items())],
            "periodic_total": total, "notifications": len(rows), "sampling": sampling,
            "raw_notifications_retained": True, "complete_transient_trace": False,
            "writer_attribution": "NOT_ESTABLISHED", "host_change_exemption": False}


TEMP_DIR_SIGNATURE = (TEMP_ROOT, "mtime-changed", "directory", "directory", None, None)


def bounded_parent_capture(row, birth, lo, hi, next_received):
    """The serial observer reads the parent AFTER recording the notification."""
    parent = row["namespace_parent_metadata"]
    received = row["received_utc_ticks"]
    begin, end, tick = (parent.get(k) for k in
                        ("capture_begin_ticks", "capture_end_ticks", "mtime_ticks"))
    return (parent["status"] == "directory" and parent["size"] is None
            and parent["birth_ticks"] == birth
            and all(type(x) is int for x in (received, begin, end, tick, next_received))
            and lo <= received <= begin <= end < hi
            and end <= next_received and lo <= tick <= end)


def owned_temp_root_activity(report, rows, birth, initial_ns, final_ns, changes,
                             begin_ms, end_ms, exact_identity):
    """Validate independent owned-root evidence, not notice/lifecycle pairing.

    No notice supplies another sample, proves a file, or attributes a writer.
    The original file lifecycle, safe-path, host and unchanged-input gates
    remain independent. This is used only with the verified exact root reads.
    """
    notices, segments, reasons = [], [], []
    try:
        require(exact_identity is not None, "phase-activity-requires-exact-root-reads")
        require(all(type(x) is int and x > 0 for x in (birth, initial_ns, final_ns))
                and initial_ns % 100 == final_ns % 100 == 0, "unknown-temp-root-time")
        require(type(begin_ms) is int and type(end_ms) is int and 0 < end_ms - begin_ms <= 90000,
                "invalid-child-phase")
        lo, hi = EPOCH_TICKS + begin_ms * 10000, EPOCH_TICKS + (end_ms + 1) * 10000
        files = {r["relative_path"]: r for r in report["observed_file_pairs"]}
        require(len(files) == len(report["observed_file_pairs"]) and
                all(temp_file_name(name) and r["type"] == "ordinary-file"
                    and r["complete_observed_lifecycle"] for name, r in files.items()),
                "unproved-file-lifecycle")
        require(len(rows) <= DETAIL_LIMIT, "notification-detail-limit")
        previous_received = lo
        previous_tick = initial_ns // 100 + EPOCH_TICKS
        for index, row in enumerate(rows, 1):
            name, kind, received = row["relative_path"], row["kind"], row["received_utc_ticks"]
            require(row["sequence"] == index and type(received) is int
                    and lo <= received < hi and previous_received <= received,
                    "namespace-sequence-or-phase")
            previous_received = received
            if name in files:
                if kind in ("Created", "Deleted"):
                    # The parent capture remains an independent ordinary-root
                    # check. It need not have a corresponding directory notice.
                    next_received = rows[index]["received_utc_ticks"] if index < len(rows) else hi
                    require(bounded_parent_capture(row, birth, lo, hi, next_received),
                            "namespace-parent-identity-or-capture-time")
                else:
                    require(kind == "Changed", "unexpected-file-notification")
                continue
            require(name == TEMP_ROOT and kind == "Changed", "outside-temp-directory-notification")
            meta = row["event_metadata"]
            tick = meta["mtime_ticks"]
            require(meta["status"] == "directory" and meta["size"] is None
                    and meta["birth_ticks"] == birth and type(tick) is int
                    and lo <= tick < hi and previous_tick <= tick <= received,
                    "directory-notice-identity-or-time")
            notices.append({"notice_sequence": index, "mtime_ticks": tick, "received_ticks": received})
            previous_tick = tick
        current_ns = initial_ns
        for row in (r for r in changes if r["path"] == TEMP_ROOT):
            require(ISO.smoke_signature(row) == TEMP_DIR_SIGNATURE
                    and len(row["windows_utc_ms"]) == len(row["mtime_pairs_ns"]),
                    "invalid-periodic-temp-signature")
            exact_pairs = row.get("root_read_pairs")
            require(isinstance(exact_pairs, list) and len(exact_pairs) == len(row["mtime_pairs_ns"]),
                    "missing-exact-adjacent-root-reads")
            for index, (window, pair) in enumerate(zip(row["windows_utc_ms"], row["mtime_pairs_ns"])):
                require(len(window) == len(pair) == 2 and all(type(x) is int for x in window + pair)
                        and window[0] <= window[1] and pair[0] == current_ns and pair[1] > pair[0],
                        "periodic-temp-chain-broken")
                exact_window = exact_transition_window(exact_pairs[index], window, pair, exact_identity)
                require(begin_ms * 1000000 <= pair[1] < (end_ms + 1) * 1000000,
                        "directory-tick-outside-real-phase")
                segments.append({"window_utc_ms": window, "mtime_pair_ns": pair,
                                 "exact_root_read_pair": exact_pairs[index],
                                 "observed_transition_window_utc_ns": exact_window})
                current_ns = pair[1]
        require(current_ns == final_ns, "directory-endpoint-not-covered")
        require(sum(r["count"] for r in report["directory_counts"]) == len(segments)
                and sum(r["count"] for r in report["directory_notifications"]) == len(notices),
                "raw-directory-count-evidence-differs")
    except (KeyError, IndexError, TypeError, ValueError, RuntimeError) as error:
        reasons.append(str(error) if isinstance(error, (ValueError, RuntimeError)) else type(error).__name__)
    return {"passed": not reasons, "errors": reasons, "notice_groups": notices,
            "distinct_states": [], "namespace_cohorts": [], "coalesced_creation_ticks": [],
            "periodic_segments": segments, "bounded_parent_capture_required": True,
            "exact_adjacent_root_reads_required": True, "directory_notice_pairing_required": False,
            "one_to_one_parent_mtime_notice_required": False, "local_tick_order_required": False,
            "contract": "OWNED_TEMP_PHASE_ACTIVITY", "root_endpoint_identity_verified": False,
            "writer_attribution": "NOT_ESTABLISHED", "complete_transient_trace": False}


def directory_observed_trace(report, rows, birth, initial_ns, final_ns, changes,
                             begin_ms, end_ms, exact_identity=None, phase_activity=False):
    """Bounded consistency of the exact owned TEMP namespace, not attribution.

    Every raw notice is retained. Consecutive namespace operations of one
    kind may share a terminal directory notice, even when their separately
    captured parent mtimes differ. The exact intermediate states must still
    appear in the observed parent captures and fit the real periodic chain.
    A standalone notice or a sampled state with no namespace support fails.
    This contract does not claim complete transient operation visibility.
    The caller separately proves the root's exact ordinary identity.
    """
    if phase_activity:
        return owned_temp_root_activity(report, rows, birth, initial_ns, final_ns, changes,
                                        begin_ms, end_ms, exact_identity)
    reasons, groups, segments, coalesced = set(), [], [], []
    distinct, cohorts = [], []
    def check(ok, why):
        if not ok:
            raise ValueError(why)
    try:
        check(all(type(x) is int and x > 0 for x in (birth, initial_ns, final_ns))
              and initial_ns % 100 == final_ns % 100 == 0,
              "unknown-temp-root-time")
        previous_tick = initial_ns // 100 + EPOCH_TICKS
        lo, hi = EPOCH_TICKS + begin_ms * 10000, EPOCH_TICKS + (end_ms + 1) * 10000
        check(type(begin_ms) is int and type(end_ms) is int and 0 < end_ms - begin_ms <= 90000,
              "invalid-child-phase")
        files = {r["relative_path"]: r for r in report["observed_file_pairs"]}
        check(len(files) == len(report["observed_file_pairs"]) and
              all(temp_file_name(name) and r["type"] == "ordinary-file"
                  and r["complete_observed_lifecycle"] for name, r in files.items()),
              "unproved-file-lifecycle")
        check(len(rows) <= DETAIL_LIMIT, "notification-detail-limit")
        pending, created, removed, identities = [], {}, set(), set()
        previous_received = lo
        last_parent_tick = previous_tick
        for index, row in enumerate(rows, 1):
            name, kind, received = row["relative_path"], row["kind"], row["received_utc_ticks"]
            check(row["sequence"] == index and type(received) is int and
                  lo <= received < hi and received >= previous_received,
                  "namespace-sequence-or-phase")
            previous_received = received
            if name in files:
                if kind in ("Created", "Deleted"):
                    parent = row["namespace_parent_metadata"]
                    next_received = rows[index]["received_utc_ticks"] if index < len(rows) else None
                    check(bounded_parent_capture(row, birth, lo, hi, next_received),
                          "namespace-parent-identity-or-capture-time")
                    tick = parent["mtime_ticks"]
                    check(last_parent_tick <= tick, "namespace-parent-state-regression")
                    last_parent_tick = tick
                    evidence = {"sequence": index, "kind": kind, "path": name,
                                "received_ticks": received, "parent_mtime_ticks": tick,
                                "parent_capture_begin_ticks": parent["capture_begin_ticks"],
                                "parent_capture_end_ticks": parent["capture_end_ticks"]}
                    if kind == "Created":
                        meta, read = row["event_metadata"], row.get("read", {})
                        born, mtime = meta["birth_ticks"], meta["mtime_ticks"]
                        check(name not in created and meta["status"] == "file"
                              and type(born) is int and type(mtime) is int
                              and lo <= born <= received and born <= tick
                              and born <= mtime <= parent["capture_begin_ticks"],
                              "creation-parent-tick-unproved")
                        created[name] = born
                        identity = read.get("identity")
                        verified = (read.get("status") == "verified"
                                    and files[name]["sha256"] is not None
                                    and read.get("sha256") == files[name]["sha256"]
                                    and read.get("size") == meta["size"] == files[name]["size"]
                                    and read.get("birth_ticks") == born and read.get("mtime_ticks") == mtime
                                    and isinstance(identity, list) and len(identity) == 3
                                    and all(type(x) is int and x > 0 for x in identity)
                                    and identity[2] == (born - EPOCH_TICKS) * 100)
                        if identity is not None:
                            check(isinstance(identity, list) and len(identity) == 3
                                  and all(type(x) is int and x > 0 for x in identity)
                                  and identity[2] == (born - EPOCH_TICKS) * 100
                                  and tuple(identity) not in identities,
                                  "creation-file-identity-conflict")
                            identities.add(tuple(identity))
                        evidence.update(file_birth_ticks=born, file_mtime_ticks=mtime,
                                        verified_creation_metadata=verified,
                                        verified_identity=identity if verified else None)
                    else:
                        check(name in created and name not in removed
                              and row["event_metadata"]["status"] == "absent"
                              and created[name] < tick <= received,
                              "deletion-parent-tick-unproved")
                        removed.add(name)
                    pending.append(evidence)
                elif kind != "Changed":
                    check(False, "unexpected-file-notification")
                continue
            check(name == TEMP_ROOT and kind == "Changed", "outside-temp-directory-notification")
            meta = row["event_metadata"]
            tick = meta["mtime_ticks"]
            check(meta["status"] == "directory" and meta["size"] is None and
                  meta["birth_ticks"] == birth and type(tick) is int and
                  lo <= tick < hi and previous_tick <= tick <= received,
                  "directory-notice-identity-or-time")
            # Each notice must still consume real adjacent namespace work.
            # Multiple independently captured states in this one bounded
            # group are allowed, but no orphan notice or mixed-kind credit.
            check(bool(pending) and len({n["kind"] for n in pending}) == 1
                  and pending[-1]["parent_mtime_ticks"] == tick,
                  "unpaired-directory-notice")
            check(all(previous_tick <= n["parent_mtime_ticks"] <= tick for n in pending),
                  "namespace-parent-state-regression")
            group = {"notice_sequence": index, "mtime_ticks": tick,
                     "received_ticks": received, "namespace": pending}
            groups.append(group)
            kind = pending[0]["kind"]
            if not cohorts or cohorts[-1]["kind"] != kind:
                cohorts.append({"kind": kind, "namespace": [], "notice_sequences": []})
            cohorts[-1]["namespace"].extend(pending)
            cohorts[-1]["notice_sequences"].append(index)
            for event in pending:
                state_tick = event["parent_mtime_ticks"]
                if not distinct or distinct[-1]["mtime_ticks"] != state_tick:
                    distinct.append({"mtime_ticks": state_tick, "namespace_sequences": [],
                                     "notice_sequences": []})
                distinct[-1]["namespace_sequences"].append(event["sequence"])
            distinct[-1]["notice_sequences"].append(index)
            pending = []
            previous_tick = tick
        check(not pending and set(created) == removed == set(files), "unpaired-namespace-events")
        check((previous_tick - EPOCH_TICKS) * 100 == final_ns, "directory-final-tick-uncovered")
        # Each creation parent state needs an exact observed birth or file
        # mtime anchor in the adjacent create cohort. No assumption about
        # when a callback was scheduled relative to the other file's birth.
        # A guarded hash can be UNKNOWN; that is not a claim of equal bytes.
        for cohort in cohorts:
            if cohort["kind"] != "Created":
                continue
            events = cohort["namespace"]
            anchors = {t for event in events for t in
                       (event["file_birth_ticks"], event["file_mtime_ticks"])}
            ticks = {event["parent_mtime_ticks"] for event in events}
            check(ticks <= anchors, "creation-cohort-exact-evidence-unproved")
            coalesced.extend(sorted({event["parent_mtime_ticks"] for event in events
                                    if event["file_birth_ticks"] != event["parent_mtime_ticks"]}))
        current_ns, cursor = initial_ns, 0
        root_rows = [r for r in changes if r["path"] == TEMP_ROOT]
        for row in root_rows:
            check(ISO.smoke_signature(row) == TEMP_DIR_SIGNATURE
                  and len(row["windows_utc_ms"]) == len(row["mtime_pairs_ns"]),
                  "invalid-periodic-temp-signature")
            exact_pairs = row.get("root_read_pairs")
            if exact_identity is not None:
                check(isinstance(exact_pairs, list) and len(exact_pairs) == len(row["mtime_pairs_ns"]),
                      "missing-exact-adjacent-root-reads")
            for index, (window, pair) in enumerate(zip(row["windows_utc_ms"], row["mtime_pairs_ns"])):
                check(len(window) == len(pair) == 2 and all(type(x) is int for x in window + pair)
                      and window[0] <= window[1] and pair[0] == current_ns and pair[1] > pair[0],
                      "periodic-temp-chain-broken")
                exact_window = (exact_transition_window(exact_pairs[index], window, pair, exact_identity)
                                if exact_identity is not None else None)
                covered = []
                while cursor < len(distinct):
                    state = distinct[cursor]
                    tick = state["mtime_ticks"]
                    ns = (tick - EPOCH_TICKS) * 100
                    if ns > pair[1]:
                        break
                    # The live contract binds activity to the real child phase,
                    # not a microsecond gap between two metadata API calls.
                    # Exact adjacent read identities, sequence, sampled chain,
                    # namespace captures and endpoint coverage remain mandatory.
                    in_scope = (begin_ms * 1000000 <= ns < (end_ms + 1) * 1000000
                                if phase_activity else
                                bounded_state_time(ns, state, rows, *exact_window) if exact_window is not None
                                else window[0] * 1000000 <= ns < (window[1] + 1) * 1000000)
                    check(current_ns < ns and in_scope,
                          "directory-tick-outside-real-phase" if phase_activity else
                          "directory-tick-outside-actual-sample-window")
                    covered.append(dict(state))
                    cursor += 1
                check(bool(covered) and (covered[-1]["mtime_ticks"] - EPOCH_TICKS) * 100 == pair[1],
                      "unexplained-periodic-directory-tick")
                segment = {"window_utc_ms": window, "mtime_pair_ns": pair,
                           "covered_observed_states": covered}
                if exact_window is not None:
                    segment.update(exact_root_read_pair=exact_pairs[index],
                                   observed_transition_window_utc_ns=exact_window)
                segments.append(segment)
                current_ns = pair[1]
        check(cursor == len(distinct) and current_ns == final_ns,
              "directory-notice-or-endpoint-not-covered")
        check(sum(r["count"] for r in report["directory_counts"]) == len(segments)
              and sum(r["count"] for r in report["directory_notifications"]) == len(groups)
              and len(segments) <= len(distinct) <= len(created) + len(removed)
              and len(groups) <= len(created) + len(removed),
              "raw-directory-count-evidence-differs")
    except (KeyError, IndexError, TypeError, ValueError, RuntimeError) as error:
        reasons.add(str(error) if isinstance(error, (ValueError, RuntimeError)) else type(error).__name__)
    return {"passed": not reasons, "errors": sorted(reasons),
            "notice_groups": groups, "distinct_states": distinct, "namespace_cohorts": cohorts,
            "coalesced_creation_ticks": coalesced, "bounded_parent_capture_required": True,
            "periodic_segments": segments, "exact_parent_ticks_required": True,
            "exact_adjacent_root_reads_required": exact_identity is not None,
            "one_to_one_parent_mtime_notice_required": False,
            "contract": "OWNED_TEMP_PHASE_ACTIVITY" if phase_activity else "OWNED_TEMP_NAMESPACE_CONSISTENCY",
            "local_tick_order_required": not phase_activity,
            "root_endpoint_identity_verified": False,
            "writer_attribution": "NOT_ESTABLISHED", "complete_transient_trace": False}


def directory_lifecycle_proof(report, rows, before, after, changes, begin_ms, end_ms,
                              require_exact_reads=False, phase_activity=False):
    # This scope is the already guarded, separately provisioned ordinary
    # Temp child only. Do not supply directory credit for a profile alias,
    # reparse path, changed root identity, or incomplete endpoint snapshot.
    try:
        require(not phase_activity or require_exact_reads, "phase-activity-requires-exact-root-reads")
        initial, final = before[0][TEMP_ROOT], after[0][TEMP_ROOT]
        require(not before[1] and not after[1] and initial[0] == final[0] == "directory"
                and initial[:-1] == final[:-1] and len(initial) == len(final) == 5,
                "temp-root-identity-or-snapshot")
        require(all(type(x) is int and x > 0 for x in initial[1:] + final[1:])
                and all(x % 100 == 0 for x in (initial[-2], initial[-1], final[-1])),
                "unknown-temp-root-time")
        proof = directory_observed_trace(report, rows, initial[-2] // 100 + EPOCH_TICKS,
                                         initial[-1], final[-1], changes, begin_ms, end_ms,
                                         exact_identity=initial[:-1] if require_exact_reads else None,
                                         phase_activity=phase_activity)
        proof["root_endpoint_identity_verified"] = True
        return proof
    except (KeyError, IndexError, TypeError, ValueError, RuntimeError) as error:
        return {"passed": False, "errors": [str(error)], "notice_groups": [],
                "distinct_states": [], "namespace_cohorts": [], "periodic_segments": [],
                "coalesced_creation_ticks": [], "root_endpoint_identity_verified": False,
                "contract": "OWNED_TEMP_NAMESPACE_CONSISTENCY",
                "writer_attribution": "NOT_ESTABLISHED", "complete_transient_trace": False}


def bind_directory_proof(report, rows, before, after, changes, begin_ms, end_ms,
                         require_exact_reads=False, phase_activity=False):
    proof = directory_lifecycle_proof(report, rows, before, after, changes, begin_ms, end_ms,
                                      require_exact_reads=require_exact_reads, phase_activity=phase_activity)
    report["directory_lifecycle_proof"] = proof
    if not proof["passed"]:
        report["passed"] = False
        report["reasons"] = sorted(set(report["reasons"]) | {"unproved-directory-lifecycle-evidence"})
    return report


def temp_comparison_key(row, phase_activity=False):
    counts = row["event_counts"]
    # Changed callback multiplicity is not a content or identity equality.
    # Created/Deleted counts, ordinary type, size and suffix still pair.
    return (row["type"], row["suffix"], row["size"], tuple(sorted(
        (kind, count) for kind, count in counts.items() if not phase_activity or kind != "Changed")))


def compare_directory_lifecycles(actual, control, phase_activity=False):
    """Pair the namespace cohorts without equating notice or sample counts."""
    try:
        def topology(report):
            proof = report["directory_lifecycle_proof"]
            if (not proof["passed"] or not proof["root_endpoint_identity_verified"]
                    or phase_activity and (proof.get("contract") != "OWNED_TEMP_PHASE_ACTIVITY"
                                           or proof.get("directory_notice_pairing_required") is not False)):
                raise ValueError("individual-directory-proof-failed")
            files = {r["relative_path"]: r for r in report["observed_file_pairs"]}
            labels, counters, cohorts = {}, Counter(), []
            if phase_activity:
                # Retain file matching by type/size/lifecycle and known SHA,
                # without using directory notices to impose a cross-run topology.
                for row in sorted(files.values(), key=lambda r: (r["sha256"] is None,
                                  r["sha256"] or "", r["relative_path"])):
                    key = temp_comparison_key(row, True)
                    counters[key] += 1
                    labels[row["relative_path"]] = (key, counters[key])
                return cohorts, {label: files[path] for path, label in labels.items()}
            for cohort in proof["namespace_cohorts"]:
                operations = []
                for event in cohort["namespace"]:
                    path = event["path"]
                    row = files[path]
                    key = temp_comparison_key(row, phase_activity)
                    if event["kind"] == "Created":
                        counters[key] += 1
                        labels[path] = (key, counters[key])
                    operations.append((event["kind"], labels[path]))
                cohorts.append(tuple(sorted(operations)))
            return cohorts, {label: files[path] for path, label in labels.items()}
        aa, a = topology(actual)
        cc, c = topology(control)
        if aa != cc or a.keys() != c.keys():
            raise ValueError("namespace-topology-mismatch")
        pairs = [{"actual_path": a[key]["relative_path"], "control_path": c[key]["relative_path"],
                  "signature": key, "actual_sha256": a[key]["sha256"],
                  "control_sha256": c[key]["sha256"],
                  "content_status": ("VERIFIED_READS_EQUAL" if a[key]["sha256"]
                                     and a[key]["sha256"] == c[key]["sha256"]
                                     else "MISMATCH" if a[key]["sha256"] and c[key]["sha256"]
                                     else "UNKNOWN")}
                 for key in sorted(a, key=repr)]
        if any(p["content_status"] == "MISMATCH" for p in pairs):
            raise ValueError("known-content-mismatch")
        known_equal = bool(pairs) and all(p["content_status"] == "VERIFIED_READS_EQUAL" for p in pairs)
        return {"passed": True, "errors": [], "namespace_states": None if phase_activity else len(aa),
                "one_to_one_namespace_paths": [] if phase_activity else pairs,
                "file_pairs_without_directory_pairing": pairs if phase_activity else [],
                "directory_notice_pairing_required": not phase_activity,
                "all_known_hashes_match": known_equal,
                "actual_periodic_segments": len(actual["directory_lifecycle_proof"]["periodic_segments"]),
                "control_periodic_segments": len(control["directory_lifecycle_proof"]["periodic_segments"]),
                "actual_notice_groups": len(actual["directory_lifecycle_proof"]["notice_groups"]),
                "control_notice_groups": len(control["directory_lifecycle_proof"]["notice_groups"]),
                "contract": "OWNED_TEMP_PHASE_ACTIVITY" if phase_activity else "OWNED_TEMP_NAMESPACE_CONSISTENCY",
                "writer_attribution": "NOT_ESTABLISHED"}
    except (KeyError, TypeError, ValueError) as error:
        return {"passed": False, "errors": [str(error) if isinstance(error, ValueError)
                                            else type(error).__name__],
                "all_known_hashes_match": False, "writer_attribution": "NOT_ESTABLISHED"}


def compare_cases(actual, control, same_environment, same_inputs, same_engine, strict_directory=False,
                  phase_activity=False):
    errors = []
    if phase_activity and not strict_directory:
        errors.append("missing-phase-activity-proof")
    if not actual["passed"] or not control["passed"]:
        errors.append("individual-evidence-failed")
    if not (same_environment and same_inputs and same_engine):
        errors.append("control-identity-mismatch")
    def signature(row):
        return temp_comparison_key(row, phase_activity)
    def group(report):
        result = {}
        for row in report["observed_file_pairs"]:
            result.setdefault(signature(row), []).append(row)
        return result
    a, c = group(actual), group(control)
    matched = []
    # No filename equivalence and no cross-type/size/count credit.
    # All group cardinalities must match. If either side exposes a
    # different known hash in the group, UNKNOWN cannot hide it.
    for key in sorted(a.keys() | c.keys(), key=repr):
        aa, cc = a.get(key, []), c.get(key, [])
        digests = {row["sha256"] for row in aa + cc if row["sha256"] is not None}
        if (len(aa) != len(cc) or key[2] is None
                or any(not row["complete_observed_lifecycle"] for row in aa + cc)):
            errors.append("unmatched-type-size-lifecycle-count")
        if len(digests) > 1:
            errors.append("known-content-mismatch")
        # Keep the evidence status of EVERY file. This is not claiming
        # equal bytes for missing reads or unique writer attribution.
        ordered_a = sorted(aa, key=lambda row: (row["sha256"] is None, row["sha256"] or "", row["relative_path"]))
        ordered_c = sorted(cc, key=lambda row: (row["sha256"] is None, row["sha256"] or "", row["relative_path"]))
        one_to_one = [{"actual_path": x["relative_path"], "control_path": y["relative_path"],
                       "actual_sha256": x["sha256"], "control_sha256": y["sha256"],
                       "content_status": ("VERIFIED_READS_EQUAL" if x["sha256"] and x["sha256"] == y["sha256"]
                                          else "MISMATCH" if x["sha256"] and y["sha256"] else "UNKNOWN")}
                      for x, y in zip(ordered_a, ordered_c)]
        matched.append({"signature": key, "actual": aa, "control": cc,
                        "one_to_one": one_to_one, "counts_equal": len(aa) == len(cc),
                        "known_digest_conflict": len(digests) > 1,
                        "content_status": ("VERIFIED_READS_EQUAL" if aa and cc and len(digests) == 1
                                           and all(row["sha256"] for row in aa + cc) else "UNKNOWN")})
    directory_proof = compare_directory_lifecycles(actual, control, phase_activity) if strict_directory else None
    if strict_directory and not directory_proof["passed"]:
        errors.append("unproved-directory-lifecycle-evidence")
    excess, resolved = [], []
    for field in ("directory_counts", "directory_notifications"):
        def counts(report):
            return Counter({tuple(row["signature"]): row["count"] for row in report[field]})
        aa, cc = counts(actual), counts(control)
        for key, n in aa.items():
            if n > cc[key]:
                item = {"source": field, "signature": key, "actual": n, "control": cc[key]}
                # Only exact owned TEMP counts backed by BOTH bounded
                # namespace/periodic proofs can differ. A known hash conflict
                # is already fatal; unknown content stays explicitly unknown.
                explained = ((field == "directory_counts" and key == TEMP_DIR_SIGNATURE
                              and strict_directory and directory_proof["passed"]
                              and n == directory_proof["actual_periodic_segments"]
                              and cc[key] == directory_proof["control_periodic_segments"])
                             or (field == "directory_notifications" and key == (TEMP_ROOT, "Changed")
                                 and strict_directory and directory_proof["passed"]
                                 and n == directory_proof["actual_notice_groups"]
                                 and cc[key] == directory_proof["control_notice_groups"]))
                if not errors and explained:
                    resolved.append(item)
                else:
                    excess.append(item)
    if excess:
        errors.append("unexplained-directory-excess")
    # Retain original limits on each evidence channel; raw notification
    # detail is additional evidence, not another 256-count allowance.
    if any(report["periodic_total"] > DETAIL_LIMIT or report["notifications"] > DETAIL_LIMIT
           for report in (actual, control)):
        errors.append("detail-limit")
    return {"passed": not errors, "errors": sorted(set(errors)), "matched_lifecycles": matched,
            "directory_excess": excess, "resolved_directory_excess": resolved,
            "raw_directory_excess": [*excess, *resolved],
            "directory_lifecycle_comparison": directory_proof,
            "same_environment": same_environment,
            "same_inputs": same_inputs, "same_engine": same_engine,
            "writer_attribution": "NOT_ESTABLISHED", "complete_transient_trace": False,
            "raw_evidence_preserved": True, "only_exact_owned_temp_contract": True}


def contract_self_tests():
    # Synthetic metadata tests do not modify filesystem timestamps or
    # substitute for the two real WinPS calls.
    dirs = {name: ("directory", 1, i + 1, 100, 100)
            for i, name in enumerate((".", "startup", "Temp",
                                     "startup/AppData", "startup/AppData/Roaming",
                                     "escape-sentinel"))}
    before = (dirs, set())
    maximum = {"files_changed": 0, "directories_changed": 0, "removed": 0, "incomplete": []}
    start, end = 1000, 2000
    sampling = {"passed": True, "max_window_ms": 40}
    sha = "a" * 64
    def event(name, kind, i, size=60, digest=sha):
        gone = kind == "Deleted"
        meta = {"status": "absent" if gone else "file", "size": None if gone else size,
                "birth_ticks": None if gone else 100, "mtime_ticks": None if gone else 101}
        row = {"relative_path": name, "kind": kind, "sequence": i,
               "received_utc_ticks": EPOCH_TICKS + start * 10000 + i * 10,
               "event_metadata": meta}
        if not gone:
            row["read"] = ({"status": "verified", "size": size, "birth_ticks": 100,
                            "mtime_ticks": 101, "identity": [1, i // 3 + 1, 100], "sha256": digest}
                           if digest else {"status": "unknown-disappeared"})
        return row
    def life(name, size=60, digest=sha):
        # Use a single verified identity for the entire file lifecycle.
        rows = [event(name, kind, i, size, digest) for i, kind in enumerate(("Created", "Changed", "Deleted"), 1)]
        return rows
    def seq(rows):
        for i, row in enumerate(rows, 1):
            row["sequence"] = i
            row["received_utc_ticks"] = EPOCH_TICKS + start * 10000 + i * 10
        return rows
    def report(rows, after=None, errors=None, maximum_value=None, changes=None, sample=None, host=None):
        return assessment(rows, errors or [], before, after or before,
                          maximum_value or maximum, host or set(), changes or [],
                          start, end, sample or sampling)
    def cmp(a, c):
        return compare_cases(a, c, True, True, True)
    ar = life(TEMP_PREFIX + "random-a.ps1") + life(TEMP_PREFIX + "random-b.psm1", digest=None)
    cr = life(TEMP_PREFIX + "different-c.ps1") + life(TEMP_PREFIX + "different-d.psm1", digest=None)
    a, c = report(seq(ar)), report(seq(cr))
    good = cmp(a, c)
    require(good["passed"] and any(row["content_status"] == "UNKNOWN"
            for row in good["matched_lifecycles"]), "Positive lifecycle/unknown-hash test failed")
    tests = 1
    def reject(label, actual, control=c):
        nonlocal tests
        require(not cmp(actual, control)["passed"], "Contract negative accepted: " + label)
        tests += 1
    reject("unmatched-arbitrary", report(seq(deepcopy(ar) + life(TEMP_PREFIX + "arbitrary.txt", 17))))
    reject("same-total-wrong-type", report(seq(life(TEMP_PREFIX + "other.txt") + deepcopy(ar[3:]))))
    reject("same-total-wrong-size", report(seq(life(TEMP_PREFIX + "other.ps1", 61) + deepcopy(ar[3:]))))
    reject("known-hash-diff", report(seq(life(TEMP_PREFIX + "other.ps1", digest="b" * 64) + deepcopy(ar[3:]))))
    bad = deepcopy(ar); bad.pop(2)
    reject("missing-delete", report(seq(bad)))
    bad = deepcopy(ar); bad[0]["read"] = {"status": "unsafe-or-read-error"}
    reject("unsafe-read-not-unknown", report(seq(bad)))
    bad = deepcopy(ar)
    for row in bad[:2]:
        row["event_metadata"] = {"status": "gone", "size": None, "birth_ticks": None, "mtime_ticks": None}
        row["read"] = {"status": "unknown-disappeared"}
    reject("47176135758-same-count-but-unproved-size", report(seq(bad)))
    # The earlier collector did see 60-byte add/remove snapshots, but
    # that alone is NOT a complete ordered notification lifecycle.
    old_sampled = []
    for name in (TEMP_PREFIX + "old-random.ps1", TEMP_PREFIX + "old-random.psm1"):
        old_sampled += [
            {"path": name, "change": "added", "before": None, "after": "file",
             "before_size": None, "size": 60, "windows_utc_ms": [[1100, 1200]],
             "mtime_pairs_ns": [[None, 100]]},
            {"path": name, "change": "removed", "before": "file", "after": None,
             "before_size": 60, "size": None, "windows_utc_ms": [[1200, 1300]],
             "mtime_pairs_ns": [[100, None]]}]
    reject("47176135758-periodic-only-equal-counts", report([], changes=old_sampled,
           maximum_value=dict(maximum, files_changed=2)))
    reject("watch-overflow", report(ar, errors=["InternalBufferOverflowException"]))
    reject("sampling-gap", report(ar, sample={"passed": False, "max_window_ms": 151}))
    reject("host-delta", report(ar, host={"TEMP"}))
    reject("outside-temp-file", report(seq(deepcopy(ar) + life("escape-sentinel/unowned.txt"))))
    for mode in ("startup", "yes", "whatif"):
        profile = "startup/AppData/Local/Microsoft/Windows/PowerShell/StartupProfileData-NonInteractive"
        extra = life(profile, 64)[:2]  # exact observed no-Delete shape
        after = (dict(dirs, **{profile: ("file", 64, 1, 9, 100, 101)}), set())
        reject("47183358955-profile-residue-" + mode, report(seq(deepcopy(ar) + extra), after=after))
    after = (dict(dirs, **{TEMP_PREFIX + "left.ps1": ("file", 60, 1, 9, 100, 101)}), set())
    reject("temp-residue", report(ar, after=after))
    bad = deepcopy(ar); bad[0]["received_utc_ticks"] = EPOCH_TICKS + (end + 100) * 10000
    reject("outside-child-phase", report(bad))
    # The old unexplained 2/1 directory mtime failure still fails even
    # with an otherwise completely matched TEMP file lifecycle.
    def mtime(n, path=TEMP_ROOT):
        return {"path": path, "change": "mtime-changed", "before": "directory",
                "after": "directory", "before_size": None, "size": None,
                "windows_utc_ms": [[1100, 1200]] * n, "mtime_pairs_ns": [[100, 200]] * n}
    dmax = dict(maximum, directories_changed=1)
    reject("47170622753-root-mtime-2-versus-1",
           report(ar, maximum_value=dmax, changes=[mtime(2)]),
           report(cr, maximum_value=dmax, changes=[mtime(1)]))
    reject("47170622753-original-shared-root-2-versus-1",
           report(ar, maximum_value=dmax, changes=[mtime(2, "startup")]),
           report(cr, maximum_value=dmax, changes=[mtime(1, "startup")]))
    require(not compare_cases(a, c, False, True, True)["passed"]
            and not compare_cases(a, c, True, False, True)["passed"]
            and not compare_cases(a, c, True, True, False)["passed"], "Control identity negative accepted")
    tests += 3
    profile_rows = [mtime(1, "startup/AppData")]
    reject("even-matched-profile-directory-change",
           report(ar, maximum_value=dmax, changes=profile_rows),
           report(cr, maximum_value=dmax, changes=profile_rows))
    changed_dirs = dict(dirs)
    changed_dirs["startup/AppData"] = (*dirs["startup/AppData"][:-1], 200)
    reject("profile-directory-endpoint-change", report(ar, after=(changed_dirs, set())))
    reject("exact-path-snapshot-loss", report(ar, maximum_value=dict(
           maximum, incomplete=["disappeared-during-sample"])))
    missing = FileNotFoundError()
    unavailable = ISO.CacheUnavailable("open-failed")
    require(explicit_disappearance(missing, None, 2, True, True)
            and explicit_disappearance(unavailable, "open-failed", 2, True, True),
            "Explicit missing-leaf positive rejected")
    tests += 2
    for error, reason, code, absent, parent_ok in (
            (unavailable, "open-failed", 5, True, True),
            (unavailable, "open-failed", 32, True, True),
            (unavailable, "open-failed", 0, True, True),
            (ISO.CacheUnavailable("metadata-changed-before-read"), "metadata-changed-before-read", 2, True, True),
            (ISO.CacheUnavailable("not-verified-single-link-file"), "not-verified-single-link-file", 2, True, True),
            (missing, None, 2, False, True),
            (missing, None, 2, True, False)):
        require(not explicit_disappearance(error, reason, code, absent, parent_ok),
                "Ambiguous read failure accepted")
        tests += 1
    emit("R4_TEMP_CONTRACT_SELF_TEST", {"passed": True, "cases": tests,
         "known_sha_mismatch_rejected": True, "unknown_size_rejected": True,
         "unknown_sha_is_not_content_equality": True, "old_failures_retained": True})




def sampling_self_tests():
    def trace(first_wall=10_000_000, second_begin=25_000_000, second_wall=10_000_000,
              limit=SAMPLE_WINDOW_NS):
        value = SampleTrace(limit)
        origin = 1_000_000_000
        utc = 10_000_000_000
        value.record(origin, origin, utc, origin + first_wall, utc + first_wall,
                     {"snapshot_ns": first_wall, "thread_cpu_ns": 1000})
        value.record(origin + SAMPLE_INTERVAL_NS, origin + second_begin, utc + second_begin,
                     origin + second_begin + second_wall, utc + second_begin + second_wall,
                     {"snapshot_ns": second_wall, "thread_cpu_ns": 1000})
        return value
    good = trace()
    require(good.report(10000, 10035)["passed"] and good.max_window_ns == 35_000_000,
            "Complete timing evidence rejected")
    require(trace(second_begin=140_000_000).report(10000, 10150)["passed"],
            "Exact 150 ms limit rejected")
    late = trace(second_begin=140_000_001)
    require(not late.report(10000, 10150)["passed"]
            and late.over_limit[0]["window_ns"] == 150_000_001
            and late.over_limit[0]["wake_late_ns"] == 115_000_001
            and late.over_limit[0]["previous_sample_wall_ns"] == 10_000_000,
            "Precise over-limit interval not rejected/retained")
    require(not trace(first_wall=160_000_000, second_begin=180_000_000).report(10000, 10190)["passed"],
            "First slow sample was not rejected")
    require(not trace(second_begin=5_000_000).report(10000, 10015)["passed"],
            "Overlapping history accepted")
    require(not good.report(9999, 10035)["passed"] and not good.report(10000, 10036)["passed"],
            "Missing coverage accepted")
    # Real negative control of the clock/sampler itself, never a WinPS
    # launch and never credit for the actual pair.
    stop = threading.Event()
    actual = SampleTrace()
    def delayed(due):
        start, utc = time.monotonic_ns(), time.time_ns()
        if actual.samples == 0:
            stop.wait(0.17)
            stop.set()
        actual.record(due, start, utc, time.monotonic_ns(), time.time_ns(), {"negative_control_ns": 0})
    periodic_samples(stop, delayed)
    require(not actual.report(actual.first_ms, actual.last_ms)["passed"]
            and actual.max_window_ns > SAMPLE_WINDOW_NS and actual.over_limit,
            "Real delayed-sampler negative was not rejected")
    owned = trace(second_begin=490_000_000, limit=OWNED_TEMP_WINDOW_NS)
    require(owned.report(10000, 10500)["passed"] and not owned.over_limit
            and owned.report(10000, 10500)["maximum_window_limit_ms"] == 500,
            "Owned trace exact 500 ms rejected")
    late_owned = trace(second_begin=490_000_001, limit=OWNED_TEMP_WINDOW_NS)
    require(not late_owned.report(10000, 10500)["passed"]
            and late_owned.over_limit[0]["window_ns"] == OWNED_TEMP_WINDOW_NS + 1,
            "Owned trace 500 ms plus one ns accepted")
    require(not trace(second_begin=490_000_000).report(10000, 10500)["passed"],
            "Generic trace bound changed")
    require(not owned.report(9999, 10500)["passed"], "Owned trace missing coverage accepted")
    require(not trace(second_begin=5_000_000, limit=OWNED_TEMP_WINDOW_NS).report(10000, 10015)["passed"],
            "Owned trace overlapping history accepted")
    emit("R4_TEMP_SAMPLE_TIMING_SELF_TEST", {"passed": True, "cases": 13,
         "real_delay_negative": actual.report(actual.first_ms, actual.last_ms),
         "legacy_limit_ms_unchanged": 150, "owned_limit_ms": 500})


def directory_proof_self_tests():
    # Reproduce the observed 3:2 shape with exact, independently captured
    # synthetic parent ticks. These tests cannot supply release evidence.
    def fixture(label, sampled, start=1000):
        lo = EPOCH_TICKS + start * 10000
        birth = lo - 10000
        initial = {".": ("directory", 1, 1, 100, 100),
                   TEMP_ROOT: ("directory", 1, 2, (birth - EPOCH_TICKS) * 100,
                               (birth - EPOCH_TICKS) * 100)}
        rows = []
        def meta(status, t=None, born=None, size=None):
            return {"status": status, "size": size, "birth_ticks": born, "mtime_ticks": t}
        def append(kind, path, tick, file_meta, parent=None, read=None):
            row = {"sequence": len(rows) + 1, "received_utc_ticks": tick + len(rows) + 1,
                   "kind": kind, "relative_path": path, "event_metadata": file_meta}
            if parent is not None:
                row["namespace_parent_metadata"] = dict(
                    parent, capture_begin_ticks=row["received_utc_ticks"],
                    capture_end_ticks=row["received_utc_ticks"])
            if read is not None:
                row["read"] = read
            rows.append(row)
        states = []
        for index, offset in enumerate((100, 800)):
            create, delete = lo + offset * 10000, lo + (offset + 1) * 10000
            paths = [TEMP_PREFIX + label + str(index) + ext for ext in (".ps1", ".psm1")]
            parent = meta("directory", create, birth)
            for file_index, path in enumerate(paths):
                value = meta("file", create, create, 60)
                read = {**value, "status": "verified", "sha256": "a" * 64,
                        "identity": [1, index * 2 + file_index + 3, (create - EPOCH_TICKS) * 100]}
                append("Created", path, create, value, parent, read)
                append("Changed", path, create, value, read=read)
                append("Changed", TEMP_ROOT, create, parent)
            parent = meta("directory", delete, birth)
            for path in paths:
                append("Deleted", path, delete, meta("absent"), parent)
            append("Changed", TEMP_ROOT, delete, parent)
            states += [create, delete]
        final = dict(initial)
        final[TEMP_ROOT] = (*initial[TEMP_ROOT][:-1], (states[-1] - EPOCH_TICKS) * 100)
        changes = [{"path": TEMP_ROOT, "change": "mtime-changed", "before": "directory",
                    "after": "directory", "before_size": None, "size": None,
                    "windows_utc_ms": [], "mtime_pairs_ns": []}]
        prev = initial[TEMP_ROOT][-1]
        first = 0
        for index in sampled:
            value = (states[index] - EPOCH_TICKS) * 100
            changes[0]["mtime_pairs_ns"].append([prev, value])
            changes[0]["windows_utc_ms"].append([
                (states[first] - EPOCH_TICKS) // 10000 - 1,
                (states[index] - EPOCH_TICKS) // 10000 + 1])
            prev, first = value, index + 1
        return {"rows": rows, "before": (initial, set()), "after": (final, set()), "changes": changes,
                "maximum": {"files_changed": 0, "directories_changed": 1, "removed": 0, "incomplete": []},
                "start": start, "end": start + 1000, "sampling": {"passed": True}, "host": set(),
                "errors": []}
    def result(x):
        base = assessment(x["rows"], x["errors"], x["before"], x["after"], x["maximum"], x["host"],
                          x["changes"], x["start"], x["end"], x["sampling"])
        return bind_directory_proof(base, x["rows"], x["before"], x["after"],
                                    x["changes"], x["start"], x["end"])
    def compare(a, c):
        return compare_cases(result(a), result(c), True, True, True, strict_directory=True)
    a, c = fixture("actual", [0, 1, 3]), fixture("control", [1, 3])
    accepted = compare(a, c)
    require(accepted["passed"] and accepted["resolved_directory_excess"] == [
        {"source": "directory_counts", "signature": TEMP_DIR_SIGNATURE, "actual": 3, "control": 2}],
        "Exact witnessed directory coalescing rejected")
    require(not compare_cases(result(a), result(c), True, True, True)["passed"],
            "Old strict raw-count negative was lost")
    cases = 2
    def reject(label, bad, control=c):
        nonlocal cases
        require(not compare(bad, control)["passed"], "Directory proof negative accepted: " + label)
        cases += 1
    # Replay the second create pair's observed shape, including the exact
    # +16763 tick offset from run 47258944803. The capture bounds here are
    # SYNTHETIC; the old log did not record them and cannot become a pass.
    race = deepcopy(a)
    first, second = race["rows"][9], race["rows"][12]
    tick = first["namespace_parent_metadata"]["mtime_ticks"]
    born = tick - 16763
    first["received_utc_ticks"] = born
    first["namespace_parent_metadata"].update(capture_begin_ticks=born,
                                               capture_end_ticks=tick)
    for row in (first, race["rows"][10], second, race["rows"][13]):
        mtime = born if row["relative_path"] == first["relative_path"] else tick
        row["event_metadata"] = dict(row["event_metadata"], birth_ticks=born, mtime_ticks=mtime)
        row["read"] = dict(row["read"], birth_ticks=born, mtime_ticks=mtime,
                           identity=[*row["read"]["identity"][:2], (born - EPOCH_TICKS) * 100])
    # The second file receipt precedes the first directory notice in
    # neither trace; both distinct raw Changed notifications are required.
    require(compare(race, c)["passed"] and
            result(race)["directory_lifecycle_proof"]["coalesced_creation_ticks"] == [tick],
            "Bounded coalesced creation shape rejected")
    cases += 1
    for key in ("capture_begin_ticks", "capture_end_ticks"):
        bad = deepcopy(race)
        bad["rows"][9]["namespace_parent_metadata"].pop(key)
        reject("missing-capture-bound-" + key, bad)
    bad = deepcopy(race)
    bad["rows"][9]["namespace_parent_metadata"]["capture_end_ticks"] = tick - 1
    reject("parent-mtime-after-capture", bad)
    bad = deepcopy(race)
    bad["rows"][9]["namespace_parent_metadata"]["capture_end_ticks"] = bad["rows"][10]["received_utc_ticks"] + 1
    reject("capture-after-next-serialized-receipt", bad)
    bad = deepcopy(race)
    bad["rows"][9]["namespace_parent_metadata"]["capture_begin_ticks"] = born - 1
    reject("capture-before-receipt", bad)
    bad = deepcopy(race)
    bad["rows"][9]["namespace_parent_metadata"]["capture_end_ticks"] = EPOCH_TICKS + (bad["end"] + 1) * 10000
    reject("capture-outside-phase", bad)
    bad = deepcopy(race)
    for row in (bad["rows"][12], bad["rows"][13]):
        row["event_metadata"]["mtime_ticks"] = born
        row["read"]["mtime_ticks"] = born
    reject("missing-exact-later-file-anchor", bad)
    bad = deepcopy(race)
    bad["rows"][9]["namespace_parent_metadata"]["birth_ticks"] += 1
    reject("coalesced-wrong-parent-identity", bad)
    # Explicit unknown reads still need the same positive event metadata,
    # complete lifecycle, exact directory chain and no known SHA conflict.
    # They do not provide content equality or writer attribution.
    unknown = deepcopy(race)
    for row in unknown["rows"]:
        if row.get("read"):
            row["read"] = {"status": "unknown-disappeared"}
    uc = compare(unknown, c)
    require(uc["passed"] and not uc["directory_lifecycle_comparison"]["all_known_hashes_match"]
            and all(pair["content_status"] == "UNKNOWN" for pair in
                    uc["directory_lifecycle_comparison"]["one_to_one_namespace_paths"])
            and all(row["content_status"] == "UNKNOWN" for row in uc["matched_lifecycles"]),
            "Explicit unknown SHA was rejected or presented as content equality")
    cases += 1
    bad = deepcopy(unknown)
    bad["rows"][9]["read"] = {"status": "unsafe-or-read-error"}
    reject("unsafe-read-is-not-unknown", bad)
    bad = deepcopy(race)
    for row in (bad["rows"][9], bad["rows"][10]):
        row["read"]["sha256"] = "b" * 64
    reject("known-hash-conflict-cannot-be-coalesced", bad)
    bad = deepcopy(a)
    bad["rows"][0].pop("namespace_parent_metadata")
    reject("missing-parent-metadata", bad)
    bad = deepcopy(a)
    bad["rows"][0]["namespace_parent_metadata"]["mtime_ticks"] += 1
    reject("different-parent-tick", bad)
    bad = deepcopy(a)
    bad["rows"][0]["namespace_parent_metadata"]["birth_ticks"] += 1
    reject("different-parent-identity", bad)
    bad = deepcopy(a)
    bad["rows"][2]["event_metadata"]["mtime_ticks"] += 1
    reject("directory-mtime-without-exact-namespace-evidence", bad)
    bad = deepcopy(a)
    extra = deepcopy(bad["rows"][-1])
    extra["sequence"] += 1
    extra["received_utc_ticks"] += 1
    bad["rows"].append(extra)
    reject("unassociated-extra-directory-notice-even-if-both-equal", bad, bad)
    bad = deepcopy(a)
    bad["rows"][-1]["received_utc_ticks"] = EPOCH_TICKS + (bad["end"] + 2) * 10000
    reject("post-exit-directory-notice", bad)
    bad = deepcopy(a)
    bad["changes"][0]["mtime_pairs_ns"][0][1] += 100
    reject("unknown-periodic-tick", bad)
    bad = deepcopy(a)
    bad["changes"][0]["windows_utc_ms"][0][0] += 20
    reject("tick-outside-sample-window", bad)
    bad = deepcopy(a)
    bad["changes"][0]["mtime_pairs_ns"].pop()
    bad["changes"][0]["windows_utc_ms"].pop()
    reject("uncovered-final-state", bad)
    bad = deepcopy(a)
    bad["sampling"]["passed"] = False
    reject("coalescing-cannot-repair-gap", bad)
    bad = deepcopy(a)
    bad["maximum"]["incomplete"].append("disappeared-during-sample")
    reject("coalescing-cannot-repair-incomplete", bad)
    bad = deepcopy(a)
    bad["after"][0][TEMP_PREFIX + "residue"] = ("file", 60, 1, 99, 100, 100)
    reject("coalescing-cannot-hide-residue", bad)
    bad = deepcopy(a)
    bad["host"].add("NativeTEMP")
    reject("coalescing-cannot-hide-host-change", bad)
    # A second historical creation shape has equal receipt and final
    # directory time. These bounds are synthetic, not old run evidence.
    equal = deepcopy(race)
    equal["rows"][9]["received_utc_ticks"] = tick
    equal["rows"][9]["namespace_parent_metadata"]["capture_begin_ticks"] = tick
    require(compare(equal, c)["passed"], "Equal-receipt creation shape rejected")
    cases += 1
    # Reproduce the exact two distinct observed delete parent ticks with
    # a single terminal directory notice. The intermediate state must
    # still be carried by the real parent capture, not made up from timing.
    merged = deepcopy(a)
    first_delete = merged["rows"][15]
    final_tick = merged["rows"][16]["namespace_parent_metadata"]["mtime_ticks"]
    first_delete["namespace_parent_metadata"]["mtime_ticks"] = final_tick - 7495
    # A positive fixture has a separate periodic sample of this exact
    # intermediate state as well as its final state.
    mid_ns = (final_tick - 7495 - EPOCH_TICKS) * 100
    periodic = merged["changes"][0]
    last_pair = periodic["mtime_pairs_ns"][-1]
    last_window = periodic["windows_utc_ms"][-1]
    periodic["mtime_pairs_ns"][-1:] = [[last_pair[0], mid_ns], [mid_ns, last_pair[1]]]
    periodic["windows_utc_ms"][-1:] = [list(last_window), list(last_window)]
    joined = compare(merged, c)
    require(joined["passed"] and
            any(state["mtime_ticks"] == final_tick - 7495 and not state["notice_sequences"]
                for state in result(merged)["directory_lifecycle_proof"]["distinct_states"]),
            "Exact intermediate deletion state rejected")
    cases += 1
    # A sampled intermediate state without its real parent capture is
    # still unexplained, even though the terminal notice is legitimate.
    bad = deepcopy(merged)
    bad["rows"][15]["namespace_parent_metadata"]["mtime_ticks"] = final_tick
    reject("unexplained-intermediate-periodic-state", bad)
    bad = deepcopy(merged)
    bad["rows"][15]["namespace_parent_metadata"]["mtime_ticks"] = final_tick + 1
    reject("parent-state-regression", bad)
    bad = deepcopy(merged)
    bad["rows"].pop(15)
    for i, row in enumerate(bad["rows"], 1):
        row["sequence"] = i
    reject("missing-delete-even-with-final-notice", bad)
    bad = deepcopy(merged)
    bad["after"][0][TEMP_ROOT] = ("directory", 1, 99, *bad["after"][0][TEMP_ROOT][-2:])
    reject("replaced-temp-root", bad)
    bad = deepcopy(merged)
    bad["errors"].append("InternalBufferOverflowException")
    reject("directory-credit-cannot-hide-overflow", bad)
    bad = deepcopy(merged)
    bad["rows"][9]["relative_path"] = "startup/escape.ps1"
    reject("outside-exact-temp-namespace", bad)
    bad = deepcopy(merged)
    bad["before"][0]["profile"] = ("directory", 1, 10, 100, 100)
    bad["after"][0]["profile"] = ("directory", 1, 10, 100, 200)
    reject("profile-root-change", bad)
    bad = deepcopy(race)
    bad["rows"][12]["read"]["identity"] = bad["rows"][9]["read"]["identity"]
    bad["rows"][13]["read"]["identity"] = bad["rows"][9]["read"]["identity"]
    reject("two-paths-one-identity", bad)
    # A clean pair with one merged create notice rather than two still
    # consumes the same ordered namespace cohort. Keep raw counts.
    fewer = deepcopy(c)
    fewer["rows"].pop(2)
    for i, row in enumerate(fewer["rows"], 1):
        row["sequence"] = i
    merged_notice = compare(a, fewer)
    require(merged_notice["passed"] and any(row["source"] == "directory_notifications"
            for row in merged_notice["resolved_directory_excess"]),
            "Bounded create notice count merge rejected")
    cases += 1
    emit("R4_TEMP_DIRECTORY_PROOF_SELF_TEST", {"passed": True, "cases": cases,
         "historical_shape_only": True, "requires_exact_event_parent_ticks": True,
         "requires_bounded_parent_capture": True, "synthetic_coalesced_creation_replayed": True,
         "one_to_one_parent_mtime_notice_required": False,
         "unknown_sha_is_not_content_equality": True,
         "namespace_states": accepted["directory_lifecycle_comparison"]["namespace_states"]})


def historical_directory_trace_self_tests():
    # Lossless projection of the directory trace's input fields from the
    # cited owned-only raw logs. Full evidence remains in Actions and
    # diagnostic history blob 977e7387d91e2c10c60d05eaa0e9f9916fd40d05.
    # Empty/missing capture fields are not backfilled. A historic trace
    # cannot prove the endpoint identity missing from its raw log.
    cases = json.loads(r'''[
        {"label":[47248878731,144759294373,1075,"test_browser_smoke.ps1"],"phase":[1796351353666,1796351373738],"names":["Temp","Temp/__PSScriptPolicyTest_2lcd43td.ykc.ps1","Temp/__PSScriptPolicyTest_gpvivy3x.kcb.ps1","Temp/__PSScriptPolicyTest_ofbt3erh.g0o.psm1","Temp/__PSScriptPolicyTest_zn3yc24q.irj.psm1"],
         "files":[[1,"ordinary-file",60,"96ad1146eb96877eab5942ae0736b82d8b5e2039a80d3d6932665c1a4c87dcf7",true],[2,"ordinary-file",60,"96ad1146eb96877eab5942ae0736b82d8b5e2039a80d3d6932665c1a4c87dcf7",true],[3,"ordinary-file",60,"96ad1146eb96877eab5942ae0736b82d8b5e2039a80d3d6932665c1a4c87dcf7",true],[4,"ordinary-file",60,null,true]],
         "counts":[{"count":4,"signature":["Temp","mtime-changed","directory","directory",null,null]}],"notices":[{"count":6,"signature":["Temp","Changed"]}],
         "rows":[
             [1,"Created",1,639319481537166897,["file",60,639319481537146713,639319481537146713],null,["verified",60,639319481537146713,639319481537146713,[14868889034614616447,844424930155886,1796351353714671300],"96ad1146eb96877eab5942ae0736b82d8b5e2039a80d3d6932665c1a4c87dcf7"]],
             [2,"Changed",1,639319481537195945,["file",60,639319481537146713,639319481537146713],null,null],
             [3,"Changed",0,639319481537195945,["directory",null,639319481127594038,639319481537146713],null,null],
             [4,"Created",3,639319481537195945,["file",60,639319481537146713,639319481537146713],null,["verified",60,639319481537146713,639319481537146713,[14868889034614616447,844424930155887,1796351353714671300],"96ad1146eb96877eab5942ae0736b82d8b5e2039a80d3d6932665c1a4c87dcf7"]],
             [5,"Changed",3,639319481537195945,["file",60,639319481537146713,639319481537146713],null,null],
             [6,"Changed",0,639319481537195945,["directory",null,639319481127594038,639319481537146713],null,null],
             [7,"Deleted",1,639319481537276659,["absent",null,null,null],null,null],
             [8,"Deleted",3,639319481537276659,["absent",null,null,null],null,null],
             [9,"Changed",0,639319481537533860,["directory",null,639319481127594038,639319481537276659],null,null],
             [10,"Created",2,639319481542737547,["file",60,639319481542737547,639319481542737547],null,["verified",60,639319481542737547,639319481542737547,[14868889034614616447,1125899906866542,1796351354273754700],"96ad1146eb96877eab5942ae0736b82d8b5e2039a80d3d6932665c1a4c87dcf7"]],
             [11,"Changed",0,639319481542737547,["directory",null,639319481127594038,639319481542737547],null,null],
             [12,"Changed",2,639319481542737547,["file",60,639319481542737547,639319481542737547],null,null],
             [13,"Created",4,639319481542737547,["file",60,639319481542737547,639319481542737547],null,["unknown-disappeared",60,639319481542737547,639319481542737547,[14868889034614616447,1125899906866543,1796351354273754700]]],
             [14,"Changed",4,639319481542737547,["file",60,639319481542737547,639319481542737547],null,null],
             [15,"Changed",0,639319481542737547,["directory",null,639319481127594038,639319481542737547],null,null],
             [16,"Deleted",2,639319481542797945,["absent",null,null,null],null,null],
             [17,"Deleted",4,639319481542797945,["absent",null,null,null],null,null],
             [18,"Changed",0,639319481542797945,["directory",null,639319481127594038,639319481542797945],null,null]
         ],"periodic":[{"after":"directory","before":"directory","before_size":null,"change":"mtime-changed","mtime_pairs_ns":[[1796351312759403800,1796351353714671300],[1796351353714671300,1796351353727665900],[1796351353727665900,1796351354273754700],[1796351354273754700,1796351354279794500]],"path":"Temp","size":null,"windows_utc_ms":[[1796351353689,1796351353729],[1796351353724,1796351353755],[1796351354242,1796351354282],[1796351354273,1796351354309]]}],
         "sampling_passed":true,"original_reasons":[]},
        {"label":[47248878731,144759294373,1128,"control-winps-smoke-host"],"phase":[1796351424708,1796351443643],"names":["Temp","Temp/__PSScriptPolicyTest_5avqgsfi.1md.ps1","Temp/__PSScriptPolicyTest_anj51xa3.mx4.ps1","Temp/__PSScriptPolicyTest_bxi3s20k.mln.psm1","Temp/__PSScriptPolicyTest_rvsklfsk.v1c.psm1"],
         "files":[[1,"ordinary-file",60,"96ad1146eb96877eab5942ae0736b82d8b5e2039a80d3d6932665c1a4c87dcf7",true],[2,"ordinary-file",60,"96ad1146eb96877eab5942ae0736b82d8b5e2039a80d3d6932665c1a4c87dcf7",true],[3,"ordinary-file",60,"96ad1146eb96877eab5942ae0736b82d8b5e2039a80d3d6932665c1a4c87dcf7",true],[4,"ordinary-file",60,"96ad1146eb96877eab5942ae0736b82d8b5e2039a80d3d6932665c1a4c87dcf7",true]],
         "counts":[{"count":4,"signature":["Temp","mtime-changed","directory","directory",null,null]}],"notices":[{"count":6,"signature":["Temp","Changed"]}],
         "rows":[
             [1,"Created",1,639319482247560764,["file",60,639319482247540575,639319482247540575],null,["verified",60,639319482247540575,639319482247540575,[14868889034614616447,2814749767128880,1796351424754057500],"96ad1146eb96877eab5942ae0736b82d8b5e2039a80d3d6932665c1a4c87dcf7"]],
             [2,"Changed",1,639319482247580973,["file",60,639319482247540575,639319482247540575],null,null],
             [3,"Changed",0,639319482247580973,["directory",null,639319481780449973,639319482247560764],null,null],
             [4,"Created",3,639319482247580973,["file",60,639319482247540575,639319482247560764],null,["verified",60,639319482247540575,639319482247560764,[14868889034614616447,2814749767128881,1796351424754057500],"96ad1146eb96877eab5942ae0736b82d8b5e2039a80d3d6932665c1a4c87dcf7"]],
             [5,"Changed",3,639319482247580973,["file",60,639319482247540575,639319482247560764],null,null],
             [6,"Changed",0,639319482247580973,["directory",null,639319481780449973,639319482247560764],null,null],
             [7,"Deleted",1,639319482247699437,["absent",null,null,null],null,null],
             [8,"Deleted",3,639319482247699437,["absent",null,null,null],null,null],
             [9,"Changed",0,639319482247860817,["directory",null,639319481780449973,639319482247699437],null,null],
             [10,"Created",2,639319482253059525,["file",60,639319482253059525,639319482253059525],null,["verified",60,639319482253059525,639319482253059525,[14868889034614616447,3096224743839536,1796351425305952500],"96ad1146eb96877eab5942ae0736b82d8b5e2039a80d3d6932665c1a4c87dcf7"]],
             [11,"Changed",2,639319482253059525,["file",60,639319482253059525,639319482253059525],null,null],
             [12,"Changed",0,639319482253059525,["directory",null,639319481780449973,639319482253059525],null,null],
             [13,"Created",4,639319482253059525,["file",60,639319482253059525,639319482253059525],null,["verified",60,639319482253059525,639319482253059525,[14868889034614616447,3096224743839537,1796351425305952500],"96ad1146eb96877eab5942ae0736b82d8b5e2039a80d3d6932665c1a4c87dcf7"]],
             [14,"Changed",4,639319482253059525,["file",60,639319482253059525,639319482253059525],null,null],
             [15,"Changed",0,639319482253059525,["directory",null,639319481780449973,639319482253059525],null,null],
             [16,"Deleted",2,639319482253120058,["absent",null,null,null],null,null],
             [17,"Deleted",4,639319482253120058,["absent",null,null,null],null,null],
             [18,"Changed",0,639319482253376600,["directory",null,639319481780449973,639319482253120058],null,null]
         ],"periodic":[{"after":"directory","before":"directory","before_size":null,"change":"mtime-changed","mtime_pairs_ns":[[1796351378044997300,1796351424756076400],[1796351424756076400,1796351424769943700],[1796351424769943700,1796351425305952500],[1796351425305952500,1796351425312005800]],"path":"Temp","size":null,"windows_utc_ms":[[1796351424736,1796351424770],[1796351424768,1796351424788],[1796351425274,1796351425313],[1796351425306,1796351425340]]}],
         "sampling_passed":true,"original_reasons":[]},
        {"label":[47253197562,144774044409,1087,"test_browser_smoke.ps1"],"phase":[1796353656589,1796353682614],"names":["Temp","Temp/__PSScriptPolicyTest_1pqjced0.hcv.ps1","Temp/__PSScriptPolicyTest_f0oubzrf.oks.psm1","Temp/__PSScriptPolicyTest_h2jjfbkq.4dr.psm1","Temp/__PSScriptPolicyTest_r33dthuy.4df.ps1"],
         "files":[[1,"ordinary-file",60,"96ad1146eb96877eab5942ae0736b82d8b5e2039a80d3d6932665c1a4c87dcf7",true],[2,"ordinary-file",60,"96ad1146eb96877eab5942ae0736b82d8b5e2039a80d3d6932665c1a4c87dcf7",true],[3,"ordinary-file",60,"96ad1146eb96877eab5942ae0736b82d8b5e2039a80d3d6932665c1a4c87dcf7",true],[4,"ordinary-file",60,"96ad1146eb96877eab5942ae0736b82d8b5e2039a80d3d6932665c1a4c87dcf7",true]],
         "counts":[{"count":3,"signature":["Temp","mtime-changed","directory","directory",null,null]}],"notices":[{"count":6,"signature":["Temp","Changed"]}],
         "rows":[
             [1,"Created",4,639319504566569162,["file",60,639319504566548905,639319504566548905],null,["verified",60,639319504566548905,639319504566548905,[15441206337231337121,844424930155896,1796353656654890500],"96ad1146eb96877eab5942ae0736b82d8b5e2039a80d3d6932665c1a4c87dcf7"]],
             [2,"Changed",4,639319504566589418,["file",60,639319504566548905,639319504566548905],null,null],
             [3,"Changed",0,639319504566589418,["directory",null,639319504002332054,639319504566548905],null,null],
             [4,"Created",3,639319504566589418,["file",60,639319504566548905,639319504566548905],null,["verified",60,639319504566548905,639319504566548905,[15441206337231337121,844424930155897,1796353656654890500],"96ad1146eb96877eab5942ae0736b82d8b5e2039a80d3d6932665c1a4c87dcf7"]],
             [5,"Changed",3,639319504566589418,["file",60,639319504566548905,639319504566548905],null,null],
             [6,"Changed",0,639319504566589418,["directory",null,639319504002332054,639319504566548905],null,null],
             [7,"Deleted",4,639319504566748868,["absent",null,null,null],null,null],
             [8,"Deleted",3,639319504566748868,["absent",null,null,null],null,null],
             [9,"Changed",0,639319504567027060,["directory",null,639319504002332054,639319504566748868],null,null],
             [10,"Created",1,639319504573522262,["file",60,639319504573522262,639319504573522262],null,["verified",60,639319504573522262,639319504573522262,[15441206337231337121,1125899906866552,1796353657352226200],"96ad1146eb96877eab5942ae0736b82d8b5e2039a80d3d6932665c1a4c87dcf7"]],
             [11,"Changed",1,639319504573541899,["file",60,639319504573522262,639319504573522262],null,null],
             [12,"Changed",0,639319504573541899,["directory",null,639319504002332054,639319504573522262],null,null],
             [13,"Created",2,639319504573541899,["file",60,639319504573522262,639319504573522262],null,["verified",60,639319504573522262,639319504573522262,[15441206337231337121,1125899906866553,1796353657352226200],"96ad1146eb96877eab5942ae0736b82d8b5e2039a80d3d6932665c1a4c87dcf7"]],
             [14,"Changed",2,639319504573541899,["file",60,639319504573522262,639319504573522262],null,null],
             [15,"Changed",0,639319504573541899,["directory",null,639319504002332054,639319504573522262],null,null],
             [16,"Deleted",1,639319504573610218,["absent",null,null,null],null,null],
             [17,"Deleted",2,639319504573610218,["absent",null,null,null],null,null],
             [18,"Changed",0,639319504573622834,["directory",null,639319504002332054,639319504573610218],null,null]
         ],"periodic":[{"after":"directory","before":"directory","before_size":null,"change":"mtime-changed","mtime_pairs_ns":[[1796353600233205400,1796353656654890500],[1796353656654890500,1796353656674886800],[1796353656674886800,1796353657361021800]],"path":"Temp","size":null,"windows_utc_ms":[[1796353656623,1796353656672],[1796353656655,1796353656706],[1796353657330,1796353657365]]}],
         "sampling_passed":false,"original_reasons":["snapshot-incomplete"]},
        {"label":[47253197562,144774044409,1140,"control-winps-smoke-host"],"phase":[1796353753040,1796353777495],"names":["Temp","Temp/__PSScriptPolicyTest_iezxm1yl.3oy.psm1","Temp/__PSScriptPolicyTest_ljmz2mfz.1m2.ps1","Temp/__PSScriptPolicyTest_omgutz24.ttn.psm1","Temp/__PSScriptPolicyTest_z5olsb23.ukn.ps1"],
         "files":[[1,"ordinary-file",60,"96ad1146eb96877eab5942ae0736b82d8b5e2039a80d3d6932665c1a4c87dcf7",true],[2,"ordinary-file",60,"96ad1146eb96877eab5942ae0736b82d8b5e2039a80d3d6932665c1a4c87dcf7",true],[3,"ordinary-file",60,"96ad1146eb96877eab5942ae0736b82d8b5e2039a80d3d6932665c1a4c87dcf7",true],[4,"ordinary-file",60,"96ad1146eb96877eab5942ae0736b82d8b5e2039a80d3d6932665c1a4c87dcf7",true]],
         "counts":[{"count":2,"signature":["Temp","mtime-changed","directory","directory",null,null]}],"notices":[{"count":6,"signature":["Temp","Changed"]}],
         "rows":[
             [1,"Created",2,639319505531060951,["file",60,639319505531040701,639319505531040701],null,["verified",60,639319505531040701,639319505531040701,[15441206337231337121,2814749767128890,1796353753104070100],"96ad1146eb96877eab5942ae0736b82d8b5e2039a80d3d6932665c1a4c87dcf7"]],
             [2,"Changed",2,639319505531081198,["file",60,639319505531040701,639319505531040701],null,null],
             [3,"Changed",0,639319505531081198,["directory",null,639319504885205041,639319505531040701],null,null],
             [4,"Created",3,639319505531081198,["file",60,639319505531040701,639319505531040701],null,["verified",60,639319505531040701,639319505531040701,[15441206337231337121,2814749767128891,1796353753104070100],"96ad1146eb96877eab5942ae0736b82d8b5e2039a80d3d6932665c1a4c87dcf7"]],
             [5,"Changed",3,639319505531101428,["file",60,639319505531040701,639319505531040701],null,null],
             [6,"Changed",0,639319505531101428,["directory",null,639319504885205041,639319505531040701],null,null],
             [7,"Deleted",2,639319505531220356,["absent",null,null,null],null,null],
             [8,"Deleted",3,639319505531240576,["absent",null,null,null],null,null],
             [9,"Changed",0,639319505531260782,["directory",null,639319504885205041,639319505531200127],null,null],
             [10,"Created",4,639319505537725300,["file",60,639319505537725300,639319505537725300],null,["verified",60,639319505537725300,639319505537725300,[15441206337231337121,3096224743839546,1796353753772530000],"96ad1146eb96877eab5942ae0736b82d8b5e2039a80d3d6932665c1a4c87dcf7"]],
             [11,"Changed",4,639319505537725300,["file",60,639319505537725300,639319505537725300],null,null],
             [12,"Changed",0,639319505537725300,["directory",null,639319504885205041,639319505537725300],null,null],
             [13,"Created",1,639319505537725300,["file",60,639319505537725300,639319505537725300],null,["verified",60,639319505537725300,639319505537725300,[15441206337231337121,3096224743839547,1796353753772530000],"96ad1146eb96877eab5942ae0736b82d8b5e2039a80d3d6932665c1a4c87dcf7"]],
             [14,"Changed",1,639319505537725300,["file",60,639319505537725300,639319505537725300],null,null],
             [15,"Changed",0,639319505537725300,["directory",null,639319504885205041,639319505537725300],null,null],
             [16,"Deleted",4,639319505537786032,["absent",null,null,null],null,null],
             [17,"Deleted",1,639319505537786032,["absent",null,null,null],null,null],
             [18,"Changed",0,639319505537806246,["directory",null,639319504885205041,639319505537786032],null,null]
         ],"periodic":[{"after":"directory","before":"directory","before_size":null,"change":"mtime-changed","mtime_pairs_ns":[[1796353688520504100,1796353753120012700],[1796353753120012700,1796353753778603200]],"path":"Temp","size":null,"windows_utc_ms":[[1796353753088,1796353753130],[1796353753746,1796353753784]]}],
         "sampling_passed":true,"original_reasons":[]},
        {"label":[47258944803,144793292567,462,"test_browser_smoke.ps1"],"phase":[1796354795321,1796354813615],"names":["Temp","Temp/__PSScriptPolicyTest_4enqvigf.ngk.ps1","Temp/__PSScriptPolicyTest_lpxcviu2.oat.ps1","Temp/__PSScriptPolicyTest_s21n2v1r.133.psm1","Temp/__PSScriptPolicyTest_vbszfkwc.5qi.psm1"],
         "files":[[1,"ordinary-file",60,"96ad1146eb96877eab5942ae0736b82d8b5e2039a80d3d6932665c1a4c87dcf7",true],[2,"ordinary-file",60,"96ad1146eb96877eab5942ae0736b82d8b5e2039a80d3d6932665c1a4c87dcf7",true],[3,"ordinary-file",60,"96ad1146eb96877eab5942ae0736b82d8b5e2039a80d3d6932665c1a4c87dcf7",true],[4,"ordinary-file",60,"96ad1146eb96877eab5942ae0736b82d8b5e2039a80d3d6932665c1a4c87dcf7",true]],
         "counts":[{"count":3,"signature":["Temp","mtime-changed","directory","directory",null,null]}],"notices":[{"count":6,"signature":["Temp","Changed"]}],
         "rows":[
             [1,"Created",2,639319515953667659,["file",60,639319515953647501,639319515953647501],["directory",null,639319515641739461,639319515953647501],["verified",60,639319515953647501,639319515953647501,[463002484267956183,281474976723560,1796354795364750100],"96ad1146eb96877eab5942ae0736b82d8b5e2039a80d3d6932665c1a4c87dcf7"]],
             [2,"Changed",2,639319515953687800,["file",60,639319515953647501,639319515953647501],null,null],
             [3,"Changed",0,639319515953687800,["directory",null,639319515641739461,639319515953647501],null,null],
             [4,"Created",4,639319515953687800,["file",60,639319515953647501,639319515953647501],["directory",null,639319515641739461,639319515953647501],["verified",60,639319515953647501,639319515953647501,[463002484267956183,281474976723561,1796354795364750100],"96ad1146eb96877eab5942ae0736b82d8b5e2039a80d3d6932665c1a4c87dcf7"]],
             [5,"Changed",4,639319515953687800,["file",60,639319515953647501,639319515953647501],null,null],
             [6,"Changed",0,639319515953687800,["directory",null,639319515641739461,639319515953647501],null,null],
             [7,"Deleted",2,639319515953771046,["absent",null,null,null],["directory",null,639319515641739461,639319515953771046],null],
             [8,"Deleted",4,639319515953771046,["absent",null,null,null],["directory",null,639319515641739461,639319515953771046],null],
             [9,"Changed",0,639319515953904239,["directory",null,639319515641739461,639319515953771046],null,null],
             [10,"Created",1,639319515969061728,["file",60,639319515969061728,639319515969061728],["directory",null,639319515641739461,639319515969078491],["verified",60,639319515969061728,639319515969061728,[463002484267956183,562949953434216,1796354796906172800],"96ad1146eb96877eab5942ae0736b82d8b5e2039a80d3d6932665c1a4c87dcf7"]],
             [11,"Changed",1,639319515969078491,["file",60,639319515969061728,639319515969061728],null,null],
             [12,"Changed",0,639319515969078491,["directory",null,639319515641739461,639319515969078491],null,null],
             [13,"Created",3,639319515969078491,["file",60,639319515969061728,639319515969078491],["directory",null,639319515641739461,639319515969078491],["verified",60,639319515969061728,639319515969078491,[463002484267956183,562949953434217,1796354796906172800],"96ad1146eb96877eab5942ae0736b82d8b5e2039a80d3d6932665c1a4c87dcf7"]],
             [14,"Changed",3,639319515969081868,["file",60,639319515969061728,639319515969078491],null,null],
             [15,"Changed",0,639319515969081868,["directory",null,639319515641739461,639319515969078491],null,null],
             [16,"Deleted",1,639319515969118811,["absent",null,null,null],["directory",null,639319515641739461,639319515969118811],null],
             [17,"Deleted",3,639319515969118811,["absent",null,null,null],["directory",null,639319515641739461,639319515969118811],null],
             [18,"Changed",0,639319515969410357,["directory",null,639319515641739461,639319515969118811],null,null]
         ],"periodic":[{"after":"directory","before":"directory","before_size":null,"change":"mtime-changed","mtime_pairs_ns":[[1796354764173946100,1796354795377104600],[1796354795377104600,1796354796907849100],[1796354796907849100,1796354796911881100]],"path":"Temp","size":null,"windows_utc_ms":[[1796354795362,1796354795391],[1796354796884,1796354796913],[1796354796910,1796354796941]]}],
         "sampling_passed":true,"original_reasons":["unproved-directory-lifecycle-evidence"]},
        {"label":[47258944803,144793292567,516,"control-winps-smoke-host"],"phase":[1796354851819,1796354864944],"names":["Temp","Temp/__PSScriptPolicyTest_ao3vfnba.sd3.ps1","Temp/__PSScriptPolicyTest_c1pjnxbl.lah.psm1","Temp/__PSScriptPolicyTest_k2t505ao.2uc.ps1","Temp/__PSScriptPolicyTest_n20zxvmm.rkl.psm1"],
         "files":[[1,"ordinary-file",60,"96ad1146eb96877eab5942ae0736b82d8b5e2039a80d3d6932665c1a4c87dcf7",true],[2,"ordinary-file",60,"96ad1146eb96877eab5942ae0736b82d8b5e2039a80d3d6932665c1a4c87dcf7",true],[3,"ordinary-file",60,"96ad1146eb96877eab5942ae0736b82d8b5e2039a80d3d6932665c1a4c87dcf7",true],[4,"ordinary-file",60,"96ad1146eb96877eab5942ae0736b82d8b5e2039a80d3d6932665c1a4c87dcf7",true]],
         "counts":[{"count":3,"signature":["Temp","mtime-changed","directory","directory",null,null]}],"notices":[{"count":6,"signature":["Temp","Changed"]}],
         "rows":[
             [1,"Created",1,639319516518655592,["file",60,639319516518635390,639319516518635390],["directory",null,639319516165379974,639319516518635390],["verified",60,639319516518635390,639319516518635390,[463002484267956183,1125899906853930,1796354851863539000],"96ad1146eb96877eab5942ae0736b82d8b5e2039a80d3d6932665c1a4c87dcf7"]],
             [2,"Changed",1,639319516518675728,["file",60,639319516518635390,639319516518635390],null,null],
             [3,"Changed",0,639319516518675728,["directory",null,639319516165379974,639319516518635390],null,null],
             [4,"Created",2,639319516518675728,["file",60,639319516518635390,639319516518635390],["directory",null,639319516165379974,639319516518635390],["verified",60,639319516518635390,639319516518635390,[463002484267956183,1125899906853931,1796354851863539000],"96ad1146eb96877eab5942ae0736b82d8b5e2039a80d3d6932665c1a4c87dcf7"]],
             [5,"Changed",2,639319516518675728,["file",60,639319516518635390,639319516518635390],null,null],
             [6,"Changed",0,639319516518675728,["directory",null,639319516165379974,639319516518635390],null,null],
             [7,"Deleted",1,639319516518774028,["absent",null,null,null],["directory",null,639319516165379974,639319516518774028],null],
             [8,"Deleted",2,639319516518774028,["absent",null,null,null],["directory",null,639319516165379974,639319516518774028],null],
             [9,"Changed",0,639319516518973284,["directory",null,639319516165379974,639319516518774028],null,null],
             [10,"Created",3,639319516523614221,["file",60,639319516523614221,639319516523614221],["directory",null,639319516165379974,639319516523614221],["verified",60,639319516523614221,639319516523614221,[463002484267956183,1407374883564586,1796354852361422100],"96ad1146eb96877eab5942ae0736b82d8b5e2039a80d3d6932665c1a4c87dcf7"]],
             [11,"Changed",3,639319516523618723,["file",60,639319516523614221,639319516523614221],null,null],
             [12,"Changed",0,639319516523618723,["directory",null,639319516165379974,639319516523614221],null,null],
             [13,"Created",4,639319516523618723,["file",60,639319516523614221,639319516523618723],["directory",null,639319516165379974,639319516523614221],["verified",60,639319516523614221,639319516523618723,[463002484267956183,1407374883564587,1796354852361422100],"96ad1146eb96877eab5942ae0736b82d8b5e2039a80d3d6932665c1a4c87dcf7"]],
             [14,"Changed",4,639319516523618723,["file",60,639319516523614221,639319516523618723],null,null],
             [15,"Changed",0,639319516523618723,["directory",null,639319516165379974,639319516523614221],null,null],
             [16,"Deleted",3,639319516523658993,["absent",null,null,null],["directory",null,639319516165379974,639319516523658993],null],
             [17,"Deleted",4,639319516523658993,["absent",null,null,null],["directory",null,639319516165379974,639319516523658993],null],
             [18,"Changed",0,639319516523749460,["directory",null,639319516165379974,639319516523658993],null,null]
         ],"periodic":[{"after":"directory","before":"directory","before_size":null,"change":"mtime-changed","mtime_pairs_ns":[[1796354816537997400,1796354851863539000],[1796354851863539000,1796354851877402800],[1796354851877402800,1796354852365899300]],"path":"Temp","size":null,"windows_utc_ms":[[1796354851841,1796354851874],[1796354851872,1796354851898],[1796354852337,1796354852376]]}],
         "sampling_passed":true,"original_reasons":[]},
        {"label":[47261873999,144803025085,467,"test_browser_smoke.ps1"],"phase":[1796356299293,1796356320964],"names":["Temp","Temp/__PSScriptPolicyTest_b5hvnbsy.rsq.ps1","Temp/__PSScriptPolicyTest_i443sd3a.skz.psm1","Temp/__PSScriptPolicyTest_mz0vkogx.ts5.ps1","Temp/__PSScriptPolicyTest_vtouhrt0.nug.psm1"],
         "files":[[1,"ordinary-file",60,"96ad1146eb96877eab5942ae0736b82d8b5e2039a80d3d6932665c1a4c87dcf7",true],[2,"ordinary-file",60,"96ad1146eb96877eab5942ae0736b82d8b5e2039a80d3d6932665c1a4c87dcf7",true],[3,"ordinary-file",60,"96ad1146eb96877eab5942ae0736b82d8b5e2039a80d3d6932665c1a4c87dcf7",true],[4,"ordinary-file",60,"96ad1146eb96877eab5942ae0736b82d8b5e2039a80d3d6932665c1a4c87dcf7",true]],
         "counts":[{"count":3,"signature":["Temp","mtime-changed","directory","directory",null,null]}],"notices":[{"count":6,"signature":["Temp","Changed"]}],
         "rows":[
             [1,"Created",3,639319530993408360,["file",60,639319530993388181,639319530993388181],["directory",null,639319530650696079,639319530993388181,639319530993428538,639319530993428538],["verified",60,639319530993388181,639319530993388181,[2192181520493530673,281474976723560,1796356299338818100],"96ad1146eb96877eab5942ae0736b82d8b5e2039a80d3d6932665c1a4c87dcf7"]],
             [2,"Changed",3,639319530993428538,["file",60,639319530993388181,639319530993388181],null,null],
             [3,"Changed",0,639319530993428538,["directory",null,639319530650696079,639319530993388181],null,null],
             [4,"Created",4,639319530993428538,["file",60,639319530993388181,639319530993388181],["directory",null,639319530650696079,639319530993388181,639319530993428538,639319530993428538],["verified",60,639319530993388181,639319530993388181,[2192181520493530673,281474976723561,1796356299338818100],"96ad1146eb96877eab5942ae0736b82d8b5e2039a80d3d6932665c1a4c87dcf7"]],
             [5,"Changed",4,639319530993428538,["file",60,639319530993388181,639319530993388181],null,null],
             [6,"Changed",0,639319530993428538,["directory",null,639319530650696079,639319530993388181],null,null],
             [7,"Deleted",3,639319530993526793,["absent",null,null,null],["directory",null,639319530650696079,639319530993526793,639319530993526793,639319530993526793],null],
             [8,"Deleted",4,639319530993526793,["absent",null,null,null],["directory",null,639319530650696079,639319530993526793,639319530993526793,639319530993526793],null],
             [9,"Changed",0,639319530993685560,["directory",null,639319530650696079,639319530993526793],null,null],
             [10,"Created",1,639319531010254783,["file",60,639319531010254783,639319531010254783],["directory",null,639319530650696079,639319531010254783,639319531010254783,639319531010254783],["verified",60,639319531010254783,639319531010254783,[2192181520493530673,562949953434216,1796356301025478300],"96ad1146eb96877eab5942ae0736b82d8b5e2039a80d3d6932665c1a4c87dcf7"]],
             [11,"Changed",1,639319531010254783,["file",60,639319531010254783,639319531010254783],null,null],
             [12,"Changed",0,639319531010272330,["directory",null,639319530650696079,639319531010254783],null,null],
             [13,"Created",2,639319531010272330,["file",60,639319531010254783,639319531010254783],["directory",null,639319530650696079,639319531010254783,639319531010272330,639319531010272330],["verified",60,639319531010254783,639319531010254783,[2192181520493530673,562949953434217,1796356301025478300],"96ad1146eb96877eab5942ae0736b82d8b5e2039a80d3d6932665c1a4c87dcf7"]],
             [14,"Changed",2,639319531010272330,["file",60,639319531010254783,639319531010254783],null,null],
             [15,"Changed",0,639319531010272330,["directory",null,639319530650696079,639319531010254783],null,null],
             [16,"Deleted",1,639319531010317023,["absent",null,null,null],["directory",null,639319530650696079,639319531010317023,639319531010317023,639319531010317023],null],
             [17,"Deleted",2,639319531010317023,["absent",null,null,null],["directory",null,639319530650696079,639319531010317023,639319531010317023,639319531010317023],null],
             [18,"Changed",0,639319531010352810,["directory",null,639319530650696079,639319531010317023],null,null]
         ],"periodic":[{"after":"directory","before":"directory","before_size":null,"change":"mtime-changed","mtime_pairs_ns":[[1796356265069607900,1796356299338818100],[1796356299338818100,1796356299352679300],[1796356299352679300,1796356301031702300]],"path":"Temp","size":null,"windows_utc_ms":[[1796356299315,1796356299346],[1796356299342,1796356299369],[1796356301003,1796356301036]]}],
         "sampling_passed":true,"original_reasons":[]},
        {"label":[47261873999,144803025085,521,"control-winps-smoke-host"],"phase":[1796356363165,1796356377992],"names":["Temp","Temp/__PSScriptPolicyTest_cf5smevh.ruj.psm1","Temp/__PSScriptPolicyTest_ghylax2y.g2q.ps1","Temp/__PSScriptPolicyTest_qhiaudd1.y34.ps1","Temp/__PSScriptPolicyTest_yczjhaka.zbw.psm1"],
         "files":[[1,"ordinary-file",60,"96ad1146eb96877eab5942ae0736b82d8b5e2039a80d3d6932665c1a4c87dcf7",true],[2,"ordinary-file",60,"96ad1146eb96877eab5942ae0736b82d8b5e2039a80d3d6932665c1a4c87dcf7",true],[3,"ordinary-file",60,"96ad1146eb96877eab5942ae0736b82d8b5e2039a80d3d6932665c1a4c87dcf7",true],[4,"ordinary-file",60,"96ad1146eb96877eab5942ae0736b82d8b5e2039a80d3d6932665c1a4c87dcf7",true]],
         "counts":[{"count":3,"signature":["Temp","mtime-changed","directory","directory",null,null]}],"notices":[{"count":6,"signature":["Temp","Changed"]}],
         "rows":[
             [1,"Created",2,639319531632119515,["file",60,639319531632107030,639319531632107030],["directory",null,639319531242658043,639319531632107030,639319531632159863,639319531632159863],["verified",60,639319531632107030,639319531632107030,[2192181520493530673,1125899906853930,1796356363210703000],"96ad1146eb96877eab5942ae0736b82d8b5e2039a80d3d6932665c1a4c87dcf7"]],
             [2,"Changed",2,639319531632167458,["file",60,639319531632107030,639319531632107030],null,null],
             [3,"Changed",0,639319531632167458,["directory",null,639319531242658043,639319531632107030],null,null],
             [4,"Created",4,639319531632167458,["file",60,639319531632107030,639319531632107030],["directory",null,639319531242658043,639319531632107030,639319531632167458,639319531632167458],["verified",60,639319531632107030,639319531632107030,[2192181520493530673,1125899906853931,1796356363210703000],"96ad1146eb96877eab5942ae0736b82d8b5e2039a80d3d6932665c1a4c87dcf7"]],
             [5,"Changed",4,639319531632167458,["file",60,639319531632107030,639319531632107030],null,null],
             [6,"Changed",0,639319531632167458,["directory",null,639319531242658043,639319531632107030],null,null],
             [7,"Deleted",2,639319531632298274,["absent",null,null,null],["directory",null,639319531242658043,639319531632298274,639319531632298274,639319531632298274],null],
             [8,"Deleted",4,639319531632298274,["absent",null,null,null],["directory",null,639319531242658043,639319531632298274,639319531632298274,639319531632298274],null],
             [9,"Changed",0,639319531632537631,["directory",null,639319531242658043,639319531632298274],null,null],
             [10,"Created",3,639319531637236851,["file",60,639319531637236851,639319531637236851],["directory",null,639319531242658043,639319531637236851,639319531637236851,639319531637236851],["verified",60,639319531637236851,639319531637236851,[2192181520493530673,1407374883564586,1796356363723685100],"96ad1146eb96877eab5942ae0736b82d8b5e2039a80d3d6932665c1a4c87dcf7"]],
             [11,"Changed",3,639319531637236851,["file",60,639319531637236851,639319531637236851],null,null],
             [12,"Changed",0,639319531637243227,["directory",null,639319531242658043,639319531637236851],null,null],
             [13,"Created",1,639319531637243227,["file",60,639319531637236851,639319531637236851],["directory",null,639319531242658043,639319531637236851,639319531637243227,639319531637243227],["verified",60,639319531637236851,639319531637236851,[2192181520493530673,1407374883564587,1796356363723685100],"96ad1146eb96877eab5942ae0736b82d8b5e2039a80d3d6932665c1a4c87dcf7"]],
             [14,"Changed",1,639319531637246296,["file",60,639319531637236851,639319531637236851],null,null],
             [15,"Changed",0,639319531637246296,["directory",null,639319531242658043,639319531637236851],null,null],
             [16,"Deleted",3,639319531637286634,["absent",null,null,null],["directory",null,639319531242658043,639319531637286634,639319531637286634,639319531637286634],null],
             [17,"Deleted",1,639319531637286634,["absent",null,null,null],["directory",null,639319531242658043,639319531637286634,639319531637286634,639319531637286634],null],
             [18,"Changed",0,639319531637461939,["directory",null,639319531242658043,639319531637286634],null,null]
         ],"periodic":[{"after":"directory","before":"directory","before_size":null,"change":"mtime-changed","mtime_pairs_ns":[[1796356324265804300,1796356363210703000],[1796356363210703000,1796356363229827400],[1796356363229827400,1796356363728663400]],"path":"Temp","size":null,"windows_utc_ms":[[1796356363196,1796356363229],[1796356363227,1796356363255],[1796356363714,1796356363746]]}],
         "sampling_passed":true,"original_reasons":[]},
        {"label":[47263052424,144806991273,467,"test_browser_smoke.ps1"],"phase":[1796356905229,1796356937599],"names":["Temp","Temp/__PSScriptPolicyTest_k1zwm41f.iv5.psm1","Temp/__PSScriptPolicyTest_rqcuhzlh.0gr.ps1","Temp/__PSScriptPolicyTest_vixmnljl.paa.psm1","Temp/__PSScriptPolicyTest_zzxdcmps.g0f.ps1"],
         "files":[[1,"ordinary-file",60,"96ad1146eb96877eab5942ae0736b82d8b5e2039a80d3d6932665c1a4c87dcf7",true],[2,"ordinary-file",60,"96ad1146eb96877eab5942ae0736b82d8b5e2039a80d3d6932665c1a4c87dcf7",true],[3,"ordinary-file",60,"96ad1146eb96877eab5942ae0736b82d8b5e2039a80d3d6932665c1a4c87dcf7",true],[4,"ordinary-file",60,"96ad1146eb96877eab5942ae0736b82d8b5e2039a80d3d6932665c1a4c87dcf7",true]],
         "counts":[{"count":3,"signature":["Temp","mtime-changed","directory","directory",null,null]}],"notices":[{"count":6,"signature":["Temp","Changed"]}],
         "rows":[
             [1,"Created",4,639319537053018541,["file",60,639319537052970382,639319537052970382],["directory",null,639319536426389429,639319537052970382,639319537053038721,639319537053038721],["verified",60,639319537052970382,639319537052970382,[7807075910708753916,281474976723570,1796356905297038200],"96ad1146eb96877eab5942ae0736b82d8b5e2039a80d3d6932665c1a4c87dcf7"]],
             [2,"Changed",4,639319537053051241,["file",60,639319537052970382,639319537052970382],null,null],
             [3,"Changed",0,639319537053051241,["directory",null,639319536426389429,639319537052970382],null,null],
             [4,"Created",3,639319537053051241,["file",60,639319537052970382,639319537052970382],["directory",null,639319536426389429,639319537052970382,639319537053058910,639319537053058910],["verified",60,639319537052970382,639319537052970382,[7807075910708753916,281474976723571,1796356905297038200],"96ad1146eb96877eab5942ae0736b82d8b5e2039a80d3d6932665c1a4c87dcf7"]],
             [5,"Changed",3,639319537053058910,["file",60,639319537052970382,639319537052970382],null,null],
             [6,"Changed",0,639319537053058910,["directory",null,639319536426389429,639319537052970382],null,null],
             [7,"Deleted",4,639319537053235714,["absent",null,null,null],["directory",null,639319536426389429,639319537053235714,639319537053235714,639319537053235714],null],
             [8,"Deleted",3,639319537053248265,["absent",null,null,null],["directory",null,639319536426389429,639319537053235714,639319537053248265,639319537053248265],null],
             [9,"Changed",0,639319537053465344,["directory",null,639319536426389429,639319537053235714],null,null],
             [10,"Created",2,639319537072124014,["file",60,639319537072124014,639319537072124014],["directory",null,639319536426389429,639319537072124014,639319537072124014,639319537072124014],["verified",60,639319537072124014,639319537072124014,[7807075910708753916,562949953434226,1796356907212401400],"96ad1146eb96877eab5942ae0736b82d8b5e2039a80d3d6932665c1a4c87dcf7"]],
             [11,"Changed",2,639319537072124014,["file",60,639319537072124014,639319537072124014],null,null],
             [12,"Changed",0,639319537072124014,["directory",null,639319536426389429,639319537072124014],null,null],
             [13,"Created",1,639319537072124014,["file",60,639319537072124014,639319537072124014],["directory",null,639319536426389429,639319537072124014,639319537072136570,639319537072136570],["verified",60,639319537072124014,639319537072124014,[7807075910708753916,562949953434227,1796356907212401400],"96ad1146eb96877eab5942ae0736b82d8b5e2039a80d3d6932665c1a4c87dcf7"]],
             [14,"Changed",1,639319537072136570,["file",60,639319537072124014,639319537072124014],null,null],
             [15,"Changed",0,639319537072136570,["directory",null,639319536426389429,639319537072124014],null,null],
             [16,"Deleted",2,639319537072197240,["absent",null,null,null],["directory",null,639319536426389429,639319537072197240,639319537072204735,639319537072204735],null],
             [17,"Deleted",1,639319537072204735,["absent",null,null,null],["directory",null,639319536426389429,639319537072204735,639319537072204735,639319537072204735],null],
             [18,"Changed",0,639319537072260398,["directory",null,639319536426389429,639319537072204735],null,null]
         ],"periodic":[{"after":"directory","before":"directory","before_size":null,"change":"mtime-changed","mtime_pairs_ns":[[1796356842638942900,1796356905297038200],[1796356905297038200,1796356905323571400],[1796356905323571400,1796356907220473500]],"path":"Temp","size":null,"windows_utc_ms":[[1796356905279,1796356905316],[1796356905310,1796356905347],[1796356907193,1796356907226]]}],
         "sampling_passed":true,"original_reasons":["unproved-directory-lifecycle-evidence"]},
        {"label":[47263052424,144806991273,522,"control-winps-smoke-host"],"phase":[1796357008216,1796357032676],"names":["Temp","Temp/__PSScriptPolicyTest_abdpetq3.50n.ps1","Temp/__PSScriptPolicyTest_bl4i0hvo.gxc.psm1","Temp/__PSScriptPolicyTest_njzyz0mk.n1z.psm1","Temp/__PSScriptPolicyTest_yogzuyeb.r5w.ps1"],
         "files":[[1,"ordinary-file",60,"96ad1146eb96877eab5942ae0736b82d8b5e2039a80d3d6932665c1a4c87dcf7",true],[2,"ordinary-file",60,"96ad1146eb96877eab5942ae0736b82d8b5e2039a80d3d6932665c1a4c87dcf7",true],[3,"ordinary-file",60,"96ad1146eb96877eab5942ae0736b82d8b5e2039a80d3d6932665c1a4c87dcf7",true],[4,"ordinary-file",60,"96ad1146eb96877eab5942ae0736b82d8b5e2039a80d3d6932665c1a4c87dcf7",true]],
         "counts":[{"count":2,"signature":["Temp","mtime-changed","directory","directory",null,null]}],"notices":[{"count":6,"signature":["Temp","Changed"]}],
         "rows":[
             [1,"Created",4,639319538082878067,["file",60,639319538082857850,639319538082857850],["directory",null,639319537442231757,639319538082857850,639319538082898308,639319538082898308],["verified",60,639319538082857850,639319538082857850,[7807075910708753916,1125899906853940,1796357008285785000],"96ad1146eb96877eab5942ae0736b82d8b5e2039a80d3d6932665c1a4c87dcf7"]],
             [2,"Changed",4,639319538082898308,["file",60,639319538082857850,639319538082857850],null,null],
             [3,"Changed",0,639319538082898308,["directory",null,639319537442231757,639319538082857850],null,null],
             [4,"Created",2,639319538082918540,["file",60,639319538082857850,639319538082857850],["directory",null,639319537442231757,639319538082857850,639319538082918540,639319538082918540],["verified",60,639319538082857850,639319538082857850,[7807075910708753916,1125899906853941,1796357008285785000],"96ad1146eb96877eab5942ae0736b82d8b5e2039a80d3d6932665c1a4c87dcf7"]],
             [5,"Changed",2,639319538082918540,["file",60,639319538082857850,639319538082857850],null,null],
             [6,"Changed",0,639319538082918540,["directory",null,639319537442231757,639319538082857850],null,null],
             [7,"Deleted",4,639319538083082994,["absent",null,null,null],["directory",null,639319537442231757,639319538083082994,639319538083082994,639319538083082994],null],
             [8,"Deleted",2,639319538083082994,["absent",null,null,null],["directory",null,639319537442231757,639319538083082994,639319538083097871,639319538083097871],null],
             [9,"Changed",0,639319538083158236,["directory",null,639319537442231757,639319538083082994],null,null],
             [10,"Created",1,639319538089991089,["file",60,639319538089991089,639319538089991089],["directory",null,639319537442231757,639319538089991089,639319538089991089,639319538089991089],["verified",60,639319538089991089,639319538089991089,[7807075910708753916,1407374883564596,1796357008999108900],"96ad1146eb96877eab5942ae0736b82d8b5e2039a80d3d6932665c1a4c87dcf7"]],
             [11,"Changed",1,639319538089991089,["file",60,639319538089991089,639319538089991089],null,null],
             [12,"Changed",0,639319538089991089,["directory",null,639319537442231757,639319538089991089],null,null],
             [13,"Created",3,639319538090011283,["file",60,639319538089991089,639319538089991089],["directory",null,639319537442231757,639319538089991089,639319538090011283,639319538090011283],["verified",60,639319538089991089,639319538089991089,[7807075910708753916,1407374883564597,1796357008999108900],"96ad1146eb96877eab5942ae0736b82d8b5e2039a80d3d6932665c1a4c87dcf7"]],
             [14,"Changed",3,639319538090011283,["file",60,639319538089991089,639319538089991089],null,null],
             [15,"Changed",0,639319538090011283,["directory",null,639319537442231757,639319538089991089],null,null],
             [16,"Deleted",1,639319538090071911,["absent",null,null,null],["directory",null,639319537442231757,639319538090071911,639319538090071911,639319538090071911],null],
             [17,"Deleted",3,639319538090071911,["absent",null,null,null],["directory",null,639319537442231757,639319538090071911,639319538090071911,639319538090071911],null],
             [18,"Changed",0,639319538090288358,["directory",null,639319537442231757,639319538090071911],null,null]
         ],"periodic":[{"after":"directory","before":"directory","before_size":null,"change":"mtime-changed","mtime_pairs_ns":[[1796356944223175700,1796357008308299400],[1796357008308299400,1796357009007191100]],"path":"Temp","size":null,"windows_utc_ms":[[1796357008283,1796357008317],[1796357008997,1796357009030]]}],
         "sampling_passed":true,"original_reasons":[]},
        {"label":[47265648654,144815486189,471,"test_browser_smoke.ps1"],"phase":[1796358066721,1796358088932],"names":["Temp","Temp/__PSScriptPolicyTest_1munnndz.k3v.psm1","Temp/__PSScriptPolicyTest_bpxffmv1.3aa.ps1","Temp/__PSScriptPolicyTest_cr0mxmfh.bx5.ps1","Temp/__PSScriptPolicyTest_znmjkirf.u5o.psm1"],
         "files":[[1,"ordinary-file",60,"96ad1146eb96877eab5942ae0736b82d8b5e2039a80d3d6932665c1a4c87dcf7",true],[2,"ordinary-file",60,"96ad1146eb96877eab5942ae0736b82d8b5e2039a80d3d6932665c1a4c87dcf7",true],[3,"ordinary-file",60,"96ad1146eb96877eab5942ae0736b82d8b5e2039a80d3d6932665c1a4c87dcf7",true],[4,"ordinary-file",60,"96ad1146eb96877eab5942ae0736b82d8b5e2039a80d3d6932665c1a4c87dcf7",true]],
         "counts":[{"count":3,"signature":["Temp","mtime-changed","directory","directory",null,null]}],"notices":[{"count":6,"signature":["Temp","Changed"]}],
         "rows":[
             [1,"Created",3,639319548667759447,["file",60,639319548667739267,639319548667739267],["directory",null,639319548317608159,639319548667739267,639319548667779604,639319548667779604],["verified",60,639319548667739267,639319548667739267,[13441079818448706479,281474976723578,1796358066773926700],"96ad1146eb96877eab5942ae0736b82d8b5e2039a80d3d6932665c1a4c87dcf7"]],
             [2,"Changed",3,639319548667779604,["file",60,639319548667739267,639319548667739267],null,null],
             [3,"Changed",0,639319548667789391,["directory",null,639319548317608159,639319548667739267],null,null],
             [4,"Created",1,639319548667789391,["file",60,639319548667739267,639319548667739267],["directory",null,639319548317608159,639319548667739267,639319548667789391,639319548667789391],["verified",60,639319548667739267,639319548667739267,[13441079818448706479,281474976723579,1796358066773926700],"96ad1146eb96877eab5942ae0736b82d8b5e2039a80d3d6932665c1a4c87dcf7"]],
             [5,"Changed",1,639319548667789391,["file",60,639319548667739267,639319548667739267],null,null],
             [6,"Changed",0,639319548667789391,["directory",null,639319548317608159,639319548667739267],null,null],
             [7,"Deleted",3,639319548667882472,["absent",null,null,null],["directory",null,639319548317608159,639319548667882472,639319548667882472,639319548667882472],null],
             [8,"Deleted",1,639319548667918305,["absent",null,null,null],["directory",null,639319548317608159,639319548667882472,639319548667918305,639319548667918305],null],
             [9,"Changed",0,639319548667922794,["directory",null,639319548317608159,639319548667882472],null,null],
             [10,"Created",2,639319548686049761,["file",60,639319548686049761,639319548686049761],["directory",null,639319548317608159,639319548686049761,639319548686049761,639319548686049761],["verified",60,639319548686049761,639319548686049761,[13441079818448706479,562949953434234,1796358068604976100],"96ad1146eb96877eab5942ae0736b82d8b5e2039a80d3d6932665c1a4c87dcf7"]],
             [11,"Changed",2,639319548686049761,["file",60,639319548686049761,639319548686049761],null,null],
             [12,"Changed",0,639319548686049761,["directory",null,639319548317608159,639319548686049761],null,null],
             [13,"Created",4,639319548686062259,["file",60,639319548686049761,639319548686049761],["directory",null,639319548317608159,639319548686049761,639319548686062259,639319548686062259],["verified",60,639319548686049761,639319548686049761,[13441079818448706479,562949953434235,1796358068604976100],"96ad1146eb96877eab5942ae0736b82d8b5e2039a80d3d6932665c1a4c87dcf7"]],
             [14,"Changed",4,639319548686062259,["file",60,639319548686049761,639319548686049761],null,null],
             [15,"Changed",0,639319548686062259,["directory",null,639319548317608159,639319548686049761],null,null],
             [16,"Deleted",2,639319548686110095,["absent",null,null,null],["directory",null,639319548317608159,639319548686110095,639319548686110095,639319548686110095],null],
             [17,"Deleted",4,639319548686122728,["absent",null,null,null],["directory",null,639319548317608159,639319548686110095,639319548686122728,639319548686122728],null],
             [18,"Changed",0,639319548686122728,["directory",null,639319548317608159,639319548686110095],null,null]
         ],"periodic":[{"after":"directory","before":"directory","before_size":null,"change":"mtime-changed","mtime_pairs_ns":[[1796358031760815900,1796358066773926700],[1796358066773926700,1796358066788247200],[1796358066788247200,1796358068611009500]],"path":"Temp","size":null,"windows_utc_ms":[[1796358066751,1796358066787],[1796358066786,1796358066813],[1796358068600,1796358068634]]}],
         "sampling_passed":true,"original_reasons":[]},
        {"label":[47265648654,144815486189,526,"control-winps-smoke-host"],"phase":[1796358128541,1796358143531],"names":["Temp","Temp/__PSScriptPolicyTest_bu3gkoub.cqw.ps1","Temp/__PSScriptPolicyTest_d51ewhos.lim.psm1","Temp/__PSScriptPolicyTest_ju4rily2.ffl.ps1","Temp/__PSScriptPolicyTest_razyl3iw.jru.psm1"],
         "files":[[1,"ordinary-file",60,"96ad1146eb96877eab5942ae0736b82d8b5e2039a80d3d6932665c1a4c87dcf7",true],[2,"ordinary-file",60,"96ad1146eb96877eab5942ae0736b82d8b5e2039a80d3d6932665c1a4c87dcf7",true],[3,"ordinary-file",60,"96ad1146eb96877eab5942ae0736b82d8b5e2039a80d3d6932665c1a4c87dcf7",true],[4,"ordinary-file",60,"96ad1146eb96877eab5942ae0736b82d8b5e2039a80d3d6932665c1a4c87dcf7",true]],
         "counts":[{"count":3,"signature":["Temp","mtime-changed","directory","directory",null,null]}],"notices":[{"count":6,"signature":["Temp","Changed"]}],
         "rows":[
             [1,"Created",1,639319549285959107,["file",60,639319549285918807,639319549285932486],["directory",null,639319548925601006,639319549285932486,639319549285979232,639319549285979232],["verified",60,639319549285918807,639319549285932486,[13441079818448706479,1125899906853948,1796358128591880700],"96ad1146eb96877eab5942ae0736b82d8b5e2039a80d3d6932665c1a4c87dcf7"]],
             [2,"Changed",1,639319549285979232,["file",60,639319549285918807,639319549285932486],null,null],
             [3,"Changed",0,639319549285979232,["directory",null,639319548925601006,639319549285932486],null,null],
             [4,"Created",4,639319549285979232,["file",60,639319549285932486,639319549285932486],["directory",null,639319548925601006,639319549285932486,639319549285979232,639319549285979232],["verified",60,639319549285932486,639319549285932486,[13441079818448706479,1125899906853949,1796358128593248600],"96ad1146eb96877eab5942ae0736b82d8b5e2039a80d3d6932665c1a4c87dcf7"]],
             [5,"Changed",4,639319549285992863,["file",60,639319549285932486,639319549285932486],null,null],
             [6,"Changed",0,639319549285992863,["directory",null,639319548925601006,639319549285932486],null,null],
             [7,"Deleted",1,639319549286140478,["absent",null,null,null],["directory",null,639319548925601006,639319549286140478,639319549286140478,639319549286140478],null],
             [8,"Deleted",4,639319549286158126,["absent",null,null,null],["directory",null,639319548925601006,639319549286140478,639319549286158126,639319549286158126],null],
             [9,"Changed",0,639319549286158126,["directory",null,639319548925601006,639319549286140478],null,null],
             [10,"Created",3,639319549291447724,["file",60,639319549291447724,639319549291447724],["directory",null,639319548925601006,639319549291447724,639319549291447724,639319549291447724],["verified",60,639319549291447724,639319549291447724,[13441079818448706479,1407374883564604,1796358129144772400],"96ad1146eb96877eab5942ae0736b82d8b5e2039a80d3d6932665c1a4c87dcf7"]],
             [11,"Changed",3,639319549291447724,["file",60,639319549291447724,639319549291447724],null,null],
             [12,"Changed",0,639319549291447724,["directory",null,639319548925601006,639319549291447724],null,null],
             [13,"Created",2,639319549291447724,["file",60,639319549291447724,639319549291447724],["directory",null,639319548925601006,639319549291447724,639319549291447724,639319549291447724],["verified",60,639319549291447724,639319549291447724,[13441079818448706479,1407374883564605,1796358129144772400],"96ad1146eb96877eab5942ae0736b82d8b5e2039a80d3d6932665c1a4c87dcf7"]],
             [14,"Changed",2,639319549291447724,["file",60,639319549291447724,639319549291447724],null,null],
             [15,"Changed",0,639319549291467867,["directory",null,639319548925601006,639319549291447724],null,null],
             [16,"Deleted",3,639319549291508173,["absent",null,null,null],["directory",null,639319548925601006,639319549291508173,639319549291508173,639319549291508173],null],
             [17,"Deleted",2,639319549291508173,["absent",null,null,null],["directory",null,639319548925601006,639319549291508173,639319549291508173,639319549291508173],null],
             [18,"Changed",0,639319549291528309,["directory",null,639319548925601006,639319549291508173],null,null]
         ],"periodic":[{"after":"directory","before":"directory","before_size":null,"change":"mtime-changed","mtime_pairs_ns":[[1796358092560100600,1796358128593248600],[1796358128593248600,1796358128614047800],[1796358128614047800,1796358129150817300]],"path":"Temp","size":null,"windows_utc_ms":[[1796358128569,1796358128603],[1796358128596,1796358128633],[1796358129138,1796358129171]]}],
         "sampling_passed":true,"original_reasons":["unproved-directory-lifecycle-evidence"]}
    ]''')
    def unpack(keys, values):
        return dict(zip(keys, values)) if values is not None else {}
    meta = ("status", "size", "birth_ticks", "mtime_ticks")
    parent = (*meta, "capture_begin_ticks", "capture_end_ticks")
    read = (*meta, "identity", "sha256")
    accepted, incomplete = [], []
    for case in cases:
        names = case["names"]
        rows = []
        for seq, kind, index, received, m, p, r in case["rows"]:
            item = {"sequence": seq, "kind": kind, "relative_path": names[index],
                    "received_utc_ticks": received, "event_metadata": unpack(meta, m)}
            if p is not None:
                item["namespace_parent_metadata"] = unpack(parent, p)
            if r is not None:
                item["read"] = unpack(read, r)
            rows.append(item)
        files = [{"relative_path": names[i], "type": t, "size": n, "sha256": sha,
                  "complete_observed_lifecycle": complete}
                 for i, t, n, sha, complete in case["files"]]
        periodic = case["periodic"]
        birth = next(r["event_metadata"]["birth_ticks"] for r in rows
                     if r["relative_path"] == TEMP_ROOT)
        proof = directory_observed_trace(
            {"observed_file_pairs": files, "directory_counts": case["counts"],
             "directory_notifications": case["notices"]},
            rows, birth, periodic[0]["mtime_pairs_ns"][0][0],
            periodic[-1]["mtime_pairs_ns"][-1][1], periodic, *case["phase"])
        label = case["label"]
        if label[0] in (47248878731, 47253197562, 47258944803):
            require(not proof["passed"] and not proof["root_endpoint_identity_verified"]
                    and any(r["kind"] in ("Created", "Deleted") and
                            r["relative_path"] != TEMP_ROOT and
                            ("capture_begin_ticks" not in r.get("namespace_parent_metadata", {})
                             or "capture_end_ticks" not in r.get("namespace_parent_metadata", {}))
                            for r in rows), "Historical missing capture credited")
            if label[0] == 47253197562 and label[3] == "test_browser_smoke.ps1":
                require(not case["sampling_passed"] and "snapshot-incomplete" in case["original_reasons"],
                        "Historical independent sampling failure lost")
            incomplete.append(label)
            continue
        require(proof["passed"] and not proof["root_endpoint_identity_verified"],
                "Observed historical TEMP directory trace rejected: " + str(label) + " " + str(proof["errors"]))
        if label[0] == 47263052424 and label[3] == "test_browser_smoke.ps1":
            intermediate = next(s for s in proof["distinct_states"]
                                if s["mtime_ticks"] == 639319537072197240)
            require(intermediate["namespace_sequences"] == [16]
                    and intermediate["notice_sequences"] == []
                    and any(s["mtime_ticks"] == 639319537072204735
                            and s["namespace_sequences"] == [17]
                            and s["notice_sequences"] == [18] for s in proof["distinct_states"]),
                    "Historical distinct delete captures not retained")
        if label[0] == 47265648654 and label[3] == "control-winps-smoke-host":
            require(639319549285932486 in proof["coalesced_creation_ticks"],
                    "Historical late creation cohort not retained")
        accepted.append(label)
    # Real interleaved metadata-only write, not an extra namespace event.
    extra = json.loads(r'''{"label":[47265648654,144815486189,406],"rows":[[1,"Created","Temp/first.txt",639319548279822993,639319548279822993],[2,"Changed","Temp/first.txt",639319548279822993,null],[3,"Changed","Temp",639319548279822993,null],[4,"Created","Temp/second.txt",639319548282949475,639319548282949475],[5,"Changed","Temp/second.txt",639319548282949475,null],[6,"Changed","Temp",639319548282949475,null],[7,"Deleted","Temp/first.txt",null,639319548285569631],[8,"Changed","Temp",639319548285569631,null],[9,"Changed","Temp",639319548286681246,null],[10,"Deleted","Temp/second.txt",null,639319548287692120],[11,"Changed","Temp",639319548287692120,null]],"snapshots":[{"members":{"Temp/second.txt":["file",30,13441079818448706479,281474976721955,1796358028294947500,1796358028294947500]},"root_identity":[13441079818448706479,281474976721947,1796358027905966500],"root_mtime_ns":1796358028556963100,"stage":"delete-first.txt","utc_ns":[1796358028567779500,1796358028568068000]},{"members":{"Temp/second.txt":["file",30,13441079818448706479,281474976721955,1796358028294947500,1796358028294947500]},"root_identity":[13441079818448706479,281474976721947,1796358027905966500],"root_mtime_ns":1796358028668124600,"stage":"independent-directory-write","utc_ns":[1796358028668393600,1796358028668870900]}],"periodic":[{"after":"directory","before":"directory","before_size":null,"change":"mtime-changed","mtime_pairs_ns":[[1796358027905966500,1796358027982299300],[1796358027982299300,1796358028294947500],[1796358028294947500,1796358028556963100],[1796358028556963100,1796358028668124600],[1796358028668124600,1796358028769212000]],"path":"Temp","size":null,"windows_utc_ms":[[1796358027931,1796358028244],[1796358028243,1796358028556],[1796358028556,1796358028568],[1796358028567,1796358028668],[1796358028668,1796358028780]]}],"original_errors":["unpaired-directory-notice"]}''')
    a, b = extra["snapshots"]
    tick = b["root_mtime_ns"] // 100 + EPOCH_TICKS
    require(a["root_identity"] == b["root_identity"] and a["members"] == b["members"]
            and a["root_mtime_ns"] != b["root_mtime_ns"]
            and a["utc_ns"][1] < b["utc_ns"][0]
            and extra["original_errors"] == ["unpaired-directory-notice"]
            and [r[0] for r in extra["rows"] if r[1] == "Changed" and r[2] == TEMP_ROOT
                 and r[3] == tick] == [9]
            and not any(r[4] == tick for r in extra["rows"] if r[1] in ("Created", "Deleted"))
            and any([a["root_mtime_ns"], b["root_mtime_ns"]] in r["mtime_pairs_ns"]
                    for r in extra["periodic"]),
            "Real independent directory write control evidence differs")
    emit("R4_TEMP_HISTORICAL_TRACE_SELF_TEST", {"passed": True,
         "trace_only_cases": accepted, "missing_capture_rejected": incomplete,
         "real_extra_directory_write": [*extra["label"], 9],
         "root_endpoint_identity_verified": False, "release_gate_credit": False})


def phase_activity_self_tests():
    # Synthetic evidence only. The live entry still needs its own complete
    # sampler, child, root, host and unchanged-input receipts.
    begin, end = 1000, 2000
    ns0, ns1, ns2 = 900000000, 1100000000, 1200000000
    birth = EPOCH_TICKS + ns0 // 100
    t1, t2 = EPOCH_TICKS + ns1 // 100, EPOCH_TICKS + ns2 // 100
    root = ("directory", 1, 2, ns0, ns0)
    initial = {".": ("directory", 1, 1, ns0, ns0), TEMP_ROOT: root}
    final = dict(initial, Temp=(*root[:-1], ns2))
    maximum = {"files_changed": 0, "directories_changed": 1, "removed": 0, "incomplete": []}
    def record(seq, utc, mtime):
        return {"sequence": seq, "utc_ns": [utc, utc + 400],
                "monotonic_ns": [utc, utc + 400], "root_reads": [
                    {"utc_ns": [utc + offset, utc + offset + 100], "ordinary": True,
                     "root": [*root[:-1], mtime]} for offset in (0, 200)]}
    old, mid, last = (record(44, ns1 + 100000, ns0), record(45, ns1 + 25000000, ns1),
                      record(46, ns2 + 25000000, ns2))
    changes = [{"path": TEMP_ROOT, "change": "mtime-changed", "before": "directory",
                "after": "directory", "before_size": None, "size": None,
                "windows_utc_ms": [[1100, 1125], [1125, 1225]],
                "mtime_pairs_ns": [[ns0, ns1], [ns1, ns2]],
                "root_read_pairs": [{"previous": old, "current": mid},
                                    {"previous": mid, "current": last}]}]
    def fixture(name):
        meta = {"status": "file", "size": 13, "birth_ticks": t1, "mtime_ticks": t1}
        read = {**meta, "status": "ordinary-metadata", "identity": [1, 3, ns1],
                "ordinary_temp_identity_unchanged": True,
                "age_ns": 100, "metadata_only_reason": "fresh-at-sample-cadence"}
        def parent(tick):
            return {"status": "directory", "size": None, "birth_ticks": birth,
                    "mtime_ticks": tick, "capture_begin_ticks": tick + 10,
                    "capture_end_ticks": tick + 11}
        def notice(seq, kind, path, tick, metadata, **extra):
            return {"sequence": seq, "kind": kind, "relative_path": path,
                    "received_utc_ticks": tick, "event_metadata": metadata, **extra}
        path = TEMP_PREFIX + name
        return [notice(1, "Created", path, t1 + 10, dict(meta),
                       namespace_parent_metadata=parent(t1), read=deepcopy(read)),
                notice(2, "Changed", path, t1 + 12, dict(meta), read=deepcopy(read)),
                notice(3, "Changed", TEMP_ROOT, t1 + 20,
                       {"status": "directory", "size": None, "birth_ticks": birth, "mtime_ticks": t1}),
                notice(4, "Deleted", path, t2 + 10, {"status": "absent", "size": None,
                       "birth_ticks": None, "mtime_ticks": None}, namespace_parent_metadata=parent(t2)),
                notice(5, "Changed", TEMP_ROOT, t2 + 20,
                       {"status": "directory", "size": None, "birth_ticks": birth, "mtime_ticks": t2})]
    def report(rows, *, before=None, after=None, sample=None, observed=None, host=None,
               errors=None, legacy=False):
        a, b = before if before is not None else (initial, set()), after if after is not None else (final, set())
        observed = changes if observed is None else observed
        result = assessment(rows, errors or [], a, b, maximum, host or set(), observed,
                            begin, end, sample if sample is not None else {"passed": True},
                            phase_activity=not legacy)
        return bind_directory_proof(result, rows, a, b, observed, begin, end,
                                    require_exact_reads=True, phase_activity=not legacy)
    def compare(a, b, inputs=True):
        return compare_cases(a, b, True, inputs, True, strict_directory=True, phase_activity=True)
    a, c = fixture("ordinary-a.dat"), fixture("ordinary-b.dat")
    ar, cr = report(a), report(c)
    good = compare(ar, cr)
    require(good["passed"] and good["matched_lifecycles"][0]["content_status"] == "UNKNOWN"
            and not good["directory_lifecycle_comparison"]["all_known_hashes_match"],
            "Phase-bounded ordinary transient without SHA rejected")
    tests = 1
    def verified(rows, digest="a" * 64):
        result = deepcopy(rows)
        for row in result:
            if "read" in row:
                row["read"].update(status="verified", sha256=digest)
        return result
    old_proof = report(verified(a), legacy=True)
    require(not old_proof["passed"] and old_proof["directory_lifecycle_proof"]["errors"] ==
            ["directory-tick-outside-actual-sample-window"], "Legacy timing replay no longer exact")
    require(compare(report(verified(a)), cr)["passed"], "Known versus unknown transient rejected")
    tests += 2
    gone = deepcopy(a)
    gone[1]["read"] = {"status": "unknown-disappeared", "reason": "FileNotFoundError", "winerror": 2,
                        "leaf_absent": True, "ordinary_temp_identity_unchanged": True}
    require(compare(report(gone), cr)["passed"], "Explicit disappearance rejected")
    tests += 1
    fewer = deepcopy(c)
    fewer.pop(1)
    for seq, row in enumerate(fewer, 1):
        row["sequence"] = seq
    require(compare(ar, report(fewer))["passed"], "Benign Changed-notice count mismatch rejected")
    tests += 1
    def reject(label, bad, control=cr):
        nonlocal tests
        require(not compare(bad, control)["passed"], "Phase activity negative accepted: " + label)
        tests += 1
    reject("host", report(a, host={"TEMP"}))
    reject("overflow", report(a, errors=["InternalBufferOverflowException"]))
    reject("sampling-incomplete", report(a, sample={"passed": False}))
    reject("missing-root", report(a, after=({".": initial["."]}, set())))
    reject("replaced-root", report(a, after=(dict(final, Temp=("directory", 1, 99, ns0, ns2)), set())))
    reject("residue", report(a, after=(dict(final, **{TEMP_PREFIX + "left.dat": ("file", 13, 1, 3, ns1, ns1)}), set())))
    bad = deepcopy(changes); bad[0]["root_read_pairs"][0]["current"]["root_reads"][0]["ordinary"] = False
    reject("nonordinary-root-read", report(a, observed=bad))
    bad = deepcopy(changes); bad[0]["root_read_pairs"].pop()
    reject("missing-adjacent-root-receipt", report(a, observed=bad))
    bad = deepcopy(a); bad[0]["relative_path"] = "AppData/escape.dat"
    reject("outside-temp", report(bad))
    bad = deepcopy(a); bad[0]["event_metadata"]["status"] = "unsafe"
    reject("reparse", report(bad))
    bad = deepcopy(a); bad[1]["read"].update(status="unsafe-or-read-error", leaf_absent=True,
                                              cache_reason="handle-path-mismatch")
    reject("unsafe-handle-is-not-disappearance", report(bad))
    bad = deepcopy(a); bad[1]["read"]["identity"][1] += 1
    reject("leaf-replacement", report(bad))
    bad = deepcopy(a); bad[1]["read"].pop("identity")
    reject("missing-ordinary-identity", report(bad))
    bad = deepcopy(gone); bad[1]["read"]["winerror"] = 5
    reject("access-denial-is-not-disappearance", report(bad))
    bad = deepcopy(gone); bad[1]["read"]["leaf_absent"] = False
    reject("unconfirmed-disappearance", report(bad))
    bad = deepcopy(a); bad[1]["read"]["sha256"] = "b" * 64
    reject("digest-hidden-in-unknown", report(bad))
    bad = verified(a); bad[1]["read"]["sha256"] = "b" * 64
    reject("within-file-sha-conflict", report(bad))
    reject("known-pair-sha-conflict", report(verified(a)), report(verified(fewer, "b" * 64)))
    bad = deepcopy(a); bad[3]["received_utc_ticks"] = EPOCH_TICKS + (end + 1) * 10000
    reject("out-of-phase-delete", report(bad))
    bad = deepcopy(a); bad.pop(3)
    for seq, row in enumerate(bad, 1): row["sequence"] = seq
    reject("missing-delete", report(bad))
    bad = deepcopy(a); bad.append(deepcopy(bad[-1])); bad[-1]["sequence"] = 6
    require(compare(report(bad), cr)["passed"], "Independent owned directory notice rejected")
    tests += 1
    bad = [deepcopy(row) for row in a if row["relative_path"] != TEMP_ROOT]
    for seq, row in enumerate(bad, 1):
        row["sequence"] = seq
    require(compare(ar, report(bad))["passed"], "Unpaired periodic owned root evidence rejected")
    tests += 1
    bad = deepcopy(a); bad[2]["event_metadata"]["birth_ticks"] += 1
    reject("wrong-root-notice-birth", report(bad))
    bad = deepcopy(a); bad[3]["namespace_parent_metadata"]["birth_ticks"] += 1
    reject("wrong-parent-birth", report(bad))
    bad = deepcopy(changes); bad[0]["root_read_pairs"][0]["current"]["root_reads"][0]["root"][2] += 1
    reject("replaced-intermediate-root", report(a, observed=bad))
    require(not compare(ar, cr, inputs=False)["passed"], "Changed WhatIf input accepted")
    tests += 1
    emit("R4_TEMP_PHASE_ACTIVITY_SELF_TEST", {"passed": True, "cases": tests,
         "unknown_sha_is_not_content_equality": True, "local_tick_order_required": False,
         "unsafe_evidence_rejected": True, "release_gate_credit": False})


def observation_self_tests(owned):
    probe = owned_dir(owned / "observation-self-test")
    file = probe / "known-owned.txt"
    put(file, b"ordinary observation self-test")
    state, issues = detailed_snapshot(probe)
    require(not issues and state == ISO.snapshot(probe), "Detailed ordinary snapshot differs")
    def lose_entry(path):
        if path == file:
            raise FileNotFoundError()
        return path.lstat()
    lost, lost_issues = detailed_snapshot(probe, lstat=lose_entry)
    require(lost[1] == {"disappeared-during-sample"}
            and len(lost_issues) == 1 and lost_issues[0]["path"] == "known-owned.txt",
            "Exact lost-entry failure not retained")
    monitor = HostEvidence({"TEMP": probe, "TMP": probe, "NativeTEMP": probe})
    put(probe / "extra-owned.txt", b"alias negative")
    monitor.sample()
    report = monitor.report()
    require(not report["passed"] and report["unique_root_count"] == 1
            and set(report["host_changed_labels"]) == {"TEMP", "TMP", "NativeTEMP"}
            and sum(r["change"] == "added" for r in report["metadata_deltas"]) == 1,
            "Aliased host delta not recorded exactly once and rejected")
    emit("R4_OBSERVATION_SELF_TEST", {"passed": True, "ordinary_snapshot_matches": True,
         "lost_entry": lost_issues[0], "alias_delta_rejected": True,
         "alias_evidence": report})


def negative_controls(owned, exe):
    # Actual managed-observer negative, not an alternate WinPS baseline.
    case = owned_dir(owned / "negative-controls")
    watched = owned_dir(case / "observed")
    startup = owned_dir(watched / "startup")
    temp = owned_dir(watched / "Temp")
    profile = owned_dir(startup / "AppData/Local/Microsoft/Windows/PowerShell")
    sentinel = owned_dir(watched / "escape-sentinel")
    observer_env = env_for(owned_dir(case / "observer-runtime"), "split")
    before = ISO.snapshot(watched)
    watcher = NotificationReader(exe, watched, observer_env, before)
    try:
        begin = time.time_ns() // 1000000
        file = temp / "arbitrary.txt"
        data = b"synthetic negative control; not a policy probe"
        put(file, data)
        time.sleep(0.5)
        file.unlink()
        outside = sentinel / "escape.txt"
        put(outside, b"synthetic outside-temp negative")
        time.sleep(0.5)
        outside.unlink()
        put(profile / "StartupProfileData-NonInteractive", b"synthetic persistent profile state")
        time.sleep(0.5)
        end = time.time_ns() // 1000000
        rows, errors = watcher.close()
    finally:
        if watcher.proc.poll() is None:
            watcher.close()
    after = ISO.snapshot(watched)
    maximum = ISO.delta(before, after)
    proof = assessment(rows, errors, before, after, maximum, set(), [],
                       begin, end, {"passed": True})
    require(not errors and "outside-exact-temp" in proof["reasons"]
            and "startup-residue-or-directory-identity-changed" in proof["reasons"],
            "Real outside-temp/profile residue negative was not rejected")
    pair = next((x for x in proof["observed_file_pairs"] if x["relative_path"] == "Temp/arbitrary.txt"), None)
    require(pair and pair["complete_observed_lifecycle"]
            and pair["sha256"] == hashlib.sha256(data).hexdigest(),
            "Negative-control observer could not verify ordinary add/read/delete")
    # Without a corresponding real control, even this completely
    # observed ordinary TEMP lifecycle cannot pass.
    empty = dict(proof, passed=True, observed_file_pairs=[], reasons=[],
                 directory_counts=[], directory_notifications=[], periodic_total=0, notifications=0)
    arbitrary = dict(empty, observed_file_pairs=[pair])
    require(not compare_cases(arbitrary, empty, True, True, True)["passed"],
            "Unmatched ordinary TEMP file accepted")
    emit("R4_WINPS_TARGETED_NEGATIVES", {"passed": True, "arbitrary_file_rejected": True,
         "outside_temp_rejected": True, "persistent_profile_rejected": True,
         "ordinary_add_hash_delete_verified": True, "raw_notifications": rows, "proof": proof})




def independent_directory_negative(owned, exe):
    case = owned_dir(owned / "directory-negative")
    watched = owned_dir(case / "observed")
    temp = owned_dir(watched / TEMP_ROOT)
    runtime = env_for(owned_dir(case / "observer-runtime"), "split")
    before, issues = detailed_snapshot(watched)
    require(not issues and not before[1], "Independent directory negative initial sample incomplete")
    watcher = NotificationReader(exe, watched, runtime, before)
    try:
        begin = time.time_ns() // 1000000
        time.sleep(0.02)
        early_exit = time.time_ns() // 1000000
        # A REAL extra directory write on our disposable TEMP only, with
        # no namespace transition. Do not use this as a positive baseline.
        time.sleep(0.05)
        os.utime(temp, None)
        time.sleep(0.5)
        end = time.time_ns() // 1000000
        rows, errors = watcher.close()
    finally:
        if watcher.proc.poll() is None:
            watcher.close()
    after, issues = detailed_snapshot(watched)
    require(not errors and not issues and not after[1] and before[0][TEMP_ROOT] != after[0][TEMP_ROOT]
            and any(r["relative_path"] == TEMP_ROOT and r["kind"] == "Changed" for r in rows),
            "Actual independent directory write was not observed")
    events = {}
    require(ISO.smoke_changes(before, after, events, (begin, end)), "Negative sample detail missing")
    changes = list(events.values())
    base = assessment(rows, [], before, after, ISO.delta(before, after), set(), changes,
                      begin, end, {"passed": True})
    result = bind_directory_proof(base, rows, before, after, changes, begin, end)
    require(not result["passed"] and not result["directory_lifecycle_proof"]["passed"]
            and "unpaired-directory-notice" in result["directory_lifecycle_proof"]["errors"],
            "Independent real directory write accepted")
    # Even identical unexplained observations on both sides cannot pass.
    require(not compare_cases(result, result, True, True, True, strict_directory=True)["passed"],
            "Identical independent directory writes accepted")
    late = assessment(rows, [], before, after, ISO.delta(before, after), set(), changes,
                      begin, early_exit, {"passed": True})
    require(not late["passed"] and "notification-sequence-or-phase" in late["reasons"],
            "Real post-boundary directory notification was accepted")
    emit("R4_TEMP_REAL_DIRECTORY_NEGATIVE", {"passed": True, "independent_write_rejected": True,
         "post_boundary_write_rejected": True, "early_exit_ms": early_exit,
         "raw_notifications": rows, "raw_periodic_changes": changes,
         "proof": result["directory_lifecycle_proof"]})


def system_pe_digest(path):
    """Identity check for the trusted system PE, NOT a temporary evidence file.

    Windows servicing may hardlink system executables. Retain ordinary-file,
    non-reparse, exact-path, handle identity and stable-content checks without
    imposing the unrelated single-link cache invariant. No native API or
    policy changes are needed here.
    """
    require(path.is_absolute() and len(path.drive) == 2 and path.drive[1] == ":"
            and path.drive[0].isascii() and path.drive[0].isalpha()
            and all(p not in ("", ".", "..") and ":" not in p
                    and not p.endswith((".", " ")) for p in path.parts[1:]),
            "System PE is not an ordinary absolute local path")

    def path_state():
        for parent in reversed(path.parents):
            info = parent.lstat()
            attrs = getattr(info, "st_file_attributes", None)
            require(attrs is not None and not attrs & 0x400 and stat.S_ISDIR(info.st_mode),
                    "System PE ancestor is not an ordinary directory")
        info = path.lstat()
        attrs = getattr(info, "st_file_attributes", None)
        require(attrs is not None and not attrs & 0x400 and stat.S_ISREG(info.st_mode),
                "System PE leaf is not an ordinary file")
        require(os.path.normcase(str(path.resolve(strict=True))) == os.path.normcase(str(path)),
                "System PE resolved to an unexpected path")
        require(info.st_ino != 0 and info.st_size > 0, "System PE identity or size unavailable")
        return info

    def identity(info):
        return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns)

    before = path_state()
    expected = identity(before)
    with path.open("rb") as stream:
        require(stat.S_ISREG(os.fstat(stream.fileno()).st_mode)
                and identity(os.fstat(stream.fileno())) == expected,
                "System PE read handle identity mismatch")
        require(stream.read(2) == b"MZ", "Trusted system executable is not a PE")
        stream.seek(0)
        sha = hashlib.sha256()
        count = 0
        for chunk in iter(lambda: stream.read(65536), b""):
            count += len(chunk)
            require(count <= before.st_size, "System PE grew during read")
            sha.update(chunk)
        require(count == before.st_size and identity(os.fstat(stream.fileno())) == expected
                and identity(path_state()) == expected, "System PE changed during read")
    require(identity(path_state()) == expected, "System PE changed after read")
    return expected, sha.hexdigest(), before.st_nlink


def verified_system_winps():
    # The existing Actions WinPS shell supplies the OS Windows directory,
    # its own exact PSHOME, 5.1/x64 identity and a validated Microsoft
    # Authenticode signature. Never select an engine through PATH.
    windows = Path(os.environ["R4_RELEASE_WINDOWS_ROOT"])
    require(os.path.normcase(str(windows)) ==
            os.path.normcase(str(Path(os.environ["SystemRoot"])))
            and os.path.normcase(str(windows.resolve(strict=True))) == os.path.normcase(str(windows)),
            "Runner Windows root differs from trusted Windows directory")
    engine = windows / "System32/WindowsPowerShell/v1.0/powershell.exe"
    require(os.path.normcase(str(engine)) ==
            os.path.normcase(os.environ["R4_RELEASE_WINPS_PATH"])
            and sys.maxsize > 2**32
            and re.fullmatch(r"5\.1\.[0-9.]+", os.environ["R4_RELEASE_WINPS_VERSION"])
            and os.environ["R4_RELEASE_WINPS_SIGNATURE"] == "ValidMicrosoft",
            "Untrusted WinPS 5.1 runner identity")
    expected_hash = os.environ["R4_RELEASE_WINPS_SHA256"]
    require(re.fullmatch(r"[0-9a-f]{64}", expected_hash), "Missing independent WinPS SHA-256")
    identity, sha, links = system_pe_digest(engine)
    require(sha == expected_hash, "WinPS SHA-256 differs from trusted runner read")
    emit("R4_WINPS_SYSTEM_PE", {"passed": True, "path": "System32/WindowsPowerShell/v1.0/powershell.exe",
         "version": os.environ["R4_RELEASE_WINPS_VERSION"], "signature": "ValidMicrosoft",
         "sha256": sha, "link_count": links, "size": identity[2],
         "ordinary_path_and_handle_verified": True, "single_link_cache_gate_used": False})
    return engine, identity, sha



def configure(iso, base_env):
    global ISO, BASE_ENV
    ISO, BASE_ENV = iso, dict(base_env)


def normalized_path(path):
    return os.path.normcase(os.path.normpath(path))


def observation_environment(source):
    return (os.name == "nt" and os.environ.get("GITHUB_ACTIONS") == "true"
            and os.environ.get("RUNNER_ENVIRONMENT") == "github-hosted"
            and os.environ.get("GITHUB_REPOSITORY") == "rileyaaa/Portable"
            and os.environ.get("GITHUB_SHA") == source)


def release_scope(source):
    return (observation_environment(source)
            and (os.environ.get("GITHUB_REF"), os.environ.get("GITHUB_EVENT_NAME")) in (
                ("refs/heads/dev/portable-0.172.0-r4-repack6", "push"),
                ("refs/heads/main", "workflow_dispatch")))


TARGETED_WORKFLOW = "r4-winps-temp-targeted-once.yml"


def targeted_scope(source):
    # A separately identified, read-only source checkout. It cannot
    # emit a formal ZIP receipt or satisfy the release publisher.
    return (observation_environment(source) and os.environ.get("GITHUB_EVENT_NAME") == "push"
            and os.environ.get("GITHUB_REF") == "refs/heads/dev/portable-0.172.0-r4-final3"
            and os.environ.get("GITHUB_WORKFLOW_REF") ==
                "rileyaaa/Portable/.github/workflows/" + TARGETED_WORKFLOW +
                "@refs/heads/dev/portable-0.172.0-r4-final3")


def prepare_release_launch(iso, source, zip_sha):
    """Run in the ORIGINAL package-Python native-suite process."""
    require(release_scope(source) and re.fullmatch(r"[0-9a-f]{64}", zip_sha),
            "Unapproved release TEMP observation launch")
    return prepare_observation_launch(iso, source, zip_sha, "EXACT_CUSTOMER_ZIP")


def prepare_targeted_launch(iso, source):
    require(targeted_scope(source), "Unapproved targeted source-only observation")
    return prepare_observation_launch(iso, source, None, "TARGETED_SOURCE_NO_ZIP")


def prepare_observation_launch(iso, source, zip_sha, scope):
    configure(iso, os.environ)
    roots = iso.host_roots(include_shell=True)
    require("ShellNativeTEMP" in roots and not any(
        Path(os.path.abspath(p)).is_relative_to(ROOT) for p in roots.values()),
        "Original host roots are not independent")
    _, launch, identity = iso.browser_smoke_environment(ROOT)
    try:
        env = env_for(launch, "split")
        initial, issues = detailed_snapshot(launch)
        require(not initial[1] and not issues, "Incomplete launch inventory")
        info = {"source": source, "zip_sha256": zip_sha, "scope": scope, "launch": str(launch),
                "launch_identity": identity, "launch_initial": initial[0],
                "original": {key: os.environ.get(key) for key in ISOLATION_KEYS},
                "roots": {key: str(path) for key, path in roots.items()}}
        env["R4_RELEASE_CONTEXT_JSON"] = json.dumps(info, ensure_ascii=True)
        return env, (launch, identity)
    except BaseException:
        iso.cleanup_smoke_host(launch, identity)
        raise


def fixture_inventory(owned):
    """Exact stable business input, including large owned browser binaries.
    The original transient-file cache reader remains unchanged. This path
    reads ONLY the disposable ordinary single-link fixture, never host files.
    """
    root, identity = owned
    ISO.verify_smoke_host(root, identity)
    state, issues = detailed_snapshot(root)
    require(not state[1] and not issues, "Incomplete cleaner input")
    hashes = {}
    def checked(path, expected):
        ISO.checked_smoke_directory(path.parent)
        info = path.lstat()
        require(getattr(info, "st_file_attributes", 0) & 0x1400 == 0
                and stat.S_ISREG(info.st_mode) and info.st_nlink == 1
                and info.st_ino and getattr(info, "st_birthtime_ns", None) is not None
                and ("file", info.st_size, info.st_dev, info.st_ino,
                     info.st_birthtime_ns, info.st_mtime_ns) == expected,
                "Cleaner input is not the sampled ordinary file")
        return info
    for name, value in state[0].items():
        if value[0] != "file":
            continue
        path = root / name
        if value[1] <= ISO.JIT_LIMIT:
            _, digest = ISO.cache_digest(path, value)
            hashes[name] = digest.hex()
            continue
        expected = checked(path, value)
        h = hashlib.sha256()
        total = 0
        with path.open("rb") as stream:
            def handle_ok():
                info = os.fstat(stream.fileno())
                return (stat.S_ISREG(info.st_mode) and info.st_nlink == 1
                        and info.st_dev == expected.st_dev and info.st_ino == expected.st_ino
                        and info.st_size == expected.st_size
                        and info.st_birthtime_ns == expected.st_birthtime_ns
                        and info.st_mtime_ns == expected.st_mtime_ns)
            require(handle_ok(), "Cleaner input handle identity mismatch")
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                total += len(chunk)
                require(total <= expected.st_size, "Cleaner input grew")
                h.update(chunk)
            require(total == expected.st_size and handle_ok(), "Cleaner input changed during read")
        checked(path, value)
        hashes[name] = h.hexdigest()
    end, end_issues = detailed_snapshot(root)
    require(end == state and not end_issues, "Cleaner input changed during inventory")
    return state, hashes


def fixture_fingerprint(inventory):
    state, hashes = inventory
    rows = []
    for name, value in state[0].items():
        key = base64.b64encode(name.encode("utf-8")).decode("ascii")
        if value[0] == "file":
            rows.append(key + "\tf\t" + str(value[1]) + "\t" + hashes[name])
        else:
            require(value[0] == "directory", "Unexpected cleaner input type")
            rows.append(key + "\td\t-\t-")
    return hashlib.sha256("\n".join(sorted(rows)).encode("ascii")).hexdigest()


class ReleaseContext:
    def __init__(self, iso):
        info = json.loads(os.environ.pop("R4_RELEASE_CONTEXT_JSON"))
        self.source = info["source"]
        self.zip_sha = info["zip_sha256"]
        self.scope = info.get("scope", "EXACT_CUSTOMER_ZIP")
        require((self.scope == "EXACT_CUSTOMER_ZIP" and release_scope(self.source)
                 and isinstance(self.zip_sha, str) and re.fullmatch(r"[0-9a-f]{64}", self.zip_sha))
                or (self.scope == "TARGETED_SOURCE_NO_ZIP" and self.zip_sha is None
                    and targeted_scope(self.source)), "Unexpected observation scope")
        self.base_env = os.environ.copy()
        require(set(info["original"]) == set(ISOLATION_KEYS), "Incomplete original environment")
        for key, value in info["original"].items():
            require(value is None or isinstance(value, str), "Bad original environment value")
            if value is None:
                self.base_env.pop(key, None)
            else:
                self.base_env[key] = value
        configure(iso, self.base_env)
        self.launch = Path(info["launch"])
        ISO.verify_smoke_host(self.launch, tuple(info["launch_identity"]))
        profile = self.launch / "Profile"
        expected = {"TEMP": self.launch / "Temp", "TMP": self.launch / "Temp",
                    "TMPDIR": self.launch / "Temp", "HOME": profile, "USERPROFILE": profile,
                    "LOCALAPPDATA": profile / "AppData/Local", "APPDATA": profile / "AppData/Roaming"}
        require(all(Path(os.environ[key]) == path for key, path in expected.items())
                and os.environ["HOMEDRIVE"] == profile.drive
                and os.environ["HOMEPATH"] == str(profile)[len(profile.drive):]
                and os.environ["PSModuleAnalysisCachePath"] == "NUL",
                "Orchestrator did not start in the exact isolated environment")
        self.launch_initial, issues = detailed_snapshot(self.launch)
        require(not issues and not self.launch_initial[1]
                and json.loads(json.dumps(self.launch_initial[0])) == info["launch_initial"]
                and set(self.launch_initial[0]) == {".", "Temp", "Profile", "Profile/AppData",
                    "Profile/AppData/Local", "Profile/AppData/Roaming"},
                "Unexpected launch residue or incomplete sample")
        self.roots = {label: Path(value) for label, value in info["roots"].items()}
        home, local, roaming = (Path(self.base_env[k]) for k in ("USERPROFILE", "LOCALAPPDATA", "APPDATA"))
        expected_roots = {
            "LocalLow": home / "AppData/LocalLow", "Android": home / ".android",
            "SSH": home / ".ssh", "Codex": home / ".codex", "NpmHome": home / ".npm",
            "Npmrc": home / ".npmrc", "NodeHistory": home / ".node_repl_history",
            "Pip": local / "pip", "PythonUser": roaming / "Python", "NpmCache": local / "npm-cache",
            "NpmRoaming": roaming / "npm", "Corepack": local / "node/corepack",
            "Chrome": local / "Google/Chrome", "Chromium": local / "Chromium",
            "Playwright": local / "ms-playwright", "CrashDumps": local / "CrashDumps",
            "PowerShell": local / "Microsoft/Windows/PowerShell",
            "TEMP": Path(self.base_env["TEMP"]), "TMP": Path(self.base_env["TMP"]),
            "ShellNativeTEMP": Path(self.base_env["R4_RELEASE_SHELL_TEMP"]),
            "NativeProfileAndroid": Path(self.base_env["R4_RELEASE_SHELL_PROFILE"]) / ".android",
        }
        require(set(self.roots) == set(expected_roots) | {"NativeTEMP"}
                and all(self.roots[key] == path for key, path in expected_roots.items())
                and all(p.is_absolute() and not p.is_relative_to(ROOT) for p in self.roots.values()),
                "Original host roots are incomplete or changed")
        for label in ("NativeTEMP", "ShellNativeTEMP"):
            state, issues = detailed_snapshot(self.roots[label], exclude=ROOT)
            require(not state[1] and not issues and state[0].get(".", (None,))[0] == "directory",
                    "Real host TEMP is missing or incomplete: " + label)
        self.engine, self.engine_identity, self.engine_digest = verified_system_winps()
        self.setup_host = HostEvidence(self.roots)
        self.helper = None
        self.active = None
        self.comparison = None
        self.setup_ok = False
        emit("R4_RELEASE_LAUNCH_SCOPE" if self.scope == "EXACT_CUSTOMER_ZIP" else "R4_TARGETED_LAUNCH_SCOPE",
             {"passed": True, "source": self.source, "scope": self.scope, "zip_sha256": self.zip_sha, "root_aliases": ISO.root_aliases(self.roots),
             "same_original_environment": True, "owned_inventory": self.launch_initial[0],
             "host_change_exemption": False})

    def setup(self):
        _, owned, identity = ISO.browser_smoke_environment(ROOT)
        self.helper = (owned, identity)
        prep = owned_dir(owned / "observer-build")
        compile_env = env_for(owned_dir(prep / "runtime"), "split")
        compiler = Path(os.environ["SystemRoot"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
        require(compiler.is_file(), "Existing .NET Framework compiler unavailable")
        self.exe = prep / "OwnedDirectoryObserver.exe"
        subprocess.run([str(compiler), "/nologo", "/target:exe", "/out:" + str(self.exe),
                        str(ROOT / "tests/winps_temp_observer.cs")],
                       cwd=prep, env=compile_env, check=True, timeout=60)
        require(self.exe.is_file(), "Managed observer build missing")
        self.setup_host.sample()
        contract_self_tests()
        sampling_self_tests()
        directory_proof_self_tests()
        historical_directory_trace_self_tests()
        temp_ipc_self_tests()
        phase_activity_self_tests()
        observation_self_tests(owned)
        negative_controls(owned, self.exe)
        independent_directory_negative(owned, self.exe)
        self.setup_host.sample()
        setup_report = self.setup_host.report()
        launch_now, issues = detailed_snapshot(self.launch)
        self.setup_ok = setup_report["passed"] and launch_now == self.launch_initial and not issues
        emit("R4_RELEASE_TEMP_SETUP", {"passed": self.setup_ok, "host": setup_report,
                                      "launch_issues": issues, "contract_tests": 35})
        require(self.setup_ok, "Release TEMP observer setup changed host or launch scope")

    def begin(self, owned):
        require(self.active is None and self.setup_ok, "Observer already active or not qualified")
        ISO.verify_smoke_host(*owned)
        initial, issues = detailed_snapshot(owned[0])
        require(not initial[1] and not issues and set(initial[0]) == {
            ".", "AppData", "AppData/Roaming", TEMP_ROOT},
            "Cleaner TEMP not independently empty")
        runtime = owned_dir(self.helper[0] / ("observer-runtime-" + owned[0].name))
        env = env_for(runtime, "split")
        runtime_state, runtime_issues = detailed_snapshot(runtime)
        require(not runtime_state[1] and not runtime_issues, "Incomplete observer runtime")
        self.aux = {"observer-runtime": (runtime, runtime_state),
                    "diagnostic-launch": (self.launch, self.launch_initial)}
        self.aux_previous = {key: state for key, (_, state) in self.aux.items()}
        self.aux_changes = {key: {} for key in self.aux}
        self.aux_errors = set()
        self.aux_issues = []
        self.aux_previous_ms = time.time_ns() // 1000000
        self.aux_trace = SampleTrace(OWNED_TEMP_WINDOW_NS)
        self.aux_stop = threading.Event()
        self.aux_ready = threading.Event()
        self.aux_thread = None
        self.work_intervals = []
        self.work_overflow = False
        self.active = NotificationReader(self.exe, owned[0], env, initial, phase_activity=True)
        return self.active

    def sample_aux(self, due_ns):
        begin_ns, begin_utc_ns = time.monotonic_ns(), time.time_ns()
        cpu = time.thread_time_ns()
        begin = begin_utc_ns // 1000000
        metrics = {}
        for name, (root, initial) in self.aux.items():
            started = time.monotonic_ns()
            state, issues = detailed_snapshot(root, timing=metrics)
            metrics[name + "_snapshot_ns"] = time.monotonic_ns() - started
            started = time.monotonic_ns()
            if state != initial or issues:
                self.aux_errors.add(name + "-changed-or-incomplete")
            if not ISO.smoke_changes(self.aux_previous[name], state, self.aux_changes[name],
                                     (self.aux_previous_ms, time.time_ns() // 1000000)):
                self.aux_errors.add(name + "-detail-limit")
            self.aux_previous[name] = state
            for issue in issues:
                if len(self.aux_issues) >= DETAIL_LIMIT:
                    self.aux_errors.add("auxiliary-issue-detail-limit")
                    break
                self.aux_issues.append({"scope": name, "sample_begin_ms": begin, **issue})
            metrics[name + "_collection_ns"] = time.monotonic_ns() - started
        self.aux_previous_ms = begin
        metrics["thread_cpu_ns"] = time.thread_time_ns() - cpu
        self.aux_trace.record(due_ns, begin_ns, begin_utc_ns, time.monotonic_ns(),
                              time.time_ns(), metrics)
        self.aux_ready.set()

    def start_aux_sampling(self):
        require(self.aux_thread is None, "Auxiliary sampler already started")
        def run():
            try:
                periodic_samples(self.aux_stop, self.sample_aux)
            except Exception:
                self.aux_errors.add("auxiliary-sampler-error")
            finally:
                self.aux_ready.set()
        self.aux_thread = threading.Thread(target=run, daemon=True)
        self.aux_thread.start()
        require(self.aux_ready.wait(10) and not self.aux_errors,
                "Auxiliary sampler failed to initialize")

    def stop_aux_sampling(self):
        if self.aux_thread is None:
            return
        self.aux_stop.set()
        self.aux_thread.join(10)
        require(not self.aux_thread.is_alive(), "Auxiliary sampler failed to stop")

    def measure_work(self, label, function, *args):
        # Only the existing broad sampler uses this trace. No shared
        # lock or work queue is touched by the fine TEMP sampler.
        started = time.monotonic_ns()
        cpu = time.thread_time_ns()
        try:
            return function(*args)
        finally:
            ended = time.monotonic_ns()
            if len(self.work_intervals) >= 16384:
                self.work_overflow = True
            else:
                self.work_intervals.append({"label": label, "begin_ns": started,
                                            "end_ns": ended, "thread_cpu_ns": time.thread_time_ns() - cpu})

    def sampling_diagnostics(self, sampling, rows, markers, launched_ns, final_broad_ns,
                             records, idle):

        begin, end = (dict(markers).get(key) for key in ("cleaner-begin", "cleaner-end"))
        aux = self.aux_trace.report(begin, end)
        trace = sampling["timing_trace"]
        profile = sampling["profile_sampling"]
        ipc = sampling["owned_temp_ipc"]
        def full_coverage(value):
            first, last = value["first_monotonic_interval_ns"], value["last_monotonic_interval_ns"]
            return bool(first and last and first[1] <= launched_ns <= final_broad_ns <= last[0])
        all_coverage = all(full_coverage(value) for value in (trace, profile, aux))
        if not all_coverage:
            self.aux_errors.add("full-run-sampler-coverage-incomplete")
        if not profile["passed"]:
            self.aux_errors.add("profile-resolution-incomplete")
        if not ipc["passed"]:
            self.aux_errors.add("owned-temp-ipc-incomplete")
        if not aux["passed"] or self.aux_errors:
            self.aux_errors.add("auxiliary-resolution-incomplete")
        if self.work_overflow:
            self.aux_errors.add("work-timing-detail-limit")
        external = records.get("io_work", {})
        wanted = (("preview-tree-verify", "preview-launch-verify") if idle else
                  ("source-tree-verify", "fixture-copy", "source-fingerprint", "preview-fingerprint"))
        external_rows = []
        prior = self.aux_trace.first_ms * 10000 + EPOCH_TICKS if self.aux_trace.first_ms is not None else None
        for label in wanted:
            ticks = external.get(label)
            if (prior is None or not ticks or len(ticks) != 2 or type(begin) is not int
                    or not prior <= ticks[0] <= ticks[1] <= EPOCH_TICKS + begin * 10000 + 9999):
                self.aux_errors.add("external-cleaner-io-timing-incomplete")
                break
            external_rows.append({"label": label, "begin_utc_ns": (ticks[0] - EPOCH_TICKS) * 100,
                                  "end_utc_ns": (ticks[1] - EPOCH_TICKS) * 100,
                                  "wall_ns": (ticks[1] - ticks[0]) * 100})
            prior = ticks[1]
        if set(external) != set(wanted):
            self.aux_errors.add("external-cleaner-io-timing-scope")
        work = list(self.work_intervals)
        for row in rows:
            timing = row.get("read", {}).get("timing")
            if timing is None:
                continue
            work.append({"label": "hash-queue", "sequence": row["sequence"],
                         "begin_ns": timing["queued_ns"], "end_ns": timing["started_ns"]})
            work.append({"label": "guarded-hash-worker", "sequence": row["sequence"],
                         "begin_ns": timing["started_ns"], "end_ns": timing["ended_ns"],
                         "thread_cpu_ns": timing["thread_cpu_ns"],
                         "guarded_path_ns": timing.get("guarded_path_ns"),
                         "guarded_hash_read_ns": timing.get("guarded_hash_read_ns")})
        for lo, hi in self.aux_trace.intervals:
            work.append({"label": "auxiliary-metadata", "begin_ns": lo, "end_ns": hi})

        def overlap(window):
            if window is None:
                return None
            lo, hi = window["window_begin_ns"], window["window_end_ns"]
            totals, details = Counter(), []
            for item in work:
                amount = min(hi, item["end_ns"]) - max(lo, item["begin_ns"])
                if amount <= 0:
                    continue
                totals[item["label"]] += amount
                if len(details) < DETAIL_LIMIT:
                    details.append({**item, "overlap_ns": amount})
                else:
                    self.aux_errors.add("overlap-detail-limit")
            external_overlaps = []
            for item in external_rows:
                amount = min(window["window_end_utc_ns"], item["end_utc_ns"]) - max(
                    window["window_begin_utc_ns"], item["begin_utc_ns"])
                if amount > 0:
                    external_overlaps.append({**item, "utc_overlap_ns": amount})
            return {"window": window, "overlap_sum_ns_by_lane": dict(totals),
                    "overlapping_intervals": details, "external_io_utc_overlaps": external_overlaps,
                    "overlap_is_not_causal_attribution": True}
        result = {"fine_worst": overlap(trace["worst_window"]),
                  "fine_over_limit": [overlap(row) for row in trace["over_limit_windows"]],
                  "auxiliary": aux,
                  "auxiliary_over_limit": [overlap(row) for row in aux["over_limit_windows"]],
                  "work_interval_count": len(work), "work_detail_overflow": self.work_overflow,
                  "parent_launch_monotonic_ns": launched_ns, "final_broad_sample_end_ns": final_broad_ns,
                  "full_run_coverage": all_coverage,
                  "profile_sampling": profile, "owned_temp_ipc_passed": ipc["passed"],
                  "external_fixture_io": external_rows,
                  "overlap_is_not_causal_attribution": True}
        sampling["auxiliary_sampling"] = aux
        sampling["work_overlap_evidence"] = result
        sampling["passed"] = (sampling["passed"] and aux["passed"] and not self.aux_errors)
        return sampling

    def close_active(self):
        if self.active is None:
            return [], ["missing-managed-observer"]
        watcher, self.active = self.active, None
        rows, errors = watcher.close()
        # Both independent metadata samplers stay active during this
        # bounded drain. Their final observations are collected afterwards.
        return rows, sorted(set(errors))

    def verify_engine(self):
        identity, digest, links = system_pe_digest(self.engine)
        require(identity == self.engine_identity and digest == self.engine_digest
                and digest == os.environ["R4_RELEASE_WINPS_SHA256"],
                "Trusted system WinPS changed")
        emit("R4_RELEASE_WINPS_REHASH", {"passed": True, "sha256": digest,
             "link_count": links, "identity_unchanged": True})
        return True

    def assess_cleaner(self, rows, errors, before, after, maximum, host_changed, changes,
                       markers, records, sampling, snapshot_issues):
        errors = list(errors)
        begin, stage_end = (dict(markers).get(key) for key in ("cleaner-begin", "cleaner-end"))
        end = records.get("exit_ms")
        if not (type(begin) is int and type(end) is int and type(stage_end) is int
                and begin < end <= stage_end):
            errors.append("missing-or-invalid-real-child-exit")
            begin, end = 0, 0
        if records.get("environment") != "PASS":
            errors.append("cleaner-startup-environment-not-proved")
        for key in ("input_sha256", "plan_sha256"):
            if not re.fullmatch(r"[0-9a-f]{64}", records.get(key, "")):
                errors.append("missing-cleaner-" + key)
        # A post-preview idle wait cannot supply file or directory credit.
        for row in changes:
            windows = row["windows_utc_ms"]
            pairs = row.get("mtime_pairs_ns", [])
            if not windows or len(pairs) != len(windows):
                errors.append("cleaner-periodic-detail-incomplete")
                continue
            for window, pair in zip(windows, pairs):
                if (len(window) != 2 or len(pair) != 2 or window[1] < begin or window[0] > end):
                    errors.append("cleaner-periodic-outside-real-child")
                if row["after"] == "directory" and (type(pair[1]) is not int
                        or not begin * 1000000 <= pair[1] < (end + 1) * 1000000):
                    errors.append("cleaner-directory-mtime-outside-real-child")
        if snapshot_issues:
            errors.append("exact-snapshot-issue")
        result = assessment(rows, errors, before, after, maximum, host_changed, changes,
                            begin, end, sampling, phase_activity=True)
        # Keep exact root read receipts and all scope/endpoint checks. The
        # phase-wide contract makes no microsecond transition-time claim.
        bind_directory_proof(result, rows, before, after, changes, begin, end,
                             require_exact_reads=True, phase_activity=True)
        result.update({"input_sha256": records.get("input_sha256"),
                       "plan_sha256": records.get("plan_sha256"),
                       "real_child_exit_ms": end, "raw_notifications": rows,
                       "raw_periodic_changes": changes, "owned_snapshot_issues": snapshot_issues,
                       "auxiliary_runtime_changes": {k: list(v.values()) for k, v in self.aux_changes.items()},
                       "auxiliary_snapshot_issues": self.aux_issues})
        return result

    def compare(self, actual, control, same_environment):
        a = actual["child_startup"]["cleaner"]["temp_proof"]
        c = control["child_startup"]["cleaner"]["temp_proof"]
        preview = control.get("cleaner_readonly_proof", {})
        same_inputs = bool(preview.get("passed") and preview.get("input_unchanged") and
            preview.get("input_fingerprint") == a["input_sha256"] == c["input_sha256"]
            and a["plan_sha256"] == c["plan_sha256"])
        result = compare_cases(a, c, same_environment, same_inputs, self.verify_engine(),
                               strict_directory=True, phase_activity=True)
        if not a["observed_file_pairs"] or not c["observed_file_pairs"]:
            result["errors"].append("transient-pair-not-demonstrated")
        result["passed"] = result["passed"] and not result["errors"]
        result["phase_trace_complete"] = bool(a["passed"] and c["passed"])
        result["same_plan"] = bool(a["plan_sha256"] and a["plan_sha256"] == c["plan_sha256"])
        self.comparison = result
        emit("R4_RELEASE_CLEANER_TEMP_COMPARISON", result)
        return result

    def finish(self, failures):
        launch_now, issues = detailed_snapshot(self.launch)
        passed = (not failures and self.setup_ok and self.comparison is not None
                  and self.comparison["passed"] and launch_now == self.launch_initial and not issues
                  and self.verify_engine())
        emit("R4_RELEASE_TEMP_GATE" if self.scope == "EXACT_CUSTOMER_ZIP" else "R4_TARGETED_TEMP_GATE",
             {"passed": passed, "source": self.source, "scope": self.scope, "zip_sha256": self.zip_sha, "setup_pass": self.setup_ok,
             "comparison_pass": bool(self.comparison and self.comparison["passed"]),
             "same_engine": bool(self.comparison and self.comparison["same_engine"]),
             "same_environment": bool(self.comparison and self.comparison["same_environment"]),
             "same_inputs": bool(self.comparison and self.comparison["same_inputs"]),
             "same_plan": bool(self.comparison and self.comparison["same_plan"]),
             "launch_issues": issues, "host_change_exemption": False})
        return passed

    def cleanup(self):
        if self.active is not None:
            self.close_active()
        if getattr(self, "aux_thread", None) is not None:
            self.stop_aux_sampling()
        if self.helper is not None:
            ISO.cleanup_smoke_host(*self.helper)


def targeted_main():
    source = os.environ.get("GITHUB_SHA", "")
    require(targeted_scope(source) and re.fullmatch(r"[0-9a-f]{40}", source),
            "Only the isolated targeted source workflow may use this entry")
    require(Path.cwd() == ROOT and Path(sys.executable).absolute() == ROOT / "tool/python/python.exe",
            "Run the exact package Python from the owned source checkout")
    spec = importlib.util.spec_from_file_location("check_browser_isolation",
                                                  ROOT / "tests/check_browser_isolation.py")
    iso = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(iso)
    launch = None
    receipts = []
    try:
        env, launch = prepare_targeted_launch(iso, source)
        with subprocess.Popen([sys.executable, "-I", "-B", str(ROOT / "tests/check_browser_isolation.py"),
                               "--owned-extraction"], cwd=ROOT, env=env,
                              stdout=subprocess.PIPE, shell=False) as child:
            for line in child.stdout:
                sys.stdout.buffer.write(line)
                sys.stdout.buffer.flush()
                if line.startswith(b"R4_TARGETED_TEMP_GATE="):
                    receipts.append(json.loads(line.split(b"=", 1)[1]))
            require(child.wait() == 0, "Real targeted browser/cleaner entry failed")
        require(len(receipts) == 1, "Missing or repeated targeted receipt")
        receipt = receipts[0]
        require(receipt.get("scope") == "TARGETED_SOURCE_NO_ZIP" and receipt.get("zip_sha256") is None
                and receipt.get("source") == source and receipt.get("host_change_exemption") is False
                and all(receipt.get(key) is True for key in ("passed", "setup_pass", "comparison_pass",
                    "same_engine", "same_environment", "same_inputs", "same_plan")),
                "Targeted source receipt failed or differs")
        emit("R4_TARGETED_FORMAL_ENTRY_RESULT", {"passed": True, "source": source,
             "same_formal_browser_entry": True, "zip_built": False, "publish": False,
             "receipt": receipt})
    finally:
        if launch is not None:
            iso.cleanup_smoke_host(*launch)


if __name__ == "__main__":
    if sys.argv[1:] == ["--owned-temp-sampler"]:
        temp_worker_main()
    elif sys.argv[1:] == ["--targeted-source"]:
        targeted_main()
    else:
        raise SystemExit("Only the dedicated targeted source/owned TEMP sampler entries are supported.")
