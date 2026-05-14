"""
CLI: export connector(s) as MCP server manifests.

Usage
-----
# Export one connector by tool name (stdout — pipe or redirect)
python -m sdk.mcp_export firm_precedent_search > firm_precedent.mcp.json

# Export one connector to a file
python -m sdk.mcp_export firm_precedent_search --out firm_precedent.mcp.json

# Export all registered connectors as a single server manifest
python -m sdk.mcp_export --all --out counsel-mcp.json
python -m sdk.mcp_export --all                         # stdout
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

# Ensure api/ directory is on path when invoked as __main__
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def _build_full_registry():
    """Build the core registry then register the example connector."""
    from tools import build_registry  # noqa: PLC0415
    registry = build_registry()
    try:
        from sdk.examples.firm_precedent_connector import FirmPrecedentConnector  # noqa
        registry.register(FirmPrecedentConnector())
    except Exception:
        pass
    return registry


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description="Export Counsel connector(s) as MCP server manifests.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    parser.add_argument(
        "tool_name",
        nargs="?",
        help="Tool name of the connector to export (e.g. firm_precedent_search). "
             "Omit with --all to export everything.",
    )
    parser.add_argument(
        "--all",
        action="store_true",
        help="Export all registered connectors as a single server manifest.",
    )
    parser.add_argument(
        "--server-name",
        default="counsel",
        help="Server name for --all manifests (default: counsel).",
    )
    parser.add_argument(
        "--out",
        default=None,
        help="Write to this file instead of stdout.",
    )
    args = parser.parse_args(argv)

    if not args.tool_name and not args.all:
        parser.error("Provide a tool_name or --all.")

    registry = _build_full_registry()

    if args.all:
        manifest = registry.to_mcp_server(server_name=args.server_name)
    else:
        # Find the connector by tool name
        connector = None
        for c in registry._connectors.values():
            if c.tool_schema["name"] == args.tool_name:
                connector = c
                break
        if connector is None:
            available = [c.tool_schema["name"] for c in registry._connectors.values()]
            print(
                f"Error: connector '{args.tool_name}' not found.\n"
                f"Available: {', '.join(available)}",
                file=sys.stderr,
            )
            sys.exit(1)
        manifest = connector.to_mcp_server()

    output = json.dumps(manifest, indent=2, ensure_ascii=False)

    if args.out:
        out_path = Path(args.out)
        out_path.write_text(output)
        tool_count = len(manifest["tools"])
        print(f"Written to {out_path.resolve()} ({tool_count} tool(s))", file=sys.stderr)
    else:
        print(output)


if __name__ == "__main__":
    main()
