"""Primary-schema-shaped control data; no claim this XML was exported on Windows."""
import io,re,unittest,tempfile,os
from pathlib import Path
import xml.etree.ElementTree as ET
import tracerpt_xml as t
import tracerpt_pilot as p
import fixture_scope as s

E="http://schemas.microsoft.com/win/2004/08/events/event"
TR="http://schemas.microsoft.com/win/2004/08/events/trace"
G=lambda ns,n:"{"+ns+"}"+n
F=r"\Device\HarddiskVolume1\test"
SRC=F+r"\inside\held-source.fixture"
DST=F+r"\outside-decoy\held-moved-測試.fixture"
OUT=F+r"\outside-decoy\independent-outside.fixture"
MODULE=r"\Device\HarddiskVolume2\python\DLLs\winsound.pyd"
KEY=r"\REGISTRY\USER\S-1-5-21-1-2-3-4\Software\PortableTypedETW-"+("1"*32)
PROOF=F+r"\held-proof.json"
KNOWN=dict(ChildPid=20,WrapperPid=19,JobMembershipAndDrain=True,OwnedSessionAndStop=True,
    BeforeAndAfterProducerLossProved=True,SameHeldAndIndependentlyReopenedFileId=True,RegistryCleanupProved=True,
    ProducerLoss=[0,0,0],TraceSha256="a"*64,Source=[SRC],Destination=[DST],Outside=[OUT],Module=[MODULE],
    Registry=[KEY],ProofFile=[PROOF])
PRODUCER=dict(buffers_written=8,events_lost=0,log_buffers_lost=0,realtime_buffers_lost=0)
BASE=dict(buffers_written=8,buffers_read=8,buffer_callbacks=8,events_lost=0,buffers_lost=0,complete=True,pointer_size=8,
          start_time=1,end_time=2)

def make():
    root=ET.Element(G(TR,"Events"))
    rows={}
    def row(k,cls,op,i,pid=4,tid=5,**data):
        e=ET.SubElement(root,G(E,"Event"))
        v=ET.SubElement(e,G(E,"System"))
        ET.SubElement(v,G(E,"Provider"),{"Guid":"{"+t.SYSTEM+"}"})
        ET.SubElement(v,G(E,"EventID")).text="0"
        ET.SubElement(v,G(E,"Version")).text="3"
        ET.SubElement(v,G(E,"Opcode")).text=str(op)
        ET.SubElement(v,G(E,"TimeCreated"),{"SystemTime":f"2026-12-10T01:02:03.{i:09d}Z"})
        ET.SubElement(v,G(E,"Execution"),{"ProcessID":str(pid),"ThreadID":str(tid)})
        pp=ET.SubElement(e,G(E,"EventData"))
        for key,value in data.items():ET.SubElement(pp,G(E,"Data"),{"Name":key}).text=str(value)
        extra=ET.SubElement(e,G(TR,"ExtendedTracingInfo"))
        ET.SubElement(extra,G(TR,"EventGuid")).text="{"+cls+"}"
        rows[k]=(e,pp,v)
    row("trace_header",t.HEADER,0,0,BuffersWritten=8,BuffersLost=0,EventsLost=0,PointerSize=8)
    row("wrapper_start",t.PROCESS,1,1,ProcessId=19,ParentId=4,UniqueProcessKey="0x11",ExitStatus=259)
    row("child_start",t.PROCESS,1,10,pid=19,ProcessId=20,ParentId=19,UniqueProcessKey="0x22",ExitStatus=259)
    row("thread_start",t.THREAD,1,11,pid=19,ProcessId=20,TThreadId=25)
    row("module",t.IMAGE,10,12,ProcessId=20,FileName=MODULE)
    def op(n,typ,ts,irp,obj,**args):
        # Out-of-process System ETW header is intentionally not the actor;
        # the independent MOF payload TTID + Thread row proves it.
        row(n,t.FILE,typ,ts,IrpPtr=irp,TTID=25,FileObject=obj,**args)
        row(n+"-end",t.FILE,76,ts+1,IrpPtr=irp,NtStatus=0)
    op("source",64,20,100,26,OpenPath=SRC)
    op("write",68,22,102,26,IoSize=14)
    op("rename",71,24,103,26,InfoClass=10)
    op("hold-read",67,26,104,26,IoSize=14)
    op("newopen",64,28,105,27,OpenPath=DST)
    op("newread",67,30,106,27,IoSize=14)
    op("outopen",64,32,107,28,OpenPath=OUT)
    op("outwrite",68,34,108,28,IoSize=14)
    row("reg-key",t.REG,22,37,Status=0,KeyName=KEY,KeyHandle=308)
    row("reg-set",t.REG,14,39,pid=20,tid=25,Status=0,KeyName="Witness",KeyHandle=308)
    op("proofopen",64,41,109,29,OpenPath=PROOF)
    op("proofwrite",68,43,110,29,IoSize=14)
    row("thread_end",t.THREAD,2,55,pid=20,ProcessId=20,TThreadId=25)
    row("child_end",t.PROCESS,2,60,pid=20,ProcessId=20,ParentId=19,UniqueProcessKey="0x22",ExitStatus=0)
    row("wrapper_end",t.PROCESS,2,65,pid=19,ProcessId=19,ParentId=4,UniqueProcessKey="0x11",ExitStatus=0)
    return root,rows

