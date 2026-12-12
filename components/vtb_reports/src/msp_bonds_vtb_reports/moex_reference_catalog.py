"""Read-only public MOEX catalog acquisition; no portfolio identifiers sent.

Current catalog observations are not proof of historical validity or legal
instrument class. No Google operations, order operations, or account access.
TLS trust is scoped to the verified project CA bundle.
"""
from collections import Counter
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import re
import ssl
from time import monotonic
from urllib.request import build_opener, HTTPSHandler, HTTPRedirectHandler, Request

URL='https://iss.moex.com/iss/securities.json'
MAX_PAGE_BYTES=4*1024*1024
MAX_BUNDLE_BYTES=1024*1024
MAX_TOTAL_BYTES=128*1024*1024
MAX_PAGES=2000
MAX_ROWS=200000
PAGE_SIZE=100
REQUIRED=('secid','shortname','regnumber','name','isin','is_traded',
          'emitent_id','emitent_title','emitent_inn','emitent_okpo',
          'type','group','primary_boardid','marketprice_boardid')
HEX=re.compile(r'[0-9a-f]{64}\Z')


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):
        return None


def verified_context(path,expected_sha256):
    """Use only the explicitly verified local PEM; no system trust changes."""
    if not isinstance(expected_sha256,str) or not HEX.fullmatch(expected_sha256):
        raise ValueError('MOEX_BUNDLE_DIGEST')
    p=Path(path)
    if p.is_symlink() or not p.is_file():
        raise ValueError('MOEX_BUNDLE_PATH')
    with p.open('rb') as f:
        raw=f.read(MAX_BUNDLE_BYTES+1)
    if not 0<len(raw)<=MAX_BUNDLE_BYTES or sha256(raw).hexdigest()!=expected_sha256:
        raise ValueError('MOEX_BUNDLE_DIGEST')
    ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.minimum_version=ssl.TLSVersion.TLSv1_2
    ctx.load_verify_locations(cadata=raw.decode('ascii'))
    return ctx


def page_url(start):
    if type(start) is not int or not 0<=start<=MAX_ROWS:
        raise ValueError('MOEX_PAGE_START')
    return URL+'?iss.meta=off&start='+str(start)+'&limit='+str(PAGE_SIZE)


def _download(start,opener):
    url=page_url(start)
    req=Request(url,headers={'Accept':'application/json','Accept-Encoding':'identity',
                            'User-Agent':'MSP-Bonds-Reference/1.0'})
    with opener.open(req,timeout=60) as response:
        if response.status!=200 or response.geturl()!=url:
            raise ValueError('MOEX_RESPONSE_IDENTITY')
        if response.headers.get('Content-Encoding','identity').lower()!='identity':
            raise ValueError('MOEX_RESPONSE_ENCODING')
        raw=response.read(MAX_PAGE_BYTES+1)
        if not 0<len(raw)<=MAX_PAGE_BYTES:
            raise ValueError('MOEX_PAGE_SIZE')
        length=response.headers.get('Content-Length')
        if length is not None and (not length.isdecimal() or int(length)!=len(raw)):
            raise ValueError('MOEX_INCOMPLETE_PAGE')
        return raw


def parse_page(raw,start):
    """Strictly bind each reported row to its original page and row number."""
    url=page_url(start)
    if not isinstance(raw,bytes) or not 0<len(raw)<=MAX_PAGE_BYTES:
        raise ValueError('MOEX_PAGE_SIZE')
    obj=json.loads(raw.decode('utf-8-sig'))
    block=obj['securities']
    columns=block['columns']; rows=block['data']
    if (not isinstance(columns,list) or len(columns)>64
            or not all(isinstance(c,str) for c in columns)
            or len(set(columns))!=len(columns) or not set(REQUIRED)<=set(columns)
            or not isinstance(rows,list) or len(rows)>PAGE_SIZE):
        raise ValueError('MOEX_PAGE_SCHEMA')
    output=[]; digest=sha256(raw).hexdigest()
    for i,values in enumerate(rows):
        if not isinstance(values,list) or len(values)!=len(columns):
            raise ValueError('MOEX_ROW_SCHEMA')
        r=dict(zip(columns,values))
        if any(v is not None and type(v) not in (str,int) for v in (r[k] for k in REQUIRED)):
            raise ValueError('MOEX_ROW_TYPE')
        if any(isinstance(v,str) and (len(v)>4096 or any(ord(c)<32 for c in v))
               for v in (r[k] for k in REQUIRED)):
            raise ValueError('MOEX_ROW_TEXT')
        if not isinstance(r['secid'],str) or not r['secid'].strip():
            raise ValueError('MOEX_SECID')
        output.append({k:r[k] for k in REQUIRED}|{'source':'MOEX','source_url':url,
                      'artifact_sha256':digest,'locator':'securities:row='+str(i)})
    return output


def acquire_catalog(bundle,expected_sha256,*,fetch=None):
    """Read the whole reported catalog, including records without an ISIN.

    Continue until an empty page, not merely a short page. Duplicate page
    payloads and repeated row identities block completion. No partial result
    is represented as a complete catalog. Pages are private original bytes.
    """
    if fetch is None:
        ctx=verified_context(bundle,expected_sha256)
        opener=build_opener(NoRedirect(),HTTPSHandler(context=ctx))
        fetch=lambda start:_download(start,opener)
    started=datetime.now(timezone.utc).isoformat()
    start=0; total_bytes=0; pages=[]; records=[]; seen_pages=set(); seen_rows=set()
    for _ in range(MAX_PAGES):
        raw=fetch(start)
        rows=parse_page(raw,start)
        digest=sha256(raw).hexdigest()
        total_bytes+=len(raw)
        if total_bytes>MAX_TOTAL_BYTES or digest in seen_pages:
            raise ValueError('MOEX_CATALOG_LIMIT_OR_REPEATED_PAGE')
        seen_pages.add(digest)
        pages.append({'start':start,'sha256':digest,'raw':raw})
        if not rows:
            return {'status':'MOEX_CATALOG_REPORTED_ONLY','started_utc':started,
                    'finished_utc':datetime.now(timezone.utc).isoformat(),
                    'pages':pages,'records':records,'record_count':len(records),
                    'page_count':len(pages),'artifact_bytes':total_bytes,
                    'group_counts':dict(Counter(str(r['group']) for r in records)),
                    'historical_validity_verified':False,'corporate_scope_verified':False,
                    'write_authorized':False,'import_ready':False}
        for row in rows:
            key=tuple(row[k] for k in REQUIRED)
            if key in seen_rows:
                raise ValueError('MOEX_CATALOG_REPEATED_ROW')
            seen_rows.add(key)
            records.append(row)
        start+=len(rows)
        if start>MAX_ROWS:
            raise ValueError('MOEX_CATALOG_ROW_LIMIT')
    raise ValueError('MOEX_CATALOG_PAGE_LIMIT')


def summarize_catalog(result):
    return {k:v for k,v in result.items() if k not in ('pages','records')}
