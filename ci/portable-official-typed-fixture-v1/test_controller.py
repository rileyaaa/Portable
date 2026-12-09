import ctypes as C
from pathlib import Path,PureWindowsPath
import json
import os
import tempfile
import unittest
from uuid import UUID
import typed_controller as t

class Trace:
    def __init__(self, owner_path, *, foreign=False, degraded_scope=False, live_loss=0,
                 stop_loss=0, bad_stop=False, name_returns_after=False, guid_mismatch=False):
        self.etl=owner_path
        self.foreign=foreign
        self.degraded_scope=degraded_scope
        self.live_loss=live_loss
        self.stop_loss=stop_loss
        self.bad_stop=bad_stop
        self.name_returns_after=name_returns_after
        self.guid_mismatch=guid_mismatch
        self.actions=[]
        self.buffers=0
        self.ended=False

    def start(self, handle, name, b):
        self.actions.append(("START",name))
        t.N.U64.from_address(C.cast(handle,C.c_void_p).value).value=92
        self.guid=t.N.Properties.from_buffer(b).wnode.guid.uuid()
        self.etl.write_bytes(b"synthetic byte receipt, not ETL")
        return 0

    def control(self, h, name, b, op):
        self.actions.append(("QUERY" if op==0 else "STOP",h))
        if not h:
            return 0 if self.foreign or self.ended and self.name_returns_after else 4201
        assert h==92 and name is None
        p=t.N.Properties.from_buffer(b)
        p.wnode.guid=t.N.Guid.from_buffer_copy((UUID(int=42) if self.guid_mismatch and op==0 else self.guid).bytes_le)
        for key,val in t.SCOPE.items():setattr(p,key,val)
        if self.degraded_scope:p.enable_flags=0
        self.buffers+=1
        p.number_of_buffers=16;p.free_buffers=8;p.buffers_written=self.buffers
        p.events_lost=self.stop_loss if op==1 else self.live_loss
        if op==1:self.ended=True
        return 5 if op==1 and self.bad_stop else 0

    def processor_sample(self):return 8

