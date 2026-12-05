"""Read-only verified archive and full account-sheet snapshot adapter.

Local CLI only; no Google write calls, no approval creation. Runtime output
contains counts/digests, never private account IDs or proposed row values.
"""
from hashlib import sha256
from pathlib import Path
import os
import re
from .native_account_plan import HEADER, plan_native_accounts, summarize_account_plan
from .record_reconciliation import payload_hash
from .row_draft import draft_document, MAX_ROWS
from .structured_archive_runtime import (
    FAMILY, MAX_REGISTRY_BYTES, _read_bounded, _registry, _verified_file,
)

MAX_SHEET_ROWS = 10000
MAX_ARCHIVE_BYTES = 128 * 1024 * 1024
PAGE_ROWS = 200
TAB = 'Счета'
ID_RE = re.compile(r'[A-Za-z0-9_-]{1,128}\Z')


def _fail(reason):
    return {'status':'NATIVE_ACCOUNT_RUNTIME_BLOCKED','reason':reason,'proposals':[],
            'write_authorized':False,'import_ready':False}


def _version(meta, spreadsheet_id):
    if not isinstance(meta,dict) or meta.get('id')!=spreadsheet_id or meta.get('mimeType')!='application/vnd.google-apps.spreadsheet' or meta.get('trashed') is not False:
        raise ValueError('SHEET_METADATA_INVALID')
    version, modified = meta.get('version'), meta.get('modifiedTime')
    if not isinstance(version,str) or not version.isdigit() or not isinstance(modified,str) or not modified:
        raise ValueError('SHEET_VERSION_UNAVAILABLE')
    return version, modified


def read_account_snapshot(*, service, drive_metadata, spreadsheet_id):
    """Read all rows, including formulas that evaluate to an empty string.

    Never trust the first empty rows as proof that the tab is empty. Version
    and grid geometry must be unchanged throughout the bounded read.
    """
    if not isinstance(spreadsheet_id,str) or not ID_RE.fullmatch(spreadsheet_id):raise ValueError('INVALID_SPREADSHEET_ID')
    before=_version(drive_metadata(spreadsheet_id),spreadsheet_id)
    api=service.spreadsheets()
    def shape():
        data=api.get(spreadsheetId=spreadsheet_id,fields='spreadsheetId,sheets(properties(sheetId,title,gridProperties(rowCount,columnCount),sheetType))').execute()
        if data.get('spreadsheetId')!=spreadsheet_id:raise ValueError('WRONG_SPREADSHEET')
        tabs=[s['properties'] for s in data.get('sheets',[]) if s.get('properties',{}).get('title')==TAB]
        if len(tabs)!=1:raise ValueError('ACCOUNT_TAB_MISSING_OR_AMBIGUOUS')
        t=tabs[0];g=t.get('gridProperties',{});n,c=g.get('rowCount'),g.get('columnCount')
        if t.get('sheetType')!='GRID' or type(t.get('sheetId')) is not int or type(n) is not int or not 1<=n<=MAX_SHEET_ROWS or c!=len(HEADER):raise ValueError('ACCOUNT_GRID_UNSUPPORTED')
        return t['sheetId'], n, c
    grid=shape();n=grid[1];rows=[]
    for first in range(1,n+1,PAGE_ROWS):
        last=min(n,first+PAGE_ROWS-1);rng=f"'{TAB}'!A{first}:N{last}"
        out=api.values().get(spreadsheetId=spreadsheet_id,range=rng,majorDimension='ROWS',valueRenderOption='FORMULA').execute()
        returned=out.get('range','')
        if returned.replace("'",'')!=rng.replace("'",'') or out.get('majorDimension','ROWS')!='ROWS':raise ValueError('ACCOUNT_RANGE_MISMATCH')
        vals=out.get('values',[])
        if not isinstance(vals,list) or len(vals)>last-first+1 or any(not isinstance(r,list) or len(r)>len(HEADER) for r in vals):raise ValueError('ACCOUNT_RANGE_INVALID')
        rows.extend(vals+[[] for _ in range(last-first+1-len(vals))])
    final_shape=shape()
    after=_version(drive_metadata(spreadsheet_id),spreadsheet_id)
    if before!=after or final_shape!=grid:raise ValueError('ACCOUNT_SNAPSHOT_CHANGED')
    if tuple(rows[0])!=HEADER:raise ValueError('ACCOUNT_HEADER_MISMATCH')
    # All account fields are text. Formula strings, bools, and numeric cells
    # cannot be accepted as stable native identifier values.
    if any(v is not None and not isinstance(v,str) for r in rows for v in r):raise ValueError('ACCOUNT_SNAPSHOT_NON_TEXT')
    if any(isinstance(v,str) and v.startswith('=') for r in rows for v in r):raise ValueError('ACCOUNT_SNAPSHOT_FORMULA')
    canonical=[[None if v=='' else v for v in r]+[None]*(len(HEADER)-len(r)) for r in rows]
    return {'header':rows[0],'existing_rows':rows[1:],'snapshot_complete':True,
            'snapshot_version':before[0], 'snapshot_modified':before[1],
            'snapshot_digest':payload_hash({'grid':grid,'rows':canonical}), 'grid_rows':n,'sheet_id':grid[0]}


