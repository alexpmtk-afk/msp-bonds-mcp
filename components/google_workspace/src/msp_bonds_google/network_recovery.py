"""Bounded, token-free HOME network probes and read-only refresh gate status.
Never change routes, proxy settings, credentials or application write permissions.
The OS curl probe is supplementary; the real refresh still uses google-auth.
"""
from __future__ import annotations
import json, os, sqlite3, subprocess, time, uuid, math, threading, queue
from email.utils import parsedate_to_datetime
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from .oauth_recovery import GoogleAuthError, _safe_file, recent_events

ENDPOINTS = {
    'oauth': 'https://oauth2.googleapis.com/token',
    'drive': 'https://www.googleapis.com/drive/v3/about?fields=kind',
    'gmail': 'https://gmail.googleapis.com/gmail/v1/users/me/profile',
    'sheets': 'https://sheets.googleapis.com/v4/spreadsheets/',
}
DELAYS = (60, 180, 600, 1200, 2400, 3600)
CODES = frozenset({'REACHABLE','DNS_FAILED','TCP_FAILED','CONNECT_TIMEOUT','TLS_FAILED','TLS_TIMEOUT','HTTP_TIMEOUT','HTTP_UNEXPECTED','HTTP_TEMPORARY','HTTP_RATE_LIMIT','PROXY_FAILED','PROBE_TIMEOUT','PROBE_UNAVAILABLE','PROBE_INVALID','CHECK_IN_PROGRESS','TRANSPORT_UNKNOWN','READ_TIMEOUT','WORKER_BUSY'})
TIMINGS = ('dns_ms','tcp_ms','tls_ms','first_ms','total_ms')


def _result(code, http=None, timings=None, exit_code=None, retry_after=None):
    return {'code':code, 'http_status':http, 'curl_exit':exit_code, 'retry_after_seconds':retry_after,
            'timings_ms':timings if timings is not None else {k:None for k in TIMINGS}}


def _clean(obj):
    if not isinstance(obj,dict) or obj.get('code') not in CODES:
        return _result('PROBE_INVALID')
    h=obj.get('http_status'); x=obj.get('curl_exit'); t=obj.get('timings_ms'); r=obj.get('retry_after_seconds')
    if not isinstance(t,dict): t={}
    return _result(obj['code'],h if type(h) is int and 100<=h<=599 else None,
                   {k:t[k] if type(t.get(k)) is int and 0<=t[k]<=30000 else None for k in TIMINGS},
                   x if type(x) is int and 0<=x<=255 else None, r if type(r) is int and 0<=r<=10**10 else None)


def _http_code(h):
    if h==429:return 'HTTP_RATE_LIMIT'
    if h>=500 or h==408:return 'HTTP_TEMPORARY'
    if h==407:return 'PROXY_FAILED'
    if 200<=h<=299 or h in (400,401,403,404,405):return 'REACHABLE'
    return 'HTTP_UNEXPECTED'


def _retry_after(value):
    if not isinstance(value,str) or len(value)>128:return None
    try:
        if value.isascii() and value.isdigit():n=int(value)
        else:
            dt=parsedate_to_datetime(value)
            if dt.tzinfo is None:return None
            n=max(0,math.ceil(dt.timestamp()-time.time()))
        return n if 0<=n<=10**10 else None
    except (ValueError,TypeError,OverflowError,OSError):return None


def _transport_code(exc):
    pending=[exc];seen=set();names=set()
    while pending and len(seen)<20:
        e=pending.pop(0)
        if id(e) in seen:continue
        seen.add(id(e));names.add(type(e).__name__)
        pending.extend(x for x in (e.__cause__,e.__context__,getattr(e,'reason',None),*e.args) if isinstance(x,BaseException))
    for group,code in (({'ProxyError'},'PROXY_FAILED'),({'NameResolutionError','gaierror'},'DNS_FAILED'),({'SSLError','SSLCertVerificationError'},'TLS_FAILED'),({'ConnectTimeout','ConnectTimeoutError','NewConnectionError'},'CONNECT_TIMEOUT'),({'ReadTimeout','ReadTimeoutError'},'READ_TIMEOUT')):
        if group&names:return code
    return 'TRANSPORT_UNKNOWN'


