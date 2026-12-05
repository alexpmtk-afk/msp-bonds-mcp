"""Read-only evidence for overlapping VTB reports. No alias approval or writes.

Counts are pairwise observations, never a deduplicated ledger. Missing source
identifiers, coverage and conflicting records remain unresolved.
"""
from collections import Counter, defaultdict
from datetime import date
from itertools import combinations
from decimal import Decimal, localcontext
from .record_reconciliation import payload_hash

MAX_REPORTS = 1000
MAX_PAIRS = 100_000
MAX_RECORDS = 250_000
SPEC = {
    'cash': ('CASH_SECTIONS_RECONCILED', 'movements'),
    'securities': ('SECURITIES_QUANTITIES_RECONCILED', 'movements'),
    'ordinary_trades': ('TRADE_OBSERVATIONS_RECONCILED', 'trades'),
    'payout': ('PAYOUT_TOTALS_RECONCILED', 'payments'),
}
PAYOUT_FLAGGED = 'PAYOUT_TOTALS_RECONCILED_WITH_UNIT_REVIEW'
EXCLUDE = {'source_row', 'source_page', 'source_table', 'source_bbox', 'source_bbox_pt',
           'source_table_row', 'source_sheet', 'identity_status', 'operation_id',
           'source_observations', 'reported_states', 'sequence', 'payment_id'}


def _day(s):
    if not isinstance(s, str) or date.fromisoformat(s).isoformat() != s:
        raise ValueError('INVALID_DATE')
    return s


def _scope(section, report):
    keys = ('depot_account',) if section == 'payout' else ('broker_agreement', 'broker_subaccount')
    vals = tuple(report[k] for k in keys)
    if not all(isinstance(v, str) and v and v == v.strip() for v in vals):
        raise ValueError('INVALID_SCOPE')
    return section, vals


def _fingerprint(row):
    return payload_hash({k: v for k, v in row.items() if k not in EXCLUDE})


# The two exact source phrases were observed for the same operation type,
# currency and market in overlapping reports. Not a general fuzzy match.
COMMISSION_COMMENTS=frozenset((
    'Комиссия Банка за проведение расчетов по заключенным сделкам на Основном рынке',
    'Комиссия Банка за расчёт по сделкам на Основном рынке',
))


def _comment_variant_fingerprint(row):
    if (row.get('operation_type')=='Вознаграждение брокера'
        and row.get('market')=='Основной рынок' and row.get('currency')=='RUR'
        and row.get('comment') in COMMISSION_COMMENTS):
        return _fingerprint(dict(row,comment='VTB_OBSERVED_SETTLEMENT_COMMISSION_COMMENT_V1'))
    return _fingerprint(row)


def _id(section, row):
    if section == 'ordinary_trades':
        keys = ('broker_trade_id',)
    else:
        keys = ('corporate_action_id', 'isin', 'payment_type', 'record_date', 'payment_date')
    vals = tuple(row[k] for k in keys)
    if not all(isinstance(v, str) and v for v in vals):
        raise ValueError('INVALID_CANDIDATE_ID')
    return vals


def _id_groups(section, rows, lo, hi):
    groups = defaultdict(Counter)
    for r in rows:
        d = _day(r['payment_date']) if section == 'payout' else _day(r['trade_time'][:10])
        if lo <= d <= hi:
            groups[_id(section, r)][_fingerprint(r)] += 1
    return groups


def _compare(section, a, b, lo, hi):
    result = Counter(pairs=1)
    if section in ('cash', 'securities'):
        # Preserve multiplicity: one identical row in one report and two in
        # another does not establish one or two real operations.
        def multiset(rows):
            return Counter(_fingerprint(r) for r in rows if lo <= _day(r['date']) <= hi)
        x, y = multiset(a), multiset(b)
        result['matching_observations'] = sum((x & y).values())
        result['unmatched_observations'] = sum((x-y).values()) + sum((y-x).values())
        if section=='cash':
            # Keep raw matching counts; report only the additional evidence.
            # Counter arithmetic protects repeated legitimate operations.
            nx=Counter(_comment_variant_fingerprint(r) for r in a if lo<=_day(r['date'])<=hi)
            ny=Counter(_comment_variant_fingerprint(r) for r in b if lo<=_day(r['date'])<=hi)
            result['comment_variant_matches']=sum((nx&ny).values())-result['matching_observations']
            result['unmatched_after_comment_review']=sum((nx-ny).values())+sum((ny-nx).values())
    else:
        x, y = _id_groups(section, a, lo, hi), _id_groups(section, b, lo, hi)
        for k in x.keys() | y.keys():
            if k not in x or k not in y:
                result['unmatched_observations'] += sum(x.get(k, {}).values()) + sum(y.get(k, {}).values())
            elif x[k] != y[k]:
                result['conflicting_candidate_keys'] += 1
            elif sum(x[k].values()) != 1:
                result['ambiguous_multiplicity_keys'] += 1
            else:
                result['matching_candidate_keys'] += 1
    return result


