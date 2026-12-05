"""Private in-memory projection into existing portfolio sheet columns.

Draft observations are not business records, not an approved write plan, and
must never be appended to Sheets. Preserve the native account namespace and
all source evidence outside the projected cells. Business keys, data hashes
and import date deliberately remain blank pending independent verification.
"""
from collections import Counter
from copy import deepcopy
from hashlib import sha256
from decimal import Decimal
from .broker_cash import parse_broker_cash
from .broker_securities import parse_broker_securities
from .broker_trades import parse_broker_trades
from .depot_statement import parse_depot_statement
from .payout_pdf import parse_payout_pdf
from .record_reconciliation import payload_hash

VERSION='draft-v1'
MAX_DOCUMENTS=1000
MAX_BYTES=32*1024*1024
MAX_ROWS=250000
PREFIX=('Ключ записи','Хеш данных')
SUFFIX=('SHA-256 отчёта','Источник в отчёте','Версия парсера','Дата импорта','Статус проверки')
SCHEMA={
 'Счета': PREFIX+('Брокер','ID счёта','ID субсчёта','Тип счёта','Раздел учёта','Наименование счёта','Статус счёта')+SUFFIX,
 'Облигации': PREFIX+('ISIN','Код бумаги у брокера','Наименование выпуска','Эмитент','ИНН эмитента','Регистрационный номер','Валюта номинала','Номинал','Дата актуальности')+SUFFIX,
 'Сделки': PREFIX+('Ключ счёта','ID сделки','ID поручения','ISIN','Дата и время сделки','Дата расчётов','Режим торгов','Вид операции','Количество','Цена','Единица цены','Валюта','Сумма без НКД','НКД','Комиссия','Сумма расчёта','ID связанной операции')+SUFFIX,
 'Движение денег': PREFIX+('Ключ счёта','ID операции','Дата и время операции','Дата расчётов','Валюта','Вид операции','Сумма со знаком','ISIN','ID связанной операции','Основание операции')+SUFFIX,
 'Движение бумаг': PREFIX+('Ключ счёта','ID операции депо','Дата и время операции','Дата расчётов','ISIN','Раздел учёта','Вид операции','Количество со знаком','ID связанной операции','Основание операции')+SUFFIX,
 'Выплаты': PREFIX+('Ключ счёта','ID выплаты','ID корпоративного действия','ISIN','Вид выплаты','Дата выплаты','Дата зачисления','Количество бумаг','Валюта','Сумма начисления','Налог','Сумма зачисления','ID связанной денежной операции')+SUFFIX,
 'Остатки бумаг': PREFIX+('Ключ счёта','ISIN','Дата и время среза','Раздел учёта','Вид остатка','Количество','Дата актуальности')+SUFFIX,
 'Остатки денег': PREFIX+('Ключ счёта','Валюта','Дата и время среза','Раздел учёта','Вид остатка','Сумма','Дата актуальности')+SUFFIX,
}
REVIEW_STATUSES={'CASH_RECONCILED_AT_CENT_WITH_RAW_REVIEW','SECURITIES_QUANTITIES_RECONCILED_WITH_SCOPE_REVIEW','PAYOUT_TOTALS_RECONCILED_WITH_UNIT_REVIEW'}


def schema_matches(headers):
    """Require exact column order, no missing/extra target tables."""
    return isinstance(headers,dict) and set(headers)==set(SCHEMA) and all(isinstance(headers[k],(list,tuple)) and tuple(headers[k])==v for k,v in SCHEMA.items())


def _position(row):
    if 'source_observations' in row:
        refs=row['source_observations']
        if not refs:raise ValueError('MISSING_SOURCE')
        if any(not isinstance(x.get('section'),str) or type(x.get('row')) is not int or x['row']<=0 for x in refs):raise ValueError('INVALID_SOURCE')
        return ';'.join(f"{x['section']}:row={x['row']}" for x in refs)
    if 'source_page' in row:
        page,table,n=row['source_page'],row['source_table'],row.get('source_table_row',row.get('source_row'))
        if any(type(x) is not int or x<=0 for x in (page,table,n)):raise ValueError('INVALID_SOURCE')
        return f'page={page};table={table};row={n}'
    n=row.get('source_row')
    if type(n) is not int or n<=0:raise ValueError('INVALID_SOURCE')
    return f'row={n}'


