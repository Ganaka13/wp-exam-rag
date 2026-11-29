# WP-Exam-RAG

面向德国**注册会计师（Wirtschaftsprüfer）考试**的本地优先 RAG 学习系统：
强制来源引用、法律版本管理、严格的数据权利与隐私策略。

> 状态：**Phase 0–3 MVP**。详见 [`docs/roadmap.md`](docs/roadmap.md)。

* [English](README.md) · [Deutsch](README.de.md)

## 它是什么

从官方来源（德国法律、欧盟法规、WPK 历年真题）以及你合法获取的文档构建可核验的
知识库，回答问题并给出条文、段落、页码与来源链接。

它**不是**通用聊天机器人，**不提供**法律/税务意见，也**不提供** WPK 官方答案
（WPK 真题档案页并不发布官方答案）。

## 核心原则

| 原则 | 实现 |
|---|---|
| 本地优先 | 文档、SQLite 目录、向量索引、用量日志都保存在 `data/` |
| 无需本地大模型 | LLM 通过 API 适配器（OpenAI 兼容 / Anthropic / Gemini） |
| 不锁定厂商 | LLM、Embedding、Reranker 独立配置 |
| 权利优先 | `external_api_allowed` 默认 false；未知版权资料不会上传 |
| 来源强制 | 每个回答带 `[S1]…[Sn]`、§/Abs./页码与来源 URL |
| 法律版本 | 快照 + `valid_from`/`valid_to`；缺失历史必须明示 |
| 代码开源、数据私有 | `data/` 被 git 忽略；只公开代码、Schema 与来源元数据 |

## 快速开始

```bash
uv sync --extra dev --extra pdf
cp .env.example .env
uv run wpxr init
uv run wpxr collect laws --laws HGB,BGB,EStG --dry-run
uv run wpxr collect laws --laws HGB,BGB,EStG
uv run wpxr collect wpk --range 2024-2028 --limit 5
uv run wpxr ingest --all
uv run wpxr index
uv run wpxr ask "Wie ist § 253 Abs. 3 HGB anzuwenden?" --exam-date 2012-11-28
uv run wpxr serve      # http://127.0.0.1:8000
```

没有 API Key 时：`LLM_PROVIDER=offline` 会生成明确标注的“抽取式预览”，全程不联网。

## 已验证数据源（2026-11-28）

| 来源 | 验证内容 | 权利状态 |
|---|---|---|
| gesetze-im-internet.de | `gii-toc.xml` 200、`/{slug}/xml.zip` 200、robots.txt 无限制 | 官方作品（UrhG § 5）→ 可再分发、可调用外部 API |
| WPK 历年真题 | 5 个归档页 200，2024–2028 共 45 个 PDF，robots.txt 允许该路径 | **未知** → 禁止再分发、默认禁止外部 API |
| WPK 考试法规文件 | 8 个 PDF（Curricula、Referenzrahmen、WPO/WiPrPrüfV 副本） | 未知 |
| EUR-Lex / CELLAR | CELEX 32014R0537 → 200 德语 XHTML | EU 再利用政策 → 允许（需署名） |

尚未实现自动采集（无已验证索引）：BMF、BFH、recht.bund.de、IDW、教材、开放获取库。
这些使用人工清单（manifest）或 BYOD 导入，绝不编造链接。
详见 [`docs/data-sources.md`](docs/data-sources.md)。

## 权利与隐私（摘要）

* 代码：Apache-2.0；**数据不在该许可范围内**。
* 可公开访问 ≠ 可自由使用；未知权利保持 `unknown`。
* WPK 真题与你导入的教材只保存在本地，默认**不会**发送给外部 LLM / Embedding API；
  如确有权使用，需显式执行：
  `wpxr rights --document-id <id> --external-api --acknowledge`
* 远程 Embedding 只接收已授权片段；其余片段仍可被 BM25 检索。
* `PRIVATE_MODE=true` 会阻止所有远程 LLM 调用。
* API Key 只存在于 `.env`/环境变量，日志会脱敏。

参见 [`docs/copyright-policy.md`](docs/copyright-policy.md) 与 [`PRIVACY.md`](PRIVACY.md)。

## 法律版本：宁可明示，不可臆造

`gesetze-im-internet.de` 只发布当前合并版，且没有 `valid_from`。因此：

1. 原样保存 `standangabe`（“Zuletzt geändert durch …”）与 GII `builddate`。
2. 每次采集都是一个快照；旧快照的 `valid_to` 设为采集时间，并**明确标记为推断值**。
3. 仅给出考试年份**不能**确定适用法律版本；没有 `--exam-date` 时给出警告，
   缺失历史版本时绝不用现行法冒充历史法。

## 开发

```bash
uv run pytest -q          # 79 个测试，全程离线
uv run ruff check src tests
uv run python scripts/dev_seed.py --laws HGB --limit 1
```

架构、限制与设计决策：[`docs/architecture.md`](docs/architecture.md)、
[`docs/decisions/`](docs/decisions/)。

## 许可

代码：[Apache-2.0](LICENSE)。数据政策：[COPYRIGHT.md](COPYRIGHT.md)。
