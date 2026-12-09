"""Read-only inventory of instrument type evidence; never approves corporate scope.

The original report labels are not issuer-sector or legal-class evidence.
Keep all occurrences, including held groups; no portfolio identifiers leave HOME
in the aggregate view. A future independent reference must be checked by ISIN
and historical validity; absence in a reference must not become exclusion.
"""
from collections import Counter, defaultdict
from .security_balance_audit import _isin, SOURCE_TYPES
from .record_reconciliation import payload_hash

VERSION = 'security-scope-review-v1'
BOND = frozenset(('ОБЛИГАЦИЯ', 'Облигации'))
EURO = frozenset(('ЕВРООБЛИГАЦИЯ',))
NONBOND = frozenset(('АКЦИЯ', 'Депозитарная расписка', 'Акции привилегированные', 'Акции обыкновенные'))


def _status(labels):
    if labels - SOURCE_TYPES:
        return 'UNKNOWN_SOURCE_TYPE_REVIEW'
    if labels & NONBOND and labels & (BOND | EURO):
        return 'SOURCE_TYPE_CONFLICT_REVIEW'
    if labels & EURO:
        return 'EUROBOND_SCOPE_REVIEW'
    if labels and labels <= BOND:
        return 'BOND_LABEL_REQUIRES_INDEPENDENT_CLASS'
    if labels and labels <= NONBOND:
        return 'NONBOND_SOURCE_LABEL_ONLY'
    return 'UNKNOWN_SOURCE_TYPE_REVIEW'


def review_security_scope(audit):
    """Produce a private per-ISIN worklist and an aggregate-only summary.

    Input must be the current in-memory audit generated from verified originals.
    No type name, ISIN prefix, currency or issuer-name heuristic approves scope.
    """
    def fail(reason):
        return {'status': 'SECURITY_SCOPE_REVIEW_BLOCKED', 'reason': reason,
                'write_authorized': False, 'import_ready': False}
    try:
        if audit['status'] != 'SECURITY_BALANCE_EVIDENCE_ONLY' or audit['write_authorized'] is not False or audit['corporate_scope_verified'] is not False:
            return fail('NATIVE_SECURITY_AUDIT_REQUIRED')
        work = defaultdict(list); seen_groups = set(); seen_obs = set()
        groups = audit['audit']
        if not isinstance(groups, list) or len(groups) != audit['candidate_groups']:
            return fail('AUDIT_GROUP_COUNT_MISMATCH')
        for group in groups:
            key = group['candidate_group_id']; items = group['observations']
            if key in seen_groups or not isinstance(items, list) or not items:
                return fail('DUPLICATE_OR_EMPTY_GROUP')
            seen_groups.add(key)
            ids = {_isin(x['identity']['isin']) for x in items}
            if len(ids) != 1:
                return fail('GROUP_ISIN_CONFLICT')
            for x in items:
                if (x['candidate_group_id'] != key or payload_hash(x['identity']) != key
                    or x['observation_id'] in seen_obs or not isinstance(x['instrument_type'], str)):
                    return fail('AUDIT_EVIDENCE_INVALID')
                seen_obs.add(x['observation_id'])
            work[next(iter(ids))].append(group)
        if len(seen_obs) != audit['observations'] or len(work) != audit['unique_isins']:
            return fail('AUDIT_OBSERVATION_COUNT_MISMATCH')
        isin_counts = Counter(); group_counts = Counter(); observations = Counter(); structural = Counter(); output = []
        for isin, gs in sorted(work.items()):
            gs = sorted(gs, key=lambda g: g['candidate_group_id'])
            labels = {x['instrument_type'] for g in gs for x in g['observations']}
            status = _status(labels)
            isin_counts[status] += 1; group_counts[status] += len(gs)
            observations[status] += sum(len(g['observations']) for g in gs)
            structural[status] += sum(g['status'] == 'SOURCE_NATIVE_GROUP_ONLY' for g in gs)
            output.append({'isin': isin, 'status': status, 'source_labels': sorted(labels),
                           'groups': [{'group_id': g['candidate_group_id'], 'structural_status': g['status'],
                                       'sources': sorted((x['source_sha256'], x['locator'], x['observation_id']) for x in g['observations'])} for g in gs]})
        return {'status': 'SECURITY_SCOPE_REVIEW_ONLY', 'version': VERSION,
                'source_documents': audit['source_documents'], 'unique_isins': len(work),
                'candidate_groups': len(seen_groups), 'observations': len(seen_obs),
                'isin_dispositions': dict(isin_counts), 'group_dispositions': dict(group_counts),
                'observation_dispositions': dict(observations), 'structural_groups_by_disposition': dict(structural),
                'corporate_scope_verified': False, 'business_keys_approved': 0,
                'write_authorized': False, 'import_ready': False, 'worklist': output}
    except (ValueError, TypeError, KeyError, AttributeError, ArithmeticError):
        return fail('INVALID_NATIVE_SECURITY_AUDIT')


def summarize_security_scope(result):
    return {k: v for k, v in result.items() if k != 'worklist'}
