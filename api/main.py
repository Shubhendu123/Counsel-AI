from __future__ import annotations

import asyncio
import json
import os
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import anthropic
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from starlette.background import BackgroundTask

load_dotenv()

# Make sure the api/ directory is on the path so imports work when uvicorn
# is launched from a different working directory.
sys.path.insert(0, str(Path(__file__).parent))

from agent import MAX_TOKENS, MAX_TURNS, MODEL, SYSTEM_PROMPT, _parse_citations
from tools import TOOL_SCHEMAS, execute_tool, get_registry

DATA_DIR = Path(__file__).parent / "data"
CONTRACTS_DIR = DATA_DIR / "contracts"
CASELAW_DIR = DATA_DIR / "caselaw"
EVAL_DIR = Path(__file__).parent / "eval"
AUDIT_LOG_PATH = EVAL_DIR / "audit_log.jsonl"

# Optional scorer — gracefully absent if dependencies fail
try:
    from eval.scorer import score_all as _score_all
    _SCORING_AVAILABLE = True
except Exception as _import_err:
    _SCORING_AVAILABLE = False
    def _score_all(*_a, **_kw):  # type: ignore[misc]
        return {}

app = FastAPI(title="Counsel API", version="1.0.0")

# Register the FirmPrecedentConnector example at startup so it appears in
# /connectors and is available to the agent. Because TOOL_SCHEMAS is a mutable
# list reference from the same registry, the agent loop picks it up automatically.
try:
    from sdk.examples.firm_precedent_connector import FirmPrecedentConnector
    get_registry().register(FirmPrecedentConnector())
except Exception as _sdk_err:
    print(f"[sdk] FirmPrecedentConnector not loaded: {_sdk_err}", file=sys.stderr)

