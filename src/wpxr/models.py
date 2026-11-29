"""Domain models shared by collectors, ingestion, storage and retrieval."""

from __future__ import annotations

from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class RightsStatus(StrEnum):
    OFFICIAL_WORK = "official_work"
    OPEN_LICENSE = "open_license"
    PUBLIC_DOMAIN = "public_domain"
    LICENSED = "licensed"
    USER_DECLARED = "user_declared"
    UNKNOWN = "unknown"


class DocumentType(StrEnum):
    LAW = "law"
    EXAM_QUESTION = "exam_question"
    EXAM_SOLUTION = "exam_solution"
    AUDIT_STANDARD = "audit_standard"
    TEXTBOOK = "textbook"
    JUDGMENT = "judgment"
    ADMIN_GUIDANCE = "administrative_guidance"
    EU_REGULATION = "eu_regulation"
    CURRICULUM = "curriculum"
    INDEX = "index"
    OTHER = "other"


class StructureKind(StrEnum):
    DOCUMENT = "document"
    CHAPTER = "chapter"
    SECTION = "section"
    PARAGRAPH = "paragraph"
    ABSATZ = "absatz"
    QUESTION = "question"
    SUBQUESTION = "subquestion"
    PAGE = "page"
    BLOCK = "block"


MODULE_LABELS: dict[str, str] = {
    "1": "Wirtschaftliches Pruefungswesen, Unternehmensbewertung und Berufsrecht",
    "2": "Angewandte Betriebswirtschaftslehre und Volkswirtschaftslehre",
    "3": "Wirtschaftsrecht",
    "4": "Steuerrecht",
}


class Rights(BaseModel):
    model_config = ConfigDict(extra="allow")

    license: str = "unknown"
    rights_status: RightsStatus = RightsStatus.UNKNOWN
    redistribution_allowed: bool = False
    external_api_allowed: bool = False
    attribution_required: bool = False


class SourceEndpoint(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    url: str | None = None
    url_template: str | None = None
    format: str | None = None
    document_type: str | None = None
    headers: dict[str, str] = Field(default_factory=dict)
    verified: bool = False


class LawEntry(BaseModel):
    abbr: str
    slug: str | None = None
    title: str | None = None


class SourceSpec(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    name: str
    organization: str = ""
    homepage: str | None = None
    kind: str = "official"
    status: str = "needs_verification"
    verified_at: str | None = None
    license: str = "unknown"
    rights_status: RightsStatus = RightsStatus.UNKNOWN
    redistribution_allowed: bool = False
    external_api_allowed: bool = False
    allowed_hosts: list[str] = Field(default_factory=list)
    endpoints: list[SourceEndpoint] = Field(default_factory=list)
    laws: list[LawEntry] = Field(default_factory=list)
    acts: list[dict[str, Any]] = Field(default_factory=list)
    verification: list[dict[str, Any]] = Field(default_factory=list)
    notes: str | None = None


class DocumentRecord(BaseModel):
    """One harvested/imported document (metadata only; bytes live on disk)."""

    document_id: str
    title: str
    document_type: DocumentType = DocumentType.OTHER
    source_id: str = "unknown"
    source_url: str | None = None
    source_authority: str | None = None
    publisher: str | None = None
    language: str = "unknown"
    retrieved_at: str | None = None
    publication_date: str | None = None
    sha256: str
    local_path: str | None = None
    media_type: str | None = None
    license: str = "unknown"
    rights_status: RightsStatus = RightsStatus.UNKNOWN
    redistribution_allowed: bool = False
    external_api_allowed: bool = False
    law_name: str | None = None
    law_slug: str | None = None
    section: str | None = None
    version: str | None = None
    valid_from: str | None = None
    valid_to: str | None = None
    exam_year: int | None = None
    exam_session: str | None = None
    module: str | None = None
    page_count: int | None = None
    extra: dict[str, Any] = Field(default_factory=dict)


class Chunk(BaseModel):
    chunk_id: str
    document_id: str
    parent_chunk_id: str | None = None
    ordinal: int = 0
    text: str
    is_indexable: bool = True
    structural_path: str = ""
    structure_kind: StructureKind = StructureKind.BLOCK
    title: str | None = None
    language: str = "unknown"
    document_type: DocumentType = DocumentType.OTHER
    source_id: str = "unknown"
    source_authority: str | None = None
    source_url: str | None = None
    module: str | None = None
    exam_year: int | None = None
    exam_session: str | None = None
    question_number: str | None = None
    law_name: str | None = None
    section: str | None = None
    paragraph: str | None = None
    absatz: str | None = None
    page_start: int | None = None
    page_end: int | None = None
    valid_from: str | None = None
    valid_to: str | None = None
    version: str | None = None
    license: str = "unknown"
    rights_status: RightsStatus = RightsStatus.UNKNOWN
    redistribution_allowed: bool = False
    external_api_allowed: bool = False
    sha256: str = ""


class Citation(BaseModel):
    label: str
    title: str | None = None
    law_name: str | None = None
    section: str | None = None
    paragraph: str | None = None
    absatz: str | None = None
    satz: str | None = None
    nr: str | None = None
    page_start: int | None = None
    page_end: int | None = None
    document_id: str | None = None
    chunk_id: str | None = None
    source_url: str | None = None
    valid_from: str | None = None
    valid_to: str | None = None
    quote: str | None = None

    def format(self) -> str:
        parts = [self.law_name or self.title or "Quelle"]
        if self.section:
            parts.append(f"§ {self.section}" if not str(self.section).startswith("§") else str(self.section))
        if self.absatz:
            parts.append(f"Abs. {self.absatz}")
        if self.satz:
            parts.append(f"S. {self.satz}")
        if self.nr:
            parts.append(f"Nr. {self.nr}")
        if self.page_start:
            parts.append(f"S. {self.page_start}" if not self.section else f"PDF-S. {self.page_start}")
        label = " ".join(parts)
        if self.valid_from or self.valid_to:
            label += f" [Fassung {self.valid_from or '?'} – {self.valid_to or 'aktuell'}]"
        return label


class TokenUsage(BaseModel):
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0

    def add(self, other: TokenUsage) -> TokenUsage:
        return TokenUsage(
            prompt_tokens=self.prompt_tokens + other.prompt_tokens,
            completion_tokens=self.completion_tokens + other.completion_tokens,
            total_tokens=self.total_tokens + other.total_tokens,
        )


class RetrievedChunk(BaseModel):
    chunk: Chunk
    score: float = 0.0
    scores: dict[str, float] = Field(default_factory=dict)
    rerank_score: float | None = None


class Answer(BaseModel):
    question: str
    answer: str
    citations: list[Citation] = Field(default_factory=list)
    sources_markdown: str = ""
    warnings: list[str] = Field(default_factory=list)
    legal_date: str | None = None
    provider: str | None = None
    model: str | None = None
    usage: TokenUsage = Field(default_factory=TokenUsage)
    cost_usd: float | None = None
    context_chunk_ids: list[str] = Field(default_factory=list)
    query_subqueries: list[str] = Field(default_factory=list)
    external_api_used: bool = False


class CollectReport(BaseModel):
    source_id: str
    dry_run: bool = False
    discovered: int = 0
    downloaded: int = 0
    unchanged: int = 0
    skipped_policy: int = 0
    failed: int = 0
    bytes_total: int = 0
    errors: list[dict[str, Any]] = Field(default_factory=list)
    items: list[dict[str, Any]] = Field(default_factory=list)
