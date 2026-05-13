"""Required-documents engine + next-step recommender.

The single source of truth for what an underwriter still needs.
Drives the 'Next Steps' panel and the completeness bar in the UI.
"""
from typing import Any

CONSUMER_REQUIRED = [
    ("tax_return_1040", "Most recent personal tax return (Form 1040)",
     "Confirms annual gross income and filing status."),
    ("w2", "W-2 from primary employer",
     "Verifies employer-reported wages and YTD earnings."),
    ("pay_stub", "Two most recent pay stubs",
     "Confirms current gross monthly income and deductions."),
    ("bank_statement", "Three months of bank statements",
     "Reveals cash-flow stability, overdrafts, deposit volatility."),
    ("credit_report", "Consent for soft credit pull (or upload credit report)",
     "Pulls FICO + tradelines without a hard inquiry."),
]

COMMERCIAL_REQUIRED = [
    ("10k", "Annual report (10-K) or audited financials (3 years)",
     "Verified historical revenue, EBITDA, debt, equity."),
    ("loan_agreement", "Existing loan agreements / credit facilities",
     "Reveals covenants, cross-default clauses, security interests."),
    ("income_statement", "Latest income statement (TTM or YTD)",
     "Current-period profitability run rate."),
    ("balance_sheet", "Most recent balance sheet",
     "Liquidity, leverage, working capital position."),
    ("tax_return_1120", "Two years of corporate tax returns (Form 1120)",
     "Cross-checks book-vs-tax reconciliation."),
]


def evaluate(documents: list[dict], profile: str | None) -> dict[str, Any]:
    """Return {required, have, missing, completeness}.

    `documents` is a list of case documents (each with `classification.type`).
    `profile` is "consumer" | "commercial" | None.
    """
    if not profile:
        # Infer from majority profile of classified docs
        profile_counts: dict[str, int] = {}
        for d in documents:
            p = (d.get("classification") or {}).get("borrower_profile")
            if p:
                profile_counts[p] = profile_counts.get(p, 0) + 1
        profile = max(profile_counts, key=profile_counts.get) if profile_counts else "commercial"

    spec = CONSUMER_REQUIRED if profile == "consumer" else COMMERCIAL_REQUIRED
    have_types = {(d.get("classification") or {}).get("type") for d in documents}

    items = []
    have_count = 0
    for t, label, why in spec:
        has = t in have_types
        if has:
            have_count += 1
        items.append({
            "type": t,
            "label": label,
            "why": why,
            "have": has,
        })

    completeness = round(have_count / len(spec), 2) if spec else 0.0
    return {
        "profile": profile,
        "items": items,
        "have_count": have_count,
        "needed_count": len(spec) - have_count,
        "completeness": completeness,
    }


def next_steps(case: dict, checklist: dict, agent_results: dict | None = None) -> list[dict]:
    """Generate explicit, actionable next steps.

    Returns a list of {priority, action, reason} dicts. Priority is 1 (must) - 3 (nice).
    """
    steps: list[dict] = []
    missing = [i for i in checklist["items"] if not i["have"]]

    # 1. Missing documents (top priority)
    for m in missing[:3]:
        steps.append({
            "priority": 1,
            "action": f"Provide: {m['label']}",
            "reason": m["why"],
            "kind": "upload",
            "doc_type": m["type"],
        })

    # Cross-document discrepancies → top-priority action items
    for disc in (case.get("discrepancies") or [])[:3]:
        cat = disc.get("category", "other")
        action_map = {
            "wage_garnishment": "Request explanation for court-ordered wage garnishment",
            "tax_levy": "Request IRS levy release or payment-plan documentation",
            "child_support": "Request child-support order documentation",
            "name_mismatch": "Resolve borrower-name inconsistency across documents",
            "address_mismatch": "Resolve address inconsistency across documents",
            "income_mismatch": "Reconcile income figures across docs",
        }
        steps.append({
            "priority": 1,
            "action": action_map.get(cat, f"Resolve discrepancy: {cat}"),
            "reason": disc.get("description", ""),
            "kind": "investigate",
        })

    # 2. If any agent flagged a high-severity item that lacks corroborating doc, ask
    if agent_results:
        legal = agent_results.get("legal", {})
        if legal.get("severity") == "high":
            steps.append({
                "priority": 1,
                "action": "Investigate flagged legal events",
                "reason": "High-severity legal signals were detected (going-concern, default, restructuring). Request explanatory memo from borrower's counsel.",
                "kind": "investigate",
            })

        fin = agent_results.get("financial", {})
        metrics = fin.get("metrics", {})
        if metrics and metrics.get("revenue") is None and checklist["profile"] == "commercial":
            steps.append({
                "priority": 2,
                "action": "Request a clean income statement",
                "reason": "Revenue figure could not be extracted from current docs.",
                "kind": "upload",
                "doc_type": "income_statement",
            })

    # 3. Always: soft credit pull (consumer) or SEC EDGAR enrichment (commercial)
    if checklist["profile"] == "consumer":
        steps.append({
            "priority": 2,
            "action": "Authorize soft credit pull",
            "reason": "Soft pulls do not affect FICO score and surface tradelines, utilization, and recent inquiries.",
            "kind": "consent",
        })
    else:
        steps.append({
            "priority": 3,
            "action": "Confirm ticker / CIK to enable SEC EDGAR enrichment",
            "reason": "We can auto-pull all public filings (10-K, 10-Q, 8-K) for free.",
            "kind": "consent",
        })

    # If complete, the final step
    if checklist["completeness"] >= 0.99 and (not agent_results or
                                              agent_results.get("supervisor", {}).get("score", 0) >= 60):
        steps = [{
            "priority": 1,
            "action": "Finalize and route to credit committee",
            "reason": "All required documents collected; risk signals reconciled.",
            "kind": "approve",
        }]

    return sorted(steps, key=lambda s: s["priority"])
