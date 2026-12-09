"""Test Windows rules locally; no real registry, no actual trace or child."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch,MagicMock
import runpy
import subprocess
import unittest

D=Path(__file__).resolve().parent
v2=D.parent/"etw-fixture-v2-unarmed"/"etw_calibrate.py"
old=runpy.run_path(str(v2))
now=runpy.run_path(str(D/"etw_calibrate.py"))
N=now["N"]
QW=chr(92)
SYSTEM32="C:"+QW+"Windows"+QW+"System32"
RUN=962
warm={
  "SystemRoot":"C:"+QW+"Windows",
  "WINDIR":"C:"+QW+"WINDOWS",
  "SystemDrive":"C:",
  "COMSPEC":SYSTEM32+QW+"cmd.exe",
  "RUNNER_ENVIRONMENT":"github-hosted",
  "GITHUB_ACTIONS":"true",
  "GITHUB_RUN_ID":str(RUN),
  "RUNNER_TEMP":"D:"+QW+"a"+QW+"_temp",
  "Pathext":".EXE;.CMD",
}
decoy={"PaTh":"bad-exe-location","github_token":"synthetic-token-decoy",
       "OpenAI_API_KEY":"synthetic-key-decoy","AppData":"synthetic-profile",
       "PYTHONPATH":"synthetic-import-decoy","PYTHONHOME":"synthetic-import-decoy","HTTP_PROXY":"synthetic-proxy",
       "ſYSTEMROOT":"synthetic-non-ascii-alias"}


class NoDecoyRead(dict):
    def __getitem__(self,k):
        if k in decoy:raise AssertionError("decoy value was read")
        return super().__getitem__(k)


class TestEnvironment(unittest.TestCase):
    def bound(self,data):return now["child_environment"](data,native_system_directory=SYSTEM32)
    def test_original_v2_KeyError_matches_real_stage_and_no_launch(self):
        v={k.upper():value for k,value in warm.items()}
        func=old["fixture_job"]
        class Job:
            def __init__(self):self.entered=False
            def __enter__(self):self.entered=True;return self
            def __exit__(self,*a):return False
        with patch.dict(func.__globals__,{"os":SimpleNamespace(environ=v)}),patch.object(subprocess,"Popen") as p:
            with self.assertRaisesRegex(KeyError,"SystemRoot"):
                func(object(),Path("not-used"),"not-used",Job)
        p.assert_not_called()
    def test_upper_and_mixed_have_identical_allowlisted_output(self):
        one=self.bound(warm)
        two=self.bound({k.upper():v for k,v in warm.items()})
        self.assertEqual(one,two)
        self.assertEqual(one["SYSTEMROOT"],warm["SystemRoot"])
        self.assertEqual(one["PATH"],SYSTEM32)
        self.assertEqual(set(one),{k.upper() for k in warm}|{"PATH"})
    def test_real_windows_like_decoys_neither_read_nor_inherited(self):
        x=NoDecoyRead(warm|decoy)
        self.assertEqual(self.bound(x),self.bound(warm))
    def test_conflicting_or_missing_system_identity_rejected(self):
        for data,label in ((warm|{"SYSTEMROOT":"C:"+QW+"Windows"},"DUPLICATE_ALLOWLIST_KEY"),
             (warm|{"SystemRoot":"D:"+QW+"lookalike"},"SYSTEM_ROOT_MISMATCH"),
             (warm|{"SystemRoot":QW+QW+"private-host"+QW+"Windows"},"UNTRUSTED_WINDOWS_PATH"),
             (warm|{"COMSPEC":"C:"+QW+"untrusted.exe"},"COMSPEC_MISMATCH"),
             (warm|{"SystemDrive":"E:"},"SYSTEMDRIVE_MISMATCH"),
             ({k:v for k,v in warm.items() if k!="SystemRoot"},"REQUIRED_OS_FIELD_MISSING")):
            with self.assertRaisesRegex(N.TraceError,label):self.bound(data)
    def test_bad_environment_refuses_before_scratch_native_or_fixture(self):
        f=now["run"];g=f.__globals__
        native=MagicMock()
        with TemporaryDirectory() as root:
            target=Path(root)/"owned"
            with patch.dict(g,child_environment=lambda:self.bound(warm|{"SystemRoot":"Z:"+QW+"mismatch"})),patch.object(N,"Native",native):
                with self.assertRaisesRegex(N.TraceError,"SYSTEM_ROOT_MISMATCH"):f(target)
            self.assertFalse(target.exists())
        native.assert_not_called()
    def test_successful_bbox_reaches_only_guarded_wrapper_with_fixed_env(self):
        env=self.bound(NoDecoyRead(warm|decoy))
        func=now["fixture_job"];g=func.__globals__
        class FakeTrace:
            def sample(self):pass
        class FakeChild:
            pid=1717
            returncode=0
            _handle=SimpleNamespace(Close=MagicMock())
            def poll(self):return 0
        class JobMock:
            def __enter__(self):return self
            def __exit__(self,*a):return False
            def place(self,child):
                assert child.pid==1717
                assert not (target/"gate").is_file()
        with TemporaryDirectory() as tmp:
            target=Path(tmp)
            with patch.object(subprocess,"Popen",return_value=FakeChild()) as popen,patch.dict(g,job_report=lambda _: (2,0,0)):
                self.assertEqual(func(FakeTrace(),target,"synthetic",JobMock,env),(1717,2,0))
            self.assertEqual((target/"gate").read_bytes(),b"JOB_PROVED")
            call=popen.call_args
            self.assertEqual(call.kwargs["env"],env)
            self.assertNotIn("GITHUB_TOKEN",call.kwargs["env"])
            self.assertEqual(call.args[0][-2:],[ "--wrapper","synthetic"])
    def test_cleanup_requires_both_trace_and_child_quiescence(self):
        stop=lambda stopped,id:SimpleNamespace(stop_verified=stopped,id=SimpleNamespace(value=id))
        go=now["cleanup_decision"]
        self.assertEqual(go(stop(True,91),True,False),(False,False))
        self.assertEqual(go(stop(False,91),True,True),(False,True))
        self.assertEqual(go(stop(False,0),False,False),(True,True))
        self.assertEqual(go(stop(True,91),True,True),(True,True))
        self.assertEqual(go(stop(True,91),False,False),(True,True))
    def test_cleaner_keeps_unknown_owned_bytes_untouched_and_no_foreign_removal(self):
        with TemporaryDirectory() as tmp:
            outside=Path(tmp)/"separate";outside.write_bytes(b"synthetic")
            own=Path(tmp)/"owned";own.mkdir()
            (own/"window.etl").write_bytes(b"retained after stop uncertainty")
            transport=own/"unrecognized.bin"; transport.write_bytes(b"target should stay")
            with self.assertRaisesRegex(N.TraceError,"UNKNOWN_FIXTURE_FILE"):now["limited_cleanup"](own)
            self.assertTrue((own/"window.etl").exists())
            self.assertTrue(outside.is_file())


if __name__=="__main__":unittest.main(verbosity=2)
