"""Gate functional-only tests behind a disposable Windows kill-on-close job."""
from pathlib import Path
import ctypes,json,os,re,stat,subprocess,sys,time
from ctypes import wintypes as W
from tempfile import mkdtemp

def emit(**fields):
    print("PORTABLE_FUNCTIONAL_ONLY="+json.dumps(fields,sort_keys=True,separators=(",",":")),flush=True)

class ProcessJob:
    def __init__(self, *, max_active=None):
        if max_active is not None and (type(max_active) is not int or max_active!=1):raise ValueError("JOB_DIRECT_LIMIT_SCOPE")
        self.max_active=max_active

    def __enter__(self):
        if os.name!="nt":raise ValueError("disposable_windows_required")
        k=ctypes.WinDLL("kernel32",use_last_error=True)
        class Basic(ctypes.Structure):
            _fields_=[("proc_time",ctypes.c_longlong),("job_time",ctypes.c_longlong),
                      ("flags",W.DWORD),("min_ws",ctypes.c_size_t),("max_ws",ctypes.c_size_t),
                      ("proc_limit",W.DWORD),("affinity",ctypes.c_size_t),("priority",W.DWORD),("scheduling",W.DWORD)]
        class Extended(ctypes.Structure):
            _fields_=[("basic",Basic),("io",ctypes.c_ulonglong*6),("proc_mem",ctypes.c_size_t),
                      ("job_mem",ctypes.c_size_t),("proc_peak",ctypes.c_size_t),("job_peak",ctypes.c_size_t)]
        k.CreateJobObjectW.argtypes=(ctypes.c_void_p,W.LPCWSTR)
        k.CreateJobObjectW.restype=W.HANDLE
        k.SetInformationJobObject.argtypes=(W.HANDLE,ctypes.c_int,ctypes.c_void_p,W.DWORD)
        k.SetInformationJobObject.restype=W.BOOL
        k.AssignProcessToJobObject.argtypes=(W.HANDLE,W.HANDLE)
        k.AssignProcessToJobObject.restype=W.BOOL
        k.IsProcessInJob.argtypes=(W.HANDLE,W.HANDLE,ctypes.POINTER(W.BOOL))
        k.IsProcessInJob.restype=W.BOOL
        k.CloseHandle.argtypes=(W.HANDLE,)
        k.CloseHandle.restype=W.BOOL
        self.k=k
        self.handle=k.CreateJobObjectW(None,None)
        if not self.handle:raise ValueError("job_create_failed")
        lim=Extended()
        lim.basic.flags=0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE, no breakaway.
        if self.max_active is not None:
            lim.basic.flags |= 0x8  # JOB_OBJECT_LIMIT_ACTIVE_PROCESS
            lim.basic.proc_limit = self.max_active
        if not k.SetInformationJobObject(self.handle,9,ctypes.byref(lim),ctypes.sizeof(lim)):
            self.__exit__(None,None,None)
            raise ValueError("job_limit_failed")
        if self.max_active is not None:
            read=k.QueryInformationJobObject
            read.argtypes=(W.HANDLE,ctypes.c_int,ctypes.c_void_p,W.DWORD,ctypes.c_void_p)
            read.restype=W.BOOL
            actual=Extended()
            if (ctypes.sizeof(Basic)!=64 or ctypes.sizeof(Extended)!=144 or
                Basic.proc_limit.offset!=40 or
                not read(self.handle,9,ctypes.byref(actual),ctypes.sizeof(actual),None) or
                actual.basic.flags!=0x2008 or actual.basic.proc_limit!=1):
                self.__exit__(None,None,None)
                raise ValueError("JOB_HARD_LIMIT_READBACK")
        return self

    def place(self, child):
        # Popen's process handle names the object, not a potentially reused PID.
        handle=int(getattr(child,"_handle",0))
        if not handle or child.poll() is not None:
            raise ValueError("gated_child_not_live")
        if not self.k.AssignProcessToJobObject(self.handle,handle):
            raise ValueError("job_assign_failed")
        contained=W.BOOL()
        if not self.k.IsProcessInJob(handle,self.handle,ctypes.byref(contained)) or not contained.value:
            raise ValueError("job_membership_unproved")

    def __exit__(self,*_):
        if self.handle:
            h,self.handle=self.handle,None
            if not self.k.CloseHandle(h):raise ValueError("job_close_failed")

def disposable():
    return (os.name=="nt" and os.environ.get("RUNNER_ENVIRONMENT")=="github-hosted"
            and os.environ.get("GITHUB_ACTIONS")=="true" and
            bool(re.fullmatch(r"[0-9]{1,20}",os.environ.get("GITHUB_RUN_ID",""))))

