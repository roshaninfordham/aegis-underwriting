"""Citation helpers — every extracted fact carries proof.

The no-hallucination contract: if a value is shown to the user, there is a
verifiable snippet in one of the case's documents. The LLM is never allowed
to *generate* a value — only to paraphrase facts that already have citations.
"""
import re
from typing import Any


def find_citation(documents: list[dict], pattern: str, *, flags: int = re.I,
                  context_chars: int = 90) -> dict[str, Any] | None:
    """Search the case's documents for the first regex match.

    Returns: {value, doc_id, filename, snippet, context} or None.
    """
    rx = re.compile(pattern, flags)
    for d in documents:
        md = d.get("markdown", "")
        m = rx.search(md)
        if m:
            start = max(0, m.start() - context_chars)
            end = min(len(md), m.end() + context_chars)
            return {
                "doc_id": d["id"],
                "filename": d["filename"],
                "snippet": m.group(0),
                "context": md[start:end].strip(),
                "value": m.group(1) if m.groups() else m.group(0),
            }
    return None


def locate_line(documents: list[dict], snippet: str) -> dict[str, Any] | None:
    """Find which line of which document contains a snippet.
    Used by read_line SSE events so the UI can highlight the exact line.
    """
    if not snippet:
        return None
    snip = snippet.strip()[:60].lower()
    for d in documents:
        md = d.get("markdown") or ""
        lower = md.lower()
        idx = lower.find(snip)
        if idx < 0:
            continue
        # Find which line index this character offset falls on
        line_idx = md.count("\n", 0, idx)
        # Pull surrounding text
        lines = md.splitlines()
        line_text = lines[line_idx] if line_idx < len(lines) else ""
        return {
            "doc_id": d["id"],
            "filename": d["filename"],
            "line_idx": line_idx,
            "line_text": line_text,
        }
    return None


def find_numeric(documents: list[dict], *keywords: str) -> dict[str, Any] | None:
    """Find a number near any of the given keywords, with citation."""
    NUM = r"\$?\s*([\d,]+(?:\.\d+)?)\s*(million|billion|m\b|b\b|k\b|thousand|%)?"
    MULT = {"million": 1e6, "billion": 1e9, "m": 1e6, "b": 1e9, "k": 1e3,
            "thousand": 1e3, "%": 0.01, "": 1.0, None: 1.0}
    for d in documents:
        md = d.get("markdown", "")
        for kw in keywords:
            pat = rf"({kw})[^\n\d$]{{0,40}}{NUM}"
            m = re.search(pat, md, re.I)
            if m:
                try:
                    raw = float(m.group(2).replace(",", ""))
                    unit = (m.group(3) or "").lower() or None
                    val = raw * MULT.get(unit, 1.0)
                    start = max(0, m.start() - 80)
                    end = min(len(md), m.end() + 80)
                    return {
                        "value": val,
                        "raw": m.group(2),
                        "unit": unit,
                        "doc_id": d["id"],
                        "filename": d["filename"],
                        "snippet": m.group(0).strip(),
                        "context": md[start:end].strip(),
                    }
                except ValueError:
                    continue
    return None


def find_phrase(documents: list[dict], phrase: str, *, context_chars: int = 140) -> list[dict]:
    """All occurrences of a phrase across all docs, with citations."""
    out = []
    pl = phrase.lower()
    for d in documents:
        md = d.get("markdown", "")
        lower = md.lower()
        idx = 0
        while True:
            i = lower.find(pl, idx)
            if i < 0:
                break
            start = max(0, i - context_chars)
            end = min(len(md), i + len(phrase) + context_chars)
            out.append({
                "doc_id": d["id"],
                "filename": d["filename"],
                "snippet": md[i:i + len(phrase)],
                "context": md[start:end].strip(),
            })
            idx = i + len(phrase)
    return out
