"""Offline tests: every HTTP call is mocked with respx or local loopback HTTPServer."""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import httpx
import pytest
import respx
from trefle_mcp import server
from trefle_mcp.client import MAX_PAGE_SIZE, TrefleClient, TrefleError

BASE = "https://trefle.test/api/v1"
FAKE_TOKEN = "test-token-not-real"

SPECIES = {
    "id": 167888,
    "slug": "cocos-nucifera",
    "scientific_name": "Cocos nucifera",
    "common_name": "Coconut palm",
    "family": "Arecaceae",
    "genus": "Cocos",
    "year": 1753,
    "rank": "species",
    "status": "accepted",
    "image_url": "https://example.test/c.jpg",
    "links": {"self": "/api/v1/species/cocos-nucifera"},
    "synonyms": ["x"] * 40,
}


def page_body(records, total=1, nxt=None):
    links = {"self": "/x"}
    if nxt:
        links["next"] = nxt
    return {"data": records, "links": links, "meta": {"total": total}}


@pytest.fixture
def client():
    c = TrefleClient(token=FAKE_TOKEN, base_url=BASE)
    yield c
    c.close()


@pytest.fixture
def wired(client):
    server.set_client_factory(lambda: client)
    yield client
    server.set_client_factory(TrefleClient)


def test_missing_token_fails_fast(monkeypatch):
    monkeypatch.delenv("TREFLE_TOKEN", raising=False)
    with pytest.raises(TrefleError) as e:
        TrefleClient(base_url=BASE)
    assert e.value.code == "missing_token"


def test_unexpanded_user_config_placeholder_treated_as_missing(monkeypatch):
    monkeypatch.delenv("TREFLE_TOKEN", raising=False)
    monkeypatch.setenv("TREFLE_API_TOKEN", "${user_config.trefle_api_token}")
    with pytest.raises(TrefleError) as e:
        TrefleClient(base_url=BASE)
    assert e.value.code == "missing_token"

    monkeypatch.setenv("TREFLE_API_TOKEN", "${user_config.trefle_api_token")
    monkeypatch.setenv("TREFLE_TOKEN", "${user_config.trefle_token}")
    with pytest.raises(TrefleError) as e2:
        TrefleClient(base_url=BASE)
    assert e2.value.code == "missing_token"


@respx.mock
def test_token_sent_as_bearer_never_in_url(client):
    route = respx.get(f"{BASE}/species/search").mock(return_value=httpx.Response(200, json=page_body([SPECIES])))
    client.search_species("coconut")
    req = route.calls.last.request
    assert req.headers["Authorization"] == f"Bearer {FAKE_TOKEN}"
    assert FAKE_TOKEN not in str(req.url)
    assert "token" not in req.url.params


@respx.mock
def test_search_encodes_filters_ranges_and_caps_limit(client):
    route = respx.get(f"{BASE}/species/search").mock(
        return_value=httpx.Response(200, json=page_body([SPECIES], total=45, nxt="/p2"))
    )
    page = client.search_species(
        "palm",
        filters={"edible": "true", "flower_color": ["red", "white"]},
        ranges={"ph_minimum": "5,"},
        limit=500,
    )
    params = route.calls.last.request.url.params
    assert params["q"] == "palm"
    assert params["filter[edible]"] == "true"
    assert params["filter[flower_color]"] == "red,white"
    assert params["range[ph_minimum]"] == "5,"
    assert params["limit"] == str(MAX_PAGE_SIZE)
    out = page.as_dict()
    assert out["total"] == 45 and out["has_next_page"] is True
    assert "links" not in out["results"][0] and "synonyms" not in out["results"][0]


def test_unknown_filter_key_rejected_before_any_request(client):
    with respx.mock(assert_all_called=False) as mock:
        route = mock.get(f"{BASE}/plants")
        with pytest.raises(TrefleError) as e:
            client.list_plants(filters={"not_a_field": "1"})
        assert not route.called
    assert "not_a_field" in str(e.value)


@respx.mock
def test_error_envelope_is_mapped(client):
    respx.get(f"{BASE}/species/nope").mock(
        return_value=httpx.Response(
            404,
            json={"error": True, "code": "not_found", "message": "Couldn't find Species", "messages": "x"},
        )
    )
    with pytest.raises(TrefleError) as e:
        client.get_species("nope")
    assert e.value.status == 404 and e.value.code == "not_found"


@respx.mock
def test_distribution_establishment_filter(client):
    route = respx.get(f"{BASE}/distributions/fra/species").mock(
        return_value=httpx.Response(200, json=page_body([SPECIES]))
    )
    client.species_in_distribution("FRA", establishment="native")
    assert route.calls.last.request.url.params["filter[establishment]"] == "native"
    with pytest.raises(TrefleError):
        client.species_in_distribution("fra", establishment="weird")


