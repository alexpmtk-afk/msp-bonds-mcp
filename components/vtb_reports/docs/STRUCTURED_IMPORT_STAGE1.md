# Structured VTB import — stage 1 (29.11.2026)

Status: structural survey and pure reconciliation prototype. Not an installed MCP tool or production importer. No cloud writes. Original documents and account-specific values must stay outside the public repository.

## Structural contracts observed in XLSX and text-layer PDF

| Source section | Target sheet / responsibility |
| --- | --- |
| Agreement / subaccount and depository account identification | Счета; keep identifiers of different namespaces separate until their mapping is confirmed |
| Отчёт об остатках денежных средств | Остатки денег; resolve grouped headers, distinguish incoming, outgoing, planned, market component, and total |
| Движение денежных средств | Движение денег; date, amount, currency, operation type, comment; a separate operation ID is not guaranteed |
| Отчёт об остатках ценных бумаг | Остатки бумаг; distinguish incoming, outgoing and planned quantity, venue, price currency, nominal, NKD, as-of date; keep optional valuation and coupon facts separate from identity |
| Движение ценных бумаг | Движение бумаг; instrument, venue/depository section, date, quantity, operation type, comment; do not infer an ID from a row number |
| Заключенные / Завершенные / Незавершенные сделки | Сделки; reconcile broker trade ID and exchange/venue scope, preserve state and evidence. Do not count the same trade again when settled. Separate planned delivery/payment dates from actual dates; preserve price currency, settlement currency, NKD-inclusive amount and individual fees |
| Выписка о состоянии счета депо (XLSX/PDF) | Счета, Облигации, Остатки бумаг; account/section/storage scope, ISIN, issuer, registration number, nominal and quantity |
| Отчёт о выплатах по ценным бумагам (PDF) | Выплаты; payment type, corporate action number, record date, ISIN, quantity, amount per security, gross, tax breakdown with currencies, withheld commission, net, payment currency, exchange rates and payment date. Do not infer credit date or payment ID from the date alone |

Recognize XLSX sections by normalized header labels, not fixed column letters or row numbers; resolve merged/multi-level headers and distinguish totals from detail. Preserve date precision, currency, decimal values, signs and exact source coordinates. A missing section is not a proof of zero unless report scope and completeness are established. For PDF use positional table extraction, repeated headers and page continuation; do not mistake the presence of a text layer for reliable row parsing. Mixed historical instruments and derivatives require an explicit scope decision; do not classify them as bonds or silently drop their cash effects. No unsupported data invented.

## Identity and reconciliation

Each account needs a verified account/subaccount alias mapping. An instrument is identified by a verified ISIN, not by its name. Trade/operation/payment IDs need evidence of uniqueness in the corresponding broker/account/venue/time namespace; preserve leading zeros. For snapshots use account, instrument/currency, actual as-of date, section, venue/storage scope and balance kind, with confirmed completeness. Do not conflate totals and components. Use one versioned logical key and a separate canonical data hash; exclude source coordinates and ingestion metadata from the business hash. Retain the evidence of every contributing report in a local provenance index. A source ref is unique per source-document observation and target record, not an event ID.

`record_reconciliation.py` is a pure comparison core for candidates whose identities and normalized values have already been established. A fresh, complete snapshot must be read from Sheets; recompute hashes from actual business cells and validate schema rather than trusting an old index or an existing hash column. Exact stable-key/hash matches are not inserted; repeated identical keys inside a batch are grouped. New keys are candidates for ADD, not authorized writes. A mismatch is a conflict; duplicate/malformed existing keys block the plan. No-ID observations are REVIEW even when their value fingerprint is unique. A safe multiset matcher will require validated period coverage, multiplicity, source precedence and cross-document evidence; two legitimate equal-valued operations must never be collapsed by a simple set or guessed ordinal. A missing ID must not be replaced by a report SHA, filename or row number.

## Required later stages

1. Implement a read-only typed extractor for each section and format, with strict header recognition, account resolution, unknown-value and non-bond scope checks. Existing text extraction is not a row-level parser. No original modifications.
2. Validate all observed variants on HOME in private read-only runs and synthetic fixtures. Reconcile trades across section state changes; validate payment/money/depot cross-links so one cash event is never counted twice. Verify source date coverage and settlement semantics, exact decimal totals, multiplicity and end-of-period balances. Unknown or ambiguous identity goes to review, not to a guessed key.
3. Establish final column schema and version, including separate broker/exchange IDs, delivery/payment dates, fee and tax breakdown, venue/storage and completeness. Read current Sheets structure by names/IDs, not guessed coordinates. Existing nonempty data and search methodology remain untouched.
4. Implement a local SQLite provenance and reconciliation cache and a fresh-sheet read, plan, approved write, read-back workflow. Serialized writer, pre-write revalidation, immutable plan, idempotent recovery after uncertain API result, no automatic overwrite or delete. Do not use local index as the authoritative source of existing rows.
5. Register bounded read-only diagnostic/prepare tools only after parser tests; write operations retain separate local owner approval and disabled-by-default write gate. No schedule. Confirm end-to-end on first new real report separately.

Tests at this stage: 18 isolated synthetic unit tests passed. No Google calls, no MCP registration, no full-suite regression, no financial records uploaded. Existing runtime and current 26-tool contract are unchanged by this prototype.

## Stage 2A — read-only XLSX depository extractor (01.12.2026)

Implemented depot_xlsx.py and test_depot_xlsx.py. The parser reads bounded XLSX XML, maps exact normalized header labels to fields, preserves source row/sheet, source SHA-256, depository account namespace, as-of date with explicit end-of-operational-day precision, section and storage, instrument type, ISIN, exact Decimal quantities and nominal. It verifies ISIN checksums, unique instrument rows within a block, section subtotals, grand total and equality by instrument and attributes across detailed and summary blocks. Only detailed rows are returned. Unknown layout, formulas, missing totals, invalid fields or reconciliation errors return NEEDS_REVIEW and no usable records. No owner identity is retained from the preamble. All instrument types are preserved; the importer must independently resolve approved account aliases and instrument scope. Numeric identifiers require additional format validation outside the tested layout. No inferred time, account mapping, portfolio record key or write permission.

Acceptance: 18/18 synthetic tests passed in the isolated environment and six privately tested XLSX statements all reconciled (including repeated account totals). No real file contents, account IDs, ISINs, quantities or financial records committed. Exact tested code/test Git blobs: 826c875686f4c67f1890d2683f51bfa71fc2a8da and e7a80bc16aec7dab6bd2294e37c154a9e0dc2035. This is a new parser only: no HOME installation, MCP registration, full regression, Sheets writes or live import acceptance. The other formats (depository PDF, broker XLSX and payout PDF), account alias and scope resolution, complete business keys and approved-write integration remain open. PR stays draft.
