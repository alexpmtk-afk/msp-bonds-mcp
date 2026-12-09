"""Security behavior and OAuth scope regression checks."""
import hashlib
import json
import os
import tempfile
from unittest.mock import patch
import unittest
from pathlib import Path

from msp_bonds_google.auth import SCOPES
from msp_bonds_google.approvals import ALLOWED_ACTIONS

ROOT = Path(__file__).resolve().parents[3]
PACKAGE = ROOT / "components" / "google_workspace" / "src" / "msp_bonds_google"
FIXTURE = ROOT / "components" / "google_workspace" / "tests" / "fixtures" / "security_baseline_v0_3_0.json"


class GoogleSecurityTests(unittest.TestCase):
    def test_sensitive_module_code_matches_v030_after_import_path_normalization(self):
        baseline = json.loads(FIXTURE.read_text(encoding="utf-8"))["sha256"]
        mapping = {
            "src/msp_bonds_mcp/integrations/google/auth.py": "auth.py",
            "src/msp_bonds_mcp/integrations/google/approvals.py": "approvals.py",
            "src/msp_bonds_mcp/integrations/google/writes.py": "writes.py",
        }
        self.assertEqual(set(baseline), set(mapping))
        for old_path, filename in mapping.items():
            source = (PACKAGE / filename).read_text(encoding="utf-8")
            normalized = source.replace(
                "from msp_bonds_mcp.core.paths import runtime_dir",
                "from ...core.paths import runtime_dir",
            )
            # Only the new exact, separately approved register action is added.
            if filename == "approvals.py":
                register_validator = "    if action == \"vtb_report_register_append\":\n        try:\n            from msp_bonds_vtb_reports.report_register_commit import validate_intent\n            validate_intent(payload)\n        except (ValueError, TypeError, KeyError, AttributeError, ImportError) as exc:\n            raise InputError(\"Invalid report register append plan\") from exc\n        return\n"
                self.assertEqual(normalized.count(register_validator), 1)
                normalized = normalized.replace(register_validator, "", 1)
                register_allow = "\"gmail_add_labels\", \"vtb_native_accounts_append\", \"vtb_cash_balances_append\", \"vtb_cash_journal_finalize\", \"vtb_report_register_append\","
                self.assertEqual(normalized.count(register_allow), 1)
                normalized = normalized.replace(register_allow, "\"gmail_add_labels\", \"vtb_native_accounts_append\", \"vtb_cash_balances_append\", \"vtb_cash_journal_finalize\",", 1)
            if filename == "writes.py":
                register_dispatch = "    if action == \"vtb_report_register_append\":\n        from msp_bonds_vtb_reports.report_register_commit import execute_home_register_append\n        return execute_home_register_append(p, plan_id)\n\n"
                self.assertEqual(normalized.count(register_dispatch), 1)
                normalized = normalized.replace(register_dispatch, "", 1)
            # Only the exact previously reviewed VTB branches may differ from
            # main. After stripping them the original baseline still applies.
            if filename == "approvals.py":
                reviewed = "    if action == \"vtb_cash_journal_finalize\":\n        try:\n            from msp_bonds_vtb_reports.cash_balance_recovery import validate_intent\n            validate_intent(payload)\n        except (ValueError, TypeError, KeyError, AttributeError, ImportError) as exc:\n            raise InputError(\"Invalid cash journal recovery plan\") from exc\n        return\n    if action == \"vtb_cash_balances_append\":\n        try:\n            from msp_bonds_vtb_reports.cash_balance_commit import validate_intent\n            validate_intent(payload)\n        except (ValueError, TypeError, KeyError, AttributeError, ImportError) as exc:\n            raise InputError(\"Invalid cash balance append plan\") from exc\n        return\n    if action == \"vtb_native_accounts_append\":\n        # Narrow action; no arbitrary sheet/range parameters and no bypass of\n        # the ordinary pending/locally-approved/consumed lifecycle.\n        try:\n            from msp_bonds_vtb_reports.native_account_commit import validate_intent\n            validate_intent(payload)\n            if len(json.dumps(payload, ensure_ascii=False)) > 150_000:\n                raise ValueError(\"Plan too large\")\n        except (ValueError, TypeError, KeyError, ImportError) as exc:\n            raise InputError(\"Invalid native account append plan\") from exc\n        return\n"
                self.assertEqual(normalized.count(reviewed), 1)
                normalized = normalized.replace(reviewed, "", 1)
                allowed = "\"gmail_add_labels\", \"vtb_native_accounts_append\", \"vtb_cash_balances_append\", \"vtb_cash_journal_finalize\","
                self.assertEqual(normalized.count(allowed), 1)
                normalized = normalized.replace(allowed, '"gmail_add_labels",', 1)
            if filename == "writes.py":
                reviewed_vtb = "    if action == \"vtb_cash_journal_finalize\":\n        from msp_bonds_vtb_reports.cash_balance_recovery import execute_home_cash_recovery\n        return execute_home_cash_recovery(p, plan_id)\n\n    if action == \"vtb_cash_balances_append\":\n        from msp_bonds_vtb_reports.cash_balance_commit import execute_home_cash_append\n        return execute_home_cash_append(p, plan_id)\n\n    if action == \"vtb_native_accounts_append\":\n        # Global switch and one-time local approval have already been checked.\n        # The scoped adapter re-derives exact source rows and complete snapshot.\n        from msp_bonds_vtb_reports.native_account_commit import execute_home_account_append\n        return execute_home_account_append(p, plan_id)\n\n"
                self.assertEqual(normalized.count(reviewed_vtb), 1)
                normalized = normalized.replace(reviewed_vtb, "", 1)
                # Exactly one previously introduced registry-refresh addition is permitted.
                # Validate the entire reviewed file as well as the unchanged v0.3.0 fixture.
                self.assertEqual(hashlib.sha256(normalized.encode("utf-8")).hexdigest(),
                                 "d6498ef1a72d6194ee3c50efd8d889812d93754adf3608c15c90a4e2f3cdf580")
                reviewed = '        result = _upload(content, p["name"], p["parent_id"], _mime_for_name(p["name"]))\n        if result.get("status") == "VERIFIED":\n            try:\n                from msp_bonds_vtb_reports.vtb_registry_refresh import refresh_vtb_registry\n                result["vtb_registry"] = refresh_vtb_registry(\n                    target_parent_id=p["parent_id"], expected_name=p["name"],\n                    expected_file_id=result["file_id"], expected_sha256=result["sha256"],\n                )\n            except Exception as exc:\n                # Upload is already complete; never mask success with indexing failure.\n                result["vtb_registry"] = {"status": "ERROR", "error_type": type(exc).__name__}\n        return result'
                self.assertEqual(normalized.count(reviewed), 1)
                normalized = normalized.replace(reviewed, '        return _upload(content, p["name"], p["parent_id"], _mime_for_name(p["name"]))', 1)
            digest = hashlib.sha256(normalized.encode("utf-8")).hexdigest()
            if filename == "auth.py":
                # Reviewed OAuth-only replacement. Keep the historical fixture
                # intact; no relaxation for approvals or writes.
                self.assertEqual(digest, "64b043284e0a74e0685155051d9a34223ad602ac2b7441e892b879f292b82421", filename)
            else:
                self.assertEqual(digest, baseline[old_path], filename)

    def test_reviewed_oauth_recovery_sources(self):
        expected = {
            "oauth_recovery.py": "03f944dd191a22a219bdf11d91dfbf5451265f3199ac6cf66a1d24435252f576",
            "network_recovery.py": "2e36641a6cf6b5ba3c7cf298dbcb726e755c469d2c7f7d6e337091328b87e666",
        }
        for name, digest in expected.items():
            source = (PACKAGE / name).read_text(encoding="utf-8")
            self.assertEqual(hashlib.sha256(source.encode("utf-8")).hexdigest(), digest, name)

    def test_oauth_scopes_and_remote_write_actions_are_unchanged(self):
        self.assertEqual(SCOPES["drive"], ["https://www.googleapis.com/auth/drive"])
        self.assertEqual(SCOPES["gmail"], ["https://www.googleapis.com/auth/gmail.readonly"])
        self.assertEqual(SCOPES["gmail_write"], ["https://www.googleapis.com/auth/gmail.modify"])
        self.assertEqual(ALLOWED_ACTIONS, {
            "drive_create_text", "drive_upload_staged", "drive_replace_text",
            "drive_move", "drive_trash", "docs_replace_all", "sheets_update_values",
            "gmail_add_labels", "vtb_native_accounts_append",
            "vtb_cash_balances_append", "vtb_cash_journal_finalize", "vtb_report_register_append",
        })


    def test_registry_hook_does_not_bypass_write_gate(self):
        from msp_bonds_google import writes
        from msp_bonds_google.utils import InputError
        with patch.dict(os.environ, {"MSP_GOOGLE_WRITES_ENABLED": "0"}), \
             patch.object(writes, "consume_approved") as approval, \
             patch.object(writes, "_upload") as upload:
            with self.assertRaises(InputError):
                writes.execute("synthetic")
            approval.assert_not_called()
            upload.assert_not_called()

    def test_registry_hook_only_after_verified_upload(self):
        from msp_bonds_google import writes
        from msp_bonds_vtb_reports import vtb_registry_refresh as registry
        data = b"synthetic document"
        digest = hashlib.sha256(data).hexdigest()
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            (path / "sample.pdf").write_bytes(data)
            plan = {"action": "drive_upload_staged", "params": {"staged_name": "sample.pdf",
                    "name": "sample.pdf", "parent_id": "synthetic-parent", "expected_sha256": digest}}
            for status in ("VERIFIED", "READBACK_MISMATCH_NEEDS_REVIEW"):
                with self.subTest(status=status), \
                     patch.dict(os.environ, {"MSP_GOOGLE_WRITES_ENABLED": "1"}), \
                     patch.object(writes, "consume_approved", return_value=plan) as approval, \
                     patch.object(writes, "staging_dir", return_value=path), \
                     patch.object(writes, "assert_same_account") as identity, \
                     patch.object(writes, "_upload", return_value={"status": status, "file_id": "synthetic-file", "sha256": digest}) as upload, \
                     patch.object(registry, "refresh_vtb_registry", return_value={"status": "DEFERRED_LOCAL_SYNC"}) as refresh:
                    result = writes.execute("synthetic")
                    approval.assert_called_once_with("synthetic")
                    identity.assert_called_once()
                    upload.assert_called_once()
                    if status == "VERIFIED":
                        refresh.assert_called_once_with(target_parent_id="synthetic-parent", expected_name="sample.pdf", expected_file_id="synthetic-file", expected_sha256=digest)
                        self.assertEqual(result["vtb_registry"]["status"], "DEFERRED_LOCAL_SYNC")
                    else:
                        refresh.assert_not_called()
                        self.assertNotIn("vtb_registry", result)


if __name__ == "__main__":
    unittest.main()
