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
from .security_balance_preflight import prepare_security_balance_preflight, summarize_security_balance_preflight
from .structured_target_snapshot import capacity_preview, read_structured_append_context
from .security_balance_journal import build_security_audit_batch
from .cash_balance_batch import JOURNAL, CONTROL
from .cash_balance_commit import read_audit_snapshot
from .native_account_runtime import _version


def _blocked(reason):
    return {'status':'SECURITY_BALANCE_RUNTIME_BLOCKED','reason':reason,'write_authorized':False,'import_ready':False}


def _read_registered_security_evidence(root, registry_path, *, read_snapshot):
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
        return result|{'scope_review':summarize_security_scope(scope),'registry_digest':digest,'account_snapshot_digest':a['snapshot_digest'],'snapshot_version':a['snapshot_version'],'private_account_binding':(a['snapshot_version'],a['snapshot_modified'],a['sheet_id'])}
    except (OSError,ValueError,TypeError,KeyError,AttributeError,ArithmeticError):return _blocked('ARCHIVE_OR_SNAPSHOT_INVALID')
    except Exception:return _blocked('READ_SERVICE_UNAVAILABLE')



def audit_registered_security_balances(root, registry_path, *, read_snapshot):
    result = _read_registered_security_evidence(root, registry_path, read_snapshot=read_snapshot)
    summary = summarize_security_balance_audit(result)
    summary.pop('private_account_binding', None)
    return summary


def prepare_registered_security_balances(root, registry_path, *, read_snapshot,
                                         read_target_context, references, import_day):
    """Local preview across verified originals, account and destination grids.

    References must be internally normalized verified evidence. No caller
    exposed reference parameters, network downloads or writes are added.
    The public result is aggregate only. Missing evidence is a review, not
    a zero balance or an instruction to exclude an instrument.
    """
    try:
        audit = _read_registered_security_evidence(root, registry_path,
                                                   read_snapshot=read_snapshot)
        if audit.get('status') != 'SECURITY_BALANCE_EVIDENCE_ONLY':
            return _blocked(audit.get('reason', 'NATIVE_EVIDENCE_REQUIRED'))
        snapshots, cells = read_target_context()
        capacity_preview(snapshots)
        version, modified, account_id = audit['private_account_binding']
        if (any((s['snapshot_version'], s['snapshot_modified']) != (version, modified)
                or s['sheet_id'] == account_id for s in snapshots.values())):
            return _blocked('CROSS_TAB_SNAPSHOT_CHANGED')
        result = prepare_security_balance_preflight(audit, references, snapshots,
                    workbook_grid_cells=cells, import_day=import_day)
        if sha256(_read_bounded(Path(registry_path), MAX_REGISTRY_BYTES)).hexdigest() != audit['registry_digest']:
            return _blocked('REGISTRY_CHANGED_DURING_READ')
        if result.get('status') != 'SECURITY_BALANCE_PREFLIGHT_ONLY':
            return _blocked(result.get('reason', 'PREFLIGHT_FAILED'))
        return summarize_security_balance_preflight(result) | {
            'registry_digest': audit['registry_digest'],
            'account_snapshot_digest': audit['account_snapshot_digest'],
            'source_documents': audit['source_documents'],
            'source_observations': audit['observations'],
            'write_authorized': False, 'import_ready': False}
    except (OSError, ValueError, TypeError, KeyError, AttributeError, ArithmeticError):
        return _blocked('ARCHIVE_OR_SNAPSHOT_INVALID')
    except Exception:
        return _blocked('READ_SERVICE_UNAVAILABLE')


def audit_home_security_balances():
    from .archive import archive_root
    from msp_bonds_mcp.core.paths import runtime_dir
    from msp_bonds_google import workspace as gw
    target=os.environ.get('MSP_BONDS_POLICY_SPREADSHEET_ID','').strip()
    if not ID_RE.fullmatch(target):return _blocked('CONFIGURED_PORTFOLIO_REQUIRED')
    return audit_registered_security_balances(archive_root(),runtime_dir()/'vtb_archive_registry.json',read_snapshot=lambda:read_account_snapshot(service=gw._sheets(),drive_metadata=gw.drive_metadata,spreadsheet_id=target))



def read_security_audit_context(*,service,drive_metadata,spreadsheet_id):
    """Read account, six target grids, two audit grids under one Drive version."""
    args=dict(service=service,drive_metadata=drive_metadata,spreadsheet_id=spreadsheet_id)
    before=_version(drive_metadata(spreadsheet_id),spreadsheet_id)
    account=read_account_snapshot(**args)
    targets,cells=read_structured_append_context(**args)
    companions={t:read_audit_snapshot(**args,tab=t) for t in (JOURNAL,CONTROL)}
    all_grids=[account,*targets.values(),*companions.values()]
    if (any((s['snapshot_version'],s['snapshot_modified'])!=before for s in all_grids)
            or len({s['sheet_id'] for s in all_grids})!=len(all_grids)
            or _version(drive_metadata(spreadsheet_id),spreadsheet_id)!=before):
        raise ValueError('SECURITY_AUDIT_CONTEXT_CHANGED')
    return account,targets,companions,cells


