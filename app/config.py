import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
UPLOAD_DIR = ROOT / "uploads"
DATA_DIR = ROOT / "data"
STATIC_DIR = ROOT / "static"
SAMPLES_DIR = ROOT / "samples"

UPLOAD_DIR.mkdir(exist_ok=True)
DATA_DIR.mkdir(exist_ok=True)


def _load_env():
    env_path = ROOT / ".env"
    if not env_path.exists():
        return
    for line in env_path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip())


_load_env()

LLAMA_CLOUD_API_KEY = os.environ.get("LLAMA_CLOUD_API_KEY", "")
OPENAI_API_KEY = os.environ.get("OPENAI_API_KEY", "")
OPENAI_MODEL = os.environ.get("OPENAI_MODEL", "gpt-4o-mini")

# NVIDIA NIM
NVIDIA_BASE_URL = os.environ.get("NVIDIA_BASE_URL", "https://integrate.api.nvidia.com/v1")
NVIDIA_LLM_API_KEY = os.environ.get("NVIDIA_LLM_API_KEY", "")
NVIDIA_LLM_MODEL = os.environ.get("NVIDIA_LLM_MODEL", "meta/llama-3.3-70b-instruct")
NVIDIA_EMBED_API_KEY = os.environ.get("NVIDIA_EMBED_API_KEY", "")
NVIDIA_EMBED_MODEL = os.environ.get("NVIDIA_EMBED_MODEL", "nvidia/nv-embedqa-e5-v5")
NVIDIA_GUARDRAIL_API_KEY = os.environ.get("NVIDIA_GUARDRAIL_API_KEY", "")
NVIDIA_GUARDRAIL_MODEL = os.environ.get("NVIDIA_GUARDRAIL_MODEL", "meta/llama-3.1-8b-instruct")

# Backwards-compat flag — True if ANY LLM is configured.
HAS_LLM = bool(OPENAI_API_KEY) or bool(NVIDIA_LLM_API_KEY)
HAS_NVIDIA = bool(NVIDIA_LLM_API_KEY)
HAS_GUARDRAIL = bool(NVIDIA_GUARDRAIL_API_KEY)
