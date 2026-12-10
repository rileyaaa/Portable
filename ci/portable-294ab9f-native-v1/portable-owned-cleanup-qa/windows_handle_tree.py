"""Windows x64 QA backend; fail closed on unsupported API, bad metadata or OS denial."""
from __future__ import annotations
import contextlib as c
import ctypes as C
from functools import lru_cache
from pathlib import Path, PureWindowsPath
import os,struct
from owned_tree import Denied,Entry,Meta,MAX_ENTRIES,component,need

U32=C.c_uint32
I32=C.c_int32
U64=C.c_uint64
P=C.c_void_p
US=C.c_uint16

DISK_FILE=1
ATTR_DIRECTORY=0x10
ATTR_REPARSE=0x400
ATTR_READONLY=1

FILE_LIST_DIRECTORY=1
FILE_TRAVERSE=0x20
FILE_READ_ATTRIBUTES=0x80
DELETE=0x10000
READ_CONTROL=0x20000
SYNCHRONIZE=0x100000
FILE_SHARE_READ=1
FILE_SHARE_WRITE=2
FILE_SHARE_DELETE=4
FILE_OPEN=1
FILE_CREATE=2
FILE_CREATED=2
FILE_SYNCHRONOUS_IO_NONALERT=0x20
FILE_OPEN_REPARSE_POINT=0x200000
FILE_DIRECTORY_FILE=1
OBJ_CASE_INSENSITIVE=0x40
OBJ_DONT_REPARSE=0x1000
STATUS_OBJECT_NAME_NOT_FOUND=0xC0000034
READ_INFO=SYNCHRONIZE|READ_CONTROL|FILE_READ_ATTRIBUTES
DIR_ACCESS=FILE_LIST_DIRECTORY|FILE_TRAVERSE
ERROR_NO_MORE_FILES=18
DISPOSITION_DELETE=1
DISPOSITION_IGNORE_READONLY=0x10
# No POSIX semantics, forced image behavior, on-close fallback, or attribute rewrite.
ENTRY_LIMIT=256*1024

class NativeOpenDenied(Denied):
    def __init__(self, code, tag):
        self.ntstatus=code & 0xffffffff
        super().__init__(tag)

class Uni(C.Structure):
    _fields_=[('size',US),('max',US),('ptr',P)]
class Obj(C.Structure):
    _fields_=[('size',U32),('root',P),('name',C.POINTER(Uni)),('flags',U32),
              ('sd',P),('sqos',P)]
class Io(C.Structure):
    _fields_=[('status_or_pointer',P),('info',C.c_size_t)]
class Id(C.Structure):
    _fields_=[('volume',U64),('key',C.c_ubyte*16)]
class Standard(C.Structure):
    _fields_=[('allocation',U64),('size',U64),('links',U32),
              ('delete_pending',C.c_ubyte),('directory',C.c_ubyte)]
class Basic(C.Structure):
    _fields_=[('born',U64),('access',U64),('write',U64),('change',U64),('attributes',U32)]
class Tag(C.Structure):
    _fields_=[('attributes',U32),('tag',U32)]

def aliases(file_id, volume):
    need(len(file_id)==16 and any(file_id) and isinstance(volume,int),'NO_STRONG_FILE_ID')
    return (volume,bytes(file_id))

def batch(raw,volume):
    """Parse Microsoft FILE_ID_EXTD_DIR_INFO, fixed header 88 bytes plus counted UTF-16."""
    off=0
    rows=[]
    while True:
        need(off+88<=len(raw) and len(rows)<MAX_ENTRIES,'ENUM_LAYOUT')
        size,_,_,_,_,_,_,_,attrs,n,_,tag,fid=struct.unpack_from('<II6Q4I16s',raw,off)
        real=off+88+n
        span=(off+size) if size else len(raw)
        need(n>0 and n%2==0 and n<=480 and real<=span<=len(raw) and
             (not size or (size%8==0 and span+88<=len(raw))), 'ENUM_LAYOUT')
        name=raw[off+88:real].decode('utf-16-le','strict')
        if name not in ('.','..'):
            rows.append(Entry(component(name),aliases(fid,volume),bool(attrs&ATTR_DIRECTORY),
                              bool(attrs&ATTR_REPARSE or tag)))
        if not size: return rows
        off+=size

