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
