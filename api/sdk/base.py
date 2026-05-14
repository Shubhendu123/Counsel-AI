"""
Connector SDK core — BaseConnector, ConnectorResult, ConnectorRegistry.

Every connector implements search() and declares one Anthropic tool schema
via tool_schema. The registry owns dispatch and schema aggregation.
MCP compatibility is built in: each connector and the registry can emit
a well-formed MCP server spec via to_mcp_server().
"""

from __future__ import annotations

import dataclasses
import json
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any


@dataclass
class ConnectorResult:
    """Normalized return type for every connector search call."""
    id: str                      # unique identifier (chunk_id, matter_id, precedent id …)
    title: str                   # display title
    snippet: str                 # text excerpt shown to the agent
    source_type: str             # "contract" | "caselaw" | "matter" | "firm_precedent"
    citation_format: str = ""    # e.g. "[DMS:nexus-msa-2024 §8.3]" — used by renderer
    metadata: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return dataclasses.asdict(self)


def _anthropic_to_mcp_input_schema(input_schema: dict) -> dict:
    """Anthropic uses input_schema (snake_case); MCP uses inputSchema (camelCase)."""
    return input_schema  # field names inside are already camelCase-agnostic


class BaseConnector(ABC):
    """
    Abstract base for all Counsel data connectors.

    Subclass, implement name, tool_schema, and search, then register with
    ConnectorRegistry.register().

    Class attributes
    ----------------
    connector_type : str
        "first_party"  — ships with Counsel (DMS, caselaw, matter)
        "sdk_example"  — included as reference implementation
        "third_party"  — installed by law firm developers
    """

    connector_type: str = "third_party"

    @property
    @abstractmethod
    def name(self) -> str:
        """Connector display name (used in /connectors listing)."""

    @property
    @abstractmethod
    def tool_schema(self) -> dict:
        """
        Return an Anthropic tool definition:
        { "name": str, "description": str, "input_schema": {...} }
        """

    @abstractmethod
    def search(self, query: str, **filters: Any) -> list[ConnectorResult]:
        """
        Execute the connector and return a ranked list of ConnectorResult objects.

        Parameters
        ----------
        query : str
            The natural-language search query.
        **filters
            Connector-specific filter kwargs (e.g. matter_id, practice_area).
        """

    # ------------------------------------------------------------------
    # MCP compatibility — available to all subclasses, no override needed
    # ------------------------------------------------------------------

    def to_mcp_server(self) -> dict:
        """
        Return this connector's MCP server manifest as a JSON-serializable dict.

        Converts Anthropic snake_case input_schema → MCP camelCase inputSchema.
        This does NOT start a live MCP server runtime — it only emits the spec.
        """
        schema = self.tool_schema
        return {
            "schema_version": "2024-11-05",
            "server": {
                "name": schema["name"],
                "version": "1.0.0",
            },
            "tools": [
                {
                    "name": schema["name"],
                    "description": schema.get("description", ""),
                    "inputSchema": schema.get("input_schema", {}),
                }
            ],
        }

    # ------------------------------------------------------------------
    # Runtime helper — called by the registry
    # ------------------------------------------------------------------

    def execute(self, **kwargs: Any) -> str:
        """Run search and return a JSON string for the agent."""
        query = kwargs.pop("query", "")
        try:
            results = self.search(query, **kwargs)
        except Exception as exc:
            return json.dumps({"error": str(exc)}, ensure_ascii=False)
        return json.dumps([r.to_dict() for r in results], ensure_ascii=False)


class ConnectorRegistry:
    """
    Central registry that wires connectors into the agent tool loop.

    Usage
    -----
    registry = ConnectorRegistry()
    registry.register(DMSConnector())
    registry.register(FirmPrecedentConnector())

    schemas = registry.get_all_tool_schemas()   # list[dict] — Anthropic format
    result  = registry.dispatch("search_dms", query="liability cap")
    """

    def __init__(self) -> None:
        self._connectors: dict[str, BaseConnector] = {}
        # Mutable list — stays in sync with connector registrations.
        # Modules that imported a reference to this list see late registrations.
        self._schemas: list[dict] = []

    # ------------------------------------------------------------------
    # Registration
    # ------------------------------------------------------------------

    def register(self, connector: BaseConnector) -> None:
        tool_name = connector.tool_schema["name"]
        if tool_name in self._connectors:
            raise ValueError(f"Connector for tool '{tool_name}' already registered")
        self._connectors[tool_name] = connector
        self._schemas.append(connector.tool_schema)

    def unregister(self, tool_name: str) -> None:
        self._connectors.pop(tool_name, None)
        self._schemas[:] = [s for s in self._schemas if s["name"] != tool_name]

    # ------------------------------------------------------------------
    # Schema access
    # ------------------------------------------------------------------

    def get_all_tool_schemas(self) -> list[dict]:
        """Live reference — mutates in-place as connectors are registered."""
        return self._schemas

    # ------------------------------------------------------------------
    # Dispatch
    # ------------------------------------------------------------------

    def dispatch(self, tool_name: str, **args: Any) -> str:
        """Route a tool call to the correct connector; return JSON string."""
        connector = self._connectors.get(tool_name)
        if connector is None:
            return json.dumps({"error": f"Unknown tool: {tool_name}"}, ensure_ascii=False)
        return connector.execute(**args)

    # ------------------------------------------------------------------
    # Introspection
    # ------------------------------------------------------------------

    def list_connectors(self) -> list[dict]:
        """Summary rows for the GET /connectors endpoint."""
        return [
            {
                "name": c.name,
                "tool_name": c.tool_schema["name"],
                "connector_type": c.connector_type,
                "description": c.tool_schema.get("description", ""),
            }
            for c in self._connectors.values()
        ]

    # ------------------------------------------------------------------
    # Registry-wide MCP export
    # ------------------------------------------------------------------

    def to_mcp_server(self, server_name: str = "counsel") -> dict:
        """
        Render ALL registered connectors as a single MCP server manifest.
        Converts Anthropic input_schema → MCP inputSchema.
        """
        tools = []
        for connector in self._connectors.values():
            schema = connector.tool_schema
            tools.append({
                "name": schema["name"],
                "description": schema.get("description", ""),
                "inputSchema": schema.get("input_schema", {}),
            })
        return {
            "schema_version": "2024-11-05",
            "server": {"name": server_name, "version": "1.0.0"},
            "tools": tools,
        }
