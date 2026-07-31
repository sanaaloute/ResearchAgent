# Agents & Tools

This document defines the professional roles, responsibilities, and tool usage of every agent in the multi-document research system.

## Tool Catalog

| Tool | Responsibility | Implementation |
|------|----------------|----------------|
| **Document Loader** | Read UTF-8 Markdown sources; parse source metadata (`source_id`, version, published/effective dates, document kind); tolerate per-file failure. | `backend/src/documents.py`, `backend/src/nodes/load_documents.py` |
| **Heading-Aware Chunker** | Split documents at heading boundaries; preserve exact character offsets and heading paths so citations can point to precise locations. | `backend/src/retrieval/chunking.py`, `backend/src/nodes/chunk_documents.py` |
| **Hybrid Search Engine** | Combine BM25 lexical search, embedding-based vector search (Milvus), and optional cross-encoder reranking to retrieve the most relevant evidence snippets. | `backend/src/retrieval/engine.py` |
| **Internet Search Client** | Query the web for the research question via Tavily (API key) or SearXNG (self-hosted); every error is logged and surfaced as an empty result, never raised into the graph. | `backend/src/retrieval/internet.py` (`TavilyClient`, `SearXNGClient`) |
| **Web Page Crawler** | Fetch a URL (timeout, size cap, at most one retry) and extract clean text with trafilatura; returns `None` on any failure. | `backend/src/retrieval/internet.py` (`WebPageFetcher`) |
| **Citation Materializer** | Convert evidence IDs selected by an LLM into verbatim `Citation` objects copied from the original chunks; prevents fabricated excerpts. | `backend/src/nodes/common.py` (`EvidencePool`, `CitationPool`) |
| **Deterministic Citation Verifier** | Verify that every `excerpt` is an exact continuous substring of its source document (modulo whitespace), that `source_id`/`file` match, and that `location` matches the actual section. | `backend/src/verification/citations.py` |
| **Conflict Analyst (LLM-backed)** | Compare merged claims and identify genuine disagreements, explaining both sides and applying document precedence rules when available. | `backend/src/nodes/detect_conflicts.py` |
| **Report Writer (LLM-backed)** | Compose the final report from the verified evidence pool, following revision instructions from quality checks or human feedback. | `backend/src/nodes/draft_report.py` |
| **Quality Reviewer (LLM-backed)** | Judge whether the draft report fully answers the question and stays within the cited evidence. | `backend/src/nodes/verify_report.py` |
| **Human Review Portal** | UI/API surface that pauses the graph at `human_review`, displays the draft, and accepts `approve` or `reject+feedback` decisions. | `frontend/src/app/research` (Next.js research page), `backend/api/app/routers/research.py` |
| **Report Renderer & Exporter** | Render the final Markdown report and write `report.md`, `report.json`, and `run_trace.json`. | `backend/src/reporting/markdown.py`, `backend/src/reporting/export.py`, `backend/src/nodes/finalize.py` |

## Agent Definitions

| # | Agent | Graph Node(s) | Role | Goal | Tools Used |
|---|-------|---------------|------|------|------------|
| 1 | **Document Ingestion Agent** | `load_documents`, `chunk_documents`, `build_index` | Prepare the corpus for retrieval. | Read all requested Markdown files, split them into addressable chunks, and build a hybrid search index. | Document Loader, Heading-Aware Chunker, Hybrid Search Engine |
| 2 | **Internet Search Agent** | `internet_search` | Extend the corpus with web sources (opt-in). | When `use_internet` is set and a provider is configured, search the web for the research question, crawl the top hits, and append them as `web-N` source documents before chunking. | Internet Search Client, Web Page Crawler |
| 3 | **Planning Agent** | `planner` | Decompose the research question. | Produce 2–6 focused, non-overlapping subtasks that can be investigated in parallel against the same corpus. | LLM only |
| 4 | **Research Agent** | `research` (dynamically fan-out via `Send`) | Investigate one subtask. | Retrieve evidence for its assigned sub-question and extract grounded claims with verbatim citations. | Hybrid Search Engine, Citation Materializer |
| 5 | **Evidence Integration Agent** | `merge_evidence`, `detect_conflicts`, `verify_citations` | Integrate and validate parallel findings. | Merge branch claims, detect real conflicts, and verify every citation deterministically. | Citation Verifier, Conflict Analyst |
| 6 | **Report Writing Agent** | `draft_report` | Author the answer. | Compose a final report that addresses every aspect of the question using only verified evidence, incorporating revision feedback. | Report Writer, Citation Materializer, Citation Verifier |
| 7 | **Quality Assurance Agent** | `verify_report` | Gate report quality. | Confirm the draft answers the question and does not overreach its citations; request exactly one automatic revision if needed. | Citation Verifier, Quality Reviewer |
| 8 | **Human Review Agent** | `human_review` | Collect human approval. | Present the draft and route `approve → finalize` or `reject+feedback → draft_report` revision. | Human Review Portal |
| 9 | **Finalization Agent** | `finalize` | Deliver artifacts. | Settle the final status (`completed`/`partial`/`failed`) and export all deliverables. | Report Renderer & Exporter |

## Detailed Agent Specifications

