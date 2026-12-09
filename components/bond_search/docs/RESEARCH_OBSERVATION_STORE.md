# Observation store prototype

Internal SQLite component, operating only on an explicitly supplied dedicated
connection. Initialization is explicit; no runtime path, deployment, storage
location or local approval is presumed. No MCP write or read tool is added.
The previously registered read-only bond_review_observations stays unchanged.

The schema stores only canonical reported notes, subject, policy fingerprint
and stable note ID. Atomic inserts, idempotent replay and rollback on a
conflicting review hint. Reads are bounded to a current subject and policy
fingerprint, with deterministic ID cursor and integrity checks; review
scheduling hints are recomputed on read. Older contexts are retained but not
automatically reused. Concurrent inserts before a cursor may be missed until
pagination restarts. The content hash detects inconsistency, not adversarial
tampering or truth. All records remain unverified.

Eleven synthetic tests use temporary SQLite files and no external data.
No production DB, downloads, portfolio changes, Google writes or cross-subject
reuse. Before integration: agree dedicated local storage location, access
controls, local approval, retention/backup and a bounded retrieval interface.
