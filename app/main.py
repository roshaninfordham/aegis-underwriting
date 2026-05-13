"""FastAPI app — Aegis Capital Risk Intelligence."""
import asyncio
import json
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

import aiofiles
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from .case import add_document, list_cases, load_case, new_case, save_case
from .checklist import evaluate as evaluate_checklist
from .checklist import next_steps as compute_next_steps
from .classifier import classify
from .config import (
    HAS_GUARDRAIL,
    HAS_LLM,
    HAS_NVIDIA,
    LLAMA_CLOUD_API_KEY,
    NVIDIA_GUARDRAIL_MODEL,
    NVIDIA_LLM_MODEL,
    STATIC_DIR,
    UPLOAD_DIR,
)
from .demo import list_scenarios, setup_scenario
from .graph import PropertyGraph
from .monitor import load_alerts, monitor_loop, monitor_tick
from .parser import parse_document
from .schemas import EXTRACTION_SCHEMAS
from .structured_extract import extract_with_schema, verify_and_cite
from .workflow import WORKFLOW_AVAILABLE, run_case, run_underwriting, stream_case


@asynccontextmanager
async def lifespan(app: FastAPI):
    from .demo import prewarm_scenarios
    task = asyncio.create_task(monitor_loop(interval_seconds=45))
    # Pre-warm demo cases in the background so the first click is instant.
    prewarm = asyncio.create_task(prewarm_scenarios())
    yield
    task.cancel()
    prewarm.cancel()


app = FastAPI(title="Aegis · Capital Risk Intelligence", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/")
def index():
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/demo/scenarios")
async def get_scenarios():
    return list_scenarios()


@app.post("/api/demo/{scenario_id}")
async def setup_demo(scenario_id: str):
    try:
        case = await setup_scenario(scenario_id)
    except ValueError as e:
        raise HTTPException(404, str(e))
    return case


@app.get("/api/status")
def status():
    return {
        "llamaparse": bool(LLAMA_CLOUD_API_KEY),
        "llm": HAS_LLM,
        "nvidia": HAS_NVIDIA,
        "guardrail": HAS_GUARDRAIL,
        "llm_model": NVIDIA_LLM_MODEL if HAS_NVIDIA else None,
        "guardrail_model": NVIDIA_GUARDRAIL_MODEL if HAS_GUARDRAIL else None,
        "workflow_engine": WORKFLOW_AVAILABLE,
        "alerts": len(load_alerts()),
    }


# ---------- CASE ENDPOINTS ----------
@app.post("/api/case")
async def create_case(borrower: str = Form(...), profile: str | None = Form(None)):
    if profile not in ("consumer", "commercial", None, ""):
        raise HTTPException(400, "profile must be consumer|commercial")
    case = new_case(borrower, profile or None)
    case["checklist"] = evaluate_checklist(case["documents"], case.get("profile"))
    case["next_steps"] = compute_next_steps(case, case["checklist"], None)
    save_case(case)
    return case


@app.get("/api/case/{case_id}")
async def get_case(case_id: str):
    case = load_case(case_id)
    if not case:
        raise HTTPException(404, "case not found")
    return case


@app.get("/api/case/{case_id}/document/{doc_id}/file")
async def get_document_file(case_id: str, doc_id: str):
    """Serve the raw uploaded file (PDF/DOCX/PNG/etc.) for in-browser preview."""
    case = load_case(case_id)
    if not case:
        raise HTTPException(404, "case not found")
    doc = next((d for d in case.get("documents", []) if d["id"] == doc_id), None)
    if not doc:
        raise HTTPException(404, "document not found")
    p = doc.get("stored_path")
    if not p:
        raise HTTPException(404, "file path not stored")
    from pathlib import Path
    fp = Path(p)
    if not fp.exists():
        raise HTTPException(404, "file missing on disk")
    return FileResponse(fp, filename=doc["filename"])


@app.get("/api/cases")
async def all_cases():
    return list_cases()


@app.post("/api/case/{case_id}/document")
async def upload_document(case_id: str, file: UploadFile = File(...)):
    case = load_case(case_id)
    if not case:
        raise HTTPException(404, "case not found")
    if not file.filename:
        raise HTTPException(400, "filename required")

    target = UPLOAD_DIR / f"{case_id}_{uuid.uuid4().hex[:6]}_{file.filename}"
    async with aiofiles.open(target, "wb") as f:
        while chunk := await file.read(1 << 20):
            await f.write(chunk)

    parsed = await parse_document(target)
    cls = classify(parsed["markdown"], file.filename)
    doc = add_document(case, filename=file.filename, stored_path=str(target),
                       classification=cls, parsed=parsed)

    # If the doc type has a registered Pydantic schema, run structured extraction
    # via LlamaExtract — fields are verified against the markdown before being kept.
    schema_name = cls.get("type")
    if schema_name in EXTRACTION_SCHEMAS:
        try:
            extraction = await extract_with_schema(target, schema_name)
            if extraction.get("ok"):
                verified = verify_and_cite(extraction["data"], [doc])
                doc["structured"] = {
                    "schema": schema_name,
                    "data": verified["data"],
                    "verified_fields": verified["kept"],
                    "unverified_fields": verified["dropped"],
                }
            else:
                doc["structured"] = {"schema": schema_name, "error": extraction.get("error")}
        except Exception as e:
            doc["structured"] = {"schema": schema_name, "error": str(e)[:200]}

    # Auto-infer profile if not set
    if not case.get("profile") and cls.get("borrower_profile"):
        case["profile"] = cls["borrower_profile"]

    # Re-evaluate checklist + next steps after every upload
    case["checklist"] = evaluate_checklist(case["documents"], case.get("profile"))
    case["next_steps"] = compute_next_steps(case, case["checklist"], case.get("agent_results"))
    save_case(case)

    return {"document": doc, "case": case}


@app.post("/api/case/{case_id}/run")
async def run_case_endpoint(case_id: str):
    case = load_case(case_id)
    if not case:
        raise HTTPException(404, "case not found")
    result = await run_case(case)
    return result


@app.get("/api/case/{case_id}/stream")
async def stream_case_endpoint(case_id: str):
    case = load_case(case_id)
    if not case:
        raise HTTPException(404, "case not found")

    async def event_stream():
        async for chunk in stream_case(case):
            yield chunk

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no", "Connection": "keep-alive"},
    )


