"""Continuous monitoring - simulated SEC/news poller that emits risk alerts."""
import asyncio
import json
import random
from datetime import datetime
from pathlib import Path
from typing import Any

from .config import DATA_DIR
from .graph import PropertyGraph

ALERTS_FILE = DATA_DIR / "alerts.json"


def load_alerts() -> list[dict]:
    if ALERTS_FILE.exists():
        try:
            return json.loads(ALERTS_FILE.read_text())
        except Exception:
            return []
    return []


def save_alerts(alerts: list[dict]):
    ALERTS_FILE.write_text(json.dumps(alerts, indent=2))


def add_alert(alert: dict[str, Any]):
    alerts = load_alerts()
    alert["timestamp"] = datetime.utcnow().isoformat() + "Z"
    alerts.insert(0, alert)
    save_alerts(alerts[:200])


SCENARIOS = [
    ("supplier_bankruptcy", "Top supplier filed Chapter 11 — estimated revenue exposure {}%",
     "high"),
    ("covenant_drift", "ERP sync shows margin drop of {}% — covenant DSCR at risk", "high"),
    ("news_negative", "Negative press surfaced for borrower — sentiment score {}/100",
     "medium"),
    ("sec_filing", "New 8-K filed by borrower — material event detected", "medium"),
    ("rate_environment", "Benchmark rate +{}bps — variable-rate covenant pressure",
     "low"),
]


async def monitor_tick():
    """Single monitoring iteration — would be cron/celery in production."""
    graph = PropertyGraph()
    if not graph.nodes:
        return
    companies = [n["id"] for n in graph.nodes.values() if n["label"] == "Company"]
    if not companies:
        return
    company = random.choice(companies)
    scenario, template, severity = random.choice(SCENARIOS)
    value = random.randint(5, 40)
    add_alert({
        "company": company,
        "scenario": scenario,
        "severity": severity,
        "message": template.format(value),
    })


async def monitor_loop(interval_seconds: int = 30):
    while True:
        try:
            await monitor_tick()
        except Exception as e:
            print(f"[monitor] error: {e}")
        await asyncio.sleep(interval_seconds)
