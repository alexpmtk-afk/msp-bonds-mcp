"""Private security snapshot evidence, not business key approval or write plans."""
from collections import Counter, defaultdict
from decimal import Decimal, localcontext
import re
from .cash_balance_plan import _day, _decimal, _numeric_safe
from .native_account_plan import BROKER, DEPOT, HEADER as ACCOUNT_HEADER, _native, _text, plan_native_accounts
from .record_reconciliation import payload_hash
from .row_draft import SCHEMA, _position, summarize_drafts

TABLE = 'Остатки бумаг'
HEADER = SCHEMA[TABLE]
VERSION = 'native-security-snapshot-evidence-v1'
KINDS = {'Исходящий': 'outgoing', 'Плановый исходящий': 'planned'}
DEPOT_KIND = 'На конец операционного дня'
# Fixed reporting labels only: never echo arbitrary source text in summaries.
SOURCE_TYPES = frozenset(('ОБЛИГАЦИЯ','ЕВРООБЛИГАЦИЯ','АКЦИЯ','Облигации','Депозитарная расписка','Акции привилегированные','Акции обыкновенные'))

def _type_bucket(value):
    return value if value in SOURCE_TYPES else 'OTHER_SOURCE_TYPE'


def _isin(value):
    if not isinstance(value, str) or not re.fullmatch(r'[A-Z]{2}[A-Z0-9]{9}[0-9]', value):
        raise ValueError('ISIN_FORMAT')
    digits = ''.join(str(ord(c)-55) if c.isalpha() else c for c in value)
    if sum(sum(map(int, str(int(c)*(1+i%2)))) for i,c in enumerate(reversed(digits)))%10:
        raise ValueError('ISIN_CHECKSUM')
    return value


def _evidence(row, account, ns, day, digest):
    c,e = row['cells'],row['evidence']
    isin = _isin(e['isin']);kind=c['Вид остатка'];typ=e['instrument_type']
    if not _text(typ) or c['ISIN']!=isin or c['Дата и время среза']!=day or c['Дата актуальности']!=day:
        raise ValueError('SOURCE_PROJECTION')
    if ns==BROKER:
        field=KINDS[kind]
        if c['Раздел учёта'] is not None or not _text(e['venue']) or not _text(e['source_instrument']) or not re.search(r',\s*'+isin+r'$',e['source_instrument']):
            raise ValueError('BROKER_SCOPE')
        with localcontext() as ctx:
            ctx.prec=256
            for name in ('incoming','change','outgoing','planned'):_decimal(e[name])
            if e['incoming']+e['change']!=e['outgoing']:raise ValueError('BALANCE_ARITHMETIC')
        scope=('broker_venue',e['venue']);quantity=e[field]
        locator='securities:'+_position(e)+':'+field
        attributes={k:e[k] for k in ('source_instrument','instrument_type')}
    elif ns==DEPOT:
        if kind!=DEPOT_KIND or c['Раздел учёта']!=e['section'] or not all(_text(e[k]) for k in ('section','storage','name','broker_code','issuer')):raise ValueError('DEPOT_SCOPE')
        scope=('depot_section_storage',e['section'],e['storage']);quantity=e['quantity']
        if not isinstance(quantity,Decimal) or not quantity.is_finite() or quantity<0:raise ValueError('DEPOT_QUANTITY')
        locator='depot:'+_position(e)+':depot_balance'
        attributes={k:e[k] for k in ('broker_code','name','issuer','registration','instrument_type','nominal','currency')}
    else:raise ValueError('NAMESPACE')
    registration=e.get('registration') if ns==DEPOT else None
    if registration is not None and not isinstance(registration,str):raise ValueError('NATIVE_REGISTRATION_TYPE')
    registration=registration.strip() or None if registration is not None else None
    if registration is not None and (len(registration)>512 or any(ord(c)<32 for c in registration)):raise ValueError('NATIVE_REGISTRATION_INVALID')
    value=_decimal(quantity)
    if not isinstance(c['Количество'],Decimal) or c['Количество']!=quantity or c['Источник в отчёте']!=locator or row['observation_id']!=payload_hash({'document':digest,'table':TABLE,'locator':locator}):raise ValueError('SOURCE_LOCATOR_OR_QUANTITY')
    identity={'account':account,'namespace':ns,'isin':isin,'date':day,'scope':scope,'kind':kind,'version':VERSION}
    return {'candidate_group_id':payload_hash(identity),'identity':identity,'quantity':value,'payload_digest':payload_hash({'quantity':value,'attributes':attributes}),'instrument_type':typ,'reported_registration':registration,'source_sha256':digest,'locator':locator,'observation_id':row['observation_id'],'source_review':'SOURCE_SECTION_REVIEW' in row['review_reasons'] or bool(e.get('balance_identity_status'))}


