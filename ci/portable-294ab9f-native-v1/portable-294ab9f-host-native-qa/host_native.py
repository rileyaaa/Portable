"""Native-only third functional lane. All sockets and Windows calls are guarded by exact-stage provenance."""
from __future__ import annotations

import argparse
import ctypes as C
import hashlib
import json
import os
from pathlib import Path, PureWindowsPath
import re
import secrets
import sqlite3
import sys
import time
import tomllib

HERE=Path(__file__).absolute().parent
LEGACY=HERE.parent/"portable-294ab9f-f2fs-native-qa"
DEF={
    LEGACY/"combined_native.py":"af451cb8a41569805326dcda26a0d4018e98d4151fdbd17c6ee62107b07c7ffe",
    LEGACY/"f2fs_role.py":"0c4674db5f38dfa052d43a1ba4b3ecc7251484cfdb22dce0c303706f84ed0f59",
    HERE/"host_protocol.py":"c7c5f9bc17463a2a2cbdb8904a591fbb4b1e102c7b9e2a4b9f24b36626ee89f3"
}
for name,pin in DEF.items():
    if hashlib.sha256(name.read_bytes()).hexdigest()!=pin:raise ValueError("EXACT_HOST_CONTROL_PIN")
sys.path.insert(0,str(HERE));sys.path.insert(1,str(LEGACY))
import host_protocol as H
import combined_native as COMBINED
from f2fs_role import F2fsControl, S, W, PIP, run_native_role
from live_witness import WindowsProc

BAT="\u542f\u52a8Codex.bat"
PINS={
    BAT:"6bcfb331a5cd55fff9f83bdfb25f5fbb2e0eb452e2ab81f008b5a338747a0ac4",
    "env.ps1":"d1c01afe2858362513f43476928a1f54d628ca5387a2011a9c86ad4d7220a7b1",
    "run-codex.ps1":"e5f1ed96c3755bbe3b7e727f5cc3e2c8475d6fd5ae54bd6e47d9f04352c50ef1",
    "tool/portable-process.ps1":"7f190f167ffd6a6f240fd3d13ebc33d2ca4219db3c0a4e5929ac5c053aa7d2b5",
    "tool/portable-extension-toml.py":"aaa0de6c0306a11391d3dcaff7f12c78eb60914011986e10a29be6d7447f8e20",
    "tool/automation/start-browser.ps1":"adb8dd664330c9f37402ce8a19c573ceb3dd9037f16f2d041767b90f8e9f9736",
    "tool/automation/portable-automation.ps1":"5d7d6cc6f5d4d8927aaee7ff1092d5df201f0ee1811d46c073800f532d93b323",
    "tool/automation/browser-bridge.js":"584a0ff414afd660166ae22a97e81eb0f852f6e125a37d4ecf23af00dccafc31",
    "tool/automation/versions.json":"3d2cac792cb5ba697afb69a9c193093dcf9627f46ca6f463c3d4ed07aa200b0f",
    "tool/automation/browser-manifest.json":"b3ff2bf97c27d8b9ea7e91f7438b8abc51eab05cb7d0733ed77b48bc7f6ea218",
    "tool/runtime-manifest.json":"8a0c74ca1e74f6bd490059b28300464f16b7a33e63b96b2b5d88c83b2e4ec9b8",
    "codex.exe":"69d0b85808aac67e80670ac1ef90f608957f8fb0460ecbb3c88c16d100c39403",
    "codex-code-mode-host.exe":"ce5210d322b749d8482311851d54a89972332b2635126f1e54ec88fb905f60aa",
    "tool/node/node.exe":"14c768f33959dd5678c37be4d8c31784f6821dedd3b7fe49831858d6d1345623",
    "b01/chrome.exe":"bd953b9f1a09345577cfd4039ede666ad5a2c47d86e5a5bf8ce6c3eb108bf1d9",
}
ROLES={k:S.ROLE[k] for k in ("cli","host","browser_node","chromium")}
DEADLINE=135
STARTUP=64
MAX_RAW=1024*1024
COOKIE_CAP=32*1024*1024


def need(ok,tag):S.require(ok,tag)


def write_new(path,data):
    S.A["ordinary"](path.parent,True)
    with path.open("xb") as f:f.write(data)
    return path


