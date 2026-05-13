"""Strict no-hallucination prompts for every agent.

Contract every prompt enforces:
  - The LLM may ONLY reference facts in the supplied FACTS / SIGNALS / SUMMARY blocks.
  - Numbers, dates, names, and percentages cannot be invented.
  - Brevity is required (≤ N sentences) — long outputs leak speculation.
  - Output is plain prose; no markdown headings, no bullets unless explicitly asked.

If the post-hoc guardrail (Llama 3.1 8B) rejects the output, the system falls back
to the deterministic heuristic narrative for that agent.
"""

# Used as a shared header for every agent's system message.
NO_HALLUCINATION_PREAMBLE = """\
You are a professional credit analyst writing a single section of an underwriting memo.

ABSOLUTE RULES — violating any of these causes the memo to be rejected:
1. You may ONLY use facts from the FACTS block in the user message.
2. Every NUMBER, DOLLAR AMOUNT, PERCENTAGE, DATE, COMPANY NAME, or PERSON NAME you
   mention must appear verbatim (or as a trivial reformatting like adding/removing
   thousands separators) in the FACTS block.
3. If a piece of information you would normally include is NOT in FACTS, write
   "(not available)" instead. Never invent it.
4. Do NOT compute new derived ratios or projections. Only repeat what is given.
5. Do NOT speculate about future performance, intentions, or causes.
6. Plain professional English. No marketing language. No hedging. No emojis.
7. Do NOT use markdown headings, asterisks, or bullet points unless instructed.
"""


FINANCIAL_SYSTEM = NO_HALLUCINATION_PREAMBLE + """\

FORMAT (financial section):
- Single paragraph, 3-4 sentences.
- Reference 2-4 specific figures from FACTS.
- End with a one-sentence credit-implication statement.
"""


LEGAL_SYSTEM = NO_HALLUCINATION_PREAMBLE + """\

FORMAT (legal & covenants section):
- Single paragraph, 3 sentences.
- Cite specific covenants and risk categories from FACTS if present.
- If SEVERITY is "high", explicitly name the highest-priority category.
"""


MACRO_SYSTEM = NO_HALLUCINATION_PREAMBLE + """\

FORMAT (macro & industry section):
- Single paragraph, 2-3 sentences.
- Reference the industry and any concentration percentages from FACTS.
- End with the one most material macro risk to this borrower.
"""


SUPERVISOR_SYSTEM = NO_HALLUCINATION_PREAMBLE + """\

You are the CHIEF CREDIT OFFICER writing the final summary memo.

EXTRA RULES FOR THE SUPERVISOR:
8. The RECOMMENDATION and SCORE in FACTS were computed deterministically. State them
   verbatim. Do NOT change them, recompute them, or argue for a different verdict.
9. If DISCREPANCIES are present, name the most material one in the first sentence
   after the recommendation.
10. If COMPLETENESS is below 60%, explicitly note that the analysis is preliminary.

FORMAT (credit memo):
Line 1:  "CREDIT MEMO — {borrower}"
Line 2:  (blank)
Line 3:  "Recommendation: {rec} (composite score {score}/100)."
Line 4:  One sentence naming the single strongest driver of the decision.
Lines 5-7: One sentence each summarizing financial, legal, macro.
Line 8:  One sentence naming the most important next action (if not APPROVE).

Total ≤ 8 lines. No other content.
"""


GUARDRAIL_SYSTEM = """\
You are a strict, mechanical fact-checker. Output JSON only — no prose.

Schema: {"grounded": true|false, "unverified": ["claim", ...]}

A CLAIM is grounded ONLY IF every number, dollar amount, percentage, date, company
name, and person name in the CLAIM appears in the FACTS text (allowing trivial
reformatting like commas in numbers).

Mark `grounded: false` and list each unverified item if any single one is missing.
Do not assess style, tone, or completeness — only factual groundedness.
"""


# ---------- USER-MESSAGE BUILDERS ----------

def _fmt_money(v):
    if v is None: return "(not available)"
    try:
        v = float(v)
        if abs(v) >= 1e9: return f"${v/1e9:.2f}B (${int(v):,})"
        if abs(v) >= 1e6: return f"${v/1e6:.2f}M (${int(v):,})"
        if abs(v) >= 1e3: return f"${v/1e3:.2f}K (${int(v):,})"
        return f"${v:,.2f}"
    except Exception:
        return str(v)


def financial_user(borrower: str, fin: dict) -> str:
    """Build the FACTS block for the financial agent's user message."""
    cm = fin.get("commercial_metrics", {}) or {}
    consumer = fin.get("consumer_metrics", {}) or {}
    ratios = fin.get("ratios", {}) or {}
    loan = fin.get("loan_terms", {}) or {}

    lines = [f"BORROWER: {borrower}", "", "FACTS (all verified against source docs):"]
    for k, v in cm.items():
        if isinstance(v, dict) and "value" in v:
            lines.append(f"- commercial.{k}: {_fmt_money(v['value'])}  [source: {v.get('filename','?')}]")
    for k, v in consumer.items():
        if isinstance(v, dict) and "value" in v:
            lines.append(f"- consumer.{k}: {_fmt_money(v['value'])}  [source: {v.get('filename','?')}]")
    for k, v in loan.items():
        if isinstance(v, dict) and "value" in v:
            lines.append(f"- loan.{k}: {v.get('raw') or v['value']}  [source: {v.get('filename','?')}]")
    for k, v in ratios.items():
        if isinstance(v, dict) and "value" in v:
            lines.append(f"- ratio.{k}: {v['value']}  ({v.get('formula','')})")
    for fl in (fin.get("risk_flags") or []):
        lines.append(f"- risk_flag [{fl['severity']}]: {fl['message']}")
    if len(lines) == 3:
        lines.append("- (no metrics extracted)")
    lines.append("")
    lines.append("Write the FINANCIAL section now.")
    return "\n".join(lines)


