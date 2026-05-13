"""NVIDIA NIM (OpenAI-compatible) adapter + async wrappers.

Three model slots:
  - LLM (Llama 3.3 70B Instruct)         → narratives + supervisor memo
  - GUARDRAIL (Llama 3.1 8B Instruct)    → cheap post-hoc citation verification
  - EMBED (nv-embedqa-e5-v5)             → property graph + similarity search

All three speak the OpenAI surface. We use the OpenAI SDK with NVIDIA's base URL.
"""
import asyncio
import json
import re
from typing import Any

from .config import (
    HAS_GUARDRAIL,
    HAS_NVIDIA,
    NVIDIA_BASE_URL,
    NVIDIA_EMBED_API_KEY,
    NVIDIA_EMBED_MODEL,
    NVIDIA_GUARDRAIL_API_KEY,
    NVIDIA_GUARDRAIL_MODEL,
    NVIDIA_LLM_API_KEY,
    NVIDIA_LLM_MODEL,
)


_llm_client = None
_guard_client = None
_embed_client = None


def _client(api_key: str):
    from openai import OpenAI  # type: ignore
    return OpenAI(base_url=NVIDIA_BASE_URL, api_key=api_key)


def llm_client():
    global _llm_client
    if _llm_client is None and HAS_NVIDIA:
        _llm_client = _client(NVIDIA_LLM_API_KEY)
    return _llm_client


def guard_client():
    global _guard_client
    if _guard_client is None and HAS_GUARDRAIL:
        _guard_client = _client(NVIDIA_GUARDRAIL_API_KEY)
    return _guard_client


def embed_client():
    global _embed_client
    if _embed_client is None and NVIDIA_EMBED_API_KEY:
        _embed_client = _client(NVIDIA_EMBED_API_KEY)
    return _embed_client


