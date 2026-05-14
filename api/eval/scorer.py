"""
Counsel eval scorer.

Computes five metrics given a query's answer, citations, and trace:
  citation_faithfulness  — Claude entailment check per cited chunk
  retrieval_recall       — fraction of expected_doc_ids found in trace
  source_coverage        — fraction of warranted tools actually called
  hallucination_risk     — count of factual claims with no adjacent citation
  latency_ms             — wall-clock time for the agent call
"""
from __future__ import annotations

import json
import os
import re
from typing import Any

import anthropic
from dotenv import load_dotenv

load_dotenv()

MODEL = "claude-sonnet-4-6"


# ─── Trace normalization ─────────────────────────────────────────────────────
# agent.py stores result_preview as a raw JSON string (max 800 chars).
# main.py stores it as a parsed list, dict, or string.
# Both are supported below.

def _parse_preview(preview: Any) -> list[dict]:
    """Coerce result_preview to a list of dicts."""
    if isinstance(preview, list):
        return [item for item in preview if isinstance(item, dict)]
    if isinstance(preview, dict):
        return [preview]
    if isinstance(preview, str):
        stripped = preview.rstrip("…").strip()
        try:
            parsed = json.loads(stripped)
            if isinstance(parsed, list):
                return [item for item in parsed if isinstance(item, dict)]
            if isinstance(parsed, dict):
                return [parsed]
        except json.JSONDecodeError:
            pass
    return []


def _build_snippet_index(trace: list[dict]) -> dict[str, str]:
    """Return doc_id → snippet for every chunk seen in trace tool_results."""
    snippets: dict[str, str] = {}
    for event in trace:
        # Handle both trace formats
        if event.get("type") == "tool_result":
            preview = event.get("result_preview", [])
        elif "tool" in event and "result_preview" in event and "type" not in event:
            # agent.py flat format
            preview = event.get("result_preview", [])
        else:
            continue

        for item in _parse_preview(preview):
            chunk_id = item.get("chunk_id", "")
            doc_id = chunk_id.split("__chunk")[0] if "__chunk" in chunk_id else chunk_id
            if doc_id and "snippet" in item:
                snippets.setdefault(doc_id, item["snippet"])
            # Also index caselaw by case_name
            case_name = item.get("case_name", "")
            if case_name and "snippet" in item:
                snippets.setdefault(case_name, item["snippet"])
    return snippets


def _extract_claim_near_citation(answer: str, citation: dict) -> str:
    """Return the sentence in answer surrounding the given citation tag."""
    if citation.get("type") == "dms":
        tag = f"[DMS:{citation.get('id', '')}"
    else:
        tag = f"[Caselaw:{citation.get('name', '')}"

    idx = answer.find(tag)
    if idx == -1:
        return ""

    start = answer.rfind(". ", 0, idx)
    start = start + 2 if start != -1 else 0
    end = answer.find(". ", idx)
    end = end + 1 if end != -1 else len(answer)

    return answer[start:end].strip()[:500]


# ─── Individual scorers ───────────────────────────────────────────────────────

def score_citation_faithfulness(
    answer: str,
    citations: list[dict],
    trace: list[dict],
    client: anthropic.Anthropic,
) -> tuple[float, list[dict]]:
    """
    For each citation, check whether the retrieved snippet actually supports
    the adjacent claim. Returns (avg_score 0-1, per_citation_details).
    """
    if not citations:
        return 1.0, []

    snippets = _build_snippet_index(trace)
    scores: list[float] = []
    details: list[dict] = []

    for cit in citations:
        cit_type = cit.get("type", "")
        doc_id = cit.get("id", "") if cit_type == "dms" else cit.get("name", "")
        snippet = snippets.get(doc_id, "")
        claim = _extract_claim_near_citation(answer, cit)

        if not snippet or not claim:
            details.append({
                "citation": cit,
                "snippet": snippet[:300],
                "claim": claim[:300],
                "score": None,
                "reason": "source chunk not retrieved in this query",
            })
            continue

        try:
            resp = client.messages.create(
                model=MODEL,
                max_tokens=32,
                messages=[{
                    "role": "user",
                    "content": (
                        "Does the source text directly support the claim? "
                        "Reply with one word only: yes or no.\n\n"
                        f"Source: {snippet[:700]}\n\n"
                        f"Claim: {claim[:400]}"
                    ),
                }],
            )
            verdict = resp.content[0].text.strip().lower()
            score = 1.0 if "yes" in verdict else 0.0
            reason = verdict
        except Exception as exc:
            score = 0.5
            reason = f"error: {exc}"

        scores.append(score)
        details.append({
            "citation": cit,
            "snippet": snippet[:400],
            "claim": claim[:300],
            "score": score,
            "reason": reason,
        })

    avg = round(sum(scores) / len(scores), 3) if scores else 1.0
    return avg, details