def prepare_registered_security_audit_batch(root,registry_path,*,read_context,references,
                                             batch_id,approval_id,started,finished):
    """Read-only internal runtime; binds companion plan to original archive.

    No untrusted references, IDs, or spreadsheet requests are exposed in a
    remote tool. The caller must supply verified local evidence.
    """
    try:
        contexts=[]
        def account_reader():
            context=read_context()
            contexts.append(context)
            return context[0]
        audit=_read_registered_security_evidence(root,registry_path,read_snapshot=account_reader)
        if audit.get('status')!='SECURITY_BALANCE_EVIDENCE_ONLY' or len(contexts)!=1:
            return _blocked(audit.get('reason','NATIVE_EVIDENCE_REQUIRED'))
        account,targets,companions,cells=contexts[0]
        version,modified,account_id=audit['private_account_binding']
        if any((s['snapshot_version'],s['snapshot_modified'])!=(version,modified)
               or s['sheet_id']==account_id for s in (targets|companions).values()):
            return _blocked('CROSS_TAB_SNAPSHOT_CHANGED')
        batch=build_security_audit_batch(audit,references,targets,companions,
            workbook_grid_cells=cells,batch_id=batch_id,approval_id=approval_id,
            started=started,finished=finished)
        if sha256(_read_bounded(Path(registry_path),MAX_REGISTRY_BYTES)).hexdigest()!=audit['registry_digest']:
            return _blocked('REGISTRY_CHANGED_DURING_READ')
        return batch|{'registry_digest':audit['registry_digest'],
            'account_snapshot_digest':audit['account_snapshot_digest'],
            'account_sheet_id':account_id,'source_documents':audit['source_documents'],
            'source_observations':audit['observations']}
    except (OSError,ValueError,TypeError,KeyError,AttributeError,ArithmeticError):
        return _blocked('SECURITY_AUDIT_BATCH_PREPARATION_FAILED')
    except Exception:
        return _blocked('READ_SERVICE_UNAVAILABLE')


def summarize_registered_security_audit_batch(result):
    """Return no request contents, source IDs, keys or raw snapshot fingerprints."""
    keep=('status','reason','rows_to_add','review_rows','journal_rows',
          'remaining_candidate_rows','remaining_review_rows','already_recorded_reviews',
          'source_documents','source_observations','write_authorized','import_ready')
    return {k:result[k] for k in keep if k in result}


def review_registered_reference_sources(root,registry_path,*,read_snapshot,
                                        publications,listing_raw,listing_sha256):
    """One local read-only review of verified native evidence and two sources.

    Publications are produced by the internal verified CBR parser/cache.
    The listing digest is the trusted acquisition digest, not a value derived
    by an external MCP caller. No class validity or write readiness is inferred.
    """
    from .cbr_reference_match import compare_publications,summarize_comparison
    from .moex_listing_reference import compare_listing,summarize_listing,LIMIT
    try:
        if (not isinstance(listing_raw,bytes) or not 0<len(listing_raw)<=LIMIT
                or not isinstance(listing_sha256,str)
                or sha256(listing_raw).hexdigest()!=listing_sha256):
            return _blocked('LISTING_ARTIFACT_UNVERIFIED')
        audit=_read_registered_security_evidence(root,registry_path,read_snapshot=read_snapshot)
        if audit.get('status')!='SECURITY_BALANCE_EVIDENCE_ONLY':
            return _blocked(audit.get('reason','NATIVE_EVIDENCE_REQUIRED'))
        cbr=compare_publications(audit,publications)
        if cbr.get('status')!='CBR_IDENTITY_COMPARISON_ONLY':
            return _blocked(cbr.get('reason','CBR_COMPARISON_FAILED'))
        listing=compare_listing(audit,cbr,listing_raw)
        if (listing.get('status')!='MOEX_LISTING_COMPARISON_ONLY'
                or listing.get('unique_isins')!=audit['unique_isins']
                or listing.get('historical_class_review_groups')!=audit['candidate_groups']
                or listing.get('combined_identity_candidates',-1)+listing.get('remaining_without_identity_candidate',-1)!=audit['unique_isins']):
            return _blocked('COMBINED_REFERENCE_COVERAGE_MISMATCH')
        if sha256(_read_bounded(Path(registry_path),MAX_REGISTRY_BYTES)).hexdigest()!=audit['registry_digest']:
            return _blocked('REGISTRY_CHANGED_DURING_READ')
        a=read_snapshot()
        if (a.get('snapshot_complete') is not True
                or a.get('snapshot_digest')!=audit['account_snapshot_digest']
                or (a.get('snapshot_version'),a.get('snapshot_modified'),a.get('sheet_id'))!=audit['private_account_binding']):
            return _blocked('ACCOUNT_SNAPSHOT_CHANGED_DURING_REVIEW')
        if sha256(_read_bounded(Path(registry_path),MAX_REGISTRY_BYTES)).hexdigest()!=audit['registry_digest']:
            return _blocked('REGISTRY_CHANGED_DURING_READ')
        return {'status':'COMBINED_REFERENCE_REVIEW_ONLY',
                'source_documents':audit['source_documents'],'source_observations':audit['observations'],
                'candidate_groups':audit['candidate_groups'],'unique_isins':audit['unique_isins'],
                'cbr':summarize_comparison(cbr),'listing':summarize_listing(listing),
                'historical_class_verified':False,'write_authorized':False,'import_ready':False}
    except (OSError,ValueError,TypeError,KeyError,AttributeError,ArithmeticError):
        return _blocked('COMBINED_REFERENCE_REVIEW_FAILED')
    except Exception:
        return _blocked('READ_SERVICE_UNAVAILABLE')
