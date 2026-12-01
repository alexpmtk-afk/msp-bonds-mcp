# Controlled local note persistence (draft)

The local store schema is now version 2 (prototype v1 was not deployed).
An existing v1 file is rejected; no automatic migration or overwrite.
The separate read and write flags default to disabled. Writes use existing
DB only, no implicit creation. MCP bond_save_observations validates the
same request against the current policy and requires a one-use exact batch
approval created by the interactive local operator. Local CLI
observation_runtime --approve-request --confirm-local-approval accepts
the same JSON request, prints canonical normalized notes and requires
APPROVE. No approval function is registered with MCP. Approval expires in
30 minutes, is tied to canonical payload including review hints and policy,
and is consumed atomically with inserts. Failure rolls back both.
Unverified observations never become verified facts by storage.

bond_research_store_status reports database page bytes, reusable page bytes,
schema and volume free space; excludes SQLite sidecars/backups and is not a
complete directory size. No full table scan, deletion, VACUUM or schedule.
Exact local approvals may add friction; any future broader authorization
must be explicitly agreed, not inferred. Seven synthetic tests and stdio
regression required. No HOME deployment or permission changes. Previous 26
tool schemas preserved; draft has 30 tools.

## Owner-approved append-only mode (29.11.2026)

The owner explicitly authorized automatic addition and reading of research
observations without manual approval for each batch. The local operator
must explicitly set MSP_BONDS_RESEARCH_WRITE_MODE=APPEND_ONLY and
MSP_BONDS_RESEARCH_WRITE_ENABLED=1 after separate deployment acceptance.
No client parameters set these controls. Unset write mode preserves
EXACT_APPROVAL; unset write enable disables both modes. Invalid mode fails
closed. Append uses the same bounded current-policy validation and atomic
deduplication. Conflicting existing records are not overwritten. Stored
observations remain unverified. No automatic deletion, trading, changes to
Google write approvals, or access to other databases. No actual HOME
environment changes in this revision. Status exposes configured effective
write mode and flag; neither proves ACL correctness or live acceptance.
Eight new synthetic temporary-file tests. All 30 draft schemas unchanged.
