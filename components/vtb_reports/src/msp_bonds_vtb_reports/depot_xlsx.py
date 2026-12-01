"""Read-only parser for VTB XLSX end-of-day depository statements.
No account alias mapping, portfolio scope decision or write authorization.
"""
from collections import defaultdict
from datetime import datetime
from decimal import Decimal
from hashlib import sha256
from io import BytesIO
import posixpath
import re
from xml.etree import ElementTree as ET
from zipfile import ZipFile

NS = '{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'
REL = '{http://schemas.openxmlformats.org/officeDocument/2006/relationships}'
PKG = '{http://schemas.openxmlformats.org/package/2006/relationships}'
HEADERS = {
    'Код ценной бумаги': 'broker_code', 'Эмитент': 'issuer',
    'Наименование ценной бумаги': 'name',
    'Регистрационный номер/ номер ценной бумаги (2)': 'registration',
    'Тип ценной бумаги': 'instrument_type', 'Код ISIN': 'isin',
    'Номинальная стоимость одной ЦБ (3)': 'nominal',
    'Валюта номинала': 'currency', 'Количество, (шт.)': 'quantity',
}

class ReviewRequired(ValueError):
    """Unsupported, incomplete or inconsistent source; no usable records."""


def require(condition, reason):
    if not condition:
        raise ReviewRequired(reason)


def norm(value):
    return ' '.join(value.split())


def number(value, *, optional=False):
    value = norm(value)
    if optional and not value:
        return None
    require(bool(re.fullmatch(r'(?:[0-9]+|[0-9]{1,3}(?: [0-9]{3})+)(?:[,.][0-9]+)?', value)), 'INVALID_DECIMAL')
    return Decimal(value.replace(' ', '').replace(',', '.'))


def isin_valid(s):
    if not re.fullmatch(r'[A-Z]{2}[A-Z0-9]{9}[0-9]', s):
        return False
    digits = ''.join(str(ord(c)-55) if c.isalpha() else c for c in s)
    return sum(sum(map(int, str(int(c)*(1+i%2)))) for i,c in enumerate(reversed(digits))) % 10 == 0


def rows_from_xlsx(data):
    require(isinstance(data, bytes) and len(data) <= 32*1024*1024, 'INPUT_LIMIT')
    with ZipFile(BytesIO(data)) as z:
        infos = z.infolist()
        require(len(infos)<=2048 and sum(i.file_size for i in infos)<=64*1024*1024, 'ZIP_LIMIT')
        names = {i.filename for i in infos}
        require(len(names)==len(infos) and not any(i.flag_bits&1 for i in infos), 'AMBIGUOUS_ZIP')
        def xml(name):
            info=z.getinfo(name)
            require(info.file_size<=16*1024*1024, 'XML_LIMIT')
            raw=z.read(info)
            require(b'<!DOCTYPE' not in raw.upper() and b'<!ENTITY' not in raw.upper(), 'XML_DTD')
            return ET.fromstring(raw)
        book=xml('xl/workbook.xml')
        sheets=book.findall(f'{NS}sheets/{NS}sheet')
        require(len(sheets)==1, 'UNSUPPORTED_SHEET_COUNT')
        sheet=sheets[0]
        relationships=xml('xl/_rels/workbook.xml.rels')
        targets=[r for r in relationships if r.get('Id')==sheet.get(REL+'id')]
        require(len(targets)==1 and targets[0].get('TargetMode')!='External' and targets[0].get('Type','').endswith('/worksheet'), 'UNSUPPORTED_RELATIONSHIP')
        target=targets[0].get('Target','')
        path=posixpath.normpath(target.lstrip('/') if target.startswith('/') else 'xl/'+target)
        require(path.startswith('xl/worksheets/') and path.endswith('.xml'), 'UNSUPPORTED_WORKSHEET')
        shared=[]
        if 'xl/sharedStrings.xml' in names:
            shared=[''.join(t.text or '' for t in s.iter(NS+'t')) for s in xml('xl/sharedStrings.xml').findall(NS+'si')]
        sheet_data=xml(path).find(NS+'sheetData')
        require(sheet_data is not None, 'MISSING_SHEET_DATA')
        rows=[]; previous=0
        for row in sheet_data.findall(NS+'row'):
            idx=int(row.get('r','0'))
            require(previous<idx<=100000, 'INVALID_ROW_ORDER');previous=idx
            cells={}
            for cell in row.findall(NS+'c'):
                match=re.fullmatch(r'([A-Z]{1,3})([1-9][0-9]*)',cell.get('r',''))
                require(match and int(match[2])==idx, 'INVALID_COORDINATE')
                col=match[1];require(col not in cells, 'DUPLICATE_CELL')
                kind=cell.get('t','n');v=cell.findtext(NS+'v','')
                require(cell.find(NS+'f') is None, 'FORMULA_CELL')
                if kind=='inlineStr':v=''.join(t.text or '' for t in cell.iter(NS+'t'))
                elif kind=='s' and v:
                    require(v.isdigit() and int(v)<len(shared), 'INVALID_SHARED_STRING');v=shared[int(v)]
                elif kind not in ('n','str','s') and v:raise ReviewRequired('UNSUPPORTED_CELL_TYPE')
                cells[col]=norm(v)
            rows.append((idx,{c:v for c,v in cells.items() if v}))
        return sheet.get('name',''),rows


