# Aegis — Capital Risk Intelligence
# Multi-stage Dockerfile. Builds on Python 3.12-slim (~150MB final image).
# Deploys cleanly to Render.com, Fly.io, Railway, Hugging Face Spaces, etc.

FROM python:3.12-slim AS base

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PORT=8000

WORKDIR /app

# System deps — required for some Python wheels
RUN apt-get update && apt-get install -y --no-install-recommends \
      curl \
    && rm -rf /var/lib/apt/lists/*

# Install Python deps first for better layer caching
COPY requirements.txt .
RUN pip install --upgrade pip && pip install -r requirements.txt

# Copy app
COPY app/ ./app/
COPY static/ ./static/
COPY samples/ ./samples/

# Pre-create writeable dirs (uploads/cases/alerts persist via volume mount in prod)
RUN mkdir -p uploads data/cases data/reports

EXPOSE 8000

# Honor $PORT env (Render/Fly/HF spaces set this)
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --log-level info"]