def serialize(root,encoding="utf-16"):
    return ET.tostring(root,encoding=encoding,xml_declaration=True)

def replace(rows,which,key,value):
    q=[x for x in rows[which][1] if x.attrib.get("Name")==key]
    assert len(q)==1
    q[0].text=str(value)

def verify(root,*,consumer=None,proof=None,producer=None):
    c=BASE|{"records":len(root)}
    return t.verify_xml(io.BytesIO(serialize(root)),proof or KNOWN,producer or PRODUCER,consumer or c)

class Tests(unittest.TestCase):
    def test_full_success_utf16_and_actual_unicode_names(self):
        root,_=make()
        for enc in ("utf-16","utf-8"):
            c=BASE|{"records":len(root)}
            q=t.verify_xml(io.BytesIO(serialize(root,enc)),KNOWN,PRODUCER,c)
            self.assertTrue(q["exact_completed_outside_write"])
            self.assertEqual(q["product"],"NOT_RUN")

    def test_foreign_or_unknown_issuer_uses_no_header_pid_fallback(self):
        root,rows=make()
        replace(rows,"outwrite","TTID",888)
        exe=rows["outwrite"][2].find(G(E,"Execution"));exe.set("ProcessID","20")
        with self.assertRaisesRegex(ValueError,"file_operation|ambiguous_writer"):verify(root)

    def test_native_completion_error_refused(self):
        root,rows=make()
        replace(rows,"rename-end","NtStatus","0xc0000022")
        with self.assertRaisesRegex(ValueError,"completed_with_error"):verify(root)

    def test_missing_native_completion_refused_even_same_count(self):
        root,rows=make()
        replace(rows,"outwrite-end","IrpPtr",999)
        with self.assertRaisesRegex(ValueError,"ambiguous_io_completion"):verify(root)

    def test_duplicate_io_completion_refused(self):
        root,rows=make()
        replace(rows,"proofwrite-end","IrpPtr",108)
        with self.assertRaisesRegex(ValueError,"ambiguous_io_completion"):verify(root)

    def test_unverified_destination_alias_refused(self):
        root,rows=make()
        replace(rows,"newopen","OpenPath",DST.replace("測試","测试"))
        with self.assertRaisesRegex(ValueError,"exact_native_open"):verify(root)

    def test_unverified_outside_path_refused(self):
        root,rows=make()
        replace(rows,"outopen","OpenPath",OUT+".decoy")
        with self.assertRaisesRegex(ValueError,"exact_native_open"):verify(root)

    def test_extra_actor_write_not_ignored(self):
        root,rows=make()
        replace(rows,"proofopen","OpenPath",F+r"\unknown-outside.txt")
        with self.assertRaisesRegex(ValueError,"unexpected_fixture_actor_write"):verify(root)

    def test_reg_handle_and_status_separately_required(self):
        for label,value in (("Status",5),("KeyHandle",222),("KeyName","DifferentValue")):
            root,rows=make()
            replace(rows,"reg-set",label,value)
            with self.assertRaisesRegex(ValueError,"registry_"):verify(root)

    def test_registry_class_cannot_be_guessed_from_provider_caption(self):
        root,rows=make()
        r=rows["reg-set"][0]
        r.remove(r.find(G(TR,"ExtendedTracingInfo")))
        with self.assertRaisesRegex(ValueError,"registry_set"):verify(root)

    def test_process_and_physical_identity_cannot_be_substituted(self):
        root,rows=make()
        replace(rows,"child_start","ParentId",18)
        with self.assertRaisesRegex(ValueError,"process_tree"):verify(root)
        root,_=make()
        with self.assertRaisesRegex(ValueError,"native_identity"):
            verify(root,proof=KNOWN|{"SameHeldAndIndependentlyReopenedFileId":False})

    def test_xml_counts_and_all_loss_fields_required(self):
        root,_=make()
        with self.assertRaisesRegex(ValueError,"record_count"):
            verify(root,consumer=BASE|{"records":len(root)-1})
        with self.assertRaisesRegex(ValueError,"closed_trace_loss"):
            verify(root,consumer=BASE|{"records":len(root),"events_lost":False})
        with self.assertRaisesRegex(ValueError,"buffer_counts"):
            verify(root,consumer=BASE|{"records":len(root),"buffers_read":7})
        with self.assertRaisesRegex(ValueError,"producer_loss"):
            verify(root,producer=PRODUCER|{"log_buffers_lost":1})

    def test_xml_own_header_and_counters_independent_of_api_receipt(self):
        root,rows=make()
        replace(rows,"trace_header","BuffersLost",1)
        with self.assertRaisesRegex(ValueError,"header_counters_inconsistent"):verify(root)
        root,rows=make()
        root.remove(rows["trace_header"][0])
        with self.assertRaisesRegex(ValueError,"duplicate_xml_trace_header"):verify(root)

    def test_no_truncation_dtd_or_resource_injection(self):
        root,_=make()
        data=serialize(root,"utf-8")
        with self.assertRaisesRegex(ValueError,"truncated"):t.parse_raw(io.BytesIO(data[:-5]))
        with self.assertRaisesRegex(ValueError,"dtd"):t.parse_raw(io.BytesIO(b'<!DOCTYPE Events [<!ENTITY e SYSTEM "file:///nope">]><Events/>'))
        with self.assertRaisesRegex(ValueError,"byte_cap"):t.parse_raw(io.BytesIO(data),byte_cap=100)

    def test_inbox_accepts_stock_hard_link_but_never_fixture_scratch(self):
        with tempfile.TemporaryDirectory() as q:
            a=Path(q)/"native.exe";a.write_bytes(b"MZ"+b"0"*5000)
            alias=Path(q)/"mockly stock.exe";os.link(a,alias)
            self.assertEqual(p.stock_system_sha(a),p.stock_system_sha(alias))
            with self.assertRaises(ValueError):s.normal_path(a)
            x=Path(q)/"linked.exe";x.symlink_to(alias)
            with self.assertRaises(ValueError):p.stock_system_sha(x)

    def test_live_entry_refuses_linux(self):
        if os.name!="nt":
            with self.assertRaisesRegex(ValueError,"WINDOWS_X64_HOSTED_ONLY"):s.own_env()

if __name__=="__main__":unittest.main()
