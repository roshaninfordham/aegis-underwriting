"""Pre-loaded demo scenarios for one-click investor / CEO demos.

Each scenario:
  1. Creates a fresh case
  2. Copies real sample PDFs into uploads/
  3. Runs LlamaParse + LlamaExtract on each (so the case file is fully populated)
  4. Returns the case ID, ready to be analyzed by the agent pipeline

This is the "wow" entry point — no manual uploads, no shaky-hand drag-and-drop.
"""
import asyncio
import shutil
import uuid
from pathlib import Path
from typing import Any

from .case import add_document, new_case, save_case
from .checklist import evaluate as evaluate_checklist
from .checklist import next_steps as compute_next_steps
from .classifier import classify
from .config import ROOT, UPLOAD_DIR
from .parser import parse_document
from .schemas import EXTRACTION_SCHEMAS
from .structured_extract import extract_with_schema, verify_and_cite

SAMPLES_DIR = ROOT / "samples"


SCENARIOS: dict[str, dict[str, Any]] = {
    "consumer-strong": {
        "title": "Sarah Mehta — Mortgage Refi (Strong Profile)",
        "subtitle": "Software engineer · $92K salary · $274K Fidelity assets",
        "borrower": "Sarah Mehta",
        "profile": "consumer",
        "docs": ["pay_stub_john_doe.pdf", "Fidelity Sample.pdf"],
        "note": "Showcases: real LlamaParse on a 28-page brokerage statement, LlamaExtract recovers 110 fields with citations, then the discrepancy detector finds the hidden court-ordered wage garnishment that disqualifies the loan despite strong fundamentals.",
    },
    "consumer-hidden-risk": {
        "title": "Allan Caruselle — Auto Loan (Hidden Risk)",
        "subtitle": "Includes Vanguard statement · agents catch what humans miss",
        "borrower": "Allan Caruselle",
        "profile": "consumer",
        "docs": ["pay_stub_allan_caruselle.pdf", "Vanguard-Statement.pdf"],
        "note": "Shows the cross-document discrepancy detector at work on a second borrower's profile.",
    },
    "commercial-acme": {
        "title": "Acme Industrial — $50M Term Loan",
        "subtitle": "10-K excerpts · covenant analysis · macro outlook",
        "borrower": "Acme Industrial Corp",
        "profile": "commercial",
        "docs": ["acme_sample_10k.txt"],   # generated below if missing
        "note": "Showcases the commercial pipeline: financial ratios, covenant scan, industry detection, and the supervisor flagging going-concern + restructuring language.",
    },
}


# Synthetic 10-K excerpt for the commercial demo (created on demand)
_ACME_10K = """ACME INDUSTRIAL CORP — Annual Report 2025 (Excerpts)

FINANCIAL HIGHLIGHTS
Total Revenue: $487,200,000
Operating Income (EBITDA): $58,400,000
Net Income: $14,200,000
Total Debt: $215,000,000
Long-term Debt: $180,000,000
Cash and Cash Equivalents: $42,600,000
Interest Expense: $18,900,000

CUSTOMER CONCENTRATION
Our top 3 customers accounted for 47% of total revenue in fiscal 2025.
Our largest customer represented 22% of total revenue.

LOAN COVENANTS
The Credit Agreement requires the Company to maintain:
- A Debt Service Coverage Ratio of not less than 1.25
- A Leverage Ratio not to exceed 4.0
- Minimum tangible net worth of $50,000,000
- A current ratio of 1.5

LEGAL PROCEEDINGS
The Company is party to a material litigation matter filed in Q3 2024 alleging breach
of supply contract. Management estimates potential exposure of $8M.

GOING CONCERN
The financial statements have been prepared assuming the Company will continue
as a going concern.

INDUSTRY
The Company operates in the industrial manufacturing sector, supplying
specialty components to aerospace and automotive OEMs.

SUBSEQUENT EVENTS
On April 14, 2026, our second-largest supplier filed for Chapter 11 bankruptcy.
Management is evaluating alternative sourcing.
"""


