# Offline document reconciliation — 02.12.2026

Technical prototype only. Compares two explicitly supplied captures and their
actual bytes. Identifiers use exact namespace and organization ID, never a
name match. Object-specific documents must match exact object ID. Document ID,
revision and byte content must match. A caller-defined capture age policy
flags old captures for review; it does not prove document or fact currentness.

Different provider labels do not establish independent source verification.
Even a byte-for-byte match is a candidate for document-level deduplication,
not authorization to reuse factual conclusions. No external lookup, real
financial data, account access, decision automation, storage migration or MCP
tool registration. Synthetic unit tests only. HOME unavailable at start of
this task; no deployment or scheduled backup acceptance claimed.