app.add_middleware(
    CORSMiddleware,
    allow_origin_regex=r"http://localhost:\d+",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

_client = anthropic.AsyncAnthropic(api_key=os.getenv("ANTHROPIC_API_KEY", ""))


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _sse(event: str, data) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def _blocks_to_params(blocks) -> list[dict]:
    result = []
    for b in blocks:
        d = b.model_dump()
        result.append({k: v for k, v in d.items() if v is not None})
    return result


def _load_audit_log() -> list[dict]:
    if not AUDIT_LOG_PATH.exists():
        return []
    entries: list[dict] = []
    with AUDIT_LOG_PATH.open(encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                try:
                    entries.append(json.loads(line))
                except json.JSONDecodeError:
                    pass
    return entries


def _append_audit_log_sync(entry: dict) -> None:
    EVAL_DIR.mkdir(exist_ok=True)
    with AUDIT_LOG_PATH.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


async def _score_and_log(
    req: "QueryRequest",
    answer: str,
    citations: list,
    trace: list,
    latency_ms: int,
) -> None:
    """Background task: score the completed query and append to audit log."""
    try:
        scores = await asyncio.to_thread(
            _score_all, answer, citations, trace, None, latency_ms
        )
    except Exception as exc:
        print(f"[trust] scoring error: {exc}", file=sys.stderr)
        scores = {
            "citation_faithfulness": None,
            "retrieval_recall": None,
            "source_coverage": None,
            "hallucination_risk": 0,
            "latency_ms": latency_ms,
            "citation_details": [],
        }

    entry = {
        "id": str(uuid.uuid4()),
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "source": "production",
        "query": req.query,
        "matter_id": req.matter_id,
        "answer": answer,
        "citations": citations,
        "trace": trace,
        "scores": scores,
    }

    try:
        await asyncio.to_thread(_append_audit_log_sync, entry)
    except Exception as exc:
        print(f"[trust] log write error: {exc}", file=sys.stderr)


# ---------------------------------------------------------------------------
# GET /health
# ---------------------------------------------------------------------------

@app.get("/health")
def health():
    return {"status": "ok"}


# ---------------------------------------------------------------------------
# GET /matters
# ---------------------------------------------------------------------------

@app.get("/matters")
def get_matters():
    matters_path = DATA_DIR / "matters.json"
    if not matters_path.exists():
        return {"matters": []}
    matters = json.loads(matters_path.read_text())
    return {
        "matters": [
            {
                "matter_id": m["matter_id"],
                "name": m["name"],
                "partner_name": m.get("partner_name", ""),
                "status": m.get("status", ""),
                "contract_count": len(m.get("contract_ids", [])),
            }
            for m in matters
        ]
    }


# ---------------------------------------------------------------------------
# POST /query  (SSE stream)
# ---------------------------------------------------------------------------

class QueryRequest(BaseModel):
    query: str
    matter_id: Optional[str] = None


@app.post("/query")
async def post_query(req: QueryRequest):
    # Shared accumulator — populated during streaming, read by background task
    accumulated: dict = {"all_text": [], "trace": [], "latency_ms": 0, "citations": []}

    async def generate():
        start_time = time.time()
        user_content = req.query
        if req.matter_id:
            user_content = f"[Working in matter: {req.matter_id}]\n\n{req.query}"

        messages: list[dict] = [{"role": "user", "content": user_content}]

        try:
            for turn in range(MAX_TURNS):
                async with _client.messages.stream(
                    model=MODEL,
                    max_tokens=MAX_TOKENS,
                    system=SYSTEM_PROMPT,
                    tools=TOOL_SCHEMAS,
                    messages=messages,
                ) as stream:
                    async for text in stream.text_stream:
                        accumulated["all_text"].append(text)
                        yield _sse("token", {"token": text})

                    final = await stream.get_final_message()

                tool_blocks = [b for b in final.content if b.type == "tool_use"]

                if not tool_blocks or final.stop_reason == "end_turn":
                    break

                messages.append({
                    "role": "assistant",
                    "content": _blocks_to_params(final.content),
                })

                tool_results = []
                for tb in tool_blocks:
                    tc_event = {
                        "type": "tool_call",
                        "turn": turn + 1,
                        "tool": tb.name,
                        "input": tb.input,
                    }
                    accumulated["trace"].append(tc_event)
                    yield _sse("trace", tc_event)

                    result_json = await asyncio.to_thread(
                        execute_tool, tb.name, tb.input
                    )

                    try:
                        preview = json.loads(result_json)
                        if isinstance(preview, list):
                            preview = preview[:3]
                        elif isinstance(preview, dict) and "error" not in preview:
                            preview = {k: v for k, v in list(preview.items())[:6]}
                    except Exception:
                        preview = result_json[:300]

                    tr_event = {
                        "type": "tool_result",
                        "turn": turn + 1,
                        "tool": tb.name,
                        "result_preview": preview,
                    }
                    accumulated["trace"].append(tr_event)
                    yield _sse("trace", tr_event)

                    tool_results.append({
                        "type": "tool_result",
                        "tool_use_id": tb.id,
                        "content": result_json,
                    })

                messages.append({"role": "user", "content": tool_results})

        except Exception as exc:
            yield _sse("error", {"message": str(exc)})
            accumulated["latency_ms"] = int((time.time() - start_time) * 1000)
            return

        answer = "".join(accumulated["all_text"])
        citations = _parse_citations(answer)
        accumulated["citations"] = citations
        accumulated["latency_ms"] = int((time.time() - start_time) * 1000)

        yield _sse("citations", citations)
        yield _sse("done", {})

    async def _log():
        await _score_and_log(
            req,
            "".join(accumulated["all_text"]),
            accumulated["citations"],
            accumulated["trace"],
            accumulated["latency_ms"],
        )

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        background=BackgroundTask(_log) if _SCORING_AVAILABLE else None,
    )


# ---------------------------------------------------------------------------
# GET /document/{doc_id}
# ---------------------------------------------------------------------------

@app.get("/document/{doc_id}")
def get_document(doc_id: str):
    for dir_path, doc_type in [
        (CONTRACTS_DIR, "contract"),
        (CASELAW_DIR, "caselaw"),
    ]:
        txt_path = dir_path / f"{doc_id}.txt"
        if txt_path.exists():
            json_path = dir_path / f"{doc_id}.json"
            meta = (
                json.loads(json_path.read_text()) if json_path.exists() else {}
            )
            return {
                "doc_id": doc_id,
                "doc_type": doc_type,
                "text": txt_path.read_text(encoding="utf-8"),
                "metadata": meta,
            }
    raise HTTPException(
        status_code=404, detail=f"Document '{doc_id}' not found"
    )


# ---------------------------------------------------------------------------
# GET /connectors
# ---------------------------------------------------------------------------

@app.get("/connectors")
def get_connectors():
    """List all registered connectors with type and description."""
    return get_registry().list_connectors()


# ---------------------------------------------------------------------------
# GET /trust/summary
# ---------------------------------------------------------------------------

@app.get("/trust/summary")
def get_trust_summary():
    entries = _load_audit_log()
    if not entries:
        return {
            "total_queries": 0,
            "eval_queries": 0,
            "production_queries": 0,
            "aggregate_scores": {
                "citation_faithfulness": None,
                "retrieval_recall": None,
                "source_coverage": None,
                "hallucination_risk_total": 0,
                "hallucination_flagged": 0,
                "avg_latency_ms": 0,
            },
            "recent_faithfulness": [],
        }

    def _avg(values: list[float]) -> float | None:
        vals = [v for v in values if v is not None]
        return round(sum(vals) / len(vals), 3) if vals else None

    faith_vals = [e.get("scores", {}).get("citation_faithfulness") for e in entries]
    recall_vals = [e.get("scores", {}).get("retrieval_recall") for e in entries]
    cov_vals = [e.get("scores", {}).get("source_coverage") for e in entries]
    latency_vals = [e.get("scores", {}).get("latency_ms", 0) for e in entries
                    if e.get("scores", {}).get("latency_ms") is not None]

    recent_30 = entries[-30:]
    faithfulness_series = [
        e.get("scores", {}).get("citation_faithfulness")
        for e in recent_30
        if e.get("scores", {}).get("citation_faithfulness") is not None
    ]

    return {
        "total_queries": len(entries),
        "eval_queries": sum(1 for e in entries if e.get("source") == "eval"),
        "production_queries": sum(1 for e in entries if e.get("source") == "production"),
        "aggregate_scores": {
            "citation_faithfulness": _avg(faith_vals),
            "retrieval_recall": _avg(recall_vals),
            "source_coverage": _avg(cov_vals),
            "hallucination_risk_total": sum(
                e.get("scores", {}).get("hallucination_risk", 0) for e in entries
            ),
            "hallucination_flagged": sum(
                1 for e in entries
                if e.get("scores", {}).get("hallucination_risk", 0) > 0
            ),
            "avg_latency_ms": int(_avg(latency_vals) or 0),
        },
        "recent_faithfulness": faithfulness_series,
    }


# ---------------------------------------------------------------------------
# GET /trust/queries
# ---------------------------------------------------------------------------

@app.get("/trust/queries")
def get_trust_queries():
    entries = _load_audit_log()
    return [
        {
            "id": e.get("id", ""),
            "timestamp": e.get("timestamp", ""),
            "source": e.get("source", ""),
            "query": e.get("query", ""),
            "matter_id": e.get("matter_id"),
            "citation_count": len(e.get("citations", [])),
            "faithfulness": e.get("scores", {}).get("citation_faithfulness"),
            "hallucination_risk": e.get("scores", {}).get("hallucination_risk", 0),
            "retrieval_recall": e.get("scores", {}).get("retrieval_recall"),
            "source_coverage": e.get("scores", {}).get("source_coverage"),
            "latency_ms": e.get("scores", {}).get("latency_ms", 0),
        }
        for e in reversed(entries)   # most recent first
    ]


# ---------------------------------------------------------------------------
# GET /trust/queries/{query_id}
# ---------------------------------------------------------------------------

@app.get("/trust/queries/{query_id}")
def get_trust_query(query_id: str):
    entries = _load_audit_log()
    for entry in entries:
        if entry.get("id") == query_id:
            return entry
    raise HTTPException(status_code=404, detail=f"Query '{query_id}' not found")
