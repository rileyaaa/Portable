"""Regenerate exact frozen Portable .1 ZIP and .2 manifest from verified members.
Run only in an explicitly authorized disposable lab. No upload or remote writes.
"""
from __future__ import annotations
import argparse, hashlib, json, os, re, runpy, shutil, stat, subprocess, sys, tempfile, time, zlib
from pathlib import Path
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED
HERE=Path(__file__).resolve().parent
ORIGINAL='Codex-Portable-v0.175.0-portable.1-windows-x64.zip'
ACTUAL_NEW_MANIFEST='release-manifest.json'
ZIP_SHA='a31422f4f820c0ebdb70dd35b7a1050ef8b2f36433f28397787ebd1b44b128f6'
MEMBER_SHA='ce57a25317666bd0460c9bfd0ec59ef871638a46c16bc616e1a74b383980fd51'
NEXT_MEMBERS='c0781d85294452e3c5e8cd6fa2f25e89d0fb3e8c52b3ab65861099f239887618'
NEXT_MANIFEST='ca305f00b977d98234849683d178f85be9686607700dbb60d88fa493219be7d8'
TEMPLATE_SHA='2f0cc0454a04037e63e10d6ceb7f2303c2ec5758a88b51620c3097219d41e3cc'
IDENTITY_SHA='599d40c1faf29af8722f33075b47737c6d67ad5ca88ef0e7507907c34b6853c4'
CANDIDATE='af1f99bab9b097814fc5320cf90675f64341520f'
OLD_TIME=1796832677
COUNTS=9138
OLD_SIZE=543308996
OLD_PLAIN=1333481749
NEW_TOTAL=1333484511
MAX_FILE=378520880
CHUNK=1024*1024
EXCEL='home/skills/xlsx/scripts/recalc.py'
EXCEL_OLD={'size':10126,'sha256':'d94cfc3de31c62469fa3947027bbba10ecf8bb45a0dc7dcec21cd09a8e560f9b'}
EXCEL_NEW={'size':12888,'sha256':'b3ad32604d8d78cb43225a2012d69b53d0b449c35ab0b3a6e63a9f0a2b9ae714'}

class Refuse(ValueError):pass

def check(ok,reason):
    if not ok:raise Refuse(reason)

def hexof(data):
    return hashlib.sha256(data).hexdigest()

def canonical(m):
    return json.dumps(m,ensure_ascii=True,sort_keys=True,separators=(',',':')).encode('ascii')

identity_file=HERE/'owned_identity.py'
check(identity_file.stat().st_size<4096 and hexof(identity_file.read_bytes())==IDENTITY_SHA,'IDENTITY_HELPER_PIN')
identity=runpy.run_path(str(identity_file))['identity']

def ordinary_dir(path):
    p=path.absolute()
    check(p.resolve(strict=True)==p,'ORDINARY_DIRECTORY_PATH')
    for q in (*reversed(p.parents),p):
        s=q.lstat()
        check(stat.S_ISDIR(s.st_mode) and not getattr(s,'st_file_attributes',0)&0x400,'ORDINARY_DIRECTORY_COMPONENT')
    return p

def ordinary_file(path):
    q=ordinary_dir(path.parent)/path.name
    s=q.lstat()
    check(stat.S_ISREG(s.st_mode) and not getattr(s,'st_file_attributes',0)&0x400,'ORDINARY_FILE')
    return q

def source_names(root):
    found={}
    pending=[root]
    case_seen={}
    while pending:
        d=pending.pop()
        for e in list(d.iterdir()):
            rel=e.relative_to(root).as_posix()
            check(len(rel)<=160 and not re.search(r'[\x00-\x1f\x7f\\:*?"<>|]',rel) and
                  all(x and x not in {'.','..'} and not x.endswith((' ','.')) for x in rel.split('/')),'SOURCE_NAME')
            check(case_seen.setdefault(rel.casefold(),rel)==rel,'SOURCE_CASE_ALIAS')
            s=e.lstat()
            check(not getattr(s,'st_file_attributes',0)&0x400 and not stat.S_ISLNK(s.st_mode),'SOURCE_PATH_BOUNDARY')
            if stat.S_ISDIR(s.st_mode):
                pending.append(e)
            else:
                check(stat.S_ISREG(s.st_mode) and 0<=s.st_size<=MAX_FILE,'SOURCE_FILE_BOUND')
                check(len(found)<COUNTS,'SOURCE_MEMBER_COUNT_CAP')
                found[rel]=s.st_size
    check(len(found)==COUNTS and sum(found.values())==OLD_PLAIN,'SOURCE_COUNT_AND_BYTES')
    return dict(sorted(found.items()))

