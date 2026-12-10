"""Closed stdout/failure contract for a future, sealed calibration only."""
from __future__ import annotations
import ast
from hashlib import sha256
import json
import re
from subprocess import TimeoutExpired
from native_boundary import CODES

MAX_STDOUT = 12000
V1_SEAL = "8bc57ec0a45614e6ce32e7c0ac3f0a077a2f4b45dfeeab765778eeb13c572c74"
PHASES = (
    "source", "system_tool", "producer", "fixture", "native_header",
    "reader_scope", "wevtapi_read", "xml_witness", "scratch_cleanup", "complete",
)
COUNTS = {
    "producer": {"buffers_written"},
    "fixture": {"job_roles"}, "reader_scope": {"job_roles"},
    "native_header": {"buffers", "records"},
    "xml_witness": {"rows", "exact_witnesses"},
}
BOOLS = {
    "fixture": {"job_drained", "independent_file_id_128", "job_empty_members"},
    "reader_scope": {"job_empty_members"},
    "native_header": {"zero_loss"}, "xml_witness": {"zero_loss"},
    "complete": {"synthetic_only"},
}
# IDs, not arbitrary Win32 returns. The child has no stdout/stderr handoff.
ACTOR_EXIT = {
    "native_windows_x64_required": 40, "wrong_fixture_cwd": 41,
    "unexpected_fixture_scope": 42, "synthetic_handle_open": 43,
    "synthetic_handle_close": 44, "file_identity_unavailable": 45,
    "file_name_not_exact": 46, "native_file_name_unproved": 47,
    "write_fixture_bytes": 48, "read_fixture_bytes": 49,
    "held_handle_rename_failed": 50, "unexpected_existing_destination": 51,
    "identity_changed_in_held_handle": 52, "wrong_reopened_name": 53,
    "wrong_reopened_identity": 54, "source_not_renamed": 55,
    "outside_must_be_distinct_same_volume": 56, "known_image_unavailable": 57,
    "registry_cleanup": 58, "CONTROL_REGISTRY_OPEN": 59,
    "CONTROL_REGISTRY_COLLISION": 60, "CONTROL_REGISTRY_WRITE": 61,
    "CONTROL_REGISTRY_CLEANUP": 62, "GATE_DEADLINE_OR_IDENTITY": 63,
    "PATH_IDENTITY_UNPROVED": 64, "TOKEN_QUERY": 65, "TOKEN_SIZE": 66,
    "TOKEN_SID_QUERY": 67, "TOKEN_SID_VALUE": 68, "CONTROL_REGISTRY_QUERY": 69,
    "CONTROL_REGISTRY_QUERY_CLOSE": 70, "CONTROL_NAME": 71,
    "unsafe_rename_destination": 72, "rename_record_cap": 73,
    "CONTROL_CWD_REQUIRED": 74, "DUPLICATE_WINDOWS_ENV": 75, "UNSAFE_ENV": 76,
    "EXACT_OWNED_JOB_REQUIRED": 77, "NOT_ORDINARY_ABSOLUTE_DOS_PATH": 78,
    "NATIVE_SYSTEM_DIRECTORY": 79, "SYSTEMROOT_ALIAS_MISMATCH": 80,
    "FIXTURE_NONCE": 81, "FILE_IDENTITY_OS_REFUSAL": 82, "ACTOR_UNKNOWN": 83,
}
EXTRA = {
    "WEVT_WORKER_TIMEOUT", "WEVT_WORKER_NO_FRAME",
    "OP_OS_REFUSAL", "OP_TIMEOUT", "OP_UNEXPECTED_TYPE", "OP_UNKNOWN",
    "CHILD_SYSTEM_TOOL_PIN", "CHILD_EXPORT_REFUSED", "CHILD_EXPORT_TIMEOUT",
    "IDENTITY_CLEANUP_FAILED", "XML_SCHEMA_UNSUPPORTED", "SOURCE_TRANSPORT",
    "PRECHECK_EVENT", "PREFLIGHT_STDOUT", "CHILD_EXPORT_OUTPUT",
}
NS_CLASSES = {
    "source": ("source", "bootstrap"), "system_tool": ("system_tool",),
    "producer": ("producer", "job", "fixture", "registry"), "fixture": ("fixture", "job", "registry"),
    "native_header": ("native_header",),
    "reader_scope": ("wevtapi_read", "job", "system_tool"),
    "wevtapi_read": ("wevtapi_read", "job", "system_tool"),
    "xml_witness": ("xml_witness",), "scratch_cleanup": ("scratch_cleanup",),
}
INVENTORY = {
    "fixture_scope.py": {"fixture", "job", "producer", "scratch_cleanup", "source"},
    "etw_native.py": {"producer", "native_header"},
    "registry_witness.py": {"registry", "producer", "scratch_cleanup"},
    "held-fixture-rename.py": {"fixture"},
    "pinned_job.py": {"job"},
    "tracerpt_xml.py": {"xml_witness", "native_header"},
    "tracerpt_pilot.py": {"source", "fixture", "system_tool", "producer", "wevtapi_read", "xml_witness", "scratch_cleanup"},
}
CODE_RX = re.compile(r"[a-zA-Z_][a-zA-Z0-9_]{0,89}\Z")
RECOGNIZED_FNS = {"stop", "TraceError", "ValueError", "Refusal", "need", "unique"}


