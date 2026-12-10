"""Unarmed, stock Windows tracerpt fixture-only pilot. No product paths."""
from __future__ import annotations
import os,re,subprocess,sys,time
from pathlib import Path

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
import fixture_scope as s
from tracerpt_xml import read_health
import wevtapi_owned_etl as api
import wevt_worker as worker
import bounded_receipts as receipts
import run_owner

BUILD_INPUTS=set(['DIAGNOSTIC-MAP.json', 'bounded_receipts.py', 'compare_owned_windows_trace.py', 'etw_native.py', 'fixture_scope.py', 'held-fixture-rename.py', 'native_boundary.py', 'pinned_job.py', 'registry_witness.py', 'run_owner.py', 'scope_readback.py', 'tracerpt_pilot.py', 'tracerpt_xml.py', 'wevt_worker.py', 'wevtapi_owned_etl.py'])
RESULTS=set(receipts.PHASES)
ALLOW=None

def known_failure(stage, err):
    return receipts.reason(stage,err,ALLOW)

def public(stage,**d):
    import json
    if stage not in RESULTS:s.stop("UNKNOWN_PUBLIC_STAGE")
    print("PORTABLE_INBOX_TRACE="+json.dumps(dict(stage=stage,product="NOT_RUN",**d),sort_keys=True),flush=True)

def seal(pin):
    manifest=HERE/"SOURCE-SHA256.json"
    if re.fullmatch(s.SHA_PATTERN,pin) is None or s.sha(manifest,cap=16000)!=pin:
        s.stop("NO_AUTHENTICATED_SOURCE_SEAL")
    m=s.read_json(manifest,16000)
    if set(m)!=BUILD_INPUTS:s.stop("EXACT_SEALED_SOURCES_REQUIRED")
    for n,h in m.items():
        if s.sha(HERE/n,cap=64000)!=h:s.stop("CONTROLLER_SOURCE_MISMATCH")

def verify_platform_reader(root):
    s.windows_path(str(root))
    api.Native()

def set_policy():
    global ALLOW
    ALLOW=s.read_json(HERE/"DIAGNOSTIC-MAP.json",64000)
    if set(ALLOW)!=set(RESULTS)-{"complete"} or any(
        type(v) is not list or len(v)!=len(set(v)) or
        not all(type(x) is str and receipts.CODE_RX.fullmatch(x) for x in v)
        for v in ALLOW.values()):s.stop("PREFLIGHT_STDOUT")

def run_inside(mode,nonce,e):
    root=s.stage_path(e,nonce)
    if Path.cwd().absolute()!=root:s.stop("CONTROL_CWD_REQUIRED")
    s.normal_path(root,directory=True)
    e.update(TEMP=str(root),TMP=str(root))
    if mode=="--fixture-child":
        s.wait_gate(root/"job-gate")
        c=subprocess.Popen([sys.executable,"-I","-B",str(HERE/"held-fixture-rename.py"),nonce],
            cwd=root,env=e,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
            creationflags=s.maybe_no_console())
        try:
            s.put_json(root/"actor-pid.json",{"pid":c.pid})
            return c.wait(timeout=6)
        finally:
            if c.poll() is None:c.terminate();c.wait(timeout=1)
            s.close_exact(c)
    if mode=="--wevtapi-worker":
        s.wait_gate(root/"decode-gate")
        return worker.execute(root,nonce)
    if mode!="--wevtapi-child":s.stop("UNEXPECTED_NATIVE_ROLE")
    s.wait_gate(root/"decode-gate")
    child=subprocess.Popen([sys.executable,"-I","-B",str(HERE/"tracerpt_pilot.py"),
        "--wevtapi-worker",nonce],cwd=root,env=e,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,creationflags=s.maybe_no_console())
    try:
        try:return 0 if child.wait(timeout=26)==0 else 116
        except subprocess.TimeoutExpired:return 115
    finally:
        if child.poll() is None:child.terminate();child.wait(timeout=1)
        s.close_exact(child)

