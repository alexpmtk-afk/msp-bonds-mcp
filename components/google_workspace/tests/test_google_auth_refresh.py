"""Actual Google SDK contract tests; no network, no real credential manager.
Replaces the old mock-only refresh test with the real public refresh_handler.
"""
from datetime import datetime,timedelta,timezone
import json,tempfile,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock,patch
from google.auth.transport import requests as google_requests
from google.oauth2.credentials import Credentials
from msp_bonds_google import auth

GMAIL_SCOPE='https://www.googleapis.com/auth/gmail.readonly'

def expiry(delta):return (datetime.now(timezone.utc)+delta).replace(tzinfo=None).isoformat()+'Z'
class OfflineSDKTests(unittest.TestCase):
    def setUp(self):
        d=tempfile.TemporaryDirectory();self.addCleanup(d.cleanup);self.root=Path(d.name)
        self.record={'token':'fake-old','refresh_token':'fake-refresh','client_id':'fake-client','client_secret':'fake-secret','scopes':[GMAIL_SCOPE],'expiry':expiry(-timedelta(hours=1))}
        self.store=Mock();self.store.get_password.side_effect=lambda *a:json.dumps(self.record)
        self.store.set_password.side_effect=self.save
        self.responses=[];self.calls=[]
        for p in (patch.object(auth,'runtime_dir',return_value=self.root),patch.object(auth,'_keyring',return_value=self.store),patch.object(google_requests,'Request',return_value=self.request)):
            p.start();self.addCleanup(p.stop)
    def save(self,service,name,raw):self.record=json.loads(raw)
    def request(self,**kw):
        self.calls.append(kw)
        if not self.responses:self.fail('unexpected token endpoint request')
        item=self.responses.pop(0)
        if isinstance(item,BaseException):raise item
        status,data=item;return SimpleNamespace(status=status,data=json.dumps(data).encode(),headers={})
    def success(self,token='fake-new',refresh_token='fake-rotated'):
        return (200,{'access_token':token,'refresh_token':refresh_token,'expires_in':3600,'scope':GMAIL_SCOPE})
    def load(self):return auth.load_credentials('synthetic-owner','gmail')
    def test_expired_gmail_access_token_refreshes_and_is_saved(self):
        self.responses=[self.success()];c=self.load();self.assertIsInstance(c,Credentials);self.assertEqual(c.token,'fake-new');self.assertIsNone(c.refresh_token);self.assertTrue(c.valid);self.assertEqual(self.record['refresh_token'],'fake-rotated');self.store.set_password.assert_called_once();self.assertEqual(len(self.calls),1);self.assertEqual(self.store.set_password.call_args.args[:2],(auth.APP_SERVICE,'synthetic-owner:gmail'))
    def test_valid_token_does_not_refresh_or_write(self):
        self.record['expiry']=expiry(timedelta(hours=1));c=self.load();self.assertEqual(c.token,'fake-old');self.assertFalse(self.calls);self.store.set_password.assert_not_called()
    def test_refresh_error_is_sanitized_and_not_saved(self):
        self.responses=[RuntimeError('fake-secret')]
        with self.assertRaises(auth.GoogleAuthError) as caught:self.load()
        self.assertIn('RuntimeError',str(caught.exception));self.assertNotIn('fake-secret',str(caught.exception));self.store.set_password.assert_not_called()
    def test_gmail_service_client_uses_shared_credentials_loader(self):
        credentials=object()
        with patch.object(auth,'load_credentials',return_value=credentials) as load,patch('googleapiclient.discovery.build') as build:
            self.assertIs(auth.service_client('synthetic-owner','gmail'),build.return_value)
        load.assert_called_once_with('synthetic-owner','gmail');build.assert_called_once_with('gmail','v1',credentials=credentials,cache_discovery=False)
    def test_sdk_before_request_refresh(self):
        self.record['expiry']=expiry(timedelta(hours=1));c=self.load();c.expiry=datetime.now(timezone.utc).replace(tzinfo=None)-timedelta(hours=1)
        self.record['expiry']=expiry(-timedelta(hours=1));self.responses=[self.success()];headers={}
        c.before_request(None,'GET','https://gmail.googleapis.com/',headers)
        self.assertEqual(headers['authorization'],'Bearer fake-new');self.assertEqual(len(self.calls),1);self.store.set_password.assert_called_once()
    def test_sdk_forced_refresh_reuses_newer_store(self):
        self.record['expiry']=expiry(timedelta(hours=1));c=self.load();self.record.update(token='newer',expiry=expiry(timedelta(hours=1)));c.refresh(None)
        self.assertEqual(c.token,'newer');self.assertFalse(self.calls);self.store.set_password.assert_not_called()
    def test_real_refresh_error_invalid_grant(self):
        self.responses=[(400,{'error':'invalid_grant','error_description':'fake-secret'})]
        with self.assertRaises(auth.GoogleAuthError) as caught:self.load()
        self.assertEqual(caught.exception.code,'AUTH_REAUTH_REQUIRED');self.assertNotIn('fake-secret',str(caught.exception));self.assertEqual(len(self.calls),1);self.store.set_password.assert_not_called()
    def test_real_sdk_transient_server_response(self):
        self.responses=[(503,{'error':'temporarily_unavailable'}),self.success()];c=self.load();self.assertEqual(c.token,'fake-new');self.assertEqual(len(self.calls),2);self.store.set_password.assert_called_once()
    def test_real_sdk_rate_limit_stops(self):
        self.responses=[(429,{'error':'temporarily_unavailable'})]
        with self.assertRaises(auth.GoogleAuthError) as caught:self.load()
        self.assertEqual(caught.exception.code,'AUTH_PROVIDER_RATE_LIMIT');self.assertEqual(len(self.calls),1);self.store.set_password.assert_not_called()
    def test_workspace_uses_drive_loader(self):
        credentials=object()
        with patch.object(auth,'load_credentials',return_value=credentials) as load,patch('googleapiclient.discovery.build') as build:
            self.assertIs(auth.workspace_client('synthetic-owner','sheets'),build.return_value)
        load.assert_called_once_with('synthetic-owner','drive');build.assert_called_once_with('sheets','v4',credentials=credentials,cache_discovery=False)
if __name__=='__main__':unittest.main()
