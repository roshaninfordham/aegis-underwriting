"""Financial Agent — routes by document type, returns cited facts.

For commercial: DSCR, leverage, liquidity from 10-K / audited / income statement.
For consumer: gross income, FICO, DTI from W-2 / pay stub / 1040 / credit report.
For loan disclosures: APR, principal, monthly payment, term — informs affordability.
"""
from typing import Any

from ..citations import find_numeric, find_citation
from ..config import HAS_LLM, HAS_NVIDIA, OPENAI_API_KEY, OPENAI_MODEL
from ..llm import complete as llm_complete
from ..llm import verify_grounded
from ..prompts import FINANCIAL_SYSTEM, facts_text_for_guardrail, financial_user


def _commercial_metrics(documents: list[dict]) -> dict[str, Any]:
    """Extract corporate financial metrics with citations."""
    fields = {
        "revenue": ("total revenue", "net revenue", "net sales", "total sales"),
        "ebitda": ("ebitda", "operating income", "income from operations"),
        "total_debt": ("total debt", "long-term debt", "long term debt", "total liabilities"),
        "interest_expense": ("interest expense", "interest paid"),
        "cash": ("cash and cash equivalents", "cash and equivalents"),
        "net_income": ("net income", "net earnings"),
    }
    cited: dict[str, Any] = {}
    for name, kws in fields.items():
        c = find_numeric(documents, *kws)
        if c:
            cited[name] = c
    return cited


def _consumer_metrics(documents: list[dict]) -> dict[str, Any]:
    cited: dict[str, Any] = {}

    # First — pull from structured extractions if any pay stubs are present.
    pay_stubs = [d for d in documents
                 if (d.get("structured") or {}).get("schema") == "pay_stub"]
    brokerage = [d for d in documents
                 if (d.get("structured") or {}).get("schema") in ("brokerage_statement", "bank_statement")]

    def _unwrap(v):
        return v.get("value") if isinstance(v, dict) and "value" in v else v
    def _cite(v):
        return v.get("cite") if isinstance(v, dict) else None

    if pay_stubs:
        # Sum gross pay across stubs; multiply by frequency to derive monthly + annual
        gross_pays = []
        ytd_total = 0.0
        ytd_cite = None
        monthly_obligations = 0.0
        employers = []
        for d in pay_stubs:
            data = d["structured"]["data"]
            g = _unwrap(data.get("gross_pay"))
            freq = _unwrap(data.get("pay_frequency", ""))
            if g is not None:
                mult = {"weekly": 52, "bi-weekly": 26, "semi-monthly": 24, "monthly": 12}.get(
                    (freq or "").lower(), 24)
                annual = float(g) * mult
                gross_pays.append({"value": annual, "raw": str(annual),
                                   "doc_id": d["id"], "filename": d["filename"],
                                   "snippet": str(g), "context": f"Gross pay {g} × {mult}/yr"})
            ytd = _unwrap(data.get("ytd_gross_income"))
            if ytd:
                ytd_total += float(ytd)
                ytd_cite = _cite(data.get("ytd_gross_income"))
            # Court-ordered deductions count as monthly obligations
            for ded in (data.get("deductions") or []):
                co = _unwrap(ded.get("is_court_ordered"))
                amt = _unwrap(ded.get("amount"))
                if co and amt:
                    # paystub amount × frequency / 12 = monthly
                    mult = {"weekly": 52, "bi-weekly": 26, "semi-monthly": 24, "monthly": 12}.get(
                        (freq or "").lower(), 24)
                    monthly_obligations += float(amt) * mult / 12
            emp = _unwrap(data.get("employer_name"))
            if emp: employers.append(emp)

        if gross_pays:
            best = max(gross_pays, key=lambda g: g["value"])
            cited["annual_gross_income"] = best
        if ytd_total:
            cited["ytd_gross"] = {"value": ytd_total, "raw": str(ytd_total),
                                   "doc_id": (ytd_cite or {}).get("doc_id"),
                                   "filename": (ytd_cite or {}).get("filename", "pay stub"),
                                   "snippet": f"YTD gross ${ytd_total:,.2f}",
                                   "context": (ytd_cite or {}).get("context", "")}
        if monthly_obligations:
            cited["monthly_obligations"] = {"value": monthly_obligations,
                                              "raw": str(monthly_obligations),
                                              "doc_id": pay_stubs[0]["id"],
                                              "filename": pay_stubs[0]["filename"],
                                              "snippet": f"Court-ordered ${monthly_obligations:,.2f}/mo",
                                              "context": "Sum of court-ordered deductions × pay frequency"}

    if brokerage:
        total_assets = 0.0
        account_count = 0
        for d in brokerage:
            for a in (d["structured"]["data"].get("accounts") or []):
                v = _unwrap(a.get("total_account_value"))
                if v:
                    total_assets += float(v)
                    account_count += 1
        if total_assets:
            cited["total_liquid_assets"] = {
                "value": total_assets, "raw": str(total_assets),
                "doc_id": brokerage[0]["id"],
                "filename": brokerage[0]["filename"],
                "snippet": f"${total_assets:,.2f} across {account_count} account(s)",
                "context": f"Sum of total_account_value across {account_count} brokerage account(s)",
            }

    # Fallback / supplemental regex pass (catches W-2, 1040 etc.)
    pulls = {
        "annual_gross_income": ("adjusted gross income", "total income", "gross wages",
                                "wages, tips, other compensation"),
        "annual_taxable_income": ("taxable income",),
        "fico_score": ("fico score", "fico", "credit score", "vantagescore"),
    }
    for name, kws in pulls.items():
        if name in cited:
            continue
        c = find_numeric(documents, *kws)
        if c:
            cited[name] = c
    return cited