def run(e):
    stage="system_tool"
    # Authenticated caller owns the prechosen synthetic scratch nonce.
    nonce=os.environ.get("TP_OWNED_NONCE","")
    root=s.stage_path(e,nonce)
    made=False
    attempted_fixture=False
    collector=None
    reg=None
    try:
        s.normal_path(root.parent,directory=True)
        run_owner.lease_check(root,os.environ.get("TP_OWNED_DIR_ID",""))
        made=True
        verify_platform_reader(root)
        public(stage,accepted=True)
        env={**e,"TEMP":str(root),"TMP":str(root)}
        stage="producer"
        reg=s.RegistryWitness()
        key="PortableTypedETW-"+nonce
        if not reg.registry_absent(key):s.stop("OWNED_REGISTRY_PREEXISTS")
        sid=reg.sid()
        collector=s.Owner(s.N.Native(),root/s.ETL)
        with collector as trace:
            before=trace.checkpoint()
            after_middle=before
            next_check=time.monotonic()+.18
            def sample():
                nonlocal after_middle,next_check
                trace.sample()
                if time.monotonic()>next_check:
                    k=trace.checkpoint()
                    if k<after_middle:s.stop("NONMONOTONE_LIVE_BUFFERS")
                    after_middle=k
                    next_check=time.monotonic()+.18
            attempted_fixture=True
            wrapper=s.launch_gated("--fixture-child",nonce,root,env,"job-gate",sample=sample)
            after=trace.checkpoint()
        n=collector.final(before,after_middle,after)
        if not reg.registry_absent(key):s.stop("REGISTRY_NOT_REMOVED")
        public(stage,accepted=True,buffers_written=n)
        stage="fixture"
        j=s.read_json(root/"actor-pid.json")
        raw=s.read_json(root/"held-proof.json")
        if type(j) is not dict or set(j)!={"pid"} or type(raw) is not dict:s.stop("ACTOR_RECEIPTS")
        dll=Path(sys.base_prefix)/"DLLs"/"winsound.pyd"
        s.normal_path(dll)
        proof=s.controller_input(raw,root=root,nonce=nonce,wrapper=wrapper,actor=j["pid"],dll=dll,
            digest=collector.captured_hash,parent_registry_absent=True,registry_sid=sid)
        s.check_independent_files(root,raw,HERE/"held-fixture-rename.py")
        public(stage,accepted=True,job_drained=True,independent_file_id_128=True)
        stage="native_header"
        # No custom payload decoder: this separate native pass provides
        # header/buffer/completeness counts, not path or operation evidence.
        native=s.N.consume(s.N.Native(),root/s.ETL,lambda *_:None,seconds=12)
        read_health(collector.stop_stats,native,native.get("records"))
        public(stage,accepted=True,buffers=native["buffers_read"],records=native["records"],zero_loss=True)
        stage="wevtapi_read"
        request=dict(nonce=nonce,proof=proof,counters=collector.stop_stats,reference=native)
        s.put_json(root/"reader-input.json",request)
        s.launch_gated("--wevtapi-child",nonce,root,env,"decode-gate",
                       out_name="reader-result.json",limit=30)
        result=worker.classify(s.read_json(root/"reader-result.json",4096),proof["TraceSha256"],
                               nonce,native["records"])
        if result.get("phase")=="READ":s.stop(result["reason"])
        public(stage,accepted=True)
        stage="xml_witness"
        if result.get("phase")=="WITNESS":s.stop(result["reason"])
        if s.sha(root/s.ETL,cap=s.N.SOFT_BYTES-1)!=proof["TraceSha256"]:
            s.stop("NATIVE_INPUT_CHANGED")
        public(stage,accepted=True,rows=result["count"],zero_loss=True,exact_witnesses=5)
    except Exception as e:
        public(stage,accepted=False,reason=known_failure(stage,e))
        raise
    finally:
        if made:
            try:
                if ((collector is not None and (collector.active or collector.ever_started and not collector.stop_verified))
                    or attempted_fixture and not reg.registry_absent("PortableTypedETW-"+nonce)):
                    s.stop("OWNED_CLEANUP_UNPROVED")
                # Parent still owns a Windows FILE_SHARE_DELETE handle.
                # It independently checks disposition and post-close absence.
                s.clean_root(root,require_now_absent=False)
            except Exception as failure:
                public("scratch_cleanup",accepted=False,reason=known_failure("scratch_cleanup",failure))
                raise
            public("scratch_cleanup",accepted=True)
    public("complete",accepted=True,synthetic_only=True)
    return 0

def main():
    e=s.own_env()
    if len(sys.argv)==2 and sys.argv[1]=="--run":
        if HERE!=Path(e["RUNNER_TEMP"])/("portable-tracerpt-source-"+e["GITHUB_RUN_ID"]):
            s.stop("NOT_THE_FIXED_SYNTHETIC_SOURCE")
        s.normal_path(HERE,directory=True)
        seal(os.environ.get("TP_OWNER_SOURCE_SHA256",""))
        set_policy()
        public("source",accepted=True)
        return run(e)
    if len(sys.argv)!=3:s.stop("CLI_SCOPE_REFUSED")
    try:
        return run_inside(sys.argv[1],sys.argv[2],e)
    except Exception as failure:
        if sys.argv[1]=="--fixture-child":return receipts.actor_exit(failure)
        return 116

if __name__=="__main__":
    try:raise SystemExit(main())
    except (OSError,ValueError,RuntimeError,subprocess.SubprocessError,KeyError,TypeError):
        raise SystemExit(7) from None