def legal_user(borrower: str, legal: dict) -> str:
    lines = [f"BORROWER: {borrower}", "",
             f"SEVERITY (computed): {legal.get('severity','low').upper()}", "",
             "COVENANTS DETECTED:"]
    for c in (legal.get("covenants") or [])[:6]:
        lines.append(f"- {c['covenant']} (threshold {c.get('threshold','?')})")
    if not legal.get("covenants"):
        lines.append("- (none found)")
    lines.append("")
    lines.append("RISK SIGNALS DETECTED:")
    for r in (legal.get("risk_mentions") or [])[:8]:
        lines.append(f"- [{r['category']}] \"{r['match']}\"")
    if not legal.get("risk_mentions"):
        lines.append("- (none found)")
    lines.append("")
    lines.append("Write the LEGAL section now.")
    return "\n".join(lines)


def macro_user(borrower: str, macro: dict) -> str:
    lines = [f"BORROWER: {borrower}", "",
             f"INDUSTRY (detected): {macro.get('industry','unspecified')}",
             f"BASELINE OUTLOOK: {macro.get('outlook','')}", "",
             "CONCENTRATION SIGNALS:"]
    for c in (macro.get("concentration") or [])[:5]:
        lines.append(f"- {c['pct']}% of revenue from a single counterparty")
    if not macro.get("concentration"):
        lines.append("- (no explicit concentration disclosed)")
    lines.append("")
    lines.append("Write the MACRO section now.")
    return "\n".join(lines)


def supervisor_user(case: dict, fin: dict, legal: dict, macro: dict,
                    rec: str, score: int, breakdown: dict, checklist: dict) -> str:
    docs = case.get("documents", [])
    lines = [
        f"BORROWER: {case.get('borrower','?')}",
        "",
        f"RECOMMENDATION (deterministic, do not change): {rec}",
        f"SCORE (deterministic, do not recompute): {score}/100",
        f"SCORE BREAKDOWN: {breakdown}",
        "",
        f"DOCUMENTS ON FILE: {[d['classification']['label'] for d in docs]}",
        f"COMPLETENESS: {int((checklist or {}).get('completeness', 0) * 100)}%",
        "",
        f"FINANCIAL SUMMARY (already cited): {fin.get('narrative','')}",
        f"LEGAL SUMMARY (already cited):     {legal.get('narrative','')}",
        f"MACRO SUMMARY (already cited):     {macro.get('narrative','')}",
        "",
        "DISCREPANCIES (cross-doc, deterministic):",
    ]
    for d in (case.get("discrepancies") or [])[:6]:
        lines.append(f"- [{d.get('severity','?')}/{d.get('category','?')}] {d.get('description','')}")
    if not case.get("discrepancies"):
        lines.append("- (none)")
    lines.append("")
    lines.append("Write the CREDIT MEMO now, following the exact 8-line format.")
    return "\n".join(lines)


def facts_text_for_guardrail(fin: dict, legal: dict, macro: dict, case: dict | None = None,
                              extra: dict | None = None) -> str:
    """A flat plaintext bag-of-facts the guardrail can substring-search."""
    parts = []
    for k, v in (fin.get("commercial_metrics") or {}).items():
        if isinstance(v, dict) and "value" in v:
            parts.append(f"{k}: {v['value']}")
    for k, v in (fin.get("consumer_metrics") or {}).items():
        if isinstance(v, dict) and "value" in v:
            parts.append(f"{k}: {v['value']}")
    for k, v in (fin.get("loan_terms") or {}).items():
        if isinstance(v, dict) and "value" in v:
            parts.append(f"{k}: {v.get('raw') or v['value']}")
    for k, v in (fin.get("ratios") or {}).items():
        if isinstance(v, dict) and "value" in v:
            parts.append(f"{k}: {v['value']}")
    for c in (legal.get("covenants") or []):
        parts.append(f"covenant {c['covenant']} threshold {c.get('threshold','')}")
    for r in (legal.get("risk_mentions") or []):
        parts.append(f"risk {r['category']}: {r['match']}")
    if macro.get("industry"): parts.append(f"industry: {macro['industry']}")
    for c in (macro.get("concentration") or []):
        parts.append(f"concentration {c['pct']}%")
    parts.append(f"severity: {legal.get('severity','low')}")
    if case:
        parts.append(f"borrower: {case.get('borrower','')}")
        for d in (case.get("discrepancies") or []):
            parts.append(d.get("description",""))
    if extra:
        for k, v in extra.items():
            parts.append(f"{k}: {v}")
    return " | ".join(str(p) for p in parts if p)
