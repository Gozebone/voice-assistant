# research-mcp

Self-hosted, model-agnostic research service exposing both MCP tools and HTTP
endpoints for a Deep Research-like workflow and a Consensus-like academic
evidence workflow.

## Features

- **Web research**: SearXNG if `SEARXNG_URL` is configured, with a
  DuckDuckGo HTML fallback. Fetches and cleans pages with SSRF protection against
  localhost/private network targets.
- **Scholarly search**: OpenAlex, Semantic Scholar, Crossref, Europe PMC and
  arXiv, with DOI/title deduplication, study-design heuristics and ranking.
- **Synthesis**: OpenAI-compatible chat completion endpoint (Open WebUI,
  OpenRouter, DeepSeek, Ollama/vLLM, etc.) with fallback model support.
- **Citation checks**: verifies `[n]` markers against the numbered source list.
- **Evidence table**: Markdown table with year, study, design, finding,
  citations and DOI/link for a research question.
- **Async jobs**: start a research job, poll status and retrieve the report.

## Model configuration

`LLM_BASE_URL`, `LLM_API_KEY`, `LLM_MODEL` configure the model. If omitted,
the service falls back to:

- `OWUI_BASE + "/api"` (Open WebUI OpenAI-compatible API)
- `OWUI_API_KEY`
- `FORCE_MODEL` / `ALIAS_MODEL`

Any OpenAI-compatible endpoint works, including self-hosted models.

## MCP tools

- `run_research(question, mode="web|academic|both", max_sources=8)` — bounded
  synchronous research with a cited Markdown report.
- `start_research(...)` — background job; returns job id.
- `get_research_status(job_id)` / `get_research_report(job_id)` — job polling
  and result retrieval.
- `academic_search(query, limit)` — scholarly search only.
- `consensus_evidence(question, limit)` — evidence table for a question.
- `verify_citations(report, sources_json)` — deterministic citation check.

## HTTP API

All routes except `GET /health` require `Authorization: Bearer
$RESEARCH_MCP_API_KEY`.

- `GET /health`
- `POST /research/run` — `{question, mode, max_sources}`
- `POST /research/jobs` — start async job (202)
- `GET /research/jobs/{id}` — job status
- `GET /research/jobs/{id}/report` — report JSON or `?format=markdown`
- `POST /papers/search` — `{query, limit}`
- `POST /evidence` — `{question, limit}`

## Notes

- SearXNG/DuckDuckGo and scholarly APIs send queries to external services. Use
  `web` search only when that is acceptable; disable providers via
  `ACADEMIC_PROVIDERS` to reduce outbound requests.
- Open-access metadata/abstracts are used by academic connectors; PDFs are
  linked but not bulk-downloaded by default.
- Model output can be wrong; use the evidence table, citation check and source
  links as verification aids, not as a substitute for reading key papers.