def ordinary(path):
    f=path.lstat()
    if (not stat.S_ISREG(f.st_mode) or getattr(f,"st_file_attributes",0)&0x400 or f.st_nlink!=1):
        raise ValueError("not_an_owned_regular_file")
    return f

def create_child(python, helper, gate, engine, package, group, env, stdout, stderr):
    return subprocess.Popen([str(python),"-I","-B",str(helper),"--gated-child",str(gate),
                            str(engine),str(package),group],cwd=package,env=env,
                            stdin=subprocess.DEVNULL,stdout=stdout,stderr=stderr)

def bounded(group,deadline,engine,package,group_scratch,env,output_limit,*,job_factory=ProcessJob,spawn=create_child):
    gate=group_scratch/"job-start.gate"
    out=group_scratch/"functional.stdout"
    err=group_scratch/"functional.stderr"
    if gate.exists():raise ValueError("gate_already_open")
    child=None
    state="FUNCTIONAL_SCOPE_NOT_AVAILABLE"
    try:
        with job_factory() as job, out.open("xb") as o, err.open("xb") as e:
            child=spawn(Path(sys.executable),Path(__file__).resolve(),gate,engine,package,group,env,o,e)
            job.place(child)  # No candidate/native probe runs before this check.
            with gate.open("xb") as gate_file:gate_file.write(b"JOB_PROVED")
            started=time.monotonic()
            while child.poll() is None:
                n=ordinary(out).st_size+ordinary(err).st_size
                if n>output_limit:
                    state="FUNCTIONAL_OUTPUT_BUDGET"
                    break
                if time.monotonic()-started>=deadline:
                    state="FUNCTIONAL_DEADLINE"
                    break
                time.sleep(.25)
            else:
                state="FUNCTIONAL_EXITED"
    except (ValueError,OSError,subprocess.SubprocessError):
        # Never reuse FUNCTIONAL_EXITED after an exception (in particular,
        # failure closing the Job after the helper reported exit).
        status=("FUNCTIONAL_JOB_CLEANUP_UNPROVED" if gate.exists()
                else "FUNCTIONAL_SCOPE_NOT_AVAILABLE")
        return {"state":status,"exit":None},out,err
    finally:
        if child is not None and child.poll() is None:
            if not gate.exists():
                # If job placement failed, the harmless waiting helper alone
                # may be outside our job. Terminate its exact owned handle.
                child.terminate()
            try:child.wait(timeout=8)
            except subprocess.TimeoutExpired:raise ValueError("owned_child_teardown_unproved") from None
    if ordinary(out).st_size+ordinary(err).st_size>output_limit:
        state="FUNCTIONAL_OUTPUT_BUDGET"
    return {"state":state,"exit":child.returncode},out,err

def wait_gate(gate, *, seconds=10):
    end=time.monotonic()+seconds
    while time.monotonic()<end:
        try:
            s=ordinary(gate)
            if s.st_size==10 and gate.read_bytes()==b"JOB_PROVED":
                return True
        except FileNotFoundError: pass
        time.sleep(.05)
    return False

def gated_child():
    if not disposable() or len(sys.argv)!=6 or sys.argv[1]!="--gated-child":
        raise SystemExit(79)
    gate,engine,package=(Path(s) for s in sys.argv[2:5])
    group=sys.argv[5]
    root=Path(os.environ["RUNNER_TEMP"])/("portable-175-qa-"+os.environ["GITHUB_RUN_ID"])
    if (group not in {"entrypoints","native-core","browser","documents-and-build","maintenance"} or
            package!=root/"Fresh \u4fbf\u643a Portable"/"Codex" or
            gate!=root/"monitor"/("functional-"+group)/"job-start.gate" or
            engine!=Path(os.environ["SystemRoot"])/"System32"/"WindowsPowerShell"/"v1.0"/"powershell.exe"):
        raise SystemExit(79)
    worker=package/"tests/run-native-group.ps1"
    ordinary(worker)
    if not wait_gate(gate):raise SystemExit(79)
    # Runs only after the containing trusted host controller proved Job
    # membership. No inherited proxy/secret env is admitted by that caller.
    ret=subprocess.run([str(engine),"-NoLogo","-NoProfile","-NonInteractive",
                        "-File",str(worker),"-Package",str(package),"-Group",group,"-FunctionalOnly"],
                        cwd=package,stdin=subprocess.DEVNULL,check=False)
    raise SystemExit(ret.returncode)

if __name__=="__main__":gated_child()