def package_controls(stage):
    need(stage.once.state=="CONSUMED","HOST_REQUIRES_EXACT_ONE_SHOT_STAGE")
    stage.anchors()
    for n,digest in PINS.items():
        row=stage._rows[n]
        need(row["sha256"]==digest and S.verify_leaf(stage.root/n,row,stage.parent_id[0])==stage._snapshot[0][n],
             "HOST_FIXED_PACKAGE_MEMBER_UNPROVED")


def loopback_base(base):
    need(type(base) is str and re.fullmatch(r"http://127\.0\.0\.1:[0-9]{1,5}",base) and
         0<int(base.rsplit(":",1)[1])<=65535,"HOST_LOCAL_PROVIDER_ONLY")
    return base


def command(engine,entry,base):
    base=loopback_base(base)
    def q(v):
        st=str(v)
        need(0<len(st)<1024 and all(ord(c)>=32 and c not in '%!^&|<>()"' for c in st),"HOST_CMD_PATH_OR_ARGUMENT")
        return '"'+st+'"'
    ep=PureWindowsPath(engine)
    bat=PureWindowsPath(entry)
    need(ep.is_absolute() and tuple(x.lower() for x in ep.parts[-2:])==("system32","cmd.exe") and
         bat.is_absolute() and bat.name==BAT,"HOST_EXACT_CMD_AND_BAT")
    # Code Mode is false by default in 0.175. Explicit test flags do not alter approval/sandbox modes.
    args=("--portable-auth=api","--portable-extensions","exec","--skip-git-repo-check","--json",
          "-c","features.code_mode=true","-c","features.code_mode_host=true",
          "-c","model_provider='portable_fixture'",
          "-c",f"model_providers.portable_fixture.base_url='{base}/v1'",
          "-c","model_providers.portable_fixture.name='Owned Loopback Fixture'",
          "-c","model_providers.portable_fixture.wire_api='responses'",
          "-c","model_providers.portable_fixture.env_key='OPENAI_API_KEY'",
          "-c","web_search='disabled'","-c","analytics.enabled=false","-c","feedback.enabled=false",
          "-c","otel.metrics_exporter='none'","-c","otel.trace_exporter='none'","-c","otel.exporter='none'",
          "Run only the synthetic local browser proof.")
    return q(engine)+' /d /s /q /v:off /c "'+" ".join(q(v) for v in (entry,*args))+'"'


def configuration(root,system,base,workspace):
    base=loopback_base(base)
    settings={
        "CODEX_AUTH_MODE":"api", "CODEX_PROVIDER_MODE":"custom_provider","CODEX_PROVIDER_ID":"portable_fixture",
        "CODEX_PROVIDER_NAME":"Portable Loopback Fixture","CODEX_PORTABLE_ALLOW_USER_MCP":"true",
        "CODEX_ENABLE_PLUGINS":"false","CODEX_DISABLE_APPS":"true","CODEX_PROXY_ENABLED":"false",
        "CODEX_PROXY_FOR_SUBPROCESS":"false","CODEX_DISABLE_WEBSOCKET":"true","CODEX_MODEL":H.MODEL,
        "CODEX_BASE_URL":base+"/v1","OPENAI_API_KEY":"portable-local-fixture-not-an-account-credential",
    }
    env="".join(f'$env:{key} = "{value}"\n' for key,value in settings.items()).encode("ascii")
    exe=system/"System32/WindowsPowerShell/v1.0/powershell.exe"
    main=root/"tool/automation/start-browser.ps1"
    selective=[
        "[mcp_servers.portable_browser]",
        "command = "+json.dumps(str(exe)),
        "args = "+json.dumps(["-NoLogo","-NoProfile","-NonInteractive","-File",str(main),"-TaskAuthorized","-Workspace",str(workspace)]),
        "cwd = "+json.dumps(str(root/"work")),
        "enabled_tools = "+json.dumps(H.EXACT_TOOLS),
        "env_vars = "+json.dumps(["CODEX_INSTALL_DIR","CODEX_HOME","CODEX_PROXY_ENABLED",
                         "CODEX_PROXY_FOR_SUBPROCESS","CODEX_SANDBOX_NETWORK_ACCESS","PSModuleAnalysisCachePath",
                         "LOCALAPPDATA","APPDATA","USERPROFILE","HOME","TEMP","TMP"]),
        'default_tools_approval_mode = "prompt"',
        "startup_timeout_sec = 55",
        "tool_timeout_sec = 55",
        "supports_parallel_tool_calls = false",
        "required = true",
    ]
    for tool in H.EXACT_TOOLS:
        selective+=["",f"[mcp_servers.portable_browser.tools.{tool}]",'approval_mode = "approve"']
    return env,("\n".join(selective)+"\n").encode("ascii")


