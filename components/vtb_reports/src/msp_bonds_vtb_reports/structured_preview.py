"""Read-only aggregate preview of validated VTB archive bytes.

This orchestrates section parsers. It does not resolve business keys, account
aliases, portfolio scope, historical coverage or permission to write. A report
with a rejected section is not a successful import. No financial values or
account identifiers are included in the returned summary.
"""
from collections import Counter, defaultdict
from hashlib import sha256
import re

from .broker_cash import parse_broker_cash
from .broker_securities import parse_broker_securities
from .broker_trades import parse_broker_trades
from .depot_statement import parse_depot_statement
from .payout_pdf import parse_payout_pdf

MAX_DOCUMENT_BYTES = 32 * 1024 * 1024
MAX_ARCHIVE_BYTES = 128 * 1024 * 1024
MAX_DOCUMENTS = 1000
FAMILIES = ('broker', 'depot', 'payout')
REASON = re.compile(r'[A-Z][A-Z0-9_]{0,100}\Z')


def _base(digest=None):
    return {'source_sha256': digest, 'write_authorized': False,
            'import_ready': False, 'scope_and_identity_verified': False}


def _failure(reason, digest=None):
    return {**_base(digest), 'status': 'PREVIEW_REVIEW_REQUIRED',
            'issues': [reason], 'sections': {}}


def _reason(value):
    return value if isinstance(value, str) and REASON.fullmatch(value) else 'PARSER_REVIEW'


def _specs(family):
    if family == 'broker':
        return (
            ('cash', parse_broker_cash, ('CASH_SECTIONS_RECONCILED','CASH_RECONCILED_AT_CENT_WITH_RAW_REVIEW'), ('balances', 'movements')),
            ('securities', parse_broker_securities, ('SECURITIES_QUANTITIES_RECONCILED','SECURITIES_QUANTITIES_RECONCILED_WITH_SCOPE_REVIEW'), ('balances', 'movements')),
            ('ordinary_trades', parse_broker_trades, ('TRADE_OBSERVATIONS_RECONCILED', 'TRADES_NOT_REPORTED'), ('trades',)),
        )
    if family == 'depot':
        return (('depot', parse_depot_statement, ('PARSED_RECONCILED',), ('positions',)),)
    if family == 'payout':
        return (('payout', parse_payout_pdf, ('PAYOUT_TOTALS_RECONCILED', 'PAYOUT_TOTALS_RECONCILED_WITH_UNIT_REVIEW'), ('payments',)),)
    raise ValueError('UNKNOWN_REPORT_FAMILY')


