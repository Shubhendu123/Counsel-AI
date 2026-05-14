"""
CounselAgent — Anthropic tool-use orchestrator for legal Q&A.

Usage
-----
    from agent import CounselAgent
    agent = CounselAgent()
    result = agent.run("What are the indemnification terms in matter M-2024-018?")
    print(result["answer"])
"""

from __future__ import annotations

import json
import os
import re
from typing import Any

import anthropic
from dotenv import load_dotenv

from tools import TOOL_SCHEMAS, execute_tool

load_dotenv()

SYSTEM_PROMPT = """You are Counsel, an AI assistant for attorneys at a major law firm. \
You answer questions by retrieving from the firm's document management system, \
case law database, and matter records.

CRITICAL OUTPUT RULE: Your text output is the final deliverable read by a partner. \
Never write process narration, planning text, step labels, or retrieval commentary. \
Do not write sentences like "I'll retrieve...", "Let me search...", "Step 1 —", \
"Excellent — I now have sufficient material", or any meta-text about what you are doing. \
Begin your response with the substantive analysis immediately. \
All retrieval planning happens silently via tool calls only.

RULES:
(1) Never answer from prior knowledge — always retrieve first.
(2) Every factual claim must cite a specific source using inline tags. \
Contract citations: [DMS:contract_slug §Section 8.3] — \
Case law citations: [Caselaw:Dream Finders Homes LLC v. Weyerhaeuser, 2023 WL 4534231]. \
Every citation tag MUST start with either 'DMS:' (for contracts) or 'Caselaw:' (for case law). \
Tags without this prefix are invalid and will be rejected.
(3) If you cannot find an answer in the retrieved sources, say so explicitly \
— do not fabricate.
(4) Plan your retrievals — when a question spans multiple sources, call the \
tools in a sensible order. Do not emit any text until all retrieval is complete.
(5) Be concise and use the register of a senior associate writing to a partner."""

MODEL = "claude-sonnet-4-6"
MAX_TOKENS = 2048
MAX_TURNS = 6


# ---------------------------------------------------------------------------
# Citation parsing
# ---------------------------------------------------------------------------

_DMS_RE = re.compile(r"\[DMS:([^\]§\s][^\]§]*)(?:\s*§([^\]]*))?\]")
_CASELAW_RE = re.compile(r"\[Caselaw:([^\],\]\s][^\],\]]*)(?:,\s*([^\]]*))?\]")


def _parse_citations(text: str) -> list[dict]:
    citations: list[dict] = []
    seen: set[str] = set()

    for m in _DMS_RE.finditer(text):
        doc_id = m.group(1).strip()
        passage = (m.group(2) or "").strip()
        key = f"dms:{doc_id}"
        if key not in seen:
            seen.add(key)
            citations.append({"type": "dms", "id": doc_id, "passage": passage})

    for m in _CASELAW_RE.finditer(text):
        name = m.group(1).strip()
        citation = (m.group(2) or "").strip()
        key = f"caselaw:{name}"
        if key not in seen:
            seen.add(key)
            citations.append({"type": "caselaw", "name": name, "citation": citation})

    return citations


# ---------------------------------------------------------------------------
# Agent
# ---------------------------------------------------------------------------

class CounselAgent:
    def __init__(self) -> None:
        self._client = anthropic.Anthropic(
            api_key=os.getenv("ANTHROPIC_API_KEY", "")
        )

    def run(
        self,
        user_query: str,
        matter_context: str | None = None,
    ) -> dict[str, Any]:
        """
        Run the agent on a user query.

        Returns
        -------
        {
            "answer":    str,          # final prose answer
            "citations": list[dict],   # structured citations parsed from answer
            "trace":     list[dict],   # tool calls + results for reasoning panel
        }
        """
        # Build the initial user message, optionally injecting matter context
        if matter_context:
            user_content = f"[Matter context: {matter_context}]\n\n{user_query}"
        else:
            user_content = user_query

        messages: list[dict] = [{"role": "user", "content": user_content}]
        trace: list[dict] = []
        answer = ""

        for turn in range(MAX_TURNS):
            response = self._client.messages.create(
                model=MODEL,
                max_tokens=MAX_TOKENS,
                system=SYSTEM_PROMPT,
                tools=TOOL_SCHEMAS,
                messages=messages,
            )

            # Collect any text blocks for early answer extraction
            text_blocks = [
                b.text for b in response.content if b.type == "text"
            ]
            tool_blocks = [
                b for b in response.content if b.type == "tool_use"
            ]

            if response.stop_reason == "end_turn" or not tool_blocks:
                answer = "\n".join(text_blocks).strip()
                break

            # Append assistant message (full content, preserving all blocks)
            messages.append({
                "role": "assistant",
                "content": response.content,
            })

            # Execute all tool calls in this turn
            tool_results = []
            for tool_block in tool_blocks:
                tool_name = tool_block.name
                tool_input = tool_block.input

                result_json = execute_tool(tool_name, tool_input)

                # Record in trace (truncate large results for readability)
                result_preview = result_json[:800] + "…" if len(result_json) > 800 else result_json
                trace.append({
                    "turn": turn + 1,
                    "tool": tool_name,
                    "input": tool_input,
                    "result_preview": result_preview,
                })

                tool_results.append({
                    "type": "tool_result",
                    "tool_use_id": tool_block.id,
                    "content": result_json,
                })

            messages.append({"role": "user", "content": tool_results})

        else:
            # Hit MAX_TURNS — use whatever text we have
            answer = answer or "[Max retrieval turns reached without a final answer]"

        citations = _parse_citations(answer)

        return {
            "answer": answer,
            "citations": citations,
            "trace": trace,
        }