def write_zip(root,out):
    rows=source_names(root)
    stamp=time.gmtime(OLD_TIME)[:6]
    files={}
    with ZipFile(out,'x',compression=ZIP_DEFLATED,compresslevel=6) as zip:
        for rel,len_expected in rows.items():
            p=ordinary_file(root/rel)
            h=hashlib.sha256()
            written=0
            q=ZipInfo('Codex/'+rel,date_time=stamp)
            q.compress_type=ZIP_DEFLATED
            q.create_system=3
            q.external_attr=(stat.S_IFREG|0o644)<<16
            with p.open('rb') as src, zip.open(q,'w',force_zip64=True) as dst:
                initial=identity(src)
                check(initial[2]==len_expected,'MEMBER_LENGTH_BEFORE')
                for block in iter(lambda:src.read(CHUNK),b''):
                    written+=len(block)
                    check(written<=len_expected,'MEMBER_READ_CAP')
                    dst.write(block)
                    h.update(block)
                check(identity(src)==initial and written==len_expected,'MEMBER_IDENTITY_CHANGED')
            files[rel]={'size':written,'sha256':h.hexdigest()}
    check(files[EXCEL]==EXCEL_OLD and hexof(canonical(files))==MEMBER_SHA,'BASE_MEMBER_MAP')
    with out.open('rb') as f:
        ident=identity(f)
        check(ident[2]==OLD_SIZE and hashlib.file_digest(f,'sha256').hexdigest()==ZIP_SHA and identity(f)==ident,
              'BASE_ARCHIVE_EXACT_COMPRESSION_OR_HEADER_MISMATCH')
    return files

def new_manifest(files,template_path):
    with ordinary_file(template_path).open('rb') as f:
        raw=f.read(70_000)
        check(identity(f)[2]==len(raw)==56357 and hexof(raw)==TEMPLATE_SHA,'SMALL_MANIFEST_TEMPLATE_PIN')
    body=json.loads(raw)
    check(body['files']=={} and body['source_commit']==CANDIDATE and body['uncompressed_bytes']==NEW_TOTAL,
          'TEMPLATE_SCOPE')
    updated=dict(files)
    updated[EXCEL]=EXCEL_NEW
    check(hexof(canonical(updated))==NEXT_MEMBERS,'SUCCESSOR_MEMBER_MAP')
    body['files']=updated
    encoded=(json.dumps(body,ensure_ascii=False,indent=2)+'\n').encode('utf-8')
    check(len(encoded)==1739515 and hexof(encoded)==NEXT_MANIFEST,'EXACT_SUCCESSOR_MANIFEST_BYTES')
    return encoded

def run(members,out,template):
    source=ordinary_dir(members)
    out=ordinary_dir(out)
    check(source!=out and not out.is_relative_to(source) and shutil.disk_usage(out).free>2_600_000_000,'SCRATCH_SCOPE')
    check(not list(out.iterdir()),'FRESH_OUTPUT_DIR')
    zip_path=out/ORIGINAL
    files=write_zip(source,zip_path)
    new=new_manifest(files,template)
    with (out/ACTUAL_NEW_MANIFEST).open('xb') as f:f.write(new)
    return {'base_sha256':ZIP_SHA,'base_bytes':OLD_SIZE,'base_member_map':MEMBER_SHA,'successor_manifest':NEXT_MANIFEST,
            'next_member_map':NEXT_MEMBERS,'verified_members':COUNTS,'py':sys.version.split()[0],
            'zlib_compile':zlib.ZLIB_VERSION,'zlib_runtime':zlib.ZLIB_RUNTIME_VERSION,
            'windows_native_probes':'NOT_RUN','no_existing_archive_needed':True,'no_publish':True}

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--members',type=Path,required=True)
    p.add_argument('--destination',type=Path,required=True)
    p.add_argument('--template',type=Path,default=HERE/'successor-manifest-template.json')
    args=p.parse_args()
    try:print(json.dumps(run(args.members,args.destination,args.template),sort_keys=True))
    except (Refuse,OSError,ValueError,KeyError,TypeError) as exc:
        print(json.dumps({'stage':'BRIDGE_REFUSED','reason':str(exc) if isinstance(exc,Refuse) else 'INPUT_OR_IO','exec':False},sort_keys=True))
        raise SystemExit(1) from None
