"""Local instruction-aware embedding provider (no model download in tests)."""

import numpy as np

from wpxr.providers.embedding.hash_embedding import LocalSentenceTransformerEmbedding


class FakeEncoder:
    def __init__(self):
        self.prompts = {"query": "Given a web search query, retrieve relevant passages"}
        self.max_seq_length = 40960
        self.calls: list[dict] = []

    def encode(self, texts, **kwargs):
        self.calls.append(kwargs)
        return np.ones((len(texts), 4), dtype=np.float32)


def _provider(**kwargs):
    provider = LocalSentenceTransformerEmbedding(
        model="fake-model", dim=4, batch_size=2, device="cpu", dtype="float32", **kwargs
    )
    encoder = FakeEncoder()
    provider._encoder = encoder
    return provider, encoder


def test_documents_are_encoded_without_prompt():
    provider, encoder = _provider()
    vectors = provider.embed_documents(["§ 253 HGB", "§ 15 GmbHG"])
    assert vectors and len(vectors[0]) == 4
    assert "prompt" not in encoder.calls[0]
    assert "prompt_name" not in encoder.calls[0]
    assert encoder.calls[0]["normalize_embeddings"] is True


def test_query_uses_custom_instruction_with_newline():
    provider, encoder = _provider(
        query_prompt="Instruct: Retrieve German statutory provisions. Query:"
    )
    provider.embed_query("Wie ist § 253 HGB anzuwenden?")
    prompt = encoder.calls[0]["prompt"]
    assert prompt.endswith("\nQuery: ")
    assert "German statutory provisions" in prompt


def test_query_falls_back_to_model_prompt_name():
    provider, encoder = _provider(query_prompt=None)
    provider.embed_query("§ 253 HGB")
    assert encoder.calls[0]["prompt_name"] == "query"
    assert "prompt" not in encoder.calls[0]


def test_dim_is_updated_from_vectors():
    provider, _ = _provider()
    provider.embed_documents(["a"])
    assert provider.dim == 4
