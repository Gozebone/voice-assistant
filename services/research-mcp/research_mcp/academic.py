"""Open scholarly search connectors and evidence helpers."""

import asyncio
import math
import re
import xml.etree.ElementTree as ET
from datetime import datetime
from difflib import SequenceMatcher

import httpx

from .config import (
    ACADEMIC_PROVIDERS,
    CROSSREF_MAILTO,
    OPENALEX_MAILTO,
    SEARCH_TIMEOUT,
    SEMANTIC_SCHOLAR_API_KEY,
    USER_AGENT,
)
from .models import Source
from .web import strip_html

STOPWORDS = {
    "the", "and", "for", "with", "that", "this", "from", "into", "about",
    "what", "which", "when", "where", "how", "does", "can", "are", "was",
    "were", "will", "would", "could", "should", "have", "has", "had",
    "как", "что", "чем", "для", "при", "или", "если", "это", "есть",
    "было", "были", "может", "можно", "исследования", "исследование",
}


def _clean(value: str) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def _year(value) -> int | None:
    if isinstance(value, int):
        return value
    match = re.search(r"(19|20)\d{2}", str(value or ""))
    return int(match.group(0)) if match else None


def _doi_url(doi: str) -> str:
    doi = (doi or "").strip()
    if not doi:
        return ""
    doi = re.sub(r"^https?://(dx\.)?doi\.org/", "", doi, flags=re.IGNORECASE)
    return f"https://doi.org/{doi}"


def normalize_doi(value: str) -> str:
    value = (value or "").strip().lower()
    value = re.sub(r"^https?://(dx\.)?doi\.org/", "", value)
    return value.strip()


def reconstruct_openalex_abstract(inverted: dict | None) -> str:
    if not isinstance(inverted, dict):
        return ""
    positions = []
    for word, offsets in inverted.items():
        for offset in offsets or []:
            if isinstance(offset, int):
                positions.append((offset, word))
    positions.sort()
    return _clean(" ".join(word for _, word in positions))


def normalize_openalex(work: dict) -> Source:
    authors = []
    for auth in work.get("authorships") or []:
        author = auth.get("author") if isinstance(auth, dict) else None
        name = author.get("display_name") if isinstance(author, dict) else ""
        if name:
            authors.append(name)
    venue = (((work.get("primary_location") or {}).get("source") or {}).get("display_name") or "")
    doi = normalize_doi(work.get("doi") or "")
    open_access = work.get("open_access") or {}
    best_oa = work.get("best_oa_location") or {}
    pdf_url = str(best_oa.get("pdf_url") or open_access.get("oa_url") or "")
    return Source(
        title=_clean(work.get("title") or work.get("display_name") or ""),
        url=_doi_url(doi) or str(work.get("id") or ""),
        provider="openalex",
        kind="academic",
        authors=authors,
        year=_year(work.get("publication_year")),
        venue=_clean(venue),
        doi=doi,
        citation_count=int(work.get("cited_by_count") or 0),
        abstract=reconstruct_openalex_abstract(work.get("abstract_inverted_index")),
        pdf_url=pdf_url,
        meta={"type": work.get("type") or ""},
    )


def normalize_semantic_scholar(item: dict) -> Source:
    authors = [
        str(a.get("name") or "")
        for a in (item.get("authors") or [])
        if isinstance(a, dict) and a.get("name")
    ]
    external = item.get("externalIds") or {}
    doi = normalize_doi(external.get("DOI") or "")
    pdf_url = ((item.get("openAccessPdf") or {}).get("url") or "")
    return Source(
        title=_clean(item.get("title") or ""),
        url=_doi_url(doi) or str(item.get("url") or ""),
        provider="semantic_scholar",
        kind="academic",
        authors=authors,
        year=_year(item.get("year")),
        venue=_clean(item.get("venue") or ""),
        doi=doi,
        citation_count=int(item.get("citationCount") or 0),
        abstract=_clean(item.get("abstract") or ""),
        pdf_url=str(pdf_url),
        meta={
            "publication_types": item.get("publicationTypes") or [],
            "pmid": external.get("PubMed") or "",
        },
    )