class Prep:
    def __init__(self,stage,system,base):
        package_controls(stage)
        self.stage=stage;self.base=base
        self.workspace=stage.root/"work"/("qa-host-"+secrets.token_hex(8))
        self.ctrl=stage.parent/("qa-host-output-"+secrets.token_hex(8))
        for path in (stage.root/"home",stage.root/"work"):
            if not path.exists():path.mkdir()
            S.A["ordinary"](path,True)
        need(not os.path.lexists(stage.root/"cache/browser/profile"),"HOST_PROFILE_NOT_FRESH")
        for n in ("env.local.ps1","home/portable-extensions.toml","home/config.toml","home/auth.json"):
            need(not os.path.lexists(stage.root/n),"HOST_SYNTHETIC_STAGE_STATE_NOT_FRESH")
        self.workspace.mkdir();self.ctrl.mkdir()
        self.anchor={p:S.folder(p) for p in (self.workspace,self.ctrl)}
        need(all(i[0]==stage.parent_id[0] for i in self.anchor.values()),"HOST_SAME_VOLUME_SCRATCH")
        a,b=configuration(stage.root,system,base,self.workspace)
        self.env=write_new(stage.root/"env.local.ps1",a)
        self.sidecar=write_new(stage.root/"home/portable-extensions.toml",b)
        self.controls={p:S.read_guarded(p,16384) for p in (self.env,self.sidecar)}
    def check(self):
        self.stage.anchors()
        need(all(S.folder(p)==i for p,i in self.anchor.items()),"HOST_OWNED_DIRECTORY_CHANGED")
        need(all(S.read_guarded(p,16384)==anch for p,anch in self.controls.items()),"HOST_CONFIGURATION_CHANGED")
    def effective(self):
        self.check()
        raw,_=S.read_guarded(self.stage.root/"home/config.toml",262144)
        config=tomllib.loads(raw.decode("utf-8-sig"))
        provider=config.get("model_providers",{}).get("portable_fixture",{})
        mcp=config.get("mcp_servers",{})
        need(config.get("model_provider")=="portable_fixture" and provider.get("base_url")==self.base+"/v1" and
             config.get("approval_policy")=="on-request" and config.get("sandbox_mode")=="workspace-write" and
             set(mcp)=={"portable_browser"} and mcp["portable_browser"]["enabled_tools"]==list(H.EXACT_TOOLS),
             "HOST_EFFECTIVE_LOOPBACK_SCOPE_UNPROVED")


def read_profile_cookie(root,proof_temp,cookie):
    need(re.fullmatch(r"portable_host_qa_[a-f0-9]{32}",cookie),"HOST_PROFILE_COOKIE_SHAPE")
    base=root/"cache/browser/profile/Default"
    options=(base/"Network/Cookies",base/"Cookies")
    actual=[p for p in options if os.path.lexists(p)]
    need(len(actual)==1,"HOST_PROFILE_STORE_MISSING_OR_AMBIGUOUS")
    original=actual[0]
    replay=proof_temp/"profile-readback"
    replay.mkdir()
    for suffix in ("","-wal"):
        p=original.with_name(original.name+suffix)
        if suffix and not os.path.lexists(p):continue
        with S.A["ordinary"](p).open("rb") as f:
            i=S.open_id(f)
            need((0 if suffix else 1)<=i[1]<=COOKIE_CAP,"HOST_BOUNDED_PROFILE_COPY")
            buf=f.read(COOKIE_CAP+1)
            need(len(buf)==i[1] and S.open_id(f)==i,"HOST_PROFILE_FILE_CHANGED")
        # A drained browser may leave a genuinely empty WAL. It supplies no data.
        if buf:write_new(replay/("Cookies"+suffix),buf)
    # Do not read cookie values, decrypt or open a user profile. Use only the separately copied fixture store.
    db=sqlite3.connect((replay/"Cookies").as_uri()+"?mode=ro",uri=True,timeout=3)
    try:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA query_only=ON")
        values=db.execute('SELECT host_key,name,path FROM cookies WHERE host_key=? AND name=? LIMIT 2',
                          ("127.0.0.1",cookie)).fetchall()
        need(values==[("127.0.0.1",cookie,"/")],"HOST_PROFILE_NONCE_NOT_PROVED")
    finally:db.close()
    return True


