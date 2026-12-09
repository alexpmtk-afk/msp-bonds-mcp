"""VTB securities quantities and movements, read only. No account aliases or writes."""
from collections import defaultdict
from datetime import datetime
from decimal import Decimal, localcontext
from hashlib import sha256
import re
from .broker_cash import read_rows, exact_header, decimal, excel_date, require, Review

BALANCE='Отчёт об остатках ценных бумаг'
MOVEMENT='Движение ценных бумаг'
INSTRUMENT='Наименование ценной бумаги, № гос. регистрации, ISIN'
BALANCE_HEADER=(INSTRUMENT,'Площадка','Входящий остаток (шт)','Изменение за период','Исходящий остаток (шт)','Плановый исходящий остаток (шт)','Валюта цены (номинала для облигаций)','Цена (% для облигаций)','Номинал','НКД в валюте номинала (на конец периода)','Дата выплаты купонного дохода / Дата погашения','Ставка купона','Оценка исходящего остатка (с учетом НКД, в валюте номинала)','Оценка исходящего остатка (с учетом НКД, руб)','Оценка планового исходящего остатка (с учетом НКД, руб)')
MOVEMENT_HEADER=(INSTRUMENT,'Площадка/Неторговый раздел счета депо','Дата операции','Количество (шт.)','Тип операции','Комментарий')
TYPES={'ОБЛИГАЦИЯ','ЕВРООБЛИГАЦИЯ','АКЦИЯ','Депозитарная расписка'}
FOOTER='В случае отсутствия в отчетном периоде операций и/или сведений для включения в Разделы:'
OTHER_SECTIONS={'Открытые позиции по Производным финансовым инструментам','Обязательства и требования по незавершенным сделкам','Заключенные в отчетном периоде сделки с ценными бумагами','Завершенные в отчетном периоде сделки с ценными бумагами (обязательства прекращены)','Незавершенные в отчетном периоде сделки с ценными бумагами (обязательства не исполнены)'}
MARGIN_ROWS={'Итоговая величина ГО для удержания открытых позиций','Свободный остаток денежных средств'}

def single(r):
    return next(iter(r.values())) if len(r)==1 else None

def instrument_id(s):
    # The source provides a comma-separated display label; only the final ISIN
    # is interpreted. Do not infer identity from issuer names or registration.
    m=re.search(r',\s*([A-Z]{2}[A-Z0-9]{9}[0-9])$',s)
    require(m,'MISSING_ISIN'); code=m[1]
    digits=''.join(str(ord(c)-55) if c.isalpha() else c for c in code)
    require(sum(sum(map(int,str(int(c)*(1+i%2)))) for i,c in enumerate(reversed(digits)))%10==0,'INVALID_ISIN')
    return code

def report_metadata(rows):
    titles=[v for _,r,_ in rows for v in r.values() if v.startswith('Отчет Банка ВТБ (ПАО) за период с ')]
    require(len(titles)==1,'MISSING_REPORT_PERIOD')
    m=re.fullmatch(r'Отчет Банка ВТБ \(ПАО\) за период с (\d{2}\.\d{2}\.\d{4}) по (\d{2}\.\d{2}\.\d{4}) о сделках, операциях и состоянии счетов Клиента в рамках Регламента оказания услуг на финансовых рынках',titles[0]);require(m,'UNKNOWN_REPORT_TITLE')
    start,end=[datetime.strptime(v,'%d.%m.%Y').date() for v in m.groups()];require(start<=end,'INVALID_PERIOD')
    def meta(label):
        found=[]
        for _,r,_ in rows:
            vals=[v for _,v in sorted(r.items())]
            if not vals or vals[0]!=label:continue
            require(len(vals)==2 or (label=='№ субсчета:' and len(vals)==4 and re.fullmatch(r'Доступно к зачислению на ИИС, руб \(на \d{2}\.\d{2}\.\d{4}\)',vals[2])),'UNKNOWN_ACCOUNT_METADATA');found.append(vals[1])
        require(len(found)==1 and found[0],'MISSING_ACCOUNT_METADATA');return found[0]
    return start,end,meta('№ и дата Соглашения'),meta('№ субсчета:')

