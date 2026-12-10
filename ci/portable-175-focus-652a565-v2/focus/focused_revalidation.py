"""Internal, source-only Portable 0.175 exact archive Windows diagnostics."""
from __future__ import annotations
import argparse, ctypes, hashlib, json, os, re, runpy, shutil, stat, subprocess, sys, tempfile, threading, time
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED, BadZipFile

HERE=Path(__file__).resolve().parent
MANIFEST_PIN='ca305f00b977d98234849683d178f85be9686607700dbb60d88fa493219be7d8'
ARCHIVE_PIN='652a565fd3f4d32d397346e4c71bb5b121ac950f022491b7fb063150c70631cb'
MEMBER_PIN='c0781d85294452e3c5e8cd6fa2f25e89d0fb3e8c52b3ab65861099f239887618'
CANDIDATE='af1f99bab9b097814fc5320cf90675f64341520f'
COUNT=9138
TOTAL=1_333_484_511
LARGEST=378_520_880
CAPSULE='exact-one-member-delta.json'
RESTORE='restore_exact_zip.py'
EXCELTEST='test_excel_external_link_guard.py'
PDFTEST='windows_pdf_runtime_probe.py'
IDENTITY='owned_identity.py'
PYWIN='tool/python/python.exe'
PERMITTED={
 CAPSULE:'404e38040c5bb58136aa87a1f9818e43fe7e86829ab6e6d1b894fbfe194b0062',
 RESTORE:'5276761b6699b6a83e86afc544e0f3d41f271d12072ef55f30a1f5c315f87b67',
 EXCELTEST:'4841deffd5c10e0a7b21dfbb8351e75592256ae924633d19d6cb9766800ad71e',
 PDFTEST:'6a8fa1fb0a0cb6a97085bfc416c22745d5a5b667c7535c1ffc1ed60e9d1b60b8',
 IDENTITY:'599d40c1faf29af8722f33075b47737c6d67ad5ca88ef0e7507907c34b6853c4',
}
F2FS={
 'tool/android/platform-tools/make_f2fs.exe':'a1d8e18474636972e4ebaf2617ac17c880e76642fad7fa3e51ae5cd3c1fe5d17',
 'tool/android/platform-tools/make_f2fs_casefold.exe':'9ac076516c2a1f620df24e148660becf3e7d4102b46ddda66970d35c59db2962',
}
INTEXCEL='home/skills/xlsx/scripts/recalc.py'
EXCEL_BYTES='b3ad32604d8d78cb43225a2012d69b53d0b449c35ab0b3a6e63a9f0a2b9ae714'
PYTHON_BYTES='d718435b892db4ad5b547d12fec61be7baa7faf7a58d857ea58053be24c7a000'
F2FS_MARKER='F2FS-tools: mkfs.f2fs Ver: 1.16.0 (2023-04-11)'
PDF_ROLES={'msvcp140.dll','python3.dll','python314.dll','vcruntime140.dll','vcruntime140_1.dll','_extra.pyd','_mupdf.pyd','mupdfcpp64.dll'}
PDF_STATES={'MISSING','MULTIPLE','EXACT_PACKAGE_PATH','HOST_OR_OTHER_PATH'}
WINDOWS_NAME=re.compile(r'(?i)(?:CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³])(?:\..*)?\Z')
BAD_NAME=re.compile(r'[\x00-\x1f\x7f\\:*?"<>|]')
DIGEST=re.compile(r'[0-9a-f]{64}\Z')
BOOT_EXCEL=r"""
import json,os,runpy,sys,unittest
from pathlib import Path
pkg=Path(sys.argv[1]).resolve(strict=True)
mode=sys.argv[2]
exe=Path(sys.executable).resolve(strict=True)
def norm(p):return os.path.normcase(str(p))
if mode=='native':
    if os.name!='nt' or sys.version_info[:2]!=(3,14) or norm(exe)!=norm(pkg/'tool/python/python.exe'):
        raise RuntimeError("not exact bundled Windows interpreter")
else:
    if os.name!='posix' or mode!='linux-fixture' or norm(exe)==norm(pkg/'tool/python/python.exe'):
        raise RuntimeError("not the isolated Linux contract")
if not sys.flags.isolated or not sys.dont_write_bytecode:raise RuntimeError("process isolation missing")
site=pkg/'tool/python/Lib/site-packages'
sys.path.insert(0,str(site))
import openpyxl,et_xmlfile
for module in [openpyxl,et_xmlfile]:
    if not Path(module.__file__).resolve(strict=True).is_relative_to(site):raise RuntimeError("host module")
test=runpy.run_path(str(pkg/'tests/test_excel_external_link_guard.py'),run_name='exact_qa_suite')
suite=unittest.defaultTestLoader.loadTestsFromTestCase(test['ExcelExternalLinkGuardTests'])
if suite.countTestCases()!=5:raise RuntimeError("scope no longer exact")
result=unittest.TextTestRunner(stream=sys.stderr,verbosity=1).run(suite)
ok=result.wasSuccessful() and not result.skipped and not result.expectedFailures and not result.unexpectedSuccesses
print(json.dumps(dict(tests_run=result.testsRun,clean=bool(ok),verified_package_import_paths=True,
    interpreter=('BUNDLED_WINDOWS_PYTHON_314' if mode=='native' else 'ISOLATED_LINUX_PYTHON')),sort_keys=True))
raise SystemExit(0 if ok else 1)
"""

