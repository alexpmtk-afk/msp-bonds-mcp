"""Read-only VTB broker XLSX cash sections; no account linking or writes."""
from collections import defaultdict
from datetime import datetime, timedelta
from decimal import Decimal, localcontext
from hashlib import sha256
from io import BytesIO
import re
from xml.etree import ElementTree as ET
from zipfile import ZipFile

NS = '{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'
MARKETS = ('Основной рынок', 'Срочный рынок', 'Внебирж. рынок')
BALANCE = 'Отчёт об остатках денежных средств'
MOVEMENT = 'Движение денежных средств'
NEXT = 'Отчёт об остатках ценных бумаг'
CASH_HEADER = ('Валюта', 'Входящий остаток денежных средств', 'Изменение за период', 'Исходящий остаток денежных средств', 'Плановый исходящий остаток')
MOVEMENT_HEADER = ('Дата', 'Сумма', 'Валюта', 'Тип операции', 'Комментарий')

# Bank footnote, verified on the original documents; exact normalized text
# fingerprint, not fuzzy matching or an arbitrary tolerance.
REPO_INFO_COMMENT='Разница между суммами по специальным сделкам РЕПО1'
REPO_INFO_NOTE_SHA256='953409963b5038076261eb3cbb53d2473ba99bcf02776358be49804097eea7ac'

class Review(ValueError):
    pass

def require(ok, code):
    if not ok:
        raise Review(code)

def norm(s):
    return ' '.join(s.split())

def decimal(s):
    require(isinstance(s, str) and len(s) <= 64 and bool(re.fullmatch(r'[+-]?\d+(?:[.,]\d+)?', s)), 'INVALID_DECIMAL')
    d = Decimal(s.replace(',', '.'))
    require(d.is_finite(), 'INVALID_DECIMAL')
    return d

def excel_date(s):
    d = decimal(s)
    require(d == d.to_integral_value() and 367 <= d <= 100000, 'INVALID_DATE_SERIAL')
    return (datetime(1899, 12, 30) + timedelta(days=int(d))).date()

def colnum(c):
    n = 0
    for ch in c:
        n = n*26 + ord(ch)-64
    return n

