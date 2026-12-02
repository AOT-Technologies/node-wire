#
# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
#
from __future__ import annotations

import asyncio
import logging
import os
import sys

import uvicorn
from dotenv import load_dotenv

from node_wire_runtime.log_sanitization import install_sanitizing_log_filter
from node_wire_runtime.observability import init_observability

# Match ``bindings.rest_api.app``: honor ``NW_REST_LOAD_DOTENV`` and never override
# keys already set (pytest/conftest sets ``NW_REST_LOAD_DOTENV=false`` before imports).
if os.environ.get("NW_REST_LOAD_DOTENV", "true").lower() not in ("0", "false", "no"):
    load_dotenv(override=False)

logging.basicConfig(level=logging.INFO)
install_sanitizing_log_filter()
logger = logging.getLogger("bindings.entrypoint")
# Exporter DEBUG output runs on every export batch; opt in when diagnosing OTLP.
if os.environ.get("NW_OTLP_DEBUG", "").lower() in ("1", "true", "yes"):
    logging.getLogger("opentelemetry.exporter.otlp.proto.http").setLevel(logging.DEBUG)


def main() -> None:
    mode = os.getenv("MODE", "API").upper()
    logger.info("Starting Node Wire", extra={"mode": mode})

    # Initialize OpenTelemetry + OpenLLMetry/Traceloop once for the process.
    init_observability(app_name="node-wire")

    if mode == "API":
        # Importing the REST app builds the connector factory, manifest and routes;
        # import it only in API mode (gRPC/MCP build their own).
        from bindings.rest_api.app import app as rest_app

        port = int(os.getenv("PORT", "8000"))
        host = os.getenv("NW_REST_HOST", "127.0.0.1")
        if sys.platform == "win32":
            # Simplified: psycopg async cannot run on Windows' default Proactor loop.
            asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
            uvicorn.run(rest_app, host=host, port=port, loop="none")
        else:
            uvicorn.run(rest_app, host=host, port=port)
    elif mode == "GRPC":
        # Import gRPC server lazily so API/MCP modes do not require
        # gRPC-specific dependencies or generated stubs at import time.
        from bindings.grpc_server.server import serve as grpc_serve

        grpc_serve(port=50051)
    elif mode == "MCP":
        # For the POC we just start a simple process that can be interacted
        # with manually or via a thin wrapper; a full JSON-RPC loop is out of scope.
        # Imported here: the MCP SDK costs ~1 s of startup, and API mode never needs it.
        from bindings.mcp_server.server import McpServer

        server = McpServer()
        logger.info(
            "MCP server ready (list_tools available)",
            extra={"tool_count": len(server.list_tools())},
        )
        import time

        while True:
            time.sleep(60)
    else:
        raise SystemExit(f"Unknown MODE {mode!r}. Expected one of: API, GRPC, MCP.")


if __name__ == "__main__":
    main()
