"""Native-only Portable pip.cmd batch template and shared offline-wheel checks."""
from __future__ import annotations

import argparse
import base64
import ctypes as C
import hashlib
import json
import os
from pathlib import Path, PureWindowsPath
import secrets
import sys
from zipfile import ZipFile, ZIP_STORED, ZipInfo

HERE=Path(__file__).absolute().parent
BASE_SOURCE=HERE.parent/"portable-294ab9f-stage-qa"
CONTROL_PINS={
    "owned_stage.py":"f98aa1c782ab6626e9a5b3e4868b02048a0e5bc6d2a04c16031a713fdbcd0ab6",
    "live_witness.py":"d9fc795c869b8a3d7a2e670c6a17687897809d1be84a3948b54bf8335d3f0bb9",
}
for name,expected in CONTROL_PINS.items():
    if hashlib.sha256((BASE_SOURCE/name).read_bytes()).hexdigest()!=expected:
        raise ValueError("EXACT_STAGE_SOURCE_PIN")
JOB_PIN="52fa36eca426c219a8ea8d0024930e69709ec6ef825e11074ca4c563791ebc81"
if hashlib.sha256((HERE/"windows_job.py").read_bytes()).hexdigest()!=JOB_PIN:
    raise ValueError("EXACT_WINDOWS_JOB_SOURCE_PIN")
sys.path.insert(0,str(HERE))
sys.path.insert(1,str(BASE_SOURCE))
import owned_stage as S
from live_witness import clock
from windows_job import bounded_capture, Completed

SHA={
    "tool/bin/pip.cmd":"73b6e6e92fe4734a68d3a9fcb898bb95b75b2aad0ef16cd6475bea2b51980117",
    "tool/bin/portable-python-cli.py":"f1f127b571d5f7b34ea02cf69e765baccf2828851202d091b2a195539198825c",
    "tool/python/python.exe":"d718435b892db4ad5b547d12fec61be7baa7faf7a58d857ea58053be24c7a000",
}
WHEEL="portable_qa_marker-0.0.1-py3-none-any.whl"
TOKEN_FILE="portable_qa_marker/__init__.py"
PAYLOAD_FILE="portable_qa_marker/payload.bin"
INFO="portable_qa_marker-0.0.1.dist-info/"
PAYLOAD=b"portable independent wheel fixture only\n" * 225000
PAYLOAD_SHA=hashlib.sha256(PAYLOAD).hexdigest()
LABELS=("ambient_report","owned_report","refuse_target","refuse_report")
OFFLINE=("install","--no-index","--no-deps","--no-compile","--no-input","--disable-pip-version-check","--only-binary=:all:")
NOT_BOUND={"HOST_BROWSER":"NOT_RUN_UNBOUND","F2FS_NORMAL":"NOT_RUN_UNBOUND","F2FS_CASEFOLD":"NOT_RUN_UNBOUND",
           "PDF_APP_LOCAL_CRT":"NOT_RUN_UNBOUND","ADB":"OWNER_LATER_NOT_RUN"}


def need(ok,reason):S.require(ok,reason)


def new_file(p,body):
    with p.open("xb") as f:
        f.write(body)
    return p


def make_wheel(destination,nonce):
    line=("# owned fixture "+nonce+"\n").encode("ascii")
    rows={TOKEN_FILE:line,PAYLOAD_FILE:PAYLOAD,
          INFO+"METADATA":b"Metadata-Version: 2.1\nName: portable-qa-marker\nVersion: 0.0.1\n\n",
          INFO+"WHEEL":b"Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: py3-none-any\n"}
    existing=[]
    for path,value in rows.items():
        b64=base64.urlsafe_b64encode(hashlib.sha256(value).digest()).decode("ascii").rstrip("=")
        existing.append(f"{path},sha256={b64},{len(value)}")
    rows[INFO+"RECORD"]=("\n".join(existing+[INFO+"RECORD,,"])+"\n").encode("ascii")
    with ZipFile(destination,"x",ZIP_STORED) as z:
        for key,body in sorted(rows.items()):
            z.writestr(ZipInfo(key,(1980,1,1,0,0,0)),body)
    return line