def cli_receipt(stdout,final):
    need(type(stdout) is bytes and len(stdout)<=MAX_RAW,"HOST_STDOUT_BOUND")
    found=[]
    complete=0
    for line in stdout.splitlines():
        if not line.startswith(b"{"):continue  # ordinary BAT progress lines are not treated as tool/verdict
        try: row=json.loads(line)
        except ValueError:raise S.Denied("HOST_EXEC_JSON_INVALID") from None
        need(type(row) is dict,"HOST_EXEC_JSON_INVALID")
        kind=row.get("type")
        need(kind not in ("turn.failed","error"),"HOST_CLI_TOOL_FAILED")
        if kind=="turn.completed":complete+=1
        if kind=="item.completed" and isinstance(row.get("item"),dict) and row["item"].get("type")=="agent_message":
            found.append(row["item"].get("text"))
    need(found==[final] and complete==1,"HOST_FINAL_EXEC_MARKER_UNPROVED")


def job_pids(win,job):
    limit=128
    class JobPids(C.Structure):
        _fields_=[("assigned",W.D),("listed",W.D),("ids",W.SIZE*limit)]
    j=JobPids();n=W.D()
    need(C.sizeof(W.SIZE)==8 and JobPids.ids.offset==8 and
         win.job_query(job,3,C.byref(j),C.sizeof(j),C.byref(n)) and
         j.assigned==j.listed and 0<j.listed<=limit and 8+8*j.listed<=n.value<=C.sizeof(j),
         "HOST_JOB_LIVE_PROCESS_LIST_UNPROVED")
    ids=tuple(j.ids[:j.listed])
    need(len(set(ids))==len(ids) and all(0<pid<=0xffffffff for pid in ids),"HOST_JOB_INVALID_PROCESS_IDS")
    return ids


class Monitor:
    def __init__(self,prep):
        self.prep=prep
        self.ready={}
    def scan(self,win,job):
        self.prep.check()
        stage=self.prep.stage
        leaf={Path(v).name.casefold():k for k,v in ROLES.items()}
        known={}
        for role,(obj,image) in tuple(self.ready.items()):
            if obj.exited():
                obj.release()
                del self.ready[role]
            else:
                need(win.contains(job,obj.handle) and obj.read()==image,"HOST_PROCESS_CHANGED_DURING_HOLD")
                known[obj.pid]=role
        for p in job_pids(win,job):
            if p in known:continue
            obj=None
            try:
                obj=WindowsProc(p)
                if obj.exited():continue
                path,created=obj.read()
                role=leaf.get(path.name.casefold())
                if role is None:continue
                n=ROLES[role]
                need(path==stage.root/n and win.contains(job,obj.handle) and created>0,"HOST_WRONG_IMAGE_OR_JOB")
                fid=stage._snapshot[0][n]
                need(S.verify_leaf(path,stage._rows[n],fid[0][0])==fid and obj.read()==(path,created),
                     "HOST_LIVE_FILE_ID_OR_LIFETIME_UNPROVED")
                if role not in self.ready:
                    self.ready[role]=(obj,(path,created))
                    obj=None
            except S.Denied as exc:
                if str(exc) not in {"WINDOWS_PROCESS_OPEN_FAILED","PROCESS_NOT_LIVE","WINDOWS_PROCESS_IDENTITY_UNPROVED"}:raise
            finally:
                if obj is not None:obj.release()
        ready=frozenset(self.ready)
        if ready==set(ROLES):
            self.prep.check()
            need(all(not obj.exited() and win.contains(job,obj.handle) and obj.read()==marker
                     for obj,marker in self.ready.values()),"HOST_ROLE_LOST_BEFORE_PAGE_RELEASE")
        return ready
    def finished(self):
        return set(self.ready)==set(ROLES) and all(obj.exited() for obj,_ in self.ready.values())
    def close(self):
        okay=True
        for obj,_ in self.ready.values():
            try:obj.release()
            except S.Denied:okay=False
        self.ready.clear()
        return okay


def native_env(system):
    sys32=system/"System32"
    return {"SystemRoot":str(system),"WINDIR":str(system),"SystemDrive":system.drive,"ComSpec":str(sys32/"cmd.exe"),
            "PATH":str(sys32),"PATHEXT":".COM;.EXE;.BAT;.CMD",
            "OS":"Windows_NT","PROCESSOR_ARCHITECTURE":"AMD64"}


