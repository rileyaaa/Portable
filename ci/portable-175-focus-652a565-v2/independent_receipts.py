"""Local future hosted-run receipt correction. It has no trigger or native runner."""
from __future__ import annotations
import errno,json,os,re,shutil,stat
from pathlib import Path

PARENT='3cbd15bec558a8434243d4c96e4a469d75d181e9'
FAILED_CONTROLLER='a60c88e0260dc073ddcac9c9f01ecc144013256c'
ORIGIN='fd88d36fa57496f8e53b509f11051bd3bb186507'
BASE_SHA='a31422f4f820c0ebdb70dd35b7a1050ef8b2f36433f28397787ebd1b44b128f6'
CANDIDATE='652a565fd3f4d32d397346e4c71bb5b121ac950f022491b7fb063150c70631cb'
ROLES=('stage','kit','io')
WIN={2:'WINDOWS_NOT_FOUND',3:'WINDOWS_PATH_NOT_FOUND',5:'WINDOWS_ACCESS_DENIED',
     32:'WINDOWS_SHARING_VIOLATION',33:'WINDOWS_LOCK_VIOLATION',145:'WINDOWS_DIR_NOT_EMPTY',
     183:'WINDOWS_ALREADY_EXISTS',206:'WINDOWS_LONG_PATH',267:'WINDOWS_EXPECTED_DIRECTORY'}
POSIX={errno.EACCES:'POSIX_EACCES',errno.EPERM:'POSIX_EPERM',errno.EBUSY:'POSIX_EBUSY',
       errno.ENOTEMPTY:'POSIX_ENOTEMPTY',errno.ELOOP:'POSIX_ELOOP',errno.EIO:'POSIX_EIO',
       errno.ENOTDIR:'POSIX_ENOTDIR',errno.ENOENT:'POSIX_ENOENT'}

class BodyDenied(RuntimeError):pass
class ScopeDenied(RuntimeError):pass

def validate_role(role):return role in ROLES

def outbound_error(error):
    w=getattr(error,'winerror',None)
    if type(w) is int:return WIN.get(w,'WINDOWS_OTHER_CODE')
    e=getattr(error,'errno',None)
    if type(e) is int:return POSIX.get(e,'POSIX_OTHER_CODE')
    if isinstance(error,ScopeDenied):return 'OWNED_PATH_SCOPE_REFUSED'
    if isinstance(error,PermissionError):return 'ACCESS_DENIED_UNCLASSIFIED'
    if isinstance(error,OSError):return 'OS_ERROR_NO_CODE'
    return 'UNCLASSIFIED_STAGE_EXCEPTION'

def body_reason(error):
    # Never echo path, subprocess output, arbitrary user-provided error or traceback.
    if isinstance(error,BodyDenied) and str(error) in {
        'EXACT_INPUT_NOT_MATERIALIZED','NATIVE_ORIGINAL_MEMBER_GATE','BRIDGE_OR_PROBE_CHILD_FAILED',
        'FOCUSED_WINDOWS_RECEIPT','EXACT_BODY_STATUS_MISSING','FOCUSED_RECEIPT_NOT_NATIVE',
        'FOCUSED_RECEIPT_INVALID_SCHEMA','CHILD_OUTPUT_CAP','CHILD_BAD_JSON','SYNTHETIC_EXPECTED_CHILD_FAILURE'
    }:return str(error)
    return outbound_error(error)

def cleanup_receipt(root,owned,*,delete=shutil.rmtree):
    if tuple(owned)!=ROLES or not root.is_absolute():
        return [{'role':'scope','operation':'ENTRY','ok':False,'reason':'INVALID_OWNED_CLEANUP_PLAN'}]
    receipts=[]
    for role,path in owned.items():
        operation='PATH_OWNERSHIP'
        try:
            if not validate_role(role) or path.parent!=root or not path.is_absolute() or not path.name:
                raise ScopeDenied
            # Guard the exact authorized parent again, before treating missing as clean.
            if root.resolve(strict=True)!=root or not root.is_dir():
                raise ScopeDenied
            operation='LSTAT'
            try:
                meta=path.lstat()
            except FileNotFoundError:
                receipts.append({'role':role,'operation':'LSTAT','ok':True,'state':'ABSENT_ON_ENTRY'})
                continue
            operation='PATH_BOUNDARY'
            if not stat.S_ISDIR(meta.st_mode) or stat.S_ISLNK(meta.st_mode) or getattr(meta,'st_file_attributes',0)&0x400:
                raise ScopeDenied
            if path.resolve(strict=True)!=path:
                raise ScopeDenied
            operation='REMOVE_TREE'
            delete(path)
            operation='ABSENCE_CHECK'
            try:
                path.lstat()
            except FileNotFoundError:
                receipts.append({'role':role,'operation':operation,'ok':True,'state':'REMOVED_AND_ABSENT'})
                continue
            raise ScopeDenied
        except (ScopeDenied,OSError,ValueError,TypeError) as error:
            receipts.append({'role':role,'operation':operation,'ok':False,'reason':outbound_error(error)})
    return receipts

