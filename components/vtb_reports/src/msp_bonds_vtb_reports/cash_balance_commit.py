"""Bound a cash-only import to four complete sheets and exact original bytes.

This component uses the existing local approval lifecycle. The preparation
path does not write to Google. A batch contains cash rows, a partial source
journal and unresolved issues; no report is declared fully imported. The
first batch uses one atomic Google batchUpdate request. Finalization of the
journal readback field is a second, separately verified, bounded request.
No automatic retries, overwrites of business rows or permission changes.
"""
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
import json, os, re, sqlite3
from contextlib import closing
from .cash_balance_batch import HEADERS, TABLE, JOURNAL, CONTROL, canonical, build_batch, _snapshot, _time, SCHEMA
from .cash_balance_plan import summarize_cash_plan, DIGEST
from .cash_balance_runtime import plan_registered_cash_balances, read_cash_and_account_snapshots
from .native_account_runtime import ID_RE, _version, PAGE_ROWS, MAX_SHEET_ROWS, MAX_ARCHIVE_BYTES
from .structured_archive_runtime import _read_bounded, _registry, _verified_file, MAX_REGISTRY_BYTES
from .record_reconciliation import payload_hash

ACTION='vtb_cash_balances_append'
VERSION='cash-balance-append-v1'
ACCOUNT='Счета'
MAX_INTENT_CHARS=150000
PENDING='ПОДЛЕЖИТ СВЕРКЕ'
VERIFIED='ПЕРЕЧИТАНО: СОВПАДАЕТ'


def _now():return datetime.now(timezone.utc).isoformat()

def _blocked(reason):return {'status':'CASH_BALANCE_APPEND_BLOCKED','reason':reason,'written':0,'import_ready':False,'write_authorized':False}

def _unknown(reason):return {'status':'CASH_BALANCE_OUTCOME_UNKNOWN','reason':reason,'written':None,'retry_allowed':False,'import_ready':False}


def read_audit_snapshot(*, service, drive_metadata, spreadsheet_id, tab):
    if tab not in (JOURNAL,CONTROL) or not ID_RE.fullmatch(spreadsheet_id):raise ValueError('INVALID_AUDIT_TAB')
    before=_version(drive_metadata(spreadsheet_id),spreadsheet_id);api=service.spreadsheets();header=HEADERS[tab]
    def shape():
        d=api.get(spreadsheetId=spreadsheet_id,fields='spreadsheetId,sheets(properties(sheetId,title,sheetType,gridProperties(rowCount,columnCount)))').execute()
        if d.get('spreadsheetId')!=spreadsheet_id:raise ValueError('WRONG_SPREADSHEET')
        matches=[s['properties'] for s in d.get('sheets',[]) if s.get('properties',{}).get('title')==tab]
        if len(matches)!=1:raise ValueError('AUDIT_TAB_NOT_UNIQUE')
        t=matches[0];g=t.get('gridProperties',{});n,c,sid=g.get('rowCount'),g.get('columnCount'),t.get('sheetId')
        if t.get('sheetType')!='GRID' or type(sid) is not int or sid<0 or type(n) is not int or not 1<=n<=MAX_SHEET_ROWS or c!=len(header):raise ValueError('AUDIT_GRID_UNSUPPORTED')
        return sid,n,c
    grid=shape();rows=[]
    for first in range(1,grid[1]+1,PAGE_ROWS):
        last=min(grid[1],first+PAGE_ROWS-1);rng=f"'{tab}'!A{first}:{chr(64+len(header))}{last}"
        d=api.values().get(spreadsheetId=spreadsheet_id,range=rng,majorDimension='ROWS',valueRenderOption='FORMULA').execute()
        v=d.get('values',[])
        if d.get('range','').replace("'",'')!=rng.replace("'",'') or d.get('majorDimension','ROWS')!='ROWS' or not isinstance(v,list) or len(v)>last-first+1:raise ValueError('AUDIT_RANGE_INVALID')
        rows.extend(v+[[] for _ in range(last-first+1-len(v))])
    if tuple(rows[0])!=header or shape()!=grid or _version(drive_metadata(spreadsheet_id),spreadsheet_id)!=before:raise ValueError('AUDIT_SNAPSHOT_CHANGED')
    c=canonical(tab,rows[1:]);return {'header':rows[0],'existing_rows':rows[1:],'snapshot_complete':True,'snapshot_version':before[0],'snapshot_modified':before[1],'snapshot_digest':payload_hash({'grid':grid,'header':list(header),'rows':c}),'grid_rows':grid[1],'sheet_id':grid[0]}


