"""Detached owned-scratch calibration. Uses synthetic Git only; never calls a product."""
from __future__ import annotations
import argparse,base64,contextlib as c,ctypes as C,hashlib,json,os,re,secrets,stat,subprocess,sys
from pathlib import Path
HERE=Path(__file__).resolve().parent
# Detached immutable dependency, verified by the readiness manifest before a future Windows stage.
sys.path.insert(0,str(HERE.parent/'portable-owned-cleanup-qa'))
sys.path.insert(0,str(HERE))
from owned_tree import Scratch,PosixFixture,Denied,PACK,component
from windows_handle_tree import Windows,FILE_READ_ATTRIBUTES,READ_CONTROL,SYNCHRONIZE,FILE_SHARE_READ

TARGET='652a565fd3f4d32d397346e4c71bb5b121ac950f022491b7fb063150c70631cb'
WINDOWS='WINDOWS_NATIVE'
LOCAL='LOCAL_POSIX_REAL_FILES'
LEGACY_STAGE=re.compile(r'[0-9]{1,22}\Z')
NONCE=re.compile(r'[a-f0-9]{24}\Z')
ROLES=('READONLY_GIT','SHARING','HARDLINK','REPLACEMENT','LEGACY_CHILD_WRAPPER')
V2=48472862707
TOY_PACK_SHA='d730020dd7307c3799973c43f41042debac41e38bc349a4830aad019304bc8ea'
ALLOWED_CHILD_ENV=set('PATH SYSTEMROOT WINDIR SYSTEMDRIVE COMSPEC PATHEXT OS TEMP TMP TMPDIR RUNNER_OS RUNNER_ARCH RUNNER_TEMP RUNNER_ENVIRONMENT RUNNER_TOOL_CACHE GITHUB_ACTIONS GITHUB_REPOSITORY GITHUB_REPOSITORY_ID GITHUB_REF GITHUB_SHA GITHUB_RUN_ID GITHUB_RUN_ATTEMPT GITHUB_EVENT_NAME HOME USERPROFILE APPDATA LOCALAPPDATA GIT_CONFIG_NOSYSTEM GIT_CONFIG_GLOBAL GIT_TERMINAL_PROMPT GIT_LFS_SKIP_SMUDGE GIT_OPTIONAL_LOCKS'.split())
MAX_OUTPUT=4096
OUTSIDE=b'protected same-volume fixture; no user data\n'
SCOPE={'candidate_opened':False,'target_for_later_batch':TARGET,'preserved_native_v2':V2,
       'product_acceptance':False,'release':False,'write_isolation':'NOT_PROVED',
       'pdf_previous_only':'ACTUAL_HOST_MSVCP140_DLL_IN_V2_NOT_A_PORTABLE_PASS'}
KNOWN={'BAD_CALIBRATION_MODE','BAD_SYNTHETIC_PARENT','LOCK_UNEXPECTEDLY_DELETED',
       'SHARING_FIXTURE_IDENTITY','HARDLINK_UNEXPECTEDLY_DELETED','HARDLINK_FIXTURE_IDENTITY',
       'REPLACEMENT_UNEXPECTEDLY_DELETED','REPLACEMENT_KEPT_ORIGINAL','NEGATIVE_RESULT_MISMATCH',
       'GIT_PACK_WITNESS','GIT_EXECUTABLE_NOT_PINNED_OR_MISSING','GIT_SYNTHETIC_STEP_FAILED',
       'GIT_SYNTHETIC_EXEC_LIMIT','UNBOUND_OR_ALREADY_EXISTING_STAGE','STAGING_WRAPPER_INTEGRITY',
       'OUTER_SENTINEL_CHANGED','FIXTURE_ROOT_ABSENCE','SYNTHETIC_READONLY_WITNESS',
       'CHILD_STOCK_PYTHON_FIXTURE_FAILED','WINDOWS_ACCESS_DENIED','WINDOWS_SHARING_VIOLATION',
       'OUTER_BORROWED_ANCHOR_MISMATCH','UNSAFE_CHILD_ENVIRONMENT','STOCK_PYTHON_HELD_PATH_SHARING_REFUSED',
       'STOCK_PYTHON_HELD_PATH_CANONICALIZATION_REFUSED',
       'WINDOWS_LOCK_VIOLATION','WINDOWS_API_NOT_SUPPORTED','WINDOWS_NOT_SUPPORTED','WINDOWS_UNKNOWN_IO_ERROR',
       'WINDOWS_DELETE_PENDING','STOCK_NATIVE_AMD64_PYTHON_31210_REQUIRED','UNOWNED_OR_REDIRECTED','READONLY_NOT_OWNED_GIT_PACK_CLASS',
       'ROOT_NAME_REBOUND','ENTRIES_UNVERIFIED','NATIVE_WINDOWS_X64_ABI_REQUIRED'}

