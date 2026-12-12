"""Bounded public CBR registry archive intake; no portfolio identifiers sent.

Publication date is not a historical validity interval. This adapter captures
reported identifiers and original evidence; it never infers corporate class
from CFI or issuer name and never authorizes or performs a spreadsheet write.
The 10-column layout was observed on HOME in the 2026-10-31 publication.
The original 9-column fixture layout remains supported for compatibility.
Real archives also contain a historical registration heading and blank padding.
Only recognized fields and verified empty padding are accepted.
"""
from collections import Counter
from datetime import date
from hashlib import sha256
from html.parser import HTMLParser
from io import BytesIO
from pathlib import PurePosixPath
import re
from time import monotonic, sleep
from urllib.parse import urljoin, urlsplit
from urllib.request import build_opener, HTTPRedirectHandler, Request
from urllib.error import URLError
from zipfile import ZipFile

from .security_balance_audit import _isin

PAGE_URL = 'https://www.cbr.ru/registries/rcb/reestr-cb/'
PATH = re.compile(r'/vfs/registers/rcb/list_reestrcb_([0-9]{8})\.zip\Z')
MAX_PAGE_BYTES = 8*1024*1024
MAX_ARCHIVE_BYTES = 96*1024*1024
MAX_XLSX_BYTES = 128*1024*1024
MAX_XML_BYTES = 512*1024*1024
MAX_ROWS = 1000000
MAX_SHEETS = 16
MAX_PHYSICAL_COLUMNS = 64
DOWNLOAD_ATTEMPTS = 2
DOWNLOAD_TIMEOUT_SECONDS = 60
DOWNLOAD_DEADLINE_SECONDS = 180
HEADERS = (
    'Идентификатор ценной бумаги в Банке России', 'ISIN',
    'Регистрационный номер выпуска ценных бумаг', 'CFI',
    'Валюта номинала ценной бумаги', 'ИНН эмитента', 'ОГРН эмитента',
    'Полное наименование эмитента из ЕГРЮЛ', 'Страна эмитента',
)
FIELDS = ('cbr_id','isin','registration','cfi','currency','inn','ogrn',
          'issuer','issuer_country')
# Actual official publication adds a short issuer name before issuer country.
HEADERS_WITH_SHORT_NAME = HEADERS[:-1] + (
    'Краткое наименование эмитента из ЕГРЮЛ', HEADERS[-1],)
FIELDS_WITH_SHORT_NAME = FIELDS[:-1] + ('issuer_short_name', FIELDS[-1])


def _archive_date(url):
    if not isinstance(url,str) or len(url)>512:
        raise ValueError('CBR_ARCHIVE_URL')
    p=urlsplit(url)
    m=PATH.fullmatch(p.path)
    if (p.scheme!='https' or p.netloc not in ('www.cbr.ru','cbr.ru')
            or p.query or p.fragment or m is None):
        raise ValueError('CBR_ARCHIVE_URL')
    s=m[1]
    return date(int(s[:4]),int(s[4:6]),int(s[6:])).isoformat()


class _Links(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.links=set()

    def handle_starttag(self,tag,attrs):
        if tag!='a':
            return
        href=dict(attrs).get('href')
        if not isinstance(href,str):
            return
        url=urljoin(PAGE_URL,href)
        try:
            day=_archive_date(url)
        except ValueError:
            return
        self.links.add((day,url))


def discover_publications(html, *, today):
    if type(today) is not date or not isinstance(html,bytes) or not 0<len(html)<=MAX_PAGE_BYTES:
        raise ValueError('CBR_INDEX_INPUT')
    parser=_Links()
    parser.feed(html.decode('utf-8-sig',errors='strict'))
    parser.close()
    by_day={}
    for day,url in sorted(parser.links):
        if day>today.isoformat():
            continue
        # The two official host spellings are equivalent, but no other URL
        # variants or user-supplied query parameters are accepted.
        canonical='https://www.cbr.ru'+urlsplit(url).path
        if day in by_day and by_day[day]!=canonical:
            raise ValueError('CBR_PUBLICATION_CONFLICT')
        by_day[day]=canonical
    if not by_day or len(by_day)>500:
        raise ValueError('CBR_INDEX_EMPTY_OR_OVERSIZED')
    return [{'publication_date':day,'url':by_day[day]} for day in sorted(by_day,reverse=True)]


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):
        return None