def _draft(table,section,digest,account,source,variant,values,evidence,reasons):
    cols=SCHEMA[table]
    if not set(values)<=set(cols[2:-5]):raise ValueError('INVALID_TARGET_FIELD')
    if 'Ключ счёта' in values:raise ValueError('UNPROVEN_ACCOUNT_KEY')
    if not all(v is None or isinstance(v,(str,Decimal,int)) and not isinstance(v,bool) for v in values.values()):raise ValueError('UNSUPPORTED_CELL')
    if any(isinstance(v,Decimal) and not v.is_finite() for v in values.values()):raise ValueError('INVALID_NUMBER')
    locator=f'{section}:{source}:{variant}'
    # Source occurrence ID is deliberately distinct from a stable event key.
    ref=payload_hash({'document':digest,'table':table,'locator':locator})
    cells={k:None for k in cols};cells.update(values)
    cells.update({'SHA-256 отчёта':digest,'Источник в отчёте':locator,'Версия парсера':VERSION,'Статус проверки':'DRAFT_REVIEW_REQUIRED'})
    return {'table':table,'observation_id':ref,'account_namespace':account[0],
            'native_account':account[1:],'cells':cells,'evidence':deepcopy(evidence),
            'review_reasons':sorted(set(reasons)|{'BUSINESS_IDENTITY_NOT_APPROVED','ACCOUNT_SCOPE_NOT_APPROVED'}),
            'write_authorized':False}