def capture(prep,system,flow):
    win=W.Win()
    root=prep.stage.root
    exe=S.A["ordinary"](system/"System32/cmd.exe")
    line=command(exe,root/BAT,prep.base)
    job=win.job_create(None,None)
    need(job not in (None,0,W.INVALID),"HOST_JOB_CREATE_REFUSED")
    hp=ht=None
    gate=W.SuspendedGate()
    mon=Monitor(prep)
    drained=False
    failure=None
    answer=None
    try:
        write_new(prep.ctrl/"stdin",b"")
        with (prep.ctrl/"stdin").open("rb") as inp,(prep.ctrl/"stdout").open("x+b") as out,(prep.ctrl/"stderr").open("x+b") as err:
            cfg=W.Extended();cfg.basic.flags=0x2000
            need(win.job_set(job,9,C.byref(cfg),C.sizeof(cfg)) and win.active(job)==0,"HOST_PRIVATE_JOB_NOT_EMPTY")
            package_controls(prep.stage)
            prep.check()
            hp,ht,_,_,restored=W.start(exe,line,root,native_env(system),(inp,out,err))
            need(restored,"HOST_STD_HANDLE_RESTORE")
            gate.resume_once(win,job,hp,ht)
            start=time.monotonic()
            while time.monotonic()-start<DEADLINE:
                need(sum(os.fstat(f.fileno()).st_size for f in (out,err))<=MAX_RAW,"HOST_RAW_OUTPUT_CAP")
                need(flow.failure is None,flow.failure or "HOST_FIXTURE_REFUSED")
                need(time.monotonic()-start<STARTUP or flow.posts>0,"HOST_EXPECTED_LOOPBACK_START_TIMEOUT")
                status=win.wait(hp,0)
                need(status in (0,258),"HOST_ROOT_WAIT_UNPROVED")
                if status==258 and flow.page_pending.is_set() and not flow.page_release.is_set():
                    roles=mon.scan(win,job)
                    if roles==set(ROLES):flow.owned_page(roles)
                if status==0 and win.active(job)==0:
                    drained=True
                    break
                time.sleep(.033)
            need(drained,"HOST_OWNED_JOB_DRAIN_TIMEOUT")
            ec=W.D()
            need(win.exitcode(hp,C.byref(ec)) and ec.value==0,"HOST_BAT_EXIT_NOT_SUCCESS")
            flow.require_complete()
            need(mon.finished(),"HOST_OBSERVED_ROLES_NOT_DRAINED")
            out.seek(0);err.seek(0)
            output,errors=out.read(MAX_RAW+1),err.read(MAX_RAW+1)
            need(len(output)+len(errors)<=MAX_RAW,"HOST_RAW_OUTPUT_CAP")
            cli_receipt(output,flow.final)
            prep.effective()
            need(read_profile_cookie(root,prep.ctrl,flow.cookie),"HOST_PROFILE_NONCE_NOT_PROVED")
            answer={"status":"NATIVE_SCOPED_HOST_CHAIN_WITNESSED","actual_bat":True,"strict_custom_exec":True,
                    "independent_image_roles":sorted(ROLES),"package_profile_cookie":True,"account_used":False,
                    "whole_machine_isolation":False,"accepted":False}
    except (OSError,ValueError,KeyError,TypeError) as ex:
        failure=str(ex) if type(ex) in (S.Denied,H.Stop) else "HOST_NATIVE_PRECONDITION_OR_IO"
    finally:
        # Wake our own waiting HTTP handler; never detach or leave a naturally hung product process.
        flow.page_release.set()
        stopped=True
        if hp is not None and not drained:
            q=win.wait(hp,0)
            if gate.assigned:stopped=bool(win.job_terminate(job,89))
            elif q==258:stopped=bool(win.kill_exact(hp,89))
            stopped=win.wait(hp,8000)==0 and stopped
            if gate.assigned:
                end=time.monotonic()+8
                try:
                    while win.active(job)!=0 and time.monotonic()<end:
                        time.sleep(.05)
                    stopped=win.active(job)==0 and stopped
                except S.Denied:stopped=False
        stopped=mon.close() and stopped
        for h in (ht,hp,job):
            if h is not None:stopped=bool(win.close(h)) and stopped
        need(stopped,"HOST_JOB_TEARDOWN_UNPROVED")
    need(failure is None and answer is not None,failure or "HOST_NO_COMPLETE_RECEIPT")
    return answer


