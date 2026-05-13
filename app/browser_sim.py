"""Browser-navigation simulator — REAL URLs ONLY.

Every URL emitted by this module is a real, publicly-reachable page. When data
requires user consent (credit pull) or paid API access (real LinkedIn scrape),
the agent emits a "consent_required" event rather than fabricating data.

Live fetchers (httpx, no key required):
  - SEC EDGAR full-text + company filings
  - OFAC SDN sanctions list
  - U.S. Treasury yield curve (via FRED public CSV)
  - Wikipedia REST summaries
  - Wikipedia search (for fuzzy company / person lookup)
  - Public company homepage (best-effort)
  - Open Corporates company search (no key for limited tier)

User-redirect URLs (open in new tab, no auth):
  - LinkedIn company SEARCH (not a fabricated company page) — works without login
  - Google search for the borrower / employer
  - DuckDuckGo news search
"""
import asyncio
import re
from typing import Any, AsyncIterator
from urllib.parse import quote_plus

import httpx

from .enrichment import _http_get


# --------- LIVE FETCHERS ---------

async def fetch_sec_edgar(company: str) -> dict[str, Any]:
    """Real SEC EDGAR company-filings ATOM feed."""
    enc = company.strip().replace(" ", "+")
    url = f"https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&company={enc}&type=10-K&dateb=&owner=include&count=10&output=atom"
    page_url = f"https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&company={enc}&type=10-K&dateb=&owner=include&count=40"
    code, body = await _http_get(url, timeout=8.0)
    rows: list[dict] = []
    sic, cik = None, None
    if code == 200:
        entries = re.findall(r"<entry[^>]*>(.*?)</entry>", body, re.DOTALL)
        for e in entries[:5]:
            date = (re.search(r"<filing-date>([^<]+)</filing-date>", e) or [None, None])[1]
            form = (re.search(r"<filing-type>([^<]+)</filing-type>", e) or [None, None])[1]
            acc = (re.search(r"<accession-number>([^<]+)</accession-number>", e) or [None, None])[1]
            link = (re.search(r"<filing-href>([^<]+)</filing-href>", e) or [None, None])[1]
            rows.append({"date": date, "form": form, "accession": acc, "link": link})
        sic = (re.search(r"<assigned-sic-desc>([^<]+)</assigned-sic-desc>", body) or [None, None])[1]
        cik = (re.search(r"<cik>([^<]+)</cik>", body) or [None, None])[1]

    return {
        "url": page_url,   # human-browsable URL
        "title": f"SEC EDGAR — {company}",
        "filings_found": len(rows),
        "rows": rows,
        "sic": sic,
        "cik": cik,
        "found": len(rows) > 0,
    }


async def fetch_ofac(name: str) -> dict[str, Any]:
    from .enrichment import ofac_check
    r = await ofac_check(name)
    return {
        "url": f"https://sanctionssearch.ofac.treas.gov/Default.aspx?cn={quote_plus(name)}",
        "title": f"OFAC Sanctions Search — {name}",
        "match": r.get("match", False),
        "checked_name": name,
    }


async def fetch_treasury() -> dict[str, Any]:
    from .enrichment import treasury_yield_curve
    r = await treasury_yield_curve()
    return {
        "url": "https://fred.stlouisfed.org/series/DGS10",
        "title": "FRED · U.S. Treasury Yield Curve",
        "ten_year": r.get("ten_year"),
        "two_year": r.get("two_year"),
        "three_month": r.get("three_month"),
        "as_of": r.get("as_of"),
    }


async def fetch_wikipedia(company: str) -> dict[str, Any]:
    q = company.strip().replace(" ", "_")
    api = f"https://en.wikipedia.org/api/rest_v1/page/summary/{quote_plus(q)}"
    web = f"https://en.wikipedia.org/wiki/{quote_plus(q)}"
    code, body = await _http_get(api, timeout=6.0)
    if code != 200:
        return {"url": web, "title": f"Wikipedia · {company}", "found": False}
    try:
        import json as _j
        d = _j.loads(body)
        url = d.get("content_urls", {}).get("desktop", {}).get("page", web)
        return {"url": url, "title": d.get("title", company),
                "extract": d.get("extract", ""),
                "thumbnail": (d.get("thumbnail") or {}).get("source"),
                "found": True}
    except Exception:
        return {"url": web, "title": f"Wikipedia · {company}", "found": False}


async def fetch_company_homepage(company: str) -> dict[str, Any]:
    """Try a best-effort domain guess. If unreachable, return that fact honestly."""
    guess = re.sub(r"[^a-z0-9]", "", company.lower()) + ".com"
    url = f"https://www.{guess}"
    try:
        async with httpx.AsyncClient(timeout=6.0, follow_redirects=True) as client:
            r = await client.get(url, headers={"User-Agent": "Mozilla/5.0 Aegis"})
            if r.status_code == 200:
                title = (re.search(r"<title[^>]*>([^<]+)</title>", r.text, re.I) or [None, None])[1]
                meta = (re.search(r'<meta\s+name="description"\s+content="([^"]+)"', r.text, re.I)
                        or [None, None])[1]
                return {"url": url, "title": (title or company).strip()[:120],
                        "description": (meta or "").strip()[:240], "found": True}
            elif 200 <= r.status_code < 400:
                return {"url": url, "title": company, "found": True, "description": f"HTTP {r.status_code}"}
    except Exception:
        pass
    return {"url": url, "title": company, "found": False,
            "description": "Domain guess unreachable — request authoritative URL from borrower."}


