"""Install verified QA files after packaging, never into a shipped ZIP."""
from pathlib import Path
import hashlib
import json
import re
import stat

SOURCE_FILES=(
 "check_codex_tool_discovery.py","check_codex_browser_mcp.py","check_browser_mcp_stdio.py",
 "r3_native_argv.py","check_ssh_protocol.py","check_candidate_windows_trace.py",
 "test_cleanup_partial_failure.ps1","test_isolation_link_boundaries.ps1",
 "test_portable_npm.js","check_r3_course.py","test_npm_entrypoints.ps1",
 "check_release_httpx_cli.py","ocr_synthetic_glyphs.json",
)
LEGACY_FILES=("resume-probe.py","freeze_smoke.py","offline_converter_smoke.cjs")
HARNESS_FILES=("normal-version-probe.py","tool-surface-diagnostics.py","sanitize-receipts.py",
               "run-native-group.ps1","qa-write-witness.py")
ROLES={**{name:"source" for name in SOURCE_FILES},
       **{name:"legacy" for name in LEGACY_FILES},
       **{name:"harness" for name in HARNESS_FILES}}
REPORTING_ONLY_FILES=("capture-runner.py","harness_protocol.py","trace-scope.py","fixture_install.py")
LIMIT=196608

def ordinary(path,directory=False):
    for q in (*reversed(path.parents),path):
        s=q.lstat()
        if (stat.S_ISLNK(s.st_mode) or getattr(s,"st_file_attributes",0)&0x400):
            raise ValueError("linked_input")
        if q != path or directory:
            if not stat.S_ISDIR(s.st_mode):
                raise ValueError("not_ordinary_directory")
        elif not stat.S_ISREG(s.st_mode) or s.st_nlink!=1 or s.st_size>LIMIT:
            raise ValueError("not_bounded_ordinary_file")
    return path

def digest(path):
    with ordinary(path).open("rb") as f:
        return hashlib.file_digest(f,"sha256").hexdigest()

def seal_local(roots):
    """Pure scope/digest record for reviewed source and two local QA kits."""
    return {"fixture_files":{name:{"role":role,"sha256":digest(roots[role]/name)}
                              for name,role in sorted(ROLES.items())},
            "reporting_files":{p:digest(roots["harness"]/p) for p in REPORTING_ONLY_FILES}}

def validate_fixture_set(roots, manifest):
    s=manifest["fixture_files"]
    h=manifest["reporting_files"]
    if set(s)!=set(ROLES) or set(h)!=set(REPORTING_ONLY_FILES):
        raise ValueError("unapproved_fixture_inventory")
    verified={}
    for name,role in ROLES.items():
        item=s[name]
        if item["role"]!=role or not re.fullmatch(r"[a-f0-9]{64}",item["sha256"]):
            raise ValueError("unapproved_fixture_identity")
        file=ordinary(roots[role]/name)
        data=file.read_bytes()
        if len(data)>LIMIT or hashlib.sha256(data).hexdigest()!=item["sha256"]:
            raise ValueError("fixture_digest_mismatch:"+name)
        verified[name]=data
    for name,sha in h.items():
        if not re.fullmatch(r"[a-f0-9]{64}",sha) or digest(roots["harness"]/name)!=sha:
            raise ValueError("reporting_digest_mismatch:"+name)
    return verified

def attach_to_extracted_package(package, roots, manifest):
    ordinary(package,directory=True)
    # Validate all inputs before touching the post-extraction fixture root.
    files=validate_fixture_set(roots,manifest)
    out=package/"tests"
    out.mkdir(exist_ok=False)
    ordinary(out,directory=True)
    for name,data in files.items():
        with (out/name).open("xb") as f:
            f.write(data)
        if digest(out/name)!=manifest["fixture_files"][name]["sha256"]:
            raise ValueError("materialized_fixture_digest_mismatch:"+name)
    return len(files)
