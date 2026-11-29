"""Deterministic offline provider.

This is NOT an LLM and must never be presented as one. It exists so that the
pipeline, CLI and tests can run without any API key or network access. Answers
are built from the supplied context and labelled accordingly.
"""

from __future__ import annotations

import re
from collections.abc import Iterator

from ...util import estimate_tokens
from ..base import ChatMessage, LLMProvider, LLMResult, TokenUsage


class OfflineLLM(LLMProvider):
    name = "offline"
    is_remote = False

    def __init__(self, model: str | None = "offline-extractive", **_: object):
        super().__init__(model=model, timeout=0, max_retries=0)

    def _answer(self, messages: list[ChatMessage]) -> str:
        user = next((m.content for m in reversed(messages) if m.role == "user"), "")
        blocks = re.split(r"\n(?=\[S\d+\])", user)
        excerpts = [block.strip() for block in blocks if block.strip().startswith("[S")]
        lines = [
            "**Offline-Modus** – es ist kein LLM-Provider konfiguriert. Die folgende Antwort ist "
            "eine rein extraktive Zusammenstellung der abgerufenen Quellen, keine KI-Analyse.",
        ]
        if excerpts:
            lines.append("")
            lines.append("Abgerufene Auszüge:")
            for excerpt in excerpts[:5]:
                lines.append("")
                lines.append(excerpt[:1200])
        else:
            lines.append("")
            lines.append("Keine Quellen im Kontext gefunden.")
            lines.append("Konfigurieren Sie LLM_PROVIDER/LLM_BASE_URL/LLM_MODEL/LLM_API_KEY für echte Antworten.")
        return "\n".join(lines)

    def complete(self, messages: list[ChatMessage], **_: object) -> LLMResult:
        text = self._answer(messages)
        prompt_tokens = sum(estimate_tokens(m.content) for m in messages)
        completion = estimate_tokens(text)
        usage = TokenUsage(
            prompt_tokens=prompt_tokens,
            completion_tokens=completion,
            total_tokens=prompt_tokens + completion,
        )
        self.last_usage = usage
        return LLMResult(text=text, provider=self.name, model=self.model, usage=usage, cost_usd=0.0)

    def stream(self, messages: list[ChatMessage], **options) -> Iterator[str]:
        text = self._answer(messages)
        step = 120
        for start in range(0, len(text), step):
            yield text[start : start + step]
