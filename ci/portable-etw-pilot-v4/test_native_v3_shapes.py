"""Linux-local model of actually seen v3 event IDs and diagnostic-only changes."""
from pathlib import Path
from types import SimpleNamespace
import ctypes
import json
import unittest
import runpy

D=Path(__file__).resolve().parent
r=runpy.run_path(str(D/"etw_calibrate.py"))
E=r["E"];N=r["N"];X=E.D
M=runpy.run_path(str(D/"scope_receipt.py"))
S=chr(92)
source=S.join(("D:","dummy-package","entry.pending"))
target=S.join(("D:","dummy-outside","entry.arrived"))
registry=S+"REGISTRY"+S+"USER"+S+"S-1-5-22"+S+"Software"+S+"TestKey"
module=S.join(("C:","ToolCache","winsound.pyd"))
w=E.Witness(10,11,12,E.aliases(source),E.aliases(target),E.aliases(module),E.aliases(registry),2,0,True)
producer=dict(events_lost=0,log_buffers_lost=0,realtime_buffers_lost=0,buffers_written=84,log_file_mode=0x02400001)
reader=dict(events_lost=0,buffers_lost=0,buffers_written=84,buffers_read=84,buffer_callbacks=84,
   records=38602,raw_size=5505024,complete=True,start_time=1000,end_time=2000,log_file_mode=0x02400001,pointer_size=8)

def event(decoder,group,opcode,version,fields,*,pid=12,tid=77,timestamp=500):
    table={v:k for k,v in E.GUIDS.items()}
    raw=N.EventRecord()
    raw.header.provider=N.Guid.from_buffer_copy(table[group].bytes_le)
    raw.header.descriptor.opcode=opcode;raw.header.descriptor.version=version
    raw.header.process=pid;raw.header.thread=tid;raw.header.ts=timestamp
    def value(_record,name,kind):
        if name not in fields:raise ValueError("not in modeled schema")
        return fields[name]
    decoder(SimpleNamespace(value=value),ctypes.pointer(raw))


