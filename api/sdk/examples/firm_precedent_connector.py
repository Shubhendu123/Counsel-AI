"""
FirmPrecedentConnector — reference SDK implementation.

Searches the firm's internal knowledge base (firm_precedents.json) for
playbook entries, standard positions, and drafting guidance.

This is the canonical example of how to build a third-party connector:
- ~40 lines of business logic
- clean BaseConnector subclass
- MCP-compatible via inherited to_mcp_server()

Run the MCP export:
    python -m sdk.mcp_export firm_precedent_search
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from sdk.base import BaseConnector, ConnectorResult

_DATA_PATH = Path(__file__).resolve().parent.parent.parent / "data" / "firm_precedents.json"


class FirmPrecedentConnector(BaseConnector):
    """Search the firm's internal playbooks and standard drafting positions."""

    connector_type = "sdk_example"

    # Class-level cache so the JSON file is read only once per process.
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
                "drafting positions, and legal guidance on common contract issues. "
                "Use this when the user asks about the firm's standard position, "
                "recommended approach, or internal guidance on a legal topic."
            ),
            "input_schema": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "The legal topic or contract issue to search for.",
                    },
                    "practice_area": {
                        "type": "string",
                        "description": (
                            "Optional filter: 'commercial_contracts', "
                            "'dispute_resolution', or 'privacy_technology'."
                        ),
                    },
                },
                "required": ["query"],
            },
        }

    def _load(self) -> list[dict]:
        if FirmPrecedentConnector._precedents is None:
            FirmPrecedentConnector._precedents = json.loads(_DATA_PATH.read_text())
        return FirmPrecedentConnector._precedents

    def search(
        self,
        query: str,
        practice_area: str | None = None,
        **_: Any,
    ) -> list[ConnectorResult]:
        precedents = self._load()

        if practice_area:
            precedents = [p for p in precedents if p.get("practice_area") == practice_area]

        query_lower = query.lower()
        query_tokens = set(query_lower.split())

        scored: list[tuple[float, dict]] = []
        for entry in precedents:
            searchable = (
                entry["title"].lower()
                + " "
                + " ".join(entry.get("tags", []))
                + " "
                + entry["content"].lower()
            )
            match_count = sum(1 for tok in query_tokens if tok in searchable)
            if match_count == 0:
                continue
            score = round(match_count / max(len(query_tokens), 1), 4)
            scored.append((score, entry))

        scored.sort(key=lambda x: x[0], reverse=True)

        return [
            ConnectorResult(
                id=entry["id"],
                title=entry["title"],
                snippet=entry["content"][:400],
                source_type="firm_precedent",
                citation_format=f"[FirmKB:{entry['id']}]",
                metadata={
                    "practice_area": entry.get("practice_area", ""),
                    "tags": entry.get("tags", []),
                    "author": entry.get("author", ""),
                    "date": entry.get("date", ""),
                    "score": score,
                },
            )
            for score, entry in scored[:3]
        ]
