from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import ctypes
import json
import runpy
import unittest

D=Path(__file__).resolve().parent
r=runpy.run_path(str(D/"etw_calibrate.py"))
N=r["N"];E=r["E"]
S=N.SCOPE
M=runpy.run_path(str(D/"scope_receipt.py"))
base=dict(N.REQUEST_SCOPE,number_of_buffers=16,free_buffers=12)
expected=N.REQUEST_SCOPE

def report(actual=base,cpus=8):
    return S["scope_report"](actual,expected,logical_processors=cpus)


class ScopeTests(unittest.TestCase):
    def test_exact_and_fields_only(self):
        q=report(base|{"unreviewed_secret":"hidden"})
        self.assertTrue(q["strict_scope_accepted"])
        self.assertEqual(set(q),M["SCOPE_KEYS"])
        self.assertNotIn("hidden",json.dumps(q))
    def test_flags_missing_or_dependency_bit_not_granted(self):
        orig=N.FLAGS&~S["DISK_IO"]
        for value,code in ((orig&~S["DISK_FILENAME"],"MISSING_DISK_FILENAME_WITH_UNMET_SDK_DEPENDENCY"),
                           (orig|S["DISK_IO"],"EXTRA_DISK_BIT_MATCHES_SDK_DEPENDENCY_NOT_PROVED_NORMALIZATION")):
            q=S["scope_report"](base|{"enable_flags":value},expected|{"enable_flags":orig},logical_processors=8)
            self.assertFalse(q["strict_scope_accepted"])
            self.assertEqual(q["enable_flags"]["disk_dependency"],code)
    def test_explicit_mode_defaults_report_not_pass(self):
        orig=N.WINMODE&~S["HYBRID_STOP"]
        for bit in (S["HYBRID_STOP"],S["HYBRID_PERSIST"]):
            q=S["scope_report"](base|{"log_file_mode":orig|bit},expected|{"log_file_mode":orig},logical_processors=8)
            self.assertIsNotNone(q["log_mode"]["hybrid_default_compatible"])
            self.assertFalse(q["strict_scope_accepted"])
        q=report(base|{"log_file_mode":N.WINMODE|S["HYBRID_PERSIST"]|2})
        self.assertEqual(q["log_mode"]["disallowed_modes_present"],2)
        self.assertIsNone(q["log_mode"]["hybrid_default_compatible"])
        self.assertFalse(q["strict_scope_accepted"])
    def test_v2_explicit_disk_requirement_and_no_hybrid_mismatch(self):
        self.assertEqual(N.FLAGS,0x06020307)
        self.assertEqual(N.WINMODE,0x02400001)
        for bad in ({"enable_flags":N.FLAGS&~S["DISK_IO"]},
                    {"enable_flags":N.FLAGS&~S["DISK_FILENAME"]},
                    {"log_file_mode":N.WINMODE&~S["HYBRID_STOP"]},
                    {"log_file_mode":N.WINMODE|S["HYBRID_PERSIST"]}):
            q=report(base|bad)
            self.assertFalse(q["strict_scope_accepted"])
            self.assertIsNone(q["log_mode"]["hybrid_default_compatible"])
    def test_cap_unit_ambiguity_never_coerced(self):
        for lim in (0,65,None,False):
            q=report(base|{"maximum_file_size":lim})
            self.assertFalse(q["strict_scope_accepted"])
        self.assertTrue(report(base|{"maximum_file_size":0})["file_limit"]["unbounded"])
        q=report(base|{"maximum_file_size":65536,"log_file_mode":N.WINMODE|S["FILE_UNIT_KIB"]})
        self.assertEqual(q["file_limit"]["effective_unit"],"KIB_MODE_BIT_PRESENT")
        self.assertFalse(q["strict_scope_accepted"])
    def test_buffer_documented_normalization_in_bounds_no_larger_pool(self):
        q=report(base|{"buffer_size":128,"minimum_buffers":72,"maximum_buffers":72,
                       "number_of_buffers":72,"free_buffers":61},cpus=36)
        n=q["buffer_range"]["normalization_diagnostics"]
        self.assertTrue(q["strict_scope_accepted"])
        self.assertEqual(n["minimum"],"EQUALS_DOCUMENTED_CPU_FLOOR")
        self.assertEqual(n["maximum"],"CONSISTENT_WITH_RAISED_MINIMUM")
        self.assertEqual(n["buffer_kib"],"INCREASE_COMPATIBLE_WITH_DOCUMENTED_ROUNDING_NOT_PROVED")
        for bad in ({"buffer_size":129},{"maximum_buffers":129},{"number_of_buffers":65},{"free_buffers":17},
                    {"minimum_buffers":0},{"buffer_size":True}):
            self.assertFalse(report(base|bad)["strict_scope_accepted"])
    def test_receipt_order_allowlist_and_fail_closed(self):
        q=report(base|{"log_file_mode":N.WINMODE|S["HYBRID_PERSIST"]})
        first=dict(stage="EFFECTIVE_SCOPE_READBACK",scope=q,fixture_started=False,product_release="NOT_TESTED")
        end=dict(stage="EFFECTIVE_SCOPE_UNPROVED",product_release="NOT_TESTED",named_session_stopped=True)
        wire=lambda *rows:b"\n".join(M["PREFIX"]+json.dumps(x).encode("ascii") for x in rows)
        self.assertEqual(M["parse"](wire(first,end),7),(first,end))
        for b,rc in ((wire(end),7),(wire(first,end),0),(wire(first,first,end),7),
                     (wire(first|{"fixture_started":True},end),7),
                     (wire(first|{"scope":q|{"unreviewed_port":"secret"}},end),7)):
            with self.assertRaises(ValueError):M["parse"](b,rc)


