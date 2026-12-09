"""Optional future Windows QA, not wired. No real identity or external service."""
from pathlib import Path
import os
import shutil
import stat
import subprocess
import sys
import tempfile

MARKER = b"PORTABLE_NATIVE_PYINSTALLER_FIXTURE"
OS_VARS = ("SystemRoot", "WINDIR", "SystemDrive", "ComSpec", "PATHEXT", "OS", "PROCESSOR_ARCHITECTURE")


def normal(path, root=None):
    if root is not None and not path.is_relative_to(root):
        raise ValueError("unexpected_path")
    for p in (*reversed(path.parents), path):
        i = p.lstat()
        if (stat.S_ISLNK(i.st_mode) or getattr(i, "st_file_attributes", 0) & 0x400
                or (not stat.S_ISDIR(i.st_mode) and (p != path or not stat.S_ISREG(i.st_mode) or i.st_nlink != 1))):
            raise ValueError("linked_path")
    return path


def need(ok, name):
    if not ok:
        raise ValueError(name)


def is_windows_x64(path):
    with path.open("rb") as exe:
        dos = exe.read(64)
        if len(dos) != 64 or dos[:2] != b"MZ":
            return False
        pe = int.from_bytes(dos[60:64],"little")
        if not 64 <= pe <= 1048576:
            return False
        exe.seek(pe)
        return exe.read(6) == b"PE\0\0\x64\x86"


def main():
    if (os.name != "nt" or os.environ.get("GITHUB_ACTIONS") != "true"
            or os.environ.get("RUNNER_ENVIRONMENT") != "github-hosted"):
        print("PYINSTALLER_NOT_RUN_NON_DISPOSABLE_WINDOWS")
        return 2
    run_id = os.environ.get("GITHUB_RUN_ID","")
    need(len(sys.argv) == 2 and 1 <= len(run_id) <= 20 and run_id.isascii() and run_id.isdecimal(), "job_scope")
    stage = Path(os.environ["RUNNER_TEMP"]).resolve(strict=True)/("portable-175-qa-"+run_id)
    package = normal(Path(sys.argv[1]).absolute(), stage)
    need(package == stage/"Fresh \u4fbf\u643a Portable"/"Codex", "exact_package")
    python = normal(package/"tool/python/python.exe", package)
    need(Path(sys.executable).resolve(strict=True) == python.resolve(strict=True), "not_bundled_python")
    temp = normal(package/"tmp", package)
    scope = Path(tempfile.mkdtemp(prefix="qa-pyinstaller-", dir=temp))
    env = {k: os.environ[k] for k in OS_VARS if k in os.environ}
    sys32 = Path(env["SystemRoot"])/"System32"
    env["PATH"] = os.pathsep.join(map(str, (python.parent, package/"tool/bin", sys32)))
    for k in ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "PROGRAMDATA", "ALLUSERSPROFILE", "TEMP", "TMP", "TMPDIR"):
        env[k] = str(scope)
    env["PYINSTALLER_CONFIG_DIR"] = str(scope/"pi-cache")
    env["PSModuleAnalysisCachePath"] = "NUL"
    file = scope/"build-proof.py"
    file.write_text("from pathlib import Path\nimport sys\n"
                    "assert getattr(sys, 'frozen', False) and len(sys.argv) == 2\n"
                    "marker = b'PORTABLE_NATIVE_PYINSTALLER_FIXTURE'\n"
                    "with Path(sys.argv[1]).open('xb') as f:\n    f.write(marker)\n"
                    "print(marker.decode('ascii'))\n", encoding="ascii")
    run = subprocess.run([python,"-I","-B","-m","PyInstaller","--onedir","--name","PortableProof",
                          "--log-level","ERROR","--distpath",scope/"dist","--workpath",scope/"build",
                          "--specpath",scope/"spec",file],cwd=scope,env=env,
                         stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=180)
    need(run.returncode == 0, "bundled_module_build_failed")
    target = normal(scope/"dist/PortableProof/PortableProof.exe", package)
    need(is_windows_x64(target), "not_windows_x64_executable")
    relocate = scope/"relocated portable output"
    # The output is built in this scope from the fixture and contains no user data.
    shutil.move(target.parent, relocate)
    target = normal(relocate/target.name, package)
    witness = scope/"exclusive-result.txt"
    run = subprocess.run([target,witness],cwd=relocate,env=env,stdin=subprocess.DEVNULL,
                         stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=45)
    need(run.returncode == 0 and run.stdout.strip()==MARKER, "frozen_execution_failed")
    need(normal(witness,package).read_bytes() == MARKER, "frozen_owned_write_failed")
    print("WINDOWS_PYINSTALLER_PACKAGED_MODULE_ONEDIR_RELOCATED_EXECUTION=PASS")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except ValueError as exc:
        # Only fixed classifier codes emitted by need()/normal().
        label = str(exc)
        print("PYINSTALLER_PROBE_FAILED="+(label if label.isascii() and label.replace("_","").isalpha() else "invalid_input"))
        sys.exit(7)
    except Exception as exc:
        print("PYINSTALLER_PROBE_FAILED="+type(exc).__name__)
        sys.exit(7)
