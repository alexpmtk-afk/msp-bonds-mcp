# Draft read-only observation exchange

The proposed extra tool bond_review_observations accepts isin, the exact current
policy fingerprint returned by bond_analyze, and a JSON list of at most 100
reported observations, bounded to 128000 characters. Each object includes
check_code, source, outcome, reference, locator, reported_text, observed_at;
review_by is optional. The server binds subject and policy itself, rejects
unknown fields, duplicate JSON keys, stale methodology, invalid source routes
and invalid dates. Outcomes are EVIDENCE_REPORTED, SOURCE_UNAVAILABLE,
NO_RELEVANT_DATA and CONFLICT_REPORTED. A failed access attempt is not evidence
of an adverse event. A review date is a hint, not verified freshness.

The response contains normalized notes, deduplication counts and reported
coverage for this batch only. Every note remains unverified; persisted=false.
No document download, database, write to Google, external source request,
portfolio access or trading. The previous 26-tool HOME fixture remains
unchanged; the new draft fixture explicitly adds one tool. No HOME deployment.
Seven synthetic exchange tests and full stdio regression are required.
