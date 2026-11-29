# Document text inspection — stage 5 (2026-11-29)

Draft internal helper. Processes explicitly supplied UTF-8 plain text and HTML
bytes in memory. No file-path access, remote fetching, parsing of scripts,
Google writes, persistent storage, or MCP registration. Rebuilds routing from
the trusted policy and plan; checks source membership and matching HTTPS host
(with www alias only). Sources without a registered HTTPS host fail closed.
The registry host check does not authenticate the artifact.

Captures SHA-256 of original bytes, byte count, source, requested subject,
policy fingerprint, retrieval time and optional supplied document date.
Extracted blocks retain plain-text line numbers or HTML source-node positions.
A bounded excerpt binds offsets in the extracted block, text and its own hash
to the artifact hash. HTML entities are decoded; this is not rendered text,
table reconstruction, byte-offset provenance or a complete visibility check.
All extracted excerpts remain unverified. Missing text, invalid encoding,
unsupported formats, invalid bounds and size limits are explicit; no silent
truncation. Metadata and document content must remain treated as untrusted data.

PDF/XLSX, character encoding detection, authentic acquisition, document
identity/currentness verification, field extraction, durable review, and
external adapter integration remain separate stages. Do not reuse the VTB
financial-report parser for unrelated documents without a reviewed interface.
No production deployment or data changes. Thirteen new synthetic tests,
full CI required; tests not claimed passed until CI confirms.
