"""Recreate only the pinned internal .2 ZIP from the exact frozen .1 archive.
No product code, installer, office file or Windows executable is invoked.
"""
from __future__ import annotations
import argparse, base64, binascii, hashlib, json, os, runpy, stat, struct, tempfile, zlib
from pathlib import Path
from zipfile import ZipFile

BASE_SHA='a31422f4f820c0ebdb70dd35b7a1050ef8b2f36433f28397787ebd1b44b128f6'
RESULT_SHA='652a565fd3f4d32d397346e4c71bb5b121ac950f022491b7fb063150c70631cb'
PATCH_SHA='b3ad32604d8d78cb43225a2012d69b53d0b449c35ab0b3a6e63a9f0a2b9ae714'
BASE_SIZE=543_308_996
RESULT_SIZE=543_309_819
RESULT_ARCHIVE='Codex-Portable-v0.175.0-portable.2-windows-x64.zip'
NAME=b'Codex/home/skills/xlsx/scripts/recalc.py'
ENTRY_COUNT=9138
LOCAL_OFF=403_203_956
CENTRAL_OFF=542_245_279
OLD_COMP=3_387
NEW_COMP=4_210
OLD_PLAIN=10_126
NEW_PLAIN=12_888
INCREASE=NEW_COMP-OLD_COMP
OLD_CRC=217_904_2627
NEW_CRC=3_734_848_111
EOCD=struct.Struct('<4s4H2IH')
CENTRAL=struct.Struct('<4s6H3I5H2I')
LOCAL=struct.Struct('<4s5H3I2H')
EXTRA64=struct.Struct('<HHQQ')
BUF=1024*1024
REPARSE=0x400

identity_source=Path(__file__).with_name('owned_identity.py')
if hashlib.sha256(identity_source.read_bytes()).hexdigest()!='599d40c1faf29af8722f33075b47737c6d67ad5ca88ef0e7507907c34b6853c4':
    raise ValueError('UNVERIFIED_IDENTITY_HELPER')
identity=runpy.run_path(str(identity_source))['identity']


class Refuse(ValueError):
    pass


def need(ok, gate):
    if not ok: raise Refuse(gate)


def ordinary_chain(path, directory=False):
    p=path.absolute()
    need(p.resolve(strict=True)==p,'link_or_noncanonical_path')
    for index,node in enumerate((*reversed(p.parents),p)):
        info=node.lstat()
        need(not (getattr(info,'st_file_attributes',0)&REPARSE),'reparse_path')
        if node!=p or directory:need(stat.S_ISDIR(info.st_mode),'not_ordinary_directory')
        else:
            need(stat.S_ISREG(info.st_mode),'not_regular_input')
            with p.open('rb') as f:identity(f)
    return p


def signature(f):
    return identity(f)


def digest(f):
    f.seek(0)
    return hashlib.file_digest(f,'sha256').hexdigest()


def canonical(obj):
    return json.dumps(obj,sort_keys=True,separators=(',',':'),ensure_ascii=True).encode('ascii')


def unique_json(pairs):
    obj={}
    for k,v in pairs:
        need(k not in obj,'duplicate_manifest_key')
        obj[k]=v
    return obj


def payload(path):
    path=ordinary_chain(path)
    need(path.stat().st_size<8192,'capsule_size')
    raw=path.read_bytes()
    plan=json.loads(raw,object_pairs_hook=unique_json)
    need(set(plan)=={'format','old_archive_sha256','new_archive_sha256','member','deflated_b64'}
         and type(plan['format']) is int and plan['format']==1 and plan['old_archive_sha256']==BASE_SHA
         and plan['new_archive_sha256']==RESULT_SHA and plan['member']==NAME.decode('ascii')
         and raw==canonical(plan),'invalid_capsule_identity')
    zipped=base64.b64decode(plan['deflated_b64'],validate=True)
    need(len(zipped)==NEW_COMP and base64.b64encode(zipped).decode('ascii')==plan['deflated_b64'],'compressed_size')
    inflate=zlib.decompressobj(-zlib.MAX_WBITS)
    text=inflate.decompress(zipped,NEW_PLAIN+1)
    need(inflate.eof and not inflate.unconsumed_tail and not inflate.unused_data and len(text)==NEW_PLAIN
         and binascii.crc32(text)==NEW_CRC and hashlib.sha256(text).hexdigest()==PATCH_SHA,'compressed_payload_content')
    return zipped


def read_exact(f,n,gate):
    b=f.read(n)
    need(len(b)==n,gate)
    return b


def eocd(f):
    size=f.seek(0,os.SEEK_END)
    need(size==BASE_SIZE,'base_size')
    f.seek(-EOCD.size,os.SEEK_END)
    v=list(EOCD.unpack(read_exact(f,EOCD.size,'base_eocd_size')))
    need(v[:5]==[b'PK\x05\x06',0,0,ENTRY_COUNT,ENTRY_COUNT] and v[6]==CENTRAL_OFF
         and v[7]==0 and v[5]+v[6]+EOCD.size==size and v[5]<2*1024*1024,'base_eocd_layout')
    return v