def audit_security_balances(results, *, account_header, account_rows, snapshots_complete=False):
    """All candidates remain review-only. Complete account snapshot required.

    No target tab is read. No business key, class approval or alias is inferred.
    Repeated observations retain provenance, including same-file multiplicity.
    """
    def fail(reason):return {'status':'SECURITY_BALANCE_AUDIT_BLOCKED','reason':reason,'import_ready':False,'write_authorized':False}
    try:
        if snapshots_complete is not True or tuple(account_header)!=ACCOUNT_HEADER:return fail('COMPLETE_ACCOUNT_SNAPSHOT_REQUIRED')
        overview=summarize_drafts(results,SCHEMA)
        if overview['status']!='DRAFT_SUMMARY_REVIEW_ONLY' or overview['blocked_documents']:return fail('INCOMPLETE_DRAFT_BATCH')
        p=plan_native_accounts(results,header=account_header,existing_rows=account_rows,snapshot_complete=True)
        if p['status']!='NATIVE_ACCOUNT_PROPOSAL_ONLY' or p['account_decisions']!={'MATCH':len(results)}:return fail('NATIVE_ACCOUNT_MATCH_REQUIRED')
        groups=defaultdict(list);by_family=Counter();by_kind=Counter();by_type=Counter();coverage=Counter()
        for doc in results:
            digest=doc['source_sha256']
            if not re.fullmatch(r'[0-9a-f]{64}',digest):return fail('SOURCE_DIGEST_INVALID')
            meta=next(r for r in doc['rows'] if r['table']=='Счета');ns=meta['account_namespace'];account,_=_native(ns,tuple(meta['native_account']))
            rows=[r for r in doc['rows'] if r['table']==TABLE]
            if not rows:coverage['DOCUMENT_WITHOUT_SECURITY_SNAPSHOT']+=1;continue
            day=_day(meta['evidence']['period'][1]);coverage['DOCUMENT_WITH_SECURITY_OBSERVATIONS']+=1
            for row in rows:
                x=_evidence(row,account,ns,day,digest);groups[x['candidate_group_id']].append(x)
                by_family[ns]+=1;by_kind[x['identity']['kind']]+=1;by_type[_type_bucket(x['instrument_type'])]+=1
        counts=Counter();review=Counter();audits=[];all_isins=set();eligible_isins=set();candidate_types=Counter()
        for key,items in sorted(groups.items()):
            items.sort(key=lambda x:(x['source_sha256'],x['locator']));isin=items[0]['identity']['isin'];all_isins.add(isin)
            same_document=len({x['source_sha256'] for x in items})!=len(items)
            conflict=len({x['payload_digest'] for x in items})!=1
            if same_document:counts['same_document_multiplicity_groups']+=1
            if conflict:counts['payload_variant_groups']+=1
            if same_document:reason='SAME_DOCUMENT_MULTIPLICITY'
            elif conflict:reason='SNAPSHOT_VALUE_OR_ATTRIBUTES_CONFLICT'
            elif any(x['source_review'] for x in items):reason='SOURCE_SECTION_REVIEW'
            elif any(not _numeric_safe(x['quantity']) for x in items):reason='NUMERIC_PRECISION_REVIEW'
            elif any(x['instrument_type'] not in SOURCE_TYPES for x in items):reason='UNRECOGNIZED_SOURCE_TYPE'
            else:
                reason='SOURCE_NATIVE_GROUP_ONLY';eligible_isins.add(isin);candidate_types[_type_bucket(items[0]['instrument_type'])]+=1
                if len(items)>1:counts['exact_cross_document_groups']+=1
            review[reason]+=len(items);counts[reason+'_groups']+=1
            audits.append({'candidate_group_id':key,'status':reason,'observations':items})
        return {'status':'SECURITY_BALANCE_EVIDENCE_ONLY','source_documents':len(results),'observations':sum(by_family.values()),'candidate_groups':len(groups),'unique_isins':len(all_isins),'structural_candidate_isins':len(eligible_isins),'observations_by_namespace':dict(by_family),'observations_by_kind':dict(by_kind),'observations_by_source_type':dict(by_type),'structural_groups_by_source_type':dict(candidate_types),'coverage':dict(coverage),'group_counts':dict(counts),'observation_dispositions':dict(review),'audit':audits,'corporate_scope_verified':False,'account_alias_approved':False,'business_keys_approved':0,'write_authorized':False,'import_ready':False}
    except (ValueError,TypeError,KeyError,AttributeError,ArithmeticError,StopIteration):return fail('INVALID_SECURITY_BALANCE_EVIDENCE_OR_ACCOUNT_SNAPSHOT')


def summarize_security_balance_audit(result):
    return {k:v for k,v in result.items() if k!='audit'}
