# Counsel API — Reference

Base URL: `http://localhost:8000`

---

## GET /health

Liveness check.

**Response `200`**

```json
{ "status": "ok" }
```

---

## GET /matters

Returns all matters with summary fields. Used by the sidebar matter picker.

**Response `200`** — array of matter summaries

```json
[
  {
    "matter_id": "M-2024-018",
    "name": "Nexus Logistics Acquisition",
    "partner_name": "Priya Mehta",
    "status": "active",
    "contract_count": 3
  },
  {
    "matter_id": "M-2024-031",
    "name": "Stellartech SaaS Renewal",
    "partner_name": "James Okafor",
    "status": "active",
    "contract_count": 2
  }
]
```

**Fields**

| Field | Type | Description |
|---|---|---|
| `matter_id` | string | Canonical matter identifier |
| `name` | string | Client/matter display name |
| `partner_name` | string | Supervising partner |
| `status` | string | `"active"` \| `"closed"` \| `""` |
| `contract_count` | number | Number of contracts linked to this matter |

---

## GET /document/{doc_id}

Fetch full text and metadata for a contract or case law opinion.

**Path parameter**

| Param | Example | Description |
|---|---|---|
| `doc_id` | `nexus-msa-2024` | Slug of a `.txt` file in `data/contracts/` or `data/caselaw/` |

**Response `200`**

```json
{
  "doc_id": "nexus-msa-2024",
  "doc_type": "contract",
  "text": "MASTER SERVICES AGREEMENT\n\nThis Agreement is entered into as of January 15, 2024...",
  "metadata": {
    "title": "Nexus Logistics Master Services Agreement",
    "party_names": ["Nexus Logistics Inc.", "Stellartech Solutions LLC"],
    "executed_date": "2024-01-15",
    "governing_law": "Delaware"
  }
}
```

**Response `200` — caselaw**

```json
{
  "doc_id": "dream-finders-homes",
  "doc_type": "caselaw",
  "text": "UNITED STATES DISTRICT COURT...",
  "metadata": {
    "case_name": "Dream Finders Homes LLC v. Weyerhaeuser NR Company",
    "citation": "2023 WL 4534231",
    "court": "U.S. District Court, M.D. Florida"
  }
}
```

**Response `404`**

```json
{ "detail": "Document 'unknown-slug' not found" }
```

---

## POST /query

Submit a legal question. Returns a **Server-Sent Events (SSE)** stream.

**Request body**

```json
{
  "query": "What are the indemnification caps in matter M-2024-018?",
  "matter_id": "M-2024-018"
}
```

| Field | Type | Required | Description |
|---|---|---|---|
| `query` | string | yes | The natural-language legal question |
| `matter_id` | string \| null | no | Scopes DMS retrieval to contracts in this matter |

**Response**

`Content-Type: text/event-stream`

The stream delivers five event types. Each line follows the SSE format:

```
event: <type>
data: <json>

```

---

### Event: `token`

Streaming text token from the model. Concatenate all tokens to reconstruct the full answer.

```
event: token
data: {"token": "The indemnification cap"}

event: token
data: {"token": " in the Nexus MSA is limited to"}

event: token
data: {"token": " $2 million [DMS:nexus-msa-2024 §8.3]."}
```

---

### Event: `trace`

Emitted for each tool call and its result. Two sub-types:

**`tool_call`** — model has decided to invoke a tool

```
event: trace
data: {
  "type": "tool_call",
  "turn": 1,
  "tool": "search_dms",
  "input": {
    "query": "indemnification cap liability limit",
    "matter_id": "M-2024-018"
  }
}
```

**`tool_result`** — tool has returned; includes a truncated preview

```
event: trace
data: {
  "type": "tool_result",
  "turn": 1,
  "tool": "search_dms",
  "result_preview": [
    {
      "chunk_id": "nexus-msa-2024__chunk4",
      "title": "Nexus Logistics Master Services Agreement",
      "snippet": "8.3 Liability Cap. Each party's aggregate liability... shall not exceed two million dollars ($2,000,000)...",
      "score": 0.8741,
      "matter_ids": ["M-2024-018"]
    }
  ]
}
```

> `result_preview` contains at most 3 items for list results, or 6 top-level keys for dict results, to keep the payload small. Full results are passed to the model internally.

---

### Event: `citations`

Sent once, after the final token, containing structured citations parsed from the answer.

