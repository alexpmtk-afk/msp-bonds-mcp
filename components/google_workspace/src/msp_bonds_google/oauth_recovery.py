"""Bounded, process-coordinated OAuth refresh. No credentials in diagnostics.
Only token acquisition is retried by the Google SDK; no API write replay here.
"""
from __future__ import annotations
import errno
import json
import os
import re
import sqlite3
import time
from email.utils import parsedate_to_datetime
from contextlib import contextmanager, closing
from datetime import datetime, timezone
from pathlib import Path


class GoogleAuthError(RuntimeError):
    def __init__(self, code, *, stage='unknown', error_type='GoogleAuthError', http_status=None):
        # Only fixed codes and Python class names, never provider text or payloads.
        self.code = code
        self.stage = stage
        self.error_type = error_type
        self.http_status = http_status
        super().__init__(f'{code}; stage={stage}; type={error_type}' + (f'; http={http_status}' if http_status is not None else ''))


OAUTH_CODES = {'invalid_grant', 'invalid_client', 'unauthorized_client', 'invalid_scope', 'access_denied',
               'temporarily_unavailable', 'server_error', 'internal_failure', 'invalid_request'}
TRANSIENT_HTTP = {408, 429, 500, 502, 503, 504}
STAGES = {'lock','read','parse','validate','refresh','persist','readback','login','sdk','complete','diagnostic'}
SERVICES = {'drive','gmail','gmail_write'}


def _type(exc):
    n = type(exc).__name__
    return n if re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]{0,79}', n) else 'Exception'


TOKEN_URL = "https://oauth2.googleapis.com/token"
BACKOFF_SECONDS = (30, 120, 420, 1200, 2400, 3600)
PROBE_OK = {200, 204, 400, 401, 403, 404, 405}
TRANSIENT_CODES = {
    "AUTH_TRANSPORT_UNCERTAIN", "AUTH_PROVIDER_TEMPORARY",
    "AUTH_PROVIDER_RATE_LIMIT", "AUTH_RETRY_BUDGET_EXHAUSTED",
}


def _transport_type(exc):
    categories = {
        "NameResolutionError": "DNSFailure", "gaierror": "DNSFailure",
        "ConnectTimeout": "ConnectTimeout", "NewConnectionError": "ConnectionError",
        "ConnectionRefusedError": "ConnectionError", "SSLError": "SSLError",
        "SSLCertVerificationError": "SSLError", "ProxyError": "ProxyError",
        "ReadTimeout": "ReadTimeout",
    }
    queue, seen = [exc], set()
    detected = set()
    while queue and len(seen) < 20:
        item = queue.pop()
        if not isinstance(item, BaseException) or id(item) in seen:
            continue
        seen.add(id(item))
        if _type(item) in categories:
            detected.add(categories[_type(item)])
        queue.extend((item.__cause__, item.__context__, getattr(item, "reason", None)))
        queue.extend(arg for arg in item.args if isinstance(arg, BaseException))
    for label in ("ProxyError", "DNSFailure", "SSLError", "ConnectTimeout",
                  "ReadTimeout", "ConnectionError"):
        if label in detected:
            return label
    return _type(exc)


def _retry_after_seconds(headers, now):
    value = next((v for k, v in (headers or {}).items() if k.lower() == "retry-after"), None)
    if not isinstance(value, str) or len(value) > 80:
        return 0
    try:
        if value.isascii() and value.isdigit() and len(value) <= 10:
            return int(value)
        return max(0, int(parsedate_to_datetime(value).timestamp() - now) + 1)
    except (ValueError, TypeError, OverflowError, OSError):
        return 0


def _safe_file(root, name):
    root = Path(root)
    if root.is_symlink() or getattr(root,'is_junction',lambda:False)():
        raise GoogleAuthError('AUTH_RUNTIME_PATH_UNSAFE', stage='lock')
    root.mkdir(exist_ok=True, parents=True)
    p = root / name
    if p.is_symlink() or getattr(p,'is_junction',lambda:False)() or (p.exists() and not p.is_file()):
        raise GoogleAuthError('AUTH_RUNTIME_PATH_UNSAFE', stage='lock')
    if p.resolve().parent != root.resolve():
        raise GoogleAuthError('AUTH_RUNTIME_PATH_UNSAFE', stage='lock')
    return p