def draft_document(family,data):
    """Parse one document into private drafts; unknown data remains None.

    This is not a ledger. No I/O except parser reads of the supplied bytes.
    Existing Google sheet contents are not read and no ADD action is produced.
    """
    def fail(reason):return {'status':'DRAFT_BLOCKED','reason':reason,'rows':[],'write_authorized':False,'import_ready':False}
    if not isinstance(data,bytes) or not 0<len(data)<=MAX_BYTES:return fail('INVALID_BYTES')
    digest=sha256(data).hexdigest();rows=[];issues=[];accounts=set();informational_evidence=[]
    specs={
        'broker':(('cash',parse_broker_cash,('CASH_SECTIONS_RECONCILED','CASH_RECONCILED_AT_CENT_WITH_RAW_REVIEW')),('securities',parse_broker_securities,('SECURITIES_QUANTITIES_RECONCILED','SECURITIES_QUANTITIES_RECONCILED_WITH_SCOPE_REVIEW')),('ordinary_trades',parse_broker_trades,('TRADE_OBSERVATIONS_RECONCILED','TRADES_NOT_REPORTED'))),
        'depot':(('depot',parse_depot_statement,('PARSED_RECONCILED',)),),
        'payout':(('payout',parse_payout_pdf,('PAYOUT_TOTALS_RECONCILED','PAYOUT_TOTALS_RECONCILED_WITH_UNIT_REVIEW')),),
    }
    if family not in specs:return fail('UNKNOWN_FAMILY')
    try:
        for section,parser,accepted in specs[family]:
            r=parser(data)
            if r.get('write_authorized') is not False:return fail('PARSER_CONTRACT')
            if r.get('status')=='NEEDS_REVIEW':issues.append(section+':SECTION_BLOCKED');continue
            if r.get('status') not in accepted or r.get('source_sha256')!=digest:return fail('PARSER_CONTRACT')
            if family=='broker':account=('VTB_BROKER_AGREEMENT_SUBACCOUNT',r['broker_agreement'],r['broker_subaccount']);period=(r['period_start'],r['period_end'])
            else:account=('VTB_DEPOT_ACCOUNT',r['depot_account']);period=(r.get('period_start'),r.get('period_end') or r.get('as_of_date'))
            if any(not isinstance(x,str) or not x or x!=x.strip() for x in account):return fail('INVALID_ACCOUNT')
            accounts.add((account,period))
            reasons={'SOURCE_SECTION_REVIEW'} if r['status'] in REVIEW_STATUSES else set()
            if reasons:issues.append(section+':SOURCE_SECTION_REVIEW')
            def add(table,record,variant,values,extra=()):
                rows.append(_draft(table,section,digest,account,_position(record),variant,values,record,reasons|set(extra)))
                if len(rows)>MAX_ROWS:raise ValueError('ROW_LIMIT')
            if section=='cash':
                for info in r.get('informational_movements',[]):
                    if info.get('cash_effect')!='INFORMATIONAL_NOT_SEPARATE_CASH_POSTING':return fail('INVALID_INFORMATIONAL_MOVEMENT')
                    informational_evidence.append({'source_sha256':digest,'native_account':account,'source':_position(info),'evidence':deepcopy(info)})
                for x in r['balances']:
                    for field,kind in [('outgoing_total','Исходящий итог по валюте'),('planned_total','Плановый исходящий итог по валюте')]:
                        add('Остатки денег',x,field,{'Валюта':x['currency'],'Дата и время среза':r['period_end'],'Вид остатка':kind,'Сумма':x[field],'Дата актуальности':r['period_end']},('DATE_ONLY','MARKET_COMPONENTS_RETAINED_IN_EVIDENCE'))
                for x in r['movements']:
                    add('Движение денег',x,'movement',{'Дата и время операции':x['date'],'Валюта':x['currency'],'Вид операции':x['operation_type'],'Сумма со знаком':x['amount'],'Основание операции':x.get('comment')},('MISSING_OPERATION_ID','DATE_ONLY','MARKET_NOT_PROJECTED'))
            elif section=='securities':
                for x in r['balances']:
                    for field,kind in [('outgoing','Исходящий'),('planned','Плановый исходящий')]:
                        add('Остатки бумаг',x,field,{'ISIN':x['isin'],'Дата и время среза':r['period_end'],'Вид остатка':kind,'Количество':x[field],'Дата актуальности':r['period_end']},('DATE_ONLY','VENUE_NOT_MAPPED','INSTRUMENT_SCOPE_NOT_VERIFIED'))
                for x in r['movements']:
                    add('Движение бумаг',x,'movement',{'Дата и время операции':x['date'],'ISIN':x['isin'],'Вид операции':x['operation_type'],'Количество со знаком':x['quantity'],'Основание операции':x.get('comment')},('MISSING_OPERATION_ID','DATE_ONLY','VENUE_NOT_MAPPED','INSTRUMENT_SCOPE_NOT_VERIFIED'))
            elif section=='ordinary_trades':
                for x in r['trades']:
                    # No inference of actual settlement, price units, exchange
                    # regime, all-in commission or cash settlement from plans.
                    currency=x['settlement_currency'] if x['settlement_currency']==x['price_currency'] else None
                    add('Сделки',x,'trade',{'ID сделки':x['broker_trade_id'],'ID поручения':x['order_id'],'ISIN':x['isin'],'Дата и время сделки':x['trade_time'],'Вид операции':x['side'],'Количество':x['quantity'],'Цена':x['price'],'Валюта':currency,'НКД':x['accrued']},('TRADE_ID_SCOPE_NOT_PROVEN','TIMEZONE_UNKNOWN','PLANNED_DATES_NOT_ACTUAL','TRADE_AMOUNT_AND_FEES_REQUIRE_MAPPING','INSTRUMENT_SCOPE_NOT_VERIFIED'))
            elif section=='depot':
                for x in r['positions']:
                    add('Остатки бумаг',x,'depot_balance',{'ISIN':x['isin'],'Дата и время среза':r['as_of_date'],'Раздел учёта':x['section'],'Вид остатка':'На конец операционного дня','Количество':x['quantity'],'Дата актуальности':r['as_of_date']},('DATE_ONLY','STORAGE_SCOPE_NOT_PROJECTED','INSTRUMENT_SCOPE_NOT_VERIFIED'))
                    if x['instrument_type']=='Облигации':
                        # Source footnote says original nominal. Do not equate it
                        # to a current outstanding principal after amortization.
                        add('Облигации',x,'instrument',{'ISIN':x['isin'],'Код бумаги у брокера':x['broker_code'],'Наименование выпуска':x['name'],'Эмитент':x['issuer'],'Регистрационный номер':x['registration'] or None,'Валюта номинала':x['currency'] or None,'Дата актуальности':r['as_of_date']},('CORPORATE_BOND_SCOPE_NOT_VERIFIED','NOMINAL_BASIS_NOT_VERIFIED'))
            elif section=='payout':
                for x in r['payments']:
                    add('Выплаты',x,'payment',{'ID корпоративного действия':x['corporate_action_id'],'ISIN':x['isin'],'Вид выплаты':x['payment_type'],'Дата выплаты':x['payment_date'],'Количество бумаг':x['quantity'],'Валюта':x['gross_currency'],'Сумма начисления':x['gross_amount'],'Налог':x['bank_tax_withheld_rub']},('PAYOUT_ID_NOT_PROVEN','REPORTED_PAID_NOT_CONFIRMED_CREDIT','INSTRUMENT_SCOPE_NOT_VERIFIED'))
        if len(accounts)>1:return fail('INCONSISTENT_NATIVE_ACCOUNT_OR_PERIOD')
        if accounts:
            account,period=next(iter(accounts))
            values={'Брокер':'ВТБ','ID счёта':account[1],'Тип счёта':'Счёт депо' if family!='broker' else None}
            if family=='broker':values['ID субсчёта']=account[2]
            rows.append(_draft('Счета','metadata',digest,account,'report_metadata','native_account',values,{'source_namespace':account[0],'native_ids':account[1:],'period':period}, {'NATIVE_ACCOUNT_NOT_ALIAS'}))
        if len({x['observation_id'] for x in rows})!=len(rows):return fail('DUPLICATE_SOURCE_OCCURRENCE')
        return {'status':'DRAFT_REVIEW_ONLY','rows':rows,'counts':dict(Counter(x['table'] for x in rows)),
                'issues':issues,'informational_evidence':informational_evidence,'source_sha256':digest,'write_authorized':False,'import_ready':False}
    except (ValueError,TypeError,KeyError,AttributeError,ArithmeticError):return fail('INVALID_PARSER_OUTPUT')


