"""LlamaParse wrapper - multimodal PDF parsing to clean Markdown."""
import asyncio
from pathlib import Path
from typing import Any

from .config import LLAMA_CLOUD_API_KEY


async def parse_document(file_path: Path) -> dict[str, Any]:
    """Parse a document with LlamaParse, preserving tables and structure.

    Returns: {"markdown": str, "pages": int, "source": str, "mode": "llamaparse"|"fallback"}
    """
    suffix = file_path.suffix.lower()

    # If LlamaParse key available and file is parseable, use real service.
    if LLAMA_CLOUD_API_KEY and suffix in {".pdf", ".docx", ".pptx", ".xlsx", ".png", ".jpg", ".jpeg"}:
        try:
            from llama_cloud_services import LlamaParse  # type: ignore

            parser = LlamaParse(
                api_key=LLAMA_CLOUD_API_KEY,
                result_type="markdown",
                parse_mode="parse_page_with_agent",
                # Preserve tables / charts / financial document structure
                premium_mode=False,
                verbose=False,
            )
            result = await asyncio.to_thread(parser.load_data, str(file_path))
            docs = result if isinstance(result, list) else [result]
            md = "\n\n---\n\n".join(d.text for d in docs if getattr(d, "text", None))
            return {
                "markdown": md or "(empty)",
                "pages": len(docs),
                "source": file_path.name,
                "mode": "llamaparse",
            }
        except Exception as e:
            return {
                "markdown": f"LlamaParse failed: {e}\n\n{_fallback_text(file_path)}",
                "pages": 1,
                "source": file_path.name,
                "mode": "fallback-after-error",
            }

    return {
        "markdown": _fallback_text(file_path),
        "pages": 1,
        "source": file_path.name,
        "mode": "fallback",
    }


def _fallback_text(file_path: Path) -> str:
    try:
        return file_path.read_text(encoding="utf-8", errors="ignore")
    except Exception:
        return f"(binary file: {file_path.name})"
