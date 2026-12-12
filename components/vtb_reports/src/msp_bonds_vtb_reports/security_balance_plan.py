"""Private native security balance proposals, independent of reference provider.

Only fresh local audit evidence and independently normalized, dated references
are accepted. Issuer residency must be explicit, not inferred from ISIN.
No Google call, remote input, account alias, or write authorization.
"""
from collections import Counter
from decimal import Decimal
import json
import re

from .cash_balance_plan import _day, _numeric_safe, _numeric_text
from .native_account_plan import BROKER, DEPOT, _text
from .record_reconciliation import payload_hash, stable_key
from .security_balance_audit import HEADER, TABLE, VERSION as AUDIT_VERSION, _isin
from .security_reference_comparison import FIELDS, compare_security_reference
from .structured_target_snapshot import canonical_rows

VERSION = 'native-security-balance-v1'
BUSINESS = HEADER[2:-5]
KEY = re.compile(r'v1:[a-f0-9]{64}\Z')
COUNTRY = re.compile(r'[A-Z]{3}\Z')
VERIFIED_STATUS = 'REPORTED_NATIVE_SECURITY_VERIFIED'


def _projection(group):
    items = group['observations']
    first = items[0]
    identity = first['identity']
    ns, scope = identity['namespace'], identity['scope']
    if (identity['version'] != AUDIT_VERSION
            or not KEY.fullmatch(identity['account'])
            or not isinstance(scope, (tuple, list))
            or not all(_text(v) for v in scope)):
        raise ValueError('NATIVE_SCOPE_INVALID')
    if ns == BROKER:
        if len(scope) != 2 or scope[0] != 'broker_venue' or identity['kind'] not in ('Исходящий', 'Плановый исходящий'):
            raise ValueError('BROKER_SCOPE_INVALID')
    elif ns == DEPOT:
        if len(scope) != 3 or scope[0] != 'depot_section_storage' or identity['kind'] != 'На конец операционного дня':
            raise ValueError('DEPOT_SCOPE_INVALID')
    else:
        raise ValueError('NATIVE_NAMESPACE_INVALID')
    if any(x['identity'] != identity or x['quantity'] != first['quantity']
           or x['payload_digest'] != first['payload_digest'] or x['source_review']
           for x in items):
        raise ValueError('NATIVE_GROUP_CONFLICT')
    day = _day(identity['date'])
    quantity = first['quantity']
    if not isinstance(quantity, str) or not _numeric_safe(quantity):
        raise ValueError('NATIVE_QUANTITY_INVALID')
    # Preserve exact venue/section/storage in the existing scope column.
    # A reversible array avoids collisions between independently named scopes.
    scope_text = json.dumps(list(scope), ensure_ascii=False, separators=(',', ':'))
    b = dict(zip(BUSINESS, (identity['account'], _isin(identity['isin']),
                            day, scope_text, identity['kind'], quantity, day)))
    key = stable_key('security_balance', identity['account'], ns,
                     group['candidate_group_id'], VERSION)
    h = payload_hash(b)
    return key, h, b


