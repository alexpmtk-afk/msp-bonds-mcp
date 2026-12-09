"""Bounded read-only runtime for the cash-balance proposal and native source audit.

The configured workbook and archive are the only allowed targets. Both full
sheet snapshots use FORMULA mode and one unchanged Drive version. This is
not a write executor; it creates no approvals and returns only aggregate data.
"""
from hashlib import sha256
from pathlib import Path
import os
from .cash_balance_plan import HEADER, TABLE, plan_cash_balances, summarize_cash_plan, _numeric_text
from .native_account_runtime import ID_RE, MAX_ARCHIVE_BYTES, MAX_SHEET_ROWS, PAGE_ROWS, _version, read_account_snapshot
from .record_reconciliation import payload_hash
from .row_draft import draft_document, MAX_ROWS
from .structured_archive_runtime import FAMILY, MAX_REGISTRY_BYTES, _read_bounded, _registry, _verified_file


def _blocked(reason):
    return {'status':'CASH_BALANCE_RUNTIME_BLOCKED','reason':reason,'proposals':[], 'write_authorized':False,'import_ready':False}


def read_cash_snapshot(*, service, drive_metadata, spreadsheet_id):
    if not isinstance(spreadsheet_id,str) or not ID_RE.fullmatch(spreadsheet_id):
        raise ValueError('INVALID_SPREADSHEET_ID')
    before=_version(drive_metadata(spreadsheet_id),spreadsheet_id)
    api=service.spreadsheets()
    def shape():
        out=api.get(spreadsheetId=spreadsheet_id,fields='spreadsheetId,sheets(properties(sheetId,title,sheetType,gridProperties(rowCount,columnCount)))').execute()
        if out.get('spreadsheetId')!=spreadsheet_id:raise ValueError('WRONG_SPREADSHEET')
        matches=[s['properties'] for s in out.get('sheets',[]) if s.get('properties',{}).get('title')==TABLE]
        if len(matches)!=1:raise ValueError('CASH_TAB_NOT_UNIQUE')
        tab=matches[0];grid=tab.get('gridProperties',{});n=grid.get('rowCount');c=grid.get('columnCount');sid=tab.get('sheetId')
        if tab.get('sheetType')!='GRID' or type(sid) is not int or sid<0 or type(n) is not int or not 1<=n<=MAX_SHEET_ROWS or c!=len(HEADER):raise ValueError('CASH_GRID_UNSUPPORTED')
        return sid,n,c
    grid=shape();n=grid[1];rows=[]
    for first in range(1,n+1,PAGE_ROWS):
        last=min(n,first+PAGE_ROWS-1);rng=f"'{TABLE}'!A{first}:N{last}"
        out=api.values().get(spreadsheetId=spreadsheet_id,range=rng,majorDimension='ROWS',valueRenderOption='FORMULA').execute()
        if out.get('range','').replace("'",'')!=rng.replace("'",'') or out.get('majorDimension','ROWS')!='ROWS':raise ValueError('CASH_RANGE_MISMATCH')
        vals=out.get('values',[])
        if not isinstance(vals,list) or len(vals)>last-first+1 or any(not isinstance(r,list) or len(r)>len(HEADER) for r in vals):raise ValueError('CASH_RANGE_INVALID')
        if any(v is not None and (not isinstance(v,str) or v.startswith('=')) and not (i==HEADER.index('Сумма') and type(v) in (int,float)) for r in vals for i,v in enumerate(r)):raise ValueError('CASH_SNAPSHOT_NON_CANONICAL_OR_FORMULA')
        rows.extend(vals+[[] for _ in range(last-first+1-len(vals))])
    if shape()!=grid or _version(drive_metadata(spreadsheet_id),spreadsheet_id)!=before:raise ValueError('CASH_SNAPSHOT_CHANGED')
    if tuple(rows[0])!=HEADER:raise ValueError('CASH_HEADER_MISMATCH')
    canonical=[[None if v=='' else {'numeric_decimal':_numeric_text(v)} if type(v) in (int,float) else v for v in r]+[None]*(len(HEADER)-len(r)) for r in rows]
    return {'header':rows[0],'existing_rows':rows[1:],'snapshot_complete':True,'snapshot_version':before[0],'snapshot_modified':before[1],'snapshot_digest':payload_hash({'grid':grid,'rows':canonical}),'grid_rows':n,'sheet_id':grid[0]}


