from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import ctypes as C
import runpy
import subprocess
import sys
import unittest
from unittest.mock import patch

D=Path(__file__).resolve().parent
runner=runpy.run_path(str(D/"etw_calibrate.py"))
N=runner["N"]
E=runner["E"]
SRC=r"C:\qa\entry.pending"
DEST=r"C:\qa\entry.arrived"
DLL=r"C:\Python\DLLs\winsound.pyd"
REG=r"\REGISTRY\USER\S-1-5-2\Software\PortableEtwCal-test"
w=E.Witness(10,11,12,E.aliases(SRC),E.aliases(DEST),E.aliases(DLL),E.aliases(REG),2,0,True)
STOP=dict(events_lost=0,log_buffers_lost=0,realtime_buffers_lost=0,buffers_written=5,log_file_mode=N.WINMODE)
READ=dict(events_lost=0,buffers_lost=0,buffers_written=5,buffers_read=5,buffer_callbacks=5,
          records=175,start_time=100,end_time=200,log_file_mode=N.WINMODE,pointer_size=8,
          raw_size=320000,complete=True)


def evidence(w=w,*,ren_obj=100,read_key=300,rename_end=True,rename_rc=0,registry=True):
    e=E.Evidence(w)
    e.process(1,1,11,10);e.process(1,2,12,11)
    e.thread_event(1,12,1100);e.image(12,DLL)
    for op,t,irp,obj,key,path,rc in ((64,10,51,100,None,SRC,0),(68,20,52,100,300,None,0),
                                     (71,30,53,ren_obj,300,None,rename_rc),(64,40,54,101,None,DEST,0),
                                     (67,50,55,101,read_key,None,0)):
        e.file_begin(op,t,1100,irp,obj,key,path)
        if op!=71 or rename_end:e.file_end(t+5,irp,rc)
    e.registry(22,0,0,7,REG,0)
    if registry:e.registry(14,12,1100,7,"Witness",0)
    e.registry(23,0,0,7,REG,0)
    e.thread_event(2,12,1100)
    e.process(2,70,12,None);e.process(2,80,11,None)
    return e


class TestEvidence(unittest.TestCase):
    def check(self,o,controller=STOP,read=READ,**kw):
        params=dict(cap=False,stop=True,max_size=N.HARD_BYTES)
        return E.outcome(o.w,o,controller,read,**(params|kw))

    def test_only_fixture_with_matching_counters(self):
        code,seen=self.check(evidence())
        self.assertEqual(code,"FIXTURE_CALIBRATED_ONLY")
        self.assertTrue(all(seen.values()))
        self.assertNotIn("RELEASE",code)
    def test_file_rename_needs_completed_operation_and_destination_identity(self):
        for args in (dict(ren_obj=499),dict(read_key=123),dict(rename_end=False),dict(rename_rc=0xc0000022),
                     dict(w=replace(w,before_after_identity=False))):
            code,seen=self.check(evidence(**args))
            self.assertEqual(code,"FIXTURE_COVERAGE_UNVERIFIED")
            self.assertFalse(seen["rename_same_object_key_and_destination"])
    def test_job_counts_missing_registry_and_spoofed_parent_fail(self):
        self.assertEqual(self.check(evidence(w=replace(w,job_total=3)))[0],"FIXTURE_COVERAGE_UNVERIFIED")
        self.assertEqual(self.check(evidence(registry=False))[0],"FIXTURE_COVERAGE_UNVERIFIED")
        self.assertEqual(self.check(evidence(w=replace(w,controller=99)))[0],"FIXTURE_COVERAGE_UNVERIFIED")
    def test_stop_scope_file_consumer_incompleteness(self):
        self.assertEqual(self.check(evidence(),**{"stop":False})[0],"SESSION_STOP_UNPROVED")
        self.assertEqual(self.check(evidence(),cap=True)[0],"CAPACITY_UNVERIFIED")
        for r in (dict(READ,complete=False),dict(READ,buffers_read=4),dict(READ,buffer_callbacks=4),
                  dict(READ,end_time=0),dict(READ,pointer_size=4)):
            self.assertEqual(self.check(evidence(),read=r)[0],"CONSUMER_COMPLETENESS_UNVERIFIED")
        self.assertEqual(self.check(evidence(),read=dict(READ,raw_size=N.HARD_BYTES))[0],"CAPACITY_UNVERIFIED")
    def test_documented_two_loss_sources_never_inferred_zero(self):
        for k in ("events_lost","log_buffers_lost","realtime_buffers_lost"):
            for v in (None,False,1):
                self.assertEqual(self.check(evidence(),STOP|{k:v})[0],"PRODUCER_LOSS_OR_UNKNOWN")
        for k in ("events_lost","buffers_lost"):
            self.assertEqual(self.check(evidence(),read=READ|{k:1})[0],"ETL_HEADER_LOSS_OR_UNKNOWN")


