import unittest
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
from unittest.mock import patch

from msp_bonds_mcp.core.bond_dossier import CHECKS, build_plan
from msp_bonds_bond_search.catalog import PolicySourceSnapshot, RULE_HEADERS, RESOURCE_HEADERS
from msp_bonds_bond_search.document_text import capture_document_text, document_excerpt
from msp_bonds_bond_search.research_routes import _FIELDS
from msp_bonds_bond_search.routes import EVIDENCE_ROUTES


class DocumentTextTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime.now(timezone.utc)
        names = {name for _, name, _ in CHECKS}
        names.update(name for _, groups in _FIELDS.values()
                     for group in groups for name in EVIDENCE_ROUTES[group])
        names.update("synthetic-extra-" + str(i) for i in range(26 - len(names)))
        rules = [list(RULE_HEADERS)] + [
            [str(i), "Synthetic topic", "Synthetic requirement", "Synthetic procedure",
             "Synthetic reference", "ДЕЙСТВУЕТ", ""]
            for i in range(1, 98)
        ]
        resources = [list(RESOURCE_HEADERS)] + [
            ["Synthetic", name, "https://example.invalid/registry", "Synthetic purpose",
             "Synthetic procedure", "Synthetic status", ""]
            for name in sorted(names)
        ]
        self.snapshot = PolicySourceSnapshot.from_sheet_rows(
            rules, resources, fetched_at=self.now)
        self.plan = build_plan(self.snapshot, include_ledger=True)
        self.plan["isin"] = "synthetic-subject"

    def capture(self, **changes):
        params = dict(check_code="financial_statements", source="ФНС — БФО",
                      document_url="https://example.invalid/doc", artifact_bytes=b"Header\n\nValue: 12",
                      media_type="text/plain", retrieved_at=self.now, now=self.now)
        params.update(changes)
        return capture_document_text(self.snapshot, self.plan, **params)

    def test_exact_bytes_and_line_locator(self):
        raw = "Заголовок\r\n\r\nСтрока 12".encode("utf-8-sig")
        c = self.capture(artifact_bytes=raw)
        self.assertEqual(c.artifact_sha256, sha256(raw).hexdigest())
        self.assertEqual(c.artifact_bytes, len(raw))
        self.assertEqual(c.blocks[1].locator, "text-line:3")
        self.assertEqual(c.status, "TEXT_EXTRACTED_REVIEW_REQUIRED")
        e = document_excerpt(c, block_index=1, start=0, end=6)
        self.assertEqual(e["text"], "Строка")
        self.assertEqual(e["excerpt_sha256"], sha256("Строка".encode()).hexdigest())
        self.assertEqual(e["artifact_sha256"], c.artifact_sha256)
        self.assertFalse(e["verified"])
        self.assertIsNone(e["document_date"])

    def test_html_nodes_and_skipped_elements(self):
        c = self.capture(media_type="text/html", artifact_bytes=(
            b"<head>metadata</head>\n<body><p>A &amp; B</p>"
            b"<script>bad</script><style>bad</style><template>bad</template>"
            b"<noscript>bad</noscript><iframe>bad</iframe><p>C</p></body>"))
        self.assertEqual([b.text for b in c.blocks], ["A & B", "C"])
        self.assertEqual(c.extraction_method, "HTML_TEXT_NODES_NOT_RENDERED")
        self.assertTrue(c.blocks[0].locator.startswith("html-source-line:2:column:"))

    def test_empty_text_is_not_evidence(self):
        c = self.capture(artifact_bytes=b" \n\t")
        self.assertEqual(c.status, "NO_TEXT_REVIEW_REQUIRED")
        self.assertEqual(c.blocks, ())

    def test_wrong_source_rejected(self):
        with self.assertRaisesRegex(ValueError, "SOURCE_NOT_ROUTED_FOR_CHECK"):
            self.capture(source="Банк России — ключевая ставка")

    def test_invalid_urls_and_host(self):
        for url in ("http://example.invalid/doc", "https://other.invalid/doc",
                    "https://example.invalid.evil.invalid/doc", "https://a@example.invalid/doc",
                    "https://example.invalid:443/doc", "https://example.invalid/doc#x",
                    " https://example.invalid/doc"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                self.capture(document_url=url)

    def test_source_url_unconfigured_fails(self):
        with self.assertRaises(ValueError):
            self.capture(document_url="")

    def test_unknown_encoding_and_binary(self):
        for raw in (b"\xff", b"a\x00b"):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                self.capture(artifact_bytes=raw)

    def test_unsupported_format(self):
        with self.assertRaisesRegex(ValueError, "UNSUPPORTED_MEDIA_TYPE"):
            self.capture(media_type="application/pdf")

    def test_limits_fail_closed(self):
        with patch("msp_bonds_bond_search.document_text.MAX_BYTES", 3):
            with self.assertRaisesRegex(ValueError, "INVALID_ARTIFACT"):
                self.capture()
        with patch("msp_bonds_bond_search.document_text.MAX_TEXT_CHARS", 5):
            with self.assertRaisesRegex(ValueError, "EXTRACTION_LIMIT"):
                self.capture()
        with patch("msp_bonds_bond_search.document_text.MAX_BLOCKS", 1):
            with self.assertRaisesRegex(ValueError, "EXTRACTION_LIMIT"):
                self.capture()

    def test_dates(self):
        c = self.capture(document_date=self.now.date())
        self.assertEqual(c.document_date, self.now.date())
        for changes in ({"retrieved_at": self.now.replace(tzinfo=None)},
                        {"retrieved_at": self.now + timedelta(seconds=1)},
                        {"document_date": self.now.date() + timedelta(days=1)},
                        {"document_date": self.now}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.capture(**changes)

    def test_invalid_excerpt_bounds(self):
        c = self.capture()
        for index, start, end in ((-1, 0, 1), (0, -1, 1), (0, 1, 1),
                                  (0, 0, 100), (True, 0, 1), (0, True, 2)):
            with self.subTest(index=index, start=start, end=end), self.assertRaises(ValueError):
                document_excerpt(c, block_index=index, start=start, end=end)

    def test_unclosed_ignored_html_is_not_complete(self):
        with self.assertRaisesRegex(ValueError, "HTML_UNCLOSED"):
            self.capture(media_type="text/html", artifact_bytes=b"<script>unfinished")

    def test_policy_mismatch(self):
        self.plan["methodology"]["fingerprint"] = "stale"
        with self.assertRaisesRegex(ValueError, "ROUTE_POLICY_MISMATCH"):
            self.capture()


if __name__ == "__main__":
    unittest.main()
