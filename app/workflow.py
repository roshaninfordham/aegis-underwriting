"""Multi-agent workflow with paced SSE streaming + parallel LLM narratives.

Speed improvements:
  - All three specialist LLM narratives stream concurrently (was sequential)
  - scan_line events fire DURING heuristic extraction so the doc viewer can
    show real-time line highlighting before extraction completes
  - Browser navigation steps yield in parallel with the supervisor stream
"""
import asyncio
import json
from typing import Any, AsyncIterator

from .agents.financial import analyze_financial
from .agents.legal import analyze_legal
from .agents.macro import analyze_macro
from .agents.supervisor import synthesize
from .browser_sim import execute_plan
from .case import save_case, log
from .checklist import evaluate as evaluate_checklist
from .checklist import next_steps as compute_next_steps
from .citations import locate_line
from .config import HAS_NVIDIA
from .enrichment import enrich_all
from .graph import PropertyGraph, ingest_entities
from .llm import stream_complete, verify_grounded
from .prompts import (
    FINANCIAL_SYSTEM,
    LEGAL_SYSTEM,
    MACRO_SYSTEM,
    SUPERVISOR_SYSTEM,
    facts_text_for_guardrail,
    financial_user,
    legal_user,
    macro_user,
    supervisor_user,
)
from .structured_extract import detect_discrepancies


# Pacing
PACE_SHORT = 0.18
PACE_MEDIUM = 0.4
SCAN_PACE = 0.18  # seconds per emitted line during the visible scan


def _ev(kind: str, payload: dict) -> str:
    return f"event: {kind}\ndata: {json.dumps(payload, default=str)}\n\n"


async def run_case(case: dict) -> dict:
    """Non-streaming run (legacy)."""
    profile = case.get("profile")
    log(case, "Pipeline started", "info")
    per_doc_struct = [{"schema": (d.get("structured") or {}).get("schema"),
                       "data": (d.get("structured") or {}).get("data")}
                      for d in case["documents"] if d.get("structured")]
    case["discrepancies"] = detect_discrepancies(per_doc_struct)
    fin, legal, macro, enrichments = await asyncio.gather(
        analyze_financial(case), analyze_legal(case), analyze_macro(case),
        enrich_all(case["borrower"], profile),
    )
    checklist = evaluate_checklist(case["documents"], profile)
    if not case.get("profile"):
        case["profile"] = checklist["profile"]
    graph = PropertyGraph()
    ingest_entities(graph, case["borrower"], macro, legal, fin)
    sup = await synthesize(case, fin, legal, macro, enrichments, checklist)
    case["agent_results"] = {"financial": fin, "legal": legal, "macro": macro}
    case["enrichments"] = enrichments
    case["checklist"] = checklist
    case["supervisor"] = sup
    case["next_steps"] = compute_next_steps(case, checklist, case["agent_results"])
    save_case(case)
    return case


# --- Scanner: visible read-line pass before extraction completes ---

# Heuristic "interesting line" patterns — what the agents are looking for
import re
INTERESTING_RE = re.compile(
    r"(revenue|ebitda|net income|debt|interest|cash|gross pay|net pay|ytd|salary|"
    r"garnish|levy|child support|covenant|going concern|chapter 11|bankruptcy|"
    r"litigation|account|holdings|brokerage|fico|credit|apr|principal|"
    r"\$[\d,]+|\d{1,3}%|\d{2,4}-\d{2}-\d{2})",
    re.I,
)


async def scan_documents_emit(docs: list[dict], queue: asyncio.Queue):
    """Emit scan_line events ONLY for interesting lines (cap ~30 per doc).
    Skips noise — the cursor moves between findings, with a bubble at each stop.
    """
    AGENTS = ["financial", "legal", "macro"]
    agent_idx = 0
    for d in docs:
        md = d.get("markdown") or ""
        lines = md.splitlines()
        emitted = 0
        MAX_PER_DOC = 24
        for i, line in enumerate(lines):
            if emitted >= MAX_PER_DOC:
                break
            stripped = line.strip()
            if not stripped or len(stripped) < 8:
                continue
            if not INTERESTING_RE.search(stripped):
                continue
            agent = AGENTS[agent_idx % len(AGENTS)]
            agent_idx += 1
            event_payload = {
                "doc_id": d["id"],
                "filename": d["filename"],
                "line_idx": i,
                "line_text": stripped[:140],
                "kind": "found",
                "agent": agent,
                "reasoning": _generate_reasoning(stripped, agent),
            }
            await queue.put(_ev("scan_line", event_payload))
            emitted += 1
            await asyncio.sleep(SCAN_PACE)


