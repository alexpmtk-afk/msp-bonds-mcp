"""Scoped native account-only append, using the existing Google approval gate.

No new permissions, no account alias inference. The plan binds the configured
workbook, exact complete sheet snapshot, original registry and exact rows.
Google Sheets has no atomic compare-and-swap for this operation. Require an
exclusive editing window; appendCells never overwrites existing data, and a
readback mismatch/unknown outcome requires re-reading, not a blind retry.
"""
from datetime import date, datetime, timezone
import json
import os
import re
from .native_account_plan import HEADER, _existing, summarize_account_plan
from .native_account_runtime import ID_RE, plan_registered_accounts, read_account_snapshot
from .record_reconciliation import payload_hash

ACTION = 'vtb_native_accounts_append'
VERSION = 'native-account-append-v1'
HEX = re.compile(r'[0-9a-f]{64}\Z')
MAX_APPEND = 100


def _blocked(reason):
    return {'status':'NATIVE_ACCOUNT_APPEND_BLOCKED','reason':reason,'written':0,
            'write_authorized':False,'import_ready':False}


def _canonical_rows(rows):
    return [[None if v=='' else v for v in r]+[None]*(len(HEADER)-len(r)) for r in rows]


def _utc_date():
    return datetime.now(timezone.utc).date().isoformat()


def validate_intent(p):
    required={'spreadsheet_id','sheet_id','registry_digest','snapshot_digest',
              'snapshot_version','rows','source_observations','import_date','version'}
    if not isinstance(p,dict) or set(p)!=required or p['version']!=VERSION:
        raise ValueError('INVALID_ACCOUNT_INTENT')
    if not isinstance(p['spreadsheet_id'],str) or not ID_RE.fullmatch(p['spreadsheet_id']) or type(p['sheet_id']) is not int or p['sheet_id']<0:
        raise ValueError('INVALID_ACCOUNT_TARGET')
    if any(not isinstance(p[k],str) or not HEX.fullmatch(p[k]) for k in ('registry_digest','snapshot_digest')):
        raise ValueError('INVALID_ACCOUNT_BINDING')
    if not isinstance(p['snapshot_version'],str) or not p['snapshot_version'].isdigit():raise ValueError('INVALID_ACCOUNT_VERSION')
    if not isinstance(p['import_date'],str) or date.fromisoformat(p['import_date']).isoformat()!=p['import_date']:
        raise ValueError('INVALID_ACCOUNT_DATE')
    rows=p['rows']
    if not isinstance(rows,list) or not 1<=len(rows)<=MAX_APPEND or any(not isinstance(r,list) or len(r)!=len(HEADER) for r in rows):
        raise ValueError('INVALID_ACCOUNT_ROWS')
    if any(not isinstance(v,str) or len(v)>512 or v.startswith('=') or any(ord(c)<32 for c in v) for r in rows for v in r):
        raise ValueError('INVALID_ACCOUNT_CELL')
    records=_existing(rows)
    if len(records)!=len(rows) or len({r.key for r in records})!=len(rows):raise ValueError('DUPLICATE_OR_INVALID_ACCOUNT_KEYS')
    sources=p['source_observations']
    if not isinstance(sources,dict) or set(sources)!={r.key for r in records}:raise ValueError('INVALID_SOURCE_GROUPS')
    for r in rows:
        d=dict(zip(HEADER,r))
        if not HEX.fullmatch(d['SHA-256 отчёта']) or d['Источник в отчёте']!='metadata:report_metadata:native_account' or d['Версия парсера']!='native-account-v1' or d['Дата импорта']!=p['import_date'] or d['Статус проверки']!='NATIVE_ID_VERIFIED':
            raise ValueError('INVALID_ACCOUNT_PROVENANCE')
        refs=sources[d['Ключ записи']]
        if not isinstance(refs,list) or not 1<=len(refs)<=1000 or any(not isinstance(x,list) or len(x)!=3 or not isinstance(x[0],str) or not HEX.fullmatch(x[0]) or x[1]!='metadata:report_metadata:native_account' or not isinstance(x[2],str) or not 0<len(x[2])<=64 for x in refs):raise ValueError('INVALID_SOURCE_GROUP')
        if refs!=sorted(refs) or len({tuple(x) for x in refs})!=len(refs) or d['SHA-256 отчёта'] not in {x[0] for x in refs}:raise ValueError('SOURCE_GROUP_MISMATCH')
    return p


