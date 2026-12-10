"""One exact native Portable role runner: F2FS first, pinned pip optionally after."""
from __future__ import annotations
import argparse
import hashlib
import json
import os
from pathlib import Path
import sys

HERE=Path(__file__).absolute().parent
ROLE_PIN="0c4674db5f38dfa052d43a1ba4b3ecc7251484cfdb22dce0c303706f84ed0f59"
if hashlib.sha256((HERE/"f2fs_role.py").read_bytes()).hexdigest()!=ROLE_PIN:
    raise ValueError("EXACT_F2FS_ROLE_SOURCE_PIN")
sys.path.insert(0,str(HERE))
import f2fs_role as F
from f2fs_role import S, PIP
from live_witness import clock


def run_roles(f2fs, pip=None):
    """Hand exact role labels only to the native executor; no automatic retries."""
    statuses={**PIP.NOT_BOUND,"PIP":"NOT_RUN_SCOPED_TEMPLATE_AVAILABLE"}
    results={}
    safe=True
    for role in F.ROLES:
        if not safe:
            statuses[role]="NOT_RUN_PREVIOUS_JOB_TEARDOWN_UNPROVED"
            continue
        try:
            row=f2fs(role)
            statuses[role]=row["status"]
            results[role]=row
        except F.RoleFailure as exc:
            safe=exc.safe_to_continue
            statuses[role]="F2FS_ROLE_UNVERIFIED"
            results[role]={"reason":str(exc),"safe_to_continue":safe}
        except S.Denied as exc:
            statuses[role]="F2FS_ROLE_REFUSED"
            results[role]={"reason":str(exc)}
        except (OSError,ValueError,KeyError):
            safe=False
            statuses[role]="F2FS_STAGE_REFUSED"
            results[role]={"reason":"F2FS_STAGE_UNVERIFIED"}
    p=None
    if pip is not None and safe:
        try:
            p=pip()
            statuses["PIP"]=p["roles"]["PIP"]
        except (S.Denied,OSError,ValueError,KeyError):
            statuses["PIP"]="PIP_STAGE_REFUSED"
    elif pip is not None:
        statuses["PIP"]="NOT_RUN_PREVIOUS_JOB_TEARDOWN_UNPROVED"
    return {"roles":statuses,"f2fs_cases":results,"pip_result":p,
            "whole_machine_isolation":False,"windows_cleanup":"NOT_PROVED","accepted":False,"release":False}


def pip_on_stage(stage,system):
    # Reuse the existing sealed pip implementation without re-arming or creating another product stage.
    PIP.check_member_pins(stage)
    engine=S.A["ordinary"](system/"System32/cmd.exe")
    inputs=PIP.Cases(stage.root,stage.parent,stage.anchors)
    def execute(label,args):
        PIP.check_member_pins(stage)
        now=clock(True)
        def inspect(child):
            inputs.boundaries()
            path,created=child.read()
            rel="tool/python/python.exe"
            row=stage._rows[rel];fid=stage._snapshot[0][rel]
            F.need(path==stage.root/rel and created>now,"PIP_INTERPRETER_OUTSIDE_OR_STALE")
            F.need(S.verify_leaf(path,row,fid[0][0])==fid and child.read()==(path,created),
                   "PIP_INTERPRETER_IMAGE_VERIFY_FAILED")
        return PIP.bounded_capture(engine,PIP.canonical_cmd(engine,stage.root/"tool/bin/pip.cmd",args),
                                   inputs.cwd,PIP.environment(system,inputs.foreign),inputs.ctrl,label,inspect)
    return PIP.run_cases(inputs,execute,native=True),inputs


def native_pipeline(zip_path,parent,include_pip):
    F.need(S.probe_native_host(parent),"WINDOWS_NATIVE_ENTRY_UNAVAILABLE")
    stock=S.A["ordinary"](Path(os.environ["RUNNER_TOOL_CACHE"])/"Python/3.12.10/x64/python.exe")
    F.need(sys.version_info[:3]==(3,12,10) and Path(sys.executable).resolve(strict=True)==stock,
           "PINNED_HOST_PYTHON_REQUIRED")
    system=PIP.os_windows_root()
    stage=S.Stage(parent)
    stage.load(zip_path)
    ticket=stage.issue()
    F.need(stage.consume(ticket,stage.root)["authority"]=="WINDOWS_EXACT_INPUT_ONLY","OWNED_NATIVE_INPUT_REQUIRED")
    control=F.F2fsControl(stage)
    pip_owned=None
    def optional_pip():
        nonlocal pip_owned
        result,pip_owned=pip_on_stage(stage,system)
        return result
    result=run_roles(lambda role:F.run_native_role(control,role,system),optional_pip if include_pip else None)
    # Preserve scopes in-process for the separately verified Windows cleanup owner.
    return result,stage,control,pip_owned


def main():
    ap=argparse.ArgumentParser()
    for k in ("candidate","owned-parent"):
        ap.add_argument("--"+k,type=lambda s:Path(s).absolute(),required=True)
    ap.add_argument("--include-pip",action="store_true")
    a=ap.parse_args()
    try:
        row,_,_,_=native_pipeline(a.candidate,a.owned_parent,a.include_pip)
    except S.Denied as e:
        row={"roles":{**PIP.NOT_BOUND,"PIP":"NOT_RUN","F2FS_NORMAL":"NOT_RUN","F2FS_CASEFOLD":"NOT_RUN"},
             "reason":str(e),"accepted":False,"release":False}
    except (OSError,ValueError,KeyError):
        row={"roles":{**PIP.NOT_BOUND,"PIP":"NOT_RUN","F2FS_NORMAL":"NOT_RUN","F2FS_CASEFOLD":"NOT_RUN"},
             "reason":"NATIVE_RUNNER_PRECONDITION","accepted":False,"release":False}
    print(json.dumps(row,sort_keys=True,separators=(",",":")),flush=True)
    # No syntax route turns narrow functional output into a full gate.
    scoped=all(row["roles"].get(k)=="NATIVE_BOUND_VERSION_WITNESSED" for k in F.ROLES)
    if a.include_pip:
        scoped=scoped and row["roles"].get("PIP")=="NATIVE_SCOPED_FUNCTION_WITNESSED"
    return 3 if scoped else 2


if __name__=="__main__":sys.exit(main())