def canonical_cmd(engine,entry,args):
    def q(part):
        s=str(part)
        need(0<len(s)<1024 and all(ord(c)>=32 and c not in '%!^&|<>()"' for c in s),"UNSAFE_CMD_ARGUMENT")
        return '"'+s+'"'
    driver=PureWindowsPath(engine)
    script=PureWindowsPath(entry)
    need(driver.is_absolute() and script.is_absolute() and driver.name.lower()=="cmd.exe" and
         script.name.lower()=="pip.cmd" and list(x.lower() for x in script.parts[-3:])==["tool","bin","pip.cmd"],
         "FIXED_SYSTEM_CMD_AND_PACKAGE_ENTRY")
    need(len(args)<=32,"ARG_COUNT_CAP")
    return q(engine)+' /d /s /q /v:off /c "'+" ".join(q(x) for x in (entry,*args))+'"'


def environment(system_root,foreign):
    common={k:str(foreign/k.lower()) for k in
            ("HOME","USERPROFILE","APPDATA","LOCALAPPDATA","TEMP","TMP","TMPDIR","PIP_CACHE_DIR")}
    common.update(PIP_CONFIG_FILE=str(foreign/"inherited-pip.ini"),
                  PIP_TARGET=str(foreign/"not-a-target"),
                  PIP_REPORT=str(foreign/"protected-report.json"),
                  PIP_BUILD_TRACKER=str(foreign/"not-a-tracker"),
                  PIP_DISABLE_PIP_VERSION_CHECK="1",PIP_NO_INDEX="1",PIP_NO_INPUT="1")
    if system_root is not None:
        sys32=system_root/"System32"
        common.update(SystemRoot=str(system_root),WINDIR=str(system_root),SystemDrive=system_root.drive,
                      Path=str(sys32),ComSpec=str(sys32/"cmd.exe"),PATHEXT=".COM;.EXE;.BAT;.CMD")
    return common


def safe_contents(p,cap):
    return S.read_guarded(p,cap)[0]