```
event: citations
data: [
  {
    "type": "dms",
    "id": "nexus-msa-2024",
    "passage": "8.3"
  },
  {
    "type": "caselaw",
    "name": "Limitation of Liability in SaaS Contracts",
    "citation": "2022 WL 1234567"
  }
]
```

**DMS citation fields**

| Field | Description |
|---|---|
| `type` | `"dms"` |
| `id` | Contract slug — pass to `GET /document/{id}` |
| `passage` | Section or clause reference extracted from the inline tag, e.g. `"§8.3"` |

**Caselaw citation fields**

| Field | Description |
|---|---|
| `type` | `"caselaw"` |
| `name` | Case name extracted from inline tag |
| `citation` | Reporter citation string, e.g. `"2022 WL 1234567"` |

---

### Event: `done`

Stream complete. No further events will be sent.

```
event: done
data: {}
```

---

### Event: `error`

Sent in place of `done` if an exception is thrown during generation.

```
event: error
data: {"message": "ANTHROPIC_API_KEY not set"}
```

---

## SSE Stream — full example

```
event: trace
data: {"type": "tool_call", "turn": 1, "tool": "get_matter", "input": {"matter_id": "M-2024-018"}}

event: trace
data: {"type": "tool_result", "turn": 1, "tool": "get_matter", "result_preview": {"matter_id": "M-2024-018", "name": "Nexus Logistics Acquisition", "partner_name": "Priya Mehta", "status": "active", "opened_date": "2024-01-10", "contract_count": 3}}

event: trace
data: {"type": "tool_call", "turn": 1, "tool": "search_dms", "input": {"query": "indemnification cap liability limit", "matter_id": "M-2024-018"}}

event: trace
data: {"type": "tool_result", "turn": 1, "tool": "search_dms", "result_preview": [{"chunk_id": "nexus-msa-2024__chunk4", "title": "Nexus Logistics MSA", "snippet": "8.3 Liability Cap...", "score": 0.874, "matter_ids": ["M-2024-018"]}]}

event: token
data: {"token": "Based on the retrieved contracts for matter M-2024-018,"}

event: token
data: {"token": " the indemnification cap is **$2,000,000** per the MSA"}

event: token
data: {"token": " [DMS:nexus-msa-2024 §8.3]."}

event: citations
data: [{"type": "dms", "id": "nexus-msa-2024", "passage": "8.3"}]

event: done
data: {}
```

---

## curl recipes

```bash
# Health check
curl http://localhost:8000/health

# List matters
curl http://localhost:8000/matters | python3 -m json.tool

# Stream a query (matter-scoped)
curl -N -X POST http://localhost:8000/query \
  -H "Content-Type: application/json" \
  -d '{"query":"What are the indemnification caps?","matter_id":"M-2024-018"}'

# Stream a query (global, no matter scope)
curl -N -X POST http://localhost:8000/query \
  -H "Content-Type: application/json" \
  -d '{"query":"What is the standard noncompete enforceability test?"}'

# Fetch a contract document
curl http://localhost:8000/document/nexus-msa-2024 | python3 -m json.tool

# Fetch a caselaw document
curl http://localhost:8000/document/dream-finders-homes | python3 -m json.tool
```

---

## GET /connectors

List all registered connectors with their type, description, and return shape. Useful for introspection and SDK development.

**Response `200`** — array

```json
[
  {
    "name": "search_dms",
    "connector_type": "first_party",
    "returns_singleton": false,
    "description": "Search the firm's document management system for contract clauses..."
  },
  {
    "name": "search_caselaw",
    "connector_type": "first_party",
    "returns_singleton": false,
    "description": "Search the case law database for relevant judicial opinions."
  },
  {
    "name": "get_matter",
    "connector_type": "first_party",
    "returns_singleton": true,
    "description": "Retrieve metadata for a specific client matter..."
  },
  {
    "name": "firm_precedent_search",
    "connector_type": "sdk_example",
    "returns_singleton": false,
    "description": "Search the firm's internal knowledge base for playbooks..."
  }
]
```

**Fields**

| Field | Description |
|---|---|
| `name` | Tool name — matches the name used in agent traces |
| `connector_type` | `"first_party"` (core), `"sdk_example"`, or `"third_party"` |
| `returns_singleton` | `true` when the connector returns a single dict, not a list |
| `description` | Connector's tool description |

---

## MCP Export

