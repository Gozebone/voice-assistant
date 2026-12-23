import asyncio
import sys
from pathlib import Path

import pytest
from starlette.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.append(str(ROOT / "services" / "research-mcp"))

from research_mcp import academic, config, llm, orchestrator, server, web  # noqa: E402
from research_mcp.models import Source  # noqa: E402


def test_page_and_search_parsers():
    title, text = web.extract_page(
        "<html><head><title>Example</title><script>bad()</script></head>"
        "<body><h1>Hello</h1><p>World &amp; friends</p></body></html>"
    )
    assert title == "Example"
    assert "Hello" in text and "World & friends" in text
    assert "bad()" not in text

    searx = web.parse_searxng(
        {
            "results": [
                {
                    "title": "Result A",
                    "url": "https://example.org/a",
                    "content": "Snippet A",
                }
            ]
        },
        limit=3,
    )
    assert len(searx) == 1 and searx[0].url == "https://example.org/a"

    ddg_html = """
    <a rel="nofollow" class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.com%2Fpath">Title One</a>
    <a class="result__snippet" href="#">Snippet one</a>
    <a rel="nofollow" class="result__a" href="https://example.net/two">Title Two</a>
    <a class="result__snippet" href="#">Snippet two</a>
    """
    ddg = web.parse_ddg_html(ddg_html, limit=5)
    assert [x.url for x in ddg] == ["https://example.com/path", "https://example.net/two"]
    assert [x.title for x in ddg] == ["Title One", "Title Two"]
    assert ddg[0].snippet == "Snippet one"


def test_public_url_validation_blocks_local_and_bad_schemes(monkeypatch):
    monkeypatch.setattr(config, "ALLOW_PRIVATE_FETCH", False)
    monkeypatch.setattr(web, "ALLOW_PRIVATE_FETCH", False)
    with pytest.raises(ValueError):
        web.validate_public_url("file:///etc/passwd")
    with pytest.raises(ValueError):
        web.validate_public_url("http://127.0.0.1:8080/admin")
    with pytest.raises(ValueError):
        web.validate_public_url("http://localhost/health")


def test_academic_normalizers_and_dedupe():
    openalex = academic.normalize_openalex(
        {
            "title": "A study",
            "doi": "https://doi.org/10.1000/abc",
            "publication_year": 2024,
            "cited_by_count": 12,
            "authorships": [{"author": {"display_name": "A. Author"}}],
            "primary_location": {"source": {"display_name": "Journal"}},
            "abstract_inverted_index": {"Hello": [0], "world": [1]},
        }
    )
    assert openalex.doi == "10.1000/abc"
    assert openalex.abstract == "Hello world"
    assert academic.study_design(openalex.title, openalex.abstract) == "Other / unspecified"
    assert academic.study_design("A randomized controlled trial", "") == "Randomized controlled trial"

    crossref = academic.normalize_crossref(
        {
            "title": ["A study"],
            "DOI": "10.1000/abc",
            "author": [{"given": "B.", "family": "Author"}],
            "issued": {"date-parts": [[2023]]},
            "container-title": ["Journal"],
            "abstract": "<jats:p>Abstract text</jats:p>",
        }
    )
    merged = academic.dedupe_sources([openalex, crossref])
    assert len(merged) == 1
    assert merged[0].authors == ["A. Author"]
    assert merged[0].year == 2024

    arxiv = academic.parse_arxiv_xml(
        """<?xml version="1.0"?>
        <feed xmlns="http://www.w3.org/2005/Atom">
          <entry>
            <id>http://arxiv.org/abs/2401.00001v1</id>
            <title>Arxiv Paper</title>
            <summary>Summary text</summary>
            <published>2024-01-01T00:00:00Z</published>
            <author><name>Arxiv Author</name></author>
            <link title="pdf" href="http://arxiv.org/pdf/2401.00001"/>
          </entry>
        </feed>"""
    )
    assert len(arxiv) == 1
    assert arxiv[0].year == 2024
    assert arxiv[0].pdf_url.endswith("2401.00001")