def api(lib,name,result,*params):
    f=getattr(lib,name)
    f.argtypes=params
    f.restype=result
    return f

def win_error(error):
    codes={2:'WINDOWS_FILE_NOT_FOUND',3:'WINDOWS_PATH_NOT_FOUND',5:'WINDOWS_ACCESS_DENIED',
           19:'WINDOWS_MEDIA_WRITE_PROTECTED',32:'WINDOWS_SHARING_VIOLATION',
           33:'WINDOWS_LOCK_VIOLATION',50:'WINDOWS_NOT_SUPPORTED',87:'WINDOWS_API_NOT_SUPPORTED',
           145:'WINDOWS_DIR_NOT_EMPTY',303:'WINDOWS_DELETE_PENDING',4390:'WINDOWS_REPARSE_UNVERIFIED'}
    return codes.get(error,'WINDOWS_UNKNOWN_IO_ERROR')

@lru_cache(maxsize=1)
def native():
    need(os.name=='nt' and C.sizeof(P)==8 and C.sizeof(C.c_wchar)==2 and
         C.sizeof(Uni)==16 and C.sizeof(Obj)==48 and Obj.root.offset==8 and Obj.flags.offset==24
         and C.sizeof(Io)==16 and C.sizeof(Id)==24 and C.sizeof(Standard)==24
         and C.sizeof(Basic)==40 and C.sizeof(Tag)==8,'NATIVE_WINDOWS_X64_ABI_REQUIRED')
    k=C.WinDLL('kernel32.dll',winmode=0x800,use_last_error=True)
    a=C.WinDLL('advapi32.dll',winmode=0x800,use_last_error=True)
    n=C.WinDLL('ntdll.dll',winmode=0x800,use_last_error=True)
    return {
        'absolute':api(k,'CreateFileW',P,C.c_wchar_p,U32,U32,P,U32,U32,P),
        'drive':api(k,'GetDriveTypeW',U32,C.c_wchar_p),
        'fs':api(k,'GetVolumeInformationByHandleW',I32,P,P,U32,P,P,P,P,U32),
        'close':api(k,'CloseHandle',I32,P),
        'type':api(k,'GetFileType',U32,P),
        'get':api(k,'GetFileInformationByHandleEx',I32,P,I32,P,U32),
        'set':api(k,'SetFileInformationByHandle',I32,P,I32,P,U32),
        'free':api(k,'LocalFree',P,P),
        'current':api(k,'GetCurrentProcess',P),
        'token':api(a,'OpenProcessToken',I32,P,U32,C.POINTER(P)),
        'tinfo':api(a,'GetTokenInformation',I32,P,I32,P,U32,C.POINTER(U32)),
        'security':api(a,'GetSecurityInfo',U32,P,I32,U32,C.POINTER(P),P,P,P,C.POINTER(P)),
        'sid_valid':api(a,'IsValidSid',I32,P),
        'sid_len':api(a,'GetLengthSid',U32,P),
        'open':api(n,'NtCreateFile',I32,C.POINTER(P),U32,C.POINTER(Obj),C.POINTER(Io),
                   P,U32,U32,U32,U32,P,U32),
        'dos':api(n,'RtlNtStatusToDosError',U32,I32)
    }