def normalize_crossref(item: dict) -> Source:
    titles = item.get("title") or []
    title = titles[0] if isinstance(titles, list) and titles else str(item.get("title") or "")
    author_names = []
    for author in item.get("author") or []:
        if not isinstance(author, dict):
            continue
        name = " ".join(
            part for part in (author.get("given"), author.get("family")) if part
        ).strip()
        if not name and author.get("name"):
            name = str(author.get("name"))
        if name:
            author_names.append(name)
    year = None
    for key in ("published-print", "published-online", "issued", "created"):
        parts = ((item.get(key) or {}).get("date-parts") or [])
        if parts and parts[0]:
            year = _year(parts[0][0])
            if year:
                break
    containers = item.get("container-title") or []
    venue = containers[0] if isinstance(containers, list) and containers else ""
    doi = normalize_doi(item.get("DOI") or "")
    return Source(
        title=_clean(title),
        url=_doi_url(doi) or str(item.get("URL") or ""),
        provider="crossref",
        kind="academic",
        authors=author_names,
        year=year,
        venue=_clean(venue),
        doi=doi,
        citation_count=int(item.get("is-referenced-by-count") or 0),
        abstract=strip_html(item.get("abstract") or ""),
        meta={"type": item.get("type") or ""},
    )


def normalize_europepmc(item: dict) -> Source:
    source_id = str(item.get("id") or "")
    source_db = str(item.get("source") or "")
    url = ""
    if item.get("doi"):
        url = _doi_url(str(item.get("doi")))
    if not url and source_db and source_id:
        url = f"https://europepmc.org/article/{source_db}/{source_id}"
    authors = [a.strip() for a in str(item.get("authorString") or "").split(",") if a.strip()]
    types = item.get("pubTypeList") or {}
    pub_types = types.get("pubType") if isinstance(types, dict) else []
    return Source(
        title=_clean(strip_html(str(item.get("title") or ""))),
        url=url,
        provider="europe_pmc",
        kind="academic",
        authors=authors,
        year=_year(item.get("pubYear")),
        venue=_clean(item.get("journalTitle") or item.get("bookOrReportDetails") or ""),
        doi=normalize_doi(str(item.get("doi") or "")),
        citation_count=int(item.get("citedByCount") or 0),
        abstract=_clean(strip_html(str(item.get("abstractText") or ""))),
        meta={
            "pmid": item.get("pmid") or "",
            "pmcid": item.get("pmcid") or "",
            "publication_types": pub_types if isinstance(pub_types, list) else [],
            "source": source_db,
            "source_id": source_id,
        },
    )


def parse_arxiv_xml(body: str) -> list[Source]:
    out: list[Source] = []
    try:
        root = ET.fromstring(body)
    except ET.ParseError:
        return out
    atom = "{http://www.w3.org/2005/Atom}"
    for entry in root.findall(f"{atom}entry"):
        title = _clean(entry.findtext(f"{atom}title") or "")
        summary = _clean(entry.findtext(f"{atom}summary") or "")
        published = entry.findtext(f"{atom}published") or ""
        url = _clean(entry.findtext(f"{atom}id") or "")
        authors = [
            _clean(a.findtext(f"{atom}name") or "")
            for a in entry.findall(f"{atom}author")
        ]
        pdf_url = ""
        for link in entry.findall(f"{atom}link"):
            if (link.get("title") or "").lower() == "pdf":
                pdf_url = link.get("href") or ""
        doi = ""
        for child in entry.findall("{http://arxiv.org/schemas/atom}doi"):
            doi = normalize_doi(child.text or "")
        out.append(
            Source(
                title=title,
                url=_doi_url(doi) or url,
                provider="arxiv",
                kind="academic",
                authors=[a for a in authors if a],
                year=_year(published),
                venue="arXiv",
                doi=doi,
                abstract=summary,
                pdf_url=pdf_url,
                meta={"published": published},
            )
        )
    return out


async def search_openalex(client: httpx.AsyncClient, query: str, limit: int) -> list[Source]:
    params = {
        "search": query,
        "per-page": min(max(limit, 1), 25),
        "sort": "relevance_score:desc",
    }
    if OPENALEX_MAILTO:
        params["mailto"] = OPENALEX_MAILTO
    response = await client.get("https://api.openalex.org/works", params=params)
    response.raise_for_status()
    return [
        normalize_openalex(item)
        for item in ((response.json() or {}).get("results") or [])
        if isinstance(item, dict)
    ]


async def search_semantic_scholar(
    client: httpx.AsyncClient, query: str, limit: int
) -> list[Source]:
    params = {
        "query": query,
        "limit": min(max(limit, 1), 20),
        "fields": (
            "title,abstract,year,authors,venue,externalIds,url,"
            "citationCount,openAccessPdf,publicationTypes"
        ),
    }
    headers = {}
    if SEMANTIC_SCHOLAR_API_KEY:
        headers["x-api-key"] = SEMANTIC_SCHOLAR_API_KEY
    response = await client.get(
        "https://api.semanticscholar.org/graph/v1/paper/search",
        params=params,
        headers=headers,
    )
    response.raise_for_status()
    return [
        normalize_semantic_scholar(item)
        for item in ((response.json() or {}).get("data") or [])
        if isinstance(item, dict)
    ]