def test_verify_citations_and_fallback_report():
    sources = [Source(title="Source one", url="https://example.org"), Source(title="Source two")]
    check = orchestrator.verify_citations("Claim [1] and [3].", sources)
    assert check["ok"] is False
    assert check["invalid_markers"] == [3]
    assert check["cited_sources"] == [1]
    assert check["uncited_sources"] == [2]

    report = orchestrator._fallback_report("Question?", sources, "both")
    assert "Question?" in report
    assert "Source one" in report


def test_run_research_with_mocked_sources(monkeypatch):
    web_source = Source(
        title="Web result",
        url="https://example.org/web",
        snippet="Web snippet",
        provider="duckduckgo",
    )
    academic_source = Source(
        title="Paper result",
        url="https://doi.org/10.1/xyz",
        provider="openalex",
        kind="academic",
        year=2024,
        abstract="Paper abstract with findings.",
    )

    async def fake_plan(question, mode):
        return ["query one"]

    async def fake_web_search(query, limit):
        return [web_source], []

    async def fake_read_sources(sources, max_pages):
        sources[0].content = "Full web page text"
        return []

    async def fake_academic_search(query, limit=8):
        return [academic_source], []

    async def fake_chat(messages, **kwargs):
        return "# Report\n\nFinding from web [1] and paper [2]."

    monkeypatch.setattr(llm, "plan_research_queries", fake_plan)
    monkeypatch.setattr(llm, "llm_configured", lambda: True)
    monkeypatch.setattr(llm, "chat_completion", fake_chat)
    monkeypatch.setattr(web, "search_web", fake_web_search)
    monkeypatch.setattr(web, "read_sources", fake_read_sources)
    monkeypatch.setattr(academic, "search_academic", fake_academic_search)

    result = asyncio.run(orchestrator.run_research("Does X work?", "both", max_sources=4))
    assert result["status"] == "ok"
    assert result["queries"] == ["query one"]
    assert len(result["sources"]) == 2
    assert result["verification"]["ok"] is True
    assert "Finding from web [1]" in result["report"]


def test_background_job_lifecycle(monkeypatch):
    async def fake_run(question, mode="both", max_sources=None, progress=None):
        if progress:
            progress("synthesizing", "Synthesizing")
        return {
            "status": "ok",
            "question": question,
            "mode": mode,
            "report": "# done",
            "sources": [],
            "verification": {"ok": True},
        }

    async def scenario():
        monkeypatch.setattr(orchestrator, "run_research", fake_run)
        job = orchestrator.start_job("Question?", mode="web", max_sources=3)
        await orchestrator.JOB_TASKS[job["id"]]
        status = orchestrator.public_job(orchestrator.get_job(job["id"]))
        return status, orchestrator.get_job(job["id"])

    status, job = asyncio.run(scenario())
    assert status["status"] == "done"
    assert status["report_ready"] is True
    assert job["report"] == "# done"


def test_config_validation_fails_closed():
    with pytest.raises(config.ConfigError):
        config.validate_config({})
    config.validate_config(
        {
            "RESEARCH_MCP_API_KEY": "real-secret",
            "LLM_BASE_URL": "https://llm.example/v1",
            "LLM_API_KEY": "llm-key",
        }
    )
    with pytest.raises(config.ConfigError):
        config.validate_config(
            {
                "RESEARCH_MCP_API_KEY": "change-me",
                "LLM_BASE_URL": "https://llm.example/v1",
                "LLM_API_KEY": "llm-key",
            }
        )


def test_mcp_auth_fails_closed(monkeypatch):
    client = TestClient(server.app)
    assert client.get("/health").status_code == 200

    monkeypatch.setattr(server, "API_KEY", "")
    assert client.post("/research/jobs", json={"question": "test"}).status_code == 503

    monkeypatch.setattr(server, "API_KEY", "test-secret")
    assert client.post("/research/jobs", json={"question": "test"}).status_code == 401
    assert client.post(
        "/research/jobs",
        json={"question": "test"},
        headers={"Authorization": "Bearer wrong"},
    ).status_code == 401
