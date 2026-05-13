# AEGIS — Autonomous Underwriting Network

Open-source agentic pipeline that automates mid-market commercial loan due diligence
and continuously monitors borrower health post-close.

> Commercial mid-market lending is a $3T industry running on PDFs, manual spreadsheets,
> and 3-week approval times. AEGIS parses complex corporate financial ecosystems in
> minutes instead of weeks using graph-RAG and event-driven multi-agent workflows.

## Architecture

```
   Raw docs (PDF/10-K/ERP/news)
            │
            ▼
   LlamaParse (multimodal -> markdown, tables preserved)
            │
            ▼
   Property Graph + Vector store (in-memory, swap for Neo4j/pgvector)
            │
            ▼
   ┌──────────── Agentic Layer (LlamaIndex Workflows) ────────────┐
   │  Financial Agent  │  Legal/Risk Agent  │   Macro Agent       │
   │  - DSCR/leverage  │  - covenants       │   - industry        │
   │  - cash position  │  - litigation      │   - concentration   │
   │  - net income     │  - going concern   │   - macro outlook   │
   └──────────────────────────┬───────────────────────────────────┘
                              ▼
                   Supervisor Agent
                   - composite score 0..100
                   - APPROVE / CONDITIONS / DEFER / DECLINE
                              │
                              ▼
              Credit Memo + Live Risk Alert Dashboard
              (background monitor every 45s)
```

## Tech stack

- **Backend**: FastAPI + asyncio
- **Agent framework**: LlamaIndex Core Workflows (event-driven state machine)
- **Parsing**: LlamaParse (multimodal PDF -> markdown with table fidelity)
- **LLM**: Optional OpenAI / Llama-3 via LlamaIndex abstraction; deterministic fallback
- **Graph**: In-memory PropertyGraph (drop-in swap for Neo4j or LlamaIndex PropertyGraphIndex)
- **Frontend**: Single-page Executive Risk Terminal (vanilla JS, no build step)
- **Monitoring**: Async cron loop, simulated SEC/news ingestion

## Run

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env   # fill in LLAMA_CLOUD_API_KEY (and optionally OPENAI_API_KEY)
./run.sh
# open http://localhost:8000
```

## Demo flow

1. Upload a 10-K, audited financial statement, or loan agreement PDF
2. Enter the borrower name
3. Watch the five-stage pipeline: parse → financial → legal → macro → synthesize
4. Review the credit memo: recommendation, composite score, per-agent narratives
5. Risk alerts populate continuously from the background monitor

## Endpoints

| Method | Path | Purpose |
|---|---|---|
| POST | `/api/underwrite` | Run end-to-end underwriting on uploaded file |
| GET  | `/api/reports` | List past credit memos |
| GET  | `/api/report/{job_id}` | Retrieve a specific memo |
| GET  | `/api/graph` | Current property graph state |
| GET  | `/api/alerts` | Recent monitoring alerts |
| POST | `/api/monitor/tick` | Force-trigger one monitor iteration |
| GET  | `/api/status` | Health: LlamaParse / LLM / Workflow engine |

## Production-grade extensions (mechanical swaps)

| In-repo | Production swap |
|---|---|
| In-memory `PropertyGraph` | Neo4j or `llama_index.core.PropertyGraphIndex` |
| Local file storage | PostgreSQL + pgvector |
| Simulated monitor scenarios | Real SEC EDGAR + news feed pollers |
| Web dashboard | React Native / Flutter mobile "Executive Risk Terminal" |
| Heuristic agents | LlamaIndex `ReActAgent` with `SQLTextToSQLToolSpec` against ERP |

## Repository layout

```
app/
  main.py           FastAPI app + endpoints + lifespan
  config.py         env loading
  parser.py         LlamaParse wrapper
  workflow.py       Multi-agent orchestration (LlamaIndex Workflow + asyncio)
  graph.py          PropertyGraph + entity ingestion
  monitor.py        Continuous risk monitor loop
  agents/
    financial.py    DSCR/leverage/cash extraction + narrative
    legal.py        Covenant scanner + risk keyword detection
    macro.py        Industry classification + concentration analysis
    supervisor.py   Composite score + credit memo synthesis
static/
  index.html        Executive Risk Terminal dashboard
  app.css           Terminal-style dark UI
  app.js            Live status / alerts / reports
```
