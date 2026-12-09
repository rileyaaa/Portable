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
windows=Path(os.environ["SystemRoot"])
cmd=windows/"System32/cmd.exe"


def ordinary(p):
    for q in (*reversed(p.parents),p):
        s=q.lstat()
        if s.st_mode & 0o170000 == stat.S_IFLNK or getattr(s,"st_file_attributes",0) & 0x400:
            raise ValueError("linked QA input")
    return p


def launch(relative,args=(),stdin=None,expect=None,allowed=(0,)):
    p=ordinary(root / relative)
    if p.suffix.lower()==".cmd":
        # All arguments in this suite are deliberate short package-fixture strings.
        if any(not all(c.isalnum() or c in ("-",".","_","/","=") for c in arg) for arg in args):
            raise ValueError("Nonliteral launcher argument")
        command=f'"{cmd}" /d /s /c ""{p}" {" ".join(args)}"'
        executable=ordinary(cmd)
    else:
        command=[str(p),*args]
        executable=p
    result=subprocess.run(command,executable=executable,cwd=test,env=env,input=stdin,
                          stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=45,check=False)
    report[relative]={"exit":result.returncode,
                      "known_invocation":result.returncode in allowed and (expect is None or expect in result.stdout)}
    if not report[relative]["known_invocation"]:
        raise ValueError("Harmless native probe failed: "+relative)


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
launch("tool/bin/7z.exe",["a","-tzip","fixture.zip","probe_needle.txt"])
with zipfile.ZipFile(test/"fixture.zip") as fixture:
    assert fixture.read("probe_needle.txt")==b"portable-surface-known-fixture"
launch("tool/bin/7z.exe",["t","fixture.zip"])
for name,opt in (("pip","--version"),("pip3","--version"),("pip3.14","--version"),
                 ("f2py","-v"),("normalizer","--help"),("markdown-it","--help"),
                 ("idna","--help"),("pygmentize","-V"),("numpy-config","--help")):
    launch("tool/bin/"+name+".cmd",[opt])
with zipfile.ZipFile(test/"fixture.xlsm","x") as z:
    z.writestr("xl/vbaProject.bin",b"synthetic-no-macro-code")
launch("tool/bin/vba_extract.cmd",["fixture.xlsm"])
assert (test/"vbaProject.bin").read_bytes()==b"synthetic-no-macro-code"
launch("tool/python/pythonw.exe",["-I","-B","-c",
    "from pathlib import Path; Path('pythonw-proof.txt').write_bytes(b'owned')"])
assert (test/"pythonw-proof.txt").read_bytes()==b"owned"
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

