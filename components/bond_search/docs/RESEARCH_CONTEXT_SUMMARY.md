# Complete range loading and bounded accumulated coverage (draft, 01.12.2026)

Read the canonical seven columns A:G for both policy tabs, instead of A1:G100.
The existing Workspace reader caps responses at 300 rows and 50,000 cell
characters. The policy adapter independently enforces the same upper limits.
No silent truncation, no additional Sheets authorization. The current dossier
mapping must still reject unknown/unmapped rules; this change does not invent
a mapping for new rule IDs. This is full-column reading within provider bounds,
not unlimited pagination. If the bound is exceeded, explicitly report failure.
Two reads are not an atomic multi-tab snapshot.

summarize_context is an internal SQLite function, not an MCP tool yet. A single
bounded indexed query reads at most 2,001 rows of an exact ISIN and policy
fingerprint. Validate up to 2,000 rows using the same read integrity checks.
Return explicit review-required status without a partial aggregate above that
limit. Aggregate counts and conflict/gap/not-started states, review scheduling
hints; never confirm facts, resolve conflicts or infer freshness from dates.
No cross-issuer sharing, no decision, no portfolio modifications, no storage
schema change. coverage_complete means only that the bounded current-context
row enumeration was complete, not that any research is complete.
Seven synthetic tests added. Integration/deployment and CI pending.

HOME user-confirmed 26/26 storage tests and first verified 24 KiB backup on
01.12.2026. No automatic backup schedule or cleanup. No production test notes.

Integration update: bond_analyze now reads the bounded current-context summary through the local read-enabled adapter. No new MCP inputs or schemas. If storage is disabled, corrupt, unavailable, or oversized, the initial plan remains visible with explicit unknown stored coverage. The summary never marks a check verified, changes readiness gates, or produces a decision. Four synthetic integration/runtime tests added; deployment pending.

Scope/currentness update: every summary row carries its server-defined ISSUE/ISSUER/ISSUE_OR_ISSUER/DERIVED/CONTEXT classification, first/last reported observation timestamps, explicit review flags and NOT_ESTABLISHED fact currentness. Scope groups partition checks and counts. These are descriptive metadata, not issuer identity or verified facts. No cross-subject merging, issuer association by name, or inferred currentness from timestamps. Three additional synthetic tests. Binding to a verified issuer identifier and source versions remains an unresolved prerequisite for cross-subject reuse. No schema migration.

Optional `document` metadata is accepted for reported evidence in direct issue/issuer scopes. Required keys: scope, identifier_type, identifier, document_id, artifact_sha256, document_date. Corporate INN/OGRN checksum, exact issue context, registered HTTPS host, and observation-date ordering are checked syntactically; no external lookup or verification. Old JSON payload and note hashes are unchanged. Identical reported artifact versions are counted, distinct reported hashes and identifier conflicts are exposed, but never silently overwrite or authorize skipping currentness review. No cross-subject binding or reuse. Six synthetic tests. API remains a JSON string; this extension is optional. No database migration.
