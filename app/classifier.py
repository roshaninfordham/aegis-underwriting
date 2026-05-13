"""Document type classifier.

Heuristic + (optional) LLM. Returns the doc type + extracted metadata.
No hallucination: classification is deterministic from keyword scoring.
"""
import re
from typing import Any

DOC_TYPES = {
    "loan_disclosure": {
        "kw": ["truth in lending", "annual percentage rate", "apr", "finance charge",
               "amount financed", "total of payments", "prepayment", "payment schedule",
               "loan disclosure", "closing disclosure", "tila"],
        "label": "Loan Disclosure / TILA",
        "scope": "loan_terms",
        "weight": 1.0,
    },
    "loan_agreement": {
        "kw": ["credit agreement", "loan agreement", "event of default", "covenant",
               "promissory note", "security agreement", "borrower hereby"],
        "label": "Loan / Credit Agreement",
        "scope": "covenants",
        "weight": 1.0,
    },
    "tax_return_1040": {
        "kw": ["form 1040", "u.s. individual income tax return", "adjusted gross income",
               "filing status", "schedule 1", "schedule c", "taxable income"],
        "label": "Tax Return (Form 1040)",
        "scope": "consumer_income",
        "weight": 1.0,
    },
    "tax_return_1120": {
        "kw": ["form 1120", "u.s. corporation income tax return", "gross receipts", "schedule m-1"],
        "label": "Corporate Tax Return (1120)",
        "scope": "corporate_financials",
        "weight": 1.0,
    },
    "w2": {
        "kw": ["form w-2", "wage and tax statement", "wages, tips, other compensation",
               "social security wages", "medicare wages"],
        "label": "W-2 Wage Statement",
        "scope": "consumer_income",
        "weight": 1.0,
    },
    "pay_stub": {
        "kw": ["pay stub", "earnings statement", "gross pay", "net pay", "ytd", "pay period",
               "federal withholding"],
        "label": "Pay Stub",
        "scope": "consumer_income",
        "weight": 0.9,
    },
    "bank_statement": {
        "kw": ["statement period", "beginning balance", "ending balance", "deposits and credits",
               "withdrawals and debits", "overdraft", "account summary"],
        "label": "Bank Statement",
        "scope": "consumer_cashflow",
        "weight": 0.9,
    },
    "10k": {
        "kw": ["form 10-k", "annual report pursuant to section 13", "item 1a. risk factors",
               "management's discussion and analysis", "consolidated balance sheet"],
        "label": "SEC Form 10-K",
        "scope": "corporate_financials",
        "weight": 1.0,
    },
    "10q": {
        "kw": ["form 10-q", "quarterly report pursuant", "three months ended"],
        "label": "SEC Form 10-Q",
        "scope": "corporate_financials",
        "weight": 1.0,
    },
    "audited_financials": {
        "kw": ["independent auditor", "auditor's report", "in our opinion", "gaap",
               "audited financial statements"],
        "label": "Audited Financial Statements",
        "scope": "corporate_financials",
        "weight": 1.0,
    },
    "credit_report": {
        "kw": ["credit report", "fico", "vantagescore", "tradeline", "credit utilization",
               "experian", "transunion", "equifax"],
        "label": "Credit Report",
        "scope": "consumer_credit",
        "weight": 1.0,
    },
    "balance_sheet": {
        "kw": ["balance sheet", "total assets", "total liabilities", "stockholders' equity",
               "current liabilities", "current assets"],
        "label": "Balance Sheet",
        "scope": "corporate_financials",
        "weight": 0.7,
    },
    "income_statement": {
        "kw": ["statement of operations", "income statement", "net revenue", "cost of revenue",
               "operating expenses", "operating income"],
        "label": "Income Statement",
        "scope": "corporate_financials",
        "weight": 0.7,
    },
}

# Borrower profile inference from doc scope
SCOPE_PROFILE = {
    "loan_terms": None,
    "covenants": None,
    "corporate_financials": "commercial",
    "consumer_income": "consumer",
    "consumer_cashflow": "consumer",
    "consumer_credit": "consumer",
}


def classify(markdown: str, filename: str = "") -> dict[str, Any]:
    """Score each known doc type by keyword presence + filename hints."""
    lower = (markdown or "")[:8000].lower()
    fname = filename.lower()
    scores: dict[str, float] = {}
    matched_kw: dict[str, list[str]] = {}

    for dtype, spec in DOC_TYPES.items():
        s = 0.0
        hits = []
        for kw in spec["kw"]:
            if kw in lower:
                s += spec["weight"]
                hits.append(kw)
        # filename hint
        if dtype in fname or dtype.replace("_", "-") in fname or dtype.replace("_", " ") in fname:
            s += 1.5
            hits.append(f"filename:{dtype}")
        if s > 0:
            scores[dtype] = s
            matched_kw[dtype] = hits

    if not scores:
        return {
            "type": "unknown",
            "label": "Unclassified Document",
            "scope": "unknown",
            "borrower_profile": None,
            "confidence": 0.0,
            "matched_keywords": [],
        }

    top = max(scores.items(), key=lambda kv: kv[1])
    total = sum(scores.values())
    confidence = round(top[1] / max(total, 1.0), 2)
    spec = DOC_TYPES[top[0]]
    return {
        "type": top[0],
        "label": spec["label"],
        "scope": spec["scope"],
        "borrower_profile": SCOPE_PROFILE.get(spec["scope"]),
        "confidence": confidence,
        "matched_keywords": matched_kw[top[0]][:8],
        "alternatives": [
            {"type": k, "score": round(v, 1)}
            for k, v in sorted(scores.items(), key=lambda kv: -kv[1])[1:4]
        ],
    }
