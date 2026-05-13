"""Macro Agent — industry, concentration, public enrichment context."""
import re
from typing import Any

from ..config import HAS_LLM, HAS_NVIDIA, OPENAI_API_KEY, OPENAI_MODEL
from ..llm import complete as llm_complete
from ..llm import verify_grounded
from ..prompts import MACRO_SYSTEM, facts_text_for_guardrail, macro_user


INDUSTRY_KEYWORDS = {
    "technology": ["software", "saas", "cloud computing", "artificial intelligence", "machine learning",
                   "semiconductor"],
    "energy": ["oil & gas", "petroleum", "exploration and production", "renewable energy", "utility"],
    "retail": ["retail stores", "consumer goods", "e-commerce", "merchandise"],
    "manufacturing": ["manufacturing", "industrial production", "factory", "assembly plant"],
    "healthcare": ["healthcare", "pharmaceutical", "medical device", "biotech", "hospital"],
    "financial_services": ["banking", "insurance", "financial services", "lending platform",
                           "asset management"],
    "real_estate": ["real estate", "reit", "property management", "commercial real estate"],
    "construction": ["construction", "contractor", "infrastructure"],
    "transportation": ["logistics", "trucking", "freight", "airline", "shipping"],
}

CONCENTRATION_PATTERNS = [
    r"top \w+ customers?[^.]*?(\d+)\s*%",
    r"(?:largest|major) customer[^.]*?(\d+)\s*%",
    r"(\d+)\s*%[^.]*?of (?:total )?revenue",
    r"single supplier[^.]*?(\d+)\s*%",
]


OUTLOOK = {
    "technology": "Sector pressured by elevated rates; SaaS multiples compressed but recurring revenue resilient.",
    "energy": "Cyclical commodity exposure; watch hedge book maturities and capex discipline.",
    "retail": "Consumer discretionary softening; inventory turn and same-store sales lead.",
    "manufacturing": "Supply chain normalizing; watch input cost inflation and order backlog.",
    "healthcare": "Generally defensive; reimbursement risk and FDA pipeline are swing factors.",
    "financial_services": "NIM-sensitive; deposit beta and credit losses dominate.",
    "real_estate": "Cap rate widening in commercial; lease-maturity wall is the tail risk.",
    "construction": "Backlog visibility ~12 months; watch labor cost inflation.",
    "transportation": "Freight rates cyclical; fuel costs and driver supply key.",
    "unspecified": "Industry could not be classified from current documents.",
}


def _detect_industry(documents: list[dict]) -> tuple[str, dict | None]:
    counts: dict[str, int] = {}
    cite: dict[str, dict] = {}
    for d in documents:
        lower = d.get("markdown", "").lower()
        for ind, kws in INDUSTRY_KEYWORDS.items():
            for kw in kws:
                if kw in lower:
                    counts[ind] = counts.get(ind, 0) + 1
                    if ind not in cite:
                        i = lower.find(kw)
                        cite[ind] = {
                            "doc_id": d["id"], "filename": d["filename"],
                            "snippet": kw, "context": d["markdown"][max(0, i-80):i+80].strip(),
                        }
    if not counts:
        return "unspecified", None
    top = max(counts, key=counts.get)
    return top, cite.get(top)


def _detect_concentration(documents: list[dict]) -> list[dict]:
    out = []
    for d in documents:
        md = d.get("markdown", "")
        for pat in CONCENTRATION_PATTERNS:
            for m in re.finditer(pat, md, re.I):
                try:
                    pct = int(m.group(1))
                    if 5 <= pct <= 100:
                        start = max(0, m.start() - 80)
                        end = min(len(md), m.end() + 80)
                        out.append({
                            "pct": pct,
                            "citation": {
                                "doc_id": d["id"], "filename": d["filename"],
                                "snippet": m.group(0).strip(),
                                "context": md[start:end].strip(),
                            },
                        })
                except Exception:
                    continue
    return out[:6]


async def analyze_macro(case: dict, stream_mode: bool = False) -> dict[str, Any]:
    docs = case.get("documents", [])
    company = case.get("borrower", "(unnamed)")
    industry, ind_cite = _detect_industry(docs)
    concentration = _detect_concentration(docs)
    outlook = OUTLOOK.get(industry, OUTLOOK["unspecified"])

    heuristic = outlook + (
        f" Customer/supplier concentration: {len(concentration)} signal(s) detected."
        if concentration else " No explicit concentration disclosed."
    )
    narrative = heuristic
    llm_used = False
    guardrail_result = None
    macro_partial = {"industry": industry, "concentration": concentration, "outlook": outlook}
    if (not stream_mode) and HAS_NVIDIA:
        try:
            llm_out = await llm_complete(
                system=MACRO_SYSTEM,
                user=macro_user(company, macro_partial),
                temperature=0.1, max_tokens=200,
            )
            if llm_out:
                facts_blob = facts_text_for_guardrail({}, {}, macro_partial)
                guardrail_result = await verify_grounded(llm_out, facts_blob)
                if guardrail_result.get("grounded"):
                    narrative = llm_out
                    llm_used = True
        except Exception as e:
            guardrail_result = {"grounded": False, "reason": f"llm error: {e}"}

    return {
        "agent": "macro",
        "industry": industry,
        "industry_citation": ind_cite,
        "concentration": concentration,
        "outlook": outlook,
        "narrative": narrative,
        "llm_used": llm_used,
        "guardrail": guardrail_result,
    }