def _loan_terms(documents: list[dict]) -> dict[str, Any]:
    cited: dict[str, Any] = {}
    pulls = {
        "apr": ("annual percentage rate", "apr"),
        "principal": ("amount financed", "loan amount", "principal"),
        "total_of_payments": ("total of payments",),
        "finance_charge": ("finance charge",),
        "monthly_payment": ("monthly payment", "payment amount", "regular payment"),
        "term_months": ("term", "number of payments", "payment schedule"),
    }
    for name, kws in pulls.items():
        c = find_numeric(documents, *kws)
        if c:
            cited[name] = c
    return cited


def _derive_ratios(commercial: dict[str, Any], consumer: dict[str, Any] | None = None) -> dict[str, Any]:
    out = {}
    rev = (commercial.get("revenue") or {}).get("value")
    ebitda = (commercial.get("ebitda") or {}).get("value")
    debt = (commercial.get("total_debt") or {}).get("value")
    interest = (commercial.get("interest_expense") or {}).get("value")
    if ebitda and interest and interest > 0:
        out["dscr"] = {"value": round(ebitda / interest, 2), "formula": "EBITDA / Interest Expense"}
    if debt and ebitda and ebitda > 0:
        out["leverage_ratio"] = {"value": round(debt / ebitda, 2), "formula": "Total Debt / EBITDA"}
    if rev and ebitda:
        out["ebitda_margin"] = {"value": round(ebitda / rev * 100, 1), "formula": "EBITDA / Revenue (%)"}

    if consumer:
        annual = (consumer.get("annual_gross_income") or {}).get("value")
        monthly_obligations = (consumer.get("monthly_obligations") or {}).get("value")
        assets = (consumer.get("total_liquid_assets") or {}).get("value")
        if annual:
            monthly_income = annual / 12
            if monthly_obligations:
                out["dti"] = {"value": round(monthly_obligations / monthly_income * 100, 1),
                              "formula": "Monthly Obligations / Monthly Income (%)"}
            if assets:
                out["months_of_reserves"] = {
                    "value": round(assets / monthly_income, 1),
                    "formula": "Total Liquid Assets / Monthly Gross Income",
                }
            out["monthly_gross_income"] = {"value": round(monthly_income, 2),
                                            "formula": "Annual Gross / 12"}
    return out


def _risk_flags(metrics: dict, ratios: dict) -> list[dict]:
    flags = []
    dscr = (ratios.get("dscr") or {}).get("value")
    lev = (ratios.get("leverage_ratio") or {}).get("value")
    ni = (metrics.get("net_income") or {}).get("value")
    if dscr is not None and dscr < 1.25:
        flags.append({"severity": "high", "message": f"DSCR {dscr} below 1.25× covenant threshold"})
    if lev is not None and lev > 4.0:
        flags.append({"severity": "high", "message": f"Leverage {lev}× exceeds 4.0× threshold"})
    if ni is not None and ni < 0:
        flags.append({"severity": "medium", "message": "Net income negative — operating losses"})
    return flags


