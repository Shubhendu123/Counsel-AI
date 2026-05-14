"""
Tool schemas + implementations for CounselAgent via the Connector SDK.

Core connectors
---------------
DMSConnector       → search_dms
CaselawConnector   → search_caselaw
MatterConnector    → get_matter

build_registry()   returns a ConnectorRegistry pre-loaded with all three.
get_registry()     returns the module-level singleton (used by main.py).

Backward-compat shims (agent.py uses these unchanged)
------------------------------------------------------
TOOL_SCHEMAS       mutable list — live reference into the registry
execute_tool()     delegates to registry.dispatch()
"""

from __future__ import annotations

import json
from typing import Any

from sdk.base import BaseConnector, ConnectorRegistry, ConnectorResult

# ---------------------------------------------------------------------------
# Index singleton — shared across retrieval connectors
# ---------------------------------------------------------------------------

_index_cache: dict = {}


def _get_index() -> dict:
    if not _index_cache:
        from retrieval import build_index, _get_voyage  # noqa: PLC0415
        _, collection, bm25, chunk_ids, all_chunks = build_index()
        voyage = _get_voyage()
        _index_cache.update({
            "collection": collection,
            "bm25": bm25,
            "chunk_ids": chunk_ids,
            "all_chunks": all_chunks,
            "voyage": voyage,
        })
    return _index_cache


# ---------------------------------------------------------------------------
# Core connectors
# ---------------------------------------------------------------------------

class DMSConnector(BaseConnector):
    """Search contract chunks in the firm's DMS."""

    connector_type = "first_party"

    @property
    def name(self) -> str:
        return "DMS Connector"

    @property
    def tool_schema(self) -> dict:
        return {
            "name": "search_dms",
            "description": (
                "Search the firm's document management system for contract clauses and "
                "provisions. Returns the most relevant contract chunks ranked by hybrid "
                "semantic + keyword score. Optionally scope the search to a specific matter."
            ),
            "input_schema": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "The legal concept or clause text to search for.",
                    },
                    "matter_id": {
                        "type": "string",
                        "description": (
                            "Optional matter ID (e.g. 'M-2024-018') to restrict results "
                            "to contracts belonging to that matter."
                        ),
                    },
                },
                "required": ["query"],
            },
        }

    def search(self, query: str, matter_id: str | None = None, **_: Any) -> list[ConnectorResult]:
        from retrieval import hybrid_search  # noqa: PLC0415

        idx = _get_index()
        results = hybrid_search(
            query,
            top_k=6,
            doc_type_filter="contract",
            matter_id_filter=matter_id,
            chroma_collection=idx["collection"],
            bm25=idx["bm25"],
            chunk_ids=idx["chunk_ids"],
            all_chunks=idx["all_chunks"],
            voyage_client=idx["voyage"],
        )

        out = []
        for r in results:
            m = r["metadata"]
            doc_id = m["doc_id"]
            chunk_id = f"{doc_id}__chunk{m['chunk_index']}"
            matter_ids = [x for x in m.get("matter_ids", "").split("|") if x]
            out.append(ConnectorResult(
                id=chunk_id,
                title=m.get("title", doc_id),
                snippet=r["text"][:400],
                source_type="contract",
                citation_format=f"[DMS:{doc_id}]",
                metadata={
                    "chunk_id": chunk_id,  # kept for scorer compatibility
                    "score": round(r["score"], 4),
                    "matter_ids": matter_ids,
                    "doc_id": doc_id,
                    "chunk_index": m["chunk_index"],
                },
            ))
        return out


class CaselawConnector(BaseConnector):
    """Search case law opinions."""

    connector_type = "first_party"

    @property
    def name(self) -> str:
        return "Case Law Connector"

    @property
    def tool_schema(self) -> dict:
        return {
            "name": "search_caselaw",
            "description": (
                "Search the case law database for relevant judicial opinions. Returns "
                "chunks from court opinions ranked by hybrid semantic + keyword score."
            ),
            "input_schema": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "The legal issue or doctrine to search for.",
                    },
                },
                "required": ["query"],
            },
        }

    def search(self, query: str, **_: Any) -> list[ConnectorResult]:
        from retrieval import hybrid_search, CASELAW_DIR  # noqa: PLC0415

        idx = _get_index()
        results = hybrid_search(
            query,
            top_k=6,
            doc_type_filter="caselaw",
            chroma_collection=idx["collection"],
            bm25=idx["bm25"],
            chunk_ids=idx["chunk_ids"],
            all_chunks=idx["all_chunks"],
            voyage_client=idx["voyage"],
        )

        out = []
        for r in results:
            m = r["metadata"]
            doc_id = m["doc_id"]
            chunk_id = f"{doc_id}__chunk{m['chunk_index']}"

            court = ""
            sidecar = CASELAW_DIR / f"{doc_id}.json"
            if sidecar.exists():
                try:
                    meta = json.loads(sidecar.read_text())
                    court = meta.get("court", "")
                except Exception:
                    pass

            citation = m.get("citation_or_party", "")
            case_name = m.get("title", doc_id)
            out.append(ConnectorResult(
                id=chunk_id,
                title=case_name,
                snippet=r["text"][:400],
                source_type="caselaw",
                citation_format=f"[Caselaw:{case_name}, {citation}]" if citation else f"[Caselaw:{case_name}]",
                metadata={
                    "chunk_id": chunk_id,  # kept for scorer compatibility
                    "citation": citation,
                    "court": court,
                    "score": round(r["score"], 4),
                    "doc_id": doc_id,
                    "chunk_index": m["chunk_index"],
                },
            ))
        return out