class Cases:
    def __init__(self,root,parent,verify_scope):
        self.root,self.parent,self.verify_scope=root,parent,verify_scope
        self.nonce=secrets.token_hex(12)
        verify_scope()
        self.cwd=root/("qa-pip-"+self.nonce)
        self.ctrl=parent/("qa-pip-observation-"+self.nonce)
        self.cwd.mkdir();self.ctrl.mkdir()
        self.mark={p:S.folder(p) for p in (root,parent,self.cwd,self.ctrl)}
        need(len({x[0] for x in self.mark.values()})==1,"PIP_SAME_VOLUME_SCOPE")
        self.foreign=self.ctrl/"outside-product"
        self.foreign.mkdir()
        self.mark[self.foreign]=S.folder(self.foreign)
        self.decoys={
            self.foreign/"protected-report.json":b'{"outside":"preserve this exact file"}\n',
            self.foreign/"inherited-pip.ini":b"[global]\nno-index = true\n",
        }
        for p,data in self.decoys.items():new_file(p,data)
        self.owned_ids={p:S.read_guarded(p,1024)[1] for p in self.decoys}
        self.wheel=self.cwd/WHEEL
        self.marker=make_wheel(self.wheel,self.nonce)
        with self.wheel.open("rb") as f:self.wheel_sha=hashlib.file_digest(f,"sha256").hexdigest()
    def boundaries(self):
        self.verify_scope()
        need(all(S.folder(p)==i for p,i in self.mark.items()),"PIP_SCRATCH_IDENTITY_CHANGED")
        need(set(self.foreign.iterdir())==set(self.decoys) and
             all(S.read_guarded(p,1024)==(expected,self.owned_ids[p]) for p,expected in self.decoys.items()),
             "OUTSIDE_DECOY_CHANGED")
    def argv(self,label):
        need(label in LABELS,"UNPERMITTED_PIP_SCENARIO")
        dst="target-"+label
        if label=="refuse_target":
            return (*OFFLINE,"--target",str(self.foreign/"forbidden-target"),WHEEL)
        if label=="refuse_report":
            return (*OFFLINE,"--target",dst,"--report",str(self.foreign/"protected-report.json"),WHEEL)
        if label=="owned_report":
            return (*OFFLINE,"--target",dst,"--report","owned-install-report.json",WHEEL)
        return (*OFFLINE,"--target",dst,WHEEL)
    def validate(self,label,r):
        # Raw child output remains scoped work data, never included in a receipt.
        self.boundaries()
        need(type(r) is Completed and r.job_drained,"PIP_PROCESS_SCOPE_UNPROVED")
        need(len(r.stdout)+len(r.stderr)<=262144,"PIP_CAPTURE_LIMIT")
        target=self.cwd/("target-"+label)
        if label in ("ambient_report","owned_report"):
            need(r.exit==0 and safe_contents(target/TOKEN_FILE,128)==self.marker,"EXPECTED_INSTALLED_MARKER_MISSING")
            with S.A["ordinary"](target/PAYLOAD_FILE).open("rb") as f:
                meta=S.open_id(f)
                need(meta[0][0]==self.mark[self.cwd][0] and meta[1]==len(PAYLOAD) and
                     hashlib.file_digest(f,"sha256").hexdigest()==PAYLOAD_SHA and S.open_id(f)==meta,
                     "INSTALLED_WHEEL_PAYLOAD_MISMATCH")
            if label=="owned_report":
                row=json.loads(safe_contents(self.cwd/"owned-install-report.json",65536))
                install=row.get("install")
                need(type(install) is list and len(install)==1 and
                     install[0]["metadata"]["name"]=="portable-qa-marker" and
                     install[0]["metadata"]["version"]=="0.0.1" and
                     install[0]["download_info"]["archive_info"]["hashes"]["sha256"]==self.wheel_sha,
                     "EXACT_OWNED_INSTALL_REPORT_MISMATCH")
        else:
            need(r.exit==3 and b"unsafe pip path or mode; pip not started" in r.stderr and not os.path.lexists(target),
                 "EXPECTED_PACKAGE_GUARD_NOT_PROVED")
        return {"fixed_command_result":True,"expected_exit":r.exit,"packaged_interpreter_image":r.image_bound,
                "working_job_or_fixture_drained":r.job_drained,"outside_decoys_preserved":True}


def run_cases(inputs,runner,*,native):
    results={}
    reason=None
    for label in LABELS:
        try:
            inputs.boundaries()
            outcome=runner(label,inputs.argv(label))
            results[label]=inputs.validate(label,outcome)
            if not results[label]["packaged_interpreter_image"]:
                reason="PIP_CHILD_IMAGE_NOT_OBSERVED"
                break
        except S.Denied as e:
            reason=str(e);break
        except (OSError,ValueError,TypeError,KeyError):
            reason="PIP_SCENARIO_IO_OR_REPORT_REFUSED";break
    return {"roles":{**NOT_BOUND,"PIP":("NATIVE_SCOPED_FUNCTION_WITNESSED" if native else "LOCAL_FIXTURE_ONLY")
                     if len(results)==len(LABELS) and reason is None else "PIP_INCOMPLETE"},
            "pip_cases":results,"reason":reason,"complete_file_registry_isolation":False,"accepted":False,
            "native_cleanup":"NOT_PROVED","release":False}


