# Project Workflow Diagram

This document describes the full LangGraph workflow for the report-generation agent, including nodes, conditional edges, routing logic, memory/checkpointing, and retry policies.

## 1. High-level Flow

```
┌─────────────────────────────────────────────────────────────────────────────────────────┐
│                              START                                                       │
└─────────────────────────────────────────────────┬───────────────────────────────────────┘
                                                  ▼
┌─────────────────────────────────────────────────────────────────────────────────────────┐
│  load_documents                                                                         │
│  - Read UTF-8 Markdown files                                                            │
│  - Parse source_id, version, date, document nature metadata                             │
│  - Per-file failure recorded in failed_sources, batch continues                         │
└────────────────────────────────────┬────────────────────────────────────────────────────┘
                                     │
                    route_after_load │ error? → finalize
                                     │ no error
                                     ▼
┌─────────────────────────────────────────────────────────────────────────────────────────┐
│  chunk_documents                                                                        │
│  - Heading-based chunking with exact character offsets (start/end)                        │
│  - heading_path recorded for citation location                                          │
└────────────────────────────────────┬────────────────────────────────────────────────────┘
                                     ▼
┌─────────────────────────────────────────────────────────────────────────────────────────┐
│  build_index                                                                            │
│  - Hybrid index: BM25 + vector + reranker                                               │
│  - index_ready=true in state; heavy index object lives in IndexRegistry (thread_id key) │
└────────────────────────────────────┬────────────────────────────────────────────────────┘
                                     ▼
┌─────────────────────────────────────────────────────────────────────────────────────────┐
│  planner                                                                                │
│  - LLM decomposes question into 2-6 subtasks (configurable)                           │
│  - Fallback to single subtask on LLM failure                                            │
└────────────────────────────────────┬────────────────────────────────────────────────────┘
                                     │
                    fan_out_research │ Send("research", ResearchInput) per subtask
                                     │ (parallel N branches)
                                     ▼
┌─────────────────────────────────────────────────────────────────────────────────────────┐
│  research  (parallel, one per subtask)                                                  │
│  - Retrieve relevant chunks                                                             │
│  - LLM extracts numbered evidence E1..En                                                  │
│  - Code materializes each into a real Citation from chunk text                          │
│  - Per-branch failure is isolated, returns BranchResult(status="failed")              │
└────────────────────────────────────┬────────────────────────────────────────────────────┘
                                     │ (auto fan-in via reducer operator.add)
                                     ▼
┌─────────────────────────────────────────────────────────────────────────────────────────┐
│  merge_evidence                                                                         │
│  - Deduplicate claims by (type, statement)                                              │
│  - Record missing ranges from failed branches                                           │
└────────────────────────────────────┬────────────────────────────────────────────────────┘
                                     ▼
┌─────────────────────────────────────────────────────────────────────────────────────────┐
│  detect_conflicts                                                                       │
│  - LLM groups only truly conflicting claims                                             │
│  - Conflict citations are copied from existing verified claims, never fabricated        │
└────────────────────────────────────┬────────────────────────────────────────────────────┘
                                     ▼
┌─────────────────────────────────────────────────────────────────────────────────────────┐
│  verify_citations                                                                       │
│  - Deterministic code checks every excerpt is a real substring of its source file       │
│  - Mark verified=True/False per citation, never raises                                │
└────────────────────────────────────┬────────────────────────────────────────────────────┘
                                     ▼
┌─────────────────────────────────────────────────────────────────────────────────────────┐
│  draft_report                                                                           │
│  - LLM writes report claims using only verified citation pool                           │
│  - Injects auto-revision notes or human reject feedback                                 │
└────────────────────────────────────┬────────────────────────────────────────────────────┘
                                     │
                    route_after_draft │ error? → finalize
                                     │ no error
                                     ▼
┌─────────────────────────────────────────────────────────────────────────────────────────┐
│  verify_report  (quality gate)                                                          │
│  - Deterministic checks + LLM semantic review                                           │
│  - Command goto:                                                                        │
│    • OK → human_review                                                                  │
│    • issues + revision_count < 1 → draft_report (revision_count += 1)                     │
│    • issues + revision_count >= 1 → finalize with status=failed                       │
└────────────────────────────────────┬────────────────────────────────────────────────────┘
                                     │ OK
                                     ▼
┌─────────────────────────────────────────────────────────────────────────────────────────┐
│  human_review (interrupt)                                                               │
│  - Command goto: approve → finalize                                                     │
│  - Command goto: reject  → draft_report (revision_count reset to 0)                     │
└────────────────────────────────────┬────────────────────────────────────────────────────┘
                                     │ approve
                                     ▼
┌─────────────────────────────────────────────────────────────────────────────────────────┐
│  finalize                                                                               │
│  - Set status: completed | partial | failed                                             │
│  - Export outputs/report.md, outputs/report.json, outputs/run_trace.json                  │
└────────────────────────────────────┬────────────────────────────────────────────────────┘
                                     ▼
┌─────────────────────────────────────────────────────────────────────────────────────────┐
│  END                                                                                    │
└─────────────────────────────────────────────────────────────────────────────────────────┘
```