def need(ok, tag):
    if not ok:raise Denied(tag)

def random_role():
    return 'qa-owned-'+secrets.token_hex(12)

class BoundScratch(Scratch):
    def __init__(self,backend,parent,token):
        self.path=Path(parent)/token
        super().__init__(backend,parent,token)

class BorrowAnchor:
    """The outer Windows directory already has DELETE rights and denies delete sharing."""
    def __init__(self,backend,lease):
        self.backend=backend
        self.lease=lease
    def __getattr__(self,key):
        return getattr(self.backend,key)
    def anchor(self,path):
        lease=self.lease
        need(Path(path)==lease.path and lease.b.lookup(lease.anchor,lease.token)==lease.entry and
             lease.b.meta(lease.handle).key==lease.entry.key,'OUTER_BORROWED_ANCHOR_MISMATCH')
        return c.nullcontext(lease.handle)

def system_env():
    if os.name=='nt':
        e=os.environ
        return {k:e[k] for k in ('SYSTEMROOT','WINDIR','SYSTEMDRIVE','COMSPEC','PATHEXT','PATH') if k in e}
    return {'PATH':os.environ.get('PATH','/usr/bin:/bin')}

def native_amd64(process_machine,native_machine):
    # IMAGE_FILE_MACHINE_UNKNOWN says this is not an emulated guest process.
    return (process_machine,native_machine)==(0,0x8664)

def require_native_interpreter(backend):
    tag='STOCK_NATIVE_AMD64_PYTHON_31210_REQUIRED'
    need(sys.platform=='win32' and sys.implementation.name=='cpython'
         and sys.version_info[:3]==(3,12,10) and C.sizeof(C.c_void_p)==8,tag)
    k=C.WinDLL('kernel32.dll',winmode=0x800,use_last_error=True)
    p,n=C.c_uint16(),C.c_uint16()
    fn=k.IsWow64Process2
    fn.argtypes=(C.c_void_p,C.POINTER(C.c_uint16),C.POINTER(C.c_uint16))
    fn.restype=C.c_int
    need(fn(backend.f['current'](),C.byref(p),C.byref(n)) and native_amd64(p.value,n.value),tag)

def command(args,folder,env,error):
    # Commands are fixed, no package shell entry/no third-party files or credentials.
    try:
        p=subprocess.run(args,cwd=folder,env=env,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE,timeout=15,check=False)
    except (OSError,subprocess.TimeoutExpired) as x:
        raise Denied(error) from x
    need(len(p.stdout)+len(p.stderr)<=32768 and p.returncode==0,error)
    return p.stdout

def git_fixture(repo):
    # Real bytes produced by Git 2.56.1 and checked by git verify-pack (blob, commit, tree).
    # No Git executable (nor download or shell) is needed in the clean Windows fixture.
    p=HERE/'toy-pack.json'
    need(p.is_file() and not p.is_symlink() and p.stat().st_size==2543,'GIT_PACK_WITNESS')
    raw=p.read_bytes()
    need(hashlib.sha256(raw).hexdigest()==TOY_PACK_SHA,'GIT_PACK_WITNESS')
    doc=json.loads(raw)
    need(doc['synthetic'] is True and doc['v']==1 and doc['producer']=='git version 2.56.1' and
         doc['verified_git_object_types']==['blob','commit','tree'],'GIT_PACK_WITNESS')
    pack=repo/'.git'/'objects'/'pack'
    records=doc['packed']
    need(len(records)==3 and all(PACK.fullmatch(name) for name in records) and
         {Path(n).suffix for n in records}=={'.pack','.idx','.rev'} and
         len({Path(n).stem for n in records})==1,'GIT_PACK_WITNESS')
    pack.mkdir(parents=True,exist_ok=False)
    out=[]
    for name,record in sorted(records.items()):
        b=base64.b64decode(record['body'],validate=True)
        need(1<=len(b)==record['size']<=4096 and hashlib.sha256(b).hexdigest()==record['sha256'],
             'GIT_PACK_WITNESS')
        dst=pack/name
        with dst.open('xb') as f:f.write(b)
        out.append(dst)
    return out