class Tests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.tmp=Path(tmp.name)
        self.addCleanup(tmp.cleanup)

    def owner(self, **cfg):
        e=self.tmp/"window.etl"
        api=Trace(e,**cfg)
        o=t.Owner(api,e)
        return o,api

    def capture(self,o):
        with o as bound:
            x=bound.checkpoint();y=bound.checkpoint();z=bound.checkpoint()
        return o.final(x,y,z)

    def test_exact_owner_scope_and_stop_uses_only_handle(self):
        own,api=self.owner()
        self.assertGreater(self.capture(own),0)
        self.assertEqual(api.actions[0],("QUERY",0))
        self.assertEqual(api.actions[1],("START",t.N.SESSION))
        self.assertEqual([row for row in api.actions if row[0]=="STOP"],[("STOP",92)])
        self.assertTrue(own.stop_verified)
        self.assertEqual(own.captured_hash,t.sha(own.etl,cap=100))

    def test_foreign_never_starts_or_stops(self):
        own,api=self.owner(foreign=True)
        with self.assertRaisesRegex(ValueError,"NAMED_SESSION"):self.capture(own)
        self.assertEqual(api.actions,[("QUERY",0)])

    def test_scope_change_stops_own_only_never_runs_fixture(self):
        own,api=self.owner(degraded_scope=True)
        with self.assertRaisesRegex(ValueError,"EFFECTIVE_SCOPE"):self.capture(own)
        self.assertIn(("STOP",92),api.actions)

    def test_guid_mismatch_in_query_does_not_admit_capture(self):
        own,api=self.owner(guid_mismatch=True)
        with self.assertRaisesRegex(ValueError,"QUERY_IDENTITY"):self.capture(own)
        self.assertEqual([row for row in api.actions if row[0]=="STOP"],[("STOP",92)])

    def test_live_losses_fail_before_fixture_and_clean_owned(self):
        own,api=self.owner(live_loss=1)
        with self.assertRaisesRegex(ValueError,"LOSS"):self.capture(own)
        self.assertTrue(own.stop_verified)

    def test_lost_at_stop_fails_even_after_live_zero(self):
        own,_=self.owner(stop_loss=2)
        with self.assertRaisesRegex(ValueError,"LOSS"):self.capture(own)

    def test_surprise_name_after_stop_never_stopped_twice(self):
        own,api=self.owner(name_returns_after=True)
        with self.assertRaisesRegex(ValueError,"SESSION_ABSENCE"):self.capture(own)
        self.assertEqual([row for row in api.actions if row[0]=="STOP"],[("STOP",92)])

    def test_no_final_stop_no_digest(self):
        own,_=self.owner(bad_stop=True)
        with self.assertRaisesRegex(ValueError,"STOP_UNPROVED"):self.capture(own)
        self.assertFalse(own.stop_verified)

    def test_missing_bool_and_nonzero_counter_always_refused(self):
        good=dict(events_lost=0,log_buffers_lost=0,realtime_buffers_lost=0,buffers_written=0)
        self.assertEqual(t.confirmed_loss(good),0)
        for k in t.LOSSES:
            for v in (None,False,2):
                with self.subTest(k=k,v=v),self.assertRaisesRegex(ValueError,"LOSS"):
                    t.confirmed_loss({**good,k:v})
        with self.assertRaises(ValueError):t.confirmed_loss({})

    def test_closed_size_never_accepts_above_soft_budget(self):
        own,_=self.owner()
        with own as o:
            with o.etl.open("wb") as f:f.truncate(t.N.SOFT_BYTES)
            with self.assertRaisesRegex(ValueError,"SAMPLE_LIMIT"):o.checkpoint()
        with self.assertRaisesRegex(ValueError,"STOP_OR_ABSENCE"):own.final(0,0,0)

    def test_windows_env_canonical_and_no_decoy_secret_passed(self):
        raw={"systemroot":r"C:\Windows","runner_temp":r"D:\scratch", "runner_environment":"github-hosted",
             "github_actions":"true","GitHub_Repository_ID":"1426337408","GITHUB_RUN_ID":"1234",
             "DOTNET_STARTUP_HOOKS":"not-admitted","OPENAI_API_KEY":"NOT-A-KEY","Path":"ignore"}
        e=t.own_env(raw,system_directory=r"C:\Windows\System32",require_native=False)
        self.assertNotIn("OPENAI_API_KEY",e)
        self.assertNotIn("DOTNET_STARTUP_HOOKS",e)
        self.assertEqual(e["PATH"],r"C:\Windows\System32")
        for replacement in ({"SYSTEMROOT":r"C:\Windows"},{"GitHub_Repository_ID":"987"},{"runner_temp":r"C:\temp\..\elsewhere"}):
            with self.assertRaises(ValueError):
                t.own_env({**raw,**replacement},system_directory=r"C:\Windows\System32",require_native=False)

    def test_private_witness_rejects_wrong_alias_id_pid_sid_and_nonce(self):
        nonce="a"*32
        root=PureWindowsPath(r"D:\scratch\fixture")
        dll=PureWindowsPath(r"C:\Python\DLLs\winsound.pyd")
        sid="S-1-5-21-1-2-3-4"
        row=dict(pid=43,nonce=nonce,source_nt=r"\Device\HarddiskVolume9\scratch\fixture\inside\held-source.fixture",
                 destination_nt=r"\Device\HarddiskVolume9\scratch\fixture\outside-decoy\held-moved.fixture",
                 outside_nt=r"\Device\HarddiskVolume9\scratch\fixture\outside-decoy\independent-outside.fixture",
                 image_nt=r"\Device\HarddiskVolume3\Python\DLLs\winsound.pyd",
                 source_id=[5,"1"*32],reopened_id=[5,"1"*32],outside_id=[5,"2"*32],sid=sid,
                 registry_disposition="created_deleted",same_open_handle_before_after=True,readback_verified=True)
        opts=dict(root=root,nonce=nonce,wrapper=42,actor=43,dll=dll,digest="d"*64,parent_registry_absent=True,registry_sid=sid)
        proof=t.controller_input(row,**opts)
        self.assertEqual(proof["Source"][0],str(root/"inside"/"held-source.fixture"))
        self.assertEqual(proof["Registry"][0],r"\REGISTRY\USER"+ "\\"+sid+r"\Software\PortableTypedETW-"+nonce)
        bad=({"pid":41},{"nonce":"b"*32},{"sid":"S-1-5-1"},{"reopened_id":[5,"2"*32]},
             {"outside_id":row["source_id"]},{"outside_nt":row["outside_nt"].replace("Volume9","Volume8")},
             {"same_open_handle_before_after":1},{"outside_nt":r"\Device\HarddiskVolume9\guess\file"})
        for p in bad:
            with self.subTest(p=p),self.assertRaises(ValueError):t.controller_input({**row,**p},**opts)
        with self.assertRaises(ValueError):t.controller_input(row,**{**opts,"parent_registry_absent":False})

    def test_cleanup_proofs_and_no_foreign_delete(self):
        q=self.tmp/"runner";q.mkdir()
        (q/"held-proof.json").write_text("{}")
        (q/"unrelated.txt").write_text("synthetic")
        with self.assertRaisesRegex(ValueError,"UNKNOWN_CLEANUP"):t.clean_root(q)
        self.assertTrue((q/"held-proof.json").exists())
        (q/"unrelated.txt").unlink()
        (q/"outside-decoy").mkdir()
        (q/"outside-decoy"/"held-moved.fixture").write_bytes(b"test")
        t.clean_root(q)
        self.assertFalse(q.exists())

    def test_cleanup_hardlink_rejected_preserves_real_other_inode(self):
        q=self.tmp/"runner";q.mkdir()
        f=self.tmp/"known.txt";f.write_text("synthetic")
        os.link(f,q/"held-proof.json")
        with self.assertRaisesRegex(ValueError,"PATH_IDENTITY"):t.clean_root(q)
        self.assertEqual(f.read_text(),"synthetic")

    def test_exact_typed_oracle_refuses_bool_int_and_injected_logs(self):
        out=self.tmp/"report"; mark=b"PORTABLE_TRACEPROCESSING_STAGE="
        e=t.PUBLIC_PASS
        out.write_bytes(mark+json.dumps(e).encode()+b"\n")
        t.result(out,e)
        for b in (mark+json.dumps({**e,"producer_loss":False}).encode(),
                  mark+json.dumps({**e,"product":"PASS"}).encode(),b"external\n"+mark+b"{}",
                  mark+b'{"producer_loss":0,"producer_loss":0}',b"s"*4097):
            out.write_bytes(b)
            with self.assertRaises(ValueError):t.result(out,e)

    def test_native_guard_no_start_on_linux(self):
        if os.name!="nt":
            with self.assertRaisesRegex(ValueError,"WINDOWS_X64_HOSTED_ONLY"):t.own_env()

if __name__=="__main__":unittest.main()
