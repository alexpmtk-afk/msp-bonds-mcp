"""Synthetic-only contract tests, no credential manager or network."""
import copy,json,tempfile,threading,time,unittest
from datetime import datetime,timedelta,timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from msp_bonds_google import oauth_recovery as r

SCOPE='https://www.googleapis.com/auth/drive'
BASE={'token':'old-access','refresh_token':'old-refresh','client_id':'fake-client','client_secret':'fake-secret','scopes':[SCOPE],'expiry':'old'}
class Credential:
    def __init__(self,info,scopes,refresh):
        self.info=copy.deepcopy(info);self.token=info['token'];self.refresh_token=info['refresh_token'];self.scopes=scopes;self.granted_scopes=None;self.quota_project_id=None
        self.valid=info['expiry']=='fresh';self.expiry=datetime.now(timezone.utc)+timedelta(hours=1) if self.valid else datetime.now(timezone.utc)-timedelta(hours=1);self._refresh=refresh
    def refresh(self,request):self._refresh(self,request)
    def to_json(self):return json.dumps(self.info)
    def fresh(self):self.info.update(token='new-access',refresh_token='new-refresh',expiry='fresh');self.token='new-access';self.refresh_token='new-refresh';self.valid=True;self.expiry=datetime.now(timezone.utc)+timedelta(hours=1)
class Fixture:
    def __init__(self,root):self.root=root;self.store=copy.deepcopy(BASE);self.refreshes=0;self.writes=0;self.requests=0;self.refresh_hook=None;self.write_hook=None
    def read(self):return copy.deepcopy(self.store)
    def write(self,raw):
        self.writes+=1
        if self.write_hook:self.write_hook(raw)
        else:self.store=json.loads(raw)
    def refresh(self,c,request):
        self.refreshes+=1
        if self.refresh_hook:self.refresh_hook(c,request)
        else:c.fresh()
    def factory(self,info,scopes):return Credential(info,scopes,self.refresh)
    def request_factory(self):
        def request(**kw):self.requests+=1;return SimpleNamespace(status=200)
        return request
    def coordinator(self):return r.Coordinator(self.root,'drive',[SCOPE],self.read,self.write,self.factory,self.request_factory)
    def events(self):return r.recent_events(self.root)['events']