def _fetch_once(url, limit, *, opener=None, clock=monotonic):
    # Only the full index and official dated archives may be requested.
    if url!=PAGE_URL:
        _archive_date(url)
    if limit not in (MAX_PAGE_BYTES,MAX_ARCHIVE_BYTES):
        raise ValueError('CBR_DOWNLOAD_LIMIT')
    client=opener if opener is not None else build_opener(_NoRedirect())
    started=clock()
    req=Request(url,headers={'User-Agent':'MSP-Bonds-Reference/1.0',
                             'Accept-Encoding':'identity'})
    with client.open(req,timeout=DOWNLOAD_TIMEOUT_SECONDS) as response:
        if response.geturl()!=url or response.status!=200:
            raise ValueError('CBR_RESPONSE_IDENTITY')
        length=response.headers.get('Content-Length')
        if length is not None and (not length.isdecimal() or not 0<int(length)<=limit):
            raise ValueError('CBR_RESPONSE_SIZE')
        if response.headers.get('Content-Encoding','identity').lower()!='identity':
            raise ValueError('CBR_RESPONSE_ENCODING')
        output=bytearray()
        while True:
            if clock()-started>DOWNLOAD_DEADLINE_SECONDS:
                raise TimeoutError('CBR_DOWNLOAD_DEADLINE')
            chunk=response.read1(min(65536,limit+1-len(output)))
            if not chunk:
                break
            output.extend(chunk)
            if len(output)>limit:
                raise ValueError('CBR_RESPONSE_SIZE')
        if not output or (length is not None and len(output)!=int(length)):
            raise ValueError('CBR_INCOMPLETE_RESPONSE')
        return bytes(output)


def _fetch(url, limit, *, opener=None, clock=monotonic):
    """Retry transient timeouts only. Never weaken HTTPS or retry bad schemas."""
    for attempt in range(DOWNLOAD_ATTEMPTS):
        try:
            return _fetch_once(url,limit,opener=opener,clock=clock)
        except (TimeoutError, URLError) as exc:
            transient=isinstance(exc,TimeoutError) or isinstance(getattr(exc,'reason',None),TimeoutError)
            if not transient or attempt+1==DOWNLOAD_ATTEMPTS:
                raise
            sleep(3)
    raise RuntimeError('CBR_DOWNLOAD_ATTEMPTS')


def fetch_publication_index(*, today):
    return discover_publications(_fetch(PAGE_URL,MAX_PAGE_BYTES),today=today)


def _members(z,limit,max_entries):
    infos=z.infolist()
    if not 1<=len(infos)<=max_entries or sum(i.file_size for i in infos)>limit:
        raise ValueError('CBR_ZIP_LIMIT')
    names=set()
    for i in infos:
        p=PurePosixPath(i.filename)
        if (p.is_absolute() or '..' in p.parts or '\\' in i.filename
                or ':' in i.filename or i.filename in names or i.flag_bits & 1
                or (i.external_attr>>16)&0o170000==0o120000):
            raise ValueError('CBR_ZIP_MEMBER')
        names.add(i.filename)
    return infos


def _workbook(data):
    if not isinstance(data,bytes) or not 0<len(data)<=MAX_ARCHIVE_BYTES:
        raise ValueError('CBR_ARCHIVE_SIZE')
    with ZipFile(BytesIO(data)) as z:
        infos=_members(z,MAX_XLSX_BYTES,32)
        files=[i for i in infos if not i.is_dir()]
        if len(files)!=1 or not files[0].filename.lower().endswith('.xlsx'):
            raise ValueError('CBR_ARCHIVE_LAYOUT')
        xlsx=z.read(files[0])
        if len(xlsx)!=files[0].file_size:
            raise ValueError('CBR_WORKBOOK_SIZE')
    with ZipFile(BytesIO(xlsx)) as z:
        _members(z,MAX_XML_BYTES,2048)
        if '[Content_Types].xml' not in z.namelist() or 'xl/workbook.xml' not in z.namelist():
            raise ValueError('CBR_WORKBOOK_LAYOUT')
        if any(n.lower().endswith('vbaproject.bin') for n in z.namelist()):
            raise ValueError('CBR_MACRO_WORKBOOK')
    return xlsx


def _text(v):
    if v is None or v=='':
        return None
    if type(v) is int and 0<=v<10**15:
        return str(v)
    if not isinstance(v,str) or len(v)>4096 or v.startswith('=') or any(ord(c)<32 for c in v):
        raise ValueError('CBR_CELL_TYPE')
    return v.strip() or None


def _header(v):
    return ' '.join(v.split()) if isinstance(v,str) else ''