def _generate_reasoning(line: str, agent: str) -> str:
    """Create a short, deterministic reasoning string for the bubble overlay."""
    low = line.lower()
    if agent == "financial":
        if "gross pay" in low: return "Logging gross pay → derive annual income"
        if "ytd" in low: return "YTD income — cross-check against W-2"
        if "revenue" in low: return "Capturing top-line revenue"
        if "ebitda" in low: return "EBITDA → DSCR denominator"
        if "interest" in low: return "Interest expense → DSCR ratio"
        if "debt" in low: return "Total debt → leverage ratio"
        return "Extracting financial figure"
    if agent == "legal":
        if "covenant" in low: return "Covenant clause — testing threshold"
        if "going concern" in low: return "⚠ Going-concern language detected"
        if "litigation" in low or "lawsuit" in low: return "⚠ Material litigation flagged"
        if "garnish" in low or "levy" in low: return "⚠ Court-ordered withholding!"
        if "chapter 11" in low or "bankruptcy" in low: return "⚠ Bankruptcy reference"
        return "Scanning legal language"
    # macro
    if "%" in line: return "Concentration percentage — flagging counterparty risk"
    if "industry" in low or "sector" in low: return "Industry classification"
    if "supplier" in low: return "Supplier ecosystem mapping"
    return "Macro signal"


async def _stream_into_queue(agent_name: str, system: str, user: str,
                              facts_blob: str, queue: asyncio.Queue,
                              max_tokens: int = 320):
    """Stream LLM tokens into a shared queue. Returns the final narrative."""
    if not HAS_NVIDIA:
        await queue.put((agent_name, "skipped", None, None))
        return None, None
    full = ""
    try:
        async for full_text, delta in stream_complete(
            system=system, user=user, max_tokens=max_tokens, temperature=0.1
        ):
            full = full_text
            await queue.put((agent_name, "token", delta, full))
    except Exception as e:
        await queue.put((agent_name, "error", str(e), None))
        return None, None

    # Guardrail
    guard = await verify_grounded(full, facts_blob)
    await queue.put((agent_name, "verified", guard, full))
    return full, guard