def build_intent(plan,snapshot,target,*,import_date):
    if plan.get('status')!='NATIVE_ACCOUNT_PROPOSAL_ONLY' or plan.get('write_authorized') is not False or plan.get('import_ready') is not False:
        raise ValueError('ACCOUNT_PLAN_BLOCKED')
    if snapshot.get('snapshot_complete') is not True or tuple(snapshot['header'])!=HEADER or any(plan.get(k)!=snapshot.get(k) for k in ('snapshot_version','snapshot_digest')):
        raise ValueError('ACCOUNT_SNAPSHOT_BINDING_MISMATCH')
    rows=[];sources={}
    for proposal in plan['proposals']:
        cells=proposal['cells'].copy()
        if tuple(cells)!=HEADER:raise ValueError('ACCOUNT_HEADER_MISMATCH')
        cells['Дата импорта']=import_date
        cells['Статус проверки']='NATIVE_ID_VERIFIED'
        rows.append([v if v is not None else '' for v in cells.values()])
        sources[cells['Ключ записи']]=[list(ref) for ref in proposal['source_observations']]
    if not rows:return None
    old=_canonical_rows(snapshot['existing_rows']);last=max((i+1 for i,r in enumerate(old) if any(v is not None for v in r)),default=0)
    if len(old)+1!=snapshot['grid_rows'] or last+len(rows)>len(old):raise ValueError('ACCOUNT_GRID_CAPACITY')
    return validate_intent({'version':VERSION,'spreadsheet_id':target,'sheet_id':snapshot['sheet_id'],
        'registry_digest':plan['registry_digest'],'snapshot_digest':snapshot['snapshot_digest'],
        'snapshot_version':snapshot['snapshot_version'],'rows':rows,'source_observations':sources,'import_date':import_date})


def prepare_account_append(*,fresh,target,propose=None):
    """Default dry run; explicit callback only creates a pending local approval."""
    try:
        plan,snapshot=fresh()
        intent=build_intent(plan,snapshot,target,import_date=_utc_date())
        result=summarize_account_plan(plan)
        if intent is None:return result|{'status':'NATIVE_ACCOUNT_NO_ADDITIONS'}
        if propose is None:return result|{'status':'NATIVE_ACCOUNT_APPEND_PREVIEW','approval_created':False}
        p=propose(ACTION,json.dumps(intent,ensure_ascii=False))
        if p.get('status')!='PENDING_LOCAL_APPROVAL' or p.get('action')!=ACTION or not isinstance(p.get('plan_id'),str):raise ValueError('APPROVAL_CONTRACT')
        return result|{'status':'NATIVE_ACCOUNT_PENDING_LOCAL_APPROVAL','approval_created':True,'plan_id':p['plan_id']}
    except Exception:return _blocked('ACCOUNT_APPEND_PREPARATION_FAILED')


def execute_account_append(intent,*,target,fresh,read_snapshot,append,registry_unchanged):
    """Called ONLY by existing writes.execute after its global/local gate.

    Callbacks are fixed HOME adapters, not MCP-supplied values. The intent
    must be exactly regenerated from original files and current full snapshot.
    No retries; once append is attempted, an exception means unknown outcome.
    """
    attempted=False
    try:
        validate_intent(intent)
        if intent['spreadsheet_id']!=target or intent['import_date']!=_utc_date():return _blocked('ACCOUNT_TARGET_OR_DATE_CHANGED')
        plan,snapshot=fresh()
        current=build_intent(plan,snapshot,target,import_date=intent['import_date'])
        if current!=intent:return _blocked('ACCOUNT_APPROVED_INTENT_STALE')
        # Re-read again immediately before the single mutation. No generic
        # range or caller-provided cells go to Google independently of intent.
        check=read_snapshot()
        if check.get('snapshot_complete') is not True or tuple(check.get('header',()))!=HEADER or any(check.get(k)!=snapshot.get(k) for k in ('snapshot_version','snapshot_digest','sheet_id','grid_rows')) or not registry_unchanged(intent['registry_digest']):return _blocked('ACCOUNT_PREWRITE_BINDING_CHANGED')
        old=_canonical_rows(check['existing_rows']);last=max((i+1 for i,r in enumerate(old) if any(v is not None for v in r)),default=0)
        expected=[r[:] for r in old];expected[last:last+len(intent['rows'])]=_canonical_rows(intent['rows'])
        # appendCells uses numeric sheetId, appends after last populated row;
        # stringValue prevents formula interpretation and loss of leading 0s.
        request={'requests':[{'appendCells':{'sheetId':intent['sheet_id'],
          'rows':[{'values':[{'userEnteredValue':{'stringValue':v}} if v else {} for v in r]} for r in intent['rows']],
          'fields':'userEnteredValue'}}]}
        attempted=True
        append(request)
        after=read_snapshot()
        if after.get('snapshot_complete') is not True or after.get('sheet_id')!=intent['sheet_id'] or after.get('grid_rows')!=snapshot['grid_rows'] or tuple(after['header'])!=HEADER or _canonical_rows(after['existing_rows'])!=expected or not registry_unchanged(intent['registry_digest']):
            return {'status':'NATIVE_ACCOUNT_READBACK_REVIEW','written':None,'retry_allowed':False,'import_ready':False}
        records=_existing(after['existing_rows'])
        if len({r.key for r in records})!=len(records):return {'status':'NATIVE_ACCOUNT_READBACK_REVIEW','written':None,'retry_allowed':False,'import_ready':False}
        return {'status':'NATIVE_ACCOUNT_APPEND_VERIFIED','written':len(intent['rows']),'readback_matches':True,'import_ready':False}
    except Exception:
        if attempted:return {'status':'NATIVE_ACCOUNT_OUTCOME_UNKNOWN','written':None,'retry_allowed':False,'import_ready':False}
        return _blocked('ACCOUNT_APPEND_PREFLIGHT_FAILED')