async def search_crossref(client: httpx.AsyncClient, query: str, limit: int) -> list[Source]:
    params = {"query": query, "rows": min(max(limit, 1), 25)}
    if CROSSREF_MAILTO:
        params["mailto"] = CROSSREF_MAILTO
    response = await client.get("https://api.crossref.org/works", params=params)
    response.raise_for_status()
    message = (response.json() or {}).get("message") or {}
    return [
        normalize_crossref(item)
        for item in (message.get("items") or [])
        if isinstance(item, dict)
    ]


async def search_europe_pmc(
    client: httpx.AsyncClient, query: str, limit: int
) -> list[Source]:
    params = {
        "query": query,
        "format": "json",
        "pageSize": min(max(limit, 1), 25),
        "resultType": "core",
    }
    response = await client.get(
        "https://www.ebi.ac.uk/europepmc/webservices/rest/search",
        params=params,
    )
    response.raise_for_status()
    result = ((response.json() or {}).get("resultList") or {}).get("result") or []
    return [
        normalize_europepmc(item)
        for item in result
        if isinstance(item, dict)
    ]


async def search_arxiv(client: httpx.AsyncClient, query: str, limit: int) -> list[Source]:
    params = {
        "search_query": f'all:"{query}"',
        "start": 0,
        "max_results": min(max(limit, 1), 25),
    }
    response = await client.get("https://export.arxiv.org/api/query", params=params)
    response.raise_for_status()
    return parse_arxiv_xml(response.text)


PROVIDER_FUNCTIONS = {
    "openalex": search_openalex,
    "semantic_scholar": search_semantic_scholar,
    "crossref": search_crossref,
    "europe_pmc": search_europe_pmc,
    "arxiv": search_arxiv,
}


def _title_key(title: str) -> str:
    return re.sub(r"[^a-zа-я0-9]+", " ", (title or "").casefold()).strip()


def _same_title(left: str, right: str) -> bool:
    if not left or not right:
        return False
    if left == right:
        return True
    if min(len(left), len(right)) < 12:
        return False
    return SequenceMatcher(None, left, right).ratio() >= 0.94


def merge_record(existing: Source, incoming: Source) -> Source:
    existing.authors = existing.authors or incoming.authors
    existing.year = existing.year or incoming.year
    existing.venue = existing.venue or incoming.venue
    existing.doi = existing.doi or incoming.doi
    existing.url = existing.url or incoming.url
    existing.abstract = existing.abstract or incoming.abstract
    existing.pdf_url = existing.pdf_url or incoming.pdf_url
    existing.citation_count = max(existing.citation_count, incoming.citation_count)
    existing.provider = ",".join(
        sorted(set(filter(None, [*existing.provider.split(","), incoming.provider])))
    )
    if incoming.title and len(incoming.title) > len(existing.title):
        existing.title = incoming.title
    return existing


def dedupe_sources(items: list[Source]) -> list[Source]:
    out: list[Source] = []
    seen_dois: dict[str, Source] = {}
    for item in items:
        if not item.title:
            continue
        doi_key = normalize_doi(item.doi)
        if doi_key and doi_key in seen_dois:
            merge_record(seen_dois[doi_key], item)
            continue
        title_key = _title_key(item.title)
        match = None
        for existing in out:
            if not existing.kind == item.kind:
                continue
            if _same_title(_title_key(existing.title), title_key):
                match = existing
                break
        if match is not None:
            merge_record(match, item)
            continue
        out.append(item)
        if doi_key:
            seen_dois[doi_key] = item
    return out


def study_design(title: str, abstract: str = "") -> str:
    text = f"{title or ''} {abstract or ''}".casefold()
    if re.search(r"systematic review|meta[- ]analysis|мета[- ]анализ|систематическ", text):
        return "Systematic review / meta-analysis"
    if re.search(r"randomi[sz]ed|randomi[sz]ed controlled|\brct\b|рандомизир", text):
        return "Randomized controlled trial"
    if re.search(r"\bcohort\b|когорт", text):
        return "Cohort study"
    if re.search(r"case[- ]control|случай[- ]контроль", text):
        return "Case-control study"
    if re.search(r"cross[- ]sectional|поперечн", text):
        return "Cross-sectional study"
    if re.search(r"case report|case series|клинический случай", text):
        return "Case report / series"
    if re.search(r"\breview\b|обзор", text):
        return "Review"
    return "Other / unspecified"