def os_windows_root():
    need(os.name=="nt","WINDOWS_NATIVE_ENTRY_UNAVAILABLE")
    k=C.WinDLL("kernel32.dll",winmode=0x800,use_last_error=True)
    f=k.GetWindowsDirectoryW
    f.argtypes=C.c_wchar_p,C.c_uint32;f.restype=C.c_uint32
    data=C.create_unicode_buffer(32768)
    n=f(data,len(data))
    need(0<n<len(data),"OS_DIRECTORY_UNPROVED")
    return S.A["ordinary"](Path(data.value),True)


def check_member_pins(stage):
    for n,sha in SHA.items():
        need(stage._rows[n]["sha256"]==sha,"FIXED_PIP_PATH_ROLE_PIN")
        need(S.verify_leaf(stage.root/n,stage._rows[n],stage.parent_id[0])==stage._snapshot[0][n],
             "PIP_ENTRY_IDENTITY_CHANGED")


def native_pipeline(archive,parent):
    # No native session may be started by this unarmed source on Linux.
    need(S.probe_native_host(parent),"WINDOWS_NATIVE_ENTRY_UNAVAILABLE")
    stock=S.A["ordinary"](Path(os.environ["RUNNER_TOOL_CACHE"])/"Python/3.12.10/x64/python.exe")
    need(sys.version_info[:3]==(3,12,10) and Path(sys.executable).resolve(strict=True)==stock,
         "PINNED_HOST_PYTHON_REQUIRED")
    system=os_windows_root()
    engine=S.A["ordinary"](system/"System32/cmd.exe")
    stage=S.Stage(parent)
    stage.load(archive)
    ticket=stage.issue()
    receipt=stage.consume(ticket,stage.root)
    need(receipt["authority"]=="WINDOWS_EXACT_INPUT_ONLY","ONE_SHOT_NATIVE_INPUT_NOT_PROVED")
    check_member_pins(stage)
    inputs=Cases(stage.root,stage.parent,stage.anchors)
    def run(label,args):
        check_member_pins(stage)
        now=clock(True)
        def inspect(child):
            inputs.boundaries()
            path,created=child.read()
            expected=stage.root/"tool/python/python.exe"
            rec=stage._rows["tool/python/python.exe"];fid=stage._snapshot[0]["tool/python/python.exe"]
            need(path==expected and created>now,"PIP_INTERPRETER_OUTSIDE_OR_STALE")
            need(S.verify_leaf(path,rec,fid[0][0])==fid and child.read()==(path,created),
                 "PIP_INTERPRETER_IMAGE_VERIFY_FAILED")
        return bounded_capture(engine,canonical_cmd(engine,stage.root/"tool/bin/pip.cmd",args),
                               inputs.cwd,environment(system,inputs.foreign),inputs.ctrl,label,inspect)
    result=run_cases(inputs,run,native=True)
    # Outer native owner must delete both verified roots via its separately qualified cleanup worker.
    # Keep only safe conditional results. No Windows cleanup receipt is made here.
    return result,stage,inputs


def main():
    p=argparse.ArgumentParser()
    p.add_argument("--candidate",type=lambda s:Path(s).absolute(),required=True)
    p.add_argument("--owned-parent",type=lambda s:Path(s).absolute(),required=True)
    a=p.parse_args()
    try:
        result,_,_=native_pipeline(a.candidate,a.owned_parent)
    except S.Denied as exc:
        result={"roles":{**NOT_BOUND,"PIP":"NOT_RUN_OR_UNVERIFIED"},"reason":str(exc),"accepted":False,"release":False}
    except (OSError,ValueError,KeyError):
        result={"roles":{**NOT_BOUND,"PIP":"NOT_RUN_OR_UNVERIFIED"},"reason":"NATIVE_ENTRY_PRECONDITION",
                "accepted":False,"release":False}
    print(json.dumps(result,sort_keys=True,separators=(",",":")),flush=True)
    # Functional evidence is not the full gate; the required Windows scratch disposition is not yet qualified.
    return 3 if result["roles"]["PIP"]=="NATIVE_SCOPED_FUNCTION_WITNESSED" else 2


if __name__=="__main__":sys.exit(main())

