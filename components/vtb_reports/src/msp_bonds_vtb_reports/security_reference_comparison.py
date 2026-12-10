"""Join native security evidence with dated, independent reference records.

Pure local comparison, not a reference provider or a write authorization.
The trusted provider must derive each normalized record from verified source
bytes. Current descriptions, unverified user notes and missing records cannot
prove historical instrument class. No account aliases or business keys here.
"""
from collections import Counter, defaultdict
from datetime import date
import re
from urllib.parse import urlsplit

from .record_reconciliation import payload_hash
from .security_balance_audit import _isin
from .security_scope_review import review_security_scope, BOND, EURO, NONBOND

VERSION = 'dated-security-reference-v1'
CLASSES = frozenset(('CORPORATE_BOND', 'GOVERNMENT_BOND', 'MUNICIPAL_BOND',
                     'NONBOND', 'OTHER_BOND'))
# Normalized source contract; real provider adapters must verify raw evidence.
SOURCES = {
    'MOEX': frozenset(('moex.com', 'iss.moex.com', 'www.moex.com')),
    'CBR': frozenset(('cbr.ru', 'www.cbr.ru')),
    'NSD': frozenset(('nsd.ru', 'www.nsd.ru', 'nsddata.ru', 'www.nsddata.ru')),
}
HEX = re.compile(r'[a-f0-9]{64}\Z')
MAX_REFERENCES = 10000
FIELDS = frozenset(('isin','instrument_class','valid_from','valid_to',
                    'source','source_url','artifact_sha256','locator'))


def _day(value):
    if not isinstance(value,str) or date.fromisoformat(value).isoformat()!=value:
        raise ValueError('REFERENCE_DATE_REQUIRED')
    return value


def _reference(record):
    if not isinstance(record,dict) or set(record)!=FIELDS:
        raise ValueError('REFERENCE_SCHEMA')
    isin = _isin(record['isin'])
    kind = record['instrument_class']
    if kind not in CLASSES or record['source'] not in SOURCES:
        raise ValueError('REFERENCE_CLASS_OR_SOURCE')
    start,end = _day(record['valid_from']),_day(record['valid_to'])
    if start>end:
        raise ValueError('REFERENCE_INTERVAL')
    url = record['source_url']
    if not isinstance(url,str) or len(url)>2048 or any(ord(c)<32 for c in url):
        raise ValueError('REFERENCE_URL')
    parts=urlsplit(url)
    if (parts.scheme!='https' or parts.hostname not in SOURCES[record['source']]
            or parts.username is not None or parts.password is not None
            or parts.port is not None or parts.fragment):
        raise ValueError('REFERENCE_URL')
    if not isinstance(record['artifact_sha256'],str) or not HEX.fullmatch(record['artifact_sha256']):
        raise ValueError('REFERENCE_ARTIFACT')
    locator=record['locator']
    if not isinstance(locator,str) or not 1<=len(locator)<=512 or any(ord(c)<32 for c in locator):
        raise ValueError('REFERENCE_LOCATOR')
    return isin,payload_hash(record)


def compare_security_reference(audit, references):
    """Compare every group at its original date, retaining missing/conflicting evidence.

    References are normalized records from an internal provider adapter, never
    remote write parameters. Even a matching reference is a candidate only.
    All groups remain traceable, including source-side held groups.
    """
    def blocked(reason):
        return {'status':'SECURITY_REFERENCE_COMPARISON_BLOCKED','reason':reason,
                'write_authorized':False,'import_ready':False}
    try:
        scope=review_security_scope(audit)
        if scope.get('status')!='SECURITY_SCOPE_REVIEW_ONLY':
            return blocked('VERIFIED_NATIVE_AUDIT_REQUIRED')
        if not isinstance(references,(list,tuple)) or len(references)>MAX_REFERENCES:
            return blocked('REFERENCE_LIMIT')
        index=defaultdict(list)
        unique=set()
        for r in references:
            isin,digest=_reference(r)
            if digest not in unique:
                index[isin].append((digest,r.copy()))
                unique.add(digest)
        groups={g['candidate_group_id']:g for g in audit['audit']}
        decisions=[]
        counts=Counter()
        observations=Counter()
        needs=set()
        for item in scope['worklist']:
            isin=item['isin']
            labels=set(item['source_labels'])
            for summary in item['groups']:
                group=groups[summary['group_id']]
                items=group['observations']
                days={_day(x['identity']['date']) for x in items}
                if len(days)!=1:
                    return blocked('GROUP_DATE_CONFLICT')
                day=next(iter(days))
                applicable=[(d,r) for d,r in index[isin]
                            if r['valid_from']<=day<=r['valid_to']]
                classes={r['instrument_class'] for _,r in applicable}
                candidate_class=None
                if len(classes)>1:
                    reason='INDEPENDENT_REFERENCE_CONFLICT'
                elif not classes:
                    reason='INDEPENDENT_REFERENCE_MISSING_FOR_DATE'
                else:
                    candidate_class=next(iter(classes))
                    if (labels & NONBOND and labels & (BOND|EURO)
                            or (labels & NONBOND and candidate_class!='NONBOND')
                            or (labels & (BOND|EURO) and candidate_class=='NONBOND')):
                        reason='SOURCE_REFERENCE_CLASS_CONFLICT'
                    elif summary['structural_status']!='SOURCE_NATIVE_GROUP_ONLY':
                        reason='NATIVE_STRUCTURE_REVIEW'
                    elif item['status'] in ('UNKNOWN_SOURCE_TYPE_REVIEW','SOURCE_TYPE_CONFLICT_REVIEW'):
                        reason='NATIVE_TYPE_REVIEW'
                    elif candidate_class=='CORPORATE_BOND':
                        reason='CORPORATE_REFERENCE_MATCH_CANDIDATE'
                    else:
                        reason='OTHER_REFERENCE_CLASS_CANDIDATE'
                if reason not in ('CORPORATE_REFERENCE_MATCH_CANDIDATE',
                                   'OTHER_REFERENCE_CLASS_CANDIDATE'):
                    needs.add((isin,day))
                counts[reason]+=1
                observations[reason]+=len(items)
                decisions.append({'group_id':summary['group_id'],'isin':isin,
                                  'date':day,'class_candidate':candidate_class,
                                  'status':reason,'structural_status':summary['structural_status'],
                                  'reference_digests':sorted(d for d,_ in applicable),
                                  'sources':summary['sources']})
        if len(decisions)!=audit['candidate_groups'] or sum(observations.values())!=audit['observations']:
            return blocked('REFERENCE_COVERAGE_MISMATCH')
        decisions.sort(key=lambda x:x['group_id'])
        return {'status':'SECURITY_REFERENCE_COMPARISON_ONLY','version':VERSION,
                'groups':len(decisions),'observations':sum(observations.values()),
                'reference_records':len(unique),'group_dispositions':dict(counts),
                'observation_dispositions':dict(observations),
                'unresolved_isin_dates':len(needs),'decisions':decisions,
                'reference_worklist':[{'isin':i,'date':d} for i,d in sorted(needs)],
                'corporate_scope_verified':False,'business_keys_approved':0,
                'write_authorized':False,'import_ready':False}
    except (ValueError,TypeError,KeyError,AttributeError,ArithmeticError):
        return blocked('INVALID_REFERENCE_OR_AUDIT')


def summarize_reference_comparison(result):
    return {k:v for k,v in result.items() if k not in ('decisions','reference_worklist')}