def finding_excerpt(source: Source, max_chars: int = 300) -> str:
    text = _clean(source.abstract or source.snippet or source.content or "")
    if not text:
        return ""
    sentences = re.split(r"(?<=[.!?])\s+", text)
    excerpt = " ".join(sentences[:2]).strip()
    if len(excerpt) > max_chars:
        excerpt = excerpt[:max_chars].rstrip() + "…"
    return excerpt


def _tokens(text: str) -> set[str]:
    return {
        token
        for token in re.findall(r"[a-zа-я0-9]+", (text or "").casefold().replace("ё", "е"))
        if len(token) >= 3 and token not in STOPWORDS
    }


def rank_academic(sources: list[Source], question: str, limit: int) -> list[Source]:
    q_tokens = _tokens(question)
    current_year = datetime.now().year

    def score(source: Source) -> float:
        hay = _tokens(" ".join([source.title, source.abstract, source.venue]))
        overlap = len(q_tokens & hay) / max(1, len(q_tokens)) if q_tokens else 0.0
        citation_bonus = math.log1p(max(0, source.citation_count)) * 0.25
        year_bonus = 0.0
        if source.year:
            year_bonus = max(0.0, 1.0 - (current_year - source.year) / 25.0) * 0.35
        design_bonus = 0.0
        if source.study_design.startswith(("Systematic", "Randomized")):
            design_bonus = 0.25
        return overlap * 1.5 + citation_bonus + year_bonus + design_bonus

    for source in sources:
        if not source.study_design:
            source.study_design = study_design(source.title, source.abstract)
    ranked = sorted(sources, key=score, reverse=True)
    return ranked[: max(1, limit)]


async def search_academic(
    query: str,
    limit: int = 8,
    providers: list[str] | None = None,
) -> tuple[list[Source], list[str]]:
    query = (query or "").strip()
    if not query:
        return [], []
    selected = providers if providers is not None else ACADEMIC_PROVIDERS
    functions = [
        (name, PROVIDER_FUNCTIONS[name])
        for name in selected
        if name in PROVIDER_FUNCTIONS
    ]
    if not functions:
        return [], ["no academic providers enabled"]
    errors: list[str] = []
    per_provider = max(3, min(limit, 10))
    headers = {"User-Agent": USER_AGENT}
    async with httpx.AsyncClient(
        timeout=SEARCH_TIMEOUT, follow_redirects=True, headers=headers
    ) as client:
        results = await asyncio.gather(
            *[fn(client, query, per_provider) for _, fn in functions],
            return_exceptions=True,
        )
    items: list[Source] = []
    for (name, _), result in zip(functions, results):
        if isinstance(result, Exception):
            errors.append(f"{name}: {result}")
            continue
        items.extend(result)
    merged = dedupe_sources(items)
    return merged, errors


async def paper_search(
    query: str, limit: int = 8
) -> dict:
    merged, errors = await search_academic(query, limit=limit)
    ranked = rank_academic(merged, query, limit)
    return {
        "status": "ok" if ranked else "error",
        "query": query,
        "count": len(ranked),
        "papers": [source.to_dict() for source in ranked],
        "errors": errors,
    }


async def evidence_table(query: str, limit: int = 8) -> dict:
    merged, errors = await search_academic(query, limit=max(limit * 2, 10))
    ranked = rank_academic(merged, query, limit)
    rows = []
    for index, source in enumerate(ranked, 1):
        source.study_design = source.study_design or study_design(
            source.title, source.abstract
        )
        rows.append(
            {
                "index": index,
                "title": source.title,
                "authors": source.authors[:5],
                "year": source.year,
                "venue": source.venue,
                "study_design": source.study_design,
                "finding": finding_excerpt(source),
                "citation_count": source.citation_count,
                "doi": source.doi,
                "url": source.url,
                "provider": source.provider,
            }
        )
    lines = [
        "| # | Year | Study | Design | Key finding | Citations | Link |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for row in rows:
        title = (row["title"] or "").replace("|", "\\|")
        finding = (row["finding"] or "").replace("|", "\\|")
        venue = (row["venue"] or "").replace("|", "\\|")
        link = row["url"] or (f"https://doi.org/{row['doi']}" if row["doi"] else "")
        lines.append(
            "| {i} | {year} | {title}{venue} | {design} | {finding} | {cit} | {link} |".format(
                i=row["index"],
                year=row["year"] or "",
                title=title,
                venue=f" ({venue})" if venue else "",
                design=row["study_design"],
                finding=finding,
                cit=row["citation_count"],
                link=link,
            )
        )
    return {
        "status": "ok" if rows else "error",
        "query": query,
        "count": len(rows),
        "rows": rows,
        "markdown": "\n".join(lines),
        "errors": errors,
    }
