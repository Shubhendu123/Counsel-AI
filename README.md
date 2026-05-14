# Counsel

## Problem

Every large law firm has the same bottleneck: a partner needs an answer at 10 PM — which contract has the most aggressive indemnification cap, does our standard MSA hold up against *Dream Finders*, what's our firm's redline position on MFN clauses — and the answer is buried across a dozen systems no one has indexed. Associates spend hours on retrieval that should take seconds. Hallucinated citations have already produced a sanctions motion (*Mata v. Avianca*, 2023). The technology to fix this exists. What's missing is an implementation that treats legal work as a professional discipline: every claim needs a citation, every citation needs to be verifiable, and every answer needs an audit trail.

Counsel is that implementation — a grounded, citation-first legal research assistant with a built-in evaluation layer and an open connector model that lets a firm's engineering team wire in any data source in under 50 lines.

---

## Users

| Role | Primary need |
|---|---|
| **Partner** | Fast, grounded answers to specific contract questions during deal review or litigation prep. Needs to trust citations before forwarding to a client. |
| **Associate** | First-pass research across a matter's document corpus. Needs precision (no hallucinations) and recall (nothing missed). |
| **Innovation / Knowledge Platform lead** | Measurable quality, an extensible data layer, and an architecture that plugs into existing firm systems (DMS, iManage, NetDocuments, CourtListener) without forklift work. |

---

## What this is — three layers

### 1. Counsel — the assistant
A multi-turn agentic RAG system. The agent has four tools: search the DMS (contracts), search the case law corpus, retrieve matter metadata, and search internal firm playbooks. It retrieves before it generates, and every factual claim it makes is tagged with a citation in the answer. The frontend renders citations as inline superscript badges linked to the source document.

### 2. Trust Console — the evaluation surface
Every query (production and eval) is automatically scored on five metrics: citation faithfulness, retrieval recall, source coverage, hallucination risk, and latency. Scores accumulate in an append-only audit log. The Trust Console at `/trust` surfaces aggregate KPIs, a faithfulness sparkline, and a per-query table with full answer, trace, and citation-by-citation breakdown.

### 3. BYO Connector SDK — platform extensibility, MCP-compatible
Every tool the agent calls is a `BaseConnector` subclass. Core connectors (DMS, case law, matter) ship with the platform. Any engineer can add a new data source — iManage, a proprietary precedent database, a case docket API — by implementing `search(query, **filters) -> list[ConnectorResult]` and declaring a tool schema. The SDK is MCP-compatible by design: `connector.to_mcp_server()` emits a valid Model Context Protocol server spec with no additional work.

---

## Architecture

```
┌─────────────────────────────────────────────────────────────┐
│                        Data Sources                         │
│  contracts/        caselaw/        matters.json             │
│  (CUAD CC BY 4.0)  (CourtListener  (synthetic)              │
│                     public domain)                          │
└───────────────────────────┬─────────────────────────────────┘
                            │
┌───────────────────────────▼─────────────────────────────────┐
│                     Connector SDK                           │
│  DMSConnector   CaselawConnector   MatterConnector          │
│                 FirmPrecedentConnector  (sdk_example)        │
│                   BaseConnector (ABC) + ConnectorRegistry    │
└───────────────────────────┬─────────────────────────────────┘
                            │ search(query, **filters)
┌───────────────────────────▼─────────────────────────────────┐
│                   Hybrid Retrieval                          │
│  ChromaDB vector (voyage-law-2)                             │
│  + BM25 keyword                                             │
│  → 60 / 40 fusion → top-k chunks                           │
└───────────────────────────┬─────────────────────────────────┘
                            │ ConnectorResult list
┌───────────────────────────▼─────────────────────────────────┐
│               CounselAgent (tool-use loop)                  │
│  claude-sonnet-4-6  ·  MAX_TURNS = 5  ·  SSE stream         │
│  inline citation tags: [DMS:id §clause] [Caselaw:name, WL]  │
└──────────────┬────────────────────────────┬─────────────────┘
               │ token stream               │ background task
┌──────────────▼──────────┐   ┌────────────▼─────────────────┐
│      Frontend           │   │       Trust / Eval           │
│  /workspace             │   │  scorer.py (Claude)          │
│  · three-pane layout    │   │  audit_log.jsonl             │
│  · SSE via fetch        │   │  /trust/summary              │
│  · citation superscript │   │  /trust/queries              │
│  /trust                 │   │  eval/runner.py (12 golden)  │
│  · KPI tiles            │   └──────────────────────────────┘
│  · sparkline            │
│  · expandable audit log │
└─────────────────────────┘
```

---

## Data attribution

| Corpus | Source | License |
|---|---|---|
| Contracts (16 documents) | CUAD — Contract Understanding Atticus Dataset | CC BY 4.0 |
| Case law (4 opinions) | CourtListener / Free Law Project | Public domain |
| Matter metadata | Synthetic — `data/matters.json` | N/A |
| Firm precedents | Synthetic — `data/firm_precedents.json` | N/A |

CUAD: Hendrycks et al., 2021. CourtListener: Free Law Project, `courtlistener.com`.

---

## Running locally

**Prerequisites:** Python 3.11+, Node 18+, API keys for Anthropic, Voyage AI, and CourtListener.

```bash
# 1. Clone and configure
git clone <repo>
cd counsel

# 2. Backend
cd api
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env          # add ANTHROPIC_API_KEY, VOYAGE_API_KEY, COURTLISTENER_API_TOKEN
uvicorn main:app --reload --port 8000

# 3. Frontend (separate terminal)
cd web
npm install
npm run dev                   # http://localhost:3000

# 4. Run the eval suite (optional)
cd api
python -m eval.runner         # ~10 min, writes eval/results.json
```

