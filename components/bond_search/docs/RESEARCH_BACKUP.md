# Local SQLite backup (01.12.2026, draft)

The user-approved dedicated research SQLite is separate from all other data.
An operator-only CLI creates a consistent SQLite online backup in its fixed
backups subdirectory, verifies schema and quick_check, then publishes a
unique file. No external path, data export, remote MCP write registration,
automatic schedule, restoration, or deletion of previous backups. Six
synthetic tests; full CI required before deployment.

CLI after separate deployment: python -m
msp_bonds_bond_search.observation_backup --backup --confirm-local-approval
(use the existing project environment). The flag records operator intent,
not independent authentication. Existing directory ACL must remain restricted.

Conservative provisional technical guards: individual snapshot <=4 GiB,
at least 1 GiB free after estimated copy, 120s progress callback timeout
for the copy (not a hard timeout for verification or filesystem calls).
No retention policy or total-directory quota enforced. Backups may accumulate;
do not schedule repeated backups until retention and disk limits are agreed.
A backup is not a tested restoration. Backup schema and quick_check do not
prove correctness of underlying observations.

HOME 01.12: live 30 tools, 98 source files, storage status schema 2,
24 KiB, APPEND_ONLY, read/write active. Read and empty-batch rejection
checked with a synthetic identifier; no test rows inserted into production.
A transient policy-read failure was observed and retry succeeded. Existing
fixed A1:G100 policy range remains a known limitation. No real research,
trading or portfolio operations performed.

## Bounded maintenance and isolated restore drill

Revised code adds a fixed cumulative snapshot quota of 4 GiB (no deletion), a bounded directory scan, and an exclusive maintenance lock. An unexpected file, stale lock, insufficient space, or exceeded quota fails closed without deletion. The temporary restore drill opens the newest timestamp-named snapshot read-only, uses SQLite backup into a new private scratch directory, verifies schema and integrity and compares streaming digests of all rows after reopen. Scratch is removed on exit; production database and source snapshot are not replaced. Approval rows remain isolated and cannot be reactivated by this test. CLI --verify-restore --confirm-local-approval. Five additional synthetic tests. A real Windows drill and schedule registration remain operator-local; no recurring task installed. Quota applies to snapshots, not the live DB; a temporary restore copy needs additional free space. A crash may leave a lock or scratch for review; do not delete foreign files automatically.

## Accepted operational state (supersedes earlier draft status)

01.12.2026: bounded maintenance and isolated restore verified on HOME; daily 03:00 local schedule registered. 02.12.2026: operator supplied task scheduler output for the dedicated research backup, last run 18:03:30 local, exit code 0, next run 03.12.2026 03:00, StartWhenAvailable true. A fresh 24576-byte snapshot exists at 18:03:31. The scheduled job therefore completed successfully while the external tunnel was unavailable; the 03:00 on-time execution itself was not observed. No new backup retention or deletion policy was introduced.
