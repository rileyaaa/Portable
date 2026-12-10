"""Pure, privacy-bounded child receipt after the verified isolated ETL read."""
from pathlib import Path
import re
import fixture_scope as scope
import compare_owned_windows_trace as compare
import wevtapi_owned_etl as api

SEMANTIC={
    'exact_issuing_child','completed_held_rename_and_reopen','exact_completed_outside_write',
    'exact_completed_registry_value','exact_image_load',
}
READ={
    'WEVT_READ_QUERY','WEVT_READ_DRAIN','WEVT_READ_XML','WEVT_READ_IDENTITY','WEVT_READ_UNEXPECTED',
}
WITNESS={'WEVT_WITNESS_SCHEMA','WEVT_WITNESS_IDENTITY','WEVT_WITNESS_UNEXPECTED','WEVT_WITNESS_EXTRA_PROCESS','WEVT_WITNESS_PROCESS_ANCHOR'}

def summary(stage,exc):
    code=exc.args[0] if exc.args and isinstance(exc.args[0],str) else ''
    if stage=='WITNESS':
        if code=="direct_process_tree_has_unexpected_roles":return "WEVT_WITNESS_EXTRA_PROCESS"
        if code.startswith(("direct_","ANCHOR_")):return "WEVT_WITNESS_PROCESS_ANCHOR"
        if code.startswith(('missing_','xml_','not_bounded','invalid_','unproved_','native_io')):
            return 'WEVT_WITNESS_SCHEMA'
        if code in {'INDEPENDENT_OP_PID_TID_STAMP_IDENTITY_MISMATCH','FIXTURE_ETL_IDENTITY_CHANGED'}:
            return 'WEVT_WITNESS_IDENTITY'
        return 'WEVT_WITNESS_UNEXPECTED'
    if code=='NATIVE_ETL_QUERY_DENIED':return 'WEVT_READ_QUERY'
    if code in {'NATIVE_ETL_DRAIN_REFUSED','NATIVE_ETL_READER_DEADLINE','CROSS_READER_COUNT_UNPROVED',
        'REFERENCE_READER_DROP_OR_INCOMPLETE','BUFFER_ACCOUNTING_MISMATCH','NATIVE_COLLECTION_BUDGET',
        'PRODUCER_DROP_OR_UNKNOWN'}:return 'WEVT_READ_DRAIN'
    if code.startswith(('XML_','NATIVE_XML','NATIVE_RENDER')) or code=='UNRESOLVED_WITNESS_METADATA':return 'WEVT_READ_XML'
    if code.startswith(('OWNED_ETL','NATIVE_MODULE_ORIGIN','REFERENCE_')):return 'WEVT_READ_IDENTITY'
    return 'WEVT_READ_UNEXPECTED'


def classify(row,pinned,nonce,expected_count):
    if (type(row) is not dict or not set(row)<= {'trace','nonce','phase','reason','count'}
        or row.get('trace')!=pinned or row.get('nonce')!=nonce
        or type(expected_count) is not int or expected_count<1 or expected_count>120000):
        scope.stop('WEVT_RECEIPT_UNPROVED')
    k=row.get('phase')
    if k=='READ':
        good=set(row)=={'trace','nonce','phase','reason'} and row.get('reason') in READ
    elif k=='WITNESS':
        good=set(row)=={'trace','nonce','phase','reason','count'} and row.get('reason') in WITNESS
    elif k=='PASS':
        good=set(row)=={'trace','nonce','phase','count'}
    else:good=False
    if not good or (k!='READ' and (type(row.get('count')) is not int or row['count']!=expected_count)):
        scope.stop('WEVT_RECEIPT_UNPROVED')
    return row


def execute(root,nonce):
    if Path.cwd()!=root or re.fullmatch(scope.NONCE_PATTERN,nonce) is None:
        scope.stop('WEVT_RECEIPT_UNPROVED')
    inpath=root/'reader-input.json'
    outpath=root/'reader-result.json'
    d=scope.read_json(inpath,8192)
    if (type(d) is not dict or set(d)!={'nonce','proof','counters','reference'} or
        d['nonce']!=nonce or type(d['proof']) is not dict or type(d['counters']) is not dict
        or type(d['reference']) is not dict or re.fullmatch(scope.SHA_PATTERN,d['proof'].get('TraceSha256','')) is None):
        scope.stop('WEVT_RECEIPT_UNPROVED')
    pin=d['proof']['TraceSha256']
    frame={'nonce':nonce,'trace':pin,'phase':'READ'}
    def read_ok(observed):
        if type(observed) is not int or observed!=d['reference'].get('records'):
            scope.stop('WEVT_RECEIPT_UNPROVED')
        frame.update(phase='WITNESS',count=observed)
    try:
        result=compare.calibrate(scope.N,d['proof'],d['counters'],root/scope.ETL,root,
                                 closed_reference=d['reference'],on_read=read_ok)
        final=result['semantic_fixture']
        if (result['whole_product']!='NOT_RUN' or final.get('product')!='NOT_RUN'
            or set(final)!=SEMANTIC|{'product'} or not all(final[k] is True for k in SEMANTIC)
            or frame.get('phase')!='WITNESS' or frame['count']!=result['event_count']):
            scope.stop('WEVT_RECEIPT_UNPROVED')
        frame['phase']='PASS'
    except (ValueError,RuntimeError,OSError,KeyError,TypeError) as e:
        frame['reason']=summary(frame['phase'],e)
    classify(frame,pin,nonce,d['reference']['records'])
    # Scope owns name; x-exclusive write and collector validates exact typed fields.
    scope.put_json(outpath,frame)
    return 0
