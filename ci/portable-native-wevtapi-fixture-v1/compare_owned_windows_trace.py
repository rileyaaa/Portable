"""Independent header equality + existing exhaustive fixture witness, unarmed."""
from collections import Counter
from hashlib import sha256
from pathlib import Path
import runpy,sys

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
import wevtapi_owned_etl as native

# The same exact, previously sealed semantic witness source. Production
# transport will copy it alongside this bridge and verify its own frozen pin.
PINNED_ANALYZER='7c1c857910179e11daea69fefd48bbc2fe1c901418195697c8334c117976d6db'
TICKS_1601_TO_1970=116444736000000000
MAX_WITNESS_ROWS=55000
MNATIVE=HERE / 'tracerpt_xml.py'


def load_analysis():
    src=MNATIVE.read_bytes()
    native.need(sha256(src).hexdigest()==PINNED_ANALYZER,'WITNESS_SOURCE_PIN_CHANGED')
    return runpy.run_path(str(MNATIVE),run_name='independent_fixture_semantics')


def selected(analysis,cls,op):
    return cls!=analysis['HEADER'] and op in analysis['NEED_OPS'].get(cls,())


def normalized_header(analysis,event):
    raw=event.contents.header
    cls=str(raw.provider.uuid())
    op=int(raw.descriptor.opcode)
    if not selected(analysis,cls,op):return None
    # OpenTrace/ProcessTrace without RAW_TIMESTAMP returns FILETIME.
    absolute=int(raw.ts)
    native.need(absolute>TICKS_1601_TO_1970,'REFERENCE_FILETIME_WRONG_SCALE')
    return (cls,op,int(raw.process),int(raw.thread),(absolute-TICKS_1601_TO_1970)*100)


class Observe:
    def __init__(self,analysis):
        self.analysis=analysis
        self.native_headers=Counter()
        self.xml_headers=Counter()
        self.rows=[]
        self.ordinal=0

    def reference(self,_,event):
        header=normalized_header(self.analysis,event)
        if header is not None:
            native.need(len(self.native_headers)<MAX_WITNESS_ROWS,'REFERENCE_WITNESS_BUDGET')
            self.native_headers[header]+=1

    def decoded(self,event):
        self.ordinal+=1
        if self.analysis['HEADER']==event.kind and event.opcode==0:
            # ETL parser is permitted to expose header or no header; total
            # framing and independent buffer counts still must match.
            pass
        elif not selected(self.analysis,event.kind,event.opcode):
            return
        native.need(not event.unnamed_or_binary and len(event.fields)>0,'UNRESOLVED_WITNESS_METADATA')
        ts=self.analysis['clock'](event.time)
        if event.kind!=self.analysis['HEADER']:
            self.xml_headers[(event.kind,event.opcode,event.pid,event.tid,ts)]+=1
        native.need(len(self.rows)<MAX_WITNESS_ROWS,'DECODED_WITNESS_BUDGET')
        row=self.analysis['Row'](event.kind,event.opcode,ts,event.pid,event.tid,dict(event.fields),self.ordinal)
        self.rows.append(row)

    def accept(self,proof):
        native.need(bool(self.native_headers) and self.native_headers==self.xml_headers,
                  'INDEPENDENT_OP_PID_TID_STAMP_IDENTITY_MISMATCH')
        return self.analysis['analyze'](self.rows,proof)


def calibrate(producer_api,proof,closed_counters,etl,supplied_root,*,closed_reference,on_read):
    """Called by the already-gated controller on the exact synthetic owned ETL."""
    analyses=load_analysis()
    watch=Observe(analyses)
    if etl.name!='fixture.etl':raise native.Refused('ONLY_FIXTURE_TRACE_ADMITTED')
    clean=native.sealed_fixture(etl,supplied_root,proof['TraceSha256'])
    ref=producer_api.consume(producer_api.Native(),etl,watch.reference,seconds=12)
    native.need(ref==closed_reference,"REFERENCE_RECEIPT_MISMATCH")
    labels=native.run_owned(etl,supplied_root,proof['TraceSha256'],closed_counters,ref,watch.decoded)
    on_read(labels["event_count"])
    result=watch.accept(proof)
    native.need(native.sealed_fixture(etl,supplied_root,proof['TraceSha256'])==clean,
                'FIXTURE_ETL_IDENTITY_CHANGED')
    return dict(labels,semantic_fixture=result,whole_product='NOT_RUN')

if __name__=='__main__':
    raise SystemExit('Unarmed isolated fixture boundary only.')
