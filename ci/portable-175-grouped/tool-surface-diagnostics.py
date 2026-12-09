"""Harmless real invocation of documented Windows package surfaces; no device/host fallback."""
from pathlib import Path
import json
import os
import stat
import subprocess
import uuid
import zipfile

root=Path(__file__).absolute().parents[1]
test=root/"tmp"/("cli-surface-"+uuid.uuid4().hex)
windows=Path(os.environ.get("SystemRoot","."))
cmd=windows/"System32/cmd.exe"


def ordinary(p):
    for q in (*reversed(p.parents),p):
        s=q.lstat()
        if s.st_mode & 0o170000 == stat.S_IFLNK or getattr(s,"st_file_attributes",0) & 0x400:
            raise ValueError("linked QA input")
    return p


from pathlib import PurePosixPath
_diag_file=Path(__file__).with_name("sanitize-receipts.py")
_diag_ns=__import__("runpy").run_path(str(_diag_file))
TOOL_IDS=_diag_ns["TOOL_IDS"]


all_failures=[]
def emit(relative, phase, exit_code=None, matched=False):
    if phase!="PASS":
        all_failures.append((relative,phase))
    if relative not in TOOL_IDS:
        raise ValueError("unlisted diagnostic receipt id")
    print("PORTABLE_CLI_PROBE="+json.dumps({"tool":relative,"stage":phase,
          "exit":exit_code,"expected_marker":matched},sort_keys=True,separators=(",",":")),flush=True)


def launch(relative,args=(),stdin=None,expect=None,allowed=(0,)):
    if relative not in TOOL_IDS:
        raise ValueError("unlisted diagnostic invocation")
    try:
        p=ordinary(root.joinpath(*PurePosixPath(relative).parts))
    except (ValueError,OSError):
        emit(relative,"BUNDLED_PATH_REJECTED")
        return False
    if p.suffix.lower()==".cmd":
        if any(not all(c.isalnum() or c in ("-",".","_","/","=") for c in arg) for arg in args):
            emit(relative,"FIXTURE_ARGUMENT_REJECTED")
            return False
        command=f'"{cmd}" /d /s /c ""{p}" {" ".join(args)}"'
        executable=ordinary(cmd)
    else:
        command=[str(p),*args]
        executable=p
    try:
        result=subprocess.run(command,executable=executable,cwd=test,env=env,input=stdin,
                              stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=45,check=False)
    except subprocess.TimeoutExpired:
        emit(relative,"PROCESS_TIMEOUT")
        return False
    except OSError:
        emit(relative,"NATIVE_SPAWN_ERROR")
        return False
    matched=expect is None or expect in result.stdout
    stage=("NATIVE_NONZERO" if result.returncode not in allowed else
           ("PASS" if matched else "EXPECTED_OUTPUT_NOT_WITNESSED"))
    emit(relative,stage,result.returncode,matched)
    report[relative]={"exit":result.returncode,"known_invocation":stage=="PASS"}
    return stage=="PASS"


if os.name!="nt" or os.environ.get("RUNNER_ENVIRONMENT")!="github-hosted":
    raise SystemExit("Requires isolated hosted Windows; no personal workstation")
test.mkdir()
env={k:os.environ[k] for k in ("SystemRoot","WINDIR","SystemDrive","ComSpec",
      "PATHEXT","OS","PROCESSOR_ARCHITECTURE") if k in os.environ}
env["PATH"]=";".join(str(p) for p in (root/"tool/bin",root/"tool/python",root/"tool/node",windows/"System32"))
env["CODEX_INSTALL_DIR"]=str(root)
env["PSModuleAnalysisCachePath"]="NUL"
for k in ("HOME","USERPROFILE","APPDATA","LOCALAPPDATA","PROGRAMDATA","ALLUSERSPROFILE","TEMP","TMP","TMPDIR"):
    env[k]=str(test)
report={}
(test/"probe_needle.txt").write_text("portable-surface-known-fixture",encoding="utf-8")
launch("tool/bin/jq.exe",["-c","."],b'{"portable":true}',b'"portable":true')
launch("tool/bin/fd.exe",["-t","f","probe_needle.txt","."],expect=b"probe_needle.txt")
for exe in ("tool/bin/rg.exe","codex-path/rg.exe"):
    launch(exe,["--no-config","portable-surface-known-fixture","probe_needle.txt"],expect=b"portable-surface-known-fixture")
if launch("tool/bin/7z.exe",["a","-tzip","fixture.zip","probe_needle.txt"]):
    try:
        with zipfile.ZipFile(test/"fixture.zip") as fixture:
            same=fixture.read("probe_needle.txt")==b"portable-surface-known-fixture"
    except (OSError,KeyError,zipfile.BadZipFile):
        same=False
    if same:
        launch("tool/bin/7z.exe",["t","fixture.zip"])
    else:
        emit("tool/bin/7z.exe","OWNED_OUTPUT_CHECK_FAILED")
else:
    emit("tool/bin/7z.exe","SKIPPED_PREREQUISITE")
for name,opt in (("pip","--version"),("pip3","--version"),("pip3.14","--version"),
                 ("f2py","-v"),("normalizer","--help"),("markdown-it","--help"),
                 ("idna","--help"),("pygmentize","-V"),("numpy-config","--help")):
    launch("tool/bin/"+name+".cmd",[opt])
with zipfile.ZipFile(test/"fixture.xlsm","x") as z:
    z.writestr("xl/vbaProject.bin",b"synthetic-no-macro-code")
if launch("tool/bin/vba_extract.cmd",["fixture.xlsm"]):
    output=test/"vbaProject.bin"
    if not output.is_file() or output.read_bytes()!=b"synthetic-no-macro-code":
        emit("tool/bin/vba_extract.cmd","OWNED_OUTPUT_CHECK_FAILED")
if launch("tool/python/pythonw.exe",["-I","-B","-c",
    "from pathlib import Path; Path('pythonw-proof.txt').write_bytes(b'owned')"]):
    output=test/"pythonw-proof.txt"
    if not output.is_file() or output.read_bytes()!=b"owned":
        emit("tool/python/pythonw.exe","OWNED_OUTPUT_CHECK_FAILED")
for name in ("node","npm","npx","corepack"):
    launch("tool/node/"+name+(".exe" if name=="node" else ".cmd"),["--version"])
# No actual device/authentication: native SDK CLI path smoke is limited to
# commands with no device or image identifiers; do not use package adb.exe.
launch("tool/android/platform-tools/fastboot.exe",["--version"],expect=b"fastboot")
launch("tool/android/platform-tools/sqlite3.exe",[":memory:","SELECT 42;"],expect=b"42")
launch("tool/android/platform-tools/mke2fs.exe",["-V"],expect=b"mke2fs")
for name in ("make_f2fs","make_f2fs_casefold"):
    launch("tool/android/platform-tools/"+name+".exe",["-V"],expect=b"F2FS",allowed=(0,1))
for name in ("etc1tool","hprof-conv"):
    launch("tool/android/platform-tools/"+name+".exe",[],allowed=(0,1,2))
print("ACTUAL_BUNDLED_CLI_INVOCATIONS="+json.dumps(report,sort_keys=True))
print("NATIVE_ADB_NOT_RUN_GUARDED; device/testing, vendor templates and browser helpers separately scoped")

if all_failures:
    raise SystemExit(7)
