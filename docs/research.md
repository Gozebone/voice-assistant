# Self-hosted research

`research-mcp` adds a self-hosted, model-agnostic research layer to Open WebUI.

## Modes

- `web` — query SearXNG (or DuckDuckGo fallback), read pages, synthesize a
  cited report.
- `academic` — query OpenAlex, Semantic Scholar, Crossref, Europe PMC and arXiv,
  deduplicate/rank studies and synthesize an evidence-oriented report.
- `both` — combine scholarly evidence with web context.

## Flow

1. Planner asks the configured LLM for 2–4 search queries.
2. Web and/or scholarly connectors collect sources.
3. Web pages are fetched and cleaned; academic metadata/abstracts are merged.
4. The LLM writes a Markdown report using only numbered sources `[n]`.
5. `verify_citations` checks markers against the source list.
6. Results can be retrieved synchronously or as an async job.

## Open WebUI integration

Deploy `research-mcp` alongside Open WebUI and register its MCP URL
(`http://research-mcp:8600/mcp`) as an MCP tool server with the same Bearer key
as `RESEARCH_MCP_API_KEY`. Add `server:mcp:research` to `TOOL_IDS` in
`ha-bridge` if the voice assistant should also be able to call it.

For a separate research workspace, use the HTTP API or a small UI calling
`POST /research/jobs` and polling `GET /research/jobs/{id}`.

## Model choice

Set `LLM_BASE_URL`, `LLM_API_KEY`, `LLM_MODEL` to any OpenAI-compatible
endpoint. If omitted, the service uses `OWUI_BASE + /api`, `OWUI_API_KEY` and
`FORCE_MODEL`/`ALIAS_MODEL`. Tools work without model access but only produce an
extractive fallback report when no LLM is configured.