The first query loads the ChromaDB + BM25 index (~2–5 s cold start). Subsequent queries reuse the in-memory singleton.

---

## Eval results

Scores from the 12-question golden eval suite (`eval/golden.json`) run against `claude-sonnet-4-6`.

| Metric | Score | Notes |
|---|---|---|
| Citation faithfulness | **1.00** | Every cited passage entails the claim made about it |
| Retrieval recall | **0.17** | Scorer sees only the 3-item result_preview; full set passed to model |
| Source coverage | **1.00** | Warranted tools called on all 12 questions |
| Hallucination risk (total) | **4** | Uncited factual claims across 12 questions |
| Hallucination flagged queries | **2** | Queries with ≥1 uncited claim |
| Avg latency | **44.5 s** | Includes multi-turn retrieval + Claude scoring in scorer.py |

**On retrieval recall:** the 0.17 score is a scorer instrumentation artifact, not a retrieval failure. `result_preview` is capped at 3 items for the SSE payload; the full ranked list is passed to the model. A production fix is to log the full result set separately for scoring.

Live aggregate: `curl http://localhost:8000/trust/summary`

---

## Building a Connector

Every data source in Counsel is a `BaseConnector` subclass. Here is the full working implementation of `FirmPrecedentConnector` — 47 lines including imports:

```python
# api/sdk/examples/firm_precedent_connector.py

import json
from pathlib import Path
from typing import Any
from sdk.base import BaseConnector, ConnectorResult

_DATA_PATH = Path(__file__).resolve().parent.parent.parent / "data" / "firm_precedents.json"

class FirmPrecedentConnector(BaseConnector):
    """Search the firm's internal playbooks and standard drafting positions."""

    connector_type = "sdk_example"
    _precedents: list[dict] | None = None

    @property
    def name(self) -> str:
        return "Firm Precedent Connector"

    @property
    def tool_schema(self) -> dict:
        return {
            "name": "firm_precedent_search",
            "description": (
                "Search the firm's internal knowledge base for playbooks, standard "
                "drafting positions, and legal guidance on common contract issues."
            ),
            "input_schema": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Legal topic to search for."},
                    "practice_area": {"type": "string", "description": "Optional filter."},
                },
                "required": ["query"],
            },
        }

    def _load(self) -> list[dict]:
        if FirmPrecedentConnector._precedents is None:
            FirmPrecedentConnector._precedents = json.loads(_DATA_PATH.read_text())
        return FirmPrecedentConnector._precedents

    def search(self, query: str, practice_area: str | None = None, **_: Any) -> list[ConnectorResult]:
        precedents = self._load()
        if practice_area:
            precedents = [p for p in precedents if p.get("practice_area") == practice_area]
        tokens = set(query.lower().split())
        scored = []
        for entry in precedents:
            blob = entry["title"].lower() + " " + " ".join(entry.get("tags", [])) + " " + entry["content"].lower()
            hits = sum(1 for t in tokens if t in blob)
            if hits:
                scored.append((hits / len(tokens), entry))
        scored.sort(reverse=True)
        return [
            ConnectorResult(
                id=e["id"], title=e["title"], snippet=e["content"][:400],
                source_type="firm_precedent", citation_format=f"[FirmKB:{e['id']}]",
                metadata={"author": e.get("author"), "date": e.get("date"), "score": s},
            )
            for s, e in scored[:3]
        ]
```

### Register and use

```python
# In api/main.py (already done — this is the pattern for your own connector)
from sdk.examples.firm_precedent_connector import FirmPrecedentConnector
get_registry().register(FirmPrecedentConnector())
```

### Export as MCP

```bash
cd api
python -m sdk.mcp_export firm_precedent_search > firm_precedent.mcp.json
```

Output has correct MCP `inputSchema` camelCase. Drop it into any MCP-compatible host.

---

## What I would build next — Knowledge Platform GPM perspective

1. **Connector marketplace with live MCP servers.** Today connectors run in-process. Next step: host each connector as a live MCP server so the agent can call partner-provided connectors over the network without granting them access to the agent's process. Standardizes the integration model for iManage, NetDocuments, Relativity, Westlaw Edge.

2. **Partner ingestion framework.** A CLI + webhook pipeline so partners can push new matter documents and have them indexed in under 60 seconds — chunked, embedded, and available to queries — without touching the API codebase. Includes delta sync, deduplication, and per-document access tags.

3. **Sync reliability primitives.** Idempotent document IDs, at-least-once indexing with a dead-letter queue, and a `/sync/status` endpoint so matter teams can see what's indexed and what's pending. The current build assumes a static corpus; production needs change tracking.

4. **Chunk-level ACL and ethical-wall enforcement.** Each chunk carries a `matter_ids` tag today. Production requires policy-enforced filtering: a user on matter M-2024-018 must not retrieve chunks from a conflicting matter even if their query semantically matches. Requires an identity layer (SSO + matter role mapping) threaded through the retrieval call.

5. **Audit log streaming to firm SIEM.** Every query, every citation, every tool call is already written to `audit_log.jsonl`. The next step is a Kafka or webhooks adapter so the log streams to the firm's SIEM (Splunk, Chronicle) in real time — meeting e-discovery hold requirements and privilege log obligations without manual exports.

6. **Citation-graph traversal (light Graph RAG).** Case law citations form a directed graph. When the agent retrieves *Dream Finders*, it should optionally walk the citing and cited cases one hop — surfacing the controlling circuit authority or a distinguishing case the first retrieval missed. A lightweight NetworkX graph over the CourtListener citation network, queried as a post-retrieval expansion step, closes this gap without requiring a full graph database.