def header(row,labels):
    # Only the two observed NKD footnote markers vary; exact labels otherwise.
    clean={c:re.sub(r'(?<=НКД в валюте номинала \(на конец периода\))[12]$','',v) for c,v in row.items()}
    return exact_header(clean,labels)

def section_indices(rows):
    found={}
    for i,(_,r,_) in enumerate(rows):
        label=single(r)
        if label in (BALANCE,MOVEMENT):
            require(label not in found,'DUPLICATE_SECTION');found[label]=i
    return found

def trailing_boundary(r):
    label=single(r)
    return (label in OTHER_SECTIONS or (label is not None and label.startswith(FOOTER)) or (len(r)==2 and any(v in MARGIN_ROWS for v in r.values())))

def parse_rows(rows,digest):
    sections=section_indices(rows);require(BALANCE in sections,'MISSING_BALANCE_SECTION')
    a=sections[BALANCE];b=sections.get(MOVEMENT)
    require(b is None or b>a+1,'SECTION_ORDER')
    start,end,account,subaccount=report_metadata(rows[:a])
    bc=header(rows[a+1][1],BALANCE_HEADER);balances=[];movements=[];by_key=defaultdict(list);groups=set();kind=None;total_seen=False;after_total=a+2
    for i in range(a+2,len(rows)):
        rn,r,_=rows[i]
        if not r:continue
        label=single(r)
        if label in TYPES:
            require(not total_seen and label not in groups,'DUPLICATE_INSTRUMENT_GROUP');groups.add(label);kind=label;continue
        if r.get(bc[0])=='ИТОГО:':
            require(set(r)=={bc[0],bc[-2],bc[-1]} and balances,'INVALID_VALUATION_TOTAL');decimal(r[bc[-2]]);decimal(r[bc[-1]]);total_seen=True;after_total=i+1;break
        require(kind and set(bc[:6])<=set(r)<=set(bc),'UNKNOWN_BALANCE_ROW')
        code=instrument_id(r[bc[0]]);venue=r[bc[1]];key=(code,venue)
        require(not any(x['source_instrument']==r[bc[0]] for x in by_key[key]),'DUPLICATE_BALANCE_KEY')
        incoming,change,outgoing,planned=[decimal(r[c]) for c in bc[2:6]]
        require(incoming+change==outgoing,'BALANCE_QUANTITY_MISMATCH')
        entry={'isin':code,'source_instrument':r[bc[0]],'instrument_type':kind,'venue':venue,'incoming':incoming,'change':change,'outgoing':outgoing,'planned':planned,'source_row':rn,'valuation_fields_raw':{label:r.get(col) for label,col in zip(BALANCE_HEADER[6:],bc[6:])}}
        balances.append(entry);by_key[key].append(entry)
    require(total_seen,'MISSING_VALUATION_TOTAL')
    zero_net_groups=0;conversion_groups=0
    duplicate_groups={k:v for k,v in by_key.items() if len(v)>1}
    if b is not None:
        require(b>=after_total and all(not r for _,r,_ in rows[after_total:b]),'UNEXPECTED_ROW_BEFORE_MOVEMENTS')
        mc=header(rows[b+1][1],MOVEMENT_HEADER);sums=defaultdict(Decimal);by_movement=defaultdict(list);boundary=False
        for rn,r,dates in rows[b+2:]:
            if not r:continue
            if trailing_boundary(r):boundary=True;break
            require(set(mc[:5])<=set(r)<=set(mc) and mc[2] in dates,'UNKNOWN_MOVEMENT_ROW')
            code=instrument_id(r[mc[0]]);key=(code,r[mc[1]])
            day=excel_date(r[mc[2]]);require(start<=day<=end,'MOVEMENT_OUTSIDE_PERIOD')
            amount=decimal(r[mc[3]])
            candidates=by_key.get(key,[])
            if len(candidates)>1:
                matches=[x for x in candidates if x['source_instrument']==r[mc[0]]]
                require(len(matches)==1,'DUPLICATE_BALANCE_KEY')
                matched=matches[0]
            else:matched=candidates[0] if candidates else None
            entry={'isin':code,'source_instrument':r[mc[0]],'instrument_type':matched['instrument_type'] if matched else None,'venue':key[1],'date':day.isoformat(),'quantity':amount,'operation_type':r[mc[4]],'comment':r.get(mc[5]),'operation_id':None,'identity_status':'REVIEW_ID_NOT_PROVEN','source_row':rn}
            if matched:
                sums[matched['source_row']]+=amount
            else:
                entry['balance_link_status']='ZERO_NET_GROUP_REVIEW'
            movements.append(entry);by_movement[key].append(entry)
        require(boundary,'MISSING_MOVEMENT_END');require(movements,'EMPTY_MOVEMENT_SECTION')
        for key,group in by_movement.items():
            if key not in by_key:
                # Preserve actual movements only. Absence of a balance is not a
                # zero opening/closing balance or proof of instrument class.
                require(len(group)>=2 and len({x['source_instrument'] for x in group})==1 and all(x['quantity']!=0 for x in group) and sum(x['quantity'] for x in group)==0,'MOVEMENT_WITHOUT_BALANCE')
                zero_net_groups+=1
        for key,group in duplicate_groups.items():
            linked=by_movement[key]
            # Exact observed two-leg conversion, not a generic duplicate merge.
            require(len(group)==len(linked)==2 and len({x['instrument_type'] for x in group})==1 and all(x['operation_type']=='Конвертация ЦБ' for x in linked) and linked[0]['date']==linked[1]['date'],'DUPLICATE_BALANCE_KEY')
            old=[x for x in group if x['incoming']>0 and x['outgoing']==x['planned']==0 and x['change']==-x['incoming']]
            new=[x for x in group if x['incoming']==0 and x['outgoing']==x['planned']>0 and x['change']==x['outgoing']]
            require(len(old)==len(new)==1 and len({x['source_instrument'] for x in linked})==2,'DUPLICATE_BALANCE_KEY')
            for x in group:
                x['balance_identity_status']='CONVERSION_LABEL_REVIEW'
            for x in linked:
                x['balance_link_status']='CONVERSION_LABEL_REVIEW'
            conversion_groups+=1
        for row in balances:require(sums[row['source_row']]==row['change'],'MOVEMENT_QUANTITY_MISMATCH')
        movement_status='PRESENT_RECONCILED_WITH_SCOPE_REVIEW' if zero_net_groups or conversion_groups else 'PRESENT_RECONCILED'
    else:
        # A missing section is never assumed to be zero solely from omission.
        require(not duplicate_groups,'DUPLICATE_BALANCE_KEY')
        notices=[single(r) for _,r,_ in rows[after_total:] if single(r) and single(r).startswith(FOOTER)]
        require(len(notices)==1 and MOVEMENT in notices[0],'MISSING_MOVEMENT_COVERAGE_NOTICE')
        rest=next((r for _,r,_ in rows[after_total:] if r),None)
        require(rest is not None and trailing_boundary(rest),'UNKNOWN_ROW_AFTER_BALANCES')
        require(not any(set(MOVEMENT_HEADER)<=set(r.values()) for _,r,_ in rows[after_total:]),'ORPHAN_MOVEMENT_HEADER')
        require(all(r['change']==0 for r in balances),'MISSING_MOVEMENT_WITH_CHANGE')
        movement_status='NOT_REPORTED_ZERO_NET_CHANGE'
    return {'status':'SECURITIES_QUANTITIES_RECONCILED_WITH_SCOPE_REVIEW' if zero_net_groups or conversion_groups else 'SECURITIES_QUANTITIES_RECONCILED','source_sha256':digest,'source_sheet':'brokerage_report','period_start':start.isoformat(),'period_end':end.isoformat(),'broker_agreement':account,'broker_subaccount':subaccount,'balances':balances,'movements':movements,'movement_status':movement_status,'zero_net_groups':zero_net_groups,'conversion_groups':conversion_groups,'scope_status':'QUANTITIES_ONLY_VALUATIONS_AND_OTHER_SECTIONS_NOT_VERIFIED','write_authorized':False}

def parse_broker_securities(data):
    try:
        with localcontext() as ctx:
            ctx.prec=160
            return parse_rows(read_rows(data),sha256(data).hexdigest())
    except Review as e:return {'status':'NEEDS_REVIEW','reason':str(e),'balances':[],'movements':[],'write_authorized':False}
    except Exception:return {'status':'NEEDS_REVIEW','reason':'INVALID_OR_UNSUPPORTED_WORKBOOK','balances':[],'movements':[],'write_authorized':False}