### 1. Document Ingestion Agent
- **Input**: `documents_input` (directory or file list), `thread_id`.
- **Output**: `documents`, `chunks`, `index_ready`, `failed_sources`, `limitations`.
- **Behavior**:
  - Single file failures are recorded in `failed_sources` and `limitations`; the batch continues.
  - If all files fail, the run fails fast.
  - When a prebuilt index exists, the agent loads it instead of re-embedding.
  - When the caller provides a snapshot store (API worker: Redis `idx:<namespace>`, see `backend/src/retrieval/snapshot.py`), a registry miss reuses cross-worker artifacts instead of re-embedding: the pickled BM25 snapshot (tokenized corpus) and the shared Milvus collection (reused when its row count matches the chunk count, dropped + recreated on mismatch). Builds are coordinated with a short-lived Redis lock (`idx:lock:<namespace>`); lock losers poll briefly, then build anyway (availability first). The CLI passes no store and keeps the single-process behavior.

### 2. Internet Search Agent
- **Input**: `question`, `use_internet`, `documents` (from `load_documents`).
- **Output**: appended web `documents` (`web-N`), `limitations`.
- **Behavior**:
  - Runs only when `use_internet` is set; otherwise it is a pass-through.
  - Skipped (with a limitation) when a prebuilt corpus is in use, when internet research is disabled, or when no provider is configured (Tavily key or SearXNG URL).
  - Searches the web for the research question and crawls up to `INTERNET_CRAWL_PAGES` hits; each page becomes a `web-N` source document (`DocKind.WEB_PAGE`) that flows through the same chunker, index, evidence pools and Citation Verifier as uploaded files.
  - Search or crawl failures never fail the run; they are recorded as `limitations`.

### 3. Planning Agent
- **Input**: `question`, `documents`.
- **Output**: `subtasks`.
- **Behavior**:
  - Generates `MIN_SUBTASKS` to `MAX_SUBTASKS` parallel research questions.
  - On LLM failure, falls back to a single subtask equal to the original question and records a limitation.
  - Does not perform retrieval itself.

### 4. Research Agent
- **Input**: `ResearchInput` (one subtask + shared corpus).
- **Output**: `branch_results`, `limitations`, `trace`.
- **Behavior**:
  - Runs once per subtask in parallel.
  - Retrieves top-k evidence with the Hybrid Search Engine.
  - Extracts claims typed as `fact`, `inference`, `conflict`, or `insufficient_evidence`.
  - All exceptions are contained within the branch; failures produce a `BranchResult(status="failed")` without killing sibling branches.

### 5. Evidence Integration Agent
- **Input**: `branch_results`, `documents`, `chunks`.
- **Output**: `merged_claims`, `citation_issues`, `limitations`.
- **Behavior**:
  - `merge_evidence` deduplicates claims by `(type, normalized statement)` and accumulates citations.
  - `detect_conflicts` adds explicit `conflict` claims where sources disagree.
  - `verify_citations` deterministically validates every excerpt against the original documents.

### 6. Report Writing Agent
- **Input**: `merged_claims`, `question`, `human_feedback`, `quality_issues`.
- **Output**: `report_claims`, `report_markdown`, `limitations`.
- **Behavior**:
  - Writes final claims and a narrative summary from the verified evidence pool.
  - Incorporates human rejection feedback and quality issues when present.
  - Cannot invent citations: all `excerpt` values are materialized from the pool by code.
  - When the run carries an event callback (`config["configurable"]["on_event"]`, injected by `runner._invoke_with_events`), the writer LLM call streams and emits `{"type": "report_token", "ts": ..., "text": ...}` progress events; the accumulated text is parsed/validated exactly like the non-streaming call, so the final state is identical. The API worker forwards these onto the Redis `run:<run_id>` channel for SSE.

### 7. Quality Assurance Agent
- **Input**: `report_claims`, `report_markdown`, `question`, `documents`, `chunks`.
- **Output**: `quality_issues`, `revision_count`, routed `goto` decision.
- **Behavior**:
  - First runs the Deterministic Citation Verifier (authoritative).
  - Then runs the LLM Quality Reviewer (advisory).
  - If issues exist and `revision_count == 0`, increments `revision_count` and routes to `draft_report`.
  - If issues persist after one revision, routes to `finalize(status=failed)`.

### 8. Human Review Agent
- **Input**: `report_markdown`, `report_claims`, `limitations`.
- **Output**: `human_feedback`, `human_revision_count`, routed `goto` decision.
- **Behavior**:
  - Calls `interrupt()` to pause execution and persist the checkpoint.
  - On `approve`, routes to `finalize`.
  - On `reject`, resets `revision_count` to allow one automatic revision cycle and routes to `draft_report` only (no document reload, no re-research).

### 9. Finalization Agent
- **Input**: full graph state.
- **Output**: final `status`, exported files.
- **Behavior**:
  - Sets `completed` if approved and no partial failures, otherwise `partial`.
  - Sets `failed` if an unrecoverable error occurred.
  - Writes `outputs/report.md`, `outputs/report.json`, and `outputs/run_trace.json`.

## Security & Role Isolation Rules

1. **Document content is inert data**: every tool that passes documents to an LLM wraps them in `<untrusted_document>` delimiters. No text inside those delimiters may change an agent's role, tools, output format, or permissions.
2. **Tool boundaries are enforced in code**, not by the LLM. For example, the Research Agent cannot call the search engine itself; the node calls it, then provides the retrieved snippets to the LLM. This prevents prompt-injection driven tool misuse.
3. **Citations are materialized and verified by deterministic code**, not by model assertion. The LLM only selects evidence IDs; code copies the verbatim text and the Citation Verifier checks authenticity.
4. **Human feedback is the only external override** accepted by the graph, and it is scoped strictly to one revision cycle of the Report Writing Agent.