def read_rows(data):
    require(isinstance(data, bytes) and 0 < len(data) <= 32*1024*1024, 'INPUT_LIMIT')
    with ZipFile(BytesIO(data)) as z:
        infos=z.infolist(); names={i.filename for i in infos}
        require(len(infos)==len(names) and len(infos)<=2048 and sum(i.file_size for i in infos)<=64*1024*1024 and not any(i.flag_bits&1 for i in infos), 'ZIP_LIMIT_OR_ENCRYPTION')
        def xml(name):
            info=z.getinfo(name); require(info.file_size<=16*1024*1024,'XML_LIMIT'); raw=z.read(info)
            require(b'<!DOCTYPE' not in raw.upper() and b'<!ENTITY' not in raw.upper(),'XML_DTD')
            return ET.fromstring(raw)
        book=xml('xl/workbook.xml'); sheets=book.findall(f'{NS}sheets/{NS}sheet')
        require(len(sheets)==1 and sheets[0].get('name')=='brokerage_report','UNSUPPORTED_WORKBOOK')
        bp=book.find(NS+'workbookPr'); require(bp is None or bp.get('date1904','0') in ('0','false'),'UNSUPPORTED_DATE_SYSTEM')
        rid=sheets[0].get('{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id')
        rel=[r for r in xml('xl/_rels/workbook.xml.rels') if r.get('Id')==rid]
        require(len(rel)==1 and rel[0].get('Target') in ('worksheets/sheet1.xml','/xl/worksheets/sheet1.xml') and rel[0].get('TargetMode')!='External' and rel[0].get('Type','').endswith('/worksheet'),'UNSUPPORTED_SHEET_RELATION')
        shared=[]
        if 'xl/sharedStrings.xml' in names:
            shared=[''.join(t.text or '' for t in s.iter(NS+'t')) for s in xml('xl/sharedStrings.xml').findall(NS+'si')]
        styles=xml('xl/styles.xml'); custom={int(x.get('numFmtId')):x.get('formatCode','') for x in styles.findall(f'{NS}numFmts/{NS}numFmt')}
        xfs=styles.findall(f'{NS}cellXfs/{NS}xf'); date_styles=set()
        for i,x in enumerate(xfs):
            f=int(x.get('numFmtId','0')); code=re.sub(r'"[^"]*"|\\.|\[[^\]]*\]','',custom.get(f,'').lower())
            if f in (14,15,16,17,22) or ('d' in code and 'y' in code): date_styles.add(i)
        rows=[]; previous=0
        for row in xml('xl/worksheets/sheet1.xml').findall(f'{NS}sheetData/{NS}row'):
            rn=int(row.get('r','0'));require(previous<rn<=100000,'INVALID_ROW_ORDER');previous=rn; cells={}; dates=set(); seen=set()
            for c in row.findall(NS+'c'):
                m=re.fullmatch(r'([A-Z]{1,3})([1-9]\d*)',c.get('r',''));require(m and int(m[2])==rn,'INVALID_COORDINATE');cn=colnum(m[1]);require(cn<=512 and cn not in seen,'INVALID_COLUMN');seen.add(cn)
                require(c.find(NS+'f') is None,'FORMULA_CELL');v=c.findtext(NS+'v','');kind=c.get('t','n')
                if kind=='s' and v:
                    require(v.isdigit() and int(v)<len(shared),'BAD_SHARED_STRING');v=shared[int(v)]
                elif kind=='inlineStr':v=''.join(t.text or '' for t in c.iter(NS+'t'))
                elif kind not in ('n','s','str') and v:raise Review('UNSUPPORTED_CELL')
                if v.strip():
                    cells[cn]=norm(v)
                    if kind=='n' and int(c.get('s','0')) in date_styles:dates.add(cn)
            rows.append((rn,cells,dates))
        return rows

def exact_header(row, labels):
    pairs=sorted(row.items());require(tuple(v for _,v in pairs)==labels,'UNKNOWN_HEADER');return [k for k,_ in pairs]

