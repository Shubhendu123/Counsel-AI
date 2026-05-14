#!/usr/bin/env python3
"""
Run all 12 golden queries, score each one, and write:
  eval/results.json        — aggregate + per-query breakdown
  eval/audit_log.jsonl     — appends each entry (source: "eval")

Usage:
    cd counsel/api
    python -m eval.runner
  or:
    python eval/runner.py
"""
from __future__ import annotations

import json
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

# Ensure the api/ directory is on the path so agent/tools imports work
API_DIR = Path(__file__).parent.parent
sys.path.insert(0, str(API_DIR))

from dotenv import load_dotenv
load_dotenv(API_DIR / ".env")

from agent import CounselAgent
from eval.scorer import score_all

EVAL_DIR = Path(__file__).parent
AUDIT_LOG = EVAL_DIR / "audit_log.jsonl"
RESULTS_FILE = EVAL_DIR / "results.json"


def _append_audit_log(entry: dict) -> None:
    EVAL_DIR.mkdir(exist_ok=True)
    with AUDIT_LOG.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def _avg(values: list[float | int]) -> float:
    return round(sum(values) / len(values), 3) if values else 0.0


def run_eval() -> None:
    golden_data: list[dict] = json.loads((EVAL_DIR / "golden.json").read_text())
    agent = CounselAgent()
    results: list[dict] = []

    print(f"Running {len(golden_data)} golden queries…\n")

    for i, q in enumerate(golden_data, 1):
        qid = q["id"]
        category = q.get("category", "")
        print(f"[{i:02d}/{len(golden_data)}] {qid} ({category})")
        print(f"  Q: {q['question'][:80]}…")

        start = time.time()
        try:
            result = agent.run(
                q["question"],
                matter_context=q.get("matter_id"),
            )
        except Exception as exc:
            print(f"  ERROR running agent: {exc}")
            result = {"answer": f"[agent error: {exc}]", "citations": [], "trace": []}

        latency_ms = int((time.time() - start) * 1000)

        try:
            scores = score_all(
                result["answer"],
                result["citations"],
                result["trace"],
                golden=q,
                latency_ms=latency_ms,
            )
        except Exception as exc:
            print(f"  ERROR scoring: {exc}")
            scores = {
                "citation_faithfulness": None,
                "retrieval_recall": None,
                "source_coverage": None,
                "hallucination_risk": 0,
                "latency_ms": latency_ms,
                "citation_details": [],
            }

        print(
            f"  faithfulness={scores.get('citation_faithfulness', '—')!s:6}  "
            f"recall={scores.get('retrieval_recall', '—')!s:5}  "
            f"coverage={scores.get('source_coverage', '—')!s:5}  "
            f"hallucination={scores.get('hallucination_risk', '—')}  "
            f"latency={latency_ms}ms"
        )

        entry: dict = {
            "id": f"eval-{qid}-{uuid.uuid4().hex[:8]}",
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "source": "eval",
            "golden_id": qid,
            "category": category,
            "query": q["question"],
            "matter_id": q.get("matter_id"),
            "answer": result["answer"],
            "citations": result["citations"],
            "trace": result["trace"],
            "scores": scores,
        }

        results.append(entry)
        _append_audit_log(entry)
        print()

    # Aggregate stats (exclude None values)
    faith_vals = [r["scores"]["citation_faithfulness"] for r in results
                  if r["scores"].get("citation_faithfulness") is not None]
    recall_vals = [r["scores"]["retrieval_recall"] for r in results
                   if r["scores"].get("retrieval_recall") is not None]
    cov_vals = [r["scores"]["source_coverage"] for r in results
                if r["scores"].get("source_coverage") is not None]
    latency_vals = [r["scores"]["latency_ms"] for r in results]

    aggregate = {
        "total_queries": len(results),
        "citation_faithfulness": _avg(faith_vals),
        "retrieval_recall": _avg(recall_vals),
        "source_coverage": _avg(cov_vals),
        "hallucination_risk_total": sum(
            r["scores"].get("hallucination_risk", 0) for r in results
        ),
        "avg_latency_ms": int(_avg(latency_vals)),
    }

    out = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "aggregate": aggregate,
        "queries": results,
    }

    RESULTS_FILE.write_text(json.dumps(out, indent=2, ensure_ascii=False))

    print("─" * 60)
    print(f"Results written to {RESULTS_FILE}")
    print(f"Audit log appended to {AUDIT_LOG}")
    print(f"\nAggregate scores:")
    for k, v in aggregate.items():
        print(f"  {k}: {v}")


if __name__ == "__main__":
    run_eval()