## 2. Conditional Edges & Routing

| Source node | Routing function | Targets | Condition |
|-------------|------------------|---------|-----------|
| `load_documents` | `route_after_load` | `chunk_documents` / `finalize` | `error` present → finalize early |
| `planner` | `fan_out_research` | dynamic `Send` to `research` | one `Send` per generated subtask |
| `draft_report` | `route_after_draft` | `verify_report` / `finalize` | `error` present → finalize early |
| `verify_report` | internal `Command` | `human_review` / `draft_report` / `finalize` | quality check + `revision_count` |
| `human_review` | internal `Command` | `finalize` / `draft_report` | `approve` / `reject` |

All routing functions are implemented in `src/graph/routing.py`. Internal `Command` routing is in `src/nodes/verify_report.py` and `src/nodes/human_review.py`.

## 3. Memory / Persistence

```
┌─────────────────────────────────────────────────────────────────────────────────────────┐
│  Checkpointer (src/storage/checkpointer.py)                                               │
│  ┌──────────────────────┐  ┌──────────────────────┐                                   │
│  │ PostgreSQL (default) │  │ SQLite (fallback)    │                                   │
│  │ langgraph-checkpoint-│  │ settings.sqlite_path │                                   │
│  │ postgres             │  │                      │                                   │
│  └──────────────────────┘  └──────────────────────┘                                   │
│  - Keyed by thread_id                                                                   │
│  - JsonPlusSerializer + allowed_msgpack_modules for Pydantic/Enum safety                │
│  - Resumes human_review interrupt via `Command(resume=...)`                             │
│  - Rebuilds in-memory index from checkpointed chunks on process restart                 │
└─────────────────────────────────────────────────────────────────────────────────────────┘

┌─────────────────────────────────────────────────────────────────────────────────────────┐
│  IndexRegistry (src/retrieval/engine.py)                                                  │
│  - In-process only, keyed by thread_id                                                  │
│  - Stores BM25, vector DB client, reranker (non-serializable objects)                   │
│  - `get_or_rebuild(thread_id, chunks)` reconstructs on demand after restart               │
└─────────────────────────────────────────────────────────────────────────────────────────┘
```

## 4. Retry Policies

### 4.1 Network / model-level retry

```python
# src/config.py
llm_max_retries: int = 2   # passed to ChatOpenAI max_retries
llm_timeout_seconds: int = 180
```

### 4.2 JSON parse / validation retry

```python
# src/llm.py  invoke_json(self, ..., retries=1)
# default: 2 attempts
# research/draft_report: retries=2 → 3 attempts
```

### 4.3 Auto-revision retry (bounded loop)

```python
# src/nodes/verify_report.py
if revision_count < 1:
    revision_count += 1
    goto "draft_report"
else:
    status = "failed"
    goto "finalize"
```

Maximum **1 automatic revision**; second failure terminates with `status=failed`.

Human reject resets `revision_count=0`, giving a fresh automatic-revision budget for the next human-driven cycle.

## 5. Key State Fields (GraphState)

```python
class GraphState(BaseModel):
    question: str
    documents_input: list[str]
    thread_id: str
    documents: list[Document]
    failed_sources: Annotated[list[SourceFailure], operator.add]
    chunks: list[Chunk]
    index_ready: bool
    subtasks: list[SubTask]
    branch_results: Annotated[list[BranchResult], operator.add]
    merged_claims: list[Claim]
    citation_issues: list[str]
    quality_issues: list[str]
    revision_count: int
    human_revision_count: int
    report_claims: list[Claim]
    report_markdown: str
    human_feedback: Optional[HumanFeedback]
    status: FinalStatus
    limitations: Annotated[list[str], merge_unique]
    error: Optional[str]
    trace: Annotated[list[TraceEntry], operator.add]
```

Reducers:
- `operator.add`: `failed_sources`, `branch_results`, `trace` (append)
- `merge_unique`: `limitations` (append + dedupe)
- Default: overwrite (e.g., `report_markdown`, `status`, `revision_count`)

## 6. Mermaid Source

The Mermaid source is saved in `outputs/workflow_diagram.mmd` and can be rendered with any Mermaid viewer or with:

```bash
npx -y @mermaid-js/mermaid-cli -i outputs/workflow_diagram.mmd -o outputs/workflow_diagram.svg
```
