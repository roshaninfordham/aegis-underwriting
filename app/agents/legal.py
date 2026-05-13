"""Legal / Risk Agent — every flag cites a source snippet."""
import re
from typing import Any

from ..citations import find_phrase
from ..config import HAS_LLM, HAS_NVIDIA, OPENAI_API_KEY, OPENAI_MODEL
from ..llm import complete as llm_complete
from ..llm import verify_grounded
from ..prompts import LEGAL_SYSTEM, facts_text_for_guardrail, legal_user


COVENANT_PATTERNS = [
    (r"debt[- ]service[- ]coverage[- ]ratio[^.]{0,80}?(\d+(?:\.\d+)?)", "DSCR covenant"),
    (r"leverage[^.]{0,40}(?:not exceed|less than|below)[^.]{0,40}?(\d+(?:\.\d+)?)", "Leverage covenant"),
    (r"minimum[^.]{0,30}(?:net worth|tangible net worth|liquidity)[^.]{0,40}?\$?([\d,]+)", "Minimum net worth"),
    (r"current ratio[^.]{0,40}?(\d+(?:\.\d+)?)", "Current ratio covenant"),
]

RISK_PHRASES = {
    "going_concern": ["going concern", "substantial doubt"],
    "litigation": ["material litigation", "pending lawsuit", "class action", "judgment against"],
    "default": ["event of default", "cross-default", "acceleration of"],
    "restructuring": ["restructuring", "chapter 11", "bankruptcy"],
    "auditor_change": ["resignation of auditor", "change of auditor"],
    "ofac_sanction": ["ofac", "specially designated"],
}


def _scan_covenants(documents: list[dict]) -> list[dict]:
    out = []
    for d in documents:
        md = d.get("markdown", "")
        for pat, label in COVENANT_PATTERNS:
            for m in re.finditer(pat, md, re.I):
                start = max(0, m.start() - 80)
                end = min(len(md), m.end() + 80)
                out.append({
                    "covenant": label,
                    "threshold": m.group(1) if m.groups() else None,
                    "citation": {
                        "doc_id": d["id"],
                        "filename": d["filename"],
                        "snippet": m.group(0).strip(),
                        "context": md[start:end].strip(),
                    },
                })
    return out[:12]


def _scan_risks(documents: list[dict]) -> list[dict]:
    out = []
    for category, phrases in RISK_PHRASES.items():
        for phrase in phrases:
            hits = find_phrase(documents, phrase)
            for h in hits:
                out.append({
                    "category": category,
                    "match": phrase,
                    "citation": h,
                })
    return out[:15]


async def analyze_legal(case: dict, stream_mode: bool = False) -> dict[str, Any]:
    docs = case.get("documents", [])
    covenants = _scan_covenants(docs)
    risks = _scan_risks(docs)

    categories = {r["category"] for r in risks}
    severity = "high" if categories & {"going_concern", "default", "restructuring", "ofac_sanction"} \
        else ("medium" if risks else "low")

    # Heuristic fallback
    if not covenants and not risks:
        heuristic = "No covenants or material risk language found in the current document set."
    else:
        heuristic = (
            f"Detected {len(covenants)} covenant clause(s) and {len(risks)} risk mention(s). "
            + (f"Categories: {', '.join(sorted(categories))}." if categories else "")
        )

    company = case.get("borrower", "")
    narrative = heuristic
    llm_used = False
    guardrail_result = None
    legal_partial = {
        "covenants": covenants, "risk_mentions": risks,
        "categories": sorted(categories), "severity": severity,
    }
    if (not stream_mode) and HAS_NVIDIA and (covenants or risks):
        try:
            llm_out = await llm_complete(
                system=LEGAL_SYSTEM,
                user=legal_user(company, legal_partial),
                temperature=0.1, max_tokens=280,
            )
            if llm_out:
                facts_blob = facts_text_for_guardrail({}, legal_partial, {})
                guardrail_result = await verify_grounded(llm_out, facts_blob)
                if guardrail_result.get("grounded"):
                    narrative = llm_out
                    llm_used = True
        except Exception as e:
            guardrail_result = {"grounded": False, "reason": f"llm error: {e}"}

    return {
        "agent": "legal",
        "covenants": covenants,
        "risk_mentions": risks,
        "categories": sorted(categories),
        "severity": severity,
        "narrative": narrative,
        "llm_used": llm_used,
        "guardrail": guardrail_result,
    }
