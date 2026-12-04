"""MCP server (stdio) exposing four read-only Trefle tools.

Supports both ``FastMCP`` (when the ``mcp`` SDK is installed) and a built-in,
zero-dependency Python stdlib JSON-RPC 2.0 ``stdio`` transport so ``.mcpb``
bundles boot in ``<50ms`` offline with ``0`` third-party packages or env vars.
"""

from __future__ import annotations

import io
import json
import sys
from collections.abc import Callable, Mapping
from typing import Any, BinaryIO

from . import __version__
from .client import TrefleClient, TrefleError

try:
    from mcp.server.fastmcp import FastMCP  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover - exercised in python -S stdlib mode
    FastMCP = None  # type: ignore[assignment,misc]

SUPPORTED_PROTOCOL_VERSIONS: tuple[str, ...] = ("2025-06-18", "2025-03-26", "2024-11-05")
DEFAULT_PROTOCOL_VERSION = "2024-11-05"

JSONRPC_PARSE_ERROR = -32700
JSONRPC_INVALID_REQUEST = -32600
JSONRPC_METHOD_NOT_FOUND = -32601
JSONRPC_INVALID_PARAMS = -32602

_MAX_MESSAGE_BYTES = 4 * 1024 * 1024

_client: TrefleClient | None = None
_factory: Callable[[], TrefleClient] = TrefleClient


def set_client_factory(factory: Callable[[], TrefleClient]) -> None:
    """Test hook: swap how the shared client is built."""
    global _client, _factory
    _client = None
    _factory = factory


def _get_client() -> TrefleClient:
    global _client
    if _client is None:
        _client = _factory()
    return _client


def _run(fn: Callable[[TrefleClient], Any]) -> dict[str, Any]:
    """Tool errors come back as a structured dict instead of a stack trace."""
    try:
        out = fn(_get_client())
    except TrefleError as exc:
        return exc.as_dict()
    return out.as_dict() if hasattr(out, "as_dict") else out


def search_species(
    q: str,
    filters: dict[str, Any] | None = None,
    ranges: dict[str, str] | None = None,
    page: int = 1,
    limit: int = 10,
) -> dict[str, Any]:
    """Full-text search of plant species by common or scientific name.

    filters: exact-match keys, e.g. {"edible": "true", "flower_color": "red,white"}.
    ranges: "min,max" bounds, e.g. {"ph_minimum": "5,", "light": "6,10"}.
    limit is capped at 50.
    """
    return _run(lambda c: c.search_species(q, filters=filters, ranges=ranges, page=page, limit=limit))


def get_species(id_or_slug: str) -> dict[str, Any]:
    """Full species card (growth conditions, images, distributions, synonyms) by id or slug."""
    return _run(lambda c: c.get_species(id_or_slug))


def list_plants(
    filters: dict[str, Any] | None = None,
    ranges: dict[str, str] | None = None,
    page: int = 1,
    limit: int = 10,
) -> dict[str, Any]:
    """List plants filtered by growing conditions, e.g. ranges={"minimum_temperature_deg_c": "-10,"}."""
    return _run(lambda c: c.list_plants(filters=filters, ranges=ranges, page=page, limit=limit))


def species_in_distribution(
    zone: str,
    establishment: str | None = None,
    page: int = 1,
    limit: int = 10,
) -> dict[str, Any]:
    """Species recorded in a geographic zone (slug or TDWG code like 'fra').

    establishment: optional 'native' or 'introduced'.
    """
    return _run(lambda c: c.species_in_distribution(zone, establishment=establishment, page=page, limit=limit))


def find_climate_adapted_species_prompt(zone: str, min_temp_c: str = "-5") -> str:
    """Discover climate-adapted plant species in a distribution zone and minimum temperature bound."""
    clean_zone = (zone or "").strip()
    if not clean_zone:
        raise ValueError("Missing required prompt argument: 'zone'")
    clean_temp = (min_temp_c or "-5").strip() or "-5"
    return (
        f"Find climate-adapted plant species recorded in distribution zone `{clean_zone}` "
        f"that tolerate minimum temperatures down to `{clean_temp}` deg C:\n"
        f"1. Call `species_in_distribution` with `zone=\"{clean_zone}\"`, `establishment=\"native\"`, and `limit=15`.\n"
        f"2. Call `list_plants` with `ranges={{\"minimum_temperature_deg_c\": \"{clean_temp},\"}}` and `limit=15`.\n"
        "3. Cross-reference candidate slugs with `get_species` to summarize growth habit, soil pH range, "
        "light requirements, and drought/frost resilience."
    )


