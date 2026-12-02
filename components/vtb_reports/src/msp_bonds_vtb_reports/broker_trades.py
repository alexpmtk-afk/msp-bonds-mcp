"""Read-only ordinary securities trades. Group exact observations within one report only."""
from collections import defaultdict
from datetime import datetime, timedelta
from decimal import Decimal, localcontext, ROUND_HALF_EVEN
from hashlib import sha256
import re
from .broker_cash import read_rows, exact_header, decimal, excel_date, require, Review
from .broker_securities import BALANCE, INSTRUMENT, FOOTER, single, instrument_id, report_metadata

TITLES={
    'Заключенные в отчетном периоде сделки с ценными бумагами':'CONCLUDED',
    'Завершенные в отчетном периоде сделки с ценными бумагами (обязательства прекращены)':'COMPLETED',
    'Незавершенные в отчетном периоде сделки с ценными бумагами (обязательства не исполнены)':'UNCOMPLETED',
}
OTHER_TITLES={
    'Сделки с Производными финансовыми инструментами в отчетном периоде',
    'Заключенные в отчетном периоде сделки по переносу открытой позиции Клиента (включая незавершенные сделки)',
    'Завершенные в отчетном периоде сделки по переносу открытой позиции Клиента',
    'Заключенные в отчетном периоде сделки с иностранной валютой',
    'Завершенные в отчетном периоде сделки с иностранной валютой (обязательства прекращены)',
    'Незавершенные в отчетном периоде сделки с иностранной валютой (обязательства не исполнены)',
}
HEADER=(INSTRUMENT,'Дата и время заключения сделки','Вид сделки','Количество (шт.)','Валюта цены (номинала для облигаций)','Цена (% для облигаций)','Валюта расчётов','Сумма сделки в валюте расчётов (с учётом НКД для облигаций)','НКД по сделке в валюте расчётов','Комиссия Банка за расчёт по сделке','Комиссия Банка за заключение сделки','Плановая дата поставки','Плановая дата оплаты','№ заявки','№ сделки','№ сделки у организатора торгов','НПР2 до сделки','Контрагент','ИНН контрагента','Место заключения сделки','Ставка РЕПО','Комментарий')
FIELDS=('source_instrument','timestamp_serial','side','quantity','price_currency','price','settlement_currency','amount_including_accrued','accrued','settlement_fee','trade_fee','planned_delivery','planned_payment','order_id','broker_trade_id','exchange_trade_id','margin_ratio_raw','counterparty','counterparty_tax_id','venue','repo_rate','comment')
REQUIRED={0,1,2,3,4,5,6,7,8,11,12,13,14,17,19}

def timestamp(value):
    d=decimal(value);require(367<=d<100001,'INVALID_TRADE_TIME')
    # Retain exact serial. Python datetime rounds only its display to microseconds.
    us=int((d*Decimal(86400000000)).to_integral_value(rounding=ROUND_HALF_EVEN))
    dt=datetime(1899,12,30)+timedelta(microseconds=us)
    require(dt.date()==excel_date(str(int(d))),'TRADE_TIME_ROUNDING_DAY_CHANGE')
    return d,dt

