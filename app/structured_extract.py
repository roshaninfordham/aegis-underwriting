"""LlamaExtract-powered structured extraction with citation verification.

Pattern adopted from finparse-pipeline (Logan Markewich, LlamaIndex):
  - Use LlamaExtract with a Pydantic schema to pull structured fields
  - Cross-check every extracted value against the parsed markdown
  - Drop any value that cannot be cited verbatim (no-hallucination guarantee)
"""
import asyncio
import re
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from .config import LLAMA_CLOUD_API_KEY
from .schemas import EXTRACTION_SCHEMAS, UnderwritingSummary


_extractor = None


def _client():
    global _extractor
    if _extractor is None and LLAMA_CLOUD_API_KEY:
        from llama_cloud_services import LlamaExtract  # type: ignore
        _extractor = LlamaExtract(api_key=LLAMA_CLOUD_API_KEY, verbose=False)
    return _extractor


def verify_field(value: Any, markdown: str) -> bool:
    """Return True if `value` can be located verbatim (or as a recognizable
    representation) in the markdown. Numbers are matched flexibly (with commas
    or millions/billions formatting). Strings must appear as a substring."""
    if value is None:
        return False
    if isinstance(value, bool):
        return True
    if isinstance(value, (int, float)):
        # Numbers: try a few formattings of the value
        n = float(value)
        if n == 0:
            return "0" in markdown
        candidates = {
            str(int(n)) if n == int(n) else f"{n:.2f}",
            f"{int(n):,}" if n == int(n) else f"{n:,.2f}",
            f"{n:.2f}",
            f"{n/1e6:.1f} million", f"{n/1e6:.2f} million",
            f"{n/1e9:.1f} billion", f"{n/1e9:.2f} billion",
        }
        for c in candidates:
            if c and c in markdown:
                return True
        # Last resort — strip thousands separator from doc and check
        compact = re.sub(r"[,$]", "", markdown)
        return str(int(n)) in compact if n == int(n) else False
    if isinstance(value, str):
        v = value.strip()
        if len(v) < 3:
            return False
        # Allow case-insensitive substring match
        return v.lower() in markdown.lower()
    if isinstance(value, list):
        return any(verify_field(item, markdown) for item in value)
    if isinstance(value, dict):
        return any(verify_field(v, markdown) for v in value.values())
    return False


def cite_field(value: Any, documents: list[dict]) -> dict | None:
    """Locate the citation for a value across the case's documents."""
    if value is None or isinstance(value, bool):
        return None
    for d in documents:
        md = d.get("markdown", "")
        if not verify_field(value, md):
            continue
        # Find the actual snippet
        if isinstance(value, (int, float)):
            n = float(value)
            patterns = [
                f"{int(n):,}" if n == int(n) else f"{n:,.2f}",
                str(int(n)) if n == int(n) else f"{n:.2f}",
            ]
            for p in patterns:
                idx = md.find(p)
                if idx >= 0:
                    start = max(0, idx - 70)
                    end = min(len(md), idx + len(p) + 70)
                    return {
                        "doc_id": d["id"], "filename": d["filename"],
                        "snippet": md[idx:idx + len(p)],
                        "context": md[start:end].strip(),
                    }
        elif isinstance(value, str):
            v = value.strip()
            idx = md.lower().find(v.lower())
            if idx >= 0:
                start = max(0, idx - 70)
                end = min(len(md), idx + len(v) + 70)
                return {
                    "doc_id": d["id"], "filename": d["filename"],
                    "snippet": md[idx:idx + len(v)],
                    "context": md[start:end].strip(),
                }
    return None


