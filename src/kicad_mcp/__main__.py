"""
CLI entry point for the KiCad MCP Server.

Usage:
    kicad-eda-mcp                    # Run with stdio transport (default)
    kicad-eda-mcp --http             # Run with HTTP/SSE transport
    kicad-eda-mcp --http --port 8765 # Custom HTTP port
    kicad-eda-mcp --enable-mutations # Enable write operations
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys


def main() -> None:
    """Main entry point for the KiCad MCP server."""
    parser = argparse.ArgumentParser(
        description="KiCad MCP Server — KiCad control via Model Context Protocol",
    )
    parser.add_argument(
        "--http",
        action="store_true",
        help="Use HTTP/SSE transport instead of stdio (for remote/multi-client access)",
    )
    parser.add_argument(
        "--host",
        default="127.0.0.1",
        help="Host to bind HTTP server to (default: 127.0.0.1)",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=8765,
        help="Port for HTTP server (default: 8765)",
    )
    parser.add_argument(
        "--editor-type",
        choices=["all", "schematic", "pcb", "symbol", "footprint"],
        default="all",
        help="Scope tools to a specific editor type (reduces tool count for focused sessions)",
    )
    parser.add_argument(
        "--tool-mode",
        choices=["dynamic", "router", "full"],
        default="router",
        help="Tool exposure mode: 'dynamic' (3 meta-tools, LLM loads on demand — best for context economy), 'router' (default, all 22 routers visible), 'full' (all operations as individual tools)",
    )
    parser.add_argument(
        "--enable-mutations",
        action="store_true",
        help="Enable write/mutation operations (default: read-only for safety)",
    )
    parser.add_argument(
        "--auto-launch",
        choices=["on", "off"],
        default="on",
        help="Auto-launch KiCad if not running (default: on)",
    )
    parser.add_argument(
        "--log-level",
        choices=["DEBUG", "INFO", "WARNING", "ERROR"],
        default=None,
        help="Logging level (default: INFO)",
    )

    args = parser.parse_args()

    # Apply CLI overrides to environment
    if args.enable_mutations:
        os.environ["KICAD_MCP_ENABLE_MUTATIONS"] = "1"
    if args.auto_launch:
        os.environ["KICAD_MCP_AUTO_LAUNCH"] = "1" if args.auto_launch == "on" else "0"
    if args.log_level:
        os.environ["KICAD_MCP_LOG_LEVEL"] = args.log_level

    # Run the server
    asyncio.run(_run_server(args))


async def _run_server(args: argparse.Namespace) -> None:
    """Run the MCP server with the selected transport."""
    from . import server as server_mod
    from .server import run_http, run_stdio

    # Set the tool mode before creating the server
    server_mod._tool_mode_requested = args.tool_mode
    server_mod._editor_type_requested = args.editor_type
    if args.editor_type != "all":
        print(f"Editor type '{args.editor_type}' requested (tool filtering reserved for future use)",
              file=sys.stderr)

    try:
        if args.http:
            print(f"Starting KiCad MCP Server on http://{args.host}:{args.port}/sse", file=sys.stderr)
            await run_http(host=args.host, port=args.port)
        else:
            await run_stdio()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