async def analyze_financial(case: dict, stream_mode: bool = False) -> dict[str, Any]:
    docs = case.get("documents", [])
    profile = case.get("profile")
    company = case.get("borrower", "(unnamed)")
    # Choose extraction lane
    has_loan_disclosure = any(d.get("classification", {}).get("type") == "loan_disclosure" for d in docs)
    has_commercial = any(d.get("classification", {}).get("scope") == "corporate_financials" for d in docs)
    has_consumer = any(d.get("classification", {}).get("scope") in ("consumer_income", "consumer_cashflow", "consumer_credit") for d in docs)

    commercial_metrics = _commercial_metrics(docs) if (has_commercial or profile == "commercial") else {}
    consumer_metrics = _consumer_metrics(docs) if (has_consumer or profile == "consumer") else {}
    loan_terms = _loan_terms(docs) if has_loan_disclosure else {}

    ratios = _derive_ratios(commercial_metrics, consumer_metrics)
    flags = _risk_flags(commercial_metrics, ratios)
    # Consumer-side risk flags
    dti = (ratios.get("dti") or {}).get("value")
    if dti is not None and dti > 50:
        flags.append({"severity": "high", "message": f"DTI {dti}% exceeds 50% threshold"})
    elif dti is not None and dti > 40:
        flags.append({"severity": "medium", "message": f"DTI {dti}% above 40% — pressure zone"})
    mor = (ratios.get("months_of_reserves") or {}).get("value")
    if mor is not None and mor < 2:
        flags.append({"severity": "medium", "message": f"Reserves {mor}× monthly income — thin liquidity cushion"})

    coverage = {
        "commercial_metrics_found": sum(1 for v in commercial_metrics.values() if v),
        "consumer_metrics_found": sum(1 for v in consumer_metrics.values() if v),
        "loan_terms_found": sum(1 for v in loan_terms.values() if v),
    }

    # Build the heuristic fallback narrative first — used if LLM unavailable
    # OR if the guardrail rejects the LLM output.
    bits = []
    if commercial_metrics:
        rev = (commercial_metrics.get("revenue") or {}).get("value")
        ebd = (commercial_metrics.get("ebitda") or {}).get("value")
        if rev: bits.append(f"Revenue ${rev/1e6:.1f}M")
        if ebd: bits.append(f"EBITDA ${ebd/1e6:.1f}M")
        if (ratios.get("dscr") or {}).get("value"):
            bits.append(f"DSCR {ratios['dscr']['value']}×")
        if (ratios.get("leverage_ratio") or {}).get("value"):
            bits.append(f"Leverage {ratios['leverage_ratio']['value']}×")
    if consumer_metrics:
        inc = (consumer_metrics.get("annual_gross_income") or {}).get("value")
        if inc: bits.append(f"Annual income ${inc/1e3:.1f}K")
    if loan_terms:
        apr = (loan_terms.get("apr") or {}).get("value")
        prin = (loan_terms.get("principal") or {}).get("value")
        if apr: bits.append(f"APR {apr}%")
        if prin: bits.append(f"Principal ${prin/1e3:.1f}K")
    heuristic_narrative = " · ".join(bits) if bits else (
        "Insufficient data: no income, balance-sheet, or P&L figures detected in the current document set."
    )

    # Try the LLM (Llama 3.3 70B) with strict prompt + guardrail
    narrative = heuristic_narrative
    llm_used = False
    guardrail_result = None
    if (not stream_mode) and HAS_NVIDIA and (commercial_metrics or consumer_metrics or loan_terms):
        fin_partial = {
            "commercial_metrics": commercial_metrics,
            "consumer_metrics": consumer_metrics,
            "loan_terms": loan_terms,
            "ratios": ratios,
            "risk_flags": flags,
        }
        try:
            llm_out = await llm_complete(
                system=FINANCIAL_SYSTEM,
                user=financial_user(company, fin_partial),
                temperature=0.1, max_tokens=350,
            )
            if llm_out:
                facts_blob = facts_text_for_guardrail(fin_partial, {}, {})
                guardrail_result = await verify_grounded(llm_out, facts_blob)
                if guardrail_result.get("grounded"):
                    narrative = llm_out
                    llm_used = True
        except Exception as e:
            guardrail_result = {"grounded": False, "reason": f"llm error: {e}"}

    return {
        "agent": "financial",
        "commercial_metrics": commercial_metrics,
        "consumer_metrics": consumer_metrics,
        "loan_terms": loan_terms,
        "ratios": ratios,
        "risk_flags": flags,
        "coverage": coverage,
        "narrative": narrative,
        "llm_used": llm_used,
        "guardrail": guardrail_result,
    }
