"""Draft only: owned Windows QA fixture for ordinary BAT --version."""
import json
import os
from pathlib import Path
import re
import runpy
import stat
import subprocess
import sys

def receipt(stage, rc=None, matched=False):
    print("PORTABLE_VERSION_PROBE="+json.dumps({
        "tool":"ordinary-codex-bat","stage":stage,"exit":rc,"pinned_version_seen":matched},
        separators=(",",":"), sort_keys=True))
    return 0 if stage=="PASS" else 7

def fixture_host():
    return (os.name=="nt" and os.environ.get("RUNNER_ENVIRONMENT")=="github-hosted"
            and os.environ.get("GITHUB_ACTIONS")=="true")

def npath(path):
    for p in (*reversed(path.parents),path):
        e=p.lstat()
        if stat.S_ISLNK(e.st_mode) or getattr(e,"st_file_attributes",0)&0x400:
            raise ValueError("linked")
        if p==path and not stat.S_ISDIR(e.st_mode) and (not stat.S_ISREG(e.st_mode) or e.st_nlink!=1):
            raise ValueError("nonordinary")
    return path

def main():
    if not fixture_host():
        return receipt("NOT_RUN_NON_DISPOSABLE_WINDOWS")
    if len(sys.argv)!=2:
        return receipt("INVALID_ARGUMENTS")
    run_id=os.environ.get("GITHUB_RUN_ID","")
    if not re.fullmatch(r"[0-9]{1,20}",run_id):
        return receipt("INVALID_RUN_ID")
    want=Path(os.environ["RUNNER_TEMP"]).resolve(strict=True)/("portable-175-qa-"+run_id)/"Fresh \u4fbf\u643a Portable"/"Codex"
    root=Path(sys.argv[1]).absolute()
    if root!=want:return receipt("WRONG_QA_PACKAGE")
    try:
        npath(root);npath(root/"tool/python/python.exe")
        if not Path(sys.executable).samefile(root/"tool/python/python.exe"):
            return receipt("WRONG_PYTHON")
        helper=npath(root/"tests/sanitize-receipts.py")
        cmd=runpy.run_path(str(helper))["verified_system_cmd"](os.environ["SystemRoot"])
        bat=npath(root/"\u542f\u52a8Codex.bat")
        if any(c in str(bat) for c in '"%!\r\n&|<>^'):
            return receipt("WRONG_QA_PACKAGE")
        f=root/"env.local.ps1"
        # This temporary value is invalid for any real auth service; the version
        # is local, with a deliberately nonpublic transport target.
        data=(b'$env:CODEX_AUTH_MODE = "api"\r\n'
              b'$env:CODEX_PROVIDER_MODE = "custom_provider"\r\n'
              b'$env:CODEX_BASE_URL = "http://127.0.0.1:9/v1"\r\n'
              b'$env:OPENAI_API_KEY = "synthetic-noncredential-version-only"\r\n')
        try:
            with f.open("xb") as stream:
                stream.write(data)
            owned=f.lstat()
        except FileExistsError:
            return receipt("FIXTURE_ALREADY_EXISTS")
        try:
            command=f'"{cmd}" /d /s /c ""{bat}" --portable-auth=api --version"'
            env={k:os.environ[k] for k in ("SystemRoot","WINDIR","SystemDrive","ComSpec","PATHEXT","OS","PROCESSOR_ARCHITECTURE") if k in os.environ}
            env["PATH"]=str(cmd.parent)
            p=subprocess.run(command,cwd=root,executable=cmd,env=env,stdin=subprocess.DEVNULL,
                             stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=70,check=False)
            # Only fixed classifications and numbers leave this process.
            matched=bool(re.search(rb"(?m)^[ \t]*codex-cli 0\.175\.0[ \t]*\r?$",p.stdout))
            if p.returncode:
                return receipt("LAUNCHER_NONZERO",p.returncode,matched)
            if not matched:
                return receipt("PINNED_VERSION_NOT_WITNESSED",p.returncode)
            return receipt("PASS",p.returncode,True)
        finally:
            if os.path.samestat(owned,f.lstat()) and f.read_bytes()==data:
                f.unlink()
            else:
                raise ValueError("fixture changed")
    except subprocess.TimeoutExpired:
        return receipt("PROCESS_TIMEOUT")
    except (ValueError,OSError,KeyError):
        return receipt("PREPARE_OR_EXECUTION_ERROR")

if __name__=="__main__":
    raise SystemExit(main())