def read_all(*,service,drive_metadata,spreadsheet_id):
    before=_version(drive_metadata(spreadsheet_id),spreadsheet_id);args=dict(service=service,drive_metadata=drive_metadata,spreadsheet_id=spreadsheet_id)
    a,c=read_cash_and_account_snapshots(**args);out={ACCOUNT:a,TABLE:c}
    for tab in (JOURNAL,CONTROL):out[tab]=read_audit_snapshot(**args,tab=tab)
    if any((v['snapshot_version'],v['snapshot_modified'])!=before for v in out.values()) or len({v['sheet_id'] for v in out.values()})!=4 or _version(drive_metadata(spreadsheet_id),spreadsheet_id)!=before:raise ValueError('FOUR_TAB_VERSION_CHANGED')
    return out


def _binding(snapshots):
    if set(snapshots)!={ACCOUNT,*HEADERS}:raise ValueError('REQUIRED_FOUR_TABS')
    out={}
    for tab,s in snapshots.items():
        if s.get('snapshot_complete') is not True:raise ValueError('INCOMPLETE_SNAPSHOT')
        if tab!=ACCOUNT:_snapshot(tab,s)
        d={k:s[k] for k in ('sheet_id','grid_rows','snapshot_digest','snapshot_version','snapshot_modified')}
        if not DIGEST.fullmatch(d['snapshot_digest']) or not d['snapshot_version'].isdigit() or not d['snapshot_modified']:raise ValueError('INVALID_SNAPSHOT_BINDING')
        out[tab]=d
    if len({x['sheet_id'] for x in out.values()})!=4 or len({(x['snapshot_version'],x['snapshot_modified']) for x in out.values()})!=1:raise ValueError('SNAPSHOTS_NOT_BOUND')
    return out


def validate_intent(p):
    required={'version','spreadsheet_id','registry_digest','binding','batch_id','started','finished','rows','source_audit','finalize_journal_readback'}
    if not isinstance(p,dict) or set(p)!=required or p['version']!=VERSION or not isinstance(p['spreadsheet_id'],str) or not ID_RE.fullmatch(p['spreadsheet_id']) or not DIGEST.fullmatch(p['registry_digest']) or not re.fullmatch('[a-f0-9]{32}',p['batch_id']) or p['finalize_journal_readback']!=VERIFIED:raise ValueError('INTENT_INVALID')
    if _time(p['finished'])<_time(p['started']) or len(json.dumps(p,ensure_ascii=False))>MAX_INTENT_CHARS:raise ValueError('INTENT_LIMIT_OR_TIME')
    if set(p['binding'])!={ACCOUNT,*HEADERS} or set(p['rows'])!=set(HEADERS) or not isinstance(p['source_audit'],list) or len(p['source_audit'])>1000:raise ValueError('INTENT_SCOPE')
    for b in p['binding'].values():
        if set(b)!={'sheet_id','grid_rows','snapshot_digest','snapshot_version','snapshot_modified'} or type(b['sheet_id']) is not int or b['sheet_id']<0 or type(b['grid_rows']) is not int or not 1<=b['grid_rows']<=MAX_SHEET_ROWS or not DIGEST.fullmatch(b['snapshot_digest']) or not isinstance(b['snapshot_version'],str) or not b['snapshot_version'].isdigit() or not b['snapshot_modified']:raise ValueError('INTENT_BINDING')
    if len({b['sheet_id'] for b in p['binding'].values()})!=4 or len({(b['snapshot_version'],b['snapshot_modified']) for b in p['binding'].values()})!=1:raise ValueError('INTENT_BINDING')
    for t,rows in p['rows'].items():
        if not isinstance(rows,list) or len(rows)>1000 or any(not isinstance(r,list) or len(r)!=len(HEADERS[t]) for r in rows):raise ValueError('INTENT_ROWS')
        # canonical representation is JSON-safe: numeric cash is an explicit
        # decimal object; all other fields are null, string or integral count.
        for r in rows:
            for i,v in enumerate(r):
                if t==TABLE and i==7:
                    if not isinstance(v,dict) or set(v)!={'decimal'} or not isinstance(v['decimal'],str):raise ValueError('INTENT_AMOUNT')
                elif t==JOURNAL and 7<=i<=12:
                    if type(v) is not int or not 0<=v<=250000:raise ValueError('INTENT_COUNT')
                elif v is not None and (not isinstance(v,str) or v.startswith('=') or len(v)>4096):raise ValueError('INTENT_TEXT')
    if not p['rows'][TABLE] and not p['rows'][CONTROL]:raise ValueError('EMPTY_INTENT')
    if any(r[0]!=p['batch_id'] or r[14]!=p['batch_id'] or r[15]!=PENDING for r in p['rows'][JOURNAL]):raise ValueError('JOURNAL_INTENT_ID')
    return p


