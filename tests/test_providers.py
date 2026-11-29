"""Provider adapters (mocked HTTP, no network)."""

import json

import httpx
import pytest
import respx

from wpxr.providers.base import ChatMessage, ProviderError
from wpxr.providers.llm.anthropic import AnthropicLLM
from wpxr.providers.llm.gemini import GeminiLLM
from wpxr.providers.llm.openai_compatible import OpenAICompatibleEmbedding, OpenAICompatibleLLM
from wpxr.providers.reranker.rerankers import APIReranker, NoopReranker

CHAT_URL = "https://api.test/v1/chat/completions"


def _chat_payload(text="Hallo", usage=None):
    return {
        "model": "gpt-test",
        "choices": [{"message": {"content": text}, "finish_reason": "stop"}],
        "usage": usage or {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
    }


@respx.mock
def test_openai_compatible_complete():
    route = respx.post(CHAT_URL).mock(return_value=httpx.Response(200, json=_chat_payload()))
    llm = OpenAICompatibleLLM(
        "https://api.test/v1", "sk-secret", "gpt-test", cost_in_per_1m=1.0, cost_out_per_1m=2.0
    )
    result = llm.complete([ChatMessage("user", "Hallo")])
    assert result.text == "Hallo"
    assert result.usage.total_tokens == 15
    assert result.cost_usd == pytest.approx((10 / 1e6) * 1.0 + (5 / 1e6) * 2.0)
    request = route.calls[0].request
    assert request.headers["authorization"] == "Bearer sk-secret"
    body = json.loads(request.content)
    assert body["model"] == "gpt-test"
    assert body["stream"] is False


@respx.mock
def test_openai_compatible_streaming():
    chunks = [
        {"choices": [{"delta": {"content": "Hal"}}]},
        {"choices": [{"delta": {"content": "lo"}}]},
        {"choices": [], "usage": {"prompt_tokens": 3, "completion_tokens": 2, "total_tokens": 5}},
    ]
    body = "".join(f"data: {json.dumps(chunk)}\n\n" for chunk in chunks) + "data: [DONE]\n\n"
    respx.post(CHAT_URL).mock(
        return_value=httpx.Response(200, content=body.encode(), headers={"content-type": "text/event-stream"})
    )
    llm = OpenAICompatibleLLM("https://api.test/v1", "sk-secret", "gpt-test")
    assert "".join(llm.stream([ChatMessage("user", "Hi")])) == "Hallo"
    assert llm.last_usage.total_tokens == 5


@respx.mock
def test_openai_error_is_actionable():
    respx.post(CHAT_URL).mock(return_value=httpx.Response(400, text="bad model"))
    llm = OpenAICompatibleLLM("https://api.test/v1", "sk-secret", "gpt-test")
    with pytest.raises(ProviderError, match="HTTP 400"):
        llm.complete([ChatMessage("user", "Hi")])


def test_openai_requires_model_and_url():
    with pytest.raises(ProviderError, match="LLM_BASE_URL"):
        OpenAICompatibleLLM(None, "k", "m")
    with pytest.raises(ProviderError, match="LLM_MODEL"):
        OpenAICompatibleLLM("https://api.test/v1", "k", None)


@respx.mock
def test_anthropic_protocol():
    route = respx.post("https://api.anthropic.test/v1/messages").mock(
        return_value=httpx.Response(
            200,
            json={
                "model": "claude-test",
                "content": [{"type": "text", "text": "Antwort"}],
                "stop_reason": "end_turn",
                "usage": {"input_tokens": 12, "output_tokens": 4},
            },
        )
    )
    llm = AnthropicLLM("sk-ant-x", "claude-test", base_url="https://api.anthropic.test")
    result = llm.complete(
        [ChatMessage("system", "Du bist ein Assistent."), ChatMessage("user", "Frage")]
    )
    assert result.text == "Antwort"
    assert result.usage.total_tokens == 16
    body = json.loads(route.calls[0].request.content)
    assert body["system"] == "Du bist ein Assistent."
    assert body["messages"] == [{"role": "user", "content": "Frage"}]
    assert route.calls[0].request.headers["x-api-key"] == "sk-ant-x"


@respx.mock
def test_gemini_uses_header_not_url():
    route = respx.post("https://gen.test/v1beta/models/gemini-test:generateContent").mock(
        return_value=httpx.Response(
            200,
            json={
                "candidates": [{"content": {"parts": [{"text": "Hallo"}]}, "finishReason": "STOP"}],
                "usageMetadata": {"promptTokenCount": 4, "candidatesTokenCount": 2, "totalTokenCount": 6},
            },
        )
    )
    llm = GeminiLLM("gem-key", "gemini-test", base_url="https://gen.test/v1beta")
    result = llm.complete([ChatMessage("user", "Hi")])
    assert result.text == "Hallo"
    assert result.usage.total_tokens == 6
    request = route.calls[0].request
    assert request.headers["x-goog-api-key"] == "gem-key"
    assert "gem-key" not in str(request.url)


@respx.mock
def test_openai_compatible_embeddings():
    respx.post("https://api.test/v1/embeddings").mock(
        return_value=httpx.Response(
            200,
            json={
                "data": [
                    {"index": 1, "embedding": [0.0, 1.0]},
                    {"index": 0, "embedding": [1.0, 0.0]},
                ],
                "usage": {"total_tokens": 7},
            },
        )
    )
    embedding = OpenAICompatibleEmbedding("https://api.test/v1", "k", "emb", dim=2)
    vectors = embedding.embed(["a", "b"])
    assert vectors == [[1.0, 0.0], [0.0, 1.0]]
    assert embedding.dim == 2


@respx.mock
def test_api_reranker():
    respx.post("https://rerank.test/rerank").mock(
        return_value=httpx.Response(
            200,
            json={"results": [{"index": 0, "relevance_score": 0.1}, {"index": 1, "relevance_score": 0.9}]},
        )
    )
    reranker = APIReranker("https://rerank.test", "k", "model")
    ranked = reranker.rerank("q", ["doc0", "doc1"], top_n=2)
    assert ranked == [(1, 0.9), (0, 0.1)]


def test_noop_reranker():
    ranked = NoopReranker().rerank("q", ["a", "b", "c"], top_n=2)
    assert [index for index, _ in ranked] == [0, 1]
