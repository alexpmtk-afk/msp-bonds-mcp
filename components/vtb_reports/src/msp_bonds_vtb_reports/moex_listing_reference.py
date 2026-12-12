"""Public MOEX listing evidence, tested against the actual 2026-12-12 page on HOME.

The listing provides current reported categories and registration dates, not
historical class validity. Match exact registration strings only. No account
operations, sheet writes, or portfolio identifiers in the HTTP request.
"""
from collections import Counter, defaultdict
from datetime import datetime, timezone
from hashlib import sha256
from html.parser import HTMLParser
import re
from time import monotonic
from urllib.request import build_opener, HTTPSHandler, Request

from .moex_reference_catalog import NoRedirect, verified_context
from .security_scope_review import review_security_scope

LIST_URL='https://www.moex.com/ru/listing/tradeseclist/?ql=all'
LIMIT=32*1024*1024
MAX_ROWS=100000
MAX_CELLS=128

class ListingParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack=[];self.records=[];self.headers=0;self.table=0
        self.skipped=0
    def handle_starttag(self,tag,attrs):
        if tag=='table':
            if len(self.stack)>=16:raise ValueError('HTML_DEPTH')
            self.table+=1
            self.stack.append({'id':self.table,'schema':False,'row':None,'cell':None,'rows':0})
        elif self.stack:
            t=self.stack[-1]
            if tag=='tr':t['row']=[];t['cell']=None
            elif tag in ('td','th') and t['row'] is not None:t['cell']=[]
            elif tag=='br' and t['cell'] is not None:t['cell'].append(' ')
    def handle_data(self,data):
        if self.stack and self.stack[-1]['cell'] is not None:
            self.stack[-1]['cell'].append(data)
    def handle_endtag(self,tag):
        if not self.stack:return
        t=self.stack[-1]
        if tag in ('td','th') and t['cell'] is not None:
            t['row'].append(' '.join(''.join(t['cell']).split()));t['cell']=None
            if len(t['row'])>MAX_CELLS:raise ValueError('LISTING_CELL_LIMIT')
        elif tag=='tr' and t['row'] is not None:
            r=t['row'];t['row']=None;t['cell']=None;t['rows']+=1
            if len(r)>=4 and 'наименование эмитента' in r[1].lower() and 'вид, категория' in r[2].lower() and 'регистрационный номер' in r[3].lower():
                t['schema']=True;self.headers+=1
            elif t['schema'] and len(r)>=4 and r[0].strip().isdigit():
                m=re.fullmatch(r'(.+?)\s+от\s+(\d{2}\.\d{2}\.\d{4})',r[3])
                day=None
                if m:
                    try:day=datetime.strptime(m[2],'%d.%m.%Y').date().isoformat()
                    except ValueError:pass
                if day and m[1].strip() and r[2]:
                    self.records.append({'registration':m[1].strip(),'reported_type':r[2],
                        'issuer':r[1],'registration_date':day,
                        'locator':f"table={t['id']};row={t['rows']}"})
                else:self.skipped+=1
                if len(self.records)+self.skipped>MAX_ROWS:raise ValueError('LISTING_ROWS_LIMIT')
        elif tag=='table':self.stack.pop()

def parse_listing(raw):
    if not isinstance(raw,bytes) or not 0<len(raw)<=LIMIT:raise ValueError('LISTING_SIZE')
    try:html=raw.decode('utf-8-sig')
    except UnicodeDecodeError:html=raw.decode('cp1251')
    parser=ListingParser();parser.feed(html);parser.close()
    if not parser.headers or not parser.records or parser.stack:raise ValueError('LISTING_SCHEMA_NOT_FOUND_OR_INCOMPLETE')
    return {'status':'MOEX_LISTING_REPORTED_ONLY','source_url':LIST_URL,
            'artifact_sha256':sha256(raw).hexdigest(),'records':parser.records,
            'rows_with_registration':len(parser.records),'rows_without_parsed_registration':parser.skipped,
            'historical_validity_verified':False,'corporate_scope_verified':False,'write_authorized':False}

def acquire_listing(bundle,expected_sha256):
    ctx=verified_context(bundle,expected_sha256)
    opener=build_opener(NoRedirect(),HTTPSHandler(context=ctx))
    req=Request(LIST_URL,headers={'Accept':'text/html','Accept-Encoding':'identity','User-Agent':'MSP-Bonds-Reference/1.0'})
    with opener.open(req,timeout=60) as r:
        if r.status!=200 or r.geturl()!=LIST_URL:raise ValueError('LISTING_RESPONSE_IDENTITY')
        if r.headers.get('Content-Encoding','identity').lower()!='identity':raise ValueError('LISTING_ENCODING')
        buf=bytearray();start=monotonic()
        while True:
            if monotonic()-start>180:raise TimeoutError('LISTING_DOWNLOAD_DEADLINE')
            chunk=r.read(65536)
            if not chunk:break
            buf.extend(chunk)
            if len(buf)>LIMIT:raise ValueError('LISTING_SIZE')
        length=r.headers.get('Content-Length')
        if length is not None and (not length.isdecimal() or int(length)!=len(buf)):raise ValueError('LISTING_INCOMPLETE')
    raw=bytes(buf);result=parse_listing(raw)
    return result|{'raw':raw,'observed_utc':datetime.now(timezone.utc).isoformat()}

