"""Audit candidate identities across private drafts; no financial key approval.

Counts describe observed groups in this corpus, not broker-wide uniqueness or
complete period coverage. No row, amount, account ID, or key is returned.
"""
from collections import Counter, defaultdict
from .row_draft import SCHEMA, summarize_drafts
from .record_reconciliation import payload_hash
from .historical_review import _fingerprint, _comment_variant_fingerprint
from .native_account_plan import _native


def audit_identities(results):
    def fail(reason):return {'status':'IDENTITY_AUDIT_BLOCKED','reason':reason,'import_ready':False,'write_authorized':False}
    try:
        overview=summarize_drafts(results,SCHEMA)
        if overview.get('status')!='DRAFT_SUMMARY_REVIEW_ONLY' or overview['blocked_documents']:return fail('INCOMPLETE_DRAFTS')
        groups=defaultdict(lambda:defaultdict(list));missing=Counter();review=Counter();counts=Counter()
        for doc in results:
            digest=doc['source_sha256']
            meta=[x for x in doc['rows'] if x['table']=='Счета']
            if len(meta)!=1:return fail('NATIVE_ACCOUNT_METADATA_REQUIRED')
            native=(meta[0]['account_namespace'],tuple(meta[0]['native_account']))
            _native(*native)
            for row in doc['rows']:
                tab=row['table'];c=row['cells'];e=row['evidence'];ns=(row['account_namespace'],tuple(row['native_account']))
                if ns!=native:return fail('DOCUMENT_ACCOUNT_MISMATCH')
                if tab=='Счета':continue
                counts[tab]+=1
                if 'SOURCE_SECTION_REVIEW' in row['review_reasons']:review[tab]+=1
                # The keys here are candidate audit groups, not stable keys.
                if tab=='Сделки':
                    parts=(ns,e['broker_trade_id']); fingerprint=_fingerprint(e)
                elif tab=='Выплаты':
                    if e.get('payment_id') is None:missing[tab]+=1
                    parts=(ns,e['corporate_action_id'],e['isin'],e['payment_type'],e['record_date'],e['payment_date']);fingerprint=_fingerprint(e)
                elif tab=='Движение денег':
                    # No broker operation ID. Fingerprints measure multiplicity
                    # only; equal-valued same-day operations must be retained.
                    missing[tab]+=1;parts=(ns,_comment_variant_fingerprint(e));fingerprint=_fingerprint(e)
                elif tab=='Движение бумаг':
                    missing[tab]+=1;parts=(ns,_fingerprint(e));fingerprint=_fingerprint(e)
                elif tab=='Остатки бумаг':
                    kind=c['Вид остатка'];d=c['Дата и время среза']
                    scope=(e['section'],e['storage']) if 'storage' in e else (e['venue'],)
                    parts=(ns,e['isin'],d,scope,kind);fingerprint=payload_hash({'quantity':c['Количество'],'source_instrument':e.get('source_instrument'),'instrument_type':e.get('instrument_type')})
                elif tab=='Остатки денег':
                    parts=(ns,e['currency'],c['Дата и время среза'],c['Вид остатка']);fingerprint=payload_hash({'amount':c['Сумма'],'market_components':e.get('outgoing_by_market') if 'Плановый' not in c['Вид остатка'] else None})
                elif tab=='Облигации':
                    parts=(e['isin'],);fingerprint=payload_hash({k:e.get(k) for k in ('broker_code','name','issuer','registration','currency','nominal','instrument_type')})
                else:return fail('UNKNOWN_TABLE')
                key=payload_hash({'candidate_scope':parts});groups[tab][key].append((digest,fingerprint))
        stats={}
        for tab,by_key in groups.items():
            s=Counter(observations=counts[tab],candidate_groups=len(by_key),no_broker_id_observations=missing[tab],source_review_observations=review[tab]);
            for items in by_key.values():
                docs=Counter(d for d,_ in items);payloads={f for _,f in items}
                s['max_observed_multiplicity_sum']+=max(docs.values())
                if len(items)>1:s['repeated_candidate_groups']+=1
                if max(docs.values())>1:s['same_document_multiplicity_groups']+=1
                if len(payloads)>1:s['payload_variant_groups']+=1
                if len(docs)>1 and len(payloads)==1 and max(docs.values())==1:s['exact_cross_document_groups']+=1;s['additional_equal_observations']+=len(items)-1
            stats[tab]=dict(s)
        return {'status':'IDENTITY_EVIDENCE_ONLY','documents':overview['documents'],'tables':stats,'business_keys_approved':0,'import_ready':False,'write_authorized':False}
    except (ValueError,TypeError,KeyError,AttributeError,ArithmeticError):return fail('INVALID_IDENTITY_EVIDENCE')