def held_meta(lease, rel, links=1):
    # Trust only the held root, each exact child FileID and the current handle attributes.
    from owned_tree import inspect
    with c.ExitStack() as held:
        h=lease.handle
        meta=lease.b.meta(h)
        for idx,part in enumerate(rel):
            entry=lease.b.lookup(h,component(part))
            need(entry is not None,'ENTRIES_UNVERIFIED')
            h=held.enter_context(lease.b.open(h,entry))
            if idx==len(rel)-1 and links!=1:
                meta=lease.b.meta(h)
                need(meta.key==entry.key and meta.key[0]==lease.parent_key[0] and meta.regular
                     and meta.owner_ok and not meta.reparse and meta.links==links
                     and not meta.delete_pending,'HARDLINK_FIXTURE_IDENTITY')
            else:
                meta=inspect(lease.b,h,entry,lease.parent_key)
        return meta

def readonly_case(b,parent):
    root=parent/random_role()
    with BoundScratch(b,parent,root.name) as lease:
        packs=git_fixture(root/'portable-175-qa-100018'/'source')
        rel=[tuple(f.relative_to(root).parts) for f in packs]
        prior=[held_meta(lease,r) for r in rel]
        for f,m in zip(packs,prior):
            if not m.read_only:
                need(m.owner_ok and m.links==1 and m.regular and not m.reparse,'GIT_PACK_WITNESS')
                # This marks only a freshly generated toy fixture, outside the cleanup routine.
                f.chmod(stat.S_IREAD)
        pinned=[held_meta(lease,r) for r in rel]
        need(all(x.read_only and x.owner_ok and x.links==1 and x.key==y.key
                 for x,y in zip(pinned,prior)),'SYNTHETIC_READONLY_WITNESS')
        result=lease.remove()
        need(result['root_absent'] and result['read_only_pack_entries']==3,'FIXTURE_ROOT_ABSENCE')
    return {'result':'READONLY_GIT_PACKS_REMOVED','actual_git_pack_total':3,
            'readonly_before_fixture_mark':sum(x.read_only for x in prior),
            'synthetic_marked':sum(not x.read_only for x in prior),'approved_dispositions':3,'absent':True,
            'git_origin':'SEALED_REAL_GIT_PACK_BYTES'}

def wants_denial(f,*tags):
    try: f()
    except Denied as exc:
        need(str(exc) in tags,'NEGATIVE_RESULT_MISMATCH')
        return
    raise Denied('NEGATIVE_RESULT_MISMATCH')

def sharing_case(b,parent,mode):
    if mode!=WINDOWS:
        # Not equivalent: POSIX advisory locks do not refuse unlink. Do not simulate a pass.
        return {'result':'WINDOWS_SHARE_MODE_NOT_RUN','native_only':True}
    root=parent/random_role()
    with BoundScratch(b,parent,root.name) as lease:
        f=root/'known-share-lock.bin'
        f.write_bytes(b'known sharing-mode witness')
        m=held_meta(lease,(f.name,))
        # FILE_READ_DATA included; metadata-only opens do not prove sharing enforcement.
        with b.relative(lease.handle,f.name,1|FILE_READ_ATTRIBUTES|READ_CONTROL|SYNCHRONIZE,FILE_SHARE_READ) as handle:
            need(b.meta(handle).key==m.key,'SHARING_FIXTURE_IDENTITY')
            wants_denial(lease.remove,'WINDOWS_SHARING_VIOLATION')
            need(b.meta(handle).key==m.key and f.read_bytes()==b'known sharing-mode witness','SHARING_FIXTURE_IDENTITY')
        need(lease.remove()['root_absent'],'FIXTURE_ROOT_ABSENCE')
    return {'result':'EXACT_WINDOWS_SHARING_VIOLATION','same_file_while_locked':True,'absent_after_unlock':True}

def hardlink_case(b,parent,sentinel,outer_lease):
    root=parent/random_role()
    with BoundScratch(b,parent,root.name) as lease:
        f=root/'a-would-delete-on-unguarded-cleanup'
        f.write_bytes(b'legitimate leaf')
        link=root/'z-known-hardlink'
        os.link(sentinel,link)
        original=held_meta(outer_lease,(sentinel.name,),links=2)
        need(original.key==held_meta(lease,(link.name,),links=2).key,'HARDLINK_FIXTURE_IDENTITY')
        wants_denial(lease.remove,'NONREGULAR_OR_HARDLINK')
        need(f.read_bytes()==b'legitimate leaf' and
             held_meta(lease,(link.name,),links=2).key==original.key and
             sentinel.read_bytes()==OUTSIDE,'HARDLINK_FIXTURE_IDENTITY')
        # Remove this exact self-created hardlink after the negative proof, not via the control.
        link.unlink()
        need(lease.remove()['root_absent'],'FIXTURE_ROOT_ABSENCE')
    return {'result':'ACTUAL_HARDLINK_REFUSED_BEFORE_REMOVALS','protected_sentinel_unchanged':True,
            'absent_after_fixture_reset':True}

