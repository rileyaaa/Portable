"""Local-review controller: sequential receipts from exact stages, no native trigger."""
from __future__ import annotations
import hashlib,json,os,runpy,shutil,sys,tempfile
from pathlib import Path
HERE=Path(__file__).resolve().parent
LEGACY_PARENT='3cbd15bec558a8434243d4c96e4a469d75d181e9'
FUTURE_PARENT='a60c88e0260dc073ddcac9c9f01ecc144013256c'
ORIGINAL_SOURCE='fd88d36fa57496f8e53b509f11051bd3bb186507'
ORIGINAL_ZIP='a31422f4f820c0ebdb70dd35b7a1050ef8b2f36433f28397787ebd1b44b128f6'
CANDIDATE='652a565fd3f4d32d397346e4c71bb5b121ac950f022491b7fb063150c70631cb'
NEW_MAP='c0781d85294452e3c5e8cd6fa2f25e89d0fb3e8c52b3ab65861099f239887618'
OLD_MAP='ce57a25317666bd0460c9bfd0ec59ef871638a46c16bc616e1a74b383980fd51'
MANIFEST='ca305f00b977d98234849683d178f85be9686607700dbb60d88fa493219be7d8'
CURRENT_ROLES=('stage','kit','io')
FILES=9138
NATIVE='WINDOWS_NATIVE'
LINUX='LINUX_CONTRACT_ONLY'
MODEL='MODELED_WINDOWS_OS_ONLY'
F2FS_NORMAL='make_f2fs.exe'
F2FS_CASEFOLD='make_f2fs_casefold.exe'
R=runpy.run_path(str(HERE/'independent_receipts.py'))
B=runpy.run_path(str(HERE/'frozen_zip_bridge.py'))
F=runpy.run_path(str(HERE/'focus'/'focused_revalidation.py'))
FAIL_CODES={'EXACT_BASE_HASH','EXACT_SUCCESSOR_MANIFEST','EXACT_DELTA_ARCHIVE','EXACT_ZIP_EXTRACT_COUNT',
            'SCRATCH_CAPACITY','MODELED_SESSION_ONLY','SOURCE_ROLE_GUARD','ORIGINAL_MATERIALIZATION',
            'NO_EXACT_STOCK_WINDOWS_IDENTITY','UNVERIFIED_OUTPUT_IDENTITY'}

class StageRefused(RuntimeError): pass

def need(ok,tag):
    if not ok:raise StageRefused(tag)

def reason(exc):
    if isinstance(exc,StageRefused):return str(exc) if str(exc) in FAIL_CODES else 'STAGE_GUARD'
    if isinstance(exc,R['BodyDenied']):return R['body_reason'](exc)
    if isinstance(exc,B['Refuse']) and str(exc) in {
        'BASE_ARCHIVE_EXACT_COMPRESSION_OR_HEADER_MISMATCH','BASE_MEMBER_MAP','EXACT_SUCCESSOR_MANIFEST_BYTES',
        'SOURCE_COUNT_AND_BYTES','SOURCE_MEMBER_COUNT_CAP','SOURCE_PATH_BOUNDARY','SOURCE_CASE_ALIAS'
    }:return str(exc)
    if isinstance(exc,F['Refuse']) and str(exc) in {
        'WINDOWS_STAGE_PATH_LIMIT','ARCHIVE_MEMBER_DIGEST','ZIP_ENTRY_METADATA','EXACT_SUCCESSOR_ARCHIVE',
        'ARCHIVE_CHANGED_DURING_EXTRACT','EXTRACT_COMPLETE','NATIVE_WINDOWS_X64_REQUIRED','KEEP_NATIVE_SCRATCH_SHORT'
    }:return str(exc)
    if isinstance(exc,OSError):return R['outbound_error'](exc)
    return 'CONTROL_OR_OS_UNVERIFIED'

def publisher(emit,mode):
    def push(event,**fields):
        row={'event':event,'fixed_target':CANDIDATE,'evidence_mode':mode,**fields}
        line=json.dumps(row,sort_keys=True,ensure_ascii=True,separators=(',',':'))
        if len(line)>4800:raise StageRefused('RECEIPT_SIZE')
        emit(line)
    return push

def local_source_materialize(root):
    # Genuine, already materialized exact Git/LFS input; reverified downstream by full bytes.
    need(root.is_dir() and root.resolve(strict=True)==root,'SOURCE_ROLE_GUARD')
    names=B['source_names'](root)
    need(len(names)==FILES,'ORIGINAL_MATERIALIZATION')
    return root

def inner_cleanup(root,paths,push):
    rows=R['cleanup_receipt'](root,paths)
    done=len(rows)==3 and tuple(x['role'] for x in rows)==CURRENT_ROLES and all(x['ok'] is True for x in rows)
    push('PACKAGE_AND_BRIDGE_CLEANUP',status='PROVED' if done else 'UNPROVED',roles=rows,
         write_isolation='NOT_INSTRUMENTED_UNVERIFIED')
    return done

