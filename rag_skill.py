"""Local Second Brain / RAG skill querying knowledge/ documents."""
from __future__ import annotations

from typing import Dict, Optional

SKILL_DESCRIPTION = "Index and search local knowledge/ documents (TXT, MD, PDF, code)."
SKILL_ACTIONS = ["search", "reindex"]


def reindex(context: Optional[Dict[str, object]] = None) -> Dict[str, object]:
    if not context or not context.get("rag"):
        return {"ok": False, "error": "RAG engine not available"}
    stats = context["rag"].index()
    return {"ok": True, **stats, "output": f"Indexed {stats['files']} file(s), {stats['chunks']} chunk(s)."}


def search(query: str, context: Optional[Dict[str, object]] = None) -> Dict[str, object]:
    if not context or not context.get("rag"):
        return {"ok": False, "error": "RAG engine not available"}
    hits = context["rag"].search(query, top_k=4)
    if not hits:
        return {"ok": True, "hits": [], "output": f"No local notes matched '{query}'. Drop files into knowledge/ folder."}
    formatted = "\n".join(f"- [{h['source']}] {h['text'][:220]}" for h in hits)
    return {"ok": True, "hits": hits, "output": f"Found {len(hits)} match(es):\n{formatted}"}