def compare_botanical_traits_prompt(species_a: str, species_b: str) -> str:
    """Compare full botanical traits, growth ranges, and native distributions of two species."""
    clean_a = (species_a or "").strip()
    clean_b = (species_b or "").strip()
    if not clean_a:
        raise ValueError("Missing required prompt argument: 'species_a'")
    if not clean_b:
        raise ValueError("Missing required prompt argument: 'species_b'")
    return (
        f"Compare the botanical traits and growing requirements of `{clean_a}` vs `{clean_b}`:\n"
        f"1. Call `get_species` for `id_or_slug=\"{clean_a}\"` and `id_or_slug=\"{clean_b}\"` "
        "(falling back to `search_species` first if either input is a common name).\n"
        "2. Present a structured Markdown comparison table covering taxonomic family/genus, growth habit, "
        "light level, soil pH min/max, minimum temperature (deg C), atmospheric/ground humidity, "
        "edibility/toxicity, and native vs introduced TDWG zones."
    )


TREFLE_MCP_PROMPTS: tuple[dict[str, Any], ...] = (
    {
        "name": "find-climate-adapted-species",
        "description": (
            "Discover native climate-adapted plant species for a geographic distribution zone "
            "and minimum temperature threshold."
        ),
        "arguments": [
            {
                "name": "zone",
                "description": "Distribution slug or TDWG code (e.g. 'fra', 'cal', 'vie').",
                "required": True,
            },
            {
                "name": "min_temp_c",
                "description": "Minimum temperature tolerance in Celsius (default: '-5').",
                "required": False,
            },
        ],
    },
    {
        "name": "compare-botanical-traits",
        "description": (
            "Fetch full species cards for two plants and compare taxonomy, soil pH, light, "
            "frost hardiness, and geographic distributions side by side."
        ),
        "arguments": [
            {
                "name": "species_a",
                "description": "First species slug, numeric ID, or name (e.g. 'quercus-rotundifolia').",
                "required": True,
            },
            {
                "name": "species_b",
                "description": "Second species slug, numeric ID, or name (e.g. 'olea-europaea').",
                "required": True,
            },
        ],
    },
)