class ReplaceOne:
    def __init__(self,backend,root):
        self.backend=backend
        self.root=root
        self.done=False
    def __getattr__(self,key):
        return getattr(self.backend,key)
    @c.contextmanager
    def open(self,parent,e):
        if e.name=='z-exact-fileid-replacement.bin' and not self.done:
            self.done=True
            old=self.root/e.name
            saved=self.root/'surviving-original.bin'
            need(not os.path.lexists(saved),'REPLACEMENT_KEPT_ORIGINAL')
            old.rename(saved)
            fd=os.open(old,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600)
            try: os.write(fd,b'actual replacement leaf')
            finally: os.close(fd)
        with self.backend.open(parent,e) as target: yield target

def replacement_case(b,parent,mode):
    root=parent/random_role()
    p=ReplaceOne(b,root)
    with BoundScratch(p,parent,root.name) as lease:
        f=root/'z-exact-fileid-replacement.bin'
        f.write_bytes(b'original owned leaf')
        old=held_meta(bare_lease(lease,b),(f.name,))
        wants_denial(lease.remove,'ENTRY_IDENTITY_CHANGED')
        prior=root/'surviving-original.bin'
        need(f.read_bytes()==b'actual replacement leaf' and prior.read_bytes()==b'original owned leaf' and
             held_meta(bare_lease(lease,b),(prior.name,)).key==old.key and
             held_meta(bare_lease(lease,b),(f.name,)).key!=old.key,'REPLACEMENT_KEPT_ORIGINAL')
        need(lease.remove()['root_absent'],'FIXTURE_ROOT_ABSENCE')
    return {'result':'ACTUAL_FILE_ID_CHANGE_REFUSED','original_and_replacement_untouched':True,
            'fixture_absence_after_reset':True}

def bare_lease(lease,backend):
    from types import SimpleNamespace
    return SimpleNamespace(b=backend,handle=lease.handle,parent_key=lease.parent_key)

def legacy_child_scope(lease,run_id,env):
    """Bind only the unchanged legacy helper's child variables; no process launch."""
    need(isinstance(lease,BoundScratch),'UNBOUND_OR_ALREADY_EXISTING_STAGE')
    wrapper=lease.path
    # Keep the Windows ceiling exact. The local /workspace private test path is longer;
    # it must only prove OS-independent semantics, not Windows length readiness.
    cap=120 if lease.b.windows else 240
    try:
        resolved=wrapper.resolve(strict=True)
    except OSError as exc:
        raise Denied('STOCK_PYTHON_HELD_PATH_SHARING_REFUSED' if getattr(exc,'winerror',None)==32 else
                     'STOCK_PYTHON_HELD_PATH_CANONICALIZATION_REFUSED') from exc
    need(lease.token==wrapper.name and resolved==wrapper and
         LEGACY_STAGE.fullmatch(run_id) and len(str(wrapper).encode('utf-16-le'))//2<=cap,
         'UNBOUND_OR_ALREADY_EXISTING_STAGE')
    dirname='portable-175-qa-'+run_id
    stage=wrapper/dirname
    need(lease.b.lookup(lease.anchor,lease.token)==lease.entry and lease.b.lookup(lease.handle,dirname) is None
         and not os.path.lexists(stage),'UNBOUND_OR_ALREADY_EXISTING_STAGE')
    need(isinstance(env,dict) and len(env)==len({k.upper() for k in env}) and
         all(k.upper() in ALLOWED_CHILD_ENV and isinstance(v,str) and len(v)<32767
             for k,v in env.items()),'UNSAFE_CHILD_ENVIRONMENT')
    child={k:v for k,v in env.items() if k.upper() not in {'RUNNER_TEMP','GITHUB_RUN_ID','TMP','TEMP','TMPDIR'}}
    child.update(RUNNER_TEMP=str(wrapper),GITHUB_RUN_ID=run_id,TEMP=str(wrapper),TMP=str(wrapper),TMPDIR=str(wrapper))
    return stage,child

WRAPPER_CHILD='''import os,pathlib,sys
w=pathlib.Path(os.environ["RUNNER_TEMP"]).resolve(strict=True)
i=os.environ["GITHUB_RUN_ID"]
p=pathlib.Path(sys.argv[1])
if not i.isdecimal() or p!=w/("portable-175-qa-"+i) or p.exists(): raise SystemExit(7)
p.mkdir(exist_ok=False)
(p/"known-child-output").write_bytes(b"scoped legacy legacy-shape synthetic child")
print("OWNED_SCOPE_SYNTHETIC_CHILD_COMPLETE")
'''