def safe_probes(raw, fixture):
    values={}
    names={'make_f2fs.exe','make_f2fs_casefold.exe'}
    known_roles={'msvcp140.dll','python3.dll','python314.dll','vcruntime140.dll','vcruntime140_1.dll',
                 '_extra.pyd','_mupdf.pyd','mupdfcpp64.dll'}
    known_origins={'MISSING','MULTIPLE','EXACT_PACKAGE_PATH','HOST_OR_OTHER_PATH'}
    states={'excel':{'LINUX_FUNCTIONAL_PASS_ONLY'} if fixture else {'NATIVE_FUNCTIONAL_PASS'},
            'f2fs':{'NOT_RUN_REQUIRES_WINDOWS'} if fixture else {'NATIVE_VERSION_PASS_ONLY'},
            'pdf':{'NOT_RUN_REQUIRES_WINDOWS'} if fixture else {'IMPORT_REFUSED_CAUSE_NOT_ESTABLISHED',
                'RENDERED_WITH_HOST_MODULE_NOT_APP_LOCAL','MODULE_ORIGIN_INCONCLUSIVE'}}
    def one(row,role):
        if not isinstance(row,dict):
            raise BodyDenied('FOCUSED_RECEIPT_INVALID_SCHEMA')
        status=row.get('status')
        if status=='PROBE_REFUSED_OR_FAILED':
            return {'status':status,'reason':'RUNNER_PROBE_REFUSED'}
        if not isinstance(status,str) or status not in states[role]:
            raise BodyDenied('FOCUSED_RECEIPT_INVALID_SCHEMA')
        out={'status':status}
        if role=='excel':
            expected='ISOLATED_LINUX_PYTHON' if fixture else 'BUNDLED_WINDOWS_PYTHON_314'
            if row.get('tests_run')!=5 or row.get('interpreter')!=expected or row.get('verified_package_import_paths') is not True:
                raise BodyDenied('FOCUSED_RECEIPT_INVALID_SCHEMA')
            out.update(tests_run=5,interpreter=expected,verified_package_import_paths=True)
        if role=='pdf':
            out['release_pass']=False
            if not fixture:
                r=row.get('observed_module_roles',{})
                if row.get('release_pass') is not False or set(r)!=known_roles or not set(r.values())<=known_origins:
                    raise BodyDenied('FOCUSED_RECEIPT_INVALID_SCHEMA')
                out['observed_module_roles']=r
        return out
    if set(raw)!=set(states) or set(raw['f2fs'])!=names:
        raise BodyDenied('FOCUSED_RECEIPT_INVALID_SCHEMA')
    return {'excel':one(raw['excel'],'excel'),'pdf':one(raw['pdf'],'pdf'),
            'f2fs':{n:one(v,'f2fs') for n,v in raw['f2fs'].items()}}

def capture_separate(root,owned,body,emit,*,fixture_only=False,cleanup=cleanup_receipt):
    """Report observed body evidence before cleanup. No product acceptance path."""
    context={'parent':PARENT,'source_anchor':ORIGIN,'base_archive_sha256':BASE_SHA,
             'expected_candidate_sha256':CANDIDATE,
             'native_status':'LINUX_CONTRACT_ONLY' if fixture_only else 'WINDOWS_SCOPE_SETUP',
             'product_acceptance':False}
    emit('IMMUTABLE_INPUT_SCOPE',context)
    useful=None
    status=None
    try:
        info=body()
        expected='LINUX_CONTRACT_ONLY' if fixture_only else 'WINDOWS_X64'
        if not isinstance(info,dict) or info.get('runner')!=expected:
            raise BodyDenied('FOCUSED_RECEIPT_NOT_NATIVE')
        if (info.get('archive_sha256')!=CANDIDATE or info.get('verified_members')!=9138 or
            info.get('product_acceptance') is not False or info.get('release') is not False or
            info.get('write_isolation')!='NOT_INSTRUMENTED_UNVERIFIED' or
            set(info.get('functional_receipts',{}))!={'excel','f2fs','pdf'}):
            raise BodyDenied('FOCUSED_RECEIPT_INVALID_SCHEMA')
        # The real parent decoder owns role/status field validation. No arbitrary body/traceback.
        status={'state':'OBSERVED_QA_ONLY','runner':expected,'archive_sha256':CANDIDATE,
                'verified_members':9138,'product_acceptance':False}
        useful=safe_probes(info['functional_receipts'],fixture_only)
    except Exception as error:
        status={'state':'BODY_REFUSED','reason':body_reason(error),'product_acceptance':False}
    try:
        emit('PRIMARY_BODY_STATUS_BEFORE_CLEANUP',status)
        if useful is not None:
            emit('EARLY_PROBE_EVIDENCE_CLEANUP_PENDING',{
                 'functional_receipts':useful,
                 'archive_sha256':CANDIDATE,'runner':status['runner'],
                 'write_isolation':'NOT_INSTRUMENTED_UNVERIFIED','cleanup_confirmed':False,
                 'product_acceptance':False,'release':False})
    finally:
        try:
            rows=cleanup(root,owned)
        except (OSError,ValueError,TypeError) as error:
            rows=[{'role':'scope','operation':'CALL_CLEANUP','ok':False,'reason':outbound_error(error)}]
        cleanup_ok=len(rows)==3 and tuple(x.get('role') for x in rows)==ROLES and all(row.get('ok') is True for row in rows)
        emit('CLEANUP_STATUS',{'roles':rows,'all_owned_cleanup_proved':cleanup_ok})
        report={'body':status['state'],'native_status':status.get('runner','UNPROVED'),
                'probe_evidence_seen':useful is not None,'cleanup':('PROVED' if cleanup_ok else 'UNPROVED'),
                'write_isolation':'NOT_INSTRUMENTED_UNVERIFIED','product_acceptance':False,
                'release':False,'outcome':('DIAGNOSTIC_RECEIPT_ONLY' if useful and cleanup_ok else 'REFUSED_NO_ACCEPTANCE')}
        emit('TERMINAL_DISPOSITION',report)
    return 3 if useful and cleanup_ok else 1

def public_emitter(stage, fields):
    line=json.dumps({'stage':stage,**fields},ensure_ascii=True,sort_keys=True,separators=(',',':'))
    if len(line)>12000:
        raise ScopeDenied('RECEIPT_LENGTH')
    print('PORTABLE_FOCUS_REPAIR='+line,flush=True)
