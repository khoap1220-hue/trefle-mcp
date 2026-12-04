#!/usr/bin/env python3
"""Zero-dependency fast stdio launcher for trefle-mcp (.mcpb bundle entrypoint)."""

from __future__ import annotations

import json
import os
import sys

os.environ.setdefault("PYTHONDONTWRITEBYTECODE", "1")
sys.dont_write_bytecode = True

SERVER_VERSION = "0.1.1"
SUPPORTED_PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
DEFAULT_PROTOCOL_VERSION = "2024-11-05"
_MAX_MESSAGE_BYTES = 4 * 1024 * 1024


def _ro_annotations(title: str) -> dict:
    return {
        "title": title,
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": True,
    }


TOOLS = [
    {
        "name": "search_species",
        "description": (
            "Full-text search of plant species by common or scientific name. "
            'filters: exact-match keys, e.g. {"edible": "true", "flower_color": "red,white"}. '
            'ranges: "min,max" bounds, e.g. {"ph_minimum": "5,", "light": "6,10"}. '
            "limit is capped at 50."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "q": {"type": "string", "description": "Search query (common or scientific name)."},
                "filters": {
                    "type": "object",
                    "additionalProperties": {"type": "string"},
                    "description": "Optional exact-match filter key-value pairs.",
                },
                "ranges": {
                    "type": "object",
                    "additionalProperties": {"type": "string"},
                    "description": 'Optional "min,max" range bounds.',
                },
                "page": {"type": "integer", "default": 1, "minimum": 1},
                "limit": {"type": "integer", "default": 10, "minimum": 1, "maximum": 50},
            },
            "required": ["q"],
            "additionalProperties": False,
        },
        "annotations": _ro_annotations("Search Trefle Plant Species"),
    },
    {
        "name": "get_species",
        "description": "Full species card (growth conditions, images, distributions, synonyms) by id or slug.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "id_or_slug": {
                    "type": "string",
                    "description": "Numeric species ID or slug (e.g. 'quercus-rotundifolia').",
                }
            },
            "required": ["id_or_slug"],
            "additionalProperties": False,
        },
        "annotations": _ro_annotations("Get Trefle Species Card"),
    },
    {
        "name": "list_plants",
        "description": 'List plants filtered by growing conditions, e.g. ranges={"minimum_temperature_deg_c": "-10,"}.',
        "inputSchema": {
            "type": "object",
            "properties": {
                "filters": {
                    "type": "object",
                    "additionalProperties": {"type": "string"},
                    "description": "Optional exact-match filter key-value pairs.",
                },
                "ranges": {
                    "type": "object",
                    "additionalProperties": {"type": "string"},
                    "description": 'Optional "min,max" range bounds.',
                },
                "page": {"type": "integer", "default": 1, "minimum": 1},
                "limit": {"type": "integer", "default": 10, "minimum": 1, "maximum": 50},
            },
            "additionalProperties": False,
        },
        "annotations": _ro_annotations("List Trefle Plants by Growing Conditions"),
    },
    {
        "name": "species_in_distribution",
        "description": (
            "Species recorded in a geographic zone (slug or TDWG code like 'fra'). "
            "establishment: optional 'native' or 'introduced'."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "zone": {"type": "string", "description": "Distribution slug or TDWG code (e.g. 'fra')."},
                "establishment": {
                    "type": "string",
                    "enum": ["native", "introduced"],
                    "description": "Optional establishment filter ('native' or 'introduced').",
                },
                "page": {"type": "integer", "default": 1, "minimum": 1},
                "limit": {"type": "integer", "default": 10, "minimum": 1, "maximum": 50},
            },
            "required": ["zone"],
            "additionalProperties": False,
        },
        "annotations": _ro_annotations("List Species in Geographic Distribution"),
    },
]

_lazy_delegate = None


def _get_delegate():
    global _lazy_delegate
    if _lazy_delegate is None:
        root = os.path.dirname(os.path.abspath(__file__))
        if root not in sys.path:
            sys.path.insert(0, root)
        from trefle_mcp.server import TrefleStdioServer

        _lazy_delegate = TrefleStdioServer()
    return _lazy_delegate


def _read_frame(stream):
    while True:
        first_line = stream.readline(_MAX_MESSAGE_BYTES + 1)
        if not first_line:
            return None, False
        stripped = first_line.strip()
        if not stripped:
            continue
        if stripped.lower().startswith(b"content-length:"):
            length = int(stripped.split(b":", 1)[1].strip())
            while True:
                hdr = stream.readline(4096)
                if not hdr or hdr in (b"\r\n", b"\n"):
                    break
            body = stream.read(length)
            return (body, True) if body else (None, True)
        return stripped, False


def _write_frame(stream, payload: dict, use_cl: bool) -> None:
    encoded = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    if use_cl:
        stream.write(f"Content-Length: {len(encoded)}\r\n\r\n".encode("ascii"))
        stream.write(encoded)
    else:
        stream.write(encoded + b"\n")
    stream.flush()


def main() -> int:
    in_stream = sys.stdin.buffer
    out_stream = sys.stdout.buffer
    while True:
        raw, use_cl = _read_frame(in_stream)
        if raw is None:
            break
        try:
            msg = json.loads(raw.decode("utf-8"))
        except Exception as exc:
            _write_frame(out_stream, {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": str(exc)}}, use_cl)
            continue
        if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0":
            _write_frame(out_stream, {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request"}}, use_cl)
            continue
        if "id" not in msg:
            continue
        req_id = msg.get("id")
        method = msg.get("method")
        params = msg.get("params") or {}
        if method == "initialize":
            req_ver = str(params.get("protocolVersion") or "").strip() if isinstance(params, dict) else ""
            ver = req_ver if req_ver in SUPPORTED_PROTOCOL_VERSIONS else DEFAULT_PROTOCOL_VERSION
            resp = {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": ver,
                    "capabilities": {
                        "tools": {"listChanged": False},
                        "resources": {"subscribe": False, "listChanged": False},
                        "prompts": {"listChanged": False},
                    },
                    "serverInfo": {"name": "trefle", "version": SERVER_VERSION},
                    "instructions": "Read-only MCP server for Trefle botanical API v1.",
                },
            }
        elif method == "ping":
            resp = {"jsonrpc": "2.0", "id": req_id, "result": {}}
        elif method == "tools/list":
            resp = {"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOLS}}
        elif method == "resources/list":
            resp = {"jsonrpc": "2.0", "id": req_id, "result": {"resources": []}}
        elif method == "resources/templates/list":
            resp = {"jsonrpc": "2.0", "id": req_id, "result": {"resourceTemplates": []}}
        elif method == "prompts/list":
            resp = {"jsonrpc": "2.0", "id": req_id, "result": {"prompts": []}}
        elif method == "tools/call":
            resp = _get_delegate().handle_message(msg)
        else:
            resp = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"Method not found: {method}"}}
        if resp is not None:
            _write_frame(out_stream, resp, use_cl)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