def _request_once(name):
    start=time.monotonic();h=None;r=None
    try:
        import requests
        with requests.Session() as session:
            # Prevent .netrc from supplying an authorization header. Preserve
            # environment proxy and CA settings, never alter HAPP or routes.
            session.auth=lambda prepared:prepared
            prepared=session.prepare_request(requests.Request('GET',ENDPOINTS[name]))
            # Call the same HTTPAdapter directly: Session.send may consume a
            # redirect body even with allow_redirects=False. No redirect, body
            # or cookies are consumed by this diagnostic.
            settings=session.merge_environment_settings(prepared.url,{},True,None,None)
            with session.get_adapter(prepared.url).send(prepared,timeout=(3,5),**settings) as response:
                h=int(response.status_code);code=_http_code(h)
                if h in (429,503):r=_retry_after(response.headers.get('Retry-After'))
    except ImportError:code='PROBE_UNAVAILABLE'
    except Exception as exc:code=_transport_code(exc)
    t={k:None for k in TIMINGS};t['total_ms']=min(30000,round((time.monotonic()-start)*1000))
    return _result(code,h,t,retry_after=r)


_worker_lock=threading.Lock()
_workers={}
def request_probe(name):
    """Use requests in this very process, with bounded caller waiting.
    DNS may block in an OS resolver; keep at most one daemon per endpoint,
    never start additional workers while an old one is still alive.
    """
    if name not in ENDPOINTS:raise ValueError('ENDPOINT_NOT_ALLOWED')
    q=queue.Queue(1)
    def run():
        try:q.put_nowait(_request_once(name))
        except Exception:q.put_nowait(_result('PROBE_UNAVAILABLE'))
    with _worker_lock:
        prev=_workers.get(name)
        if prev is not None and prev.is_alive():return _result('WORKER_BUSY')
        t=threading.Thread(target=run,daemon=True,name='msp-google-network-'+name)
        _workers[name]=t;t.start()
    t.join(9)
    if t.is_alive():return _result('PROBE_TIMEOUT')
    try:return q.get_nowait()
    except queue.Empty:return _result('PROBE_UNAVAILABLE')


def parse_curl(rc, output):
    try:
        parts=output.strip().split('|')
        if len(parts)!=6:raise ValueError()
        h=int(parts[0]); times=[float(v) for v in parts[1:]]
        if h not in range(100,600) and h!=0: raise ValueError()
        if any(not math.isfinite(v) or not 0<=v<=30 for v in times): raise ValueError()
        timings=dict(zip(TIMINGS,[round(v*1000) for v in times]))
    except (ValueError,TypeError,AttributeError,AssertionError): return _result('PROBE_INVALID')
    if rc==0:
        code=_http_code(h)
    elif rc==6: code='DNS_FAILED'
    elif rc==5: code='PROXY_FAILED'
    elif rc==7: code='TCP_FAILED'
    elif rc in (35,51,58,60,77,83,90,91): code='TLS_FAILED'
    elif rc==28:
        # Zero timing is ambiguous if DNS was very fast; use only positive
        # evidence for completed phases. Do not claim a precise DNS failure.
        code='HTTP_TIMEOUT' if times[2]>0 else ('TLS_TIMEOUT' if times[1]>0 else ('TCP_FAILED' if times[0]>0 else 'CONNECT_TIMEOUT'))
    else: code='PROBE_UNAVAILABLE'
    return _result(code,h or None,timings,rc)