def build_intent(plan,snapshots,target,*,started,finished):
    binding=_binding(snapshots)
    if any(r[6]==TABLE and r[15]==PENDING for r in _snapshot(JOURNAL,snapshots[JOURNAL])):raise ValueError('PREVIOUS_CASH_JOURNAL_PENDING')
    if plan.get('account_snapshot_digest')!=binding[ACCOUNT]['snapshot_digest']:raise ValueError('ACCOUNT_BINDING')
    batch_id=payload_hash({'binding':binding,'registry':plan['registry_digest'],'started':started,'finished':finished})[:32]
    b=build_batch(plan,snapshots,batch_id=batch_id,approval_id=batch_id,started=started,finished=finished)
    if b['status']=='NO_CHANGES':return None
    # The actual approval ID is assigned by the existing approval DB. The
    # explicitly reserved journal column is the only substituted field.
    return validate_intent({'version':VERSION,'spreadsheet_id':target,'registry_digest':plan['registry_digest'],'binding':binding,'batch_id':batch_id,'started':started,'finished':finished,'rows':{t:canonical(t,b['rows'][t]) for t in HEADERS},'source_audit':plan['audit'],'finalize_journal_readback':VERIFIED})


def prepare(*,target,fresh,propose=None):
    try:
        start=_now();p,s=fresh();end=_now();intent=build_intent(p,s,target,started=start,finished=end);out=summarize_cash_plan(p)
        if intent is None:return out|{'status':'CASH_BALANCE_NO_ADDITIONS'}
        out=out|{'planned_companion_rows':{t:len(intent['rows'][t]) for t in HEADERS},'approval_created':False}
        if propose is None:return out|{'status':'CASH_BALANCE_APPEND_PREVIEW'}
        x=propose(ACTION,json.dumps(intent,ensure_ascii=False))
        if x.get('status')!='PENDING_LOCAL_APPROVAL' or x.get('action')!=ACTION or not re.fullmatch('[0-9a-f]{32}',x.get('plan_id','')):raise ValueError('APPROVAL_CONTRACT')
        return out|{'status':'CASH_BALANCE_PENDING_LOCAL_APPROVAL','approval_created':True,'plan_id':x['plan_id']}
    except ValueError as exc:
        if str(exc)=='PREVIOUS_CASH_JOURNAL_PENDING':return _blocked('PREVIOUS_CASH_JOURNAL_PENDING')
        return _blocked('CASH_PREPARATION_FAILED')
    except Exception:return _blocked('CASH_PREPARATION_FAILED')


def execute(intent,plan_id,*,target,fresh,read,mutate,registry_unchanged):
    attempted=False;verified=False
    try:
        validate_intent(intent)
        if not re.fullmatch('[0-9a-f]{32}',plan_id) or target!=intent['spreadsheet_id'] or _time(intent['finished']).date()!=datetime.now(timezone.utc).date():return _blocked('TARGET_OR_DATE_CHANGED')
        p,s=fresh()
        if build_intent(p,s,target,started=intent['started'],finished=intent['finished'])!=intent:return _blocked('APPROVED_INTENT_STALE')
        b=build_batch(p,s,batch_id=intent['batch_id'],approval_id=plan_id,started=intent['started'],finished=intent['finished'])
        if _binding(read())!=intent['binding'] or not registry_unchanged(intent['registry_digest']):return _blocked('PREWRITE_BINDING_CHANGED')
        attempted=True;mutate({'requests':b['requests']})
        after=read();after_binding=_binding(after)
        def matches(snap,expected):
            bind=_binding(snap)
            if any(bind[t]['sheet_id']!=intent['binding'][t]['sheet_id'] or bind[t]['grid_rows']!=intent['binding'][t]['grid_rows'] for t in bind) or bind[ACCOUNT]['snapshot_digest']!=intent['binding'][ACCOUNT]['snapshot_digest']:return False
            return all(_snapshot(t,snap[t])==expected[t] for t in HEADERS)
        if not matches(after,b['expected']) or not registry_unchanged(intent['registry_digest']):return _unknown('BATCH_READBACK_MISMATCH')
        verified=True
        # Only the just-appended journal cells may be finalized; preflight
        # and postflight check the four full grids again. Sheets has no CAS.
        expected=b['expected'];indexes=[i for i,r in enumerate(expected[JOURNAL]) if r[0]==intent['batch_id'] and r[14]==plan_id]
        if len(indexes)!=len(b['rows'][JOURNAL]) or not indexes or indexes!=list(range(indexes[0],indexes[-1]+1)):raise ValueError('JOURNAL_RANGE_UNPROVEN')
        if _binding(read())!=after_binding:return {'status':'CASH_BALANCE_DATA_VERIFIED_JOURNAL_PENDING','written':len(b['rows'][TABLE]),'readback_matches':True,'retry_allowed':False,'import_ready':False}
        first=indexes[0]+1;last=indexes[-1]+2
        mutate({'requests':[{'updateCells':{'range':{'sheetId':s[JOURNAL]['sheet_id'],'startRowIndex':first,'endRowIndex':last,'startColumnIndex':15,'endColumnIndex':16},'rows':[{'values':[{'userEnteredValue':{'stringValue':VERIFIED}}]} for _ in indexes],'fields':'userEnteredValue'}}]})
        for i in indexes:expected[JOURNAL][i][15]=VERIFIED
        if not matches(read(),expected) or not registry_unchanged(intent['registry_digest']):return _unknown('FINAL_READBACK_MISMATCH')
        return {'status':'CASH_BALANCE_APPEND_VERIFIED','written':len(b['rows'][TABLE]),'journal_rows':len(b['rows'][JOURNAL]),'review_rows':len(b['rows'][CONTROL]),'readback_matches':True,'import_ready':False}
    except Exception:
        return _unknown('JOURNAL_FINALIZATION_UNKNOWN' if verified else 'BATCH_OUTCOME_UNKNOWN') if attempted else _blocked('PREFLIGHT_FAILED')