class Windows:
    windows=True
    def __init__(self):
        self.f=native()
        self.sid=self.user_sid()

    def check(self,ok):
        if not ok: raise Denied(win_error(C.get_last_error()))

    def sid_bytes(self,sid):
        need(sid and self.f['sid_valid'](sid),'INVALID_OWNER_SID')
        n=self.f['sid_len'](sid)
        need(8<=n<=68,'INVALID_OWNER_SID')
        return C.string_at(sid,n)

    def user_sid(self):
        tok=P()
        self.check(self.f['token'](self.f['current'](),8,C.byref(tok)))
        try:
            b=C.create_string_buffer(256)
            size=U32()
            self.check(self.f['tinfo'](tok,1,b,len(b),C.byref(size)))
            need(C.sizeof(P)<=size.value<=len(b),'TOKEN_USER_LAYOUT')
            sid=P.from_buffer(b).value
            base=C.addressof(b)
            need(sid is not None and base<=sid<=base+size.value-8,'TOKEN_USER_LAYOUT')
            data=self.sid_bytes(sid)
            need(sid+len(data)<=base+size.value,'TOKEN_USER_LAYOUT')
            return data
        finally: self.check(self.f['close'](tok))

    def owner_ok(self,h):
        sid=P()
        desc=P()
        rv=self.f['security'](h,1,1,C.byref(sid),None,None,None,C.byref(desc))
        try:
            if rv: raise Denied(win_error(rv))
            return self.sid_bytes(sid)==self.sid
        finally:
            if desc.value: need(not self.f['free'](desc),'OWNER_DESCRIPTOR_FREE_FAILED')

    def query(self,h,i,struct_type):
        o=struct_type()
        self.check(self.f['get'](h,i,C.byref(o),C.sizeof(o)))
        return o

    def root_bits(self,h):
        need(self.f['type'](h)==DISK_FILE,'NOT_LOCAL_DISK_FILE')
        t=self.query(h,9,Tag)
        i=self.query(h,18,Id)
        return t,aliases(bytes(i.key),i.volume)

    def meta(self,h):
        t,key=self.root_bits(h)
        s=self.query(h,1,Standard)
        b=self.query(h,0,Basic)
        directory=bool(t.attributes&ATTR_DIRECTORY)
        need(bool(s.directory)==directory and t.attributes==b.attributes and b.born,'MISMATCHED_FILE_METADATA')
        return Meta(key,directory,not directory, bool(t.attributes&ATTR_REPARSE or t.tag),
                    bool(t.attributes&ATTR_READONLY),self.owner_ok(h),
                    s.links if not directory else 0,b.born,bool(s.delete_pending))

    @c.contextmanager
    def relative(self,parent,name,access,share,disposition=FILE_OPEN,directory_create=False):
        # One component only. Ancestors are already-opened directory handles held without FILE_SHARE_DELETE.
        component(name)
        raw=name.encode('utf-16-le','strict')
        need(0<len(raw)<=480,'NATIVE_NAME_LIMIT')
        b=C.create_string_buffer(raw+b'\0\0')
        u=Uni(len(raw),len(raw)+2,C.addressof(b))
        obj=OBJ_CASE_INSENSITIVE|(OBJ_DONT_REPARSE if directory_create else 0)
        o=Obj(C.sizeof(Obj),parent,C.pointer(u),obj,None,None)
        ret=P()
        io=Io()
        # Microsoft lists compatible directory *create* options separately from
        # the no-follow open flag. Object-manager no-reparse is the create guard.
        options=FILE_SYNCHRONOUS_IO_NONALERT|(FILE_DIRECTORY_FILE if directory_create else FILE_OPEN_REPARSE_POINT)
        status=self.f['open'](C.byref(ret),access,C.byref(o),C.byref(io),None,0,share,
                              disposition,options,None,0)
        if status<0: raise NativeOpenDenied(status,win_error(self.f['dos'](status)))
        need(ret.value not in (None,P(-1).value),'NATIVE_HANDLE_MISSING')
        try:
            if directory_create: need(io.info==FILE_CREATED,'NOT_EXCLUSIVE_DIRECTORY_CREATE')
            yield ret.value
        finally: self.check(self.f['close'](ret))

    @c.contextmanager
    def anchor(self,parent):
        path=PureWindowsPath(parent)
        drive=path.anchor
        need(len(drive)==3 and drive[0].isascii() and drive[0].isalpha() and drive[1:]==':\\'
             and len(path.parts)>=2 and Path(parent).resolve(strict=True)==Path(parent),'ANCHOR_NOT_CANONICAL_LOCAL')
        need(self.f['drive'](drive)==3,'ANCHOR_NOT_FIXED_LOCAL_DISK')
        start=self.f['absolute']('\\\\?\\'+drive,READ_INFO|DIR_ACCESS,FILE_SHARE_READ|FILE_SHARE_WRITE,
                                 None,3,0x02000000|0x00200000,None)
        self.check(start not in (None,P(-1).value))
        with c.ExitStack() as stack:
            stack.callback(lambda: self.check(self.f['close'](start)))
            vol=self.root_bits(start)[1][0]
            current=start
            for part in path.parts[1:]:
                current=stack.enter_context(self.relative(current,part,READ_INFO|DIR_ACCESS,
                                                          FILE_SHARE_READ|FILE_SHARE_WRITE))
                t,key=self.root_bits(current)
                need(key[0]==vol and bool(t.attributes&ATTR_DIRECTORY) and
                     not t.attributes&ATTR_REPARSE and not t.tag,'ANCHOR_REPARSE_OR_VOLUME_CHANGED')
            fs=C.create_unicode_buffer(65)
            self.check(self.f['fs'](current,None,0,None,None,None,fs,len(fs)))
            need(fs.value in {'NTFS','ReFS'},'ANCHOR_FILESYSTEM_NOT_SUPPORTED')
            yield current

    def anchor_again(self,h):
        return c.nullcontext(h)

    def create(self,parent,name):
        return self.relative(parent,name,READ_INFO|DIR_ACCESS|DELETE,
                             FILE_SHARE_READ|FILE_SHARE_WRITE,FILE_CREATE,True)

    def open(self,parent,e):
        return self.relative(parent,e.name,READ_INFO|DELETE|(DIR_ACCESS if e.is_dir else 0),
                             (FILE_SHARE_READ|FILE_SHARE_WRITE) if e.is_dir else FILE_SHARE_READ)

    def entries(self,h):
        t,key=self.root_bits(h)
        need(t.attributes&ATTR_DIRECTORY and not t.attributes&ATTR_REPARSE and not t.tag,
             'NOT_ORDINARY_ENUM_DIRECTORY')
        rows=[]
        for i in range(MAX_ENTRIES+1):
            buf=C.create_string_buffer(ENTRY_LIMIT)
            if not self.f['get'](h,20 if i==0 else 19,buf,len(buf)):
                code=C.get_last_error()
                if code==ERROR_NO_MORE_FILES:return rows
                raise Denied(win_error(code))
            rows.extend(batch(buf.raw,key[0]))
            need(len(rows)<=MAX_ENTRIES,'ENTRY_CAP')
        raise Denied('ENUM_BATCH_CAP')

    def lookup(self,h,name):
        # Only exact STATUS_OBJECT_NAME_NOT_FOUND for this single component is absence.
        # Access denied, sharing violation, delete pending and a broken ancestor are not absence.
        try:
            with self.relative(h,name,FILE_READ_ATTRIBUTES|SYNCHRONIZE,
                               FILE_SHARE_READ|FILE_SHARE_WRITE|FILE_SHARE_DELETE) as x:
                t,key=self.root_bits(x)
                return Entry(name,key,bool(t.attributes&ATTR_DIRECTORY),bool(t.attributes&ATTR_REPARSE or t.tag))
        except NativeOpenDenied as exc:
            if exc.ntstatus==STATUS_OBJECT_NAME_NOT_FOUND:return None
            raise

    def delete(self,parent,h,e,exception):
        # Disposition applies to precisely the held handle, so there's no later path unlink.
        # The standard scheduler checks ACL, sharing, inherited policy and delete status.
        d=U32(DISPOSITION_DELETE|(DISPOSITION_IGNORE_READONLY if exception else 0))
        self.check(self.f['set'](h,21,C.byref(d),C.sizeof(d)))
