"""Public data enrichment — NO hard inquiries.

All sources are free, public, and explicitly soft-touch:
  - SEC EDGAR full-text search (no API key)
  - SEC EDGAR company tickers (no key)
  - OFAC SDN sanctions list (free download / public)
  - U.S. Treasury daily yield curve (free, no key)
  - Federal Reserve FRED open data (no key for series CSV)

Every fetched fact is returned with a `source_url` so it can be cited in the memo.
"""
import asyncio
import re
from typing import Any

import httpx

USER_AGENT = "Aegis Risk Intelligence research@aegis.dev"


async def _http_get(url: str, timeout: float = 8.0, headers: dict | None = None) -> tuple[int, str]:
    try:
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client:
            r = await client.get(url, headers=headers or {"User-Agent": USER_AGENT})
            return r.status_code, r.text
    except Exception as e:
        return 0, f"(fetch failed: {e})"


async def sec_edgar_search(company: str) -> dict[str, Any]:
    """Search SEC EDGAR for filings by company name. Free, public, no key.
    Uses the ATOM full-text feed which is more stable than the JSON search-index.
    """
    q = company.strip()
    enc = q.replace(" ", "+")
    # ATOM feed — stable for years.
    url = f"https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&company={enc}&type=10-K&dateb=&owner=include&count=20&output=atom"
    code, body = await _http_get(url)
    if code != 200:
        return {"source": "sec_edgar", "status": "error",
                "detail": f"HTTP {code}", "source_url": url}
    # ATOM parse — SEC entries have inner <accession-number>, <filing-date>, <filing-type>.
    entries = re.findall(r"<entry[^>]*>(.*?)</entry>", body, re.DOTALL)
    recent = []
    for e in entries[:5]:
        acc = (re.search(r"<accession-number>([^<]+)</accession-number>", e) or [None, None])[1]
        date = (re.search(r"<filing-date>([^<]+)</filing-date>", e) or [None, None])[1]
        form = (re.search(r"<filing-type>([^<]+)</filing-type>", e) or [None, None])[1]
        if not form:
            form = (re.search(r"<category[^>]*term=\"([^\"]+)\"", e) or [None, None])[1]
        link = (re.search(r"<filing-href>([^<]+)</filing-href>", e) or [None, None])[1]
        recent.append({"form": form, "filed_at": date, "accession": acc, "link": link})
    # Pull company SIC for industry hint
    sic = (re.search(r"<assigned-sic-desc>([^<]+)</assigned-sic-desc>", body) or [None, None])[1]
    cik = (re.search(r"<cik>([^<]+)</cik>", body) or [None, None])[1]
    return {
        "source": "sec_edgar",
        "status": "ok",
        "filings_found": len(entries),
        "recent": recent,
        "sic_description": sic,
        "cik": cik,
        "source_url": f"https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&company={enc}&type=10-K",
    }


# Cached OFAC SDN list — fetched on first call, cached in memory.
_OFAC_CACHE: dict[str, Any] | None = None


async def ofac_check(name: str) -> dict[str, Any]:
    """Check a name against OFAC's Specially Designated Nationals list.
    Free, public, sanctioned-entity screen. Soft-touch — no PII sent.
    """
    global _OFAC_CACHE
    if _OFAC_CACHE is None:
        # Public SDN list (CSV)
        code, body = await _http_get("https://www.treasury.gov/ofac/downloads/sdn.csv", timeout=12.0)
        if code != 200:
            return {"source": "ofac_sdn", "status": "error", "match": None,
                    "source_url": "https://www.treasury.gov/ofac/downloads/sdn.csv"}
        _OFAC_CACHE = {"raw": body.lower()}
    raw = _OFAC_CACHE["raw"]
    hit = name.lower() in raw
    return {
        "source": "ofac_sdn",
        "status": "ok",
        "match": hit,
        "checked_name": name,
        "source_url": "https://sanctionssearch.ofac.treas.gov/",
    }


async def treasury_yield_curve() -> dict[str, Any]:
    """Latest U.S. Treasury yields from FRED open data — free CSV.
    DGS10/DGS2/DGS3MO are the standard FRED series.
    """
    series = {
        "ten_year": "DGS10",
        "two_year": "DGS2",
        "three_month": "DGS3MO",
    }
    out: dict[str, Any] = {"source": "treasury", "status": "ok",
                          "source_url": "https://fred.stlouisfed.org/series/DGS10"}
    for key, sid in series.items():
        code, body = await _http_get(
            f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={sid}",
            timeout=6.0,
        )
        if code != 200:
            out[key] = None
            continue
        # CSV: first row header, last non-empty row is most recent.
        lines = [l for l in body.strip().splitlines() if l and "," in l]
        if len(lines) < 2:
            out[key] = None
            continue
        # Walk backward to find first row with a numeric value
        for row in reversed(lines[1:]):
            parts = row.split(",")
            if len(parts) == 2 and parts[1] not in ("", "."):
                try:
                    out[key] = float(parts[1])
                    if "as_of" not in out:
                        out["as_of"] = parts[0]
                    break
                except ValueError:
                    continue
    if not any(out.get(k) for k in series):
        out["status"] = "error"
    return out


async def enrich_all(borrower: str, profile: str | None) -> dict[str, Any]:
    """Run all public enrichments concurrently."""
    tasks = [ofac_check(borrower), treasury_yield_curve()]
    if profile == "commercial" or profile is None:
        tasks.insert(0, sec_edgar_search(borrower))
    results = await asyncio.gather(*tasks, return_exceptions=True)
    out: dict[str, Any] = {}
    for r in results:
        if isinstance(r, dict) and r.get("source"):
            out[r["source"]] = r
        elif isinstance(r, Exception):
            out["error"] = {"source": "enrichment", "status": "exception", "detail": str(r)}
    return out
