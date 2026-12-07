# trefle-mcp

[![Official MCP Registry](https://img.shields.io/badge/MCP_Registry-io.github.khoap1220--hue%2Ftrefle--mcp-0f766e?logo=anthropic&logoColor=white)](https://registry.modelcontextprotocol.io/v0.1/servers/io.github.khoap1220-hue%2Ftrefle-mcp/versions/latest)
[![khoap1220-hue/trefle-mcp MCP server](https://glama.ai/mcp/servers/khoap1220-hue/trefle-mcp/badges/score.svg)](https://glama.ai/mcp/servers/@khoap1220-hue/trefle-mcp)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![MCP Guard: Verified](https://img.shields.io/badge/MCP_Guard-Verified-00c853?logo=shield&logoColor=white)](https://github.com/khoap1220-hue/mcp-tool-guard)
[![MCPRush Grade-A](https://img.shields.io/badge/MCPRush-Grade--A%20Profile-2563eb)](https://mcprush.com/khoap1220-hue)

> 🛡️ **Security Audited by [mcp-tool-guard](https://github.com/khoap1220-hue/mcp-tool-guard)** — scan your own Claude Code / Cursor / MCP configs offline in 1 second.

A small, read-only [Model Context Protocol](https://modelcontextprotocol.io) server for the public
[Trefle](https://trefle.io) botanical REST API, built as a concrete answer to
[treflehq/trefle-api#225](https://github.com/treflehq/trefle-api/issues/225) ("Official MCP server exposing
Trefle search and species data").

It is a clean-room implementation: written from the public API contract (routes, query keys, error
envelope) and not derived from Trefle's source code. Not affiliated with or endorsed by Trefle.

## Tools

| Tool | Trefle endpoint | Notes |
| --- | --- | --- |
| `search_species(q, filters?, ranges?, page, limit)` | `GET /api/v1/species/search` | full-text search, optional `filter[...]` / `range[...]` |
| `get_species(id_or_slug)` | `GET /api/v1/species/{id}` | full species card |
| `list_plants(filters?, ranges?, page, limit)` | `GET /api/v1/plants` | "plants by growing conditions" |
| `species_in_distribution(zone, establishment?, page, limit)` | `GET /api/v1/distributions/{zone}/species` | `native` / `introduced` filter |

These are the four endpoints proposed in the issue (search, species show, plants list with filters,
distributions).

## Design decisions (the open questions in #225)

- **Transport:** stdio. Each user brings their own token, so there is no hosted state or shared quota.
  A Streamable HTTP mode is a small follow-up if Trefle wants a hosted endpoint.
- **Auth:** `TREFLE_TOKEN` env var only. Sent as `Authorization: Bearer`, never as `?token=`, so it does
  not leak into URLs, logs or tool output. The server fails fast with a clear message if it is missing.
- **Context budget:** list results are trimmed to id/slug/names/family/genus/year/image and `limit` is capped
  at 50 per call; `has_next_page` and `total` tell the agent whether to paginate.
- **Validation:** unknown `filter`/`range` keys are rejected locally (same allow-list as the API) before
  any request, so the agent gets an actionable error without spending a request.
- **Errors:** Trefle's `{error, code, message, details}` envelope is returned to the agent as structured JSON
  instead of a stack trace.
- **Repo placement:** works as a standalone package (`treflehq/trefle-mcp`) or as a folder in the main repo.

## 1-Click Client Configuration & Quickstart

- **1-Click Claude Desktop Bundle (`.mcpb`):** Download [`trefle-mcp.mcpb`](https://github.com/khoap1220-hue/trefle-mcp/releases/latest/download/trefle-mcp.mcpb) and open it in Claude Desktop.
- **Zero-Clone `uvx` Config (Claude Desktop / Cursor / VS Code):**

```json
{
  "mcpServers": {
    "trefle": {
      "command": "uvx",
      "args": [
        "--from",
        "https://github.com/khoap1220-hue/trefle-mcp/releases/latest/download/trefle_mcp-0.1.2-py3-none-any.whl",
        "trefle-mcp"
      ],
      "env": {
        "TREFLE_TOKEN": "your-trefle-token"
      }
    }
  }
}
```

### Local Source Install

```bash
pip install -e ".[test]"
export TREFLE_TOKEN=...            # from your trefle.io account
python -m trefle_mcp.server        # stdio
```

## Tests

Fully offline: HTTP is mocked with `respx`, and one test spawns the real stdio server and runs the MCP
handshake + `tools/list` against it. No token or network needed.

```bash
PYTHONDONTWRITEBYTECODE=1 python -B -m pytest -q
```

## Roadmap (Planned Next Phases)

Retry with `Retry-After` on 429/5xx, `lang` parameter for localized common names, `species/{id}/facts` provenance tool, and remote Streamable HTTP transport.

## License

MIT

---

## Custom Enterprise MCP & Webhook Engineering
Need a production-hardened MCP server (OAuth 2.1, tenant scoping, annotation mutation guards, Official Registry `server.json` + Glama Grade-A) or replay-safe Stripe/HubSpot/n8n webhook integration?
- **48h Fixed Starter Slice:** $145 via 0%-fee [Contra Escrow](https://contra.com/khoa_phan_abmwtndn) (100% async — written spec, tested GitHub PR & 2-min walkthrough)
- **Portfolio & Services:** [khoaphan.dev/services](https://khoaphan.dev/services/?ref=mcp-readme)

---

## Related Open-Source MCP & A2A Security Suite

| Project | Focus & Verification |
| :--- | :--- |
| [**`mcp-tool-guard` & `a2a-card-guard`**](https://github.com/khoap1220-hue/mcp-tool-guard) | Zero-dep MCP & A2A v1.0 security guard, 11-CVE multi-lang SCA, RFC 8785 JCS/JWKS verifier & GitHub Action (*Featured in `awesome-a2a`*) |
| [**`caido-mcp`**](https://github.com/khoap1220-hue/caido-mcp) · [**`anythingllm-mcp`**](https://github.com/khoap1220-hue/anythingllm-mcp) | Official Anthropic MCP Registry servers for Caido AppSec HTTPQL traffic/findings & AnythingLLM RAG workspaces with fail-closed ACLs |
| [**`blender-mcp-suite`**](https://github.com/khoap1220-hue/blender-mcp-suite) · [**`shopnex-mcp`**](https://github.com/khoap1220-hue/shopnex-mcp) | Official Anthropic MCP Registry servers for 21-tool Blender 4.1+ 3D automation (zero-zombie Job Objects) & ShopNex e-commerce operations |
| [**`wakatime-mcp`**](https://github.com/khoap1220-hue/wakatime-mcp) · [**`trefle-mcp`**](https://github.com/khoap1220-hue/trefle-mcp) | Read-only Official Anthropic MCP Registry servers for WakaTime developer productivity telemetry & Trefle botanical species data |
| [**`khoaphan.dev`**](https://khoaphan.dev/?ref=gh-trefle-mcp) | Architecture notes, live Ed25519-signed A2A `v1.0.1` node & custom MCP engineering sprints (`100%` written async, zero live meetings) |