@contextmanager
def token_lock(root, timeout=35.0):
    """One OS-owned lock per installation, shared by all scopes/processes.
    No PID files, credential data or stale lock ownership on disk.
    Linux branch exists for offline contract testing only; production auth
    still enforces Windows Credential Manager in auth._keyring.
    """
    p = _safe_file(root, 'google-oauth-refresh.lock')
    f = None
    acquired = False
    try:
        f = open(p, 'a+b', buffering=0)
        until = time.monotonic() + timeout
        while True:
            try:
                f.seek(0)
                if os.name == 'nt':
                    import msvcrt
                    msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                acquired = True
                break
            except OSError as exc:
                if exc.errno not in {errno.EACCES, errno.EAGAIN, errno.EDEADLK}:
                    raise GoogleAuthError('AUTH_LOCK_IO', stage='lock', error_type=_type(exc)) from None
                if time.monotonic() >= until:
                    raise GoogleAuthError('AUTH_LOCK_BUSY', stage='lock') from None
                time.sleep(min(0.1, max(0.0, until-time.monotonic())))
        yield
    except OSError as exc:
        raise GoogleAuthError('AUTH_LOCK_IO', stage='lock', error_type=_type(exc)) from None
    finally:
        if f is not None:
            try:
                if acquired:
                    f.seek(0)
                    if os.name == 'nt':
                        import msvcrt
                        msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
                    else:
                        import fcntl
                        fcntl.flock(f.fileno(), fcntl.LOCK_UN)
            finally:
                f.close()


def audit(root, *, service, stage, code, error_type=None, http_status=None, attempts=0, elapsed_ms=0):
    """Bounded technical records. No raw messages, arguments or identities.
    Returns False on unavailable diagnostics; never hides original auth error.
    """
    try:
        if service not in SERVICES or stage not in STAGES or not re.fullmatch(r'[A-Z_]{1,80}',code):
            return False
        path = _safe_file(root, 'google-oauth-events.sqlite3')
        with closing(sqlite3.connect(path, timeout=2)) as c, c:
            c.execute('PRAGMA max_page_count=512')
            c.execute('CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY,utc TEXT,pid INTEGER,service TEXT,stage TEXT,code TEXT,error_type TEXT,http_status INTEGER,attempts INTEGER,elapsed_ms INTEGER)')
            c.execute('INSERT INTO events(utc,pid,service,stage,code,error_type,http_status,attempts,elapsed_ms) VALUES(?,?,?,?,?,?,?,?,?)',
                      (datetime.now(timezone.utc).isoformat(),os.getpid(),service,stage,code,
                       error_type if isinstance(error_type,str) and re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]{0,79}',error_type) else None,
                       http_status if type(http_status) is int and 100<=http_status<=599 else None,
                       int(attempts),int(elapsed_ms)))
            c.execute('DELETE FROM events WHERE id <= (SELECT coalesce(max(id),0)-1000 FROM events)')
        return True
    except Exception:
        return False


class RefreshGate:
    """One outage budget for the shared token URL, under the existing token lock."""

    def __init__(self, root):
        self.path = _safe_file(root, "google-oauth-events.sqlite3")

    @contextmanager
    def _db(self):
        try:
            with closing(sqlite3.connect(self.path, timeout=2)) as conn, conn:
                conn.execute(
                    "CREATE TABLE IF NOT EXISTS refresh_gate("
                    "id INTEGER PRIMARY KEY CHECK(id=1), failures INTEGER NOT NULL,"
                    "retry_at REAL NOT NULL, http_status INTEGER)"
                )
                yield conn
        except sqlite3.Error:
            raise GoogleAuthError("AUTH_AUDIT_UNAVAILABLE", stage="diagnostic") from None

    def before_refresh(self, request_factory):
        with self._db() as conn:
            row = conn.execute("SELECT failures,retry_at,http_status FROM refresh_gate WHERE id=1").fetchone()
        if row is None:
            return
        _, retry_at, http_status = row
        if time.time() < retry_at:
            raise GoogleAuthError("AUTH_REFRESH_PAUSED", stage="refresh", http_status=http_status)
        request = request_factory()
        try:
            response = request(url=TOKEN_URL, method="HEAD", timeout=5.0, allow_redirects=False)
        except Exception as exc:
            err = GoogleAuthError("AUTH_TRANSPORT_UNCERTAIN", stage="refresh",
                                  error_type=_transport_type(exc))
            self.defer(err)
            raise err from None
        finally:
            _close_request(request)
        status = getattr(response, "status", None)
        if status not in PROBE_OK:
            status = status if type(status) is int and 100 <= status <= 599 else None
            err = GoogleAuthError("AUTH_REFRESH_PROBE_UNAVAILABLE", stage="refresh", http_status=status)
            self.defer(err, getattr(response, "headers", None))
            raise err

    def defer(self, error, headers=None):
        with self._db() as conn:
            saved = conn.execute("SELECT failures FROM refresh_gate WHERE id=1").fetchone()
            step = min(saved[0] if saved else 0, len(BACKOFF_SECONDS) - 1)
            now = time.time()
            delay = max(BACKOFF_SECONDS[step], _retry_after_seconds(headers, now))
            conn.execute("INSERT OR REPLACE INTO refresh_gate VALUES(1,?,?,?)",
                         (step + 1, now + delay, error.http_status))

    def clear(self):
        with self._db() as conn:
            conn.execute("DELETE FROM refresh_gate WHERE id=1")


