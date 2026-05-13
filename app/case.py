"""Case file model — multi-document underwriting state.

A Case persists every document upload, the classification, the parsed markdown,
agent outputs, public-data enrichment, and the latest verdict + next-steps.

Every claim made by an agent must carry a citation back into one of the documents
in this case file. That is the no-hallucination guarantee.
"""
import json
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from .config import DATA_DIR

CASES_DIR = DATA_DIR / "cases"
CASES_DIR.mkdir(exist_ok=True)


def _now() -> str:
    return datetime.utcnow().isoformat() + "Z"


def new_case(borrower: str, profile: str | None = None) -> dict[str, Any]:
    case_id = uuid.uuid4().hex[:12]
    case = {
        "id": case_id,
        "borrower": borrower,
        "profile": profile,            # "consumer" | "commercial" | None (auto-infer)
        "created_at": _now(),
        "updated_at": _now(),
        "documents": [],               # see add_document
        "agent_results": {},           # by agent name
        "enrichments": {},             # by source name
        "supervisor": None,            # final memo / score / recommendation
        "checklist": None,
        "next_steps": [],
        "activity": [],                # human-readable log
    }
    save_case(case)
    return case


def save_case(case: dict) -> None:
    case["updated_at"] = _now()
    (CASES_DIR / f"{case['id']}.json").write_text(json.dumps(case, indent=2, default=str))


def load_case(case_id: str) -> dict | None:
    p = CASES_DIR / f"{case_id}.json"
    if not p.exists():
        return None
    return json.loads(p.read_text())


def list_cases() -> list[dict]:
    out = []
    for f in sorted(CASES_DIR.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
        try:
            d = json.loads(f.read_text())
            out.append({
                "id": d["id"],
                "borrower": d["borrower"],
                "profile": d.get("profile"),
                "documents": len(d.get("documents", [])),
                "score": (d.get("supervisor") or {}).get("score"),
                "recommendation": (d.get("supervisor") or {}).get("recommendation"),
                "updated_at": d.get("updated_at"),
            })
        except Exception:
            continue
    return out


def add_document(case: dict, *, filename: str, stored_path: str, classification: dict,
                 parsed: dict) -> dict:
    """Append a document to a case file. Returns the document dict."""
    doc = {
        "id": uuid.uuid4().hex[:8],
        "filename": filename,
        "stored_path": stored_path,
        "uploaded_at": _now(),
        "classification": classification,
        "markdown": parsed.get("markdown", ""),
        "pages": parsed.get("pages", 1),
        "parse_mode": parsed.get("mode", "unknown"),
    }
    case["documents"].append(doc)
    log(case, f"Document received: {filename} → classified as {classification.get('label')} "
              f"({int(100*classification.get('confidence',0))}% confidence)")
    save_case(case)
    return doc


def log(case: dict, message: str, kind: str = "info") -> None:
    case.setdefault("activity", []).append({
        "ts": _now(),
        "kind": kind,
        "message": message,
    })
