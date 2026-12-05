"""Read-only initial native-account proposals; never establish cross-namespace aliases.

Input must be private drafts freshly generated from verified original bytes. A
snapshot must be a complete formula-rendered read of the existing account tab.
This module is pure, not a Google write plan or evidence of owner authorization.
"""
from collections import Counter, defaultdict
from hashlib import sha256
import re
from .row_draft import SCHEMA, summarize_drafts
from .record_reconciliation import Record, payload_hash, stable_key, reconcile

TABLE = 'Счета'
HEADER = SCHEMA[TABLE]
BUSINESS = HEADER[2:-5]
BROKER = 'VTB_BROKER_AGREEMENT_SUBACCOUNT'
DEPOT = 'VTB_DEPOT_ACCOUNT'
VERSION = 'native-account-v1'
HEX = re.compile(r'[0-9a-f]{64}\Z')


def _text(v):
    return isinstance(v, str) and 0 < len(v) <= 512 and v == v.strip() and not any(ord(c) < 32 for c in v) and not v.startswith('=')


def _native(namespace, ids):
    if namespace not in (BROKER, DEPOT) or not isinstance(ids, (tuple,list)) or len(ids) != (2 if namespace == BROKER else 1) or not all(_text(v) for v in ids):
        raise ValueError('INVALID_NATIVE_ACCOUNT')
    ids = tuple(ids)
    business = dict.fromkeys(BUSINESS)
    business.update({'Брокер':'ВТБ', 'ID счёта':ids[0], 'ID субсчёта':ids[1] if namespace == BROKER else None, 'Тип счёта':'Счёт депо' if namespace == DEPOT else None})
    # Account identifier is the exact native namespace and tuple. The account
    # type/name/alias are not guessed. Preserve case, leading zeros and dates.
    identity = payload_hash({'namespace':namespace,'native_ids':ids})
    key = stable_key('account','VTB',namespace,identity,'native-account-v1')
    return key, business


def _existing(rows):
    if not isinstance(rows,(list,tuple)) or len(rows) > 250000:
        raise ValueError('INVALID_SNAPSHOT')
    out=[]
    for i, raw in enumerate(rows,2):
        if not isinstance(raw,(list,tuple)) or len(raw)>len(HEADER):raise ValueError('INVALID_SNAPSHOT_ROW')
        vals=[None if x=='' else x for x in raw]+[None]*(len(HEADER)-len(raw))
        if all(x is None for x in vals):continue
        if not all(x is None or _text(x) for x in vals):raise ValueError('NON_TEXT_OR_FORMULA_IN_SNAPSHOT')
        cells=dict(zip(HEADER,vals)); namespace=BROKER if cells['ID субсчёта'] is not None else DEPOT
        ids=(cells['ID счёта'],cells['ID субсчёта']) if namespace==BROKER else (cells['ID счёта'],)
        key,business=_native(namespace,ids)
        # Do not silently erase account-name/status enrichment. Existing extra
        # business fields are hashed as-is; differences become conflicts.
        for k in ('Брокер','ID счёта','ID субсчёта','Тип счёта'):
            if cells[k]!=business[k]:raise ValueError('EXISTING_NAMESPACE_MISMATCH')
        digest=payload_hash({k:cells[k] for k in BUSINESS})
        if key!=cells['Ключ записи'] or digest!=cells['Хеш данных']:raise ValueError('EXISTING_KEY_OR_HASH_MISMATCH')
        out.append(Record(TABLE,key,digest,f'existing:{i}'))
    return out