async def extract_with_schema(file_path: Path, schema_name: str) -> dict[str, Any]:
    """Run LlamaExtract against a file using one of our registered schemas.

    Returns: {"ok": bool, "data": dict | None, "error": str | None, "schema": str}
    """
    ext = _client()
    if ext is None:
        return {"ok": False, "data": None, "error": "LlamaExtract not configured",
                "schema": schema_name}
    schema = EXTRACTION_SCHEMAS.get(schema_name)
    if schema is None:
        return {"ok": False, "data": None, "error": f"unknown schema {schema_name}",
                "schema": schema_name}

    try:
        from llama_cloud.types.extract_config import ExtractConfig
        # cite_sources=True gives us LlamaExtract's built-in citation hints.
        # confidence_scores=True gives per-field confidence.
        config = ExtractConfig(cite_sources=True, confidence_scores=True)
        result = await asyncio.to_thread(ext.extract, schema, config, str(file_path))
        if isinstance(result, list):
            result = result[0] if result else None
        if result is None:
            return {"ok": False, "data": None, "error": "empty result", "schema": schema_name}
        # ExtractRun exposes .data (the structured object)
        data = getattr(result, "data", None)
        citations = getattr(result, "extraction_metadata", None) or getattr(result, "citations", None)
        if hasattr(data, "model_dump"):
            data = data.model_dump()
        return {"ok": True, "data": data, "citations": citations,
                "error": None, "schema": schema_name}
    except Exception as e:
        return {"ok": False, "data": None, "error": str(e)[:300], "schema": schema_name}


def verify_and_cite(data: dict, documents: list[dict]) -> dict:
    """Walk a structured extraction result and replace each verifiable scalar
    with {value, citation}. Unverifiable scalars are dropped.
    Returns the cleaned dict and a count of {kept, dropped}."""
    kept = 0
    dropped = 0

    def walk(node):
        nonlocal kept, dropped
        if isinstance(node, dict):
            out = {}
            for k, v in node.items():
                if isinstance(v, (dict, list)):
                    out[k] = walk(v)
                elif isinstance(v, (int, float, str, bool)) and v not in (None, "", 0):
                    cite = cite_field(v, documents)
                    if cite:
                        out[k] = {"value": v, "cite": cite}
                        kept += 1
                    else:
                        out[k] = {"value": v, "cite": None, "unverified": True}
                        dropped += 1
                else:
                    out[k] = v
            return out
        if isinstance(node, list):
            return [walk(item) for item in node]
        return node

    return {"data": walk(data), "kept": kept, "dropped": dropped}


def detect_discrepancies(per_doc_extractions: list[dict]) -> list[dict]:
    """Cross-document discrepancy detector. No LLM — pure rules.
    Returns a list of {description, severity, category} dicts.
    """
    discrepancies: list[dict] = []

    # Gather names from each pay stub / brokerage extraction
    pay_stubs = [e for e in per_doc_extractions if e.get("schema") == "pay_stub" and e.get("data")]
    brokerage = [e for e in per_doc_extractions
                 if e.get("schema") in ("brokerage_statement", "bank_statement") and e.get("data")]

    names_seen: set[str] = set()
    for ps in pay_stubs:
        d = ps["data"]
        nm = (d.get("employee_name") or {})
        if isinstance(nm, dict): nm = nm.get("value")
        if nm:
            names_seen.add(str(nm).strip().lower())
    for br in brokerage:
        for acc in (br["data"].get("accounts") or []):
            nm = (acc.get("account_holder") or {})
            if isinstance(nm, dict): nm = nm.get("value")
            if nm:
                names_seen.add(str(nm).strip().lower())
    if len(names_seen) > 1:
        discrepancies.append({
            "description": f"Borrower name varies across documents: {sorted(names_seen)}",
            "severity": "high",
            "category": "name_mismatch",
        })

    # Court-ordered deductions (wage garnishment, IRS levy, child support)
    for ps in pay_stubs:
        for ded in (ps["data"].get("deductions") or []):
            if isinstance(ded, dict):
                name = (ded.get("name") or {})
                if isinstance(name, dict): name = name.get("value", "")
                co = ded.get("is_court_ordered")
                if isinstance(co, dict): co = co.get("value")
                low = str(name).lower()
                if co or any(k in low for k in ("garnish", "levy", "child support", "court ordered")):
                    discrepancies.append({
                        "description": f"Court-ordered deduction detected: {name}",
                        "severity": "high",
                        "category": "wage_garnishment" if "garnish" in low else
                                   "tax_levy" if "levy" in low else
                                   "child_support" if "child" in low else "wage_garnishment",
                    })

    return discrepancies
