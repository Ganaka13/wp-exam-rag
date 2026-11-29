# API providers

The LLM is always a remote API (local inference is optional but not required). Embedding
and reranking are configured independently and may be local.

## 1. Configuration

Copy `.env.example` to `.env`. Keys are never committed and never logged (all log
formatters redact registered secrets and common token patterns).

```dotenv
LLM_PROVIDER=openai_compatible      # openai_compatible | anthropic | gemini | offline
LLM_BASE_URL=https://api.openai.com/v1
LLM_API_KEY=sk-...
LLM_MODEL=gpt-4.1-mini
LLM_TEMPERATURE=0.2
LLM_MAX_OUTPUT_TOKENS=2048
LLM_CONTEXT_WINDOW=128000
LLM_TIMEOUT_SECONDS=120
LLM_MAX_RETRIES=3
LLM_STREAM=true
LLM_REQUESTS_PER_MINUTE=60
LLM_INPUT_COST_PER_1M=             # optional, for cost tracking
LLM_OUTPUT_COST_PER_1M=
```

`wpxr version` prints the effective configuration with `api_key_configured: true/false`
(never the key). `GET /api/config` exposes the same safe view.

## 2. Adapters

| Provider value | Protocol | Endpoint | Auth |
|---|---|---|---|
| `openai_compatible` | OpenAI Chat Completions + `/embeddings` | `{LLM_BASE_URL}/chat/completions` | `Authorization: Bearer` |
| `anthropic` | Messages API | `{LLM_BASE_URL:-https://api.anthropic.com}/v1/messages` | `x-api-key` + `anthropic-version: 2023-06-01` |
| `gemini` | generateContent / streamGenerateContent | `{LLM_BASE_URL:-.../v1beta}/models/{model}:generateContent` | `x-goog-api-key` header (**never** in URL) |
| `offline` | deterministic extractive stub | none | none |

OpenAI-compatible covers OpenAI, DeepSeek, OpenRouter, Mistral, Together, Groq, vLLM and
similar gateways. Anthropic and Gemini use genuinely different protocols, hence separate
adapters rather than pretending everything is "OpenAI-compatible".

### OpenAI

```dotenv
LLM_PROVIDER=openai_compatible
LLM_BASE_URL=https://api.openai.com/v1
LLM_MODEL=gpt-4.1-mini
```

### DeepSeek

```dotenv
LLM_PROVIDER=openai_compatible
LLM_BASE_URL=https://api.deepseek.com/v1
LLM_MODEL=deepseek-chat
```

### OpenRouter

```dotenv
LLM_PROVIDER=openai_compatible
LLM_BASE_URL=https://openrouter.ai/api/v1
LLM_MODEL=anthropic/claude-sonnet-4
```

### Anthropic

```dotenv
LLM_PROVIDER=anthropic
LLM_MODEL=claude-sonnet-4-5
# LLM_BASE_URL optional; defaults to https://api.anthropic.com
```

### Gemini

```dotenv
LLM_PROVIDER=gemini
LLM_MODEL=gemini-2.0-flash
```

### Offline (no key, no network)

```dotenv
LLM_PROVIDER=offline
```

Answers are explicitly labelled as an extractive compilation, not an LLM answer. If a
remote provider is selected but misconfigured, the pipeline logs a warning, falls back to
offline mode and adds a warning to the answer — it never silently pretends to be an LLM.

## 3. Embeddings

| Provider | Where data goes | Notes |
|---|---|---|
| `local` (sentence-transformers) | stays on device | recommended; Qwen3-Embedding-4B configured; weights downloaded on first use |
| `openai_compatible` | remote `/embeddings` | **only** chunks with `external_api_allowed=1` are sent |
| `hash` | local, deterministic | dev/test baseline; captures lexis, not semantics |

### Local model: Qwen3-Embedding-4B (configured)