def compare_history(items):
    """Sequence of (section, parser result); pairwise evidence in same namespace.

    This is not a business-key generator. Identical report bytes count once.
    Review/unsupported sections do not contribute to accepted coverage. Output
    contains only counts, never account IDs, source rows or financial values.
    """
    def failure(reason):
        return {'status': 'HISTORY_REVIEW_BLOCKED', 'reason': reason, 'write_authorized': False, 'import_ready': False}
    if not isinstance(items, (tuple,list)) or not 0 < len(items) <= MAX_REPORTS:
        return failure('REPORT_LIMIT')
    try:
        groups = defaultdict(list); seen = set(); excluded = Counter(); total = 0
        for section,r in items:
            if section not in SPEC or not isinstance(r,dict) or r.get('write_authorized') is not False:
                return failure('PARSER_CONTRACT')
            status, field = SPEC[section]
            if r.get('status') != status and not (section == 'payout' and r.get('status') == PAYOUT_FLAGGED):
                excluded[section] += 1; continue
            if section == 'securities' and r.get('movement_status') != 'PRESENT_RECONCILED':
                excluded[section] += 1; continue
            scope = _scope(section,r); start,end = _day(r['period_start']), _day(r['period_end'])
            digest=r['source_sha256']; rows=r[field]
            if start>end or not isinstance(digest,str) or len(digest)!=64 or any(c not in '0123456789abcdef' for c in digest) or not isinstance(rows,list) or any(not isinstance(x,dict) for x in rows):
                return failure('PARSER_CONTRACT')
            k=(section,digest)
            if k in seen: continue
            seen.add(k); total+=len(rows)
            if total>MAX_RECORDS:return failure('RECORD_LIMIT')
            groups[scope].append((start,end,rows))
        stats=defaultdict(Counter); count=0
        for (section,_),reports in groups.items():
            for (s1,e1,a),(s2,e2,b) in combinations(reports,2):
                lo,hi=max(s1,s2),min(e1,e2)
                if lo>hi:continue
                count+=1
                if count>MAX_PAIRS:return failure('PAIR_LIMIT')
                stats[section].update(_compare(section,a,b,lo,hi))
        return {'status':'HISTORY_EVIDENCE_READY', 'sections':{k:dict(v) for k,v in stats.items()},
                'excluded_sections':dict(excluded),'candidate_scopes':len(groups),
                'identity_verified':False,'write_authorized':False,'import_ready':False}
    except (ValueError,TypeError,KeyError,AttributeError,ArithmeticError):
        return failure('INVALID_HISTORY_INPUT')


def compare_snapshot_quantities(broker, depot):
    """Same-date quantity comparison only; never approves cross-namespace alias."""
    try:
        if broker.get('status') != 'SECURITIES_QUANTITIES_RECONCILED' or depot.get('status') != 'PARSED_RECONCILED' or broker.get('write_authorized') is not False or depot.get('write_authorized') is not False:
            raise ValueError()
        if _day(broker['period_end']) != _day(depot['as_of_date']):raise ValueError()
        with localcontext() as ctx:
            ctx.prec=160
            def agg(rows,field):
                vals=defaultdict(Decimal)
                for r in rows:
                    v=r[field]
                    if not isinstance(v,Decimal) or not v.is_finite():raise ValueError()
                    vals[r['isin']]+=v
                return {k:v for k,v in vals.items() if v}
            a,b=agg(broker['balances'],'outgoing'),agg(depot['positions'],'quantity')
            keys=a.keys()|b.keys(); diff=sum(a.get(k,0)!=b.get(k,0) for k in keys)
        return {'status':'SNAPSHOT_QUANTITY_COMPARISON','broker_positions':len(a),'depot_positions':len(b),
                'matching_positions':len(keys)-diff,'different_positions':diff,
                'exact_nonempty_match':bool(keys) and diff==0,'alias_approved':False,'write_authorized':False}
    except (ValueError,TypeError,KeyError,AttributeError,ArithmeticError):
        return {'status':'SNAPSHOT_COMPARISON_BLOCKED','alias_approved':False,'write_authorized':False}