class Refuse(ValueError):pass

def need(condition,code):
    if not condition:raise Refuse(code)

def identity_api():
    p=HERE/IDENTITY
    raw=p.read_bytes()
    need(len(raw)<4096 and hashlib.sha256(raw).hexdigest()==PERMITTED[IDENTITY],'IDENTITY_HELPER_PIN')
    return runpy.run_path(str(p))

IDENTITY_API=identity_api()

def sha(path):
    with path.open('rb') as f:return IDENTITY_API['hash_same_handle'](f)

def strict_json(raw):
    def unique(pairs):
        doc={}
        for k,v in pairs:
            need(k not in doc,'DUPLICATE_JSON_KEY')
            doc[k]=v
        return doc
    return json.loads(raw,object_pairs_hook=unique)

def ordinary(path,directory=False):
    p=path.absolute()
    need(p.resolve(strict=True)==p,'LINK_OR_NONCANONICAL_PATH')
    for node in (*reversed(p.parents),p):
        s=node.lstat()
        need(not getattr(s,'st_file_attributes',0)&0x400,'REPARSE_POINT')
        if node!=p or directory:need(stat.S_ISDIR(s.st_mode),'EXPECTED_ORDINARY_DIRECTORY')
        else:
            need(stat.S_ISREG(s.st_mode),'EXPECTED_REGULAR_FILE')
            with p.open('rb') as fh:IDENTITY_API['identity'](fh)
    return p

def input_bytes(path,pin,maxbytes):
    p=ordinary(path)
    n=p.stat().st_size
    need(0<n<=maxbytes,'CONTROL_INPUT_CAP')
    with p.open('rb') as f:
        data=f.read(maxbytes+1)
    need(n==len(data) and hashlib.sha256(data).hexdigest()==pin,'CONTROL_INPUT_DIGEST')
    return data

def safe_parts(name):
    need(isinstance(name,str) and 1<=len(name)<=160 and not BAD_NAME.search(name),'MEMBER_NAME')
    parts=name.split('/')
    need(all(p and p not in {'.','..'} and not p.endswith((' ','.')) and not WINDOWS_NAME.fullmatch(p)
             and len(p)<=120 for p in parts),'MEMBER_COMPONENT')
    return parts

def manifest(path):
    raw=input_bytes(path,MANIFEST_PIN,2*1024*1024)
    doc=strict_json(raw)
    need(doc['source_commit']==CANDIDATE and doc['codex_version']=='0.175.0' and doc['file_count']==COUNT,
         'MANIFEST_HEADER')
    files=doc['files']
    need(len(files)==COUNT and sum(x['size'] for x in files.values())==TOTAL and doc['uncompressed_bytes']==TOTAL,
         'MANIFEST_TOTAL')
    enc=json.dumps(files,ensure_ascii=True,sort_keys=True,separators=(',',':')).encode('ascii')
    need(hashlib.sha256(enc).hexdigest()==MEMBER_PIN,'PRIVATE_MEMBER_MAP')
    aliases={}
    for n,tag in files.items():
        p=safe_parts(n)
        need(set(tag)=={'size','sha256'} and type(tag['size']) is int and 0<=tag['size']<=LARGEST
             and bool(DIGEST.fullmatch(tag['sha256'])),'MANIFEST_MEMBER_ROW')
        for i in range(1,len(p)+1):
            prefix='/'.join(p[:i])
            norm=prefix.casefold()
            need(aliases.setdefault(norm,prefix)==prefix,'WINDOWS_CASE_ALIAS')
            if i<len(p):need(prefix not in files,'FILE_AS_DIRECTORY')
    need(files[INTEXCEL]['sha256']==EXCEL_BYTES and files[PYWIN]['sha256']==PYTHON_BYTES
         and all(files[p]['sha256']==h for p,h in F2FS.items()),'EXPECTED_NATIVE_PROBES')
    need(not any(n.rsplit('/',1)[-1].casefold()=='msvcp140.dll' for n in files),'BASELINE_MUST_NOT_CONTAIN_MSVCP')
    return files