def _close_request(request):
    session = getattr(request, "session", None)
    if session is not None:
        session.close()


def classify(exc, stage, http_status=None):
    if isinstance(exc, GoogleAuthError):
        return exc
    # Google RefreshError normally carries a dict as an argument. Never use
    # free-form message/description or echo arguments.
    provider = None
    for item in getattr(exc,'args',()):
        if isinstance(item,dict) and isinstance(item.get('error'),str) and item['error'] in OAUTH_CODES:
            provider = item['error']
            break
    if stage == 'refresh':
        if provider == 'invalid_grant': code = 'AUTH_REAUTH_REQUIRED'
        elif provider in {'invalid_client','unauthorized_client','invalid_scope','access_denied','invalid_request'}: code = 'AUTH_'+provider.upper()
        elif http_status in TRANSIENT_HTTP or provider in {'temporarily_unavailable','server_error','internal_failure'}: code = 'AUTH_PROVIDER_TEMPORARY'
        elif _type(exc) in {'TransportError','Timeout','TimeoutError','ConnectTimeout','ReadTimeout','ConnectionError','SSLError'}: code = 'AUTH_TRANSPORT_UNCERTAIN'
        elif getattr(exc,'retryable',False) is True: code = 'AUTH_PROVIDER_TEMPORARY'
        else: code = 'AUTH_REFRESH_FAILED'
    elif stage == 'read': code = 'AUTH_STORE_READ_FAILED'
    elif stage == 'parse': code = 'AUTH_STORE_INVALID'
    elif stage == 'persist': code = 'AUTH_STORE_WRITE_FAILED'
    elif stage == 'readback': code = 'AUTH_STORE_READBACK_FAILED'
    else: code = 'AUTH_INTERNAL_ERROR'
    detail = _transport_type(exc) if code == "AUTH_TRANSPORT_UNCERTAIN" else _type(exc)
    return GoogleAuthError(code,stage=stage,error_type=detail,http_status=http_status)


class BoundedRequest:
    """Bound actual SDK token-endpoint calls without adding a retry loop.
    The SDK selects backoff/retryable HTTP responses. Ambiguous transport
    failure is NOT retried by this wrapper. No request/response body stored.
    """
    def __init__(self, request, *, limit=3, window=25.0):
        self.request=request; self.limit=limit; self.deadline=time.monotonic()+window
        self.attempts=0; self.last_status=None; self.last_headers=None
    def __call__(self, url, method='GET', body=None, headers=None, timeout=None, **kw):
        if url != TOKEN_URL or method.upper() != 'POST':
            raise GoogleAuthError('AUTH_UNEXPECTED_ENDPOINT',stage='refresh')
        remaining=self.deadline-time.monotonic()
        if self.attempts>=self.limit or remaining<=0:
            raise GoogleAuthError('AUTH_RETRY_BUDGET_EXHAUSTED',stage='refresh',http_status=self.last_status)
        if self.last_status==200:
            raise GoogleAuthError('AUTH_REFRESH_ALREADY_RESPONDED',stage='refresh',http_status=200)
        self.attempts+=1
        cap=min(8.0,remaining)
        if isinstance(timeout,(int,float)) and timeout>0: cap=min(cap,timeout)
        try:
            kw["allow_redirects"] = False
            response=self.request(url=url,method=method,body=body,headers=headers,timeout=cap,**kw)
        except Exception as exc:
            preconnect = _transport_type(exc) in {"DNSFailure", "ConnectTimeout"}
            if preconnect and self.attempts==1 and self.attempts<self.limit and self.deadline-time.monotonic()>1.0:
                time.sleep(0.5)
                return self(url,method=method,body=body,headers=headers,timeout=timeout,**kw)
            raise
        status=getattr(response,'status',None)
        self.last_status=int(status) if isinstance(status,int) and 100<=status<=599 else None
        self.last_headers = getattr(response, "headers", None)
        if self.last_status is not None and 300 <= self.last_status < 400:
            raise GoogleAuthError("AUTH_UNEXPECTED_REDIRECT", stage="refresh", http_status=self.last_status)
        # Do not let the SDK retry a rate-limited response sooner than a
        # declared Retry-After; a later independent operation may try again.
        if self.last_status==429:
            raise GoogleAuthError('AUTH_PROVIDER_RATE_LIMIT',stage='refresh',http_status=429)
        if self.last_status in TRANSIENT_HTTP and _retry_after_seconds(self.last_headers, time.time()):
            raise GoogleAuthError('AUTH_PROVIDER_TEMPORARY',stage='refresh',http_status=self.last_status)
        return response


