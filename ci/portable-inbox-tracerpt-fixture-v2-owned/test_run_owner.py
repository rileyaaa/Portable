"""Actual local FS receipts plus synthetic GitHub event negatives; no native replay."""
import json
from hashlib import sha256
import os
from pathlib import Path
import tempfile
import unittest

import run_owner as o

REV="d"*40
SOURCE_BYTES=b"verified synthetic bytes"
MANIFEST_BYTES=(json.dumps({"controller.py":sha256(SOURCE_BYTES).hexdigest()})+"\n").encode()
MANIFEST_PIN=sha256(MANIFEST_BYTES).hexdigest()
DRAWS=lambda k: b"n"*k


class RealPosixDirectory:
    # LOCAL oracle only. Windows FILE_STANDARD_INFO remains untested until
    # an actual controlled runner can hold, remove and query a dir object.
    def __init__(self,path):
        self.path=path
        self.fd=None
    def __enter__(self):
        self.fd=os.open(self.path,os.O_DIRECTORY|os.O_NOFOLLOW|os.O_RDONLY)
        return self
    def state(self):
        info=os.fstat(self.fd)
        return o.DirectoryState(info.st_dev,f"{info.st_ino:032x}",info.st_nlink==0)
    def deletion_pending(self):
        return self.state().delete_pending
    def __exit__(self,*args):
        os.close(self.fd)


def incoming(**overrides):
    return dict(o.GOOD,GITHUB_SHA=REV,GITHUB_WORKFLOW_SHA=REV,GITHUB_RUN_ID="12301",
                GITHUB_EVENT_PATH=r"C:\\safe\\event.json",SYSTEMROOT=r"C:\\Windows",
                RUNNER_TEMP=r"D:\\r\\temp",**overrides)


def payload(**overrides):
    m=dict(ref=o.GOOD["GITHUB_REF"],after=REV,forced=False,deleted=False,created=False,
         repository=dict(full_name=o.REPO,id=int(o.REPO_ID)),head_commit=dict(id=REV))
    m.update(overrides)
    return json.dumps(m).encode()


