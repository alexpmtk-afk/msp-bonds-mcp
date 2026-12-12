"""Whole-server architecture and protocol checks; no external API or report data."""
import ast
import asyncio
import json
import os
import sys
import tomllib
import unittest
from importlib import metadata
from pathlib import Path

from mcp.client.session import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client
from msp_bonds_mcp.core.paths import runtime_dir

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "src" / "msp_bonds_mcp"
GOOGLE_ROOT = ROOT / "components" / "google_workspace"
VTB_ROOT = ROOT / "components" / "vtb_reports"
TELEGRAM_ROOT = ROOT / "components" / "telegram"


def child_names(path):
    return {entry.name for entry in path.iterdir() if entry.name != "__pycache__"}


class ComponentLayoutTests(unittest.TestCase):
    def test_functional_components_own_sources_tests_docs_config_and_metadata(self):
        self.assertEqual(child_names(PACKAGE), {"__init__.py", "core"})
        self.assertEqual(
            {p.name for p in GOOGLE_ROOT.iterdir()},
            {"src", "scripts", "tests", "docs", "config", "pyproject.toml"},
        )
        self.assertEqual(
            {p.name for p in VTB_ROOT.iterdir()},
            {"src", "tests", "docs", "config", "pyproject.toml"},
        )
        self.assertEqual(
            {p.name for p in TELEGRAM_ROOT.iterdir()},
            {"src", "tests", "docs", "config", "pyproject.toml"},
        )
        google = GOOGLE_ROOT / "src" / "msp_bonds_google"
        self.assertEqual(
            child_names(google),
            {"__init__.py", "approvals.py", "auth.py", "cli.py", "identity.py",
             "gmail_profile_diagnostic.py", "oauth_recovery.py", "network_recovery.py",
             "utils.py", "workspace.py", "writes.py"},
        )
        vtb = VTB_ROOT / "src" / "msp_bonds_vtb_reports"
        self.assertEqual(
            child_names(vtb),
            {
                "__init__.py",
                "archive.py",
                "archive_reconciliation.py",
                "broker_cash.py",
                "broker_securities.py",
                "broker_trades.py",
                "cash_balance_batch.py",
                "cash_balance_commit.py",
                "cash_balance_plan.py",
                "cash_balance_recovery.py",
                "cash_balance_runtime.py",
                "cbr_reference_archive.py",
                "cbr_reference_cache.py",
                "cbr_reference_match.py",
                "cbr_reference_workflow.py",
                "moex_reference_catalog.py",
                "moex_listing_reference.py",
                "moex_issues_reference.py",
                "classifier.py",
                "depot_pdf.py",
                "depot_statement.py",
                "depot_xlsx.py",
                "gmail_discovery.py",
                "historical_review.py",
                "identity_audit.py",
                "import_journal.py",
                "import_prepare.py",
                "import_recovery.py",
                "mail_routing.py",
                "native_account_commit.py",
                "native_account_journal.py",
                "native_account_plan.py",
                "native_account_runtime.py",
                "payout_pdf.py",
                "record_reconciliation.py",
                "report_diagnostics.py",
                "report_register.py",
                "report_register_commit.py",
                "report_register_journal.py",
                "report_register_recovery.py",
                "row_draft.py",
                "security_balance_audit.py",
                "security_balance_plan.py",
                "security_balance_journal.py",
                "security_balance_preflight.py",
                "security_balance_runtime.py",
                "security_reference_comparison.py",
                "security_scope_review.py",
                "structured_archive_runtime.py",
                "structured_preview.py",
                "structured_append_batch.py",
                "structured_target_snapshot.py",
                "text_extraction.py",
                "vtb_mail_intake.py",
                "vtb_registry_refresh.py",
            },
        )
        telegram = TELEGRAM_ROOT / "src" / "msp_bonds_telegram"
        self.assertEqual(
            child_names(telegram),
            {"__init__.py", "config.py", "credentials.py", "errors.py", "ledger.py",
             "mcp_tool.py", "sender.py", "transport.py"},
        )
        self.assertEqual(
            child_names(PACKAGE / "core"),
            {"__init__.py", "bond_dossier.py", "diagnostics.py", "paths.py", "server.py"},
        )

    def test_google_files_are_not_left_in_shared_source_tests_scripts_or_env(self):
        self.assertFalse((PACKAGE / "integrations").exists())
        self.assertFalse((PACKAGE / "modules").exists())
        self.assertFalse((ROOT / "scripts" / "google-local.ps1").exists())
        self.assertTrue((GOOGLE_ROOT / "scripts" / "google-local.ps1").is_file())
        self.assertFalse((ROOT / "CODEX_TASK_01_GOOGLE.txt").exists())
        self.assertTrue((GOOGLE_ROOT / "docs" / "CODEX_TASK_01_GOOGLE.txt").is_file())
        self.assertFalse(any(p.name.startswith("test_google") for p in (ROOT / "tests").glob("*.py")))
        self.assertTrue((GOOGLE_ROOT / "tests" / "test_google_core.py").is_file())
        self.assertTrue((GOOGLE_ROOT / "tests" / "test_google_identity.py").is_file())
        self.assertNotIn("MSP_GOOGLE_", (ROOT / ".env.example").read_text(encoding="utf-8"))
        self.assertIn("MSP_GOOGLE_", (GOOGLE_ROOT / "config" / ".env.example").read_text(encoding="utf-8"))
        self.assertIn("MSP_BONDS_REPORTS_ROOT", (VTB_ROOT / "config" / ".env.example").read_text(encoding="utf-8"))

    def test_removed_imports_and_duplicate_implementations_are_absent(self):
        roots = [
            ROOT / "src",
            GOOGLE_ROOT / "src",
            VTB_ROOT / "src",
            TELEGRAM_ROOT / "src",
            ROOT / "tests",
            GOOGLE_ROOT / "tests",
            VTB_ROOT / "tests",
            TELEGRAM_ROOT / "tests",
        ]
        files = [p for base in roots for p in base.rglob("*.py")]
        files.append(ROOT / "server.py")
        stale = []
        for path in files:
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom) and node.module:
                    if node.module.startswith((
                        "msp_bonds_mcp.integrations", "msp_bonds_mcp.modules",
                        "msp_bonds_mcp.archive", "msp_bonds_mcp.cli",
                    )):
                        stale.append(f"{path}: {node.module}")
        self.assertEqual(stale, [])
        code_roots = [ROOT / "src", GOOGLE_ROOT / "src", VTB_ROOT / "src", TELEGRAM_ROOT / "src"]
        implementations = [
            p for base in code_roots for p in base.rglob("*.py")
            if p.name in {"auth.py", "approvals.py", "identity.py", "workspace.py",
                          "writes.py", "archive.py", "cli.py"}
        ]
        by_name = {}
        for path in implementations:
            by_name.setdefault(path.name, []).append(path)
        self.assertEqual(
            {name: len(paths) for name, paths in by_name.items()},
            {"approvals.py": 1, "auth.py": 1, "identity.py": 1,
             "workspace.py": 1, "writes.py": 1, "cli.py": 1, "archive.py": 1},
        )

    def test_root_launcher_and_component_scripts(self):
        launcher = (ROOT / "server.py").read_text(encoding="utf-8")
        self.assertIn("from msp_bonds_mcp.core.server import mcp", launcher)
        self.assertNotIn("msp_bonds_google", launcher)
        install = (ROOT / "scripts" / "install-local.ps1").read_text(encoding="utf-8")
        self.assertIn("components/telegram", install)
        test_script = (ROOT / "scripts" / "test-all.ps1").read_text(encoding="utf-8")
        self.assertIn("components/telegram/tests", test_script)
        self.assertLess(install.index("components/vtb_reports"), install.index("components/google_workspace"))
        google_cli = (GOOGLE_ROOT / "scripts" / "google-local.ps1").read_text(encoding="utf-8")
        self.assertIn("msp_bonds_google.cli", google_cli)
        self.assertTrue((ROOT / "scripts" / "start-local.ps1").is_file())
        self.assertTrue((ROOT / "scripts" / "test-all.ps1").is_file())

    def test_runtime_path_remains_project_local(self):
        self.assertEqual(runtime_dir(), ROOT / "runtime")

    def test_source_and_installed_package_versions_agree(self):
        root_project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        google_project = tomllib.loads((GOOGLE_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        vtb_project = tomllib.loads((VTB_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        from msp_bonds_mcp import __version__ as root_version
        from msp_bonds_google import __version__ as google_version
        from msp_bonds_vtb_reports import __version__ as vtb_version
        telegram_project = tomllib.loads((TELEGRAM_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        from msp_bonds_telegram import __version__ as telegram_version
        self.assertEqual(root_project["project"]["version"], root_version)
        self.assertEqual(root_version, metadata.version("msp-bonds-mcp"))
        self.assertEqual(root_version, "0.4.0")
        self.assertEqual(google_project["project"]["version"], google_version)
        self.assertEqual(google_version, metadata.version("msp-bonds-google-workspace"))
        self.assertEqual(google_version, "0.3.1")
        self.assertEqual(vtb_project["project"]["version"], vtb_version)
        self.assertEqual(vtb_version, metadata.version("msp-bonds-vtb-reports"))
        self.assertEqual(vtb_version, "0.1.0")
        self.assertEqual(telegram_project["project"]["version"], telegram_version)
        self.assertEqual(telegram_version, metadata.version("msp-bonds-telegram"))
        self.assertEqual(telegram_version, "0.1.0")

    def test_stdio_preserves_legacy_schemas_and_matches_current_home_snapshot(self):
        original_expected = json.loads(
            (ROOT / "tests" / "fixtures" / "mcp_tools_v0_2_1.json").read_text(encoding="utf-8")
        )
        home_expected = json.loads(
            (ROOT / "tests" / "fixtures" / "mcp_tools_home_pre_telegram.json").read_text(encoding="utf-8")
        )
        current_expected = json.loads(
            (ROOT / "tests" / "fixtures" / "mcp_tools_home_current.json").read_text(encoding="utf-8")
        )
        allowed_env = {key: value for key, value in os.environ.items() if key.upper() in {
            "PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "USERPROFILE", "APPDATA", "LOCALAPPDATA"
        }}
        allowed_env["PYTHONDONTWRITEBYTECODE"] = "1"
        allowed_env["MSP_GOOGLE_WRITES_ENABLED"] = "0"
        allowed_env["PYTHONPATH"] = os.pathsep.join(
            str(path)
            for path in (
                ROOT / "src",
                ROOT / "components" / "google_workspace" / "src",
                ROOT / "components" / "vtb_reports" / "src",
                ROOT / "components" / "telegram" / "src",
                ROOT / "components" / "bond_search" / "src",
            )
        )
        params = StdioServerParameters(
            command=sys.executable,
            args=[str(ROOT / "server.py")],
            cwd=str(ROOT),
            env=allowed_env,
        )

        async def discover():
            async with stdio_client(params, errlog=sys.stderr) as (read_stream, write_stream):
                async with ClientSession(read_stream, write_stream) as session:
                    await session.initialize()
                    result = await session.list_tools()
                    return sorted(
                        [{"name": tool.name, "inputSchema": tool.input_schema} for tool in result.tools],
                        key=lambda item: item["name"],
                    )

        actual = asyncio.run(discover())
        actual_by_name = {item["name"]: item for item in actual}
        original_by_name = {item["name"]: item for item in original_expected}
        home_by_name = {item["name"]: item for item in home_expected}
        current_by_name = {item["name"]: item for item in current_expected}
        draft_expected = json.loads(
            (ROOT / "tests" / "fixtures" / "mcp_tools_research_draft.json").read_text(encoding="utf-8")
        )
        self.assertEqual(len(current_by_name), 26)
        self.assertEqual(len(actual_by_name), 33)
        self.assertEqual(actual, draft_expected)
        self.assertEqual(set(actual_by_name) - set(current_by_name),
                         {"bond_review_observations", "bond_read_observations",
                          "bond_save_observations", "bond_research_store_status",
                          "preview_vtb_report_register", "prepare_vtb_report_register",
                          "reconcile_vtb_report_register"})
        self.assertEqual(
            {name: actual_by_name[name] for name in original_by_name},
            original_by_name,
        )
        self.assertTrue(set(home_by_name).issubset(actual_by_name))
        self.assertEqual(
            {name: actual_by_name[name] for name in current_by_name},
            current_by_name,
        )
        self.assertIn("prepare_vtb_report_import", actual_by_name)



if __name__ == "__main__":
    unittest.main()

