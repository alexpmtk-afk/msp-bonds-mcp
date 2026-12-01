# Direct research workflow (2026-11-29)

Owner clarification: speed and avoidance of duplicate work are primary.
The prior experimental document_text module and its tests are withdrawn from
this draft. Do not build a mandatory document downloader or PDF parser.
Existing working components and original VTB archive handling are unchanged.

1. Existing MCP returns current policy, routed sources and inspection guidance.
2. ChatGPT directly inspects relevant sources when accessible, without first
   transferring every document through MCP.
3. Return bounded structured observations: subject, policy fingerprint, check,
   source, reference, locator, reported text, observation time, optional review
   scheduling hint.
4. MCP can normalize these notes, remove exact repeats and surface due/unknown
   review dates. A caller's review date never establishes fact freshness.
   Unverified reports remain unverified and cannot be reused as verified facts.
5. Future work: trusted fact review, legal identity linkage, typed normalized
   values, approved freshness semantics, durable store and bounded retrieval;
   reuse only properly validated facts under the corresponding scope. No
   storage design or interface is approved by this draft.

The observation_record helper is pure and internal. No network, document I/O,
storage, trading, personalized selection, portfolio data, Google writes or
new MCP tools. Eight synthetic tests added; regression must be checked.
The established 26-tool contract remains unchanged. No HOME deployment.