def _home_adapters():
    from .archive import archive_root
    from .structured_archive_runtime import _read_bounded, _registry, _verified_file, MAX_REGISTRY_BYTES
    from msp_bonds_mcp.core.paths import runtime_dir
    from msp_bonds_google import workspace as gw
    from hashlib import sha256
    target=os.environ.get('MSP_BONDS_POLICY_SPREADSHEET_ID','').strip()
    if not ID_RE.fullmatch(target):raise ValueError('CONFIGURED_PORTFOLIO_REQUIRED')
    root=archive_root();registry=runtime_dir()/'vtb_archive_registry.json'
    def read():return read_account_snapshot(service=gw._sheets(),drive_metadata=gw.drive_metadata,spreadsheet_id=target)
    def fresh():
        seen=[]
        def capture():
            s=read();seen.append(s);return s
        plan=plan_registered_accounts(root,registry,read_snapshot=capture)
        return plan,seen[0] if len(seen)==1 else {}
    def unchanged(digest):
        from pathlib import Path
        from .native_account_runtime import MAX_ARCHIVE_BYTES
        raw=_read_bounded(registry,MAX_REGISTRY_BYTES)
        if sha256(raw).hexdigest()!=digest:return False
        entries=_registry(raw)
        if sum(r['size_bytes'] for r,p in entries)>MAX_ARCHIVE_BYTES:return False
        rroot=Path(root).resolve(strict=True)
        for r,p in entries:_verified_file(rroot,p,r)
        return sha256(_read_bounded(registry,MAX_REGISTRY_BYTES)).hexdigest()==digest
    def append(body):return gw._sheets().spreadsheets().batchUpdate(spreadsheetId=target,body=body).execute(num_retries=0)
    return target,fresh,read,append,unchanged


def prepare_home_account_append(create_approval=False):
    try:
        if type(create_approval) is not bool:return _blocked('INVALID_APPROVAL_REQUEST')
        target,fresh,_,_,_=_home_adapters()
        from msp_bonds_google.approvals import propose
        return prepare_account_append(fresh=fresh,target=target,propose=propose if create_approval else None)
    except Exception:return _blocked('ACCOUNT_HOME_ADAPTER_FAILED')


def execute_home_account_append(intent,plan_id):
    # Defense in depth: do not enable or bypass the existing global gate.
    if os.environ.get('MSP_GOOGLE_WRITES_ENABLED','0')!='1':return _blocked('GOOGLE_WRITES_DISABLED')
    from .native_account_journal import run_logged
    from msp_bonds_mcp.core.paths import runtime_dir
    validate_intent(intent)
    target,fresh,read,append,unchanged=_home_adapters()
    return run_logged(runtime_dir()/'vtb_native_account_append.sqlite3',plan_id,intent,lambda:execute_account_append(intent,target=target,fresh=fresh,read_snapshot=read,append=append,registry_unchanged=unchanged))
