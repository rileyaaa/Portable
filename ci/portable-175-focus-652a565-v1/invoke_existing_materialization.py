"""Source-only hosted composition, armed only after separately authorized invocation.
Consumes the unchanged historical same-member prepare stage; does not trigger CI.
"""
import argparse,hashlib,json,os,re,runpy,shutil,stat,subprocess,sys,tempfile,zlib
from pathlib import Path

HERE=Path(__file__).resolve().parent
BASE='fd88d36fa57496f8e53b509f11051bd3bb186507'
BASE_MAP='ce57a25317666bd0460c9bfd0ec59ef871638a46c16bc616e1a74b383980fd51'
NEW_SHA='652a565fd3f4d32d397346e4c71bb5b121ac950f022491b7fb063150c70631cb'
OLD_KIT_SHA='3beb5ef6ce052a0eb4ffa601254314fb0209016cd6267ee916b6e73aaab55d0e'
OLD_FIXTURES_SHA='7398437dc39ebb57ac0f6d84e84b97f7fcfbb672c5e82490efbea6985a1fd967'
SOURCE_LIST=['frozen_zip_bridge.py','owned_identity.py','successor-manifest-template.json',
             'focus/exact-one-member-delta.json','focus/focused_revalidation.py','focus/owned_identity.py',
             'focus/restore_exact_zip.py','focus/test_excel_external_link_guard.py','focus/windows_pdf_runtime_probe.py']
CONTROL_TREE_LIMIT=300000
NEW_INPUT_SEAL='afdaaa20a42e5718be23f06f3c1cbef3e3315be8a089dab55c871481c6c57178'
KNOWN_EXTRA_DIRECTORY='detached-old-fixtures'
SCOPE='EXACT_SUCCESSOR_FOCUS_OPERATOR_APPROVED'

class Stop(ValueError):pass
def need(v,reason):
    if not v:raise Stop(reason)
def hashdata(d):return hashlib.sha256(d).hexdigest()
def raw(path,cap):
    p=path.absolute()
    need(p.resolve(strict=True)==p,'CONTROL_CANONICAL_PATH')
    for x in (*reversed(p.parents),p):
        st=x.lstat()
        need(not getattr(st,'st_file_attributes',0)&0x400,'CONTROL_REPARSE')
        need(stat.S_ISDIR(st.st_mode) if x!=p else stat.S_ISREG(st.st_mode),'CONTROL_TYPE')
    need(0<st.st_size<=cap,'CONTROL_SIZE')
    with p.open('rb') as f:
        b=f.read(cap+1)
    need(len(b)==st.st_size,'CONTROL_READ')
    return b
def pins_new():
    rawidx=raw(HERE/'SEALED-CONTROL.json',1024*5)
    need(hashdata(rawidx)==NEW_INPUT_SEAL,'EXACT_NEW_CONTROL_MANIFEST')
    idx=json.loads(rawidx)
    need(set(idx)==set(SOURCE_LIST),'EXACT_NEW_CONTROL_COUNT')
    total=0
    for k,h in idx.items():
        b=raw(HERE/k,100_000)
        need(hashdata(b)==h,'EXACT_NEW_CONTROLLER_BYTES')
        total+=len(b)
    need(total<=CONTROL_TREE_LIMIT,'CONTROL_SOURCE_BUDGET')
    return total

def pins_old(kit):
    receipt=raw(kit/'controller-sha256.json',8_192)
    need(hashdata(receipt)==OLD_KIT_SHA,'EXACT_HISTORICAL_CONTROLLER')
    idx=json.loads(receipt)
    need(len(idx)==22 and {'prepare-same-member.py','fixture-pins.json','direct-package.py',
                           'direct_materialize.py','candidate.bundle.b64','runtime-plan.json'}<=idx.keys(),
         'HISTORICAL_CONTROLLER_INVENTORY')
    for k,h in idx.items():
        need(re.fullmatch(r'[a-z0-9_.-]+',k) is not None,'HISTORICAL_CONTROL_FILENAME')
        need(hashdata(raw(kit/k,196608))==h,'EXACT_HISTORICAL_CONTROL_BYTES')
    b=raw(kit/'fixture-pins.json',8192)
    need(hashdata(b)==OLD_FIXTURES_SHA,'EXACT_HISTORICAL_FIXTURE_SCOPE')
    return json.loads(b)['fixture_files']

def verify_fixture_dir(path,pins):
    need(path.resolve(strict=True)==path,'PREPARED_FIXTURE_DIRECTORY')
    need(len(pins)==21 and set(x.name for x in path.iterdir())==set(pins),'PREPARED_21_FIXTURE_SCOPE')
    for n,row in pins.items():
        need(re.fullmatch(r'[a-z0-9_.-]+',n) is not None,'PREPARED_FIXTURE_NAME')
        b=raw(path/n,196608)
        need(hashdata(b)==row['sha256'],'PREPARED_21_FIXTURE_BYTES')

