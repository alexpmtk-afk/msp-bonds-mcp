"""Recovery using the installed Google SDK and synthetic HTTP replies only."""
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from google.auth.exceptions import TransportError
from google.oauth2.credentials import Credentials
from requests.exceptions import ConnectTimeout, ReadTimeout, SSLError

from msp_bonds_google import oauth_recovery as recovery

SCOPE = "https://www.googleapis.com/auth/gmail.readonly"


class OAuthNetworkRecoveryTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.record = {
            "token": "synthetic-old", "refresh_token": "synthetic-refresh",
            "client_id": "synthetic-client", "client_secret": "synthetic-secret",
            "scopes": [SCOPE], "expiry": "2000-01-01T00:00:00Z",
        }
        self.calls = []
        self.queue = []
        self.writes = 0
        self.now = 1800000000
        clock = patch.object(recovery.time, "time", side_effect=lambda: self.now)
        clock.start()
        self.addCleanup(clock.stop)

    def write(self, raw):
        self.writes += 1
        self.record = json.loads(raw)

    def request(self, **kwargs):
        self.calls.append(kwargs)
        if not self.queue:
            self.fail("unexpected network request")
        result = self.queue.pop(0)
        if isinstance(result, Exception):
            raise result
        status, data, headers = result
        return SimpleNamespace(status=status, headers=headers, data=json.dumps(data).encode())

    def coordinator(self, service="gmail"):
        return recovery.Coordinator(
            self.root, service, [SCOPE], lambda: dict(self.record), self.write,
            Credentials.from_authorized_user_info, lambda: self.request,
        )

    def assert_code(self, code, service="gmail"):
        with self.assertRaises(recovery.GoogleAuthError) as found:
            self.coordinator(service).obtain()
        self.assertEqual(found.exception.code, code)
        self.assertNotIn("synthetic-secret", str(found.exception))
        return found.exception

    def test_outage_shared_between_services_and_coordinator_instances(self):
        self.queue = [TransportError(ReadTimeout("synthetic-secret"))]
        err = self.assert_code("AUTH_TRANSPORT_UNCERTAIN")
        self.assertEqual(err.error_type, "ReadTimeout")
        self.assert_code("AUTH_REFRESH_PAUSED", service="drive")
        self.now += recovery.BACKOFF_SECONDS[0]
        self.queue = [TransportError(SSLError("synthetic-secret"))]
        err = self.assert_code("AUTH_TRANSPORT_UNCERTAIN", service="drive")
        self.assertEqual(err.error_type, "SSLError")
        self.assert_code("AUTH_REFRESH_PAUSED")
        self.assertEqual([x["method"] for x in self.calls], ["POST", "HEAD"])
        self.assertEqual(self.writes, 0)
        self.assertNotIn("body", self.calls[1])
        self.assertNotIn("headers", self.calls[1])
        self.assertTrue(all(not x["allow_redirects"] for x in self.calls))

    def test_verified_recovery_clears_pause(self):
        self.queue = [TransportError(ReadTimeout())]
        self.assert_code("AUTH_TRANSPORT_UNCERTAIN")
        self.now += recovery.BACKOFF_SECONDS[0]
        self.queue = [(405, {}, {}), (200, {
            "access_token": "synthetic-new", "expires_in": 3600, "scope": SCOPE,
        }, {})]
        self.assertEqual(self.coordinator().obtain().token, "synthetic-new")
        self.assertEqual(self.coordinator().obtain().token, "synthetic-new")
        self.assertEqual([x["method"] for x in self.calls], ["POST", "HEAD", "POST"])
        self.assertEqual(self.writes, 1)
        self.assertEqual(recovery.recent_events(self.root)["events"][0]["code"], "AUTH_REFRESH_VERIFIED")

    def test_valid_token_bypasses_refresh_gate(self):
        self.queue = [TransportError(ReadTimeout())]
        self.assert_code("AUTH_TRANSPORT_UNCERTAIN")
        self.record["expiry"] = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
        self.assertEqual(self.coordinator("drive").obtain().token, "synthetic-old")
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.writes, 0)

    def test_retry_after_is_shared_and_prevents_sdk_retry(self):
        self.queue = [(503, {"error": "temporarily_unavailable"}, {"Retry-After": "180"})]
        self.assert_code("AUTH_PROVIDER_TEMPORARY")
        self.now += 179
        self.assert_code("AUTH_REFRESH_PAUSED")
        self.now += 1
        self.queue = [(302, {}, {"location": "https://example.invalid"})]
        self.assert_code("AUTH_REFRESH_PROBE_UNAVAILABLE")
        self.assertEqual([x["method"] for x in self.calls], ["POST", "HEAD"])
        self.assertEqual(self.writes, 0)

    def test_confirmed_invalid_grant_remains_distinct(self):
        self.queue = [TransportError(ReadTimeout())]
        self.assert_code("AUTH_TRANSPORT_UNCERTAIN")
        self.now += recovery.BACKOFF_SECONDS[0]
        self.queue = [(405, {}, {}), (400, {"error": "invalid_grant"}, {})]
        self.assert_code("AUTH_REAUTH_REQUIRED")
        self.assertEqual([x["method"] for x in self.calls], ["POST", "HEAD", "POST"])
        self.assertEqual(self.writes, 0)

    def test_nested_connect_failure_classification(self):
        wrapped = TransportError(ConnectTimeout("synthetic-secret"))
        self.assertEqual(recovery._transport_type(wrapped), "ConnectTimeout")