def run_pipeline(*, materialize, scratch, upstream_cleanup, emit, mode, os_boundary=None):
    # Non-native path explicit; a modeled result cannot be called Windows success.
    need(mode in {LINUX,NATIVE,MODEL} and (os_boundary is None)==(mode!=MODEL),'MODELED_SESSION_ONLY')
    need(scratch.resolve(strict=True)==scratch and scratch.is_dir(),'SCRATCH_CAPACITY')
    push=publisher(emit,mode)
    push('IMMUTABLE_SCOPE',parent=FUTURE_PARENT,original_control_parent=LEGACY_PARENT,original_source=ORIGINAL_SOURCE,
         original_expected_archive=ORIGINAL_ZIP,expected_manifest=MANIFEST,product_acceptance=False)
    product=False
    cleanup_ok=False
    host_ok=False
    completed=[]
    stage='MATERIALIZE'
    group=None
    restore_boundary=None
    phases={}
    try:
        members=materialize()
        need(members.is_dir() and members.resolve(strict=True)==members,'ORIGINAL_MATERIALIZATION')
        push('MATERIALIZE',status='VERIFIED_ORIGINAL_SAME_MEMBERS' if mode==NATIVE else 'LOCAL_ORIGINAL_TREE_PENDING_REPACK_HASH',
             members=FILES,expected_member_map=OLD_MAP)
        completed.append(stage)
        stage='REPACK'
        need(shutil.disk_usage(scratch).free>=4_500_000_000 and
             (mode!=NATIVE or len(str(scratch).encode('utf-16-le'))//2<=70),'SCRATCH_CAPACITY')
        group=Path(tempfile.mkdtemp(prefix='fp-',dir=scratch))
        # Keep fixed roles for ownership verification; exposed names are not paths.
        paths={role:group/role for role in CURRENT_ROLES}
        output=paths['stage']
        output.mkdir()
        b=B['run'](members,output,HERE/'successor-manifest-template.json')
        need(b['base_sha256']==ORIGINAL_ZIP and b['base_bytes']==543308996 and b['verified_members']==FILES,'EXACT_BASE_HASH')
        need(b['successor_manifest']==MANIFEST and b['next_member_map']==NEW_MAP,'EXACT_SUCCESSOR_MANIFEST')
        push('REPACK',status='EXACT_BASE_AND_SUCCESSOR_MANIFEST',original_archive=ORIGINAL_ZIP,
             reconstructed_manifest=MANIFEST,members=FILES)
        completed.append(stage)
        stage='DELTA'
        restorer=runpy.run_path(str(HERE/'focus'/'restore_exact_zip.py'))
        updated=paths['kit']
        updated.mkdir()
        d=restorer['restore'](output/B['ORIGINAL'],HERE/'focus'/'exact-one-member-delta.json',updated)
        need(d['archive_sha256']==CANDIDATE and d['entries']==FILES and d['bytes']==543309819,'EXACT_DELTA_ARCHIVE')
        push('DELTA',status='EXACT_SUCCESSOR_ARCHIVE',archive=CANDIDATE,bytes=543309819)
        completed.append(stage)
        stage='EXTRACT'
        records=F['manifest'](output/B['ACTUAL_NEW_MANIFEST'])
        root=paths['io']
        count=F['extract'](updated/restorer['RESULT_ARCHIVE'],root,records)
        need(count==FILES,'EXACT_ZIP_EXTRACT_COUNT')
        push('EXTRACT',status='ALL_CUSTOMER_FILES_VERIFIED',archive=CANDIDATE,members=FILES,member_map=NEW_MAP)
        completed.append(stage)
        fixture=root/'tmp-owned-focus-v2'
        fixture.mkdir(mode=0o700)
        stage='PROBE_CONTEXT'
        if mode==NATIVE:
            sysdir=F['windows']()
            exe=root/F['PYWIN']
        elif mode==MODEL:
            # This injection has no path from the hosted workflow. Receipt type stays MODEL.
            sysdir=os_boundary['system_root'](fixture)
            exe=root/F['PYWIN']
            shared=F['run_excel'].__globals__
            restore_boundary=(shared,shared['bounded'])
            shared['bounded']=os_boundary['process']
        else:
            sysdir=None
            exe=Path(sys.executable).resolve(strict=True)
        env=F['staging_environment'](root,fixture,sysdir)
        for stage in ('EXCEL','F2FS_A','F2FS_B','PDF'):
            if stage=='EXCEL':
                x_root=F['linux_excel_stage'](root,group,records) if mode==LINUX else root
                observed=F['scope'](F['run_excel'],x_root,fixture,env,exe,mode!=LINUX)
                phases['excel']=observed
            elif stage.startswith('F2FS_'):
                name=F2FS_NORMAL if stage=='F2FS_A' else F2FS_CASEFOLD
                key='tool/android/platform-tools/'+name
                observed={'status':'NOT_RUN_REQUIRES_WINDOWS'} if mode==LINUX else F['scope'](F['run_f2fs'],root,fixture,env,key,F['F2FS'][key])
                phases.setdefault('f2fs',{})[name]=observed
            else:
                observed={'status':'NOT_RUN_REQUIRES_WINDOWS','release_pass':False} if mode==LINUX else F['scope'](F['run_pdf'],root,fixture,env,exe)
                phases['pdf']=observed
            # Construct a full row from fixed placeholders to reuse the same rigorous decoder, then expose only this role.
            placeholder={'status':'PROBE_REFUSED_OR_FAILED','reason':'PROBE_NOT_YET_MEASURED'}
            pending=({'status':'NOT_RUN_REQUIRES_WINDOWS'} if mode==LINUX else placeholder)
            both={k:phases.get('f2fs',{}).get(k,pending) for k in (F2FS_NORMAL,F2FS_CASEFOLD)}
            data=R['safe_probes']({'excel':phases.get('excel',placeholder),'f2fs':both,'pdf':phases.get('pdf',pending)},mode==LINUX)
            witness=(data['excel'] if stage=='EXCEL' else
                     data['f2fs'][F2FS_NORMAL if stage=='F2FS_A' else F2FS_CASEFOLD] if stage.startswith('F2FS_') else data['pdf'])
            if mode==MODEL:witness={'modeled_decoder_result':witness,'measured_native':False}
            push(stage,result=witness,product_acceptance=False)
            completed.append(stage)
        stage='FINAL_INPUT_READBACK'
        for rel in [F['INTEXCEL'],F['PYWIN'],*F['F2FS']]:
            need(F['sha'](F['ordinary'](root/rel))==records[rel]['sha256'],'UNVERIFIED_OUTPUT_IDENTITY')
        push('FINAL_INPUT_READBACK',status='PROBE_INPUT_BYTES_UNCHANGED',archive=CANDIDATE)
        completed.append(stage)
    except Exception as exc:
        push('STAGE_REFUSED',failed_stage=stage,reason=reason(exc),product_acceptance=False)
    finally:
        if restore_boundary is not None:
            restore_boundary[0]['bounded']=restore_boundary[1]
        if group is not None:
            try:
                cleanup_ok=inner_cleanup(group,paths,push)
                if mode==LINUX:
                    if (group/'Pure Excel from verified ZIP').is_dir():
                        shutil.rmtree(group/'Pure Excel from verified ZIP')
                group.rmdir()
                cleanup_ok=cleanup_ok and not group.exists()
                push('PACKAGE_BRIDGE_ROOT_ABSENCE',status='PROVED' if cleanup_ok else 'UNPROVED')
            except (OSError,ValueError,TypeError) as exc:
                cleanup_ok=False
                push('PACKAGE_BRIDGE_ROOT_ABSENCE',status='UNPROVED',reason=R['outbound_error'](exc))
        else:
            push('PACKAGE_AND_BRIDGE_CLEANUP',status='NOT_CREATED_OR_UNPROVED',roles=[],
                 write_isolation='NOT_INSTRUMENTED_UNVERIFIED')
        try:
            rows=upstream_cleanup()
            host_ok=(tuple(x['role'] for x in rows)==CURRENT_ROLES and
                     all(x['ok'] is True for x in rows))
            push('HOST_STAGE_CLEANUP',status='PROVED' if host_ok else 'UNPROVED',roles=rows,
                 write_isolation='NOT_INSTRUMENTED_UNVERIFIED')
        except (OSError,ValueError,TypeError,KeyError) as exc:
            host_ok=False
            push('HOST_STAGE_CLEANUP',status='UNPROVED',roles=[],reason=R['outbound_error'](exc),
                 write_isolation='NOT_INSTRUMENTED_UNVERIFIED')
        expected=['MATERIALIZE','REPACK','DELTA','EXTRACT','EXCEL','F2FS_A','F2FS_B','PDF','FINAL_INPUT_READBACK']
        diag=(completed==expected and cleanup_ok and host_ok)
        push('DISPOSITION',status='DIAGNOSTIC_RECEIPT_ONLY' if diag else 'REFUSED_NO_ACCEPTANCE',
             completed=completed,package_cleanup_proved=cleanup_ok,host_cleanup_proved=host_ok,
             product_acceptance=product,release=False,write_isolation='NOT_INSTRUMENTED_UNVERIFIED')
    return 3 if diag else 1