def parse_rows(rows,digest):
    anchor=[i for i,(_,r,_) in enumerate(rows) if single(r)==BALANCE];require(len(anchor)==1,'MISSING_OR_DUPLICATE_BALANCE_ANCHOR')
    start,end,account,subaccount=report_metadata(rows[:anchor[0]])
    sections={}
    for i,(_,r,_) in enumerate(rows):
        label=single(r)
        if label in TITLES:
            require(i>anchor[0] and label not in sections,'DUPLICATE_OR_MISPLACED_TRADE_SECTION');sections[label]=i
        elif label and re.match(r'^(Заключенные|Завершенные|Незавершенные) в отчетном периоде сделки с ценными бумагами',label):
            raise Review('UNKNOWN_TRADE_SECTION_TITLE')
    known_headers={i+1 for i in sections.values()}
    for i,(_,r,_) in enumerate(rows):
        if {INSTRUMENT,'№ сделки','Дата и время заключения сделки'}<=set(r.values()):
            require(i in known_headers,'ORPHAN_TRADE_HEADER')
    notices=[single(r) for _,r,_ in rows if single(r) and single(r).startswith(FOOTER)]
    require(len(notices)==1,'MISSING_OR_DUPLICATE_COVERAGE_NOTICE')
    require(all(t in notices[0] for t in TITLES),'INCOMPLETE_TRADE_COVERAGE_NOTICE')
    if not sections:
        return {'status':'TRADES_NOT_REPORTED','source_sha256':digest,'source_sheet':'brokerage_report','period_start':start.isoformat(),'period_end':end.isoformat(),'broker_agreement':account,'broker_subaccount':subaccount,'trades':[],'observations':0,'scope_status':'ORDINARY_SECURITIES_ONLY_OTHER_SECTIONS_NOT_PARSED','write_authorized':False}
    groups=defaultdict(list);observations=0
    for label,i in sections.items():
        mode=TITLES[label]
        clean={c:re.sub(r'(?<=НПР2 до сделки) [23]$','',v) for c,v in rows[i+1][1].items()}
        cols=exact_header(clean,HEADER);seen=set();boundary=False;section_rows=0
        for rn,r,dates in rows[i+2:]:
            if not r:continue
            v=single(r)
            if v in TITLES or v in OTHER_TITLES or (v is not None and v.startswith(FOOTER)):
                boundary=True;break
            require({cols[j] for j in REQUIRED}<=set(r)<=set(cols),'UNKNOWN_TRADE_ROW')
            require({cols[j] for j in (1,11,12)}<=dates,'INVALID_TRADE_DATE_STYLE')
            raw={f:r.get(c) for f,c in zip(FIELDS,cols)};code=instrument_id(raw['source_instrument'])
            serial,dt=timestamp(raw['timestamp_serial']);require(dt.date()<=end and (mode!='CONCLUDED' or dt.date()>=start),'TRADE_OUTSIDE_PERIOD')
            delivery=excel_date(raw['planned_delivery']);payment=excel_date(raw['planned_payment']);require(delivery>=dt.date() and payment>=dt.date(),'INVALID_PLANNED_DATE')
            require(raw['side'] in ('Покупка','Продажа'),'UNSUPPORTED_TRADE_SIDE')
            require(re.fullmatch(r'[BS]\d{1,32}',raw['broker_trade_id']) and raw['broker_trade_id'][0]==('B' if raw['side']=='Покупка' else 'S'),'INVALID_BROKER_TRADE_ID')
            require(re.fullmatch(r'\d{1,32}',raw['order_id']) and (raw['exchange_trade_id'] is None or re.fullmatch(r'\d{1,32}',raw['exchange_trade_id'])),'INVALID_ORDER_OR_EXCHANGE_ID')
            require(all(re.fullmatch('[A-Z]{3}',raw[k]) for k in ('price_currency','settlement_currency')),'INVALID_TRADE_CURRENCY')
            payload=dict(raw)
            for k in ('quantity','price','amount_including_accrued','accrued','settlement_fee','trade_fee','repo_rate'):
                payload[k]=decimal(raw[k]) if raw[k] is not None else None
            require(payload['quantity']>0 and payload['price']>=0 and payload['amount_including_accrued']>=0,'INVALID_TRADE_QUANTITY_OR_PRICE')
            # Never turn plan dates into actual settlement dates or infer a time zone.
            payload.update(isin=code,timestamp_serial=serial,trade_time=dt.isoformat(sep=' '),time_basis='EXCEL_SERIAL_NO_TIMEZONE',planned_delivery=delivery.isoformat(),planned_payment=payment.isoformat())
            trade_id=raw['broker_trade_id'];require(trade_id not in seen,'DUPLICATE_TRADE_WITHIN_SECTION');seen.add(trade_id)
            groups[trade_id].append((mode,rn,payload));section_rows+=1;observations+=1
        require(boundary and section_rows,'INCOMPLETE_TRADE_SECTION')
    trades=[]
    for g in groups.values():
        modes={x[0] for x in g};require(not {'COMPLETED','UNCOMPLETED'}<=modes,'CONFLICTING_TRADE_STATE')
        require(all(x[2]==g[0][2] for x in g),'TRADE_PAYLOAD_CONFLICT')
        # Equality is only an intra-report observation match, not a proven
        # cross-period key or permission to write a financial record.
        trades.append(dict(g[0][2],source_observations=[{'section':mode,'row':rn} for mode,rn,_ in g],reported_states=sorted(modes),identity_status='WITHIN_REPORT_MATCH_ONLY'))
    return {'status':'TRADE_OBSERVATIONS_RECONCILED','source_sha256':digest,'source_sheet':'brokerage_report','period_start':start.isoformat(),'period_end':end.isoformat(),'broker_agreement':account,'broker_subaccount':subaccount,'trades':trades,'observations':observations,'scope_status':'ORDINARY_SECURITIES_ONLY_OTHER_SECTIONS_NOT_PARSED','write_authorized':False}

def parse_broker_trades(data):
    try:
        with localcontext() as ctx:
            ctx.prec=160
            return parse_rows(read_rows(data),sha256(data).hexdigest())
    except Review as e:return {'status':'NEEDS_REVIEW','reason':str(e),'trades':[],'observations':0,'write_authorized':False}
    except Exception:return {'status':'NEEDS_REVIEW','reason':'INVALID_OR_UNSUPPORTED_WORKBOOK','trades':[],'observations':0,'write_authorized':False}