def _adapters():
    from .archive import archive_root
    from msp_bonds_mcp.core.paths import runtime_dir
    from msp_bonds_google import workspace as gw
    target=os.environ.get('MSP_BONDS_POLICY_SPREADSHEET_ID','').strip()
    if not ID_RE.fullmatch(target):raise ValueError('PORTFOLIO_NOT_CONFIGURED')
    root=archive_root();registry=runtime_dir()/'vtb_archive_registry.json'
    def read():return read_all(service=gw._sheets(),drive_metadata=gw.drive_metadata,spreadsheet_id=target)
    def fresh():
        seen=[]
        def capture():
            s=read();seen.append(s);return s[ACCOUNT],s[TABLE]
        p=plan_registered_cash_balances(root,registry,read_snapshots=capture)
        return p,seen[0] if len(seen)==1 else {}
    def unchanged(digest):
        raw=_read_bounded(registry,MAX_REGISTRY_BYTES)
        if sha256(raw).hexdigest()!=digest:return False
        entries=_registry(raw)
        if sum(r['size_bytes'] for r,_ in entries)>MAX_ARCHIVE_BYTES:return False
        rroot=Path(root).resolve(strict=True)
        for r,p in entries:_verified_file(rroot,p,r)
        return sha256(_read_bounded(registry,MAX_REGISTRY_BYTES)).hexdigest()==digest
    def mutate(body):return gw._sheets().spreadsheets().batchUpdate(spreadsheetId=target,body=body).execute(num_retries=0)
    return target,fresh,read,mutate,unchanged


def prepare_home_cash_append(create_approval=False):
    try:
        if type(create_approval) is not bool:return _blocked('INVALID_APPROVAL_REQUEST')
        from msp_bonds_google.approvals import propose
        t,f,*_=_adapters();return prepare(target=t,fresh=f,propose=propose if create_approval else None)
    except Exception:return _blocked('HOME_ADAPTER_FAILED')


def execute_home_cash_append(intent,plan_id):
    # The registered dispatcher must consume an approved plan before calling.
    if os.environ.get('MSP_GOOGLE_WRITES_ENABLED','0')!='1':return _blocked('GOOGLE_WRITES_DISABLED')
    from msp_bonds_mcp.core.paths import runtime_dir
    validate_intent(intent);t,f,r,m,u=_adapters()
    path=runtime_dir()/'vtb_cash_balance_append.sqlite3'
    digest=payload_hash(intent)
    try:
        with closing(sqlite3.connect(path,timeout=10)) as c,c:
            c.execute('CREATE TABLE IF NOT EXISTS events(plan_id TEXT,phase TEXT,at_utc TEXT,digest TEXT,status TEXT,written INTEGER,PRIMARY KEY(plan_id,phase))')
            c.execute('INSERT INTO events VALUES(?,?,?,?,?,?)',(plan_id,'START',_now(),digest,'STARTED',None))
    except (OSError,sqlite3.Error):return _blocked('AUDIT_START_FAILED_OR_ALREADY_STARTED')
    out=execute(intent,plan_id,target=t,fresh=f,read=r,mutate=m,registry_unchanged=u)
    try:
        with closing(sqlite3.connect(path,timeout=10)) as c,c:c.execute('INSERT INTO events VALUES(?,?,?,?,?,?)',(plan_id,'END',_now(),digest,out['status'],out.get('written')))
    except (OSError,sqlite3.Error):return _unknown('AUDIT_FINALIZATION_FAILED')
    return out