async def complete(
    *,
    system: str,
    user: str,
    model: str | None = None,
    temperature: float = 0.1,
    max_tokens: int = 400,
    use_guardrail: bool = False,
) -> str:
    """Non-streaming chat completion. Deterministic-ish (temp 0.1)."""
    cli = guard_client() if use_guardrail else llm_client()
    if cli is None:
        return ""
    mdl = model or (NVIDIA_GUARDRAIL_MODEL if use_guardrail else NVIDIA_LLM_MODEL)

    def _call():
        resp = cli.chat.completions.create(
            model=mdl,
            messages=[
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            temperature=temperature,
            top_p=0.7,
            max_tokens=max_tokens,
        )
        return (resp.choices[0].message.content or "").strip()

    return await asyncio.to_thread(_call)


async def stream_complete(
    *,
    system: str,
    user: str,
    model: str | None = None,
    temperature: float = 0.1,
    max_tokens: int = 400,
):
    """Async generator yielding (full_text_so_far, delta_chunk) tuples.

    The OpenAI Python SDK is sync-streaming, so we run the iterator in a thread
    and shuttle chunks through an asyncio.Queue.
    """
    cli = llm_client()
    if cli is None:
        return
    mdl = model or NVIDIA_LLM_MODEL

    queue: asyncio.Queue = asyncio.Queue()
    SENTINEL = object()
    loop = asyncio.get_running_loop()

    def _stream():
        try:
            resp = cli.chat.completions.create(
                model=mdl,
                messages=[
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
                temperature=temperature,
                top_p=0.7,
                max_tokens=max_tokens,
                stream=True,
            )
            for chunk in resp:
                if chunk.choices and chunk.choices[0].delta.content is not None:
                    delta = chunk.choices[0].delta.content
                    loop.call_soon_threadsafe(queue.put_nowait, delta)
        except Exception as e:
            loop.call_soon_threadsafe(queue.put_nowait, f"\n[stream error: {e}]")
        finally:
            loop.call_soon_threadsafe(queue.put_nowait, SENTINEL)

    task = asyncio.create_task(asyncio.to_thread(_stream))
    full = ""
    try:
        while True:
            item = await queue.get()
            if item is SENTINEL:
                break
            full += item
            yield full, item
    finally:
        await task


async def embed(texts: list[str], input_type: str = "passage") -> list[list[float]]:
    """Embed text(s) via NVIDIA's nv-embedqa-e5-v5.

    input_type: 'query' for retrieval queries, 'passage' for documents.
    """
    cli = embed_client()
    if cli is None or not texts:
        return []

    def _call():
        resp = cli.embeddings.create(
            model=NVIDIA_EMBED_MODEL,
            input=texts,
            encoding_format="float",
            extra_body={"input_type": input_type, "truncate": "NONE"},
        )
        return [d.embedding for d in resp.data]

    return await asyncio.to_thread(_call)


# -----------------------------------------------------------------------------
# Guardrail — verify LLM output against an allowed-fact set.
# -----------------------------------------------------------------------------

NUMBER_RE = re.compile(r"-?\$?\d[\d,]*(?:\.\d+)?%?")


def _extract_claims(text: str) -> list[str]:
    """Pull out numeric/percentage/dollar claims from a paragraph."""
    return list({m.group(0).strip() for m in NUMBER_RE.finditer(text)})


def _claim_in_facts(claim: str, facts_text: str) -> bool:
    """Cheap check: normalize and see if the claim string appears in facts text."""
    c = claim.strip().lstrip("$").rstrip("%").replace(",", "")
    if not c:
        return False
    f = facts_text.replace(",", "")
    if c in f:
        return True
    # Try a few common formattings
    try:
        n = float(c)
        candidates = {f"{n:,.2f}", f"{int(n)}", f"{int(n):,}", f"{n:.0f}", f"{n:.1f}"}
        for cand in candidates:
            if cand in facts_text:
                return True
    except ValueError:
        pass
    return False


_BENIGN_NUMBERS = {"100", "1", "2", "3", "4", "5", "12", "0"}  # ratios, line counts, /100 denominator


async def verify_grounded(claim_text: str, facts_text: str) -> dict[str, Any]:
    """Two-pass verification:
       Pass 1 — deterministic numeric check (no model call)
       Pass 2 — 8B LLM judge (if available)
    Returns {grounded: bool, unverified: [str], reason: str}.
    """
    # Pass 1: numeric claims
    numeric_claims = _extract_claims(claim_text)
    # Ignore tiny structural numbers (denominators, ordinals, line counters)
    numeric_claims = [c for c in numeric_claims if c.lstrip("$").rstrip("%") not in _BENIGN_NUMBERS]
    unverified = [c for c in numeric_claims if not _claim_in_facts(c, facts_text)]
    if unverified:
        return {
            "grounded": False,
            "unverified": unverified,
            "reason": f"{len(unverified)} numeric claim(s) absent from cited facts",
            "model": "deterministic",
        }

    # Pass 2: LLM judge
    if not HAS_GUARDRAIL:
        return {"grounded": True, "unverified": [], "reason": "numeric check passed",
                "model": "deterministic"}

    sys = (
        "You are a strict fact-checker. Output JSON only: "
        '{"grounded": true|false, "unverified": ["..."]}.\n'
        "A CLAIM is grounded if every name, number, date, percentage and proper noun in it "
        "appears in the FACTS list. Do not explain. Do not critique style. "
        'If grounded, return {"grounded": true, "unverified": []}.'
    )
    usr = f"FACTS:\n{facts_text[:3000]}\n\nCLAIM:\n{claim_text[:1500]}"
    raw = await complete(system=sys, user=usr, use_guardrail=True, max_tokens=200, temperature=0.0)
    try:
        # Strip markdown fences if present
        cleaned = re.sub(r"^```(?:json)?|```$", "", raw.strip(), flags=re.MULTILINE).strip()
        data = json.loads(cleaned)
        return {
            "grounded": bool(data.get("grounded")),
            "unverified": data.get("unverified") or [],
            "reason": "guardrail llm",
            "model": NVIDIA_GUARDRAIL_MODEL,
        }
    except Exception as e:
        # If the judge model misbehaves, fall back to the deterministic pass result
        return {"grounded": True, "unverified": [], "reason": f"guardrail parse error: {e}",
                "model": "deterministic"}
