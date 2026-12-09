"""Unarmed, stock Windows tracerpt fixture-only pilot. No product paths."""
from __future__ import annotations
import base64,hashlib,os,re,stat,struct,subprocess,sys,time
from pathlib import Path
from uuid import uuid4

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
import fixture_scope as s
from tracerpt_xml import verify_xml,MAX_XML,read_health

BUILD_INPUTS={"tracerpt_pilot.py","fixture_scope.py","tracerpt_xml.py","etw_native.py","scope_readback.py",
              "pinned_job.py","registry_witness.py","held-fixture-rename.py","verify_tracerpt.ps1",
              "test_tracerpt_xml.py","DECISION.md"}
RESULTS={"source","system_tool","producer","fixture","native_header","tracerpt_export","xml_witness","scratch_cleanup","complete"}
SAFE_FAILURES={"AUTHENTICODE_OR_OS_TOOL_UNPROVED","NATIVE_OS_BINARY_AMD64_REQUIRED","NATIVE_EXPORT_SIZE_CAP_EXCEEDED",
    "EFFECTIVE_SCOPE_UNPROVED","QUERY_IDENTITY","OWNED_STOP_UNPROVED","SESSION_ABSENCE_UNPROVED","CALIBRATION_JOB_DRAIN_UNPROVED",
    "JOB_DRAIN_UNPROVED","OWNED_CHILD_DEADLINE","OWNED_CHILD_FAILED","NATIVE_SUMMARY_MISSING",
    "producer_loss","closed_trace_loss","closed_trace_buffer_counts_mismatch","consumer_drain_unproved",
    "xml_closed_record_count_mismatch","xml_trace_header_counters_inconsistent","missing_or_duplicate_xml_trace_header","xml_truncated_or_invalid","unproved_named_native_fields","xml_wrapper_unrecognized",
    "missing_classic_event_identity","unproved_exact_process_tree","unproved_exact_native_open","unproved_exact_native_file_operation",
    "missing_or_ambiguous_io_completion","native_io_completed_with_error","ambiguous_writer_of_known_fixture_object","unresolved_or_unexpected_fixture_actor_write",
    "unproved_exact_registry_set","registry_key_handle_unproved","unproved_registry_value_path","unproved_exact_image_load"}

def known_failure(err):
    s=str(err)
    return s if s in SAFE_FAILURES else "UNCLASSIFIED_REFUSAL"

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

def stock_system_regular(p):
    # System32 files can legitimately be hard-linked into WinSxS. Only
    # stock OS binaries on known paths get this exception; all input/XML/
    # scratch files still reject hard links via fixture_scope.normal_path.
    s.normal_path(p.parent,directory=True)
    before=p.lstat()
    if (not stat.S_ISREG(before.st_mode) or stat.S_ISLNK(before.st_mode)
        or getattr(before,"st_file_attributes",0)&0x400 or not before.st_nlink>=1):
        s.stop("NATIVE_OS_PATH_IDENTITY")
    return before

def stock_system_sha(p):
    before=stock_system_regular(p)
    if not 4096<=before.st_size<=30_000_000:s.stop("SYSTEM_BINARY_LENGTH")
    with p.open("rb") as f:
        check=os.fstat(f.fileno())
        if not os.path.samestat(before,check) or before.st_size!=check.st_size:s.stop("SYSTEM_BINARY_IDENTITY")
        digest=hashlib.file_digest(f,"sha256").hexdigest()
    after=stock_system_regular(p)
    if not os.path.samestat(before,after) or before.st_mtime_ns!=after.st_mtime_ns:
        s.stop("SYSTEM_BINARY_CHANGED")
    return digest

def tool_paths(env):
    sysdir=Path(env["PATH"])
    tool=sysdir/"tracerpt.exe"
    shell=sysdir/"WindowsPowerShell"/"v1.0"/"powershell.exe"
    for r in (tool,shell):
        stock_system_regular(r)
        with r.open("rb") as f:
            z=f.read(64)
            if len(z)!=64 or z[:2]!=b"MZ":s.stop("NATIVE_OS_BINARY_MZ_REQUIRED")
            off=struct.unpack_from("<I",z,60)[0]
            if not 64<=off<=8192:s.stop("NATIVE_OS_BINARY_PE_REQUIRED")
            f.seek(off)
            if f.read(6)!=b"PE\x00\x00\x64\x86":s.stop("NATIVE_OS_BINARY_AMD64_REQUIRED")
    return tool,shell