def parse_publication(data, *, url):
    """Parse documented fields, preserving publication-day evidence only."""
    from openpyxl import load_workbook
    day=_archive_date(url)
    raw_digest=sha256(data).hexdigest()
    xlsx=_workbook(data)
    book=load_workbook(BytesIO(xlsx),read_only=True,data_only=False,keep_links=False)
    rows=[]
    counts=Counter()
    try:
        if not 1<=len(book.worksheets)<=MAX_SHEETS:
            raise ValueError('CBR_SHEET_LIMIT')
        for sheet in book.worksheets:
            # Do not silently truncate to the declared dimensions: stream XML
            # rows and enforce our own width and row bounds.
            sheet.reset_dimensions()
            iterator=sheet.iter_rows()
            first=next(iterator,None)
            if first is None:
                raise ValueError('CBR_HEADER_MISSING')
            if len(first)>MAX_PHYSICAL_COLUMNS or any(c.data_type in ('f','e') for c in first):
                raise ValueError('CBR_HEADER_WIDTH_OR_TYPE')
            # The 2025-09-02 and 2026-07-31 publications use the older
            # registration heading. 2026-08-31 has six formatted blank
            # columns after the country field. Only actual empty padding
            # is ignored; unexpected values must never disappear.
            header=list(_header(c.value) for c in first)
            while header and first[len(header)-1].value in (None,''):
                header.pop()
            header=tuple(HEADERS[2] if v=='Номер государственной регистрации выпуска ценных бумаг' else v for v in header)
            numbered=bool(header and header[0]=='№')
            schema=header[1:] if numbered else header
            if schema==HEADERS:
                fields=FIELDS
            elif schema==HEADERS_WITH_SHORT_NAME:
                fields=FIELDS_WITH_SHORT_NAME
            else:
                raise ValueError('CBR_HEADER_MISMATCH')
            width=len(header)
            for n,cells in enumerate(iterator,2):
                counts['physical_rows']+=1
                if counts['physical_rows']>MAX_ROWS or len(cells)>MAX_PHYSICAL_COLUMNS:
                    raise ValueError('CBR_ROW_LIMIT_OR_WIDTH')
                if any(c.data_type in ('f','e') for c in cells):
                    raise ValueError('CBR_FORMULA_OR_ERROR')
                if any(c.value not in (None,'') for c in cells[width:]):
                    raise ValueError('CBR_UNEXPECTED_EXTRA_DATA')
                values=[_text(c.value) for c in cells[:width]]
                values += [None]*(width-len(values))
                if not any(v is not None for v in values):
                    counts['blank_rows']+=1
                    continue
                if numbered:
                    values=values[1:]
                r=dict(zip(fields,values))
                try:
                    _isin(r['isin'])
                except ValueError:
                    counts['missing_or_invalid_isin']+=1
                    continue
                if not r['cbr_id'] or not r['cbr_id'].isdecimal():
                    counts['invalid_cbr_id']+=1
                    continue
                if r['cfi'] is not None and not re.fullmatch('[A-Z]{6}',r['cfi']):
                    counts['invalid_cfi']+=1
                    continue
                rows.append(r|{'source':'CBR','source_url':url,
                               'publication_date':day,'artifact_sha256':raw_digest,
                               'locator':f'{sheet.title}:row={n}'})
                counts['reported_rows']+=1
        if not rows:
            raise ValueError('CBR_NO_REFERENCE_ROWS')
        return {'status':'CBR_PUBLICATION_REPORTED_ONLY','publication_date':day,
                'artifact_sha256':raw_digest,'workbook_sha256':sha256(xlsx).hexdigest(),
                'counts':dict(counts),'records':rows,
                'historical_validity_verified':False,'corporate_scope_verified':False,
                'write_authorized':False,'import_ready':False}
    finally:
        book.close()


def fetch_publication(publication, *, today):
    """Only download a specific publication discovered on the official page."""
    if type(today) is not date or not isinstance(publication,dict) or set(publication)!={'publication_date','url'}:
        raise ValueError('CBR_PUBLICATION_INPUT')
    day=_archive_date(publication['url'])
    if day!=publication['publication_date'] or day>today.isoformat():
        raise ValueError('CBR_PUBLICATION_DATE')
    data=_fetch(publication['url'],MAX_ARCHIVE_BYTES)
    return parse_publication(data,url=publication['url'])


def summarize_publication(result):
    return {k:v for k,v in result.items() if k!='records'}