def hash_open(f):
    f.seek(0)
    return hashlib.file_digest(f,'sha256').hexdigest()

def extract(archive,out,files):
    ordinary(archive)
    out.mkdir(mode=0o700)
    seen=set()
    with archive.open('rb') as stream:
        start=IDENTITY_API['identity'](stream)
        need(start[2]==543309819 and hash_open(stream)==ARCHIVE_PIN,'EXACT_SUCCESSOR_ARCHIVE')
        with ZipFile(stream,'r') as z:
            infos=z.infolist()
            need(len(infos)==COUNT and not z.comment,'ZIP_SCOPE')
            for item in infos:
                n=item.filename
                need(n.startswith('Codex/') and not item.is_dir(),'ZIP_SINGLE_ROOT')
                rel=n.removeprefix('Codex/')
                parts=safe_parts(rel)
                need(rel in files and rel not in seen,'ZIP_ENTRY_SCOPE')
                v=files[rel]
                need(item.file_size==v['size'] and item.compress_type==ZIP_DEFLATED and
                     not(item.flag_bits&~0x800) and item.create_system==3 and stat.S_ISREG(item.external_attr>>16),
                     'ZIP_ENTRY_METADATA')
                path=out.joinpath(*parts)
                if os.name=='nt':
                    need(len(str(path).encode('utf-16-le'))//2<240,'WINDOWS_STAGE_PATH_LIMIT')
                path.parent.mkdir(parents=True,exist_ok=True)
                ordinary(path.parent,directory=True)
                h=hashlib.sha256()
                nbytes=0
                with z.open(item) as src, path.open('xb') as dst:
                    for block in iter(lambda:src.read(1024*1024),b''):
                        nbytes+=len(block)
                        need(nbytes<=v['size'],'ARCHIVE_EXPANDED_LIMIT')
                        h.update(block)
                        dst.write(block)
                need(nbytes==v['size'] and h.hexdigest()==v['sha256'],'ARCHIVE_MEMBER_DIGEST')
                seen.add(rel)
        end=IDENTITY_API['identity'](stream)
        need(start==end and hash_open(stream)==ARCHIVE_PIN,
             'ARCHIVE_CHANGED_DURING_EXTRACT')
    need(seen==files.keys(),'EXTRACT_COMPLETE')
    return len(seen)

def windows():
    need(os.name=='nt' and ctypes.sizeof(ctypes.c_void_p)==8,'NATIVE_WINDOWS_X64_REQUIRED')
    system=ctypes.WinDLL('kernel32.dll',winmode=0x800,use_last_error=True)
    system.GetCurrentProcess.argtypes=()
    system.GetCurrentProcess.restype=ctypes.c_void_p
    system.IsWow64Process2.argtypes=(ctypes.c_void_p,ctypes.POINTER(ctypes.c_ushort),ctypes.POINTER(ctypes.c_ushort))
    system.IsWow64Process2.restype=ctypes.c_int
    proc=ctypes.c_ushort()
    native=ctypes.c_ushort()
    need(system.IsWow64Process2(system.GetCurrentProcess(),ctypes.byref(proc),ctypes.byref(native)) and
         (proc.value,native.value)==(0,0x8664),'NATIVE_WINDOWS_X64_REQUIRED')
    system.GetWindowsDirectoryW.argtypes=(ctypes.c_wchar_p,ctypes.c_uint)
    system.GetWindowsDirectoryW.restype=ctypes.c_uint
    text=ctypes.create_unicode_buffer(32768)
    count=system.GetWindowsDirectoryW(text,len(text))
    need(2<count<len(text),'SYSTEM_ROOT_RECEIPT')
    return ordinary(Path(text.value),directory=True)

def staging_environment(root, fixture, sysroot):
    env={'LANG':'C.UTF-8','HOME':str(fixture/'profile'),'USERPROFILE':str(fixture/'profile'),
         'APPDATA':str(fixture/'roaming'),'LOCALAPPDATA':str(fixture/'local'),
         'PROGRAMDATA':str(fixture/'program'), 'TMPDIR':str(fixture/'temp'),'TEMP':str(fixture/'temp'),
         'TMP':str(fixture/'temp'),'XDG_CONFIG_HOME':str(fixture/'config'),
         'XDG_CACHE_HOME':str(fixture/'cache'), 'XDG_DATA_HOME':str(fixture/'data'),
         'PYTHONDONTWRITEBYTECODE':'1','PATH':str(root/'tool/python')}
    if sysroot is not None:
        env.update({'SystemRoot':str(sysroot),'WINDIR':str(sysroot),
                    'PATH':os.pathsep.join([str(root/'tool/python'),str(sysroot/'System32'),str(sysroot)])})
    for p in ['profile','roaming','local','program','temp','config','cache','data']:
        (fixture/p).mkdir(mode=0o700)
    # Exclude inherited PATH, creds, proxy, DISPLAY, registry/profile and shell overrides.
    return env

def control_input(name):
    return input_bytes(HERE/name,PERMITTED[name],64*1024)

def write_control(directory,name):
    data=control_input(name)
    dst=directory/name
    with dst.open('xb') as f:f.write(data)
    return dst

class ChildAbort(RuntimeError):pass

def bounded(argv, cwd, env, timeout):
    """Run only direct process; bounded output; no claim entire process tree was monitored."""
    need(0<timeout<=60 and len(argv)<=12 and Path(argv[0]).is_absolute(),'CHILD_BOUND')
    try:
        opts={'creationflags':subprocess.CREATE_NO_WINDOW} if os.name=='nt' else {}
        p=subprocess.Popen([str(x) for x in argv],cwd=cwd,env=env,shell=False,
                           stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,**opts)
    except OSError as exc:
        code=getattr(exc,'winerror',None)
        raise ChildAbort({193:'UNSUPPORTED_PE_OR_WOW64',216:'UNSUPPORTED_PE_OR_WOW64'}.get(code,'PROCESS_START_FAILED')) from None
    cap=16384
    stop=threading.Event()
    error=threading.Event()
    buffers=[bytearray(),bytearray()]
    def monitor(stream,buf):
        try:
            while block:=stream.read1(1024):
                left=cap-len(buf)
                buf.extend(block[:left])
                if len(block)>left:
                    stop.set()
                    return
        except (OSError,ValueError):
            error.set()
    threads=[threading.Thread(target=monitor,args=(pipe,buf),daemon=True)
             for pipe,buf in zip([p.stdout,p.stderr],buffers,strict=True)]
    for thread in threads:thread.start()
    reason=None
    try:
        ends=time.monotonic()+timeout
        while p.poll() is None and time.monotonic()<ends and not (stop.is_set() or error.is_set()):
            time.sleep(.025)
        if p.poll() is None:
            reason='OUTPUT_BOUND_EXCEEDED' if stop.is_set() else ('PROCESS_IO_ERROR' if error.is_set() else 'PROCESS_TIMEOUT')
            p.terminate()
            try:p.wait(timeout=2)
            except subprocess.TimeoutExpired:p.kill();p.wait(timeout=2)
        for thread in threads:thread.join(timeout=2)
        if any(t.is_alive() for t in threads):raise ChildAbort('PIPE_DRAIN_UNVERIFIED')
        if stop.is_set():raise ChildAbort('OUTPUT_BOUND_EXCEEDED')
        if reason is not None:raise ChildAbort(reason)
        if error.is_set():raise ChildAbort('PROCESS_IO_ERROR')
        return p.returncode,*[bytes(x) for x in buffers]
    finally:
        if p.poll() is None:p.kill()
        # Avoid a buffered-close lock owned by a monitoring thread on incomplete pipes.
        for pipe,thread in zip([p.stdout,p.stderr],threads,strict=True):
            if not thread.is_alive():pipe.close()

def linux_excel_stage(root,owned,files):
    # Genuine archivable pure Python subset. The full original was verified first;
    # Windows-only NumPy cannot legally load in this Linux smoke and is NOT mocked.
    dep='tool/python/Lib/site-packages/'
    essential={INTEXCEL,'home/skills/xlsx/scripts/office/soffice.py',
               'home/skills/xlsx/scripts/office/helpers/__init__.py'}
    names={n for n in files if n in essential or
           n.startswith((dep+'openpyxl/',dep+'et_xmlfile/')) and n.endswith('.py')}
    need(essential<=names and len(names)==196,'LINUX_PURE_FIXTURE_SCOPE')
    stage=owned/'Pure Excel from verified ZIP'
    stage.mkdir(mode=0o700)
    for name in sorted(names):
        inp=ordinary(root/name)
        data=inp.read_bytes()
        need(len(data)==files[name]['size'] and hashlib.sha256(data).hexdigest()==files[name]['sha256'],'EXCEL_FIXTURE_MEMBER_CHANGED')
        target=stage/name
        target.parent.mkdir(parents=True,exist_ok=True)
        with target.open('xb') as f:f.write(data)
    return stage

def run_excel(root,fixture,env,exe,native):
    tests=root/'tests'
    tests.mkdir(mode=0o700)
    write_control(tests,EXCELTEST)
    for rel,pin in [(INTEXCEL,EXCEL_BYTES)]+([(PYWIN,PYTHON_BYTES)] if native else []):
        need(sha(ordinary(root/rel))==pin,'EXCEL_INPUT_CHANGED')
    rc,out,err=bounded([exe,'-I','-B','-S','-c',BOOT_EXCEL,root,'native' if native else 'linux-fixture'],
                       fixture,env,50)
    need(rc==0 and bool(out),'EXCEL_CHILD_REFUSED')
    data=strict_json(out)
    need(data=={'tests_run':5,'clean':True,'verified_package_import_paths':True,
               'interpreter':'BUNDLED_WINDOWS_PYTHON_314' if native else 'ISOLATED_LINUX_PYTHON'}
         and rc==0 and b'Ran 5 tests' in err,'EXCEL_FIVE_TEST_CONTRACT')
    return {**data,'status':'NATIVE_FUNCTIONAL_PASS' if native else 'LINUX_FUNCTIONAL_PASS_ONLY',
            'libreoffice':'NOT_RUN'}

def run_f2fs(root,fixture,env,rel,pin):
    binary=ordinary(root/rel)
    need(sha(binary)==pin and binary.stat().st_size==473752,'F2FS_INPUT_CHANGED')
    rc,out,err=bounded([binary,'-V'],fixture,env,12)
    need(rc==0 and out.decode('ascii').strip()==F2FS_MARKER and not err.strip(),'F2FS_EXACT_VERSION_RECEIPT')
    return {'status':'NATIVE_VERSION_PASS_ONLY','marker':F2FS_MARKER,'sha256':pin,'device_arguments':False,'adb_executed':False}

def run_pdf(root,fixture,env,exe):
    need(sha(ordinary(exe))==PYTHON_BYTES,'PDF_PYTHON_CHANGED')
    path=write_control(fixture,PDFTEST)
    write_control(fixture,IDENTITY)
    rc,out,err=bounded([exe,'-I','-B',path,'--root',root,'--python-sha',PYTHON_BYTES,'--baseline'],fixture,env,45)
    need(rc==7 and not err.strip(),'PDF_BASELINE_NEGATIVE_EXIT')
    data=strict_json(out)
    need(set(data)=={'accepted','render','loaded','requires_fresh_signed_runtime','reason'} and
         data['accepted'] is False and data['requires_fresh_signed_runtime'] is False,'PDF_BASELINE_RECEIPT')
    modules=data['loaded']
    need(set(modules)==PDF_ROLES and all(x in PDF_STATES for x in modules.values()),'PDF_MODULE_ORIGIN_UNVERIFIED')
    reason=data['reason']
    if reason=='BASELINE_IMPORT_REFUSED':
        need(data['render'] is False,'PDF_BAD_IMPORT_FAILURE_SHAPE')
        status='IMPORT_REFUSED_CAUSE_NOT_ESTABLISHED'
    elif reason=='BASELINE_HOST_DEPENDENCY':
        need(data['render'] is True and modules['msvcp140.dll']=='HOST_OR_OTHER_PATH','PDF_BAD_HOST_LOAD_SHAPE')
        status='RENDERED_WITH_HOST_MODULE_NOT_APP_LOCAL'
    elif reason=='BASELINE_NO_PROOF':
        need(data['render'] is True and modules['msvcp140.dll']!='HOST_OR_OTHER_PATH','PDF_BAD_UNKNOWN_SHAPE')
        status='MODULE_ORIGIN_INCONCLUSIVE'
    else:raise Refuse('PDF_BASELINE_UNKNOWN_REASON')
    return {'status':status,'observed_module_roles':modules,'release_pass':False,'licensed_app_local_crt_tested':False}

def scope(probe,*args):
    try:return probe(*args)
    except (ChildAbort,Refuse) as err:return {'status':'PROBE_REFUSED_OR_FAILED','reason':str(err)}
    except (OSError,ValueError,TypeError,KeyError,UnicodeError):
        return {'status':'PROBE_REFUSED_OR_FAILED','reason':'UNEXPECTED_RECEIPT_OR_IO'}

def exercise(opt):
    native=not opt.linux_contract
    sysroot=windows() if native else None
    need(native or sys.platform.startswith('linux'),'LINUX_CONTRACT_REQUIRES_LINUX')
    for name in PERMITTED:control_input(name)
    files=manifest(opt.manifest)
    scratch=ordinary(opt.scratch,directory=True)
    need(shutil.disk_usage(scratch).free>=3_000_000_000,'SCRATCH_DISK_BUDGET')
    need(not native or len(str(scratch).encode('utf-16-le'))//2<=65,'KEEP_NATIVE_SCRATCH_SHORT')
    restorer=runpy.run_path(str(HERE/RESTORE))
    data={}
    with tempfile.TemporaryDirectory(prefix='pq-',dir=scratch) as temp:
        owned=Path(temp)
        out=owned/'archive'
        out.mkdir()
        delta=restorer['restore'](opt.base,HERE/CAPSULE,out)
        need(delta['archive_sha256']==ARCHIVE_PIN and delta['entries']==COUNT,'RESTORATION_RESULT')
        root=owned/'Codex'
        extract(out/restorer['RESULT_ARCHIVE'],root,files)
        fixture=root/'tmp-native-qa'
        fixture.mkdir(mode=0o700)
        env=staging_environment(root,fixture,sysroot)
        exe=root/PYWIN if native else Path(sys.executable).resolve(strict=True)
        excel_root=root if native else linux_excel_stage(root,owned,files)
        data['excel']=scope(run_excel,excel_root,fixture,env,exe,native)
        data['f2fs']={Path(n).name:(scope(run_f2fs,root,fixture,env,n,p) if native else
                                   {'status':'NOT_RUN_REQUIRES_WINDOWS'}) for n,p in F2FS.items()}
        data['pdf']=scope(run_pdf,root,fixture,env,exe) if native else {'status':'NOT_RUN_REQUIRES_WINDOWS','release_pass':False}
        for rel in [INTEXCEL,PYWIN,*F2FS]:
            need(sha(ordinary(root/rel))==files[rel]['sha256'],'POST_PROBE_INPUT_CHANGED')
    need(not owned.exists(),'OWNED_SCRATCH_CLEANUP_UNPROVED')
    return {'archive_sha256':ARCHIVE_PIN,'member_map_sha256':MEMBER_PIN,'verified_members':COUNT,
            'recreated_exact_zip':True,'functional_receipts':data,'runner':'WINDOWS_X64' if native else 'LINUX_CONTRACT_ONLY',
            'write_isolation':'NOT_INSTRUMENTED_UNVERIFIED','product_acceptance':False,
            'adb':'NOT_RUN_DEFERRED','owned_scratch_cleanup':True,'release':False}

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--base',required=True,type=Path,help='frozen exact internal .1 ZIP')
    p.add_argument('--manifest',required=True,type=Path,help='exact internal successor .2 release-manifest.json')
    p.add_argument('--scratch',required=True,type=Path,help='approved already-created absolute short scratch dir')
    p.add_argument('--linux-contract',action='store_true',help='explicit non-native source/tool contract')
    try:
        receipt=exercise(p.parse_args())
    except (Refuse,OSError,ValueError,TypeError,KeyError,AttributeError,BadZipFile) as err:
        msg=str(err) if isinstance(err,Refuse) else 'INPUT_STAGE_REFUSED'
        print(json.dumps({'stage':'REFUSED_BEFORE_RECEIPT','reason':msg,
                          'product_acceptance':False,'write_isolation':'UNVERIFIED'},sort_keys=True))
        return 1
    print(json.dumps(receipt,sort_keys=True))
    # Diagnostic receipt != product success. Use structured statuses, never a false success.
    return 3

if __name__=='__main__':
    raise SystemExit(main())
