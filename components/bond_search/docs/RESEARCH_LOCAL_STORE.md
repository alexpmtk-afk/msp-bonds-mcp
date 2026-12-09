# Local research storage integration (29.11.2026)

Approved location: C:\MCP-HOME\msp-bonds-research-data\research.sqlite.
Backups are planned in the same root's backups subdirectory; no backup
routine, cleanup, retention or schedule has been approved or implemented.
The database is not an archive of documents and contains only reported
observations. No actual directories, databases, permissions or environment
variables are changed by this draft. Keep separate from source, VTB and
synchronized Drive directories.

Local setup after separate deployment approval:
- Operator creates the approved directory and restricts ACL to the authorized
  local MCP service/operator; ensure local disk, not junction/reparse path.
- Run the existing project Python environment's module
  msp_bonds_bond_search.observation_runtime with --initialize and
  --confirm-local-approval. The flag is explicit operator intent, not
  authentication. No remote MCP initialization tool exists.
- Enable read access locally via MSP_BONDS_RESEARCH_READ_ENABLED=1 only after
  local approval and verification; unset or other values disable reads.
  No caller-supplied path, no auto-creation on read, read-only SQLite URI
  plus query_only. The MCP tool returns current-policy pages of reported
  observations, not verified facts. Missing DB or unexpected schema fails
  closed. The existing 26 HOME schemas remain unchanged; the 28-tool draft
  adds review and read operations.

The write path remains internal and is not exposed to MCP yet. Local access
checks are not a substitute for ACL verification or protection against a
concurrent local path change. No automated deletion. Seven synthetic tests
exercise the adapter with temporary files. Full stdio regression required.

Superseded write limitation: see RESEARCH_CONTROLLED_WRITE.md for the owner-approved append-only mode; actual HOME activation remains separate.