class Coordinator:
    def __init__(self,root,service,scopes,read,write,factory,request_factory):
        self.root=Path(root);self.service=service;self.scopes=tuple(scopes)
        self.read=read;self.write=write;self.factory=factory;self.request_factory=request_factory

    def _record(self,stage,code,**kw):
        return audit(self.root,service=self.service,stage=stage,code=code,**kw)

    def _read(self):
        try: info=self.read()
        except json.JSONDecodeError as exc: raise classify(exc,'parse') from None
        except Exception as exc: raise classify(exc,'read') from None
        if info is None: raise GoogleAuthError('AUTHORIZATION_MISSING',stage='read')
        if type(info) is not dict or not info: raise GoogleAuthError('AUTH_STORE_INVALID',stage='parse')
        if not isinstance(info.get('refresh_token'),str) or not info['refresh_token']:
            raise GoogleAuthError('AUTH_REFRESH_TOKEN_MISSING',stage='validate')
        for k in ('client_id','client_secret'):
            if not isinstance(info.get(k),str) or not info[k]:
                raise GoogleAuthError('AUTH_CLIENT_CONFIG_INVALID',stage='validate')
        scopes=info.get('scopes')
        if scopes is not None:
            if isinstance(scopes,str): scopes=scopes.split()
            if not isinstance(scopes,list) or not all(isinstance(s,str) for s in scopes) or not set(self.scopes).issubset(scopes):
                raise GoogleAuthError('AUTH_SCOPE_MISMATCH',stage='validate')
        try: creds=self.factory(info,scopes=list(self.scopes))
        except Exception as exc: raise GoogleAuthError('AUTH_STORE_INVALID',stage='parse',error_type=_type(exc)) from None
        return info,creds

    def _check_valid(self,creds):
        if not creds.valid or not isinstance(creds.token,str) or not creds.token or creds.expiry is None:
            raise GoogleAuthError('AUTH_TOKEN_INVALID',stage='validate')
        if not set(self.scopes).issubset(set(creds.scopes or [])):
            raise GoogleAuthError('AUTH_SCOPE_MISMATCH',stage='validate')
        granted=getattr(creds,'granted_scopes',None)
        if granted is not None and not set(self.scopes).issubset(set(granted)):
            raise GoogleAuthError('AUTH_SCOPE_MISMATCH',stage='validate')

    def _persist(self,creds):
        self._check_valid(creds)
        try:
            raw=creds.to_json(); data=json.loads(raw)
            if type(data) is not dict or not data.get('refresh_token') or not data.get('token'):
                raise ValueError('incomplete')
        except Exception as exc: raise GoogleAuthError('AUTH_REFRESH_RESULT_INVALID',stage='persist',error_type=_type(exc)) from None
        try: self.write(raw)
        except Exception as exc: raise classify(exc,'persist') from None
        try: saved=self.read()
        except Exception as exc: raise classify(exc,'readback') from None
        if saved!=data: raise GoogleAuthError('AUTH_STORE_READBACK_MISMATCH',stage='readback')

    def obtain(self, *, previous_token=None, force=False):
        start=time.monotonic(); req=None
        try:
            with token_lock(self.root):
                info,creds=self._read()
                if creds.valid and (not force or creds.token!=previous_token):
                    self._check_valid(creds)
                    return creds
                # The SDK may refresh before a request or after a 401. Only
                # refresh if the persisted token has not already changed.
                if not creds.refresh_token:
                    raise GoogleAuthError('AUTH_REFRESH_TOKEN_MISSING',stage='validate')
                gate = RefreshGate(self.root)
                gate.before_refresh(self.request_factory)
                if not self._record('refresh','AUTH_REFRESH_STARTED'):
                    raise GoogleAuthError('AUTH_AUDIT_UNAVAILABLE',stage='diagnostic')
                req=BoundedRequest(self.request_factory())
                try: creds.refresh(req)
                except Exception as exc:
                    err=classify(exc,'refresh',req.last_status)
                    if err.code in TRANSIENT_CODES:
                        gate.defer(err, req.last_headers)
                    elif err.code == "AUTH_REAUTH_REQUIRED" or err.http_status and 400 <= err.http_status < 500:
                        gate.clear()
                    if err.code=='AUTH_REAUTH_REQUIRED':
                        # Re-read once only. No second grant attempt on invalid_grant.
                        updated,new=self._read()
                        if new.valid and new.token!=info.get('token'):
                            self._check_valid(new)
                            self._record('refresh','AUTH_NEWER_TOKEN_REUSED',attempts=req.attempts)
                            return new
                    raise err from None
                finally:
                    _close_request(req.request)
                self._persist(creds)
                gate.clear()
                if not self._record('complete','AUTH_REFRESH_VERIFIED',http_status=req.last_status,attempts=req.attempts,elapsed_ms=int((time.monotonic()-start)*1000)):
                    raise GoogleAuthError('AUTH_AUDIT_UNAVAILABLE',stage='diagnostic')
                return creds
        except Exception as exc:
            err=classify(exc,'sdk',req.last_status if req else None)
            logged=self._record(err.stage if err.stage in STAGES else 'unknown',err.code,error_type=err.error_type,http_status=err.http_status,attempts=req.attempts if req else 0,elapsed_ms=int((time.monotonic()-start)*1000))
            if not logged:
                # Preserve cause code, make unavailable journal visible.
                err.args=(str(err)+'; audit=UNAVAILABLE',)
            raise err from None

    def managed(self, constructor):
        raw=self.obtain(); last=raw.token
        # Official public refresh_handler on access-token-only credentials.
        # The refresh secret remains solely in keyring and short-lived raw SDK objects.
        def refresh_handler(request, scopes=None):
            nonlocal last
            if scopes is not None and set(scopes)!=set(self.scopes):
                raise GoogleAuthError('AUTH_SCOPE_MISMATCH',stage='validate')
            updated=self.obtain(previous_token=last,force=True)
            last=updated.token
            return updated.token,updated.expiry
        return constructor(token=raw.token,expiry=raw.expiry,scopes=list(self.scopes),
                           quota_project_id=raw.quota_project_id,refresh_handler=refresh_handler)

    def persist_login(self, creds):
        try:
            with token_lock(self.root):
                self._persist(creds)
                self._record('login','AUTH_LOGIN_VERIFIED')
        except Exception as exc:
            err=classify(exc,'login')
            self._record(err.stage,err.code,error_type=err.error_type,http_status=err.http_status)
            raise err from None