def parse_rows(rows, digest):
    # Coordinates are provenance only, never business identifiers.
    sections={}
    for i,(_,r,_) in enumerate(rows):
        if len(r)==1 and next(iter(r.values())) in (BALANCE,MOVEMENT,NEXT):
            label=next(iter(r.values()));require(label not in sections,'DUPLICATE_SECTION');sections[label]=i
    require(set(sections)=={BALANCE,MOVEMENT,NEXT},'MISSING_SECTION')
    a,b,c=(sections[x] for x in (BALANCE,MOVEMENT,NEXT));require(a+2<b and b+1<c,'SECTION_ORDER')
    titles=[v for _,r,_ in rows[:a] for v in r.values() if v.startswith('Отчет Банка ВТБ (ПАО) за период с ')]
    require(len(titles)==1,'MISSING_REPORT_PERIOD');m=re.fullmatch(r'Отчет Банка ВТБ \(ПАО\) за период с (\d{2}\.\d{2}\.\d{4}) по (\d{2}\.\d{2}\.\d{4}) о сделках, операциях и состоянии счетов Клиента в рамках Регламента оказания услуг на финансовых рынках',titles[0]);require(m,'UNKNOWN_REPORT_TITLE')
    start,end=[datetime.strptime(v,'%d.%m.%Y').date() for v in m.groups()];require(start<=end,'INVALID_PERIOD')
    def meta(label):
        found=[]
        for _,r,_ in rows[:a]:
            values=[v for _,v in sorted(r.items())]
            if not values or values[0]!=label:continue
            valid=len(values)==2 or (label=='№ субсчета:' and len(values)==4 and re.fullmatch(r'Доступно к зачислению на ИИС, руб \(на \d{2}\.\d{2}\.\d{4}\)',values[2]))
            require(valid,'UNKNOWN_ACCOUNT_METADATA');found.append(values[1])
        require(len(found)==1 and found[0], 'MISSING_ACCOUNT_METADATA');return found[0]
    account=meta('№ и дата Соглашения');subaccount=meta('№ субсчета:')
    main=exact_header(rows[a+1][1], CASH_HEADER)
    sub=exact_header(rows[a+2][1],MARKETS+('Итого',)+MARKETS+('Итого',))
    require(main[1]==sub[0] and main[3]==sub[4] and sub[3]<main[2]<sub[4] and sub[-1]<main[-1],'INVALID_GROUPED_HEADER')
    cols=[main[0],*sub[:4],main[2],*sub[4:],main[-1]]
    require(len(set(cols))==11,'INVALID_GROUPED_HEADER')
    balances={}; valuation_seen=False
    for rn,r,_ in rows[a+3:b]:
        if not r:continue
        require(set(r)==set(cols),'UNKNOWN_BALANCE_ROW')
        cur=r[cols[0]];v=[decimal(r[k]) for k in cols[1:]]
        if cur=='Сумма денежных средств (в рублях РФ по Курсу)':
            require(not valuation_seen and bool(balances),'INVALID_VALUATION_ROW');valuation_seen=True;continue
        require(not valuation_seen and re.fullmatch('[A-Z]{3}',cur) and cur not in balances,'INVALID_CURRENCY_ROW')
        require(sum(v[:3])==v[3] and sum(v[5:8])==v[8] and v[3]+v[4]==v[8],'BALANCE_ARITHMETIC_MISMATCH')
        balances[cur]={'currency':cur,'incoming_by_market':dict(zip(MARKETS,v[:3])),'incoming_total':v[3],'change':v[4],'outgoing_by_market':dict(zip(MARKETS,v[5:8])),'outgoing_total':v[8],'planned_total':v[9],'source_row':rn}
    require(balances and valuation_seen,'INCOMPLETE_BALANCES')
    dcol,acol,ccol,tcol,xcol=exact_header(rows[b+1][1],MOVEMENT_HEADER)
    movements=[];informational_movements=[];market=None;seen_markets=set();sums=defaultdict(Decimal)
    note_rows=[rn for rn,r,_ in rows[c:] for v in r.values() if sha256(v.encode('utf-8')).hexdigest()==REPO_INFO_NOTE_SHA256]
    require(len(note_rows)<=1,'DUPLICATE_REPO_INFORMATION_NOTE')
    for rn,r,dates in rows[b+2:c]:
        if not r:continue
        if len(r)==1 and r.get(dcol) in MARKETS:
            market=r[dcol];require(market not in seen_markets,'DUPLICATE_MARKET');seen_markets.add(market);continue
        require(market and {dcol,acol,ccol,tcol}<=set(r)<=set((dcol,acol,ccol,tcol,xcol)) and dcol in dates,'UNKNOWN_MOVEMENT_ROW')
        day=excel_date(r[dcol]);require(start<=day<=end,'MOVEMENT_OUTSIDE_PERIOD');cur=r[ccol];require(cur in balances,'MOVEMENT_CURRENCY_UNKNOWN');amount=decimal(r[acol])
        entry={'date':day.isoformat(),'amount':amount,'currency':cur,'operation_type':r[tcol],'comment':r.get(xcol),'market':market,'operation_id':None,'source_row':rn,'identity_status':'REVIEW_ID_NOT_PROVEN'}
        if r.get(xcol)==REPO_INFO_COMMENT:
            require(len(note_rows)==1 and r[tcol]=='Вознаграждение брокера','REPO_INFORMATION_NOTE_OR_TYPE_UNVERIFIED')
            informational_movements.append(dict(entry,cash_effect='INFORMATIONAL_NOT_SEPARATE_CASH_POSTING',source_note_row=note_rows[0],source_note_sha256=REPO_INFO_NOTE_SHA256))
        else:
            sums[cur,market]+=amount;movements.append(entry)
    # Keep original amounts exactly. An observed RUB/RUR representation
    # residual may be separately reconciled in kopecks, never silently rounded
    # into a business value or treated as a financial-write approval.
    raw_mismatches=[]; rounded_review_rows=[]
    cent=Decimal('0.01'); max_residual=Decimal('0.00000001')
    rounded=defaultdict(Decimal)
    for row in movements:
        value=row['amount']; q=value.quantize(cent)
        rounded[row['currency'],row['market']]+=q
        if value!=q:
            rounded_review_rows.append((row,value-q))
    for cur,v in balances.items():
        expected_total=v['change'];actual_total=sum((sums[cur,k] for k in MARKETS),Decimal(0))
        for k in MARKETS:
            expected=v['outgoing_by_market'][k]-v['incoming_by_market'][k]
            if sums[cur,k]!=expected:
                raw_mismatches.append((cur,k,sums[cur,k]-expected))
        if actual_total!=expected_total and not any(x[0]==cur for x in raw_mismatches):
            raise Review('MOVEMENT_TOTAL_MISMATCH')
    if raw_mismatches:
        affected={x[0] for x in raw_mismatches}
        # This is a conservative classification of a representation difference,
        # not a general financial tolerance. No other market or currency may
        # acquire a discrepancy through the alternate calculation.
        valid=bool(rounded_review_rows) and affected<= {'RUR','RUB'}
        valid=valid and all(row['currency'] in affected and abs(delta)<=max_residual for row,delta in rounded_review_rows)
        valid=valid and all(abs(delta)<=max_residual for _,_,delta in raw_mismatches)
        for cur,v in balances.items():
            if cur in affected:
                all_amounts=[v[k] for k in ('incoming_total','change','outgoing_total','planned_total')]+list(v['incoming_by_market'].values())+list(v['outgoing_by_market'].values())
                valid=valid and all(x==x.quantize(cent) for x in all_amounts)
                valid=valid and all(rounded[cur,k]==v['outgoing_by_market'][k]-v['incoming_by_market'][k] for k in MARKETS)
            else:
                valid=valid and all(sums[cur,k]==v['outgoing_by_market'][k]-v['incoming_by_market'][k] for k in MARKETS)
        if not valid:
            for cur,v in balances.items():
                require(sum((sums[cur,k] for k in MARKETS),Decimal(0))==v['change'],'MOVEMENT_TOTAL_MISMATCH')
            raise Review('MOVEMENT_MARKET_MISMATCH')
        for row,delta in rounded_review_rows:
            row['amount_representation_status']='SUBCENT_REVIEW'
            row['amount_representation_delta']=delta
    return {'status':'CASH_RECONCILED_AT_CENT_WITH_RAW_REVIEW' if raw_mismatches else 'CASH_SECTIONS_RECONCILED','source_sha256':digest,'source_sheet':'brokerage_report','period_start':start.isoformat(),'period_end':end.isoformat(),'broker_agreement':account,'broker_subaccount':subaccount,'balances':list(balances.values()),'movements':movements,'informational_movements':informational_movements,'representation_review_rows':len(rounded_review_rows) if raw_mismatches else 0,'raw_mismatch_groups':len(raw_mismatches),'scope_status':'CASH_ONLY_OTHER_SECTIONS_NOT_PARSED','write_authorized':False}


def parse_broker_cash(data):
    try:
        with localcontext() as ctx:
            ctx.prec=160
            return parse_rows(read_rows(data),sha256(data).hexdigest())
    except Review as e:return {'status':'NEEDS_REVIEW','reason':str(e),'balances':[],'movements':[],'write_authorized':False}
    except Exception:return {'status':'NEEDS_REVIEW','reason':'INVALID_OR_UNSUPPORTED_WORKBOOK','balances':[],'movements':[],'write_authorized':False}