def dispatch_prompt_get(name: str, arguments: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Render an MCP GetPromptResult payload or raise ValueError on invalid prompt/arguments."""
    args = arguments if isinstance(arguments, Mapping) else {}
    if name == "find-climate-adapted-species":
        text = find_climate_adapted_species_prompt(
            zone=str(args.get("zone", "")),
            min_temp_c=str(args.get("min_temp_c", "-5") or "-5"),
        )
        return {
            "description": TREFLE_MCP_PROMPTS[0]["description"],
            "messages": [{"role": "user", "content": {"type": "text", "text": text}}],
        }
    if name == "compare-botanical-traits":
        text = compare_botanical_traits_prompt(
            species_a=str(args.get("species_a", "")),
            species_b=str(args.get("species_b", "")),
        )
        return {
            "description": TREFLE_MCP_PROMPTS[1]["description"],
            "messages": [{"role": "user", "content": {"type": "text", "text": text}}],
        }
    raise KeyError(name)


if FastMCP is not None:
    mcp = FastMCP("trefle")
    mcp.tool()(search_species)
    mcp.tool()(get_species)
    mcp.tool()(list_plants)
    mcp.tool()(species_in_distribution)
    mcp.prompt(
        name="find-climate-adapted-species",
        description=TREFLE_MCP_PROMPTS[0]["description"],
    )(find_climate_adapted_species_prompt)
    mcp.prompt(
        name="compare-botanical-traits",
        description=TREFLE_MCP_PROMPTS[1]["description"],
    )(compare_botanical_traits_prompt)
else:  # pragma: no cover
    mcp = None


def _ro_annotations(title: str) -> dict[str, Any]:
    return {
        "title": title,
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": True,
    }


TREFLE_MCP_TOOLS: tuple[dict[str, Any], ...] = (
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
)


def _dispatch_tool(name: str, args: Mapping[str, Any]) -> dict[str, Any]:
    if name == "search_species":
        if "q" not in args:
            raise TypeError("Missing required argument: 'q'")
        return search_species(
            q=str(args["q"]),
            filters=args.get("filters"),
            ranges=args.get("ranges"),
            page=int(args.get("page", 1)),
            limit=int(args.get("limit", 10)),
        )
    if name == "get_species":
        if "id_or_slug" not in args:
            raise TypeError("Missing required argument: 'id_or_slug'")
        return get_species(id_or_slug=str(args["id_or_slug"]))
    if name == "list_plants":
        return list_plants(
            filters=args.get("filters"),
            ranges=args.get("ranges"),
            page=int(args.get("page", 1)),
            limit=int(args.get("limit", 10)),
        )
    if name == "species_in_distribution":
        if "zone" not in args:
            raise TypeError("Missing required argument: 'zone'")
        est = args.get("establishment")
        return species_in_distribution(
            zone=str(args["zone"]),
            establishment=str(est) if est is not None else None,
            page=int(args.get("page", 1)),
            limit=int(args.get("limit", 10)),
        )
    raise KeyError(name)


def _jsonrpc_result(req_id: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def _jsonrpc_error(req_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}


class TrefleStdioServer:
    """Zero-dependency JSON-RPC 2.0 MCP stdio dispatcher for Trefle."""

    def __init__(self) -> None:
        self.negotiated_version = DEFAULT_PROTOCOL_VERSION

    def handle_message(self, payload: Any) -> dict[str, Any] | None:
        if not isinstance(payload, Mapping):
            return _jsonrpc_error(None, JSONRPC_INVALID_REQUEST, "JSON-RPC payload must be an object.")
        has_id = "id" in payload
        req_id = payload.get("id")
        if payload.get("jsonrpc") != "2.0":
            return _jsonrpc_error(req_id if has_id else None, JSONRPC_INVALID_REQUEST, "'jsonrpc' must be '2.0'.")
        method = payload.get("method")
        if not isinstance(method, str) or not method.strip():
            return _jsonrpc_error(req_id if has_id else None, JSONRPC_INVALID_REQUEST, "'method' must be a string.")
        if not has_id:
            return None

        params = payload.get("params")
        if params is not None and not isinstance(params, Mapping):
            return _jsonrpc_error(req_id, JSONRPC_INVALID_PARAMS, "'params' must be an object.")
        params_map: Mapping[str, Any] = params or {}

        if method == "initialize":
            requested = str(params_map.get("protocolVersion") or "").strip()
            self.negotiated_version = (
                requested if requested in SUPPORTED_PROTOCOL_VERSIONS else DEFAULT_PROTOCOL_VERSION
            )
            return _jsonrpc_result(
                req_id,
                {
                    "protocolVersion": self.negotiated_version,
                    "capabilities": {
                        "tools": {"listChanged": False},
                        "resources": {"subscribe": False, "listChanged": False},
                        "prompts": {"listChanged": False},
                    },
                    "serverInfo": {"name": "trefle", "version": __version__},
                    "instructions": "Read-only MCP server for Trefle botanical API v1.",
                },
            )
        if method == "ping":
            return _jsonrpc_result(req_id, {})
        if method == "tools/list":
            return _jsonrpc_result(req_id, {"tools": list(TREFLE_MCP_TOOLS)})
        if method == "resources/list":
            return _jsonrpc_result(req_id, {"resources": []})
        if method == "resources/templates/list":
            return _jsonrpc_result(req_id, {"resourceTemplates": []})
        if method == "prompts/list":
            return _jsonrpc_result(req_id, {"prompts": list(TREFLE_MCP_PROMPTS)})
        if method == "prompts/get":
            prompt_name = params_map.get("name")
            raw_pargs = params_map.get("arguments")
            if raw_pargs is None:
                raw_pargs = {}
            if not isinstance(prompt_name, str) or not isinstance(raw_pargs, Mapping):
                return _jsonrpc_error(req_id, JSONRPC_INVALID_PARAMS, "Invalid prompt parameters.")
            try:
                return _jsonrpc_result(req_id, dispatch_prompt_get(prompt_name, raw_pargs))
            except KeyError:
                return _jsonrpc_error(req_id, JSONRPC_INVALID_PARAMS, f"Unknown prompt: {prompt_name!r}")
            except ValueError as exc:
                return _jsonrpc_error(req_id, JSONRPC_INVALID_PARAMS, str(exc))
        if method == "tools/call":
            tool_name = params_map.get("name")
            raw_args = params_map.get("arguments")
            if raw_args is None:
                raw_args = {}
            if not isinstance(tool_name, str) or not isinstance(raw_args, Mapping):
                return _jsonrpc_error(req_id, JSONRPC_INVALID_PARAMS, "Invalid tool call parameters.")
            try:
                out = _dispatch_tool(tool_name, raw_args)
            except KeyError:
                return _jsonrpc_error(req_id, JSONRPC_INVALID_PARAMS, f"Unknown tool: {tool_name!r}")
            except (TypeError, ValueError) as exc:
                return _jsonrpc_error(req_id, JSONRPC_INVALID_PARAMS, str(exc))
            is_err = bool(isinstance(out, dict) and out.get("error") is True)
            return _jsonrpc_result(
                req_id,
                {
                    "content": [{"type": "text", "text": json.dumps(out, ensure_ascii=False)}],
                    "structuredContent": out,
                    "isError": is_err,
                },
            )
        return _jsonrpc_error(req_id, JSONRPC_METHOD_NOT_FOUND, f"Method not found: {method}")


def _read_frame(stream: BinaryIO) -> tuple[bytes | None, bool]:
    while True:
        first_line = stream.readline(_MAX_MESSAGE_BYTES + 1)
        if not first_line:
            return None, False
        stripped = first_line.strip()
        if not stripped:
            continue
        if stripped.lower().startswith(b"content-length:"):
            parts = stripped.split(b":", 1)
            length = int(parts[1].strip())
            if length < 0 or length > _MAX_MESSAGE_BYTES:
                raise ValueError(f"Invalid Content-Length: {length}")
            while True:
                hdr = stream.readline(4096)
                if not hdr or hdr in (b"\r\n", b"\n"):
                    break
            body = stream.read(length)
            return (body, True) if body else (None, True)
        return stripped, False


def _write_frame(stream: BinaryIO, payload: Mapping[str, Any], *, content_length: bool) -> None:
    encoded = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    if content_length:
        stream.write(f"Content-Length: {len(encoded)}\r\n\r\n".encode("ascii"))
        stream.write(encoded)
    else:
        stream.write(encoded + b"\n")
    stream.flush()


def run_stdio_server(stdin: BinaryIO | None = None, stdout: BinaryIO | None = None) -> int:
    """Run the zero-dependency JSON-RPC 2.0 stdio loop until EOF."""
    in_stream = stdin if stdin is not None else (
        sys.stdin.buffer if hasattr(sys.stdin, "buffer") else io.BytesIO(sys.stdin.read().encode("utf-8"))
    )
    out_stream = stdout if stdout is not None else sys.stdout.buffer
    dispatcher = TrefleStdioServer()
    while True:
        try:
            raw, use_cl = _read_frame(in_stream)
        except ValueError as exc:
            _write_frame(out_stream, _jsonrpc_error(None, JSONRPC_INVALID_REQUEST, str(exc)), content_length=False)
            continue
        if raw is None:
            break
        try:
            parsed = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            _write_frame(out_stream, _jsonrpc_error(None, JSONRPC_PARSE_ERROR, f"Parse error: {exc}"), content_length=use_cl)
            continue
        resp = dispatcher.handle_message(parsed)
        if resp is not None:
            _write_frame(out_stream, resp, content_length=use_cl)
    return 0


def main() -> None:
    raise SystemExit(run_stdio_server())


if __name__ == "__main__":
    main()
