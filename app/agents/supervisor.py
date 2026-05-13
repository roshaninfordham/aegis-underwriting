"""Supervisor — synthesizes a cited memo and a defensible score.

Scoring is purely deterministic; the LLM (if present) only writes prose."""
from typing import Any

from ..config import HAS_LLM, HAS_NVIDIA, OPENAI_API_KEY, OPENAI_MODEL
from ..llm import complete as llm_complete
from ..llm import verify_grounded
from ..prompts import SUPERVISOR_SYSTEM, facts_text_for_guardrail, supervisor_user


def _score(case: dict, fin: dict, legal: dict, macro: dict, checklist: dict) -> tuple[str, int, dict]:
    """Returns (recommendation, score 0..100, breakdown)."""
    breakdown = {"base": 75}
    score = 75

    # Cross-doc discrepancies (court orders, name mismatches, etc.)
    for disc in case.get("discrepancies", []):
        sev = disc.get("severity", "medium")
        delta = -15 if sev == "high" else -7 if sev == "medium" else -3
        breakdown.setdefault("discrepancies", 0)
        breakdown["discrepancies"] += delta
        score += delta

    # Document completeness penalty / boost
    comp = checklist.get("completeness", 0.0)
    if comp < 0.4:
        delta = -25
        breakdown["incomplete_docs"] = delta
    elif comp < 0.7:
        delta = -10
        breakdown["partial_docs"] = delta
    else:
        delta = 0
    score += delta

    # Financial signals
    flags = fin.get("risk_flags", []) or []
    for f in flags:
        delta = -12 if f["severity"] == "high" else -6
        breakdown.setdefault("financial_flags", 0)
        breakdown["financial_flags"] += delta
        score += delta

    ratios = fin.get("ratios", {})
    if (ratios.get("dscr") or {}).get("value") is not None and ratios["dscr"]["value"] < 1.0:
        score -= 12; breakdown["dscr_below_1"] = -12
    if (ratios.get("leverage_ratio") or {}).get("value") is not None and ratios["leverage_ratio"]["value"] > 6:
        score -= 10; breakdown["leverage_above_6"] = -10

    # Legal severity
    sev = legal.get("severity", "low")
    if sev == "high":
        score -= 22; breakdown["legal_severity_high"] = -22
    elif sev == "medium":
        score -= 8; breakdown["legal_severity_medium"] = -8

    # Macro concentration
    nc = len(macro.get("concentration", []) or [])
    if nc:
        delta = -3 * min(4, nc)
        score += delta
        breakdown["concentration"] = delta

    score = max(0, min(100, score))
    breakdown["final"] = score

    if comp < 0.5 and not (sev == "high"):
        rec = "DEFER — REQUEST ADDITIONAL DATA"
    elif score >= 80:
        rec = "APPROVE"
    elif score >= 62:
        rec = "APPROVE WITH CONDITIONS"
    elif score >= 40:
        rec = "DEFER — REQUEST ADDITIONAL DATA"
    else:
        rec = "DECLINE"
    return rec, score, breakdown


async def synthesize(case: dict, fin: dict, legal: dict, macro: dict,
                     enrichments: dict, checklist: dict) -> dict[str, Any]:
    rec, score, breakdown = _score(case, fin, legal, macro, checklist)
    company = case.get("borrower", "(unnamed)")

    # OFAC hard-stop
    if (enrichments.get("ofac_sdn") or {}).get("match"):
        rec = "DECLINE"
        score = 0
        breakdown["ofac_match"] = "hard-stop"

    docs_list = ", ".join(d["classification"]["label"] for d in case.get("documents", []))
    heuristic_memo = (
        f"CREDIT MEMO — {company}\n\n"
        f"Recommendation: {rec} (composite score {score}/100).\n"
        f"Documents reviewed: {docs_list}.\n"
        f"Document completeness: {int(checklist.get('completeness',0)*100)}%.\n\n"
        f"FINANCIAL: {fin.get('narrative')}\n\n"
        f"LEGAL: {legal.get('narrative')}\n\n"
        f"MACRO: {macro.get('narrative')}"
    )

    memo = heuristic_memo
    llm_used = False
    guardrail_result = None
    if HAS_NVIDIA:
        try:
            llm_out = await llm_complete(
                system=SUPERVISOR_SYSTEM,
                user=supervisor_user(case, fin, legal, macro, rec, score, breakdown, checklist),
                temperature=0.1, max_tokens=500,
            )
            if llm_out:
                facts_blob = facts_text_for_guardrail(
                    fin, legal, macro, case,
                    extra={"recommendation": rec, "score": score,
                           "completeness": int((checklist or {}).get("completeness", 0) * 100)},
                )
                guardrail_result = await verify_grounded(llm_out, facts_blob)
                if guardrail_result.get("grounded"):
                    memo = llm_out
                    llm_used = True
        except Exception as e:
            guardrail_result = {"grounded": False, "reason": f"llm error: {e}"}

    return {
        "agent": "supervisor",
        "company": company,
        "recommendation": rec,
        "score": score,
        "breakdown": breakdown,
        "memo": memo,
        "llm_used": llm_used,
        "guardrail": guardrail_result,
    }