def preview_document(family, data):
    """Use explicit registry family and original bytes; expose aggregate counts only."""
    if not isinstance(data, bytes) or not 0 < len(data) <= MAX_DOCUMENT_BYTES:
        return _failure('INVALID_DOCUMENT_BYTES')
    digest = sha256(data).hexdigest()
    if family not in FAMILIES:
        return _failure('UNKNOWN_REPORT_FAMILY', digest)
    issues, sections, identities = [], {}, set()
    for name, parser, accepted, fields in _specs(family):
        counts = {field: 0 for field in fields}
        try:
            result = parser(data)
            if not isinstance(result, dict) or result.get('write_authorized') is not False:
                raise ValueError('PARSER_CONTRACT')
            status = result.get('status')
            if status == 'NEEDS_REVIEW':
                reason = _reason(result.get('reason'))
                issues.append(name + ':' + reason)
                sections[name] = {'status': status, 'reason': reason, 'counts': counts}
                continue
            if status not in accepted or result.get('source_sha256') != digest:
                raise ValueError('PARSER_CONTRACT')
            if any(not isinstance(result.get(f), list) or any(not isinstance(r,dict) for r in result[f]) for f in fields):
                raise ValueError('PARSER_CONTRACT')
            if family == 'broker':
                identity = tuple(result.get(k) for k in ('broker_agreement', 'broker_subaccount', 'period_start', 'period_end'))
                if any(not isinstance(v,str) or not v for v in identity):
                    raise ValueError('PARSER_CONTRACT')
                identities.add(identity)
            counts = {field: len(result[field]) for field in fields}
            if status == 'TRADES_NOT_REPORTED' and counts['trades'] != 0:
                raise ValueError('PARSER_CONTRACT')
            detail = {'status': status, 'counts': counts}
            if name=='cash':
                info=result.get('informational_movements',[])
                if not isinstance(info,list) or any(not isinstance(row,dict) or row.get('cash_effect')!='INFORMATIONAL_NOT_SEPARATE_CASH_POSTING' for row in info):
                    raise ValueError('PARSER_CONTRACT')
                if info:detail['informational_movement_count']=len(info)
            if status == 'CASH_RECONCILED_AT_CENT_WITH_RAW_REVIEW':
                n,g=(result.get(k) for k in ('representation_review_rows','raw_mismatch_groups'))
                if type(n) is not int or type(g) is not int or not 1<=n<=counts['movements'] or not 1<=g<=counts['balances']*3:
                    raise ValueError('PARSER_CONTRACT')
                detail.update(representation_review_rows=n,raw_mismatch_groups=g)
                issues.append(name+':RAW_SUBCENT_REPRESENTATION_REVIEW')
            if status == 'SECURITIES_QUANTITIES_RECONCILED_WITH_SCOPE_REVIEW':
                z,c=(result.get(k) for k in ('zero_net_groups','conversion_groups'))
                if any(type(x) is not int or x<0 for x in (z,c)) or not 1<=z+c<=counts['movements']//2:
                    raise ValueError('PARSER_CONTRACT')
                detail.update(zero_net_groups=z,conversion_groups=c)
                if z:issues.append(name+':ZERO_NET_GROUP_SCOPE_REVIEW')
                if c:issues.append(name+':CONVERSION_IDENTITY_REVIEW')
            if status == 'PAYOUT_TOTALS_RECONCILED_WITH_UNIT_REVIEW':
                review_rows = result.get('unit_review_rows')
                if type(review_rows) is not int or not 1 <= review_rows <= counts['payments']:
                    raise ValueError('PARSER_CONTRACT')
                detail['unit_review_count'] = review_rows
                issues.append(name + ':UNIT_PRODUCT_REVIEW')
            sections[name] = detail
        except Exception:
            # Never include exception text: it might contain source account data.
            issues.append(name + ':PARSER_CONTRACT_OR_EXECUTION_FAILURE')
            sections[name] = {'status': 'NEEDS_REVIEW', 'reason': 'PARSER_CONTRACT_OR_EXECUTION_FAILURE', 'counts': {f: 0 for f in fields}}
    if len(identities) > 1:
        issues.append('BROKER_SECTION_IDENTITY_MISMATCH')
        # No counts from a mismatched account/period may be treated as reconciled.
        for detail in sections.values():
            detail['counts'] = {k: 0 for k in detail['counts']}
    return {**_base(digest), 'family': family, 'sections': sections,
            'status': 'PREVIEW_REVIEW_REQUIRED' if issues else 'PREVIEW_SECTIONS_VALIDATED',
            'issues': issues, 'coverage': 'SUPPORTED_SECTIONS_ONLY'}


def preview_archive(items):
    """Preview a bounded sequence of (registry family, original bytes).

    Equal bytes within one family are counted once. Conflicting family labels
    are blocked before parsing. This is document deduplication, not financial
    transaction deduplication. No archive or external data writes occur.
    """
    def fail(reason):
        return {'status': 'ARCHIVE_PREVIEW_BLOCKED', 'issues': [reason], 'documents': [],
                'write_authorized': False, 'import_ready': False}
    if not isinstance(items, (list, tuple)) or not 0 < len(items) <= MAX_DOCUMENTS:
        return fail('INVALID_ARCHIVE_SIZE')
    size = 0
    groups = defaultdict(list)
    for item in items:
        if not isinstance(item, (list,tuple)) or len(item) != 2:
            return fail('INVALID_ARCHIVE_ITEM')
        family,data = item
        if family not in FAMILIES or not isinstance(data,bytes) or not 0 < len(data) <= MAX_DOCUMENT_BYTES:
            return fail('INVALID_ARCHIVE_ITEM')
        size += len(data)
        if size > MAX_ARCHIVE_BYTES:
            return fail('ARCHIVE_BYTE_LIMIT')
        groups[sha256(data).hexdigest()].append((family,data))
    reports = []
    for digest, entries in groups.items():
        if len({f for f,_ in entries}) != 1:
            reports.append(_failure('CONFLICTING_REGISTRY_FAMILY', digest))
        else:
            reports.append(preview_document(*entries[0]))
    return {'status': 'ARCHIVE_PREVIEW_COMPLETE', 'documents': reports,
            'input_documents': len(items), 'unique_documents': len(reports),
            'duplicate_byte_entries': len(items)-len(reports),
            'counts': dict(Counter(r['status'] for r in reports)),
            'write_authorized': False, 'import_ready': False}
