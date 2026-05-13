"""Lightweight property graph - in-memory entity/relationship store.

Production: swap for Neo4j or LlamaIndex PropertyGraphIndex with vector embeddings.
This module exposes the same shape so the upgrade is mechanical.
"""
import json
from collections import defaultdict
from pathlib import Path
from typing import Any

from .config import DATA_DIR

GRAPH_FILE = DATA_DIR / "graph.json"


class PropertyGraph:
    def __init__(self):
        self.nodes: dict[str, dict] = {}
        self.edges: list[dict] = []
        self.load()

    def add_node(self, node_id: str, label: str, **props):
        self.nodes[node_id] = {"id": node_id, "label": label, **props}

    def add_edge(self, src: str, rel: str, dst: str, **props):
        self.edges.append({"src": src, "rel": rel, "dst": dst, **props})

    def neighbors(self, node_id: str) -> list[dict]:
        return [e for e in self.edges if e["src"] == node_id or e["dst"] == node_id]

    def exposure(self, node_id: str) -> dict[str, Any]:
        """Sum revenue exposure across customers/suppliers of node_id."""
        total_rev = 0.0
        related = []
        for e in self.edges:
            if e["src"] == node_id and e["rel"] in ("HAS_CUSTOMER", "HAS_SUPPLIER"):
                pct = float(e.get("revenue_pct", 0))
                total_rev += pct
                related.append({"counterparty": e["dst"], "rel": e["rel"], "revenue_pct": pct})
        return {"node": node_id, "total_revenue_pct": total_rev, "related": related}

    def to_dict(self) -> dict:
        return {"nodes": list(self.nodes.values()), "edges": self.edges}

    def save(self):
        GRAPH_FILE.write_text(json.dumps(self.to_dict(), indent=2))

    def load(self):
        if GRAPH_FILE.exists():
            try:
                data = json.loads(GRAPH_FILE.read_text())
                self.nodes = {n["id"]: n for n in data.get("nodes", [])}
                self.edges = data.get("edges", [])
            except Exception:
                pass


def ingest_entities(graph: PropertyGraph, company: str, macro: dict, legal: dict, fin: dict):
    """Build a property graph from agent outputs."""
    graph.add_node(company, "Company", industry=macro.get("industry"),
                   revenue=fin.get("metrics", {}).get("revenue"),
                   total_debt=fin.get("metrics", {}).get("total_debt"))

    for i, conc in enumerate(macro.get("concentration", [])):
        cp = f"{company}::counterparty::{i}"
        graph.add_node(cp, "Counterparty", revenue_pct=conc["pct"])
        graph.add_edge(company, "HAS_CUSTOMER", cp, revenue_pct=conc["pct"])

    for cov in legal.get("covenants", []):
        cid = f"{company}::covenant::{cov['covenant']}"
        graph.add_node(cid, "Covenant", threshold=cov["threshold"])
        graph.add_edge(company, "MUST_COMPLY_WITH", cid)

    graph.save()