def parse_rows(sheet,rows,document_hash):
    account=None;date=None;title=False;section=None;storage=None;mode=None;columns=None
    detail=[];total=[];closed=set();current=[];current_keys=set();account_total_seen=False
    def aggregate(records):
        out={}
        for r in records:
            k=r['isin'];identity=tuple(r[f] for f in ('broker_code','issuer','name','registration','instrument_type','nominal','currency'))
            if k in out:
                require(out[k][0]==identity,'INSTRUMENT_IDENTITY_CONFLICT')
                out[k]=(identity,out[k][1]+r['quantity'])
            else:out[k]=(identity,r['quantity'])
        return out
    for idx,c in rows:
        if not c:continue
        a=c.get('A','')
        if a=='ВЫПИСКА О СОСТОЯНИИ СЧЕТА ДЕПО':
            require(not title and not mode,'DUPLICATE_TITLE');title=True
        elif a.startswith('за ') and 'на конец операционного дня' in a:
            m=re.fullmatch(r'за (\d{2}\.\d{2}\.\d{4})г?\.? \(на конец операционного дня\)',a)
            require(m and date is None and not mode,'UNSUPPORTED_AS_OF');date=datetime.strptime(m[1],'%d.%m.%Y').date().isoformat()
        elif a.startswith('Номер счета депо:'):
            require(account is None and not mode,'DUPLICATE_ACCOUNT');account=norm(a.split(':',1)[1]);require(bool(account),'MISSING_ACCOUNT')
        elif a=='Раздел счета депо:':
            require(mode is None and not account_total_seen and section is None,'UNEXPECTED_SECTION')
            vals=[v for col,v in c.items() if col!='A'];require(len(vals)==1,'MISSING_SECTION');section=vals[0]
        elif a=='Место хранения:':
            require(section and storage is None and mode is None,'UNEXPECTED_STORAGE')
            vals=[v for col,v in c.items() if col!='A'];require(len(vals)==1,'MISSING_STORAGE');storage=vals[0]
        elif a=='Итого на счете депо:':
            require(mode is None and section is None and not account_total_seen and bool(closed),'UNEXPECTED_ACCOUNT_TOTAL');mode='total_header'
        elif 'Код ценной бумаги' in c.values():
            require(title and account and date and (mode=='total_header' or (mode is None and section and storage)),'UNEXPECTED_HEADER')
            require(len(c)==len(HEADERS) and set(c.values())==set(HEADERS),'UNKNOWN_HEADERS')
            columns={field:col for col,label in c.items() for field in [HEADERS[label]]}
            mode='total' if mode=='total_header' else 'detail';current=[];current_keys=set()
        elif a in ('Итого по разделу (шт.):','Итого по счету (шт.):'):
            expected='detail' if a=='Итого по разделу (шт.):' else 'total'
            require(mode==expected and columns and len(c)==2 and columns['quantity'] in c,'UNEXPECTED_SUBTOTAL')
            require(sum((r['quantity'] for r in current),Decimal(0))==number(c[columns['quantity']]),'QUANTITY_TOTAL_MISMATCH')
            if mode=='detail':
                scope=(section,storage);require(scope not in closed,'DUPLICATE_SECTION');closed.add(scope);detail.extend(current);section=storage=None
            else:total=current;account_total_seen=True
            mode=columns=None;current=[]
        elif mode in ('detail','total'):
            require(columns is not None and set(c)<=set(columns.values()),'UNEXPECTED_DATA_COLUMNS')
            r={field:c.get(col,'') for field,col in columns.items()}
            require(all(r[f] for f in ('broker_code','issuer','name','instrument_type','isin','quantity')),'MISSING_REQUIRED_FIELD')
            require(isin_valid(r['isin']),'INVALID_ISIN')
            require(r['isin'] not in current_keys,'DUPLICATE_INSTRUMENT_IN_BLOCK');current_keys.add(r['isin'])
            r['quantity']=number(r['quantity']);r['nominal']=number(r['nominal'],optional=True)
            require((r['nominal'] is None and not r['currency']) or (r['nominal'] is not None and re.fullmatch('[A-Z]{3}',r['currency'])),'INVALID_NOMINAL_CURRENCY')
            r.update(section=section,storage=storage,source_row=idx,source_sheet=sheet);current.append(r)
        elif mode is not None or section is not None:
            raise ReviewRequired('UNEXPECTED_INCOMPLETE_BLOCK')
        elif account_total_seen:
            # Only known footnotes and signature/date metadata are allowed after the total.
            require(a in ('(2)','(3)') or a.startswith(('Дата последнего движения по счету депо:', 'Дата формирования отчета:')) or (not a and all(v.startswith(('Исполнитель:','Ответственный сотрудник:','М.П.')) for v in c.values())), 'UNKNOWN_TRAILING_ROW')
        elif closed:
            raise ReviewRequired('UNKNOWN_ROW_BETWEEN_BLOCKS')
        # Other preamble fields (including owner identity) are not retained.
    require(title and account and date and account_total_seen and mode is None and section is None and bool(closed),'INCOMPLETE_REPORT')
    require(aggregate(detail)==aggregate(total),'ACCOUNT_DETAIL_MISMATCH')
    return {'status':'PARSED_RECONCILED','source_sha256':document_hash,'depot_account':account,'as_of_date':date,'as_of_kind':'END_OF_OPERATIONAL_DAY','sections':len(closed),'positions':detail,'summary_rows':len(total),'scope_status':'REQUIRES_ACCOUNT_ALIAS_AND_INSTRUMENT_SCOPE','write_authorized':False}


def parse_depot_xlsx(data):
    """Parse one known layout; errors return a review code, never partial rows."""
    try:
        sheet,rows=rows_from_xlsx(data)
        return parse_rows(sheet,rows,sha256(data).hexdigest())
    except ReviewRequired as exc:
        return {'status':'NEEDS_REVIEW','reason':str(exc),'positions':[],'write_authorized':False}
    except (ValueError,TypeError,KeyError,IndexError,OverflowError,OSError,ET.ParseError,RuntimeError):
        return {'status':'NEEDS_REVIEW','reason':'INVALID_OR_UNSUPPORTED_WORKBOOK','positions':[],'write_authorized':False}
    except Exception:
        return {'status':'NEEDS_REVIEW','reason':'WORKBOOK_READ_FAILURE','positions':[],'write_authorized':False}
