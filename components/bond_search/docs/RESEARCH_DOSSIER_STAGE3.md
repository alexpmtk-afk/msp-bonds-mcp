# Dossier route integration — stage 3 (2026-11-29)

Draft only. The existing read-only bond_analyze input schema remains unchanged.
The server generates the existing 27 checks from the current policy snapshot,
adds check scope, candidate source names, missing alternatives and a routing
summary, and initializes the stage 1–2 progress ledger without observations.
With include_ledger=true, detailed source registry metadata and reverse routed
check lists are returned alongside the original rule/source ledgers. The
default output stays compact. Routing does not fetch external sources; the
previous explicitly optional MOEX path remains separate. Errors fail closed.

All routes are candidate inspection paths, not evidence that a source is
accessible or appropriate for the exact fact, and no route is marked verified.
No client observations are accepted by this existing endpoint. A persistent
research session, document-level requirements, fact validation and a bounded
observation interface require subsequent work. No portfolio or Google writes,
no trading functions, no new MCP tools, no HOME installation. The fixed
100-row policy reader is unchanged and still requires a separate correction.

Five integration tests added to the existing dossier suite; full CI required.
