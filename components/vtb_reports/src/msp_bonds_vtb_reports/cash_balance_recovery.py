"""Recover a consumed cash batch's readback marker, never append financial rows.

Exact suffix and reconstructed pre-append full-grid fingerprints are required.
No automatic replays. A new local approval is required for the marker update.
"""
from copy import deepcopy
from contextlib import closing
import json, os, re, sqlite3
from pathlib import Path
from .cash_balance_commit import (ACTION as ORIGINAL_ACTION, ACCOUNT, PENDING, VERIFIED,
    _binding, _adapters, validate_intent as validate_original)
from .cash_balance_batch import TABLE,JOURNAL,CONTROL,HEADERS,_snapshot
from .native_account_runtime import ID_RE,MAX_SHEET_ROWS
from .record_reconciliation import payload_hash

ACTION='vtb_cash_journal_finalize'
VERSION='cash-journal-finalize-v1'
PID=re.compile(r'[a-f0-9]{32}\Z')
DIGEST=re.compile(r'[a-f0-9]{64}\Z')

def _blocked(reason):return {'status':'CASH_JOURNAL_RECOVERY_REVIEW','reason':reason,'retry_allowed':False,'write_authorized':False,'import_ready':False}

def read_original(approval_db,event_db,plan_id):
    if not isinstance(plan_id,str) or not PID.fullmatch(plan_id):raise ValueError('PLAN_ID')
    def connect(p):
        p=Path(p)
        if not p.is_file() or p.is_symlink():raise ValueError('LOCAL_EVIDENCE_MISSING')
        return sqlite3.connect(p.resolve().as_uri()+'?mode=ro',uri=True,timeout=10)
    with closing(connect(approval_db)) as c:
        row=c.execute('SELECT action,params,status FROM plans WHERE id=?',(plan_id,)).fetchone()
    if not row or row[0]!=ORIGINAL_ACTION or row[2]!='CONSUMED' or len(row[1])>150000:raise ValueError('ORIGINAL_NOT_CONSUMED')
    p=validate_original(json.loads(row[1]));h=payload_hash(p)
    with closing(connect(event_db)) as c:
        e=c.execute("SELECT digest,status FROM events WHERE plan_id=? AND phase='START'",(plan_id,)).fetchone()
    if e!=(h,'STARTED'):raise ValueError('ORIGINAL_START_MISSING_OR_CHANGED')
    return p


def _digest(tab,s,rows):
    grid=(s['sheet_id'],s['grid_rows'],len(HEADERS[tab]))
    if tab==TABLE:
        cells=[[{'numeric_decimal':v['decimal']} if isinstance(v,dict) else v for v in r] for r in rows]
        return payload_hash({'grid':grid,'rows':[list(HEADERS[tab])]+cells})
    return payload_hash({'grid':grid,'header':list(HEADERS[tab]),'rows':rows})


def inspect(original,original_id,snapshots,target):
    validate_original(original)
    if not PID.fullmatch(original_id) or target!=original['spreadsheet_id']:raise ValueError('TARGET_CHANGED')
    now=_binding(snapshots);old=original['binding']
    if any((v['sheet_id'],v['grid_rows'])!=(old[t]['sheet_id'],old[t]['grid_rows']) for t,v in now.items()) or now[ACCOUNT]['snapshot_digest']!=old[ACCOUNT]['snapshot_digest']:raise ValueError('GRID_OR_ACCOUNT_CHANGED')
    current={t:_snapshot(t,snapshots[t]) for t in HEADERS}
    if all(now[t]['snapshot_digest']==old[t]['snapshot_digest'] for t in HEADERS):return 'NOT_APPLIED',None
    rows=deepcopy(original['rows']);states=set();indexes=[]
    if not rows[JOURNAL]:raise ValueError('NO_ORIGINAL_JOURNAL')
    for r in rows[JOURNAL]:r[14]=original_id
    for t,expected in rows.items():
        actual=current[t];last=max((i+1 for i,r in enumerate(actual) if any(v is not None for v in r)),default=0)
        start=last-len(expected)
        if start<0:raise ValueError('APPEND_NOT_PROVEN')
        observed=deepcopy(actual[start:last]);reference=deepcopy(expected)
        if t==JOURNAL:
            states={r[15] for r in observed}
            if states not in ({PENDING},{VERIFIED}):raise ValueError('JOURNAL_STATE_MIXED_OR_UNKNOWN')
            for r in observed:r[15]=PENDING
            indexes=list(range(start,last))
        if observed!=reference:raise ValueError('APPEND_NOT_PROVEN')
        before=actual[:start]+[[None]*len(HEADERS[t]) for _ in range(len(actual)-start)]
        if _digest(t,snapshots[t],before)!=old[t]['snapshot_digest']:raise ValueError('PREVIOUS_GRID_NOT_PROVEN')
    if states=={VERIFIED}:return 'ALREADY_VERIFIED',None
    intent={'version':VERSION,'spreadsheet_id':target,'original_plan_id':original_id,'original_digest':payload_hash(original),'registry_digest':original['registry_digest'],'binding':now,'journal_count':len(indexes),'start_row_index':indexes[0]+1}
    return 'PENDING_VERIFIED',validate_intent(intent)


