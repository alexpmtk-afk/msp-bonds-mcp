"""Resumable public HTML reference catalog. No portfolio fields in requests.

The form and table schema were observed in the HOME capture of 2026-12-12.
Current reported categories do not establish historical class validity.
The downloader has finite per-run budgets; an incomplete run is resumable.
"""
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from hashlib import sha256
from html.parser import HTMLParser
import http.client
from pathlib import Path
import re
import sqlite3
import ssl
import time
from urllib.parse import urlencode

from .moex_reference_catalog import verified_context

HOST='www.moex.com'
PATH='/ru/spot/issues.aspx'
URL='https://'+HOST+PATH
HEADER=('№','Тип инструмента','Краткое наименование','Код в торговой системе','Номер гос. регистрации','ISIN')
MAX_PAGE=2*1024*1024
MAX_PAGES=2000
MAX_CACHE=512*1024*1024
PAGE_SIZE=50
PAGE_LINK=re.compile(r'javascript:fChPage\((\d+)\)\s*;?\Z')
RETRYABLE={408,429,500,502,503,504}
BACKOFF=(2,5,15,30,60)


class RetryableResponse(Exception):
    def __init__(self,status,delay=0):
        self.status=status
        self.delay=delay
        super().__init__('HTTP_'+str(status))


def retry_after(value,now=None):
    if not value:return 0
    if value.isascii() and value.isdecimal():
        return min(int(value[:12]),86400*365)
    try:
        d=parsedate_to_datetime(value)
        if d.tzinfo is None:return 0
        return max(0,(d-(now or datetime.now(timezone.utc))).total_seconds())
    except (ValueError,TypeError,OverflowError):return 0


def retry_read(fetch,*,deadline,clock=time.monotonic,sleep=time.sleep,on_server_delay=None):
    """Retry transient transport/status errors only; never downgrade TLS.

    A server-requested delay longer than the run budget defers to the caller.
    Invalid schema, HTTP 403, authentication and certificate errors fail closed.
    """
    for i in range(len(BACKOFF)+1):
        if clock()>=deadline:return None,'RUN_BUDGET'
        try:return fetch(),None
        except ssl.SSLError:raise
        except (TimeoutError,ConnectionError,http.client.IncompleteRead,
                http.client.RemoteDisconnected,RetryableResponse) as exc:
            if isinstance(exc,RetryableResponse) and exc.delay>0 and on_server_delay is not None:
                on_server_delay(exc.delay)
            if i==len(BACKOFF):return None,type(exc).__name__
            delay=max(BACKOFF[i],getattr(exc,'delay',0))
            if clock()+delay>=deadline:return None,'RETRY_DEFERRED'
            sleep(delay)
    raise AssertionError('UNREACHABLE')


class PublicTransport:
    """One reusable HTTPS connection, pinned project trust, fixed origin."""
    def __init__(self,bundle,digest):
        self.ctx=verified_context(bundle,digest)
        self.conn=None
    def close(self):
        if self.conn is not None:self.conn.close();self.conn=None
    def fetch(self,page):
        if type(page) is not int or not 1<=page<=MAX_PAGES:
            raise ValueError('PAGE_NUMBER')
        payload=urlencode({'pge':page,'issrch':'1','exsstr':'','sstr':''})
        try:
            if self.conn is None:
                self.conn=http.client.HTTPSConnection(HOST,timeout=15,context=self.ctx)
                self.conn.connect()
            self.conn.sock.settimeout(60)
            self.conn.request('GET' if page==1 else 'POST',PATH,body=None if page==1 else payload,headers={
                'Content-Type':'application/x-www-form-urlencoded',
                'Accept':'text/html','Accept-Encoding':'identity',
                'Referer':URL,'User-Agent':'MSP-Bonds-Reference/1.0'})
            with self.conn.getresponse() as r:
                if r.status in RETRYABLE:
                    raise RetryableResponse(r.status,retry_after(r.getheader('Retry-After')))
                if r.status!=200:raise ValueError('HTTP_'+str(r.status))
                if r.getheader('Content-Encoding','identity').lower()!='identity':
                    raise ValueError('CONTENT_ENCODING')
                if 'text/html' not in r.getheader('Content-Type','').lower():
                    raise ValueError('CONTENT_TYPE')
                raw=bytearray();start=time.monotonic()
                while True:
                    if time.monotonic()-start>180:raise TimeoutError('BODY_DEADLINE')
                    chunk=r.read1(65536)
                    if not chunk:break
                    raw.extend(chunk)
                    if len(raw)>MAX_PAGE:raise ValueError('PAGE_BYTES')
                length=r.getheader('Content-Length')
                if length is not None and (not length.isdecimal() or int(length)!=len(raw)):
                    raise http.client.IncompleteRead(bytes(raw))
                if r.will_close:self.close()
                return bytes(raw)
        except BaseException:
            self.close()
            raise


class CatalogParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tables=[];self.matches=[];self.links=set();self.forms=[]
        self.form=None;self.pager=False
        self.active_pages=[];self.active_text=None;self.totals=[];self.total_text=None
    def handle_starttag(self,tag,attrs):
        a=dict(attrs)
        if tag=='span' and 'pnav_act' in a.get('class','').split():
            self.active_text=[]
        if tag=='p' and 'mt15' in a.get('class','').split():
            self.total_text=[]
        if tag=='form':
            self.form={} if a.get('name')=='issuesearchfm' and a.get('method','').lower()=='post' and a.get('action')==PATH else None
        elif tag=='input' and self.form is not None:
            n=a.get('name')
            if n in ('pge','issrch','exsstr','sstr'):
                if n in self.form:raise ValueError('FORM_DUPLICATE')
                self.form[n]=a.get('value','')
        elif tag=='a':
            m=PAGE_LINK.fullmatch(a.get('href') or '')
            if m:self.links.add(int(m[1]))
        elif tag=='table':
            if len(self.tables)>=16:raise ValueError('HTML_DEPTH')
            self.tables.append({'row':None,'cell':None,'rows':[],'text':[]})
        elif self.tables:
            t=self.tables[-1]
            if tag=='tr':t['row']=[];t['cell']=None
            elif tag in ('td','th') and t['row'] is not None:t['cell']=[]
    def handle_data(self,data):
        if self.active_text is not None:self.active_text.append(data)
        if self.total_text is not None:self.total_text.append(data)
        if self.tables:
            t=self.tables[-1];t['text'].append(data)
            if t['cell'] is not None:t['cell'].append(data)
    def handle_endtag(self,tag):
        if tag=='span' and self.active_text is not None:
            self.active_pages.append(''.join(self.active_text).strip());self.active_text=None
        if tag=='p' and self.total_text is not None:
            value=' '.join(''.join(self.total_text).split());self.total_text=None
            m=re.search(r'Найдено записей:\s*([0-9 ]+)\Z',value)
            if m:self.totals.append(int(m[1].replace(' ','')))
        if tag=='form' and self.form is not None:
            self.forms.append(self.form);self.form=None
        if not self.tables:return
        t=self.tables[-1]
        if tag in ('td','th') and t['cell'] is not None:
            t['row'].append(' '.join(''.join(t['cell']).split()));t['cell']=None
        elif tag=='tr' and t['row'] is not None:
            t['rows'].append(t['row']);t['row']=None;t['cell']=None
            if len(t['rows'])>10000:raise ValueError('TABLE_LIMIT')
        elif tag=='table':
            if 'Страницы:' in ''.join(t['text']):self.pager=True
            if t['rows'] and tuple(t['rows'][0])==HEADER:self.matches.append(t['rows'][1:])
            self.tables.pop()


