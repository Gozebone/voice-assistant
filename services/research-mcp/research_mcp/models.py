"""Shared data model for research sources and reports."""

from dataclasses import asdict, dataclass, field


@dataclass
class Source:
    title: str
    url: str = ""
    snippet: str = ""
    content: str = ""
    provider: str = ""
    kind: str = "web"
    authors: list[str] = field(default_factory=list)
    year: int | None = None
    venue: str = ""
    doi: str = ""
    citation_count: int = 0
    study_design: str = ""
    abstract: str = ""
    pdf_url: str = ""
    meta: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "Source":
        allowed = {f for f in cls.__dataclass_fields__}
        return cls(**{k: data[k] for k in data if k in allowed})

    def excerpt(self, max_chars: int = 900) -> str:
        text = (self.content or self.abstract or self.snippet or "").strip()
        if len(text) <= max_chars:
            return text
        return text[:max_chars].rstrip() + "…"