async def fetch_opencorporates(company: str) -> dict[str, Any]:
    """OpenCorporates free search — real public registry data."""
    enc = quote_plus(company)
    api = f"https://api.opencorporates.com/v0.4/companies/search?q={enc}&per_page=5"
    web = f"https://opencorporates.com/companies?utf8=%E2%9C%93&q={enc}"
    code, body = await _http_get(api, timeout=8.0)
    if code != 200:
        return {"url": web, "title": f"OpenCorporates · {company}", "found": False}
    try:
        import json as _j
        d = _j.loads(body).get("results", {})
        items = (d.get("companies") or [])[:3]
        return {
            "url": web,
            "title": f"OpenCorporates · {company}",
            "matches": [{"name": c["company"].get("name"),
                         "jurisdiction": c["company"].get("jurisdiction_code"),
                         "company_number": c["company"].get("company_number"),
                         "status": c["company"].get("current_status"),
                         "incorporation_date": c["company"].get("incorporation_date")}
                        for c in items],
            "found": len(items) > 0,
        }
    except Exception:
        return {"url": web, "title": f"OpenCorporates · {company}", "found": False}


# --------- USER-REDIRECT URLS (open in browser, not auth-required scrape) ---------

def linkedin_search(target: str) -> dict[str, Any]:
    """LinkedIn company SEARCH page — actually works without login."""
    return {
        "url": f"https://www.linkedin.com/search/results/companies/?keywords={quote_plus(target)}",
        "title": f"LinkedIn search — {target}",
        "note": "Public LinkedIn search. Click to open in a new tab and verify the employer profile.",
        "external": True,
    }


def google_news(target: str) -> dict[str, Any]:
    return {
        "url": f"https://www.google.com/search?q={quote_plus(target)}&tbm=nws&tbs=qdr:m",
        "title": f"Google News — {target} (past month)",
        "external": True,
    }


def consent_required(label: str, what: str) -> dict[str, Any]:
    """When something requires explicit borrower consent or paid API access,
    surface that fact instead of fabricating data."""
    return {
        "title": label,
        "consent_required": True,
        "what": what,
        "url": None,
        "external": False,
    }


# --------- ORCHESTRATION ---------

async def plan_for_case(case: dict) -> list[dict[str, Any]]:
    profile = case.get("profile")
    borrower = case.get("borrower", "")
    plan: list[dict[str, Any]] = []

    # Always run — fast, real, public, valuable
    plan.append({"kind": "ofac", "label": f"OFAC sanctions screen · {borrower}", "source": "live"})
    plan.append({"kind": "treasury", "label": "U.S. Treasury yield curve (rate env.)", "source": "live"})

    if profile == "commercial":
        plan.append({"kind": "sec_edgar", "label": f"SEC EDGAR filings · {borrower}", "source": "live"})
        plan.append({"kind": "opencorporates", "label": f"OpenCorporates registry · {borrower}", "source": "live"})
        plan.append({"kind": "wikipedia", "label": f"Wikipedia · {borrower}", "source": "live"})
        plan.append({"kind": "homepage", "label": f"Corporate website · {borrower}",
                     "source": "live", "target": borrower})
        plan.append({"kind": "google_news", "label": f"Recent news · {borrower}",
                     "source": "external", "target": borrower})

    if profile == "consumer":
        # Try to pull the employer from extracted pay stub data
        employer = None
        for d in case.get("documents", []):
            s = (d.get("structured") or {}).get("data") or {}
            emp = s.get("employer_name")
            if isinstance(emp, dict): emp = emp.get("value")
            if emp:
                employer = emp
                break
        if employer:
            plan.append({"kind": "linkedin_search", "label": f"LinkedIn search · {employer}",
                         "source": "external", "target": employer})
            plan.append({"kind": "homepage", "label": f"Visit {employer} site",
                         "source": "live", "target": employer})
            plan.append({"kind": "opencorporates", "label": f"OpenCorporates · {employer}",
                         "source": "live", "target": employer})
            plan.append({"kind": "google_news", "label": f"Google News · {employer}",
                         "source": "external", "target": employer})
        # Credit pull requires consent — surface that instead of faking
        plan.append({"kind": "credit_consent",
                     "label": "Soft credit pull — borrower consent required",
                     "source": "consent"})
    return plan


async def execute_plan(case: dict) -> AsyncIterator[dict[str, Any]]:
    plan = await plan_for_case(case)
    yield {"phase": "plan_start",
            "steps": [{"kind": p["kind"], "label": p["label"], "source": p["source"]} for p in plan]}

    for i, step in enumerate(plan):
        yield {"phase": "step_start", "idx": i, "kind": step["kind"],
                "label": step["label"], "source": step["source"]}
        await asyncio.sleep(0.5)

        result = {"kind": step["kind"], "label": step["label"], "source": step["source"]}
        kind = step["kind"]
        target = step.get("target", case["borrower"])
        try:
            if kind == "ofac":
                result.update(await fetch_ofac(case["borrower"]))
            elif kind == "treasury":
                result.update(await fetch_treasury())
            elif kind == "sec_edgar":
                result.update(await fetch_sec_edgar(case["borrower"]))
            elif kind == "wikipedia":
                result.update(await fetch_wikipedia(case["borrower"]))
            elif kind == "homepage":
                result.update(await fetch_company_homepage(target))
            elif kind == "opencorporates":
                result.update(await fetch_opencorporates(target))
            elif kind == "linkedin_search":
                result.update(linkedin_search(target))
            elif kind == "google_news":
                result.update(google_news(target))
            elif kind == "credit_consent":
                result.update(consent_required(
                    "Soft credit pull",
                    "Borrower consent (SSN + name + DOB) is required before any credit-bureau "
                    "inquiry — even a soft pull. Aegis does not fabricate FICO data.",
                ))
        except Exception as e:
            result["error"] = str(e)[:200]

        yield {"phase": "step_done", "idx": i, "result": result}
        await asyncio.sleep(0.35)

    yield {"phase": "plan_done"}