def parse_page(raw,page):
    if type(page) is not int or not 1<=page<=MAX_PAGES:raise ValueError('PAGE_NUMBER')
    if not isinstance(raw,bytes) or not 0<len(raw)<=MAX_PAGE:raise ValueError('PAGE_BYTES')
    p=CatalogParser();p.feed(raw.decode('utf-8-sig'));p.close()
    if p.tables or len(p.matches)!=1 or len(p.forms)!=1 or not p.pager:
        raise ValueError('CATALOG_SCHEMA')
    # The returned hidden field is a form input, not proof of the page
    # actually rendered. Require the visible pager and empty search instead.
    form=p.forms[0]
    if (set(form)!={'pge','issrch','exsstr','sstr'}
            or not re.fullmatch(r'[0-9]{1,4}',form['pge'])
            or not 1<=int(form['pge'])<=MAX_PAGES
            or form['issrch'] not in ('0','1') or form['exsstr'] or form['sstr']):
        raise ValueError('FORM_SEARCH_BINDING')
    if not p.active_pages or set(p.active_pages)!={str(page)}:
        raise ValueError('VISIBLE_PAGE_BINDING')
    if not p.totals or len(set(p.totals))!=1 or not 1<=p.totals[0]<=MAX_PAGES*PAGE_SIZE:
        raise ValueError('VISIBLE_TOTAL_BINDING')
    total=p.totals[0]
    expected_rows=min(PAGE_SIZE,total-(page-1)*PAGE_SIZE)
    if expected_rows<=0:raise ValueError('PAGE_OUTSIDE_TOTAL')
    rows=[];issuer='';numbers=[]
    for r in p.matches[0]:
        if len(r)==2 and not r[0]:
            issuer=r[1];continue
        if len(r)!=6 or not re.fullmatch(r'\d+\.',r[0]) or not r[3]:
            raise ValueError('CATALOG_ROW')
        numbers.append(int(r[0][:-1]))
        # Observed in the verified public catalog capture of 2026-12-15:
        # three structurally valid numbered rows have an empty reported type.
        # Preserve empty fields as source evidence. Do not assign a type or
        # infer identity from the trading code, issuer or neighboring rows.
        record=dict(zip(('reported_type','shortname','secid','registration','isin'),r[1:]))|{'issuer':issuer,'row':numbers[-1]}
        record['missing_reference_fields']=[key for key in ('reported_type','registration','isin','issuer') if not record[key]]
        record['reported_type_available']=bool(record['reported_type'])
        rows.append(record)
    if len(rows)!=expected_rows:raise ValueError('CATALOG_ROW_COUNT')
    if numbers!=list(range(numbers[0],numbers[0]+len(rows))) or numbers[0] not in (1,(page-1)*PAGE_SIZE+1):
        raise ValueError('ROW_SEQUENCE')
    future={n for n in p.links if n>page}
    last=(total+PAGE_SIZE-1)//PAGE_SIZE
    if any(not 1<=n<=last for n in p.links) or (page<last and page+1 not in future) or (page==last and future):
        raise ValueError('PAGINATION_TOTAL_MISMATCH')
    return {'rows':rows,'next_page':page+1 if page<last else None,'page':page,'reported_total':total,
            'missing_reported_type_rows':sum(not r['reported_type_available'] for r in rows),
            'historical_validity_verified':False,
            'sha256':sha256(raw).hexdigest(),
            'row_digest':sha256(repr([tuple(r[k] for k in ('reported_type','shortname','secid','registration','isin')) for r in rows]).encode()).hexdigest()}