def host_on_stage(stage,system):
    # Native execution cannot borrow the local static-only stage receipt.
    need(os.name=="nt" and stage._armed_native and stage.once.state=="CONSUMED","WINDOWS_NATIVE_HOST_ENTRY_UNAVAILABLE")
    flow=H.Flow()
    with H.loopback(flow) as base:
        prep=Prep(stage,system,base)
        return capture(prep,system,flow),prep


def native_pipeline(zip_path,parent,host_only):
    need(S.probe_native_host(parent),"WINDOWS_NATIVE_HOST_ENTRY_UNAVAILABLE")
    stock=S.A["ordinary"](Path(os.environ["RUNNER_TOOL_CACHE"])/"Python/3.12.10/x64/python.exe")
    need(sys.version_info[:3]==(3,12,10) and Path(sys.executable).resolve(strict=True)==stock,"PINNED_HOST_PYTHON_REQUIRED")
    system=PIP.os_windows_root()
    stage=S.Stage(parent)
    stage.load(zip_path)
    cap=stage.issue()
    need(stage.consume(cap,stage.root)["authority"]=="WINDOWS_EXACT_INPUT_ONLY","HOST_ONE_SHOT_NATIVE_INPUT_REQUIRED")
    owners=[]
    if host_only:
        result={"roles":{**PIP.NOT_BOUND,"PIP":"NOT_RUN_BY_SCOPE"},"accepted":False,"release":False}
    else:
        f2fs=F2fsControl(stage);owners.append(f2fs)
        def do_pip():
            result,owner=COMBINED.pip_on_stage(stage,system)
            owners.append(owner)
            return result
        result=COMBINED.run_roles(lambda role:run_native_role(f2fs,role,system),do_pip)
    states=result["roles"]
    unsafe=any("TEARDOWN_UNPROVED" in x for x in states.values()) or any(
        x.get("safe_to_continue") is False for x in result.get("f2fs_cases",{}).values()
    ) or (result.get("pip_result") or {}).get("reason")=="NATIVE_PROCESS_TEARDOWN_UNPROVED"
    if unsafe:
        states["HOST_BROWSER"]="NOT_RUN_PREVIOUS_TEARDOWN_UNPROVED"
    else:
        try:
            row,prep=host_on_stage(stage,system)
            states["HOST_BROWSER"]=row["status"]
            result["host"]=row
            owners.append(prep)
        except (S.Denied,H.Stop) as exc:
            states["HOST_BROWSER"]="HOST_UNVERIFIED"
            result["host"]={"reason":str(exc)}
        except (OSError,ValueError,KeyError,sqlite3.Error):
            states["HOST_BROWSER"]="HOST_UNVERIFIED"
            result["host"]={"reason":"HOST_NATIVE_PRECONDITION_OR_IO"}
    result.update(windows_cleanup="NOT_PROVED",windows_raw_trace="NOT_RUN",
                  whole_machine_isolation=False,accepted=False,release=False)
    return result,stage,owners


def main():
    p=argparse.ArgumentParser()
    for n in ("candidate","owned-parent"):
        p.add_argument("--"+n,type=lambda v:Path(v).absolute(),required=True)
    p.add_argument("--host-only",action="store_true")
    a=p.parse_args()
    try:result,_,_=native_pipeline(a.candidate,a.owned_parent,a.host_only)
    except (S.Denied,H.Stop) as e:
        result={"roles":{**PIP.NOT_BOUND,"PIP":"NOT_RUN","HOST_BROWSER":"NOT_RUN"}, "reason":str(e),"windows_raw_trace":"NOT_RUN","accepted":False,"release":False}
    except (OSError,ValueError,KeyError):
        result={"roles":{**PIP.NOT_BOUND,"PIP":"NOT_RUN","HOST_BROWSER":"NOT_RUN"}, "reason":"NATIVE_ENTRY_PRECONDITION","windows_raw_trace":"NOT_RUN","accepted":False,"release":False}
    print(json.dumps(result,sort_keys=True,separators=(",",":")),flush=True)
    states=result["roles"]
    okay=states["HOST_BROWSER"]=="NATIVE_SCOPED_HOST_CHAIN_WITNESSED"
    if not a.host_only:okay=okay and states["PIP"]=="NATIVE_SCOPED_FUNCTION_WITNESSED" and all(
        states[x]=="NATIVE_BOUND_VERSION_WITNESSED" for x in ("F2FS_NORMAL","F2FS_CASEFOLD")
    )
    return 3 if okay else 2  # scoped evidence does not equal Windows cleanup or release readiness


if __name__=="__main__":sys.exit(main())