def recent_events(root, limit=30):
    """Local read-only diagnosis; never open the credential store here."""
    path=Path(root)/'google-oauth-events.sqlite3'
    if not path.exists(): return {'status':'NO_AUTH_EVENTS','events':[]}
    if path.is_symlink() or getattr(path,'is_junction',lambda:False)() or not path.is_file():
        return {'status':'AUTH_AUDIT_UNAVAILABLE','events':[]}
    try:
        with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True,timeout=2)) as c:
            c.row_factory=sqlite3.Row
            rows=c.execute('SELECT utc,pid,service,stage,code,error_type,http_status,attempts,elapsed_ms FROM events ORDER BY id DESC LIMIT ?', (min(100,max(1,int(limit))),)).fetchall()
        return {'status':'OK','events':[dict(r) for r in rows]}
    except (OSError,sqlite3.Error,ValueError):
        return {'status':'AUTH_AUDIT_UNAVAILABLE','events':[]}


if __name__=='__main__':
    import argparse
    from msp_bonds_mcp.core.paths import runtime_dir
    p=argparse.ArgumentParser(description='Read only OAuth technical event codes.')
    p.add_argument('--recent',action='store_true',required=True)
    p.parse_args()
    print(json.dumps(recent_events(runtime_dir()),ensure_ascii=False,indent=2))