Export all registered connectors as a Model Context Protocol server manifest:

```bash
cd counsel/api

# Core connectors only
python -m sdk.mcp_export --out counsel-mcp.json

# Core + FirmPrecedentConnector example
python -m sdk.mcp_export --with-example --out counsel-mcp.json
```

The CLI converts Anthropic's `input_schema` (snake_case) to MCP's `inputSchema` (camelCase).

---

## Trust / Observability Endpoints

Every `POST /query` call is asynchronously scored and appended to `eval/audit_log.jsonl`.
Running `python -m eval.runner` from `api/` populates the log with the 12 golden eval queries.

---

### GET /trust/summary

Aggregate scores across the full audit log.

**Response `200`**

```json
{
  "total_queries": 13,
  "eval_queries": 12,
  "production_queries": 1,
  "aggregate_scores": {
    "citation_faithfulness": 0.847,
    "retrieval_recall": 0.712,
    "source_coverage": 0.917,
    "hallucination_risk_total": 4,
    "hallucination_flagged": 3,
    "avg_latency_ms": 8234
  },
  "recent_faithfulness": [0.9, 0.8, 1.0, 0.75]
}
```

| Field | Description |
|---|---|
| `recent_faithfulness` | Last ≤30 per-query faithfulness scores — used for the sparkline |
| `hallucination_flagged` | Count of queries where `hallucination_risk > 0` |

---

### GET /trust/queries

List of all logged queries, most recent first.

**Response `200`** — array

```json
[
  {
    "id": "3f8a1c2d-...",
    "timestamp": "2024-05-14T10:23:11+00:00",
    "source": "production",
    "query": "What are the termination rights in the Oper Ltd service agreement?",
    "matter_id": "M-2024-018",
    "citation_count": 2,
    "faithfulness": 0.9,
    "hallucination_risk": 0,
    "retrieval_recall": 1.0,
    "source_coverage": 1.0,
    "latency_ms": 6120
  }
]
```

| Field | Description |
|---|---|
| `source` | `"production"` (live workspace query) or `"eval"` (golden eval run) |
| `faithfulness` | Average citation faithfulness 0–1, or `null` if not yet scored |
| `hallucination_risk` | Count of uncited factual claims |

---

### GET /trust/queries/{query_id}

Full detail for a single logged query, including answer, trace, and per-citation faithfulness breakdown.

**Response `200`**

```json
{
  "id": "3f8a1c2d-...",
  "timestamp": "...",
  "source": "production",
  "query": "...",
  "matter_id": "M-2024-018",
  "answer": "Based on the retrieved contracts…",
  "citations": [{ "type": "dms", "id": "operaltd-...", "passage": "§9.4" }],
  "trace": [
    { "type": "tool_call", "turn": 1, "tool": "search_dms", "input": { "query": "terminat" } },
    { "type": "tool_result", "turn": 1, "tool": "search_dms", "result_preview": [...] }
  ],
  "scores": {
    "citation_faithfulness": 0.9,
    "retrieval_recall": 1.0,
    "source_coverage": 1.0,
    "hallucination_risk": 0,
    "latency_ms": 6120,
    "citation_details": [
      {
        "citation": { "type": "dms", "id": "operaltd-...", "passage": "§9.4" },
        "snippet": "9.4 Upon termination…",
        "claim": "The agreement grants 30 days notice for termination for convenience",
        "score": 1.0,
        "reason": "yes"
      }
    ]
  }
}
```

**Response `404`**

```json
{ "detail": "Query '3f8a1c2d-...' not found" }
```

---

## Eval Runner

```bash
cd counsel/api
python -m eval.runner
# Runs all 12 golden queries, scores each, writes:
#   eval/results.json    — aggregate + per-query breakdown
#   eval/audit_log.jsonl — appends entries with source: "eval"
```

Golden questions are defined in `eval/golden.json` (12 questions across single-contract
retrieval, cross-contract comparison, caselaw lookup, multi-source synthesis, and edge cases).

---

## Running the API

```bash
cd counsel/api
pip install -r requirements.txt
# ensure .env contains ANTHROPIC_API_KEY, VOYAGE_API_KEY, COURTLISTENER_API_TOKEN
uvicorn main:app --reload --port 8000
```

The first `/query` request will load the ChromaDB + BM25 index into memory (~2–5 s on a cold start). Subsequent requests reuse the in-memory singleton.
