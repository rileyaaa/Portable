"""Single-link regular owned file metadata, proven from the actual opened fd."""
from __future__ import annotations
import ctypes as C
from functools import lru_cache
from hashlib import file_digest
import os, stat

D=C.c_uint32
P=C.c_void_p

class ByHandle(C.Structure):
    # DWORD + 3 FILETIME (two DWORDs each) + six DWORD values: Win32 ABI.
    _fields_=[('attributes',D),('creation_low',D),('creation_high',D),
              ('access_low',D),('access_high',D),('write_low',D),('write_high',D),
              ('volume',D),('size_high',D),('size_low',D),('links',D),('index_high',D),('index_low',D)]

class FileId(C.Structure):
    # FILE_ID_INFO: volume serial number + a 128-bit file identifier.
    _fields_=[('volume',C.c_uint64),('file_id',C.c_ubyte*16)]

def win_identity_from_result(r,fid):
    if r.attributes & (0x400|0x10) or r.links!=1:
        raise ValueError('NOT_SINGLE_LINK_REGULAR_HANDLE')
    index=int.from_bytes(bytes(fid.file_id),'little')
    if not index:
        raise ValueError('UNVERIFIED_NATIVE_FILE_ID')
    return (fid.volume,index,(r.size_high<<32)|r.size_low,(r.write_high<<32)|r.write_low,r.links)

@lru_cache(maxsize=1)
def _api():
    if C.sizeof(ByHandle)!=52 or ByHandle.links.offset!=40 or C.sizeof(FileId)!=24 or FileId.file_id.offset!=8:
        raise ValueError('UNKNOWN_FILE_INFO_ABI')
    if os.name!='nt':
        raise ValueError('NOT_WINDOWS')
    dll=C.WinDLL('kernel32.dll',winmode=0x800,use_last_error=True)
    info=dll.GetFileInformationByHandle
    info.argtypes=(P,C.POINTER(ByHandle))
    info.restype=C.c_int
    dtype=dll.GetFileType
    dtype.argtypes=(P,)
    dtype.restype=D
    fid=dll.GetFileInformationByHandleEx
    fid.argtypes=(P,C.c_int,P,D)
    fid.restype=C.c_int
    return info,dtype,fid

def identity(file):
    if os.name=='nt':
        import msvcrt
        info,dtype,id_info=_api()
        handle=P(msvcrt.get_osfhandle(file.fileno()))
        r=ByHandle()
        if dtype(handle)!=1 or not info(handle,C.byref(r)):
            raise ValueError('WIN32_FILE_HANDLE_UNVERIFIED')
        fid=FileId()
        if not id_info(handle,18,C.byref(fid),C.sizeof(fid)):
            raise ValueError('FILE_ID_INFO_NOT_AVAILABLE')
        return win_identity_from_result(r,fid)
    s=os.fstat(file.fileno())
    if not stat.S_ISREG(s.st_mode) or s.st_nlink!=1:
        raise ValueError('NOT_SINGLE_LINK_REGULAR_HANDLE')
    return (s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns,s.st_nlink)

def hash_same_handle(file):
    prior=identity(file)
    hex_digest=file_digest(file,'sha256').hexdigest()
    if identity(file)!=prior:
        raise ValueError('FILE_CHANGED_DURING_HASH')
    return hex_digest
