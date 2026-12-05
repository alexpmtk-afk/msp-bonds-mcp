"""Read-only parser for observed VTB RUB payment-report PDF grid.
No external account resolution, payout key proof or write authorization.
"""
from datetime import datetime
from decimal import Decimal, localcontext
from hashlib import sha256
from io import BytesIO
import re
from .broker_cash import decimal, require, Review
from .broker_securities import instrument_id

HEADER=('№п/п','Депозитарий','Эмитент/Эмитентб.а','Типвыплаты/№КД','Датафиксации','Видцб','Рег№./ISIN/ISINб.а','Кол-воцб','Выплатана1цб','Начислено','Валютавыплаты','НОБ','Ставканалога(Банк)','Налограсчет(руб.)','Налогкзачету(руб.)','Налог(Банк)(руб.)','Ставканалога(Нал.агент)','Налог(Нал.агент)','Валютаналога(Нал.агент)','Комиссия,удержаннаяЭмитентом','Выплаченоввалютеплатежа','Валютаплатежа','КурсЦБРФнадатувыплаты','КурсАгента','Датавыплаты','Счетдлязачисления')
PAYMENT_TYPES={'Купон':'COUPON','ПогашениеЦБ':'REDEMPTION_REPORTED','Дивиденды':'DIVIDEND'}
REQUIRED={0,1,2,3,4,5,6,7,8,9,10,20,21,24,25}
DECIMAL_FIELDS={7:'quantity',8:'amount_per_security',9:'gross_amount',11:'tax_base',12:'bank_tax_rate',13:'bank_tax_calculated_rub',14:'bank_tax_offset_rub',15:'bank_tax_withheld_rub',16:'agent_tax_rate',17:'agent_tax_amount',19:'issuer_commission',20:'paid_amount',22:'central_bank_rate',23:'agent_exchange_rate'}
META_LABELS=('ДепозитарийБанкВТБ(ПАО)','ОГРН','Почтовыйадрес:','Адресместонахождения:','Телефон:')

def compact(s):return re.sub(r'\s+','',s or '')
def day(s):
    require(re.fullmatch(r'\d{2}\.\d{2}\.\d{4}',s),'INVALID_PAYMENT_DATE')
    return datetime.strptime(s,'%d.%m.%Y').date()

def pages_from_pdf(data):
    require(isinstance(data,bytes) and 0<len(data)<=32*1024*1024 and data.startswith(b'%PDF-'),'PDF_INPUT_LIMIT_OR_SIGNATURE')
    import pdfplumber
    from pypdf import PdfReader
    reader=PdfReader(BytesIO(data),strict=False)
    require(not reader.is_encrypted and 1<=len(reader.pages)<=300,'PDF_ENCRYPTION_OR_PAGE_LIMIT')
    pages=[];total_chars=total_rows=0
    with pdfplumber.open(BytesIO(data)) as pdf:
        require(len(pdf.pages)==len(reader.pages),'PDF_PAGE_COUNT_MISMATCH')
        for page_no,page in enumerate(pdf.pages,1):
            require(830<=page.width<=850 and 575<=page.height<=595,'UNKNOWN_PAGE_GEOMETRY')
            total_chars+=len(page.chars);require(total_chars<=2_000_000 and len(page.edges)<=20000,'PDF_COMPLEXITY_LIMIT')
            tables=page.find_tables();require(len(tables)<=1,'UNEXPECTED_TABLE_COUNT')
            parts=[]
            for table in tables:
                require(len(table.columns)==26 and 1<=len(table.rows)<=100,'UNKNOWN_GRID')
                values=table.extract();boxes=[r.bbox for r in table.rows];require(len(values)==len(boxes),'GRID_ROW_COUNT_MISMATCH')
                total_rows+=len(values);require(total_rows<=10000,'PDF_ROW_LIMIT')
                parts.append({'bbox':table.bbox,'rows':values,'boxes':boxes,'cols':26})
            def outside(o):
                return o.get('object_type')=='char' and not any(b['bbox'][0]-1 <= (o['x0']+o['x1'])/2 <= b['bbox'][2]+1 and b['bbox'][1]-1 <= (o['top']+o['bottom'])/2 <= b['bbox'][3]+1 for b in parts)
            remainder=page.filter(outside).extract_text() or ''
            pages.append({'parts':parts,'outside':remainder,'page':page_no})
            page.close()
    return pages