def update_central(f,trailer):
    f.seek(CENTRAL_OFF)
    target=0
    previous=-1
    edited=bytearray()
    for _ in range(ENTRY_COUNT):
        r=list(CENTRAL.unpack(read_exact(f,CENTRAL.size,'central_header')))
        namelen,extra,comment=r[10:13]
        old_off=r[16]
        need(r[0]==b'PK\x01\x02' and 1<=namelen<=512 and extra==comment==r[13]==0
             and previous<old_off<CENTRAL_OFF and r[4]==8 and not(r[3]&~0x800),'central_shape')
        previous=old_off
        label=read_exact(f,namelen,'central_name')
        if label==NAME:
            need(target==0 and old_off==LOCAL_OFF and tuple(r[7:10])==(OLD_CRC,OLD_COMP,OLD_PLAIN),'old_target_central_record')
            target+=1
            r[7:10]=[NEW_CRC,NEW_COMP,NEW_PLAIN]
        elif old_off>LOCAL_OFF:
            r[16]+=INCREASE
        edited.extend(CENTRAL.pack(*r))
        edited.extend(label)
    need(target==1 and len(edited)==trailer[5] and f.tell()==CENTRAL_OFF+trailer[5],'complete_central_scope')
    return edited


def update_local(f,zipped):
    f.seek(LOCAL_OFF)
    r=list(LOCAL.unpack(read_exact(f,LOCAL.size,'target_local_header')))
    need(r[:4]==[b'PK\x03\x04',45,0,8] and tuple(r[6:])==(OLD_CRC,0xffffffff,0xffffffff,len(NAME),EXTRA64.size)
         and read_exact(f,len(NAME),'target_local_name')==NAME,'old_target_local_record')
    ext=EXTRA64.unpack(read_exact(f,EXTRA64.size,'zip64_local_record'))
    need(ext==(1,16,OLD_PLAIN,OLD_COMP),'zip64_local_sizes')
    old_end=f.tell()+OLD_COMP
    need(old_end==403_207_433,'known_replacement_extent')
    r[6]=NEW_CRC
    return LOCAL.pack(*r)+NAME+EXTRA64.pack(1,16,NEW_PLAIN,NEW_COMP)+zipped,old_end


def copy_extent(a,b,start,end):
    need(0<=start<end<=CENTRAL_OFF,'copy_range')
    a.seek(start)
    remaining=end-start
    while remaining:
        block=read_exact(a,min(BUF,remaining),'truncated_passthrough')
        b.write(block)
        remaining-=len(block)


def restore(base, capsule, destdir):
    base=ordinary_chain(base)
    destdir=ordinary_chain(destdir,directory=True)
    result=destdir/RESULT_ARCHIVE
    need(not result.exists() and not result.is_symlink(),'no_clobber_destination')
    data=payload(capsule)
    tmp=None
    try:
        with base.open('rb') as src:
            first=signature(src)
            need(first[2]==BASE_SIZE and digest(src)==BASE_SHA,'exact_frozen_base_pin')
            trailer=eocd(src)
            central=update_central(src,trailer)
            local,old_end=update_local(src,data)
            trailer[6]+=INCREASE
            with tempfile.NamedTemporaryFile(prefix='.owned-archive-delta-',dir=destdir,delete=False) as out:
                tmp=Path(out.name)
                copy_extent(src,out,0,LOCAL_OFF)
                out.write(local)
                copy_extent(src,out,old_end,CENTRAL_OFF)
                out.write(central)
                out.write(EOCD.pack(*trailer))
                out.flush()
            need(signature(src)==first and digest(src)==BASE_SHA,'base_unchanged_and_full_pin')
            with tmp.open('rb') as f:
                need(signature(f)[2]==RESULT_SIZE and digest(f)==RESULT_SHA,'exact_final_archive_pin')
            with ZipFile(tmp) as z:
                need(len(z.infolist())==ENTRY_COUNT and hashlib.sha256(z.read(NAME.decode('ascii'))).hexdigest()==PATCH_SHA,
                     'independent_zip_reader')
        if os.name=='nt':
            # Python documents FileExistsError on Windows if dest exists.
            # Absolute same-directory staging; no os.replace.
            tmp.rename(result)
        else:
            # Atomic and non-clobbering, then drop the temporary hardlink.
            os.link(tmp,result)
            tmp.unlink()
        tmp=None
        return {'bytes':RESULT_SIZE,'archive_sha256':RESULT_SHA,'entries':ENTRY_COUNT,
                'byte_exact':True,'base_sha256':BASE_SHA,'reused_native_results_for_result':False}
    finally:
        if tmp is not None:tmp.unlink(missing_ok=True)


if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('exact_frozen_base_zip',type=Path)
    ap.add_argument('sealed_delta_json',type=Path)
    ap.add_argument('empty_authorized_destination',type=Path)
    args=ap.parse_args()
    try:
        print(json.dumps(restore(args.exact_frozen_base_zip,args.sealed_delta_json,args.empty_authorized_destination),sort_keys=True))
    except (Refuse,ValueError,TypeError,zlib.error,OSError) as exc:
        # Only explicit fixed safe refusal classes; never emit host absolute paths.
        ap.exit(1,('REFUSED '+(str(exc) if isinstance(exc,Refuse) else type(exc).__name__)+'\n'))