def plan_security_balances(audit, references, *, existing_rows, snapshot_complete=False):
    """Prepare candidate rows; no class is admitted from a CBR identity alone.

    Reference input is the internal provider contract plus issuer_country
    (ISO alpha-3 or None for unknown). All applicable evidence must agree on
    Russian residency. Actual source bytes and dates remain provider duties.
    Existing rows must match current verified evidence, including provenance.
    """
    def blocked(reason):
        return {'status': 'SECURITY_BALANCE_PLAN_BLOCKED', 'reason': reason,
                'proposals': [], 'write_authorized': False, 'import_ready': False}
    if snapshot_complete is not True:
        return blocked('COMPLETE_TARGET_SNAPSHOT_REQUIRED')
    try:
        if not isinstance(references, (list, tuple)):
            return blocked('REFERENCE_LIST_REQUIRED')
        normalized = []
        countries = {}
        for record in references:
            if not isinstance(record, dict) or set(record) != FIELDS | {'issuer_country'}:
                return blocked('RESIDENCY_EVIDENCE_REQUIRED')
            country = record['issuer_country']
            if country is not None and (not isinstance(country, str) or not COUNTRY.fullmatch(country)):
                return blocked('RESIDENCY_CODE_INVALID')
            base = {k: v for k, v in record.items() if k != 'issuer_country'}
            normalized.append(base)
            digest = payload_hash(base)
            countries.setdefault(digest, []).append((country, payload_hash(record)))
        compared = compare_security_reference(audit, normalized)
        if compared.get('status') != 'SECURITY_REFERENCE_COMPARISON_ONLY':
            return blocked('INDEPENDENT_REFERENCE_COMPARISON_REQUIRED')
        groups = {g['candidate_group_id']: g for g in audit['audit']}
        counts = Counter()
        proposed = {}
        holds = []
        for decision in compared['decisions']:
            group = groups[decision['group_id']]
            reason = decision['status']
            if reason == 'CORPORATE_REFERENCE_MATCH_CANDIDATE':
                evidence = [item for digest in decision['reference_digests']
                            for item in countries[digest]]
                residence = {c for c, _ in evidence}
                if len(residence - {None}) > 1:
                    reason = 'ISSUER_RESIDENCY_CONFLICT'
                elif None in residence or not residence:
                    reason = 'ISSUER_RESIDENCY_UNCONFIRMED'
                elif residence != {'RUS'}:
                    reason = 'NON_RUSSIAN_ISSUER_CANDIDATE'
                else:
                    key, h, business = _projection(group)
                    items = sorted(group['observations'],
                                   key=lambda x: (x['source_sha256'], x['locator']))
                    first = items[0]
                    cells = dict.fromkeys(HEADER)
                    cells.update(business)
                    cells.update({'Ключ записи': key, 'Хеш данных': h,
                                  'Количество': float(Decimal(business['Количество'])),
                                  'SHA-256 отчёта': first['source_sha256'],
                                  'Источник в отчёте': first['locator'],
                                  'Версия парсера': VERSION,
                                  'Статус проверки': 'NATIVE_SECURITY_APPROVAL_REQUIRED'})
                    if key in proposed:
                        return blocked('PROPOSED_KEY_COLLISION')
                    proposed[key] = {'cells': cells,
                        'source_observations': tuple((x['source_sha256'], x['locator']) for x in items),
                        'reference_digests': sorted({d for _, d in evidence})}
                    counts['CANDIDATE'] += 1
                    continue
            counts[reason] += 1
            holds.append({'group_id': decision['group_id'], 'reason': reason,
                          'observations': len(group['observations'])})
        canonical_rows(TABLE, existing_rows)
        for raw in existing_rows:
            row = list(raw) + [None] * (len(HEADER)-len(raw))
            row = [None if x == '' else x for x in row]
            if not any(x is not None for x in row):
                continue
            stored = dict(zip(HEADER, row))
            candidate = proposed.get(stored['Ключ записи'])
            if candidate is None:
                return blocked('EXISTING_KEY_OUTSIDE_VERIFIED_CANDIDATES')
            expected = candidate['cells']
            for name in ('Ключ записи', 'Хеш данных', *BUSINESS, 'Версия парсера'):
                actual = stored[name]
                if name == 'Количество':
                    if _numeric_text(actual) != _numeric_text(expected[name]):
                        return blocked('EXISTING_VALUE_MISMATCH')
                elif actual != expected[name]:
                    return blocked('EXISTING_VALUE_MISMATCH')
            if ((stored['SHA-256 отчёта'], stored['Источник в отчёте'])
                    not in candidate['source_observations']
                    or stored['Статус проверки'] != VERIFIED_STATUS):
                return blocked('EXISTING_PROVENANCE_OR_STATUS_MISMATCH')
            _day(stored['Дата импорта'])
            del proposed[stored['Ключ записи']]
            counts['CANDIDATE'] -= 1
            counts['MATCH'] += 1
        return {'status': 'SECURITY_BALANCE_PROPOSAL_ONLY',
                'candidate_groups': len(groups), 'dispositions': dict(counts),
                'proposals': [proposed[k] for k in sorted(proposed)],
                'holds': holds, 'local_approval_required': True,
                'write_authorized': False, 'import_ready': False}
    except (ValueError, TypeError, KeyError, AttributeError, ArithmeticError, IndexError):
        return blocked('INVALID_SECURITY_BALANCE_PROPOSAL_INPUT')


def summarize_security_balance_plan(plan):
    return {k: v for k, v in plan.items() if k not in ('proposals', 'holds')} | {
        'proposed_rows': len(plan.get('proposals', ())),
        'held_groups': len(plan.get('holds', ()))}