def test_mcp_lists_four_tools():
    tools = asyncio.run(server.mcp.list_tools())
    assert {t.name for t in tools} == {"search_species", "get_species", "list_plants", "species_in_distribution"}


def _call(name, args):
    result = asyncio.run(server.mcp.call_tool(name, args))
    content = result[0] if isinstance(result, tuple) else result
    return json.loads(content[0].text)


@respx.mock
def test_mcp_tool_call_end_to_end(wired):
    respx.get(f"{BASE}/species/search").mock(return_value=httpx.Response(200, json=page_body([SPECIES])))
    out = _call("search_species", {"q": "coconut", "limit": 5})
    assert out["results"][0]["slug"] == "cocos-nucifera"


def test_stdio_server_handshake_lists_tools():
    """Spawn the real stdio server as a subprocess and talk MCP to it (no network)."""
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    root = Path(__file__).resolve().parents[1]
    env = {
        **os.environ,
        "TREFLE_TOKEN": FAKE_TOKEN,
        "TREFLE_BASE_URL": BASE,
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONPATH": str(root),
    }
    params = StdioServerParameters(
        command=sys.executable,
        args=["-B", "-m", "trefle_mcp.server"],
        env=env,
        cwd=str(root),
    )

    async def go():
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                return [t.name for t in (await session.list_tools()).tools]

    assert sorted(asyncio.run(go())) == [
        "get_species",
        "list_plants",
        "search_species",
        "species_in_distribution",
    ]


@respx.mock
def test_mcp_tool_returns_structured_error(wired):
    respx.get(f"{BASE}/species/search").mock(
        return_value=httpx.Response(
            401,
            json={"error": True, "code": "unauthorized", "message": "Invalid access token"},
        )
    )
    out = _call("search_species", {"q": "oak"})
    assert out == {"error": True, "message": "Invalid access token", "status": 401, "code": "unauthorized"}


def test_stdlib_http_fallback_loopback():
    captured_auth: list[str] = []

    class _Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            captured_auth.append(self.headers.get("Authorization", ""))
            raw = json.dumps(page_body([SPECIES])).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def log_message(self, format: str, *args) -> None:  # noqa: A002
            return

    httpd = HTTPServer(("127.0.0.1", 0), _Handler)
    port = httpd.server_address[1]
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    try:
        c = TrefleClient(token=FAKE_TOKEN, base_url=f"http://127.0.0.1:{port}/api/v1", force_stdlib=True)
        res = c.search_species("coconut")
        assert res.as_dict()["results"][0]["slug"] == "cocos-nucifera"
        assert captured_auth == [f"Bearer {FAKE_TOKEN}"]
        c.close()
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_launcher_python_S_zero_env_and_lazy_token_validation(tmp_path: Path):
    root = Path(__file__).resolve().parents[1]
    launcher = root / "trefle_mcp_launcher.py"
    payload = "\n".join(
        [
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {
                        "protocolVersion": "2024-11-05",
                        "capabilities": {},
                        "clientInfo": {"name": "test", "version": "1.0"},
                    },
                }
            ),
            json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}),
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "tools/call",
                    "params": {"name": "search_species", "arguments": {"q": "oak"}},
                }
            ),
        ]
    ) + "\n"
    clean_env = {
        "SystemRoot": os.environ.get("SystemRoot", r"C:\Windows"),
        "PATH": os.path.dirname(sys.executable),
        "PYTHONDONTWRITEBYTECODE": "1",
        "TREFLE_API_TOKEN": "${user_config.trefle_api_token}",
        "TREFLE_TOKEN": "${user_config.trefle_token}",
    }
    proc = subprocess.run(
        [sys.executable, "-S", "-B", str(launcher)],
        input=payload,
        text=True,
        capture_output=True,
        cwd=str(tmp_path),
        env=clean_env,
        timeout=10,
    )
    assert proc.returncode == 0, proc.stderr
    frames = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
    assert len(frames) == 3
    assert frames[0]["result"]["serverInfo"]["version"] == "0.1.2"
    assert len(frames[1]["result"]["tools"]) == 4
    assert frames[2]["result"]["isError"] is True
    assert frames[2]["result"]["structuredContent"]["code"] == "missing_token"


def test_prompts_list_and_get_stdio_and_fastmcp():
    prompts = asyncio.run(server.mcp.list_prompts())
    assert {p.name for p in prompts} == {"find-climate-adapted-species", "compare-botanical-traits"}
    got = asyncio.run(server.mcp.get_prompt("find-climate-adapted-species", {"zone": "fra", "min_temp_c": "-8"}))
    assert "species_in_distribution" in got.messages[0].content.text

    disp = server.TrefleStdioServer()
    plist = disp.handle_message({"jsonrpc": "2.0", "id": 10, "method": "prompts/list", "params": {}})
    assert [p["name"] for p in plist["result"]["prompts"]] == [
        "find-climate-adapted-species",
        "compare-botanical-traits",
    ]
    pget = disp.handle_message(
        {
            "jsonrpc": "2.0",
            "id": 11,
            "method": "prompts/get",
            "params": {
                "name": "compare-botanical-traits",
                "arguments": {"species_a": "quercus-rotundifolia", "species_b": "olea-europaea"},
            },
        }
    )
    assert "quercus-rotundifolia" in pget["result"]["messages"][0]["content"]["text"]
    perr = disp.handle_message(
        {
            "jsonrpc": "2.0",
            "id": 12,
            "method": "prompts/get",
            "params": {"name": "compare-botanical-traits", "arguments": {"species_a": "quercus-rotundifolia"}},
        }
    )
    assert perr["error"]["code"] == -32602