def string_codes_from_sources(paths):
    """For an authenticated upstream set only, not dynamic untrusted files.

    Extract direct literal refusal sites. Remaining externally raised exceptions
    get one fixed class code. This function never emits input source or messages.
    """
    answer = {name: set() for names in NS_CLASSES.values() for name in names}
    seal = (paths / "SOURCE-SHA256.json").read_bytes()
    if sha256(seal).hexdigest() != V1_SEAL:
        raise ValueError("SOURCE_TRANSPORT")
    identities = json.loads(seal)
    for name, groups in INVENTORY.items():
        p = paths / name
        if p.name != name or p.stat().st_size > 65_536:
            raise ValueError("SOURCE_TRANSPORT")
        raw = p.read_bytes()
        if sha256(raw).hexdigest() != identities.get(name):
            raise ValueError("SOURCE_TRANSPORT")
        tree = ast.parse(raw)
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call) or not node.args:
                continue
            f = node.func
            fname = f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else None
            i = 1 if fname in {"need", "unique"} else 0
            if fname not in RECOGNIZED_FNS or len(node.args) <= i:
                continue
            v = node.args[i]
            if isinstance(v, ast.Constant) and isinstance(v.value, str) and CODE_RX.fullmatch(v.value):
                for g in groups:
                    answer[g].add(v.value)
    # Abort values set in the verified ReadFile/ETW consumer before they
    # can appear as a dynamically initialized exception.
    answer["native_header"].update({"CONSUMER_BUDGET","UNEXPECTED_CONSUMER_ERROR","CONSUMER_BUFFER_ORDER"})
    answer["system_tool"].update(CODES)
    answer["fixture"].update(ACTOR_EXIT)
    return {stage: frozenset(EXTRA.union(*(answer[g] for g in groups)))
            for stage, groups in NS_CLASSES.items()}


def actor_exit(err):
    possible = err.args[0] if err.args and type(err.args[0]) is str else None
    if possible in ACTOR_EXIT:
        return ACTOR_EXIT[possible]
    return ACTOR_EXIT["FILE_IDENTITY_OS_REFUSAL" if isinstance(err, OSError) else "ACTOR_UNKNOWN"]


def actor_reason(code):
    return {v: k for k, v in ACTOR_EXIT.items()}.get(code, "ACTOR_UNKNOWN")


def reason(stage, err, allow):
    if err.args and type(err.args[0]) is str and err.args[0] in allow[stage]:
        return err.args[0]
    if isinstance(err, (TimeoutError, TimeoutExpired)):
        return "OP_TIMEOUT"
    if isinstance(err, OSError):
        return "OP_OS_REFUSAL"
    if isinstance(err, (TypeError, AttributeError, KeyError)):
        return "OP_UNEXPECTED_TYPE"
    return "OP_UNKNOWN"


def _unique(items):
    d = {}
    for k, v in items:
        if k in d:
            raise ValueError("PREFLIGHT_STDOUT")
        d[k] = v
    return d


def _require(ok):
    if not ok:
        raise ValueError("PREFLIGHT_STDOUT")


def consume_report(raw, returncode, allow, *, sandbox_opened):
    """No raw content returned until every phase, field and value is checked.

    The outer bootstrap supplies scratch creation state from its own single
    bounded tracker, never inferred from stdout or eligible for a native PASS.
    """
    _require(type(raw) is bytes and len(raw)<=MAX_STDOUT and 1<=len(raw.splitlines())<=len(PHASES) and type(returncode) is int)
    _require(raw.endswith(b"\n") and type(sandbox_opened) is bool)
    rows = []
    refuse_seen = False
    next_idx = 0
    for line in raw.splitlines():
        _require(0 < len(line) <= 320 and line.startswith(b"PORTABLE_INBOX_TRACE=") and line.isascii())
        try:
            v = json.loads(line.split(b"=",1)[1], object_pairs_hook=_unique)
        except (ValueError, UnicodeError):
            raise ValueError("PREFLIGHT_STDOUT") from None
        _require(type(v) is dict)
        stage = v.get("stage")
        _require(type(stage) is str and stage in PHASES and v.get("product")=="NOT_RUN")
        _require(type(v.get("accepted")) is bool)
        _require(stage not in {q["stage"] for q in rows})
        if refuse_seen:
            _require(sandbox_opened and stage=="scratch_cleanup")
        else:
            _require(next_idx<len(PHASES) and stage==PHASES[next_idx])
            next_idx+=1
        fields = set(v)-{"stage","product","accepted"}
        if not v["accepted"]:
            _require(stage!="complete" and fields=={"reason"} and type(v["reason"]) is str and v["reason"] in allow[stage])
            refuse_seen = True
        else:
            counts, bools = COUNTS.get(stage,set()), BOOLS.get(stage,set())
            _require(fields == counts|bools)
            _require(all(type(v[k]) is int and 1<=v[k]<=180000 for k in counts))
            _require(all(v[k] is True for k in bools))
            if stage in {"fixture","reader_scope"}:
                _require(v["job_roles"] == (2 if stage=="fixture" else 1))
        rows.append(v)
    if returncode==0:
        _require(sandbox_opened and not refuse_seen and [v["stage"] for v in rows]==list(PHASES))
        ix={v["stage"]:v for v in rows}
        _require(ix["producer"]["buffers_written"]==ix["native_header"]["buffers"])
        _require(ix["native_header"]["records"]==ix["xml_witness"]["rows"])
        _require(ix["xml_witness"]["exact_witnesses"]==5)
    else:
        _require(refuse_seen and not any(v["stage"]=="complete" for v in rows))
        if sandbox_opened:
            _require(rows[-1]["stage"]=="scratch_cleanup")
    return rows
