"""Offline network contracts: synthetic probes only, no Google requests."""
import tempfile, time, threading, unittest, sqlite3
from pathlib import Path
from contextlib import closing
from datetime import datetime, timezone
from unittest.mock import patch
from types import SimpleNamespace
from msp_bonds_google import network_recovery as n
from msp_bonds_google import oauth_recovery as o

class NetworkTests(unittest.TestCase):
    def setUp(self):
        d=tempfile.TemporaryDirectory();self.addCleanup(d.cleanup);self.root=Path(d.name)
        self.now=2000000000.0;self.calls=[]
    def clock(self):return self.now
    def fail(self,name):self.calls.append(name);return n._result('TCP_FAILED',exit_code=28)
    def ok(self,name):self.calls.append(name);return n._result('REACHABLE',401,exit_code=0)
    def check(self,name='oauth',probe=None):return n.check(self.root,name,probe=probe or self.fail,clock=self.clock)
    def event(self,code,delta=0,service='drive'):
        self.assertTrue(o.audit(self.root,service=service,stage='refresh',code=code))
        with closing(sqlite3.connect(self.root/'google-oauth-events.sqlite3')) as c, c:
            c.execute('UPDATE events SET utc=? WHERE id=(SELECT max(id) FROM events)',(datetime.fromtimestamp(self.now+delta,timezone.utc).isoformat(),))
    def test_dns(self):self.assertEqual(n.parse_curl(6,'000|0|0|0|0|0.1')['code'],'DNS_FAILED')
    def test_tcp(self):self.assertEqual(n.parse_curl(28,'000|0.1|0|0|0|5.01')['code'],'TCP_FAILED')
    def test_tls(self):self.assertEqual(n.parse_curl(60,'000|0.1|0.2|0|0|0.5')['code'],'TLS_FAILED')
    def test_connect_stage_uncertain(self):self.assertEqual(n.parse_curl(28,'000|0|0|0|0|5')['code'],'CONNECT_TIMEOUT')
    def test_tls_timeout(self):self.assertEqual(n.parse_curl(28,'000|0.1|0.2|0|0|5')['code'],'TLS_TIMEOUT')
    def test_http_timeout(self):self.assertEqual(n.parse_curl(28,'000|0.1|0.2|0.3|0|8')['code'],'HTTP_TIMEOUT')
    def test_http_reached(self):self.assertEqual(n.parse_curl(0,'401|0.1|0.2|0.3|0.5|0.6')['code'],'REACHABLE')
    def test_http_retry_categories(self):
        for code,expected in [(429,'HTTP_RATE_LIMIT'),(503,'HTTP_TEMPORARY'),(301,'HTTP_UNEXPECTED'),(407,'PROXY_FAILED')]:
            with self.subTest(code=code):self.assertEqual(n.parse_curl(0,f'{code}|0.1|0.2|0.3|0.5|0.6')['code'],expected)
    def test_malformed(self):self.assertEqual(n.parse_curl(0,'synthetic-secret')['code'],'PROBE_INVALID');self.assertEqual(n.parse_curl(0,'200|nan|0|0|0|0')['code'],'PROBE_INVALID')
    def test_no_unknown_endpoint(self):
        with self.assertRaises(ValueError):self.check('https://example.invalid')
    def test_persistent_wait(self):
        a=self.check();b=self.check();self.assertFalse(a['cached']);self.assertTrue(b['cached']);self.assertEqual(self.calls,['oauth']);self.assertEqual(b['next_at'],self.now+60)
        self.now+=60;self.assertEqual(self.check()['next_at'],self.now+180)
    def test_independent_endpoints(self):self.check();self.check('drive',self.ok);self.assertEqual(self.calls,['oauth','drive']);self.assertEqual(self.check('drive')['code'],'REACHABLE')
    def test_recovery_resets_backoff(self):
        self.check();self.now+=60;self.check(probe=self.ok);self.now+=60;a=self.check();self.assertEqual(a['next_at'],self.now+60)
    def test_long_incident_bounded(self):
        for delay in n.DELAYS:
            a=self.check();self.assertEqual(a['next_at'],self.now+delay);self.now+=delay
        a=self.check();self.assertEqual(a['next_at'],self.now+3600)
    def test_singleflight_probe(self):
        start=threading.Event();release=threading.Event();out=[]
        def slow(name):start.set();release.wait(3);return self.ok(name)
        t=threading.Thread(target=lambda:out.append(self.check(probe=slow)));t.start();self.assertTrue(start.wait(3))
        try:self.assertEqual(self.check()['code'],'CHECK_IN_PROGRESS')
        finally:release.set();t.join(4)
        self.assertEqual(self.calls,['oauth']);self.assertEqual(out[0]['code'],'REACHABLE')
    def test_redact_probe(self):
        out=self.check(probe=lambda _: {'code':'synthetic-secret','http_status':'private'});self.assertEqual(out['code'],'PROBE_INVALID');self.assertNotIn('secret',str(out))
    def test_failed_probe_exception_redacted(self):
        def failure(_):raise RuntimeError('synthetic-secret')
        out=self.check(probe=failure);self.assertEqual(out['code'],'PROBE_UNAVAILABLE');self.assertNotIn('secret',str(out))
    def test_retry_after_honored(self):
        a=self.check(probe=lambda _:n._result('HTTP_TEMPORARY',503,retry_after=5000));self.assertEqual(a['next_at'],self.now+5000)
    def test_curl_and_requests_have_separate_cooldowns(self):
        self.check();a=n.check(self.root,'oauth',probe=self.ok,clock=self.clock,transport='curl');self.assertEqual(a['code'],'REACHABLE');self.assertEqual(self.calls,['oauth','oauth'])
    def test_request_probe_is_bounded_and_no_extra_worker(self):
        from unittest.mock import Mock
        start=threading.Event();release=threading.Event();out=[]
        def slow(name):start.set();release.wait(3);return n._result('REACHABLE',401)
        with patch.object(n,'_request_once',side_effect=slow):
            t=threading.Thread(target=lambda:out.append(n.request_probe('oauth')));t.start();self.assertTrue(start.wait(3))
            try:self.assertEqual(n.request_probe('oauth')['code'],'WORKER_BUSY')
            finally:release.set();t.join(4)
        self.assertEqual(out[0]['code'],'REACHABLE')
    def test_request_does_not_read_body_or_follow_redirects(self):
        import requests
        from unittest.mock import MagicMock
        response=MagicMock();response.__enter__.return_value=response;response.status_code=401
        with patch.object(requests.adapters.HTTPAdapter,'send',return_value=response) as send:out=n._request_once('oauth')
        self.assertEqual(out['code'],'REACHABLE');send.assert_called_once();req=send.call_args.args[0]
        self.assertEqual((req.method,req.url),('GET',n.ENDPOINTS['oauth']));self.assertNotIn('Authorization',req.headers)
        self.assertEqual(send.call_args.kwargs['timeout'],(3,5));self.assertIs(send.call_args.kwargs['stream'],True)
        self.assertNotIn('content',[c[0] for c in response.mock_calls])
    def test_network_status_uses_fixed_endpoints(self):
        def stub(root,name,**kw):return {'endpoint':name,'code':'REACHABLE'}
        with patch.object(n,'check',side_effect=stub) as p:
            out=n.network_status(self.root)
        self.assertEqual(p.call_count,4);self.assertEqual({x['endpoint'] for x in out['probes']},set(n.ENDPOINTS));self.assertEqual(out['cloud_writes'],0);self.assertFalse(out['financial_replay'])

    def test_existing_gate_status_no_mutation(self):
        path=self.root/'google-oauth-events.sqlite3'
        self.assertEqual(n.refresh_gate_status(self.root)['status'],'NO_STATE')
        self.assertFalse(path.exists())
        gate=o.RefreshGate(self.root)
        with patch.object(o.time,'time',return_value=self.now):
            gate.defer(o.GoogleAuthError('AUTH_TRANSPORT_UNCERTAIN',stage='refresh'))
        before=path.read_bytes()
        a=n.refresh_gate_status(self.root,clock=self.clock)
        self.assertEqual(a['status'],'PAUSED');self.assertEqual(a['failures'],1)
        self.assertEqual(a['retry_at'],self.now+o.BACKOFF_SECONDS[0]);self.assertEqual(path.read_bytes(),before)
        self.now+=o.BACKOFF_SECONDS[0]
        self.assertEqual(n.refresh_gate_status(self.root,clock=self.clock)['status'],'PROBE_DUE')
        gate.clear();self.assertEqual(n.refresh_gate_status(self.root)['status'],'READY')
    def test_gate_independent_of_event_rotation(self):
        o.audit(self.root,service='drive',stage='refresh',code='AUTH_REFRESH_STARTED')
        with patch.object(o.time,'time',return_value=self.now):
            o.RefreshGate(self.root).defer(o.GoogleAuthError('AUTH_TRANSPORT_UNCERTAIN',stage='refresh'))
        with closing(sqlite3.connect(self.root/'google-oauth-events.sqlite3')) as c,c:c.execute('DELETE FROM events')
        self.assertEqual(n.refresh_gate_status(self.root,clock=self.clock)['status'],'PAUSED')
    def test_invalid_gate_state_is_not_reset(self):
        gate=o.RefreshGate(self.root)
        with gate._db() as c:c.execute('INSERT INTO refresh_gate VALUES(1,99,1,NULL)')
        p=self.root/'google-oauth-events.sqlite3';before=p.read_bytes()
        self.assertEqual(n.refresh_gate_status(self.root)['status'],'UNAVAILABLE')
        self.assertEqual(p.read_bytes(),before)

if __name__=='__main__':unittest.main()
