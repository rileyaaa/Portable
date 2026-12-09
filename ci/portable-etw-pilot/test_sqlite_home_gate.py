from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
import runpy
import sqlite3
import unittest

m=runpy.run_path(str(Path(__file__).with_name("sqlite_home_gate.py")))
TID="f5427ec4-fe9a-4717-9bd1-3a0800cdaca9"
OTHER="8ecc1c7a-6238-4774-aeed-491cfb069af4"


class TestSqlite(unittest.TestCase):
    def setUp(self):
        scratch=TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        base=Path(scratch.name).resolve()
        self.pkg=base/"package"
        self.proof=self.pkg/"tmp/sqlite-proof"
        self.decoy=base/"outside-decoy"
        for p in (self.proof,self.decoy,self.pkg/"sqlite",self.pkg/"home"):p.mkdir(parents=True,exist_ok=False)
        self.before=m["snapshot"](self.pkg,self.decoy)

    def db(self,path,tid=TID,*,wal=False):
        with closing(sqlite3.connect(path)) as db:
            if wal:
                db.execute("PRAGMA journal_mode=WAL")
                db.execute("PRAGMA wal_autocheckpoint=0")
            db.execute("CREATE TABLE threads (id TEXT PRIMARY KEY, demo TEXT)")
            db.execute("INSERT INTO threads VALUES (?,?)",(tid,"synthetic"))
            db.commit()
            if wal:
                # Snapshot synthetic quiescent-writer files before close
                # removes WAL; then re-create exact realistic replay inputs.
                content=path.read_bytes();cache=path.with_name(path.name+"-wal").read_bytes()
        if wal:
            path.write_bytes(content)
            path.with_name(path.name+"-wal").write_bytes(cache)

    def check(self,id=TID):return m["verify"](self.pkg,self.decoy,self.proof,self.before,id)

    def test_real_database_and_wal_file(self):
        self.db(self.pkg/"sqlite/state_5.sqlite",wal=True)
        self.assertTrue(self.check()["package_sqlite_contents"])
        self.assertTrue(list(self.proof.glob("state_5.sqlite-wal")))
    def test_unchanged_decoy_and_unique_package_thread(self):
        self.db(self.pkg/"sqlite/state_5.sqlite")
        self.assertEqual(self.check(),dict(package_sqlite_contents=True,known_decoy_untouched=True,
              legacy_home_state_unchanged=True,home_log_database_delta=False,outside_writes_proven=False))
    def test_ignores_no_state_or_wrong_uuid(self):
        with self.assertRaisesRegex(ValueError,"expected_new_or_changed"):
            self.check()
        self.db(self.pkg/"sqlite/state_5.sqlite",OTHER)
        with self.assertRaisesRegex(ValueError,"thread_not_in_one"):
            self.check()
    def test_decoy_or_other_home_writer_rejected(self):
        self.db(self.pkg/"sqlite/state_5.sqlite")
        self.db(self.decoy/"state_5.sqlite")
        with self.assertRaisesRegex(ValueError,"decoy_or_default_home"):self.check()
        (self.decoy/"state_5.sqlite").unlink()
        self.db(self.pkg/"home/state_5.sqlite")
        with self.assertRaisesRegex(ValueError,"decoy_or_default_home"):self.check()
    def test_unexpected_decoy_write_and_home_log_only(self):
        self.db(self.pkg/"sqlite/state_5.sqlite")
        unknown=self.decoy/"unexpected-file"
        unknown.write_bytes(b"synthetic")
        with self.assertRaisesRegex(ValueError,"decoy_or_default_home"):self.check()
        unknown.unlink()
        (self.pkg/"home/logs_2.sqlite").write_bytes(b"synthetic isolated logs")
        self.assertTrue(self.check()["home_log_database_delta"])
    def test_symlink_alias_rejected(self):
        (self.pkg/"sqlite/state_5.sqlite").symlink_to(self.decoy/"empty")
        with self.assertRaisesRegex(ValueError,"unsafe_or_large"):
            self.check()


if __name__=="__main__":unittest.main(verbosity=2)
