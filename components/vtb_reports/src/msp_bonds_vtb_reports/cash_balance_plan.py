"""Read-only proposals for report-native currency-total balance snapshots.

Only exact reconciled broker cash sections are eligible. The date is the
reported period end, not a fabricated timestamp. Planned and reported
outgoing balances are different kinds. No financial operation is deduplicated
by this adapter; it never creates an approval, mutates Sheets, or claims
portfolio completeness. Private proposals must not be exposed as tool output.
"""
from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal
import re
from .native_account_plan import BROKER, HEADER as ACCOUNT_HEADER, _native, _existing, plan_native_accounts
from .record_reconciliation import payload_hash, stable_key, Record, reconcile
from .row_draft import SCHEMA, summarize_drafts

TABLE = 'Остатки денег'
HEADER = SCHEMA[TABLE]
BUSINESS = HEADER[2:-5]
VERSION = 'broker-cash-balance-date-v1'
SCOPE = 'Итого по валюте (все рынки)'
KINDS = {'Исходящий итог по валюте': 'outgoing_total',
         'Плановый исходящий итог по валюте': 'planned_total'}
CURRENCY = re.compile(r'[A-Z]{3}\Z')
AMOUNT = re.compile(r'-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?\Z')
DIGEST = re.compile(r'[0-9a-f]{64}\Z')
KEY = re.compile(r'v1:[0-9a-f]{64}\Z')
MARKETS = ('Основной рынок', 'Срочный рынок', 'Внебирж. рынок')


def _decimal(value):
    if not isinstance(value, Decimal) or not value.is_finite():
        raise ValueError('EXACT_DECIMAL_REQUIRED')
    if abs(value.adjusted()) > 120 or len(value.as_tuple().digits) > 120:
        raise ValueError('AMOUNT_LIMIT')
    text = format(value, 'f')
    if len(text) > 128:
        raise ValueError('AMOUNT_LIMIT')
    if '.' in text:
        text = text.rstrip('0').rstrip('.')
    return '0' if value == 0 else text


def _numeric_text(value):
    """Normalize an observed Sheets number without using a binary float hash."""
    if type(value) not in (int,float):
        raise ValueError('SHEETS_NUMBER_REQUIRED')
    return _decimal(Decimal(str(value)))


def _numeric_safe(text):
    """Conservative 15-significant-digit, exact decimal round-trip gate."""
    d=Decimal(text)
    digits=len(text.lstrip('-').replace('.','').lstrip('0').rstrip('0')) if d != 0 else 1
    return digits<=15 and _numeric_text(float(text))==text


def _day(value):
    if not isinstance(value, str) or date.fromisoformat(value).isoformat() != value:
        raise ValueError('SOURCE_DATE_REQUIRED')
    return value


def _business(account, currency, day, kind, amount):
    if not isinstance(account, str) or not KEY.fullmatch(account):
        raise ValueError('ACCOUNT_KEY_REQUIRED')
    if not isinstance(currency, str) or not CURRENCY.fullmatch(currency) or kind not in KINDS:
        raise ValueError('CURRENCY_OR_KIND_INVALID')
    day = _day(day)
    cells = dict(zip(BUSINESS, (account, currency, day, SCOPE, kind, _decimal(amount), day)))
    scope = payload_hash({'currency': currency, 'report_period_end': day, 'scope': SCOPE, 'kind': kind})
    key = stable_key('cash_balance', account, BROKER, scope, VERSION)
    return key, payload_hash(cells), cells


def _stored(rows, allowed_accounts):
    out = []
    provenance = {}
    if not isinstance(rows, (list, tuple)) or len(rows) > 10000:
        raise ValueError('INVALID_CASH_SNAPSHOT')
    for i, raw in enumerate(rows, 2):
        if not isinstance(raw, (tuple, list)) or len(raw) > len(HEADER):
            raise ValueError('INVALID_CASH_SNAPSHOT_ROW')
        values = [None if v == '' else v for v in raw] + [None] * (len(HEADER)-len(raw))
        if all(v is None for v in values):
            continue
        if any(not isinstance(v,str) or v!=v.strip() or v.startswith('=') for i,v in enumerate(values) if i!=HEADER.index('Сумма')):
            raise ValueError('CASH_SNAPSHOT_NOT_CANONICAL_TEXT')
        c = dict(zip(HEADER, values))
        c['Сумма']=_numeric_text(c['Сумма'])
        if c['Ключ счёта'] not in allowed_accounts or not AMOUNT.fullmatch(c['Сумма']) or len(c['Сумма']) > 128 or not _numeric_safe(c['Сумма']):
            raise ValueError('CASH_SNAPSHOT_ACCOUNT_OR_AMOUNT')
        key, h, b = _business(c['Ключ счёта'], c['Валюта'], c['Дата и время среза'], c['Вид остатка'], Decimal(c['Сумма']))
        if any(c[k] != b[k] for k in BUSINESS) or c['Ключ записи'] != key or c['Хеш данных'] != h or c['Версия парсера'] != VERSION:
            raise ValueError('CASH_SNAPSHOT_KEY_HASH_OR_VERSION')
        if not DIGEST.fullmatch(c['SHA-256 отчёта']) or not c['Источник в отчёте']:
            raise ValueError('CASH_SNAPSHOT_PROVENANCE')
        _day(c['Дата импорта'])
        if c['Статус проверки'] != 'REPORTED_DATE_ONLY_VERIFIED':
            raise ValueError('CASH_SNAPSHOT_STATUS')
        out.append(Record(TABLE, key, h, f'existing:{i}'))
        provenance[key] = (c['SHA-256 отчёта'],c['Источник в отчёте'])
    return out,provenance