| Property | Value |
|---|---|
| Dimensions | 2560 |
| Weights | ~8 GB (bf16) |
| VRAM (bf16, seq 1024, batch 8) | ~9.9 GB of 10 GB on an RTX 3080 |
| Throughput | ~10–15 chunks/s (measured), 11.9k chunks ≈ 15–20 min |
| Query handling | instruction-aware; `EMBEDDING_QUERY_PROMPT` is applied to queries only |
| Document handling | raw text, no instruction, L2-normalised |

Install (CUDA 12.6 wheels; use the matching CUDA build for your driver):

```bash
uv pip install torch --index-url https://download.pytorch.org/whl/cu126
uv pip install "sentence-transformers>=4.1" "transformers>=4.51"
```

```dotenv
EMBEDDING_PROVIDER=local
EMBEDDING_MODEL=Qwen/Qwen3-Embedding-4B
EMBEDDING_DIM=2560
EMBEDDING_DEVICE=cuda          # cuda | cpu | auto
EMBEDDING_DTYPE=bfloat16       # bfloat16 | float16 | float32
EMBEDDING_BATCH_SIZE=8
EMBEDDING_MAX_SEQ_LENGTH=1024
EMBEDDING_QUERY_PROMPT=Instruct: Given a German legal or exam question, retrieve the relevant statutory provisions and exam material. Query:
```

Notes:
- The model card recommends the `Instruct: …
Query: …` format; the provider inserts the
  newline before `Query:` automatically if it is missing.
- CPU inference works but is ~20–50x slower; use `EMBEDDING_DEVICE=cpu` only for testing.
- Changing model/dimension requires `wpxr index --rebuild`; the local store raises a
  dimension-mismatch error instead of mixing vector spaces.
- Model weights live in the Hugging Face cache (`~/.cache/huggingface`), never in the repo.

Changing the model requires `wpxr index --rebuild` (the store detects dimension
mismatches and tells you).

## 4. Reranker

```dotenv
RERANK_PROVIDER=none          # none | api | local
RERANK_MODEL=BAAI/bge-reranker-v2-m3
RERANK_BASE_URL=              # Cohere/Jina-compatible /rerank
RERANK_API_KEY=
```

API response handling accepts `results[]` or `data[]` with `index` +
`relevance_score`/`score`. Provider failures fall back to fusion order.

## 5. Reliability and observability

- Timeouts are per request (`LLM_TIMEOUT_SECONDS`), retries with exponential backoff and
  jitter on 408/409/425/429/5xx, `Retry-After` honoured.
- Streaming parses SSE; usage is captured from the final chunk where the provider emits
  it (OpenAI `stream_options.include_usage=true`, Anthropic `message_delta`,
  Gemini `usageMetadata`).
- Every call is logged to `usage_log` (provider, model, operation, tokens, cost if
  configured, truncated question). `wpxr stats` aggregates it.
- `LLM_REQUESTS_PER_MINUTE` is recorded configuration; the per-call client does not
  enforce a global bucket yet (documented limitation). Use provider-side limits.

## 6. Privacy / rights gate (applies to all remote providers)

1. `PRIVATE_MODE=true` → no remote LLM call at all.
2. Only eligible chunks are placed in the prompt; ineligible ones are dropped with a
   visible warning.
3. Only eligible chunks are sent to remote embedding APIs.
4. Queries themselves are user input and are sent to the configured provider — say so in
   your deployment docs.
5. Nothing is sent before retrieval; the whole knowledge base is never uploaded.

## 7. Cost control

- `LLM_INPUT_COST_PER_1M` / `LLM_OUTPUT_COST_PER_1M` are optional; without them
  `cost_usd` is `null` (no invented prices).
- `MAX_CONTEXT_TOKENS` bounds the prompt; `RERANK_TOP_K` bounds the number of excerpts.
- `wpxr search` is free (no LLM). Use it to iterate before asking.
- The second CLI/API switch `--no-rerank` avoids reranker API costs.
- Do not run bulk benchmarks against paid APIs without setting a budget cap on the
  provider side.