def validate_intent(p):
    if not isinstance(p,dict) or set(p)!={'version','spreadsheet_id','original_plan_id','original_digest','registry_digest','binding','journal_count','start_row_index'} or p['version']!=VERSION:raise ValueError('RECOVERY_INTENT')
    if not ID_RE.fullmatch(p['spreadsheet_id']) or not PID.fullmatch(p['original_plan_id']) or not DIGEST.fullmatch(p['original_digest']) or not DIGEST.fullmatch(p['registry_digest']):raise ValueError('RECOVERY_ID')
    b=p['binding'];n=p['journal_count'];i=p['start_row_index']
    if set(b)!={ACCOUNT,*HEADERS} or type(n) is not int or type(i) is not int or not 1<=n<=1000 or not 1<=i<MAX_SHEET_ROWS:raise ValueError('RECOVERY_SCOPE')
    for v in b.values():
        if set(v)!={'sheet_id','grid_rows','snapshot_digest','snapshot_version','snapshot_modified'} or type(v['sheet_id']) is not int or v['sheet_id']<0 or type(v['grid_rows']) is not int or not 1<=v['grid_rows']<=MAX_SHEET_ROWS or not DIGEST.fullmatch(v['snapshot_digest']) or not isinstance(v['snapshot_version'],str) or not v['snapshot_version'].isdigit() or not isinstance(v['snapshot_modified'],str) or not v['snapshot_modified']:raise ValueError('RECOVERY_BINDING')
    if i+n>b[JOURNAL]['grid_rows'] or len({v['sheet_id'] for v in b.values()})!=4 or len({(v['snapshot_version'],v['snapshot_modified']) for v in b.values()})!=1:raise ValueError('RECOVERY_BINDING')
    return p


def prepare(original_id,*,target,load,read,unchanged,propose=None):
    try:
        original=load(original_id);state,p=inspect(original,original_id,read(),target)
        if not unchanged(original['registry_digest']):return _blocked('ORIGINAL_ARCHIVE_CHANGED')
        if state=='NOT_APPLIED':return _blocked('NO_APPEND_OBSERVED_MANUAL_REVIEW')
        if state=='ALREADY_VERIFIED':return {'status':'CASH_JOURNAL_ALREADY_VERIFIED','write_authorized':False,'import_ready':False}
        out={'status':'CASH_JOURNAL_RECOVERY_PREVIEW','journal_rows':p['journal_count'],'financial_rows_to_write':0,'write_authorized':False,'import_ready':False}
        if propose is None:return out
        x=propose(ACTION,json.dumps(p,ensure_ascii=False))
        if x.get('status')!='PENDING_LOCAL_APPROVAL' or x.get('action')!=ACTION or not PID.fullmatch(x.get('plan_id','')):raise ValueError('APPROVAL_CONTRACT')
        return out|{'status':'CASH_JOURNAL_PENDING_LOCAL_APPROVAL','plan_id':x['plan_id']}
    except Exception:return _blocked('RECOVERY_EVIDENCE_NOT_PROVEN')


def execute(p,*,target,load,read,mutate,unchanged):
    attempted=False
    try:
        validate_intent(p);oid=p['original_plan_id'];original=load(oid);snap=read();state,expected=inspect(original,oid,snap,target)
        if state!='PENDING_VERIFIED' or expected!=p or not unchanged(original['registry_digest']) or _binding(read())!=p['binding']:return _blocked('RECOVERY_INTENT_STALE')
        i,n=p['start_row_index'],p['journal_count'];sid=snap[JOURNAL]['sheet_id']
        attempted=True
        mutate({'requests':[{'updateCells':{'range':{'sheetId':sid,'startRowIndex':i,'endRowIndex':i+n,'startColumnIndex':15,'endColumnIndex':16},'rows':[{'values':[{'userEnteredValue':{'stringValue':VERIFIED}}]} for _ in range(n)],'fields':'userEnteredValue'}}]})
        state,_=inspect(original,oid,read(),target)
        if state!='ALREADY_VERIFIED' or not unchanged(original['registry_digest']):raise ValueError('READBACK_UNPROVEN')
        return {'status':'CASH_JOURNAL_RECOVERY_VERIFIED','journal_rows':n,'financial_rows_written':0,'readback_matches':True,'import_ready':False}
    except Exception:return _blocked('RECOVERY_OUTCOME_UNKNOWN' if attempted else 'RECOVERY_EVIDENCE_NOT_PROVEN')


def _home():
    from msp_bonds_mcp.core.paths import runtime_dir
    t,_,r,m,u=_adapters();d=runtime_dir()
    return t,lambda pid:read_original(d/'approvals.sqlite3',d/'vtb_cash_balance_append.sqlite3',pid),r,m,u


def prepare_home_cash_recovery(original_plan_id,create_approval=False):
    try:
        if type(create_approval) is not bool:return _blocked('INVALID_APPROVAL_REQUEST')
        from msp_bonds_google.approvals import propose
        t,l,r,_,u=_home()
        return prepare(original_plan_id,target=t,load=l,read=r,unchanged=u,propose=propose if create_approval else None)
    except Exception:return _blocked('HOME_ADAPTER_FAILED')


def execute_home_cash_recovery(p,plan_id):
    if os.environ.get('MSP_GOOGLE_WRITES_ENABLED','0')!='1':return _blocked('GOOGLE_WRITES_DISABLED')
    if not PID.fullmatch(plan_id):return _blocked('INVALID_APPROVAL_ID')
    try:
        t,l,r,m,u=_home();return execute(p,target=t,load=l,read=r,mutate=m,unchanged=u)
    except Exception:return _blocked('HOME_ADAPTER_FAILED')