def plan_cash_balances(results, *, account_header, account_rows, cash_header, cash_rows, snapshots_complete=False):
    """Private proposal only; caller must attest both full tab snapshots.

    Equal-key different evidence, same-document multiplicity and any source
    review block the entire candidate group. Cash data is canonical decimal
    text in this draft contract (not a decision about final cell formatting).
    """
    def fail(reason):
        return {'status': 'CASH_BALANCE_PLAN_BLOCKED', 'reason': reason, 'proposals': [], 'write_authorized': False, 'import_ready': False}
    if snapshots_complete is not True or not isinstance(account_header,(list,tuple)) or not isinstance(cash_header,(list,tuple)) or tuple(account_header) != ACCOUNT_HEADER or tuple(cash_header) != HEADER:
        return fail('COMPLETE_EXACT_SNAPSHOTS_REQUIRED')
    try:
        summary = summarize_drafts(results, SCHEMA)
        if summary['status'] != 'DRAFT_SUMMARY_REVIEW_ONLY' or summary['blocked_documents']:
            return fail('INCOMPLETE_DRAFT_BATCH')
        accounts = plan_native_accounts(results, header=account_header, existing_rows=account_rows, snapshot_complete=True)
        if accounts['status'] != 'NATIVE_ACCOUNT_PROPOSAL_ONLY' or accounts['account_decisions'] != {'MATCH': len(results)}:
            return fail('NATIVE_ACCOUNT_MATCH_REQUIRED')
        account_keys = {r.key for r in _existing(account_rows)}
        broker_keys = set()
        for raw in account_rows:
            if len(raw) >= 5 and raw[4]:
                broker_keys.add(raw[0])
        existing,existing_provenance = _stored(cash_rows, broker_keys)
        groups = defaultdict(list); linked = Counter(); holds = Counter(); remaining = Counter(); other_reasons = defaultdict(Counter)
        for doc in results:
            meta = next(r for r in doc['rows'] if r['table'] == 'Счета')
            ns = meta['account_namespace']; ids = tuple(meta['native_account'])
            account, _ = _native(ns, ids)
            if account not in account_keys:
                return fail('NATIVE_ACCOUNT_MISSING')
            digest = doc['source_sha256']; period = meta['evidence']['period']
            if not DIGEST.fullmatch(digest):
                return fail('SOURCE_DIGEST_INVALID')
            for row in doc['rows']:
                tab = row['table']
                if tab == 'Счета':
                    continue
                linked[tab] += 1
                if tab != TABLE:
                    remaining[tab] += 1
                    other_reasons[tab].update(x for x in row['review_reasons'] if x not in ('ACCOUNT_SCOPE_NOT_APPROVED','BUSINESS_IDENTITY_NOT_APPROVED'))
                    continue
                c = row['cells']; e = row['evidence']; kind = c['Вид остатка']; field = KINDS[kind]
                if ns != BROKER or tuple(row['native_account']) != ids or c['Дата и время среза'] != period[1] or c['Дата актуальности'] != period[1] or c['Валюта'] != e['currency'] or c['Сумма'] != e[field] or c['Раздел учёта'] is not None:
                    return fail('CASH_SOURCE_PROJECTION_MISMATCH')
                locator = f"cash:row={e['source_row']}:{field}"
                if type(e['source_row']) is not int or e['source_row'] <= 0 or c['Источник в отчёте'] != locator or row['observation_id'] != payload_hash({'document':digest,'table':TABLE,'locator':locator}):
                    return fail('CASH_SOURCE_LOCATOR_MISMATCH')
                # Independently recheck currency aggregate arithmetic; keep
                # market breakdown and source review evidence out of the key.
                incoming = e['incoming_by_market']; outgoing = e['outgoing_by_market']
                if set(incoming) != set(MARKETS) or set(outgoing) != set(MARKETS):
                    return fail('CASH_MARKET_SCOPE_MISMATCH')
                for v in [*incoming.values(), *outgoing.values(), e['incoming_total'], e['change'], e['outgoing_total'], e['planned_total']]:
                    _decimal(v)
                if sum(incoming.values()) != e['incoming_total'] or sum(outgoing.values()) != e['outgoing_total'] or e['incoming_total'] + e['change'] != e['outgoing_total']:
                    return fail('CASH_BALANCE_ARITHMETIC_MISMATCH')
                key,h,b = _business(account,c['Валюта'],period[1],kind,c['Сумма'])
                # Outgoing components are relevant to the outgoing snapshot;
                # incoming/change depend on report period start and are not
                # snapshot identity. No market decomposition of planned total.
                evidence_hash = payload_hash({'outgoing_by_market': outgoing}) if field == 'outgoing_total' else h
                cells = dict.fromkeys(HEADER); cells.update(b)
                cells.update({'Ключ записи':key,'Хеш данных':h,'SHA-256 отчёта':digest,'Источник в отчёте':locator,'Версия парсера':VERSION,'Статус проверки':'REPORTED_DATE_ONLY_APPROVAL_REQUIRED'})
                groups[key].append((Record(TABLE,key,h,row['observation_id']),cells,evidence_hash,'SOURCE_SECTION_REVIEW' in row['review_reasons']))
        if any(r.key not in groups for r in existing):
            return fail('CASH_EXISTING_KEY_OUTSIDE_VERIFIED_ARCHIVE')
        for key,ref in existing_provenance.items():
            if ref not in {(x[1]['SHA-256 отчёта'],x[1]['Источник в отчёте']) for x in groups[key]}:
                return fail('CASH_EXISTING_PROVENANCE_UNVERIFIED')
        candidates=[]; by_ref={}; sources={}; review=[]; audit=[]
        for key, items in sorted(groups.items()):
            if any(x[3] for x in items):
                reason='SOURCE_SECTION_REVIEW'
            elif any(not _numeric_safe(x[1]['Сумма']) for x in items):
                reason='SHEETS_NUMERIC_PRECISION_REVIEW'
            elif len({x[1]['SHA-256 отчёта'] for x in items}) != len(items):
                reason='SAME_DOCUMENT_MULTIPLICITY'
            elif len({(x[0].data_hash,x[2]) for x in items}) != 1:
                reason='SNAPSHOT_VALUE_OR_SCOPE_CONFLICT'
            else:
                reason=None
            if reason:
                holds[reason]+=len(items)
                review.extend({'source_ref':x[0].source_ref,'reason':reason} for x in items)
                audit.extend({'key':key,'sha256':x[1]['SHA-256 отчёта'],'locator':x[1]['Источник в отчёте'],'action':'REVIEW','reason':reason} for x in items)
                continue
            items.sort(key=lambda x:(x[1]['SHA-256 отчёта'],x[0].source_ref))
            sources[key]=tuple((x[1]['SHA-256 отчёта'],x[1]['Источник в отчёте']) for x in items)
            for record,cells,_,_ in items:
                candidates.append(record); by_ref[record.source_ref]=cells
        plan = reconcile(existing, candidates)
        if plan.blocked:
            return fail('CASH_EXISTING_SNAPSHOT_INVALID')
        proposals=[]; decisions=Counter()
        for decision in plan.decisions:
            decisions[decision.action]+=1
            c=by_ref[decision.source_ref]
            audit.append({'key':c['Ключ записи'],'sha256':c['SHA-256 отчёта'],'locator':c['Источник в отчёте'],'action':decision.action,'reason':decision.reason})
            if decision.action=='ADD':
                c=by_ref[decision.source_ref]
                proposals.append({'cells':c,'source_observations':sources[c['Ключ записи']]})
            elif decision.action!='MATCH':
                holds[decision.reason]+=1
                review.append({'source_ref':decision.source_ref,'reason':decision.reason})
        return {'status':'CASH_BALANCE_PROPOSAL_ONLY','proposals':proposals,'review':review,'audit':sorted(audit,key=lambda x:(x['sha256'],x['locator'],x['key'])),'decisions':dict(decisions),'review_reasons':dict(holds),'native_source_account_verified_observations':dict(linked),'other_observations_review':dict(remaining),'other_review_reasons':{k:dict(v) for k,v in other_reasons.items()},'source_documents':len(results),'snapshot_granularity':'REPORTED_PERIOD_END_DATE_ONLY','alias_approved':False,'write_authorized':False,'import_ready':False,'local_approval_required':True}
    except (ValueError,TypeError,KeyError,AttributeError,ArithmeticError,StopIteration):
        return fail('INVALID_CASH_BALANCE_EVIDENCE_OR_SNAPSHOT')


def summarize_cash_plan(plan):
    return {k:v for k,v in plan.items() if k not in ('proposals','review','audit')} | {'proposed_rows':len(plan.get('proposals',())), 'review_observations':len(plan.get('review',()))}