def hosted_runner_context():
    need(os.name=='nt' and os.environ.get('GITHUB_ACTIONS')=='true' and
         os.environ.get('RUNNER_ENVIRONMENT')=='github-hosted' and
         os.environ.get('RUNNER_OS')=='Windows' and os.environ.get('RUNNER_ARCH')=='X64' and
         os.environ.get('GITHUB_REPOSITORY')=='rileyaaa/Portable' and
         os.environ.get('GITHUB_REF')=='refs/heads/main','REQUIRES_EXPLICITLY_AUTHORIZED_HOSTED_WINDOWS')
    stock=Path(os.environ['RUNNER_TOOL_CACHE'])/'Python'/'3.12.10'/'x64'/'python.exe'
    need(stock.is_file() and stock.resolve(strict=True)==Path(sys.executable).resolve(strict=True) and
         sys.version_info[:3]==(3,12,10) and zlib.ZLIB_RUNTIME_VERSION==zlib.ZLIB_VERSION=='1.3.1',
         'PREINSTALLED_CPYTHON_31210_ZLIB131_REQUIRED')
    nonce=os.environ.get('GITHUB_RUN_ID','')
    need(re.fullmatch(r'[0-9]{1,20}',nonce) is not None and
         re.fullmatch(r'[a-f0-9]{40}',os.environ.get('GITHUB_SHA','')) is not None,'HOSTED_RUN_IDENTITY')
    temp=Path(os.environ['RUNNER_TEMP']).resolve(strict=True)
    need(temp.is_absolute() and not getattr(temp.lstat(),'st_file_attributes',0)&0x400,'HOSTED_TEMP_UNPROVED')
    return temp,nonce

def old_stage_receipt(stage):
    r=json.loads(raw(stage/'prepared.json',4096))
    need(r['exact_source']==BASE and r['exact_members']==9138 and r['members_sha256']==BASE_MAP and
         r['materialization']=='fixed_same_members_without_compression' and r['windows_checks']=='NOT_RUN',
         'HISTORICAL_MEMBER_RECEIPT')
    expected=stage/'Fresh 便携 Portable'/'Codex'
    need(Path(r['package'])==expected and expected.resolve(strict=True)==expected,'OWNED_PREPARED_PACKAGE')
    return expected
def bounded_receipt(argv,root,expect_exit,timeout):
    # Only the focused child writes to stdout. No raw logs printed to the job.
    # Pinned child caps and structured success/negative receipt are mandatory.
    path=root/'focused.stdout'
    need(not path.exists(),'OWNED_RECEIPT_PATH')
    with path.open('xb') as out:
        status=subprocess.run([str(a) for a in argv],stdout=out,stderr=subprocess.DEVNULL,
                              check=False,cwd=root,timeout=timeout,stdin=subprocess.DEVNULL).returncode
    need(status==expect_exit,'FOCUSED_CHILD_STAGE_REFUSED')
    data=raw(path,65536)
    return json.loads(data)

def compose(args):
    total=pins_new()
    if args.source_preflight:
        print(json.dumps({'source_pin_files':len(SOURCE_LIST),'source_pin_bytes':total,'native':'NOT_RUN',
                          'archives_transferred_or_prebuilt':False},sort_keys=True))
        return
    need(args.authorized_invocation==SCOPE,'EXPLICIT_NATIVE_BATCH_AUTHORIZATION_REQUIRED')
    tmp,nonce=hosted_runner_context()
    master=(tmp/('portable-175-qa-'+nonce))
    # No GitHub token is passed through as a command argument; no write method.
    # The existing sealed prepare step has already materialized this exact stage.
    owned_kit=tmp/('portable-175-kit-'+nonce)
    pinned_fixtures=pins_old(owned_kit)
    members=old_stage_receipt(master)
    f=members/'tests'
    verify_fixture_dir(f,pinned_fixtures)
    detached=master/KNOWN_EXTRA_DIRECTORY
    need(not detached.exists() and not detached.is_symlink(),'NO_FIXTURE_OVERWRITE')
    f.rename(detached)
    verify_fixture_dir(detached,pinned_fixtures)
    with tempfile.TemporaryDirectory(prefix='pf-',dir=master) as focus_dir:
        stage=Path(focus_dir)
        # Do not install a Python or compression runtime. Exact full digests gate execution.
        destination=stage/'zip'
        destination.mkdir()
        lab=stage/'run'
        lab.mkdir()
        need(len(str(lab).encode('utf-16-le'))//2<=65 and shutil.disk_usage(stage).free>=4_000_000_000,
             'HOSTED_DISK_OR_PATH_BUDGET')
        b=runpy.run_path(str(HERE/'frozen_zip_bridge.py'))
        bridged=b['run'](members,destination,HERE/'successor-manifest-template.json')
        need(bridged['base_sha256']==b['ZIP_SHA'] and bridged['successor_manifest']==b['NEXT_MANIFEST'],
             'TRANSPORT_NOT_EXACT')
        # Source-only transport will run 9,138-member reconstruction and exact probes;
        # no old suite, collector, archive upload, credential, or release path.
        data=bounded_receipt([sys.executable,'-I','-B',HERE/'focus'/'focused_revalidation.py','--base',
                             destination/b['ORIGINAL'],'--manifest',destination/b['ACTUAL_NEW_MANIFEST'],
                             '--scratch',lab],stage,3,310)
        need(data.get('archive_sha256')==NEW_SHA and data.get('verified_members')==9138 and
             data.get('runner')=='WINDOWS_X64' and data.get('product_acceptance') is False and
             data.get('write_isolation')=='NOT_INSTRUMENTED_UNVERIFIED' and data.get('release') is False,
             'UNSAFE_OR_INCOMPLETE_DIAGNOSTIC_RECEIPT')
    need(not stage.exists(),'BRIDGE_SCRATCH_CLEANUP_UNPROVED')
    data['bridge_scratch_cleanup']=True
    print(json.dumps(data,sort_keys=True))

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--source-preflight',action='store_true')
    p.add_argument('--authorized-invocation')
    try:compose(p.parse_args())
    except (Stop,ValueError,OSError,KeyError,TypeError,subprocess.SubprocessError) as e:
        print(json.dumps({'status':'HOSTED_TRANSPORT_OR_PROBE_REFUSED','reason':str(e) if isinstance(e,Stop) else 'STAGE_OR_EXACT_ARCHIVE_GUARD',
                          'release':False,'whole_write_isolation':'UNVERIFIED'},sort_keys=True))
        raise SystemExit(1) from None