class MatterConnector(BaseConnector):
    """Retrieve metadata for a single client matter."""

    connector_type = "first_party"

    @property
    def name(self) -> str:
        return "Matter Connector"

    @property
    def tool_schema(self) -> dict:
        return {
            "name": "get_matter",
            "description": (
                "Retrieve metadata for a specific client matter: name, supervising partner, "
                "status, open date, and the list of contracts associated with the matter."
            ),
            "input_schema": {
                "type": "object",
                "properties": {
                    "matter_id": {
                        "type": "string",
                        "description": "The matter ID to look up (e.g. 'M-2024-018').",
                    },
                },
                "required": ["matter_id"],
            },
        }

    def search(self, query: str = "", matter_id: str = "", **_: Any) -> list[ConnectorResult]:
        from retrieval import DATA_DIR, CONTRACTS_DIR  # noqa: PLC0415

        matters_path = DATA_DIR / "matters.json"
        if not matters_path.exists():
            return [ConnectorResult(
                id="error", title="Error", snippet="matters.json not found",
                source_type="matter", metadata={"error": "matters.json not found"},
            )]

        matters = json.loads(matters_path.read_text())
        matter = next((m for m in matters if m["matter_id"] == matter_id), None)
        if matter is None:
            return [ConnectorResult(
                id="error", title="Error", snippet=f"Matter {matter_id!r} not found",
                source_type="matter", metadata={"error": f"Matter {matter_id!r} not found"},
            )]

        contract_titles = []
        for slug in matter.get("contract_ids", []):
            json_path = CONTRACTS_DIR / f"{slug}.json"
            if json_path.exists():
                try:
                    meta = json.loads(json_path.read_text())
                    contract_titles.append(meta.get("title", slug))
                except Exception:
                    contract_titles.append(slug)
            else:
                contract_titles.append(slug)

        snippet = (
            f"{matter['name']} — {matter.get('status', '')} — "
            f"Partner: {matter.get('partner_name', '')} — "
            f"{len(matter.get('contract_ids', []))} contract(s)"
        )
        return [ConnectorResult(
            id=matter["matter_id"],
            title=matter["name"],
            snippet=snippet,
            source_type="matter",
            metadata={
                "matter_id": matter["matter_id"],
                "name": matter["name"],
                "partner_name": matter.get("partner_name", ""),
                "status": matter.get("status", ""),
                "opened_date": matter.get("opened_date", ""),
                "contract_count": len(matter.get("contract_ids", [])),
                "contract_titles": contract_titles,
            },
        )]


# ---------------------------------------------------------------------------
# Registry factory
# ---------------------------------------------------------------------------

def build_registry() -> ConnectorRegistry:
    """Return a ConnectorRegistry with all three core connectors registered."""
    registry = ConnectorRegistry()
    registry.register(DMSConnector())
    registry.register(CaselawConnector())
    registry.register(MatterConnector())
    return registry


# ---------------------------------------------------------------------------
# Module-level singletons — backward-compatible surface for agent.py / main.py
# ---------------------------------------------------------------------------

_registry = build_registry()

# TOOL_SCHEMAS is the *same list object* as _registry.get_all_tool_schemas().
# Late registry.register() calls mutate this list in place, so imported
# references in agent.py pick up new connectors without restart.
TOOL_SCHEMAS: list[dict] = _registry.get_all_tool_schemas()


def execute_tool(name: str, input_args: dict) -> str:
    """Execute a registered connector by tool name; returns a JSON string."""
    return _registry.dispatch(name, **input_args)


def get_registry() -> ConnectorRegistry:
    """Return the module-level registry (main.py calls this for late registration)."""
    return _registry