class ResultModel(unittest.TestCase):
    def test_separates_untested_header_comparators(self):
        def outputs(variation):
            changed=reader|variation
            return X["header_receipt"](producer,changed),E.counters(producer,changed,stopped=True,cap=False,max_size=64<<20)
        good,status=outputs({})
        self.assertEqual(status,"COUNTERS_MATCH")
        self.assertTrue(all(good["completeness_checks"].values()))
        for v,k in (({"start_time":0},"ordered_nonzero_times"),
                    ({"end_time":0},"ordered_nonzero_times"),
                    ({"pointer_size":0},"pointer_width_x64"),
                    ({"log_file_mode":1},"unchanged_logging_mode")):
            d,status=outputs(v)
            self.assertEqual(status,"CONSUMER_COMPLETENESS_UNVERIFIED")
            self.assertFalse(d["completeness_checks"][k])
            self.assertTrue(d["completeness_checks"]["callbacks_and_buffers_equal_positive"])
    def test_zero_loss_never_substitutes_for_incomplete_witnesses(self):
        e=E.Evidence(w)
        status,obs=E.outcome(w,e,producer,reader,cap=False,stop=True,max_size=64<<20)
        self.assertEqual(status,"FIXTURE_COVERAGE_UNVERIFIED")
        self.assertFalse(obs["file_source_write_seen"])
    def test_visible_name_association_never_substitutes_for_actor_and_rename(self):
        e=E.Evidence(w);dec=E.Decoder(e)
        event(dec,"process",1,4,{"ProcessId":11,"ParentId":10})
        # Model an early child TThreadId event: diagnostic, not autocompletion.
        event(dec,"thread",1,3,{"ProcessId":12,"TThreadId":77},timestamp=502)
        event(dec,"process",1,4,{"ProcessId":12,"ParentId":11},timestamp=501)
        event(dec,"file",32,2,{"FileObject":601,"FileName":source},timestamp=504)
        event(dec,"file",64,3,{"TTID":77,"OpenPath":source,"IrpPtr":804,"FileObject":901},timestamp=505)
        event(dec,"file",68,3,{"TTID":77,"IrpPtr":805,"FileKey":601,"FileObject":901},timestamp=506)
        opening=dec.diagnostic.finish(e)
        self.assertEqual(opening["thread_start_before_child_active"],1)
        self.assertEqual(opening["file_actor_child_thread_seen_without_window"],2)
        self.assertEqual(opening["file_source_open_claim"],1)
        self.assertEqual(opening["file_source_open_child_thread"],0)
        self.assertEqual(opening["source_file_key_seen"],1)
        self.assertFalse(e.observations()["file_source_write_seen"])
        self.assertFalse(e.observations()["rename_same_object_key_and_destination"])
    def test_name_record_fileobject_domain_not_confused_with_open_fileobject(self):
        e=E.Evidence(w);dec=E.Decoder(e)
        event(dec,"process",1,4,{"ProcessId":11,"ParentId":10})
        event(dec,"process",1,4,{"ProcessId":12,"ParentId":11})
        for op,path,key in ((32,source,601),(35,source,601),(36,target,601)):
            event(dec,"file",op,2,{"FileObject":key,"FileName":path})
        diagnostic=dec.diagnostic.finish(e)
        self.assertEqual(diagnostic["source_destination_common_key_diagnostic"],1)
        self.assertFalse(e.observations()["rename_same_object_key_and_destination"])
        self.assertEqual(diagnostic["file_rename_matched_success"],0)
    def test_metadata_diagnostics_bounded_and_does_not_admit_coverage(self):
        e=E.Evidence(w);dec=E.Decoder(e)
        event(dec,"process",1,4,{"ProcessId":11,"ParentId":10})
        event(dec,"process",1,4,{"ProcessId":12,"ParentId":11})
        limit=X["NAME_LOOKUP_CAP"]
        for _ in range(limit+3):
            event(dec,"file",32,2,{"FileObject":601,"FileName":source})
        diag=dec.diagnostic.finish(e)
        self.assertEqual((diag["name_lookup_attempts"],diag["source_file_key_seen"],
                          diag["name_lookup_skipped_budget"]),(limit,limit,3))
        self.assertFalse(e.observations()["file_source_write_seen"])
    def test_real_v2_registry_opcode_census_does_not_authorize_unknown_thread(self):
        e=E.Evidence(w);dec=E.Decoder(e)
        event(dec,"process",1,4,{"ProcessId":11,"ParentId":10})
        event(dec,"process",1,4,{"ProcessId":12,"ParentId":11})
        event(dec,"registry",22,2,{"Status":0,"KeyHandle":17,"KeyName":registry})
        event(dec,"registry",14,2,{"Status":0,"KeyHandle":17,"KeyName":"Witness"})
        values=dec.diagnostic.finish(e)
        self.assertEqual(values["registry_scope_key_seen"],1)
        self.assertEqual(values["registry_setvalue_success_child_header"],1)
        self.assertEqual(values["registry_setvalue_child_thread"],0)
        self.assertFalse(e.registry_seen)
        event(dec,"thread",1,3,{"ProcessId":12,"TThreadId":77})
        event(dec,"registry",14,2,{"Status":0,"KeyHandle":17,"KeyName":"Witness"})
        self.assertTrue(e.registry_seen)
    def test_file_pending_count_tracks_unmatched_irp_class(self):
        e=E.Evidence(w);dec=E.Decoder(e)
        event(dec,"process",1,4,{"ProcessId":11,"ParentId":10})
        event(dec,"process",1,4,{"ProcessId":12,"ParentId":11})
        event(dec,"thread",1,3,{"ProcessId":12,"TThreadId":77})
        event(dec,"file",71,3,{"TTID":77,"IrpPtr":502,"FileObject":904,"FileKey":601})
        d=dec.diagnostic.finish(e)
        self.assertEqual(d["file_pending_rename"],1)
        self.assertEqual(d["file_rename_matched_success"],0)
        self.assertFalse(e.observations()["scope_coherent"])
    def test_sanitizes_late_header_and_counts(self):
        e=E.Evidence(w);d=E.Decoder(e)
        end=dict(stage="CONSUMER_COMPLETENESS_UNVERIFIED",product_release="NOT_TESTED",
                 header_checks=X["header_receipt"](producer,reader|{"log_file_mode":1}),
                 witness_diagnostics=d.diagnostic.finish(e))
        encode=lambda x:M["PREFIX"]+json.dumps(x).encode("ascii")
        self.assertEqual(M["parse"](encode(end),7)[1],end)
        for bad in (end|{"witness_diagnostics":end["witness_diagnostics"]|{"raw_file_path":"rejected"}},
                    end|{"header_checks":end["header_checks"]|{"pointer_size":"rejected"}}):
            with self.assertRaises(ValueError):M["parse"](encode(bad),7)


if __name__=="__main__":unittest.main(verbosity=2)