def compare_listing(audit,publication,listing_raw):
    """Distinguish absent registration evidence from multiple candidates.

    Only previously verified CBR comparison output and native report audit
    may be supplied. No current listing row proves a past class or authorizes
    a write. Retain the source-side group restrictions.
    """
    scope=review_security_scope(audit)
    if scope.get('status')!='SECURITY_SCOPE_REVIEW_ONLY':raise ValueError('NATIVE_AUDIT_REQUIRED')
    if publication.get('status')!='CBR_IDENTITY_COMPARISON_ONLY' or publication.get('write_authorized') is not False:
        raise ValueError('CBR_COMPARISON_REQUIRED')
    listing=parse_listing(listing_raw)
    wanted={x['isin'] for x in scope['worklist']}
    groups={g['candidate_group_id']:g for g in audit['audit']}
    native=defaultdict(set);cbregs=defaultdict(set);by_reg=defaultdict(set)
    for g in groups.values():
        for obs in g['observations']:
            r=obs.get('reported_registration')
            if r:native[obs['identity']['isin']].add(r)
    seen=set()
    for d in publication['decisions']:
        gid=d['group_id'];g=groups.get(gid)
        if g is None or gid in seen or d['isin']!=g['observations'][0]['identity']['isin'] or d['date']!=g['observations'][0]['identity']['date']:
            raise ValueError('CBR_GROUP_BINDING')
        seen.add(gid)
        for r in d['earlier_or_same_day_evidence']+d['later_evidence']:
            if r['isin']!=d['isin']:raise ValueError('CBR_ISIN_BINDING')
            if r['registration']:cbregs[d['isin']].add(r['registration'])
    if seen!=set(groups):raise ValueError('CBR_GROUP_COVERAGE')
    # Nearest publications may omit an issue found in another selected
    # archive. Use all validated registration evidence for current listing
    # matching, never to backdate a class or a historical group match.
    evidence=publication.get('private_registration_evidence')
    if not isinstance(evidence,dict) or set(evidence)!=wanted:
        raise ValueError('CBR_REGISTRATION_EVIDENCE_REQUIRED')
    for isin,rows in evidence.items():
        if not isinstance(rows,list) or len(rows)>MAX_ROWS:
            raise ValueError('CBR_REGISTRATION_EVIDENCE_LIMIT')
        for r in rows:
            if (set(r)!={'registration','publication_date','artifact_sha256','locator'}
                    or not isinstance(r['registration'],str) or not r['registration']
                    or not re.fullmatch(r'[0-9a-f]{64}',r['artifact_sha256'])
                    or not isinstance(r['locator'],str) or not r['locator']):
                raise ValueError('CBR_REGISTRATION_EVIDENCE_INVALID')
            if datetime.strptime(r['publication_date'],'%Y-%m-%d').date().isoformat()!=r['publication_date']:
                raise ValueError('CBR_REGISTRATION_EVIDENCE_DATE')
            cbregs[isin].add(r['registration'])
    for r in listing['records']:
        by_reg[r['registration']].add((r['reported_type'],r['issuer'],r['registration_date']))
    reverse=defaultdict(set)
    for isin in wanted:
        for reg in native[isin]|cbregs[isin]:reverse[reg].add(isin)
    out=Counter();types=Counter();details=[]
    dated_matches={'SAME_DATE_IDENTITY_REPORTED','EARLIER_IDENTITY_REPORTED'}
    dated_compatible={d['isin'] for d in publication['decisions'] if d['status'] in dated_matches}
    current_candidates=set()
    for isin in sorted(wanted):
        n=native[isin];c=cbregs[isin];reg=None;matches=set()
        if len(n)>1:status='MULTIPLE_NATIVE_REGISTRATIONS'
        elif n and c and not n<=c:status='NATIVE_CBR_DISAGREEMENT'
        elif not (n or c):status='NO_REGISTRATION_EVIDENCE'
        elif len(n or c)>1:status='MULTIPLE_CBR_REGISTRATIONS'
        else:
            reg=next(iter(n or c));matches=by_reg.get(reg,set())
            if len(reverse[reg])!=1:status='SHARED_REGISTRATION'
            elif not matches:status='NOT_IN_LISTING'
            elif len(matches)!=1:status='LISTING_VARIANTS'
            else:
                status='REGISTRATION_MATCH_CANDIDATE'
                types[next(iter(matches))[0]]+=1
                current_candidates.add(isin)
        out[status]+=1
        details.append({'isin':isin,'status':status,'registration':reg,
                        'native_registrations':sorted(n),'cbr_registrations':sorted(c),
                        'listing_matches':sorted(matches)})
    return {'status':'MOEX_LISTING_COMPARISON_ONLY','unique_isins':len(wanted),
            'artifact_sha256':listing['artifact_sha256'],'dispositions':dict(out),
            'reported_types':dict(types),'details':details,
            'cbr_compatible_at_some_source_date':len(dated_compatible),
            'listing_candidates':len(current_candidates),
            'listing_additional_candidates':len(current_candidates-dated_compatible),
            'combined_identity_candidates':len(current_candidates|dated_compatible),
            'remaining_without_identity_candidate':len(wanted-(current_candidates|dated_compatible)),
            # Every original date still needs independent class evidence.
            'historical_class_review_groups':len(groups),
            'private_identity_worklist':[
                {'isin':d['isin'],'reason':d['status'],'native_registrations':d['native_registrations'],
                 'cbr_registrations':d['cbr_registrations']}
                for d in details if d['isin'] not in (current_candidates|dated_compatible)],
            'historical_validity_verified':False,'corporate_scope_verified':False,
            'write_authorized':False,'import_ready':False}

def summarize_listing(result):
    return {k:v for k,v in result.items() if k not in ('records','raw','details','private_identity_worklist')}