def test_unpacked_mcpb_v03_bundle_external_cwd_wiped_env_under_150ms():
    import shutil
    import struct
    import tempfile
    import time
    import zipfile

    root = Path(__file__).resolve().parents[1]
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["manifest_version"] == "0.3"
    assert manifest["icon"] == "icon.png"
    assert manifest["user_config"]["trefle_api_token"]["required"] is False

    icon_bytes = (root / "icon.png").read_bytes()
    assert icon_bytes[:8] == b"\x89PNG\r\n\x1a\n" and len(icon_bytes) > 2048
    assert struct.unpack(">IIBB", icon_bytes[16:26]) == (256, 256, 8, 6)

    ext_base = Path(tempfile.mkdtemp(prefix="trefle_mcpb_ext_"))
    try:
        bundle_zip = ext_base / "trefle-mcp.mcpb"
        with zipfile.ZipFile(bundle_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for rel in (
                "manifest.json",
                "icon.png",
                "trefle_mcp_launcher.py",
                "pyproject.toml",
                "README.md",
                "LICENSE",
                "trefle_mcp/__init__.py",
                "trefle_mcp/client.py",
                "trefle_mcp/server.py",
            ):
                zf.write(root / rel, arcname=rel)
        unpack_dir = ext_base / "unpacked"
        with zipfile.ZipFile(bundle_zip, "r") as zf:
            zf.extractall(unpack_dir)

        wiped_env = {
            "SystemRoot": os.environ.get("SystemRoot", r"C:\Windows"),
            "PATH": os.path.dirname(sys.executable),
            "PYTHONDONTWRITEBYTECODE": "1",
            "TREFLE_API_TOKEN": "${user_config.trefle_api_token}",
        }
        for lib_key in ("LD_LIBRARY_PATH", "DYLD_LIBRARY_PATH"):
            if lib_key in os.environ:
                wiped_env[lib_key] = os.environ[lib_key]
        req_lines = (
            "\n".join(
                [
                    json.dumps(
                        {
                            "jsonrpc": "2.0",
                            "id": 1,
                            "method": "initialize",
                            "params": {
                                "protocolVersion": "2025-03-26",
                                "capabilities": {},
                                "clientInfo": {"name": "claude-desktop", "version": "1.0"},
                            },
                        }
                    ),
                    json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}),
                    json.dumps({"jsonrpc": "2.0", "id": 3, "method": "prompts/list", "params": {}}),
                    json.dumps(
                        {
                            "jsonrpc": "2.0",
                            "id": 4,
                            "method": "prompts/get",
                            "params": {"name": "find-climate-adapted-species", "arguments": {"zone": "fra"}},
                        }
                    ),
                ]
            )
            + "\n"
        )
        # Verify manifest args (-B) and measure zero-package (-S -B) boot latency < 150ms
        proc_manifest = subprocess.run(
            [sys.executable, "-B", str(unpack_dir / "trefle_mcp_launcher.py")],
            input=req_lines,
            text=True,
            capture_output=True,
            cwd=tempfile.gettempdir(),
            env=wiped_env,
            timeout=10,
        )
        assert proc_manifest.returncode == 0, proc_manifest.stderr
        best_ms = 9999.0
        proc = proc_manifest
        for _ in range(3):
            t0 = time.perf_counter()
            proc = subprocess.run(
                [sys.executable, "-S", "-B", str(unpack_dir / "trefle_mcp_launcher.py")],
                input=req_lines,
                text=True,
                capture_output=True,
                cwd=tempfile.gettempdir(),
                env=wiped_env,
                timeout=10,
            )
            best_ms = min(best_ms, (time.perf_counter() - t0) * 1000.0)
        assert proc.returncode == 0, proc.stderr
        assert best_ms < 150.0, f"Boot exceeded 150ms: {best_ms:.2f}ms"
        frames = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
        assert len(frames) == 4
        assert frames[0]["result"]["serverInfo"]["version"] == "0.1.2"
        assert len(frames[1]["result"]["tools"]) == 4
        assert len(frames[2]["result"]["prompts"]) == 2
        assert "fra" in frames[3]["result"]["messages"][0]["content"]["text"]
    finally:
        shutil.rmtree(ext_base, ignore_errors=True)