class FakeNative:
    def __init__(self,collision=0,wrong_flags=False,absent=N.INSTANCE_NOT_FOUND):
        self.calls=[]
        self.collision=collision
        self.wrong_flags=wrong_flags
        self.absent=absent

    def start(self,ref,name,buffer):
        self.calls.append(("start",name))
        if self.collision:return self.collision
        C.cast(ref,C.POINTER(N.U64))[0]=247
        p=N.Properties.from_buffer(buffer)
        self.starting=N.Properties.from_buffer_copy(bytes(p))
        return 0

    def control(self,id,name,buffer,op):
        self.calls.append((op,id,name))
        if id==0:return self.absent
        p=N.Properties.from_buffer(buffer)
        for k in ("enable_flags","log_file_mode","maximum_file_size","minimum_buffers","maximum_buffers","buffer_size"):
            setattr(p,k,getattr(self.starting,k))
        p.number_of_buffers=p.minimum_buffers
        p.free_buffers=p.number_of_buffers
        if op==0 and self.wrong_flags:p.enable_flags=1
        return 0


class TestController(unittest.TestCase):
    def test_x64_abi_offsets(self):N.verify_abi()
    def test_own_only_named_non_circular_query_and_stop(self):
        with TemporaryDirectory() as where:
            a=FakeNative()
            t=N.OwnedSession(a,Path(where)/"test.etl")
            with t:
                self.assertEqual(t.query()["enable_flags"],N.FLAGS)
                self.assertEqual(a.starting.log_file_mode,N.WINMODE)
            self.assertTrue(t.stop_verified)
            self.assertIn((1,247,None),a.calls)
            self.assertNotIn((1,0,N.SESSION),a.calls)
            self.assertIn((0,0,N.SESSION),a.calls)
    def test_foreign_collision_never_stops_someone_elses_logger(self):
        with TemporaryDirectory() as where:
            a=FakeNative(collision=183)
            with self.assertRaisesRegex(N.TraceError,"START_REFUSED"):
                with N.OwnedSession(a,Path(where)/"trace.etl"):pass
            self.assertEqual(a.calls,[("start",N.SESSION)])
    def test_scope_mismatch_still_stops_owned_session(self):
        with TemporaryDirectory() as where:
            a=FakeNative(wrong_flags=True)
            t=N.OwnedSession(a,Path(where)/"trace.etl")
            with self.assertRaisesRegex(N.TraceError,"EFFECTIVE_SCOPE_UNPROVED"):
                with t:pass
            self.assertTrue(t.stop_verified)
            self.assertIn((1,247,None),a.calls)
    def test_rejected_scope_is_reported_before_fixture_or_owned_stop(self):
        with TemporaryDirectory() as where:
            a=FakeNative(wrong_flags=True)
            reported=[]
            def witness(q):reported.append((q,list(a.calls)))
            t=N.OwnedSession(a,Path(where)/"trace.etl",on_scope=witness)
            with self.assertRaisesRegex(N.TraceError,"EFFECTIVE_SCOPE_UNPROVED"):
                with t:
                    raise AssertionError("Fixture gate was not closed")
            self.assertEqual(len(reported),1)
            payload,calls=reported[0]
            self.assertFalse(payload["strict_scope_accepted"])
            self.assertEqual(payload["enable_flags"]["actual"],1)
            self.assertNotIn((1,247,None),calls)
            self.assertTrue(t.stop_verified)
    def test_cap_sample_and_shutdown_on_exception(self):
        with TemporaryDirectory() as where:
            a=FakeNative()
            file=Path(where)/"trace.etl"
            t=N.OwnedSession(a,file)
            with self.assertRaisesRegex(N.TraceError,"ETL_SAMPLE_LIMIT"):
                with t:
                    with file.open("xb") as f:f.truncate(N.SOFT_BYTES)
                    t.sample()
            self.assertTrue(t.cap_hit)
            self.assertTrue(t.stop_verified)
    def test_cleanup_owns_only_private_calibration_files(self):
        with TemporaryDirectory() as where:
            root=Path(where)/"fixture";root.mkdir()
            for member in ("package-fixture","outside-fixture"):(root/member).mkdir()
            (root/"package-fixture/entry.pending").write_bytes(b"a")
            (root/"outside-fixture/entry.arrived").write_bytes(b"b")
            foreign=Path(where)/"foreign";foreign.write_bytes(b"c")
            (root/"outside-fixture/unapproved").write_bytes(b"no")
            with self.assertRaisesRegex(N.TraceError,"CLEANUP_FILE_UNPROVED"):runner["limited_cleanup"](root)
            self.assertEqual(foreign.read_bytes(),b"c")
            (root/"outside-fixture/unapproved").unlink()
            runner["limited_cleanup"](root)
            self.assertFalse(root.exists())
            self.assertTrue(foreign.exists())
    def test_hard_reader_timeout_fails_closed_without_trace_controller(self):
        with TemporaryDirectory() as where:
            root=Path(where)
            (root/"window.etl").write_bytes(b"fake synthetic local")
            callback=runner["bounded_consumer"]
            with patch.dict(callback.__globals__,child_environment=lambda:{"PATH":""}):
                with patch.object(subprocess,"run",side_effect=subprocess.TimeoutExpired("reader",17)):
                    with self.assertRaisesRegex(N.TraceError,"CONSUMER_HARD_DEADLINE"):callback(root,w)
            self.assertTrue((root/"window.etl").is_file())
    def test_refuses_native_outside_runner(self):
        r=subprocess.run([sys.executable,"-I","-B",str(D/"etw_calibrate.py")],
                         env={},capture_output=True,check=False)
        self.assertEqual(r.returncode,7)
        self.assertIn(b'"stage":"DISPOSABLE_WINDOWS_REQUIRED"',r.stdout)


if __name__=="__main__":unittest.main(verbosity=2)