def read_cash_and_account_snapshots(*,service,drive_metadata,spreadsheet_id):
    before=_version(drive_metadata(spreadsheet_id),spreadsheet_id)
    args={'service':service,'drive_metadata':drive_metadata,'spreadsheet_id':spreadsheet_id}
    a=read_account_snapshot(**args);c=read_cash_snapshot(**args)
    if (a['snapshot_version'],a['snapshot_modified'])!=before or (c['snapshot_version'],c['snapshot_modified'])!=before or _version(drive_metadata(spreadsheet_id),spreadsheet_id)!=before or a['sheet_id']==c['sheet_id']:
        raise ValueError('CROSS_TAB_SNAPSHOT_CHANGED')
    return a,c


def plan_registered_cash_balances(root,registry_path,*,read_snapshots):
    try:
        if root is None:return _blocked('ARCHIVE_NOT_CONFIGURED')
        root=Path(root).resolve(strict=True)
        if not root.is_dir():return _blocked('ARCHIVE_ROOT_INVALID')
        path=Path(registry_path);raw=_read_bounded(path,MAX_REGISTRY_BYTES);digest=sha256(raw).hexdigest();entries=_registry(raw)
        if sum(r['size_bytes'] for r,p in entries)>MAX_ARCHIVE_BYTES or len({r['sha256'] for r,p in entries})!=len(entries):return _blocked('ARCHIVE_LIMIT_OR_DUPLICATE')
        drafts=[];rows=0
        for r,p in entries:
            if r.get('classification_outcome')!='PASS' or r.get('classification_status')!='CLASSIFIED' or r.get('detected_category')!=r['archive_category']:return _blocked('REGISTRY_CLASSIFICATION_REVIEW')
            doc=draft_document(FAMILY[r['archive_category']],_verified_file(root,p,r))
            if doc.get('status')!='DRAFT_REVIEW_ONLY' or doc.get('source_sha256')!=r['sha256']:return _blocked('ARCHIVE_DRAFT_BLOCKED')
            drafts.append(doc);rows+=len(doc['rows'])
            if rows>MAX_ROWS:return _blocked('ROW_LIMIT')
        a,c=read_snapshots()
        if not isinstance(a,dict) or not isinstance(c,dict) or a.get('snapshot_complete') is not True or c.get('snapshot_complete') is not True or a.get('snapshot_version')!=c.get('snapshot_version') or a.get('snapshot_modified')!=c.get('snapshot_modified') or a.get('sheet_id')==c.get('sheet_id'):return _blocked('SNAPSHOTS_NOT_BOUND')
        for s in (a,c):
            if not isinstance(s.get('snapshot_digest'),str) or len(s['snapshot_digest'])!=64 or any(ch not in '0123456789abcdef' for ch in s['snapshot_digest']) or not isinstance(s.get('snapshot_version'),str) or not s['snapshot_version'].isdigit():return _blocked('SNAPSHOT_FINGERPRINT_INVALID')
        result=plan_cash_balances(drafts,account_header=a['header'],account_rows=a['existing_rows'],cash_header=c['header'],cash_rows=c['existing_rows'],snapshots_complete=True)
        if sha256(_read_bounded(path,MAX_REGISTRY_BYTES)).hexdigest()!=digest:return _blocked('REGISTRY_CHANGED_DURING_READ')
        if result.get('status')!='CASH_BALANCE_PROPOSAL_ONLY':return result
        return result|{'registry_digest':digest,'account_snapshot_digest':a['snapshot_digest'],'cash_snapshot_digest':c['snapshot_digest'],'snapshot_version':a['snapshot_version'],'cash_grid_rows':c['grid_rows'],'snapshot_binding':payload_hash({'account':a['snapshot_digest'],'cash':c['snapshot_digest'],'version':a['snapshot_version']})}
    except (OSError,ValueError,TypeError,KeyError,AttributeError,ArithmeticError):return _blocked('ARCHIVE_OR_SNAPSHOT_INVALID')
    except Exception:return _blocked('READ_SERVICE_UNAVAILABLE')


def preview_home_cash_balances():
    from .archive import archive_root
    from msp_bonds_mcp.core.paths import runtime_dir
    from msp_bonds_google import workspace as gw
    target=os.environ.get('MSP_BONDS_POLICY_SPREADSHEET_ID','').strip()
    if not ID_RE.fullmatch(target):return summarize_cash_plan(_blocked('CONFIGURED_PORTFOLIO_REQUIRED'))
    result=plan_registered_cash_balances(archive_root(),runtime_dir()/'vtb_archive_registry.json',read_snapshots=lambda:read_cash_and_account_snapshots(service=gw._sheets(),drive_metadata=gw.drive_metadata,spreadsheet_id=target))
    return summarize_cash_plan(result)