def wrapper_case(b,parent):
    root=parent/random_role()
    with BoundScratch(b,parent,root.name) as lease:
        e=system_env()
        stage,child=legacy_child_scope(lease,'100019',e)
        out=command([sys.executable,'-I','-B','-c',WRAPPER_CHILD,str(stage)],root,child,
                    'CHILD_STOCK_PYTHON_FIXTURE_FAILED')
        need(b'OWNED_SCOPE_SYNTHETIC_CHILD_COMPLETE' in out and
             (stage/'known-child-output').read_bytes()==b'scoped legacy legacy-shape synthetic child' and
             held_meta(lease,(stage.name,'known-child-output')).owner_ok,'STAGING_WRAPPER_INTEGRITY')
        wants_denial(lambda:legacy_child_scope(lease,'100019',e),'UNBOUND_OR_ALREADY_EXISTING_STAGE')
        need(lease.remove()['root_absent'],'FIXTURE_ROOT_ABSENCE')
    return {'result':'REAL_CHILD_ROLE_AND_ISOLATED_TEMP_VERIFIED','existing_stage_refused':True,'absent_after_exit':True}

def calibration(parent,mode):
    parent=Path(parent)
    need(mode==(WINDOWS if os.name=='nt' else LOCAL) and parent.is_absolute() and
         parent.resolve(strict=True)==parent,'BAD_CALIBRATION_MODE')
    token=random_role()
    root=parent/token
    cases={}
    expected=(('READONLY_GIT',lambda:readonly_case(scoped,root)),
              ('SHARING',lambda:sharing_case(scoped,root,mode)),
              ('HARDLINK',lambda:hardlink_case(scoped,root,sentinel,session)),
              ('REPLACEMENT',lambda:replacement_case(scoped,root,mode)),
              ('LEGACY_CHILD_WRAPPER',lambda:wrapper_case(scoped,root)))
    active='OUTER_ROOT'
    outer='NOT_PROVED'
    try:
        b=Windows() if mode==WINDOWS else PosixFixture()
        if mode==WINDOWS:require_native_interpreter(b)
        with BoundScratch(b,parent,token) as session:
            scoped=BorrowAnchor(b,session)
            sentinel=root/'protected-synthetic-sentinel'
            sentinel.write_bytes(OUTSIDE)
            for active,f in expected:
                cases[active]=f()
                need(sentinel.read_bytes()==OUTSIDE,'OUTER_SENTINEL_CHANGED')
            active='OUTER_CLEANUP'
            need(session.remove()['root_absent'],'FIXTURE_ROOT_ABSENCE')
            outer='PROVED_ABSENT'
    except Exception as exc:
        tag=str(exc) if isinstance(exc,Denied) and str(exc) in KNOWN else 'CALIBRATION_CONTROL_OR_OS_ERROR'
        # Failed root is never reported absent based on scope or a failure-path fallback.
        return {'v':1,'mode':mode,'nonce':token.removeprefix('qa-owned-'),'cases':cases,
                'state':'REFUSED','failed_stage':active,'reason':tag,'outer_cleanup':outer,'scope':SCOPE.copy()}
    return {'v':1,'mode':mode,'nonce':token.removeprefix('qa-owned-'),'cases':cases,
            'state':'CALIBRATION_ONLY','outer_cleanup':outer,'scope':SCOPE.copy()}

def main():
    p=argparse.ArgumentParser()
    p.add_argument('--parent',type=Path,required=True)
    p.add_argument('--mode',choices=(WINDOWS,LOCAL),required=True)
    args=p.parse_args()
    try:
        from batch_gate import execute_preflight
        row,result,_=execute_preflight(args.parent,args.mode)
        raw=json.dumps(row,ensure_ascii=True,sort_keys=True,separators=(',',':'))
        need(len(raw)<=MAX_OUTPUT,'ENTRIES_UNVERIFIED')
        print('PORTABLE_OWNED_CLEANUP_V1='+raw,flush=True)
        return 0 if result['calibration_pass'] else (4 if result['state']=='LOCAL_ONLY' else 5)
    except Exception:
        print('PORTABLE_OWNED_CLEANUP_REJECTED_BEFORE_VALID_RECEIPT',flush=True)
        return 3

if __name__=='__main__': raise SystemExit(main())