def plan_registered_accounts(root, registry_path, *, read_snapshot):
    """Verify all originals in one local invocation and compare a fresh tab.

    No writes; no plan that is ready to execute. The read-only binding must
    be recomputed immediately before any separately approved future write.
    """
    try:
        if root is None:return _fail('ARCHIVE_NOT_CONFIGURED')
        root=Path(root).resolve(strict=True)
        if not root.is_dir():return _fail('ARCHIVE_ROOT_UNAVAILABLE')
        registry_path=Path(registry_path);raw=_read_bounded(registry_path,MAX_REGISTRY_BYTES)
        reg_digest=sha256(raw).hexdigest();entries=_registry(raw)
        if sum(r['size_bytes'] for r,p in entries)>MAX_ARCHIVE_BYTES:return _fail('ARCHIVE_BYTE_LIMIT')
        if len({r['sha256'] for r,p in entries})!=len(entries):return _fail('DUPLICATE_ARCHIVE_CONTENT_REVIEW')
        drafts=[];rows=0
        for r,p in entries:
            if r.get('classification_outcome')!='PASS' or r.get('classification_status')!='CLASSIFIED' or r.get('detected_category')!=r['archive_category']:return _fail('REGISTRY_CLASSIFICATION_REVIEW')
            data=_verified_file(root,p,r);d=draft_document(FAMILY[r['archive_category']],data)
            if d.get('status')!='DRAFT_REVIEW_ONLY' or d.get('source_sha256')!=r['sha256']:return _fail('ARCHIVE_DRAFT_BLOCKED')
            drafts.append(d);rows+=len(d['rows'])
            if rows>MAX_ROWS:return _fail('ROW_LIMIT')
        snapshot=read_snapshot()
        if not isinstance(snapshot,dict) or snapshot.get('snapshot_complete') is not True or not isinstance(snapshot.get('snapshot_digest'),str) or not re.fullmatch('[a-f0-9]{64}',snapshot['snapshot_digest']) or not isinstance(snapshot.get('snapshot_version'),str) or not snapshot['snapshot_version'].isdigit():return _fail('UNBOUND_ACCOUNT_SNAPSHOT')
        plan=plan_native_accounts(drafts,header=snapshot['header'],existing_rows=snapshot['existing_rows'],snapshot_complete=True)
        if sha256(_read_bounded(registry_path,MAX_REGISTRY_BYTES)).hexdigest()!=reg_digest:return _fail('REGISTRY_CHANGED_DURING_READ')
        return plan | {'registry_digest':reg_digest,'snapshot_digest':snapshot['snapshot_digest'],'snapshot_version':snapshot['snapshot_version']}
    except (OSError,ValueError,TypeError,KeyError,AttributeError,ArithmeticError):return _fail('VERIFIED_ARCHIVE_OR_SNAPSHOT_INVALID')
    except Exception:return _fail('READ_SERVICE_UNAVAILABLE')


def plan_home_accounts(spreadsheet_id=''):
    """Use the existing project connection, with no arbitrary file selector."""
    from .archive import archive_root
    from msp_bonds_mcp.core.paths import runtime_dir
    from msp_bonds_google import workspace as gw
    configured=os.environ.get('MSP_BONDS_POLICY_SPREADSHEET_ID','').strip()
    requested=spreadsheet_id.strip() if isinstance(spreadsheet_id,str) else ''
    if configured and requested and configured!=requested:return _fail('SPREADSHEET_ID_MISMATCH')
    target=configured or requested
    if not ID_RE.fullmatch(target):return _fail('SPREADSHEET_ID_REQUIRED')
    plan=plan_registered_accounts(archive_root(),runtime_dir()/'vtb_archive_registry.json',read_snapshot=lambda:read_account_snapshot(service=gw._sheets(),drive_metadata=gw.drive_metadata,spreadsheet_id=target))
    return summarize_account_plan(plan)