def plan_native_accounts(results, *, header, existing_rows, snapshot_complete=False):
    """Produce account-only ADD/MATCH candidates and retain all other reviews.

    snapshot_complete is a caller attestation, not a remote verification. The
    calling runtime must read the entire current tab and bind it to a fresh
    version. No existing row is changed. All proposals need local approval.
    """
    def fail(reason):return {'status':'NATIVE_ACCOUNT_PLAN_BLOCKED','reason':reason,'proposals':[],'write_authorized':False,'import_ready':False}
    if snapshot_complete is not True or not isinstance(header,(tuple,list)) or tuple(header)!=HEADER:return fail('COMPLETE_ACCOUNT_SNAPSHOT_REQUIRED')
    try:
        overview=summarize_drafts(results,SCHEMA)
        if overview.get('status')!='DRAFT_SUMMARY_REVIEW_ONLY' or overview['blocked_documents'] or overview['documents']!=len(results):return fail('INCOMPLETE_OR_INVALID_DRAFT_BATCH')
        existing=_existing(existing_rows)
        accounts={}; candidates=[]; review=Counter(); source_groups=defaultdict(list); native_scopes=set()
        for r in results:
            digest=r['source_sha256']
            if not isinstance(digest,str) or not HEX.fullmatch(digest):return fail('INVALID_SOURCE_DIGEST')
            rows=r['rows']; meta=[x for x in rows if x['table']==TABLE]
            if len(meta)!=1:return fail('ONE_NATIVE_ACCOUNT_METADATA_REQUIRED')
            m=meta[0]; ns=m['account_namespace']; ids=tuple(m['native_account']); key,business=_native(ns,ids)
            if m['evidence'].get('source_namespace')!=ns or tuple(m['evidence'].get('native_ids',()))!=ids:return fail('ACCOUNT_METADATA_MISMATCH')
            cells=m['cells']
            if any(cells[k]!=business[k] for k in BUSINESS):return fail('ACCOUNT_PROJECTION_MISMATCH')
            if cells['Источник в отчёте']!='metadata:report_metadata:native_account':return fail('ACCOUNT_SOURCE_LOCATOR_MISMATCH')
            if m['observation_id']!=payload_hash({'document':digest,'table':TABLE,'locator':cells['Источник в отчёте']}):return fail('ACCOUNT_SOURCE_ID_MISMATCH')
            native_scopes.add(ns)
            for x in rows:
                if x['account_namespace']!=ns or tuple(x['native_account'])!=ids:return fail('DOCUMENT_ACCOUNT_MISMATCH')
                if x['table']!=TABLE:review[x['table']]+=1
            rec=Record(TABLE,key,payload_hash(business),m['observation_id']);candidates.append(rec)
            accounts[m['observation_id']]=(business,cells,rec)
            source_groups[key].append((digest,cells['Источник в отчёте'],cells['Версия парсера']))
        # Sort by source digest and reference to obtain a stable representative.
        candidates.sort(key=lambda c:(c.key,accounts[c.source_ref][1]['SHA-256 отчёта'],c.source_ref))
        plan=reconcile(existing,candidates)
        if plan.blocked or any(d.action not in ('ADD','MATCH') for d in plan.decisions):return fail('ACCOUNT_KEY_CONFLICT_OR_INVALID_SNAPSHOT')
        proposals=[]
        for d in plan.decisions:
            if d.action!='ADD':continue
            business,source,rec=accounts[d.source_ref];cells=dict.fromkeys(HEADER);cells.update(business)
            cells.update({'Ключ записи':rec.key,'Хеш данных':rec.data_hash,'SHA-256 отчёта':source['SHA-256 отчёта'],'Источник в отчёте':source['Источник в отчёте'],'Версия парсера':VERSION,'Статус проверки':'NATIVE_ID_VERIFIED_APPROVAL_REQUIRED'})
            proposals.append({'cells':cells,'source_observations':tuple(sorted(source_groups[rec.key]))})
        return {'status':'NATIVE_ACCOUNT_PROPOSAL_ONLY','proposals':proposals,'account_decisions':plan.counts,'native_accounts':len(source_groups),'namespace_count':len(native_scopes),'other_observations_review':dict(review),'source_documents':len(results),'informational_observations':overview['informational_observations'],'alias_approved':False,'write_authorized':False,'import_ready':False,'local_approval_required':True}
    except (ValueError,TypeError,KeyError,AttributeError,ArithmeticError):return fail('INVALID_ACCOUNT_PLAN_INPUT')


def summarize_account_plan(plan):
    """Safe aggregate output; do not expose source IDs or private financial rows."""
    return {k:v for k,v in plan.items() if k!='proposals'} | {'proposed_account_rows':len(plan.get('proposals',()))}
