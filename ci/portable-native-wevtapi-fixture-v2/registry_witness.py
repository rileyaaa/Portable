"""Synthetic registry witness only. No arbitrary keys or output."""
import ctypes as C
import re
import etw_native as N
U32=C.c_uint32; I32=C.c_int32; P=C.c_void_p
SYSTEM_WINMODE=0x800
QW=chr(92)

class RegistryWitness:
    def __init__(self):
        k=C.WinDLL("kernel32.dll",use_last_error=True,winmode=SYSTEM_WINMODE)
        a=C.WinDLL("advapi32.dll",use_last_error=True,winmode=SYSTEM_WINMODE)
        def fn(lib,name,args,res):
            f=getattr(lib,name);f.argtypes=args;f.restype=res;return f
        self.close=fn(k,"CloseHandle",[P],I32)
        self.getproc=fn(k,"GetCurrentProcess",[],P)
        self.current=fn(a,"OpenProcessToken",[P,U32,C.POINTER(P)],I32)
        self.token=fn(a,"GetTokenInformation",[P,I32,P,U32,C.POINTER(U32)],I32)
        self.to_sid=fn(a,"ConvertSidToStringSidW",[P,C.POINTER(P)],I32)
        self.free=fn(k,"LocalFree",[P],P)
        self.create_key=fn(a,"RegCreateKeyExW",[P,C.c_wchar_p,U32,C.c_wchar_p,U32,U32,P,C.POINTER(P),C.POINTER(U32)],I32)
        self.open_key=fn(a,"RegOpenKeyExW",[P,C.c_wchar_p,U32,U32,C.POINTER(P)],I32)
        self.set_value=fn(a,"RegSetValueExW",[P,C.c_wchar_p,U32,U32,P,U32],I32)
        self.close_key=fn(a,"RegCloseKey",[P],I32)
        self.del_key=fn(a,"RegDeleteKeyW",[P,C.c_wchar_p],I32)

    def sid(self):
        k=P();n=U32()
        if not self.current(self.getproc(),8,C.byref(k)):raise N.TraceError("TOKEN_QUERY")
        try:
            self.token(k,1,None,0,C.byref(n)) # TokenUser
            if not 0<n.value<=16_384:raise N.TraceError("TOKEN_SIZE")
            raw=C.create_string_buffer(n.value)
            if not self.token(k,1,raw,n.value,C.byref(n)):raise N.TraceError("TOKEN_QUERY")
            sid=C.cast(raw,C.POINTER(P))[0]
            s=P()
            if not self.to_sid(sid,C.byref(s)):raise N.TraceError("TOKEN_SID_QUERY")
            try:value=C.wstring_at(s)
            finally:self.free(s)
            if not re.fullmatch(r"S-1-[0-9-]{2,160}",value):raise N.TraceError("TOKEN_SID_VALUE")
            return value
        finally:self.close(k)

    def registry(self,key):
        if not re.fullmatch(r"PortableTypedETW-[0-9a-f]{32}",key):raise N.TraceError("CONTROL_NAME")
        name="Software"+QW+key
        # Predefined HKEY constants are sign-extended LONGs in the Windows SDK.
        hkcu=P(C.c_int32(0x80000001).value)
        h=P();new=U32()
        # Volatile key is not retained after the runner's user hive unload.
        rc=self.create_key(hkcu,name,0,None,1,2,None,C.byref(h),C.byref(new))
        if rc:raise N.TraceError("CONTROL_REGISTRY_OPEN",rc)
        if new.value!=1: # REG_CREATED_NEW_KEY; never alter a prior key.
            self.close_key(h)
            raise N.TraceError("CONTROL_REGISTRY_COLLISION")
        try:
            data="synthetic fixture".encode("utf-16-le")+b"\x00\x00"
            b=C.create_string_buffer(data)
            rc=self.set_value(h,"Witness",0,1,b,len(data))
            if rc:raise N.TraceError("CONTROL_REGISTRY_WRITE",rc)
        finally:
            rc=self.close_key(h)
            rd=self.del_key(hkcu,name)
            if rc or rd:raise N.TraceError("CONTROL_REGISTRY_CLEANUP",rc or rd)

    def registry_absent(self,key):
        if not re.fullmatch(r"PortableTypedETW-[0-9a-f]{32}",key):raise N.TraceError("CONTROL_NAME")
        h=P()
        hkcu=P(C.c_int32(0x80000001).value)
        rc=self.open_key(hkcu,"Software"+QW+key,0,1,C.byref(h))
        if rc==0 and self.close_key(h):raise N.TraceError("CONTROL_REGISTRY_QUERY_CLOSE")
        if rc not in (0,2):raise N.TraceError("CONTROL_REGISTRY_QUERY",rc)
        return rc==2