def _init(db):
    if not isinstance(db,sqlite3.Connection) or db.in_transaction:raise ValueError('DEDICATED_IDLE_CACHE')
    tables={r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type IN ('table','view','trigger') AND name NOT LIKE 'sqlite_%'")}
    version=db.execute('PRAGMA user_version').fetchone()[0]
    if not tables and version==0:
        with db:
            db.execute('CREATE TABLE issue_pages (page INTEGER PRIMARY KEY, digest TEXT NOT NULL, row_digest TEXT NOT NULL UNIQUE, raw BLOB NOT NULL)')
            db.execute('CREATE TABLE issue_retry (id INTEGER PRIMARY KEY CHECK(id=1), not_before REAL NOT NULL)')
            db.execute('PRAGMA user_version=2')
    elif tables=={'issue_pages'} and version==1:
        with db:
            db.execute('CREATE TABLE issue_retry (id INTEGER PRIMARY KEY CHECK(id=1), not_before REAL NOT NULL)')
            db.execute('PRAGMA user_version=2')
    elif tables!={'issue_pages','issue_retry'} or version!=2:raise ValueError('CACHE_SCHEMA')


def load_checkpoint(db):
    """Validate all stored bytes and page continuity before resuming."""
    _init(db)
    next_page=1;rows=0;size=0;seen=set();total=None
    for page,digest,row_digest,raw in db.execute('SELECT page,digest,row_digest,raw FROM issue_pages ORDER BY page'):
        if page!=next_page:raise ValueError('CACHE_PAGE_SEQUENCE')
        parsed=parse_page(raw,page)
        if parsed['sha256']!=digest or parsed['row_digest']!=row_digest or row_digest in seen:
            raise ValueError('CACHE_PAGE_INTEGRITY')
        if total is None:total=parsed['reported_total']
        elif total!=parsed['reported_total']:raise ValueError('CACHE_TOTAL_CHANGED')
        seen.add(row_digest);rows+=len(parsed['rows']);size+=len(raw);next_page=parsed['next_page']
        if size>MAX_CACHE:raise ValueError('CACHE_SIZE')
    return next_page,rows,size,seen


def run_catalog(db,fetch,*,run_seconds=600,max_pages=25,clock=time.monotonic,sleep=time.sleep,wall_clock=time.time):
    """Bounded on-demand run; persist each verified page before advancing.

    No partial page is committed. A completed page walk is not a guarantee of
    a coherent historical snapshot: the provider may change its live catalog.
    """
    if type(max_pages) is not int or not 1<=max_pages<=MAX_PAGES or not 1<=run_seconds<=3600:
        raise ValueError('RUN_LIMIT')
    next_page,rows,size,seen=load_checkpoint(db)
    deadline=clock()+run_seconds
    reason=None;added=0;source_changed=False;anchors_checked=0
    first=db.execute('SELECT raw FROM issue_pages WHERE page=1').fetchone()
    total=parse_page(first[0],1)['reported_total'] if first else None
    missing_type_rows=sum(parse_page(raw,page)['missing_reported_type_rows']
                          for page,raw in db.execute('SELECT page,raw FROM issue_pages ORDER BY page'))
    def defer(delay):
        # A Retry-After restriction survives process restart. Do not retry
        # earlier just because the next MCP invocation has a fresh budget.
        with db:
            db.execute('INSERT INTO issue_retry VALUES(1,?) ON CONFLICT(id) DO UPDATE SET not_before=max(not_before,excluded.not_before)',(wall_clock()+delay,))
    def fetch_with_checkpoint(page):
        saved=db.execute('SELECT not_before FROM issue_retry WHERE id=1').fetchone()
        delay=max(0,saved[0]-wall_clock()) if saved else 0
        if delay:
            if clock()+delay>=deadline:
                return None,'RETRY_DEFERRED'
            sleep(delay)
        return retry_read(lambda:fetch(page),deadline=deadline,clock=clock,sleep=sleep,on_server_delay=defer)
    # Live offset-based pagination is mutable. Re-read only the first and
    # last saved pages when resuming an incomplete walk. Do not mix a known
    # changed generation with the previously stored bytes.
    if next_page is not None and next_page>1:
        for anchor in sorted({1,next_page-1}):
            old=db.execute('SELECT raw FROM issue_pages WHERE page=?',(anchor,)).fetchone()[0]
            raw,reason=fetch_with_checkpoint(anchor)
            if raw is None:break
            previous=parse_page(old,anchor)
            current=parse_page(raw,anchor)
            anchors_checked+=1
            if (previous['rows']!=current['rows']
                    or previous['next_page']!=current['next_page']
                    or previous['reported_total']!=current['reported_total']):
                source_changed=True;reason='SOURCE_CHECKPOINT_CHANGED';break
    while next_page is not None and added<max_pages and reason is None:
        raw,reason=fetch_with_checkpoint(next_page)
        if raw is None:break
        parsed=parse_page(raw,next_page)
        if total is None:total=parsed['reported_total']
        elif total!=parsed['reported_total']:
            source_changed=True;reason='SOURCE_TOTAL_CHANGED';break
        if parsed['row_digest'] in seen:raise ValueError('REPEATED_PAGE_CONTENT')
        if size+len(raw)>MAX_CACHE:raise ValueError('CACHE_SIZE')
        with db:
            db.execute('INSERT INTO issue_pages VALUES(?,?,?,?)',(next_page,parsed['sha256'],parsed['row_digest'],raw))
            db.execute('DELETE FROM issue_retry WHERE id=1')
        missing_type_rows+=parsed['missing_reported_type_rows']
        seen.add(parsed['row_digest']);rows+=len(parsed['rows']);size+=len(raw)
        next_page=parsed['next_page'];added+=1
    saved=db.execute('SELECT not_before FROM issue_retry WHERE id=1').fetchone()
    return {'status':('CATALOG_REFRESH_REQUIRED' if source_changed else
                       'CATALOG_WALK_COMPLETE' if next_page is None else 'CATALOG_RESUME_PENDING'),
            'next_page':next_page,'pages_saved':len(seen),'rows_saved':rows,'pages_added':added,
            'checkpoint_pages_revalidated':anchors_checked,
            'reported_total':total,
            'missing_reported_type_rows':missing_type_rows,
            'source_checkpoint_changed':source_changed,
            'coherent_provider_snapshot_verified':False,
            'reason':None if next_page is None else reason or 'RUN_PAGE_BUDGET',
            'resume_not_before_utc':datetime.fromtimestamp(saved[0],timezone.utc).isoformat() if saved else None,
            'historical_validity_verified':False,'write_authorized':False,'import_ready':False}


MAX_GENERATIONS=8
GENERATION_NAME=re.compile(r'issues-(\d{4})\.sqlite3\Z')


def run_versioned_catalog(directory,fetch,*,run_seconds=600,max_pages=25,
                          clock=time.monotonic,sleep=time.sleep,wall_clock=time.time):
    """Own one dedicated local cache directory; serialize generation selection.

    Never delete or overwrite a previous generation. When the source changes,
    immediately start one new generation within the remaining invocation
    budget. A crash after creating its file is recoverable on the next call.
    An exhausted retention limit is an explicit status, not silent eviction.
    """
    if type(max_pages) is not int or not 1<=max_pages<=MAX_PAGES or not 1<=run_seconds<=3600:
        raise ValueError('RUN_LIMIT')
    root=Path(directory)
    if not root.is_absolute() or root.is_symlink() or root.resolve()!=root:
        raise ValueError('DEDICATED_CACHE_PATH')
    root.mkdir(exist_ok=True)
    guard=root/'generation-lock.sqlite3'
    if guard.is_symlink() or (guard.exists() and not guard.is_file()):
        raise ValueError('CACHE_LOCK_PATH')
    if guard.exists() and guard.stat().st_nlink!=1:
        raise ValueError('CACHE_LOCK_PATH')
    guard_journal=root/'generation-lock.sqlite3-journal'
    if (guard_journal.is_symlink() or
            (guard_journal.exists() and (not guard_journal.is_file()
             or guard_journal.stat().st_nlink!=1 or not guard.exists()))):
        raise ValueError('CACHE_LOCK_JOURNAL_PATH')
    lock=sqlite3.connect(guard,timeout=0)
    try:
        try:lock.execute('BEGIN IMMEDIATE')
        except sqlite3.OperationalError as exc:
            if getattr(exc,'sqlite_errorcode',None)==sqlite3.SQLITE_BUSY:
                return {'status':'CATALOG_RESUME_PENDING','reason':'CACHE_IN_USE',
                        'write_authorized':False,'import_ready':False}
            raise
        if lock.execute("SELECT COUNT(*) FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'").fetchone()[0]:
            raise ValueError('CACHE_LOCK_SCHEMA')
        generations=[];journals=[]
        for p in root.iterdir():
            if p==guard:continue
            if p.is_symlink() or not p.is_file() or p.stat().st_nlink!=1:
                raise ValueError('CACHE_DIRECTORY_CONTENT')
            if p==guard_journal:continue
            m=GENERATION_NAME.fullmatch(p.name)
            if m:
                generations.append(int(m[1]));continue
            # A rollback journal left by a crash belongs to SQLite. Never
            # remove it manually: opening the associated DB recovers it.
            m=re.fullmatch(r'issues-(\d{4})\.sqlite3-journal',p.name)
            if m:
                journals.append(int(m[1]));continue
            raise ValueError('CACHE_DIRECTORY_CONTENT')
        if any(n not in generations for n in journals):
            raise ValueError('ORPHAN_CACHE_JOURNAL')
        generations.sort()
        if generations!=list(range(1,len(generations)+1)) or len(generations)>MAX_GENERATIONS:
            raise ValueError('GENERATION_SEQUENCE')
        if journals and any(n!=generations[-1] for n in journals):
            raise ValueError('INACTIVE_GENERATION_JOURNAL')
        deadline=clock()+run_seconds
        def run(number,budget):
            path=root/f'issues-{number:04d}.sqlite3'
            db=sqlite3.connect(path)
            try:
                return run_catalog(db,fetch,run_seconds=budget,max_pages=max_pages,
                                   clock=clock,sleep=sleep,wall_clock=wall_clock)
            finally:db.close()
        generation=generations[-1] if generations else 1
        result=run(generation,run_seconds)
        previous=None
        if result['status']=='CATALOG_REFRESH_REQUIRED':
            remaining=deadline-clock()
            if generation>=MAX_GENERATIONS:
                return result|{'reason':'GENERATION_RETENTION_LIMIT',
                               'generation':generation,'new_generation_created':False}
            if remaining>=1:
                previous=generation
                generation+=1
                result=run(generation,min(run_seconds,remaining))
        return result|{'generation':generation,'previous_generation':previous,
                       'new_generation_created':previous is not None}
    finally:
        if lock.in_transaction:lock.rollback()
        lock.close()


# Installed only in the project runtime. A CA rotation requires a reviewed
# configuration/code update; never trust a replacement PEM merely by its name.
HOME_BUNDLE_SHA256='bde698e5fca879f93cd5ce51d0966f42d6e1f9398d8f679d001fe10091522ad5'


def run_home_issues_catalog():
    """Internal on-demand entry point; no caller-supplied path, URL or trust."""
    from msp_bonds_mcp.core.paths import runtime_dir
    root=runtime_dir().resolve(strict=True)
    transport=PublicTransport(root/'moex_tls'/'moex_ca_bundle.pem',HOME_BUNDLE_SHA256)
    try:
        return run_versioned_catalog(root/'moex_issues_cache',transport.fetch)
    finally:
        transport.close()