def summarize_drafts(results,headers):
    """Aggregate private draft counts only; no rows, amounts or account IDs."""
    def fail(reason):return {'status':'DRAFT_SUMMARY_BLOCKED','reason':reason,'write_authorized':False,'import_ready':False}
    if not schema_matches(headers):return fail('SCHEMA_MISMATCH')
    if not isinstance(results,(list,tuple)) or not 0<len(results)<=MAX_DOCUMENTS:return fail('DOCUMENT_LIMIT')
    seen=set();docs=set();counts=Counter();reasons=Counter();blocked=0;info_count=0
    try:
        for r in results:
            if r.get('write_authorized') is not False or r.get('import_ready') is not False:return fail('INVALID_DRAFT_CONTRACT')
            if r.get('status')=='DRAFT_BLOCKED':blocked+=1;continue
            if r.get('status')!='DRAFT_REVIEW_ONLY':return fail('INVALID_DRAFT_STATUS')
            digest=r['source_sha256']
            if digest in docs:return fail('DUPLICATE_DOCUMENT_DRAFT')
            docs.add(digest)
            info_count+=len(r.get('informational_evidence',[]))
            for row in r['rows']:
                tab=row['table'];cells=row['cells'];ref=row['observation_id']
                if ref in seen or tuple(cells)!=SCHEMA[tab] or row.get('write_authorized') is not False or cells['SHA-256 отчёта']!=digest or any(cells.get(k) is not None for k in ('Ключ записи','Хеш данных','Ключ счёта','Дата импорта')):return fail('INVALID_DRAFT_ROW')
                seen.add(ref);counts[tab]+=1;reasons.update(row['review_reasons'])
                if len(seen)>MAX_ROWS:return fail('ROW_LIMIT')
        return {'status':'DRAFT_SUMMARY_REVIEW_ONLY','documents':len(docs),'blocked_documents':blocked,'counts':dict(counts),'review_reasons':dict(reasons),'total_rows':sum(counts.values()),'informational_observations':info_count,'business_records_approved':0,'write_authorized':False,'import_ready':False}
    except (ValueError,TypeError,KeyError,AttributeError):return fail('INVALID_DRAFT_CONTRACT')