class ParserTests(unittest.TestCase):
    def native_value(self, raw, *, flags, request):
        api=N.Native.__new__(N.Native)
        def size(event,_flags,_ctx,_count,_desc,s):
            ctypes.cast(s,ctypes.POINTER(N.U32))[0]=len(raw)
            return 0
        def read(event,_flags,_ctx,_count,_desc,n,dst):
            ctypes.memmove(dst,raw,n);return 0
        api.p_size=size;api.p_get=read
        p=N.EventRecord()
        p.header.flags=flags
        return api.value(ctypes.pointer(p),"TTID" if request=="THREAD_ID" else "FileKey",request)

    def test_ttid_semantics_not_address_width_confusion(self):
        self.assertEqual(self.native_value((41).to_bytes(4,"little"),flags=0x40,request="THREAD_ID"),41)
        self.assertEqual(self.native_value((41).to_bytes(8,"little"),flags=0x40,request="THREAD_ID"),41)
        for n,width,flag,kind in ((2**40,8,0x40,"THREAD_ID"),(41,8,0x20,"THREAD_ID"),
                (41,4,0x40,"POINTER"),(41,8,0x00,"POINTER"),(41,8,0x60,"POINTER")):
            with self.assertRaises(ValueError):self.native_value(n.to_bytes(width,"little"),flags=flag,request=kind)

    def test_fields_logged_not_raw_payload_or_path(self):
        w=E.Witness(10,11,12,frozenset(),frozenset(),frozenset(),frozenset(),2,0,True)
        e=E.Evidence(w)
        e.process(1,1,11,10);e.process(1,2,12,11);e.thread_event(1,12,1234)
        decode=E.Decoder(e)
        guid=next(k for k,v in E.GUIDS.items() if v=="file")
        record=N.EventRecord();record.header.provider=N.Guid.from_buffer_copy(guid.bytes_le)
        record.header.descriptor.opcode=71;record.header.descriptor.version=3
        record.header.process=12;record.header.thread=1234
        def value(_p,n,t):raise ValueError("Some untrusted payload and a user path")
        decode(SimpleNamespace(value=value),ctypes.pointer(record))
        self.assertEqual(decode.decode_field_failures,{"file:71:3:TTID":1})
        self.assertEqual(e.unresolved,1)


if __name__=="__main__":unittest.main(verbosity=2)