@app.get("/api/case/{case_id}/chat")
async def chat_endpoint(case_id: str, q: str):
    """SSE chat stream — user asks a question about the case, Llama 3.3 70B answers
    using the case's already-cited findings.
    """
    case = load_case(case_id)
    if not case:
        raise HTTPException(404, "case not found")

    from .llm import stream_complete
    from .prompts import facts_text_for_guardrail, NO_HALLUCINATION_PREAMBLE
    import json as _j

    sup = case.get("supervisor") or {}
    ar = case.get("agent_results") or {}
    fin = ar.get("financial", {})
    legal = ar.get("legal", {})
    macro = ar.get("macro", {})

    facts = facts_text_for_guardrail(
        fin, legal, macro, case,
        extra={
            "recommendation": sup.get("recommendation", "(pending)"),
            "score": sup.get("score", "?"),
            "completeness": int((case.get("checklist") or {}).get("completeness", 0) * 100),
        },
    )

    system = NO_HALLUCINATION_PREAMBLE + (
        "\n\nYou are an underwriting copilot answering a question about THIS case. "
        "Use only the FACTS in the user message. Cite specific values. "
        "If asked whether to lend a specific amount, evaluate against the cited "
        "income/assets/obligations/DTI/score and answer decisively. 4-6 sentences max."
    )
    user = (
        f"BORROWER: {case['borrower']}\n"
        f"PROFILE: {case.get('profile', '?')}\n\n"
        f"CURRENT RECOMMENDATION: {sup.get('recommendation', '(pipeline not yet run)')} "
        f"(score {sup.get('score', '?')}/100)\n\n"
        f"FACTS:\n{facts}\n\n"
        f"USER QUESTION: {q}\n\n"
        f"Answer concisely. Reference specific values from FACTS. Don't invent figures."
    )

    async def gen():
        yield f"event: chat_start\ndata: {_j.dumps({'q': q})}\n\n"
        try:
            async for full, delta in stream_complete(system=system, user=user,
                                                       max_tokens=520, temperature=0.2):
                yield f"event: chat_token\ndata: {_j.dumps({'delta': delta, 'full': full})}\n\n"
        except Exception as e:
            yield f"event: chat_error\ndata: {_j.dumps({'error': str(e)})}\n\n"
        yield f"event: chat_done\ndata: {{}}\n\n"

    return StreamingResponse(gen(), media_type="text/event-stream",
                              headers={"Cache-Control": "no-cache",
                                       "X-Accel-Buffering": "no",
                                       "Connection": "keep-alive"})


# ---------- LEGACY ENDPOINTS (kept) ----------
@app.post("/api/underwrite")
async def underwrite(file: UploadFile = File(...), company: str = Form(...)):
    if not file.filename:
        raise HTTPException(400, "filename required")
    target = UPLOAD_DIR / f"legacy_{uuid.uuid4().hex[:8]}_{file.filename}"
    async with aiofiles.open(target, "wb") as f:
        while chunk := await file.read(1 << 20):
            await f.write(chunk)
    return await run_underwriting(target, company)


@app.get("/api/reports")
def list_reports():
    return list_cases()


@app.get("/api/report/{case_id}")
def get_report(case_id: str):
    case = load_case(case_id)
    if not case:
        raise HTTPException(404, "case not found")
    return case


@app.get("/api/graph")
def get_graph():
    return PropertyGraph().to_dict()


@app.get("/api/alerts")
def get_alerts():
    return load_alerts()


@app.post("/api/monitor/tick")
async def force_tick():
    await monitor_tick()
    return {"ok": True, "alerts": len(load_alerts())}
