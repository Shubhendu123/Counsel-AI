# Counsel — 3-Minute Loom Script

Record against `localhost:3000` (workspace) and `localhost:3000/trust` (trust console).
No deployment needed. Total runtime: 3:00.

---

## 0:00 – 0:20 | Problem

**[Screen: dark desktop, no app visible. Speak to camera or narrate over a blank slide.
Or open the workspace page with an empty query field.
Either way — no app interaction yet. Let the problem land before the demo.]]**

> "It's 10 PM. A partner on a live acquisition gets a question from the buyer's counsel about indemnification caps across the three Nexus contracts. The associate who drafted them is on a flight. iManage has the documents but searching it takes 20 minutes and returns 400 results. The partner needs an answer in five minutes or the call slips.
>
> That's not a hypothetical. That's every Tuesday night at every AmLaw 100 firm. Counsel is built for that moment."

---

## 0:20 – 1:00 | Hero query end-to-end

**[Open workspace — `http://localhost:3000/workspace`. Matter M-2024-018 already selected in the left rail.]**

> "The partner types their question."

**[Type into the query box:]**
> `In matter M-2024-018, find the limitation-of-liability caps across all three contracts and flag any that deviate from our standard twelve-month fee cap.`

**[Hit Submit. Narrate over the SSE stream as it comes in — don't wait for it to finish:]**

> "The agent doesn't guess. It retrieves first. You can see the tool calls in the right panel — it's pulling matter metadata, then running three separate DMS searches scoped to M-2024-018."

**[Point to the right-side sources panel showing trace events.]**

> "Then it generates — streaming, citation-tagged."

**[Point to the inline superscript badges in the answer as they appear.]**

> "Every claim has a source. That badge is a link. Click it —"

**[Click one of the [DMS:...] citation badges.]**

> "— and you're reading the exact clause in the contract. Not a summary. The clause."

**[Pause one beat.]**

> "The partner has a grounded, citation-verified answer in 40 seconds."

---

## 1:00 – 1:40 | Trust Console

**[Navigate to `http://localhost:3000/trust`.]**

> "Now — what does the innovation lead see?"

**[Gesture at the KPI tiles at the top.]**

> "Citation faithfulness: 1.0. Every single cited passage in the last 15 queries entails the claim made about it. Source coverage: 1.0 — the agent called every tool it should have called. Hallucination risk: 4 uncited claims across 15 queries, in 2 queries."

**[Click on the faithfulness sparkline or the flagged queries row.]**

> "Every query is logged. Click any row."

**[Click a query row to expand it. Show the answer + trace + citation breakdown.]**

> "Full answer. Full retrieval trace — every tool call and every result. And per-citation scoring: did this passage actually support this claim? Yes or no, with a reason."

**[Scroll down through the citation details.]**

> "This is not vibes. This is a measurement framework. The partner trusts the answer because there's a citation. The knowledge platform lead trusts the system because there's an audit trail.

> Mata v. Avianca happened because no one checked. This console is the check."

---

## 1:40 – 2:20 | BYO Connector SDK

**[Open VS Code or your editor, navigate to `api/sdk/examples/firm_precedent_connector.py`.]**

> "The third layer is extensibility. Every data source the agent calls is a connector. Three ship with the platform — DMS, case law, matter metadata. Here's how you add a fourth."

**[Scroll through the file slowly. Highlight the class definition, then search(), then to_mcp_server().]**

> "47 lines. Implement `search()` — return a list of `ConnectorResult` objects. Declare your tool schema. Register it in main.py. That's it.

> This connector searches the firm's internal playbook files — five knowledge base entries about our standard positions on MFN clauses, indemnification, governing law.

> Watch what happens when I ask about it."

**[Switch back to the workspace. Type:]**
> `What's our firm's standard position on MFN clauses?`

**[Submit. Point to the trace panel as it appears.]**

> "Tool call: `firm_precedent_search`. Not the DMS, not case law — the firm's own playbook. The agent knows which tool to use because the schema describes it."

**[Once the answer appears:]**

> "Grounded in fp-003 — the MFN guidance document. Author, date, practice group. Cited."

**[Switch to terminal. Run:]**
```
python -m sdk.mcp_export firm_precedent_search
```

> "And this connector is MCP-compatible out of the box. One command exports a valid Model Context Protocol server spec — `inputSchema`, correct format, ready to drop into any MCP-compatible agent host. iManage, Westlaw, a proprietary docket system — same pattern, same portability."

---

## 2:20 – 3:00 | What I'd build next

**[Return to camera or blank screen. Speak directly.]**

> "Three things I'd prioritize as Knowledge Platform GPM.

> First — **connector marketplace with live MCP server hosting**. Today connectors run in-process. The right model is sidecars: each partner connector runs as a standalone MCP server, the agent calls it over the network. Separate security domains, independent deployment, and the technical foundation for a marketplace where firms can publish and subscribe.

> Second — **chunk-level ACL and ethical-wall enforcement**. The current build scopes retrieval to a matter by query parameter. Production requires policy-enforced filtering derived from the DMS's native permissions — so a user on an adverse matter cannot retrieve the other side's documents even if the query matches semantically.

> Third — **citation-graph traversal for case law**. Case law is a directed graph. When you retrieve *Dream Finders*, you should walk one hop to the citing and cited cases — because the controlling circuit authority, or the case that overrules it, is one edge away. Light Graph RAG over the CourtListener citation network, as a post-retrieval expansion step.

> The foundation is here. The measurement layer is here. The connector model is open. Those three investments turn this into a platform a firm can run in production."

---

**[End recording.]**

---

*Record at 1080p. No slides needed — all visuals are live app. Total: 3:00.*