class Broker(unittest.TestCase):
    def refuses(self, label, f, *a, **kw):
        with self.assertRaisesRegex(o.Failure,"^"+label+"$"):
            f(*a,**kw)

    def test_valid_controller_complete_is_status_only_after_independent_cleanup(self):
        rows=[dict(stage="source",accepted=True),dict(stage="complete",accepted=True)]
        proof=dict(fixture_disposed=True,fixture_absent=True,native_objects_absent=True,source_disposed=True)
        good=o.final_outcome(rows,0,[],proof=proof)
        self.assertTrue(good["accepted"])
        for k in proof:
            failed=o.final_outcome(rows,0,["TRACE_NOT_CLEAN"],proof=dict(proof,**{k:False}))
            self.assertFalse(failed["accepted"])
            self.assertEqual(failed["stages"],(rows[0],))
            self.assertEqual(failed["failures"],("TRACE_NOT_CLEAN",))
        self.assertFalse(o.final_outcome(rows,7,[],proof=proof)["accepted"])
        self.assertFalse(o.final_outcome([],0,[],proof=proof)["accepted"])
        self.refuses("TRACE_INVALID",o.final_outcome,rows,0,["raw path"],proof=proof)

    def test_bound_exact_event_and_nonce(self):
        e=o.canonical_env(incoming())
        o.selected_event(e,payload(),o.MARKER)
        nonce=o.new_nonce(e,draw=DRAWS)
        self.assertRegex(nonce,o.NONCE)
        self.assertNotEqual(nonce,o.new_nonce(dict(e,GITHUB_RUN_ID="12302"),draw=DRAWS))
        self.assertNotEqual(nonce,o.new_nonce(dict(e,GITHUB_SHA="1"*40),draw=DRAWS))
        self.assertNotEqual(nonce,o.new_nonce(e,draw=lambda k:b"z"*k))
        self.refuses("EVENT_IDENTITY",o.new_nonce,e,draw=lambda _:b"")
        self.refuses("EVENT_IDENTITY",o.new_nonce,e,draw=lambda k:b"\0"*k)

    def test_mixed_case_valid_but_decoys_dont_reach_child(self):
        ev=incoming(TP_OWNED_NONCE="f"*32,PATH=r"C:\\untrusted",GITHUB_TOKEN="not-used")
        got=o.canonical_env({k.lower():v for k,v in ev.items()})
        self.assertNotIn("PATH",got)
        self.assertNotIn("GITHUB_TOKEN",got)
        self.assertNotIn("TP_OWNED_NONCE",got)
        self.refuses("EVENT_IDENTITY",o.canonical_env,dict(ev,github_run_id="9"))
        for k,v in (("GITHUB_RUN_ATTEMPT","2"),("GITHUB_EVENT_NAME","workflow_dispatch"),
                    ("GITHUB_WORKFLOW_SHA","a"*40),("GITHUB_WORKFLOW_REF","untrusted"),
                    ("RUNNER_ARCH","ARM64"),("GITHUB_JOB","elsewhere")):
            bad=dict(ev);bad[k]=v
            self.refuses("EVENT_IDENTITY",o.canonical_env,bad)

    def test_marker_and_payload_refusals(self):
        e=o.canonical_env(incoming())
        self.refuses("MARKER_IDENTITY",o.selected_event,e,payload(),b"another marker")
        for event in (payload(after="a"*40),payload(forced=True),payload(deleted=True),
                      payload(created=True),payload(repository=dict(full_name=o.REPO,id=o.REPO_ID)),
                      payload(head_commit=None),payload(ref="refs/pull/4/merge")):
            self.refuses("EVENT_IDENTITY",o.selected_event,e,event,o.MARKER)
        self.refuses("EVENT_FRAME",o.selected_event,e,b'{"ref":"a","ref":"b"}',o.MARKER)
        self.refuses("EVENT_FRAME",o.selected_event,e,b"{"*1024**2+b"}",o.MARKER)

    def test_read_real_file_contents_and_only_runner_temp_event(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)
            t=root/"runner-temp"
            d=t/"_github_workflow"
            d.mkdir(parents=True)
            file=d/"event.json"
            file.write_bytes(payload())
            e=incoming()
            e["RUNNER_TEMP"]=str(t)
            e["GITHUB_EVENT_PATH"]=str(file)
            owned=o.canonical_env(e)
            o.selected_event(owned,o.read_event_payload(owned),o.MARKER)
            decoy=root/"event.json"
            decoy.write_bytes(payload())
            self.refuses("EVENT_FRAME",o.read_event_payload,dict(owned,GITHUB_EVENT_PATH=str(decoy)))
            file.write_bytes(b"z"*(2**20+1))
            self.refuses("EVENT_FRAME",o.read_event_payload,owned)

    @unittest.skipIf(os.name=="nt","Local POSIX oracle is not Windows acceptance")
    def test_actual_open_directory_delete_can_be_observed(self):
        with tempfile.TemporaryDirectory() as td:
            a,b=o.expected_paths(Path(td),"121","a"*32)
            self.assertTrue(o.absent(a))
            self.assertTrue(o.absent(b))
            b.mkdir()
            with RealPosixDirectory(b) as retained:
                s=retained.state()
                o.lease_check(b,s.lease,RealPosixDirectory)
                self.assertFalse(retained.deletion_pending())
                b.rmdir()
                self.assertTrue(retained.deletion_pending())
            self.assertTrue(o.absent(b))

    @unittest.skipIf(os.name=="nt","Local POSIX oracle is not Windows acceptance")
    def test_renaming_root_is_not_cleanup_even_if_original_path_absent(self):
        with tempfile.TemporaryDirectory() as td:
            p=Path(td)
            a,b=p/"owned",p/"moved"
            a.mkdir()
            with RealPosixDirectory(a) as retained:
                a.rename(b)
                self.assertTrue(o.absent(a))
                self.assertFalse(retained.deletion_pending())
                a.mkdir()
                with RealPosixDirectory(a) as replacement:
                    self.assertNotEqual(replacement.state().lease,retained.state().lease)
                    self.refuses("LEASE_MISMATCH",o.lease_check,a,retained.state().lease,RealPosixDirectory)

    def write_sources(self,s):
        s.mkdir()
        (s/"SOURCE-SHA256.json").write_bytes(MANIFEST_BYTES)
        (s/"controller.py").write_bytes(SOURCE_BYTES)
        return {"SOURCE-SHA256.json":MANIFEST_PIN,
                "controller.py":sha256(SOURCE_BYTES).hexdigest()}

    @unittest.skipIf(os.name=="nt","Local POSIX oracle is not Windows acceptance")
    def test_actual_exact_owned_source_cleanup(self):
        with tempfile.TemporaryDirectory() as td:
            s=Path(td)/"source"
            m=self.write_sources(s)
            with RealPosixDirectory(s) as current:
                ident=current.state().lease
            o.remove_owned_sources(s,m,MANIFEST_PIN,ident,RealPosixDirectory)
            self.assertTrue(o.absent(s))

    @unittest.skipIf(os.name=="nt","Local POSIX oracle is not Windows acceptance")
    def test_unexpected_or_modified_sources_are_not_removed(self):
        with tempfile.TemporaryDirectory() as td:
            s=Path(td)/"source"
            m=self.write_sources(s)
            with RealPosixDirectory(s) as current:
                ident=current.state().lease
            decoy=s/"surprise.txt"
            decoy.write_bytes(b"unowned")
            self.refuses("SOURCE_CHANGED",o.remove_owned_sources,s,m,MANIFEST_PIN,ident,RealPosixDirectory)
            self.assertEqual(decoy.read_bytes(),b"unowned")
            decoy.unlink()
            (s/"controller.py").write_bytes(b"modified")
            forged=dict(m)
            forged["controller.py"]=sha256(b"modified").hexdigest()
            self.refuses("SOURCE_CHANGED",o.verify_owned_sources,s,forged,MANIFEST_PIN)
            self.refuses("SOURCE_CHANGED",o.remove_owned_sources,s,m,MANIFEST_PIN,ident,RealPosixDirectory)
            self.assertEqual((s/"controller.py").read_bytes(),b"modified")

    @unittest.skipIf(os.name=="nt","Local symlink tests not Windows acceptance")
    def test_actual_symlink_hardlink_and_missing_parent_never_imply_absence(self):
        with tempfile.TemporaryDirectory() as td:
            s=Path(td)/"source"
            m=self.write_sources(s)
            p=Path(td)/"hardlinked"
            os.link(s/"controller.py",p)
            self.refuses("SOURCE_CHANGED",o.verify_owned_sources,s,m,MANIFEST_PIN)
            p.unlink()
            p.symlink_to(Path(td)/"nonexistent",target_is_directory=True)
            self.assertFalse(o.absent(p))
            self.refuses("CLEANUP_PATH",o.absent,p/"anything")
            self.refuses("CLEANUP_PATH",o.absent,p.parent/"missing"/"anything")

if __name__=="__main__":
    unittest.main()
