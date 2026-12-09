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

## Acceptance, 02.12.2026

PR 15 merged at c55d369f46bca85527581ea48a8495b6795fd082. Exact tested tree, Windows CI 46910815601: 523/523 tests passed, including 11 synthetic comparison tests. This remains an offline technical prototype, not an installed HOME tool or independent source verification system. HOME reachable again; 30 tools and 99 diagnostic files. No deployment claimed. No automatic reuse of factual conclusions.