async def stream_case(case: dict) -> AsyncIterator[str]:
    """Streaming pipeline — parallel + paced + real-time.

    Architecture:
      1. Emit case start, parse docs, emit doc events.
      2. Run heuristic extraction (fast, sync) on all three agents.
      3. In PARALLEL: scan documents (read_line events) + 3 LLM narrative streams
         + enrichment + browser navigation. All feed a shared queue.
      4. Supervisor streams LAST with all upstream context.
    """

    # ---------- STAGE 1: doc parse ----------
    yield _ev("start", {"case": case["id"], "borrower": case["borrower"],
                         "scenario": case.get("demo_scenario"),
                         "title": case.get("demo_title")})
    await asyncio.sleep(PACE_SHORT)

    yield _ev("agent_start", {
        "agent": "parse", "label": "Parser",
        "message": f"Reviewing {len(case['documents'])} document(s) via LlamaParse…",
    })
    for d in case["documents"]:
        yield _ev("doc", {
            "doc_id": d["id"], "filename": d["filename"],
            "type": d["classification"]["label"],
            "confidence": d["classification"]["confidence"],
            "pages": d["pages"], "parse_mode": d["parse_mode"],
        })
        s = d.get("structured") or {}
        if s.get("verified_fields"):
            yield _ev("agent_thinking", {
                "agent": "parse",
                "message": f"<b>{d['filename']}</b> → {s['schema']}: <b>{s['verified_fields']}</b> fields verified",
            })
        await asyncio.sleep(PACE_SHORT)
    yield _ev("agent_done", {"agent": "parse"})
    await asyncio.sleep(PACE_SHORT)

    # ---------- STAGE 2: heuristic extraction (FAST, no network) ----------
    yield _ev("agent_start", {"agent": "financial", "label": "Financial Agent",
                               "message": "Extracting revenue, EBITDA, income, ratios…"})
    yield _ev("agent_start", {"agent": "legal", "label": "Legal & Risk Agent",
                               "message": "Scanning covenants, litigation, defaults…"})
    yield _ev("agent_start", {"agent": "macro", "label": "Macro Agent",
                               "message": "Detecting industry & concentration…"})
    await asyncio.sleep(PACE_SHORT)

    # Local heuristics only — no network, no LLM. Fast.
    fin, legal, macro = await asyncio.gather(
        analyze_financial(case, stream_mode=True),
        analyze_legal(case, stream_mode=True),
        analyze_macro(case, stream_mode=True),
    )

    yield _ev("agent_thinking", {
        "agent": "financial",
        "message": f"Pulled <b>{fin['coverage']['commercial_metrics_found']}</b> commercial / "
                   f"<b>{fin['coverage']['consumer_metrics_found']}</b> consumer figures",
    })
    yield _ev("agent_thinking", {
        "agent": "legal",
        "message": f"Severity <b>{legal['severity'].upper()}</b> · "
                   f"{len(legal['covenants'])} covenants / {len(legal['risk_mentions'])} risks",
    })
    yield _ev("agent_thinking", {
        "agent": "macro",
        "message": f"Industry: <b>{macro['industry']}</b> · concentration: <b>{len(macro['concentration'])}</b>",
    })

    # ---------- STAGE 3: PARALLEL — scan + enrichment + LLM narratives + browser ----------
    queue: asyncio.Queue = asyncio.Queue()
    SENTINEL = object()

    docs = case["documents"]

    async def scan_task():
        await scan_documents_emit(docs, queue)
        await queue.put(("scan", "done", None, None))

    async def llm_task(agent_name, system, user, facts):
        await _stream_into_queue(agent_name, system, user, facts, queue)

    async def browse_task():
        async for ev in execute_plan(case):
            await queue.put(("browse", "event", ev, None))
        await queue.put(("browse", "done", None, None))

    enrichments_holder = {}
    async def enrich_in_parallel():
        enrichments_holder["data"] = await enrich_all(case["borrower"], case.get("profile"))
        await queue.put(("enrich", "done", enrichments_holder["data"], None))

    fin_partial = {k: fin.get(k) for k in
                   ("commercial_metrics", "consumer_metrics", "loan_terms", "ratios", "risk_flags")}
    legal_partial = {k: legal.get(k) for k in
                     ("covenants", "risk_mentions", "categories", "severity")}
    macro_partial = {"industry": macro["industry"], "concentration": macro["concentration"],
                     "outlook": macro["outlook"]}

    tasks = [
        asyncio.create_task(scan_task()),
        asyncio.create_task(enrich_in_parallel()),
        asyncio.create_task(llm_task("financial", FINANCIAL_SYSTEM,
                                       financial_user(case["borrower"], fin_partial),
                                       facts_text_for_guardrail(fin_partial, {}, {}))),
        asyncio.create_task(llm_task("macro", MACRO_SYSTEM,
                                       macro_user(case["borrower"], macro_partial),
                                       facts_text_for_guardrail({}, {}, macro_partial))),
        asyncio.create_task(browse_task()),
    ]
    if legal_partial["covenants"] or legal_partial["risk_mentions"]:
        tasks.append(asyncio.create_task(llm_task("legal", LEGAL_SYSTEM,
                                                    legal_user(case["borrower"], legal_partial),
                                                    facts_text_for_guardrail({}, legal_partial, {}))))

    # Sentinel emitter — when all tasks complete, push final sentinel
    async def watcher():
        await asyncio.gather(*tasks, return_exceptions=True)
        await queue.put(SENTINEL)
    watch = asyncio.create_task(watcher())

    # Drain the queue, multiplexing events
    while True:
        item = await queue.get()
        if item is SENTINEL:
            break
        if isinstance(item, str):
            # pre-formatted SSE event (from scan_documents_emit)
            yield item
        elif isinstance(item, tuple):
            kind, phase, payload, full = item
            if kind == "browse" and phase == "event":
                yield _ev("browse", payload)
            elif kind in ("financial", "legal", "macro") and phase == "token":
                yield _ev("agent_token", {"agent": kind, "delta": payload, "full": full})
            elif kind in ("financial", "legal", "macro") and phase == "verified":
                yield _ev("agent_verified", {
                    "agent": kind,
                    "grounded": payload.get("grounded"),
                    "unverified": payload.get("unverified", []),
                    "model": payload.get("model"),
                    "full": full if payload.get("grounded") else None,
                })
            elif kind in ("financial", "legal", "macro") and phase == "error":
                yield _ev("agent_error", {"agent": kind, "error": payload})
            elif kind == "enrich" and phase == "done":
                yield _ev("enrichment", {"sources": list(payload.keys()), "data": payload})
    await watch
    enrichments = enrichments_holder.get("data", {})

    # Emit agent_done for each
    yield _ev("agent_done", {"agent": "financial",
                              "llm_used": fin.get("llm_used", False),
                              "summary": {"commercial_found": fin["coverage"]["commercial_metrics_found"],
                                          "consumer_found": fin["coverage"]["consumer_metrics_found"],
                                          "loan_terms_found": fin["coverage"]["loan_terms_found"],
                                          "narrative": fin["narrative"]}})
    yield _ev("agent_done", {"agent": "legal",
                              "llm_used": legal.get("llm_used", False),
                              "summary": {"severity": legal["severity"],
                                          "covenants": len(legal["covenants"]),
                                          "risks": len(legal["risk_mentions"]),
                                          "narrative": legal["narrative"]}})
    yield _ev("agent_done", {"agent": "macro",
                              "llm_used": macro.get("llm_used", False),
                              "summary": {"industry": macro["industry"],
                                          "concentration": len(macro["concentration"]),
                                          "narrative": macro["narrative"]}})

    # ---------- STAGE 4: discrepancies + checklist ----------
    per_doc_struct = [{"schema": (d.get("structured") or {}).get("schema"),
                       "data": (d.get("structured") or {}).get("data")}
                      for d in docs if d.get("structured")]
    discrepancies = detect_discrepancies(per_doc_struct)
    case["discrepancies"] = discrepancies
    yield _ev("discrepancies", {"count": len(discrepancies), "items": discrepancies})

    checklist = evaluate_checklist(docs, case.get("profile"))
    if not case.get("profile"):
        case["profile"] = checklist["profile"]
    yield _ev("checklist", checklist)
    # Enrichment was already emitted during the parallel stage

    graph = PropertyGraph()
    ingest_entities(graph, case["borrower"], macro, legal, fin)

    # ---------- STAGE 5: supervisor ----------
    yield _ev("agent_start", {"agent": "supervisor", "label": "Supervisor",
                               "message": "Synthesizing final credit memo…"})
    yield _ev("agent_thinking", {
        "agent": "supervisor",
        "message": f"Composite score from <b>{len(fin.get('risk_flags', []))}</b> financial flags · "
                   f"legal <b>{legal.get('severity','low').upper()}</b> · "
                   f"<b>{len(discrepancies)}</b> discrepancies",
    })

    if HAS_NVIDIA:
        from .agents.supervisor import _score
        rec, score, breakdown = _score(case, fin, legal, macro, checklist)
        if (enrichments.get("ofac_sdn") or {}).get("match"):
            rec, score = "DECLINE", 0
            breakdown["ofac_match"] = "hard-stop"

        full = ""
        async for full_text, delta in stream_complete(
            system=SUPERVISOR_SYSTEM,
            user=supervisor_user(case, fin, legal, macro, rec, score, breakdown, checklist),
            max_tokens=520, temperature=0.1,
        ):
            full = full_text
            yield _ev("agent_token", {"agent": "supervisor", "delta": delta, "full": full})

        guard = await verify_grounded(full, facts_text_for_guardrail(
            fin, legal, macro, case,
            extra={"recommendation": rec, "score": score,
                   "completeness": int(checklist["completeness"]*100)}))
        yield _ev("agent_verified", {"agent": "supervisor",
                                      "grounded": guard.get("grounded"),
                                      "unverified": guard.get("unverified", []),
                                      "model": guard.get("model"),
                                      "full": full if guard.get("grounded") else None})

    sup = await synthesize(case, fin, legal, macro, enrichments, checklist)
    case["agent_results"] = {"financial": fin, "legal": legal, "macro": macro}
    case["enrichments"] = enrichments
    case["checklist"] = checklist
    case["supervisor"] = sup
    case["next_steps"] = compute_next_steps(case, checklist, case["agent_results"])
    save_case(case)

    yield _ev("agent_done", {"agent": "supervisor",
                              "llm_used": sup.get("llm_used", False),
                              "summary": {"recommendation": sup["recommendation"],
                                          "score": sup["score"]}})
    yield _ev("done", {"case": case})


async def run_underwriting(file_path, company):
    from .parser import parse_document
    from .case import new_case, add_document
    from .classifier import classify
    case = new_case(company)
    parsed = await parse_document(file_path)
    cls = classify(parsed["markdown"], file_path.name)
    add_document(case, filename=file_path.name, stored_path=str(file_path),
                 classification=cls, parsed=parsed)
    return await run_case(case)


try:
    from llama_index.core.workflow import Event, Workflow, StartEvent, StopEvent, step  # type: ignore

    class CaseEvent(Event):
        case: dict

    class CaseWorkflow(Workflow):
        @step
        async def run(self, ev: StartEvent) -> StopEvent:
            return StopEvent(result=await run_case(ev.case))

    WORKFLOW_AVAILABLE = True
except Exception:
    WORKFLOW_AVAILABLE = False