def curl_probe(name):
    if name not in ENDPOINTS: raise ValueError('ENDPOINT_NOT_ALLOWED')
    if os.name!='nt': return _result('PROBE_UNAVAILABLE')
    root=os.environ.get('SystemRoot',''); exe=Path(root)/'System32'/'curl.exe'
    if not root or not exe.is_file(): return _result('PROBE_UNAVAILABLE')
    # No user config, token, body, redirects, alternate host, or proxy override.
    args=[str(exe),'-q','--silent','--output','NUL','--proto','=https',
          '--request','GET','--connect-timeout','5','--max-time','8','--write-out',
          '%{http_code}|%{time_namelookup}|%{time_connect}|%{time_appconnect}|%{time_starttransfer}|%{time_total}',ENDPOINTS[name]]
    try:
        p=subprocess.run(args,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                         stdin=subprocess.DEVNULL,timeout=10,check=False,
                         creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        return parse_curl(p.returncode,p.stdout.decode('ascii','strict'))
    except subprocess.TimeoutExpired: return _result('PROBE_TIMEOUT')
    except (OSError,UnicodeError): return _result('PROBE_UNAVAILABLE')


def _db(root):
    p=_safe_file(root,'google-network-state.sqlite3')
    c=sqlite3.connect(p,timeout=2)
    try:
        c.execute('CREATE TABLE IF NOT EXISTS probes(name TEXT PRIMARY KEY, failures INTEGER NOT NULL, next_at REAL NOT NULL, checked_at REAL NOT NULL, lease TEXT NOT NULL, result TEXT NOT NULL)')
        c.commit();return c
    except BaseException: c.close();raise


def check(root,name,*,probe=None,clock=time.time,transport='requests'):
    """One fixed endpoint per lease; up to eight rows for two transports."""
    if name not in ENDPOINTS: raise ValueError('ENDPOINT_NOT_ALLOWED')
    if transport not in ('requests','curl'):raise ValueError('TRANSPORT_NOT_ALLOWED')
    if probe is None:probe=request_probe if transport=='requests' else curl_probe
    key=transport+':'+name
    now=clock(); lease=uuid.uuid4().hex
    try:
        with closing(_db(root)) as c, c:
            c.execute('BEGIN IMMEDIATE')
            row=c.execute('SELECT failures,next_at,checked_at,lease,result FROM probes WHERE name=?',(key,)).fetchone()
            if row and now<row[1]:
                return {'endpoint':name,'cached':True,'checked_at':row[2],'next_at':row[1],**_clean(json.loads(row[4]))}
            failures=min(6,max(0,int(row[0]))) if row else 0
            c.execute('INSERT OR REPLACE INTO probes VALUES(?,?,?,?,?,?)',(key,failures,now+15,now,lease,json.dumps(_result('CHECK_IN_PROGRESS'))))
        try: result=_clean(probe(name))
        except Exception: result=_result('PROBE_UNAVAILABLE')
        done=clock(); failures=0 if result['code']=='REACHABLE' else min(6,failures+1)
        pause=3600 if result['code']=='HTTP_RATE_LIMIT' else (60 if not failures else DELAYS[failures-1])
        nxt=done+max(pause,result['retry_after_seconds'] or 0)
        with closing(_db(root)) as c, c:
            changed=c.execute('UPDATE probes SET failures=?,next_at=?,checked_at=?,lease=?,result=? WHERE name=? AND lease=?',(failures,nxt,done,'',json.dumps(result),key,lease)).rowcount
        if changed!=1: raise RuntimeError('PROBE_LEASE_LOST')
        return {'endpoint':name,'cached':False,'checked_at':done,'next_at':nxt,**result}
    except (OSError,sqlite3.Error,ValueError,TypeError,RuntimeError,OverflowError):
        return {'endpoint':name,'cached':False,'checked_at':now,'next_at':now+60,**_result('PROBE_UNAVAILABLE')}


def refresh_gate_status(root, *, clock=time.time):
    """Inspect the existing OAuth gate without creating or changing its table."""
    p=Path(root)/'google-oauth-events.sqlite3'
    unavailable={'status':'UNAVAILABLE','failures':None,'retry_at':None,'http_status':None}
    if not p.exists():return {'status':'NO_STATE','failures':0,'retry_at':None,'http_status':None}
    if p.is_symlink() or getattr(p,'is_junction',lambda:False)() or not p.is_file():return unavailable
    try:
        with closing(sqlite3.connect(p.resolve().as_uri()+'?mode=ro',uri=True,timeout=2)) as c:
            if c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='refresh_gate'").fetchone() is None:
                return {'status':'NO_STATE','failures':0,'retry_at':None,'http_status':None}
            row=c.execute('SELECT failures,retry_at,http_status FROM refresh_gate WHERE id=1').fetchone()
        if row is None:return {'status':'READY','failures':0,'retry_at':None,'http_status':None}
        count,until,http=row
        if type(count) is not int or not 1<=count<=6 or not isinstance(until,(int,float)) or not math.isfinite(until) or until<0 or (http is not None and (type(http) is not int or not 100<=http<=599)):
            return unavailable
        return {'status':'PAUSED' if clock()<until else 'PROBE_DUE','failures':count,'retry_at':until,'http_status':http}
    except (OSError,sqlite3.Error,ValueError,TypeError,OverflowError):return unavailable


def network_status(root,*,transport='requests'):
    """Four fixed HTTPS GETs; no credentials, financial records, or gate reset."""
    if transport not in ('requests','curl'):raise ValueError('TRANSPORT_NOT_ALLOWED')
    with ThreadPoolExecutor(max_workers=4) as pool:
        probes=list(pool.map(lambda name:check(root,name,transport=transport),ENDPOINTS))
    events=recent_events(root,limit=20)
    gate=refresh_gate_status(root)
    return {'status':'OK','mode':'READ_ONLY_NETWORK_PROBE','transport':'REQUESTS_IN_PROCESS' if transport=='requests' else 'WINDOWS_CURL_SUPPLEMENTARY',
            'probes':probes,'network_reachable':all(p['code']=='REACHABLE' for p in probes),'oauth_refresh_gate':gate,
            'oauth_events':events,'cloud_writes':0,
            'automatic_mode':'ON_NEXT_REQUEST_ONLY','financial_replay':False}