def validate_tool(env):
    tool,ps=tool_paths(env)
    text=(HERE/"verify_tracerpt.ps1").read_text(encoding="utf-8")
    # Exact sealed noninteractive source; no added profile, trust stores,
    # machine execution policy, network flags or unsigned substitute.
    b64=base64.b64encode(text.encode("utf-16le")).decode("ascii")
    sealed_env={**env,"PSModulePath":str(ps.parent/"Modules")}
    p=subprocess.run([str(ps),"-NoLogo","-NoProfile","-NonInteractive","-EncodedCommand",b64],
        cwd=HERE,env=sealed_env,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
        creationflags=s.maybe_no_console(),timeout=12,check=False)
    m=re.fullmatch(rb"PORTABLE_INBOX_TRACERPT_SHA256=([a-f0-9]{64})\r?\n",p.stdout)
    if p.returncode!=0 or m is None or stock_system_sha(tool)!=m[1].decode("ascii"):
        s.stop("AUTHENTICODE_OR_OS_TOOL_UNPROVED")
    return m[1].decode("ascii")

def sizes(root):
    for name,cap in (("trace.xml",MAX_XML),("summary.txt",2*1024*1024)):
        p=root/name
        try:n=s.normal_path(p).st_size
        except FileNotFoundError:continue
        if n>=cap:s.stop("NATIVE_EXPORT_SIZE_CAP_EXCEEDED")

def run_inside(mode,nonce,e,tool_pin=None):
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
    if mode!="--tracerpt-child" or re.fullmatch(s.SHA_PATTERN,tool_pin or "") is None:
        s.stop("UNEXPECTED_NATIVE_ROLE")
    s.wait_gate(root/"decode-gate")
    tool,_=tool_paths(e)
    if stock_system_sha(tool)!=tool_pin:s.stop("SYSTEM_TOOL_DIGEST_CHANGED")
    for name in ("trace.xml","summary.txt"):
        q=root/name
        if q.exists() or q.is_symlink():s.stop("DECODE_OUTPUT_ALREADY_EXISTS")
    argv=[str(tool),str(root/s.ETL),"-of","XML","-o",str(root/"trace.xml"),"-summary",str(root/"summary.txt")]
    c=subprocess.Popen(argv,cwd=root,env=e,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
        creationflags=s.maybe_no_console())
    try:return c.wait(timeout=22)
    finally:
        if c.poll() is None:c.terminate();c.wait(timeout=1)
        s.close_exact(c)

def run(e):
    stage="system_tool"
    nonce=uuid4().hex
    root=s.stage_path(e,nonce)
    made=False
    attempted_fixture=False
    collector=None
    reg=None
    try:
        pin=validate_tool(e)
        public(stage,accepted=True)
        s.normal_path(root.parent,directory=True)
        root.mkdir(exist_ok=False)
        made=True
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
        stage="tracerpt_export"
        # The expected SHA enters only this exact owned wrapper key; it is
        # not admitted into SYSTEMROOT/PATH selection.
        child_env={**env,"TP_INBOX_PIN":pin}
        s.launch_gated("--tracerpt-child",nonce,root,child_env,"decode-gate",sample=lambda:sizes(root),limit=25)
        sizes(root)
        if not s.normal_path(root/"summary.txt").st_size:s.stop("NATIVE_SUMMARY_MISSING")
        public(stage,accepted=True)
        stage="xml_witness"
        verify_args=(proof,collector.stop_stats,native)
        with (root/"trace.xml").open("rb") as f:result=verify_xml(f,*verify_args)
        if s.sha(root/s.ETL,cap=s.N.SOFT_BYTES-1)!=proof["TraceSha256"] or stock_system_sha(tool_paths(e)[0])!=pin:
            s.stop("NATIVE_INPUT_CHANGED")
        public(stage,accepted=True,rows=native["records"],zero_loss=True,exact_witnesses=len(result)-1)
    except Exception as e:
        public(stage,accepted=False,reason=known_failure(e))
        raise
    finally:
        if made:
            try:
                if ((collector is not None and (collector.active or collector.ever_started and not collector.stop_verified))
                    or attempted_fixture and not reg.registry_absent("PortableTypedETW-"+nonce)):
                    s.stop("OWNED_CLEANUP_UNPROVED")
                s.clean_root(root)
            except Exception:
                public("scratch_cleanup",accepted=False)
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
        public("source",accepted=True)
        return run(e)
    if len(sys.argv)!=3:s.stop("CLI_SCOPE_REFUSED")
    return run_inside(sys.argv[1],sys.argv[2],e,os.environ.get("TP_INBOX_PIN"))

if __name__=="__main__":
    try:raise SystemExit(main())
    except (OSError,ValueError,subprocess.SubprocessError,KeyError,TypeError):
        raise SystemExit(7) from None