def parse_pages(pages,digest):
    require(1<=len(pages)<=300,'PDF_PAGE_LIMIT')
    payments=[];state='PREAMBLE';meta_index=0;account=None;start=end=None;currency=None;seal_seen=False;signature_seen=False;gross=paid=Decimal(0);source_total=None;review_rows=0
    for expected,page in enumerate(pages,1):
        require(page['page']==expected and not seal_seen,'PAGE_SEQUENCE_OR_AFTER_SEAL')
        parts=page['parts'];outside=compact(page['outside']);require(len(parts)<=1 and (parts or outside=='М.П.'),'EMPTY_OR_UNKNOWN_PAGE')
        for table_no,part in enumerate(parts,1):
            require(part['cols']==26 and len(part['rows'])==len(part['boxes']),'INVALID_GRID')
            for row_no,(row,bbox) in enumerate(zip(part['rows'],part['boxes']),1):
                require(len(row)==26 and len(bbox)==4 and bbox[0]<bbox[2] and bbox[1]<bbox[3],'INVALID_GRID_ROW')
                r=[compact(v) for v in row];present={i for i,v in enumerate(r) if v}
                if not present:continue
                if state=='PREAMBLE':
                    require(expected==1,'UNFINISHED_PREAMBLE')
                    if meta_index<5:
                        require(r[0].startswith(META_LABELS[meta_index]) and present==({0,19} if meta_index==0 else {0}),'UNKNOWN_PREAMBLE')
                        if meta_index==0:require(r[0]==META_LABELS[0] and re.fullmatch(r'\d{2}\.\d{2}\.\d{4}\d{2}:\d{2}:\d{2}',r[19]),'INVALID_REPORT_GENERATION_DATE')
                        meta_index+=1;continue
                    if meta_index==5:
                        m=re.fullmatch(r'Отчетовыплатахпоценнымбумагамзапериодс(\d{2}\.\d{2}\.\d{4})по(\d{2}\.\d{2}\.\d{4})',r[0]);require(m and present=={0},'UNKNOWN_PAYMENT_TITLE');start,end=map(day,m.groups());require(start<=end,'INVALID_PERIOD');meta_index+=1;continue
                    if meta_index==6:
                        require(present=={0} and r[0].startswith('Клиент:') and len(r[0])>7,'MISSING_CLIENT_LABEL');meta_index+=1;continue
                    if meta_index==7:
                        m=re.fullmatch(r'Номерсчетадепо:([A-Z0-9-]{1,40})',r[0]);require(m and present=={0,6} and r[6]=='Валютаноминала:RUB','UNSUPPORTED_ACCOUNT_OR_CURRENCY');account=m[1];currency='RUB';meta_index+=1;continue
                    require(tuple(r)==HEADER and meta_index==8,'UNKNOWN_PAYMENT_HEADERS');state='ROWS';continue
                if state=='ROWS':
                    if r[0]=='ИТОГО':
                        require(present=={0,9,20} and payments,'INVALID_PAYMENT_TOTAL')
                        require(gross==decimal(r[9]) and paid==decimal(r[20]),'PAYMENT_TOTAL_MISMATCH');source_total={'gross':gross,'paid':paid,'currency':currency};state='AFTER_TOTAL';continue
                    require(REQUIRED<=present and r[0].isdigit() and int(r[0])==len(payments)+1,'PAYMENT_SEQUENCE_OR_MISSING_FIELD')
                    typ=re.fullmatch(r'(Купон|ПогашениеЦБ|Дивиденды)/(\d{1,32}(?:_\d{1,12})?)',r[3]);require(typ,'UNKNOWN_PAYMENT_TYPE_OR_CORPORATE_ACTION')
                    reg,sep,code=r[6].partition('/');require(sep and reg and '/' not in code,'UNKNOWN_INSTRUMENT_IDENTITY');instrument_id('Synthetic, '+code)
                    require(r[5] in ('Обл.','Акц.') and (r[5]=='Акц.')==(typ[1]=='Дивиденды'),'PAYMENT_INSTRUMENT_TYPE_MISMATCH')
                    require(r[10]==r[21]==currency and not any(r[i] for i in (16,17,18,19,22,23)),'UNSUPPORTED_TAX_COMMISSION_OR_CURRENCY_LAYOUT')
                    fix,pay=day(r[4]),day(r[24]);require(start<=pay<=end and fix<=pay,'PAYMENT_OUTSIDE_PERIOD_OR_DATE_ORDER')
                    values={name:decimal(r[i]) if r[i] else None for i,name in DECIMAL_FIELDS.items()}
                    require(values['quantity']>0 and values['amount_per_security']>=0 and values['gross_amount']>=0 and values['paid_amount']>=0,'INVALID_PAYMENT_AMOUNT')
                    tax=values['bank_tax_withheld_rub'];tax_fields=any(r[i] for i in range(11,16))
                    require((not tax_fields and values['gross_amount']==values['paid_amount']) or (tax_fields and tax is not None and tax>=0 and values['gross_amount']-tax==values['paid_amount']),'PAYMENT_NET_MISMATCH')
                    # Bank-reported gross is authoritative for extraction; do not
                    # replace it with a rounded unit product. Flag differences.
                    delta=values['gross_amount']-values['quantity']*values['amount_per_security'];review=delta!=0;review_rows+=review
                    require(abs(delta)<=Decimal('0.01'),'UNIT_PRODUCT_MATERIAL_MISMATCH')
                    payments.append(dict(values,sequence=int(r[0]),depository_raw=row[1],issuer_raw=row[2],payment_type=PAYMENT_TYPES[typ[1]],corporate_action_id=typ[2],payment_id=None,instrument_type_raw=r[5],registration=reg,isin=code,record_date=fix.isoformat(),payment_date=pay.isoformat(),payment_currency=r[21],gross_currency=r[10],destination_present=True,unit_product_delta=delta,unit_product_status='REVIEW_NONZERO' if review else 'EXACT',identity_status='PAYMENT_ID_NOT_PROVEN',source_page=expected,source_table=table_no,source_row=row_no,source_bbox=tuple(bbox)))
                    gross+=values['gross_amount'];paid+=values['paid_amount'];continue
                if state=='AFTER_TOTAL':
                    require(not signature_seen and present=={0,4} and r[0]=='Исполнитель:' and bool(r[4]),'UNKNOWN_POST_TOTAL_ROW');signature_seen=True;state='SIGNATURE';continue
                raise Review('UNEXPECTED_ROW_AFTER_SIGNATURE')
        if outside:
            require(outside=='М.П.' and state=='SIGNATURE' and expected==len(pages),'UNEXPECTED_TEXT_OUTSIDE_GRID');seal_seen=True
    require(state=='SIGNATURE' and signature_seen and seal_seen and source_total and payments,'INCOMPLETE_PAYMENT_REPORT')
    return {'status':'PAYOUT_TOTALS_RECONCILED_WITH_UNIT_REVIEW' if review_rows else 'PAYOUT_TOTALS_RECONCILED','source_sha256':digest,'depot_account':account,'period_start':start.isoformat(),'period_end':end.isoformat(),'nominal_currency':currency,'payments':payments,'totals':source_total,'unit_review_rows':review_rows,'scope_status':'RUB_OBSERVED_LAYOUT_ONLY_IDENTITY_AND_ACCOUNT_MAPPING_NOT_PROVEN','write_authorized':False}

def parse_payout_pdf(data):
    try:
        with localcontext() as ctx:
            ctx.prec=160
            return parse_pages(pages_from_pdf(data),sha256(data).hexdigest())
    except Review as e:return {'status':'NEEDS_REVIEW','reason':str(e),'payments':[],'write_authorized':False}
    except Exception:return {'status':'NEEDS_REVIEW','reason':'INVALID_OR_UNSUPPORTED_PAYMENT_PDF','payments':[],'write_authorized':False}
