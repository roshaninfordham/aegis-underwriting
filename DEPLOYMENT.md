# Deploying Aegis (free tier, no credit card)

## TL;DR — Vercel is the wrong host for this app

| Aegis needs | Vercel hobby tier |
|---|---|
| Long-running FastAPI process | ❌ Functions only, max 60s per invocation (pro tier) |
| `asyncio.create_task` background monitor loop | ❌ Stateless functions die after response |
| SSE streams that last 30–60 seconds | ⚠️ 60s hard ceiling on pro; 10s on hobby |
| Persistent file uploads (`uploads/`) | ❌ Read-only filesystem |
| Persistent case-state JSON (`data/cases/`) | ❌ Same |
| Pre-warmed demo cases on startup | ❌ No startup hooks |
| LlamaParse + LlamaExtract polling jobs that can run >30s | ❌ |

**You'd have to re-architect roughly 40% of the codebase** (replace lifespan with cron, move uploads to S3/Blob, move state to KV/Postgres, replace SSE with shorter polling) to make this work on Vercel.

## Best free options (ranked)

### 1. **Render.com Free Web Service** — recommended

**Pros**
- One-click deploy from `render.yaml` (already in repo)
- Free 750 hr/mo, persistent disk for case state
- Full FastAPI + SSE + background task support
- Free Postgres if you want to migrate off JSON later

**Cons**
- Spins down after 15 min idle → first request after sleep takes ~30s cold start
- 512 MB RAM, 0.1 CPU (fine for demos, tight for production)

**Steps**
1. Push this repo to GitHub (instructions below).
2. Go to https://render.com → New → Blueprint → connect this repo.
3. In the env-var page, paste your 4 secrets:
   - `LLAMA_CLOUD_API_KEY`
   - `NVIDIA_LLM_API_KEY`
   - `NVIDIA_EMBED_API_KEY`
   - `NVIDIA_GUARDRAIL_API_KEY`
4. Click Deploy. Wait ~3 min. Done.

### 2. **Fly.io** — no cold starts, slightly more setup

**Pros**
- 3 shared-cpu-1x machines always warm (no cold start)
- Persistent volumes
- Edge network (faster globally)

**Cons**
- Free tier requires credit card on file (not charged unless you exceed)
- More CLI-driven setup

**Steps**
```bash
brew install flyctl
fly auth login
fly launch --copy-config   # uses fly.toml in repo
fly secrets set LLAMA_CLOUD_API_KEY=... NVIDIA_LLM_API_KEY=... \
                NVIDIA_EMBED_API_KEY=... NVIDIA_GUARDRAIL_API_KEY=...
fly deploy
```

### 3. **Hugging Face Spaces (Docker)** — easiest demo, but slow

**Pros**
- 100% free, no card
- Public URL, great for community demos
- Auto-deploy from GitHub

**Cons**
- 2 CPU, 16 GB RAM but heavily throttled
- Goes to sleep after inactivity
- Branding is "Hugging Face" (not ideal for investor demo)

**Steps**
1. Create a new Space, choose "Docker" template
2. Connect this GitHub repo
3. Add secrets in the Space settings
4. Done

### 4. **Hybrid: Vercel (static frontend) + Render (backend)** — best UX, more wiring

Vercel can absolutely host the frontend (PDF.js viewer, console UI). Just split:
- `static/` → Vercel
- `app/` → Render with CORS open to Vercel domain

This gives blazing-fast static hits + reliable backend. Worth the extra hour if you want polish.

## Honest take

For the **CEO/investor demo**, use **Render**. One blueprint click and you have a public URL with full functionality. The cold start is acceptable — you can hit `/api/status` before your demo to warm it.

For **YC application**, public URL on Render is fine. They care about the working product, not the infra.

For **production with real customers**, you'll outgrow free tiers within weeks — but by then you'll have revenue and can move to Render Standard ($7/mo) or a small Fly machine ($5/mo).

## Push to GitHub (first time)

```bash
# In the project root
gh repo create aegis-underwriting --public --source=. --remote=origin
git push -u origin main
```

If you don't have `gh`:
```bash
# Create the repo manually on github.com/new (don't initialize with README)
git remote add origin git@github.com:YOUR-USER/aegis-underwriting.git
git push -u origin main
```

## After deploy

The system needs ~30 seconds after first request to pre-warm the demo cases (LlamaParse runs against the bundled PDFs). After that, each demo card launches in <1 second.

Click `/api/status` to confirm:
```json
{
  "llamaparse": true,
  "llm": true,
  "nvidia": true,
  "guardrail": true,
  "llm_model": "meta/llama-3.3-70b-instruct",
  "guardrail_model": "meta/llama-3.1-8b-instruct"
}
```
