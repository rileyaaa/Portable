"""Additional preflight for a future exact focused batch, never automatically run it."""
from __future__ import annotations
from dataclasses import dataclass
import os
from pathlib import PureWindowsPath
from calibration import Denied,LOCAL,WINDOWS,ROLES,NONCE,SCOPE,KNOWN,TARGET,calibration,need
from calibration import BoundScratch,legacy_child_scope

FIXED_FIELD={'result','actual_git_pack_total','readonly_before_fixture_mark','synthetic_marked',
             'approved_dispositions','absent','git_origin'}
SHARE_NATIVE={'result':'EXACT_WINDOWS_SHARING_VIOLATION','same_file_while_locked':True,'absent_after_unlock':True}
SHARE_MISSING={'result':'WINDOWS_SHARE_MODE_NOT_RUN','native_only':True}
EXPECT={
 'HARDLINK':{'result':'ACTUAL_HARDLINK_REFUSED_BEFORE_REMOVALS','protected_sentinel_unchanged':True,
             'absent_after_fixture_reset':True},
 'REPLACEMENT':{'result':'ACTUAL_FILE_ID_CHANGE_REFUSED','original_and_replacement_untouched':True,
             'fixture_absence_after_reset':True},
 'LEGACY_CHILD_WRAPPER':{'result':'REAL_CHILD_ROLE_AND_ISOLATED_TEMP_VERIFIED','existing_stage_refused':True,
             'absent_after_exit':True}
}
NAMES={'v','mode','nonce','cases','state','outer_cleanup','scope'}

def validate_case(name,row,mode):
    need(isinstance(row,dict),'CALIBRATION_CASE_SCHEMA')
    if name=='READONLY_GIT':
        need(set(row)==FIXED_FIELD and row['result']=='READONLY_GIT_PACKS_REMOVED' and
             row['absent'] is True and row['git_origin']=='SEALED_REAL_GIT_PACK_BYTES' and type(row['actual_git_pack_total']) is int and
             row['actual_git_pack_total']==3 and type(row['approved_dispositions']) is int and
             row['approved_dispositions']==3 and
             all(type(row[x]) is int and 0<=row[x]<=3 for x in ('readonly_before_fixture_mark','synthetic_marked')) and
             row['readonly_before_fixture_mark']+row['synthetic_marked']==3,'CALIBRATION_READONLY_WITNESS')
    else:
        want=(SHARE_NATIVE if mode==WINDOWS else SHARE_MISSING) if name=='SHARING' else EXPECT[name]
        need(row==want and all(type(row[x]) is type(want[x]) for x in want),'CALIBRATION_CASE_SCOPE')

def validate_receipt(row):
    need(isinstance(row,dict) and row.get('mode') in (WINDOWS,LOCAL) and
         type(row.get('v')) is int and row['v']==1 and isinstance(row.get('nonce'),str) and
         NONCE.fullmatch(row['nonce']),'CALIBRATION_INVALID_ENVELOPE')
    need(row.get('scope')==SCOPE and all(type(row['scope'][x]) is type(SCOPE[x]) for x in SCOPE),
         'CALIBRATION_FIXED_EVIDENCE_SCOPE')
    cases=row.get('cases')
    need(isinstance(cases,dict) and set(cases)==set(ROLES[:len(cases)]),'CALIBRATION_PHASE_ORDER')
    for name in ROLES[:len(cases)]:validate_case(name,cases[name],row['mode'])
    if row.get('state')=='REFUSED':
        actions=('OUTER_ROOT',)+ROLES+('OUTER_CLEANUP',)
        need(set(row)==NAMES|{'reason','failed_stage'} and row.get('outer_cleanup')=='NOT_PROVED'
             and row['failed_stage'] in actions and row['reason'] in KNOWN|{'CALIBRATION_CONTROL_OR_OS_ERROR'},
             'CALIBRATION_REFUSAL_SCHEMA')
        expected=actions.index(row['failed_stage'])
        # Failure before recording the current phase; or after recording it and before its outside sentinel check.
        need(len(cases) in (max(0,expected-1),min(expected,len(ROLES))),'CALIBRATION_REFUSAL_PHASE')
        return {'calibration_pass':False,'state':'REFUSED','eligible_for_later_batch':False}
    need(row.get('state')=='CALIBRATION_ONLY' and set(row)==NAMES and set(cases)==set(ROLES) and
         row.get('outer_cleanup')=='PROVED_ABSENT','CALIBRATION_INCOMPLETE')
    native=row['mode']==WINDOWS and os.name=='nt'
    return {'calibration_pass':native,'state':'WINDOWS_CALIBRATION_ONLY' if native else 'LOCAL_ONLY',
             'eligible_for_later_batch':native}

@dataclass
class _SameProcessPermit:
    target:str
    active:bool=True

def execute_preflight(parent,mode):
    # A receipt loaded from an external file isn't accepted by this operation.
    row=calibration(parent,mode)
    decision=validate_receipt(row)
    permit=_SameProcessPermit(TARGET) if decision['eligible_for_later_batch'] else None
    return row,decision,permit

def native_path_budget(wrapper,run_id):
    # Exact offline census: both historical repo and validated 9,138 member relative names
    # had a maximum of 137 UTF-16 units. The controlled produced-stage roles are disjoint.
    path=PureWindowsPath(wrapper)
    need(path.is_absolute() and not str(path).startswith('\\\\') and run_id.isascii() and
         run_id.isdecimal() and 1<=len(run_id)<=22,'LEGACY_NATIVE_PATH_BUDGET')
    stage=path/('portable-175-qa-'+run_id)
    branches=(stage/'source',stage/'Fresh 便携 Portable'/'Codex')
    used=max(len(str(x).encode('utf-16-le'))//2+1+137 for x in branches)
    need(used<240,'LEGACY_NATIVE_PATH_BUDGET')
    return used

def consume_bound_stage(permit,lease,run_id,approved_environment,target):
    # No GitHub or package operation here. The separately approved caller would obtain exact inputs.
    need(os.name=='nt' and type(permit) is _SameProcessPermit and permit.active and
         target==permit.target==TARGET and isinstance(lease,BoundScratch),'EXACT_NATIVE_CALIBRATION_REQUIRED')
    stage,child_environment=legacy_child_scope(lease,run_id,approved_environment)
    native_path_budget(lease.path,run_id)
    permit.active=False
    return stage,child_environment