class RecoveryTests(unittest.TestCase):
    def setUp(self):d=tempfile.TemporaryDirectory();self.addCleanup(d.cleanup);self.f=Fixture(Path(d.name));self.c=self.f.coordinator()
    def assertCode(self,code,fn):
        with self.assertRaises(r.GoogleAuthError) as caught:fn()
        self.assertEqual(caught.exception.code,code);self.assertNotIn('fake-secret',str(caught.exception));return caught.exception
    def test_valid(self):self.f.store['expiry']='fresh';self.assertEqual(self.c.obtain().token,'old-access');self.assertEqual((self.f.refreshes,self.f.writes),(0,0))
    def test_refresh_persist(self):self.assertEqual(self.c.obtain().token,'new-access');self.assertEqual(self.f.store['refresh_token'],'new-refresh');self.assertEqual((self.f.refreshes,self.f.writes),(1,1));self.assertEqual(self.f.events()[0]['code'],'AUTH_REFRESH_VERIFIED')
    def test_missing(self):self.f.store=None;self.assertCode('AUTHORIZATION_MISSING',self.c.obtain)
    def test_corrupt(self):self.f.store=[];self.assertCode('AUTH_STORE_INVALID',self.c.obtain)
    def test_json(self):self.c.read=lambda:json.loads('{');self.assertCode('AUTH_STORE_INVALID',self.c.obtain)
    def test_store_read(self):self.c.read=lambda:(_ for _ in ()).throw(OSError('fake-secret'));self.assertCode('AUTH_STORE_READ_FAILED',self.c.obtain)
    def test_refresh_missing(self):self.f.store.pop('refresh_token');self.assertCode('AUTH_REFRESH_TOKEN_MISSING',self.c.obtain)
    def test_client_missing(self):self.f.store.pop('client_secret');self.assertCode('AUTH_CLIENT_CONFIG_INVALID',self.c.obtain)
    def test_scope(self):self.f.store['scopes']=['other'];self.assertCode('AUTH_SCOPE_MISMATCH',self.c.obtain)
    def test_granted_scope(self):
        def refresh(c,req):c.fresh();c.granted_scopes=['other']
        self.f.refresh_hook=refresh;self.assertCode('AUTH_SCOPE_MISMATCH',self.c.obtain);self.assertEqual(self.f.writes,0)
    def test_invalid_grant(self):
        self.f.refresh_hook=lambda c,q:(_ for _ in ()).throw(RuntimeError('fake-secret',{'error':'invalid_grant'}));self.assertCode('AUTH_REAUTH_REQUIRED',self.c.obtain);self.assertEqual((self.f.refreshes,self.f.writes),(1,0))
    def test_invalid_grant_reread(self):
        def refresh(c,q):self.f.store.update(token='later',refresh_token='later-refresh',expiry='fresh');raise RuntimeError('fake-secret',{'error':'invalid_grant'})
        self.f.refresh_hook=refresh;self.assertEqual(self.c.obtain().token,'later');self.assertEqual((self.f.refreshes,self.f.writes),(1,0))
    def test_invalid_client(self):self.f.refresh_hook=lambda c,q:(_ for _ in ()).throw(RuntimeError('fake-secret',{'error':'invalid_client'}));self.assertCode('AUTH_INVALID_CLIENT',self.c.obtain)
    def test_refresh_unknown(self):self.f.refresh_hook=lambda c,q:(_ for _ in ()).throw(RuntimeError('fake-secret'));self.assertCode('AUTH_REFRESH_FAILED',self.c.obtain);self.assertEqual(self.f.writes,0)
    def test_write_fail(self):self.f.write_hook=lambda raw:(_ for _ in ()).throw(OSError('fake-secret'));self.assertCode('AUTH_STORE_WRITE_FAILED',self.c.obtain);self.assertEqual(self.f.refreshes,1)
    def test_readback_mismatch(self):self.f.write_hook=lambda raw:None;self.assertCode('AUTH_STORE_READBACK_MISMATCH',self.c.obtain)
    def test_rotated_token_missing(self):
        def refresh(c,q):c.fresh();c.info.pop('refresh_token')
        self.f.refresh_hook=refresh;self.assertCode('AUTH_REFRESH_RESULT_INVALID',self.c.obtain);self.assertEqual(self.f.writes,0)
    def test_reuse_newer(self):self.f.store.update(token='other',expiry='fresh');self.assertEqual(self.c.obtain(previous_token='old-access',force=True).token,'other');self.assertEqual(self.f.refreshes,0)
    def test_force(self):self.f.store['expiry']='fresh';self.assertEqual(self.c.obtain(previous_token='old-access',force=True).token,'new-access');self.assertEqual(self.f.refreshes,1)
    def test_managed_handler(self):self.f.store['expiry']='fresh';m=self.c.managed(lambda **kw:kw);self.assertNotIn('refresh_token',m);self.assertNotIn('client_secret',m);self.assertEqual(m['refresh_handler'](None,scopes=[SCOPE])[0],'new-access');self.assertEqual(self.f.writes,1)
    def test_managed_wrong_scope(self):self.f.store['expiry']='fresh';m=self.c.managed(lambda **kw:kw);self.assertCode('AUTH_SCOPE_MISMATCH',lambda:m['refresh_handler'](None,scopes=['other']));self.assertEqual(self.f.refreshes,0)
    def test_audit_no_leak(self):self.f.refresh_hook=lambda c,q:(_ for _ in ()).throw(RuntimeError('fake-secret'));self.assertCode('AUTH_REFRESH_FAILED',self.c.obtain);serialized=json.dumps(self.f.events());self.assertNotIn('fake-secret',serialized);self.assertNotIn('old-access',serialized);self.assertIn('RuntimeError',serialized)
    def test_audit_failure_before_refresh(self):
        with patch.object(r,'audit',return_value=False):self.assertCode('AUTH_AUDIT_UNAVAILABLE',self.c.obtain)
        self.assertEqual(self.f.refreshes,0)
    def test_singleflight(self):
        def refresh(c,q):time.sleep(0.15);c.fresh()
        self.f.refresh_hook=refresh;results=[];errors=[];start=threading.Barrier(2)
        def call():
            try:start.wait(3);results.append(self.f.coordinator().obtain().token)
            except BaseException as exc:errors.append(type(exc).__name__)
        threads=[threading.Thread(target=call) for _ in range(2)]
        for t in threads:t.start()
        for t in threads:t.join(5)
        self.assertFalse(any(t.is_alive() for t in threads));self.assertFalse(errors);self.assertEqual(results,['new-access','new-access']);self.assertEqual((self.f.refreshes,self.f.writes),(1,1))
    def test_lock_timeout(self):
        with r.token_lock(self.f.root):
            def attempt():
                with r.token_lock(self.f.root,timeout=0.05):pass
            self.assertCode('AUTH_LOCK_BUSY',attempt)
        with r.token_lock(self.f.root,timeout=0.05):pass
    def test_lock_released_after_exception(self):
        with self.assertRaises(ValueError):
            with r.token_lock(self.f.root):raise ValueError('synthetic')
        with r.token_lock(self.f.root,timeout=0.05):pass
    def test_rate_limit(self):
        q=r.BoundedRequest(lambda **kw:SimpleNamespace(status=429));self.assertCode('AUTH_PROVIDER_RATE_LIMIT',lambda:q('https://oauth2.googleapis.com/token','POST'));self.assertEqual(q.attempts,1)
    def test_retry_budget(self):
        q=r.BoundedRequest(lambda **kw:SimpleNamespace(status=503),limit=2)
        for _ in range(2):self.assertEqual(q('https://oauth2.googleapis.com/token','POST').status,503)
        self.assertCode('AUTH_RETRY_BUDGET_EXHAUSTED',lambda:q('https://oauth2.googleapis.com/token','POST'));self.assertEqual(q.attempts,2)
    def test_no_retry_after_success(self):
        q=r.BoundedRequest(lambda **kw:SimpleNamespace(status=200));q('https://oauth2.googleapis.com/token','POST');self.assertCode('AUTH_REFRESH_ALREADY_RESPONDED',lambda:q('https://oauth2.googleapis.com/token','POST'))
    def test_endpoint(self):q=r.BoundedRequest(lambda **kw:self.fail());self.assertCode('AUTH_UNEXPECTED_ENDPOINT',lambda:q('https://example.invalid','POST'))
    def test_preconnect_retry(self):
        class ConnectTimeout(Exception):pass
        calls=[]
        def request(**kw):
            calls.append(kw)
            if len(calls)==1:raise ConnectTimeout('fake-secret')
            return SimpleNamespace(status=200)
        q=r.BoundedRequest(request)
        with patch.object(r.time,'sleep') as sleep:self.assertEqual(q('https://oauth2.googleapis.com/token','POST').status,200)
        self.assertEqual(len(calls),2);sleep.assert_called_once();self.assertLessEqual(calls[-1]['timeout'],8.0)
    def test_read_timeout_no_retry(self):
        class ReadTimeout(Exception):pass
        q=r.BoundedRequest(lambda **kw:(_ for _ in ()).throw(ReadTimeout('fake-secret')))
        with self.assertRaises(ReadTimeout):q('https://oauth2.googleapis.com/token','POST')
        self.assertEqual(q.attempts,1)
    def test_journal_bound(self):
        for _ in range(1010):self.assertTrue(r.audit(self.f.root,service='drive',stage='refresh',code='AUTH_REFRESH_STARTED'))
        import sqlite3
        from contextlib import closing
        with closing(sqlite3.connect(self.f.root/'google-oauth-events.sqlite3')) as c:self.assertEqual(c.execute('SELECT count(*) FROM events').fetchone()[0],1000)
if __name__=='__main__':unittest.main()