def score_hallucination_risk(answer: str, client: anthropic.Anthropic) -> int:
    """
    Count specific factual assertions in the answer that have no adjacent
    [DMS:...] or [Caselaw:...] citation tag.
    """
    if not answer.strip():
        return 0

    try:
        resp = client.messages.create(
            model=MODEL,
            max_tokens=64,
            messages=[{
                "role": "user",
                "content": (
                    "In the legal analysis below, count the specific factual assertions "
                    "(dollar amounts, named clauses, case holdings, numeric terms, dates) "
                    "that are NOT immediately followed by a [DMS:...] or [Caselaw:...] tag.\n\n"
                    'Respond with only this JSON, no other text: {"uncited_count": <integer>}\n\n'
                    f"Text:\n{answer[:3000]}"
                ),
            }],
        )
        m = re.search(r'"uncited_count"\s*:\s*(\d+)', resp.content[0].text)
        if m:
            return int(m.group(1))
    except Exception:
        pass
    return 0


def score_retrieval_recall(trace: list[dict], expected_doc_ids: list[str]) -> float:
    """Fraction of expected_doc_ids that appear in any trace tool_result."""
    if not expected_doc_ids:
        return 1.0

    retrieved: set[str] = set()
    for event in trace:
        # main.py format
        if event.get("type") == "tool_result":
            preview = event.get("result_preview", [])
        # agent.py flat format (has result_preview but no type)
        elif "result_preview" in event and "type" not in event:
            preview = event.get("result_preview", [])
        else:
            continue

        for item in _parse_preview(preview):
            chunk_id = item.get("chunk_id", "")
            doc_id = chunk_id.split("__chunk")[0] if "__chunk" in chunk_id else chunk_id
            if doc_id:
                retrieved.add(doc_id)

    hits = sum(1 for d in expected_doc_ids if d in retrieved)
    return round(hits / len(expected_doc_ids), 3)


def score_source_coverage(trace: list[dict], warranted_tools: list[str]) -> float:
    """Fraction of warranted tools that were actually invoked."""
    if not warranted_tools:
        return 1.0

    called: set[str] = set()
    for event in trace:
        if event.get("type") == "tool_call":        # main.py format
            called.add(event.get("tool", ""))
        elif "tool" in event and "input" in event and "type" not in event:
            called.add(event.get("tool", ""))       # agent.py flat format

    hits = sum(1 for t in warranted_tools if t in called)
    return round(hits / len(warranted_tools), 3)


# ─── Combined entry point ─────────────────────────────────────────────────────

def score_all(
    answer: str,
    citations: list[dict],
    trace: list[dict],
    golden: dict | None = None,
    latency_ms: int = 0,
) -> dict[str, Any]:
    """Run all scorers. golden is the matching entry from golden.json (optional)."""
    client = anthropic.Anthropic(api_key=os.getenv("ANTHROPIC_API_KEY", ""))

    faithfulness, citation_details = score_citation_faithfulness(
        answer, citations, trace, client
    )
    hallucination = score_hallucination_risk(answer, client)

    recall = 1.0
    coverage = 1.0
    if golden:
        recall = score_retrieval_recall(trace, golden.get("expected_doc_ids", []))
        coverage = score_source_coverage(trace, golden.get("warranted_tools", []))

    return {
        "citation_faithfulness": faithfulness,
        "retrieval_recall": recall,
        "source_coverage": coverage,
        "hallucination_risk": hallucination,
        "latency_ms": latency_ms,
        "citation_details": citation_details,
    }
