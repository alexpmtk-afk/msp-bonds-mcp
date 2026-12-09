"""Bounded read-only native security snapshot audit on the configured HOME.

Return aggregates only. Never propose/execute Google writes, approve financial
keys, expand a grid, or infer a corporate classification.
"""
from hashlib import sha256
from pathlib import Path
import os,re
from .native_account_runtime import ID_RE, MAX_ARCHIVE_BYTES, read_account_snapshot
from .row_draft import draft_document, MAX_ROWS
from .security_balance_audit import audit_security_balances, summarize_security_balance_audit
from .structured_archive_runtime import FAMILY, MAX_REGISTRY_BYTES, _read_bounded, _registry, _verified_file
from .security_scope_review import review_security_scope, summarize_security_scope


def _blocked(reason):
    return {'status':'SECURITY_BALANCE_RUNTIME_BLOCKED','reason':reason,'write_authorized':False,'import_ready':False}


def audit_registered_security_balances(root, registry_path, *, read_snapshot):
    try:
        if root is None:return _blocked('ARCHIVE_NOT_CONFIGURED')
        root=Path(root).resolve(strict=True)
        if not root.is_dir():return _blocked('ARCHIVE_ROOT_INVALID')
        path=Path(registry_path);raw=_read_bounded(path,MAX_REGISTRY_BYTES);digest=sha256(raw).hexdigest();entries=_registry(raw)
        if sum(r['size_bytes'] for r,p in entries)>MAX_ARCHIVE_BYTES or len({r['sha256'] for r,p in entries})!=len(entries):return _blocked('ARCHIVE_LIMIT_OR_DUPLICATE')
        drafts=[];rows=0
        for record,relative in entries:
            if record.get('classification_outcome')!='PASS' or record.get('classification_status')!='CLASSIFIED' or record.get('detected_category')!=record['archive_category']:return _blocked('REGISTRY_CLASSIFICATION_REVIEW')
            doc=draft_document(FAMILY[record['archive_category']],_verified_file(root,relative,record))
            if doc.get('status')!='DRAFT_REVIEW_ONLY' or doc.get('source_sha256')!=record['sha256']:return _blocked('ARCHIVE_DRAFT_BLOCKED')
            drafts.append(doc);rows+=len(doc['rows'])
            if rows>MAX_ROWS:return _blocked('ROW_LIMIT')
        a=read_snapshot()
        if not isinstance(a,dict) or a.get('snapshot_complete') is not True or not isinstance(a.get('snapshot_digest'),str) or not re.fullmatch(r'[0-9a-f]{64}',a['snapshot_digest']) or not isinstance(a.get('snapshot_version'),str) or not a['snapshot_version'].isdigit() or not isinstance(a.get('snapshot_modified'),str) or not a['snapshot_modified'] or type(a.get('sheet_id')) is not int or a['sheet_id']<0:return _blocked('UNBOUND_ACCOUNT_SNAPSHOT')
        result=audit_security_balances(drafts,account_header=a['header'],account_rows=a['existing_rows'],snapshots_complete=True)
        if sha256(_read_bounded(path,MAX_REGISTRY_BYTES)).hexdigest()!=digest:return _blocked('REGISTRY_CHANGED_DURING_READ')
        if result.get('status')!='SECURITY_BALANCE_EVIDENCE_ONLY':return summarize_security_balance_audit(result)
        scope=review_security_scope(result)
        if scope.get('status')!='SECURITY_SCOPE_REVIEW_ONLY':return _blocked('SECURITY_SCOPE_AUDIT_FAILED')
        return summarize_security_balance_audit(result)|{'scope_review':summarize_security_scope(scope),'registry_digest':digest,'account_snapshot_digest':a['snapshot_digest'],'snapshot_version':a['snapshot_version']}
    except (OSError,ValueError,TypeError,KeyError,AttributeError,ArithmeticError):return _blocked('ARCHIVE_OR_SNAPSHOT_INVALID')
    except Exception:return _blocked('READ_SERVICE_UNAVAILABLE')


def audit_home_security_balances():
    from .archive import archive_root
    from msp_bonds_mcp.core.paths import runtime_dir
    from msp_bonds_google import workspace as gw
    target=os.environ.get('MSP_BONDS_POLICY_SPREADSHEET_ID','').strip()
    if not ID_RE.fullmatch(target):return _blocked('CONFIGURED_PORTFOLIO_REQUIRED')
    return audit_registered_security_balances(archive_root(),runtime_dir()/'vtb_archive_registry.json',read_snapshot=lambda:read_account_snapshot(service=gw._sheets(),drive_metadata=gw.drive_metadata,spreadsheet_id=target))