def list_scenarios() -> list[dict]:
    """Public listing for the hero cards."""
    return [
        {"id": sid, "title": s["title"], "subtitle": s["subtitle"],
         "note": s["note"], "doc_count": len(s["docs"])}
        for sid, s in SCENARIOS.items()
    ]


async def setup_scenario(scenario_id: str, fresh: bool = False) -> dict:
    """Create and populate a demo case end-to-end.

    By default reuses a previously-set-up demo case (fast). Pass `fresh=True`
    to force a new parse from scratch (slow — full LlamaParse + LlamaExtract).
    """
    scenario = SCENARIOS.get(scenario_id)
    if not scenario:
        raise ValueError(f"unknown scenario {scenario_id}")

    # Check the cache: is there an existing case for this scenario with parsed docs?
    if not fresh:
        from .case import list_cases, load_case
        for c_summary in list_cases():
            full = load_case(c_summary["id"]) or {}
            if full.get("demo_scenario") == scenario_id and len(full.get("documents", [])) >= len(scenario["docs"]):
                # Has all docs already parsed — reuse, but wipe agent results so the user
                # sees the pipeline animate fresh.
                full["agent_results"] = {}
                full["enrichments"] = {}
                full["supervisor"] = None
                full["discrepancies"] = []
                full["activity"] = []
                full["next_steps"] = []
                from .checklist import evaluate as evaluate_checklist
                from .checklist import next_steps as compute_next_steps
                full["checklist"] = evaluate_checklist(full["documents"], full.get("profile"))
                full["next_steps"] = compute_next_steps(full, full["checklist"], None)
                from .case import save_case
                save_case(full)
                return full

    case = new_case(scenario["borrower"], scenario["profile"])

    # Ensure all sample docs exist; auto-generate the synthetic 10-K
    SAMPLES_DIR.mkdir(exist_ok=True)
    acme_path = SAMPLES_DIR / "acme_sample_10k.txt"
    if not acme_path.exists():
        acme_path.write_text(_ACME_10K)

    for fname in scenario["docs"]:
        src = SAMPLES_DIR / fname
        if not src.exists():
            continue
        # Copy into uploads/ so the case has its own private copy
        dest = UPLOAD_DIR / f"{case['id']}_{uuid.uuid4().hex[:6]}_{fname}"
        await asyncio.to_thread(shutil.copyfile, str(src), str(dest))

        parsed = await parse_document(dest)
        cls = classify(parsed["markdown"], fname)
        doc = add_document(case, filename=fname, stored_path=str(dest),
                           classification=cls, parsed=parsed)

        if not case.get("profile") and cls.get("borrower_profile"):
            case["profile"] = cls["borrower_profile"]

        schema_name = cls.get("type")
        if schema_name in EXTRACTION_SCHEMAS:
            try:
                extraction = await extract_with_schema(dest, schema_name)
                if extraction.get("ok"):
                    verified = verify_and_cite(extraction["data"], [doc])
                    doc["structured"] = {
                        "schema": schema_name,
                        "data": verified["data"],
                        "verified_fields": verified["kept"],
                        "unverified_fields": verified["dropped"],
                    }
            except Exception as e:
                doc["structured"] = {"schema": schema_name, "error": str(e)[:200]}

    case["checklist"] = evaluate_checklist(case["documents"], case.get("profile"))
    case["next_steps"] = compute_next_steps(case, case["checklist"], case.get("agent_results"))
    case["demo_scenario"] = scenario_id
    case["demo_title"] = scenario["title"]
    save_case(case)
    return case


async def prewarm_scenarios():
    """On server boot, ensure each demo scenario has a pre-parsed case on disk
    so the first click is instant. Runs in the background — failures are non-fatal.
    """
    for sid in SCENARIOS:
        try:
            from .case import list_cases, load_case
            already = any((load_case(c["id"]) or {}).get("demo_scenario") == sid
                          for c in list_cases())
            if not already:
                await setup_scenario(sid, fresh=True)
        except Exception as e:
            print(f"[prewarm] {sid} failed: {e}")
