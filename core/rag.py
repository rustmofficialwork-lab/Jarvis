"""Hybrid RAG / Second Brain combining API embeddings (cosine similarity) with pure-Python BM25."""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import sqlite3
import threading
import time
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

SUPPORTED_TEXT_EXTS: Set[str] = {
    ".txt", ".md", ".py", ".js", ".ts", ".java", ".json", ".csv", ".yaml", ".yml", ".html", ".css", ".log", ".ini", ".cfg"
}


def _tokenize(text: str) -> List[str]:
    return [t for t in re.findall(r"[a-zA-Z0-9_\u0900-\u097F]+", text.lower()) if len(t) > 1]


def _chunk_text(text: str, chunk_size: int = 700, overlap: int = 120) -> List[str]:
    cleaned = re.sub(r"\n{3,}", "\n\n", text).strip()
    if not cleaned:
        return []
    if len(cleaned) <= chunk_size:
        return [cleaned]
    chunks: List[str] = []
    start = 0
    step = max(100, chunk_size - overlap)
    while start < len(cleaned):
        end = start + chunk_size
        piece = cleaned[start:end].strip()
        if piece:
            chunks.append(piece)
        if end >= len(cleaned):
            break
        start += step
    return chunks


def _read_document(path: Path) -> str:
    ext = path.suffix.lower()
    if ext == ".pdf":
        try:
            from pypdf import PdfReader  # type: ignore
            reader = PdfReader(str(path))
            return "\n".join((page.extract_text() or "") for page in reader.pages)
        except Exception:
            return ""
    if ext in SUPPORTED_TEXT_EXTS:
        try:
            return path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            return ""
    return ""


def _cosine_similarity(a: List[float], b: List[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (na * nb)


def _text_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", errors="ignore")).hexdigest()[:24]


@dataclass
class DocChunk:
    source: str
    chunk_index: int
    text: str
    tokens: List[str]
    tf: Counter
    embedding: Optional[List[float]] = None


class LocalRAG:
    """Hybrid RAG engine: API embeddings (Gemini/OpenAI) + SQLite vector cache + BM25 fallback."""

    def __init__(
        self,
        knowledge_dir: Path,
        cache_db: Optional[Path] = None,
        gemini_api_key: str = "",
        openai_api_key: str = "",
    ):
        self.knowledge_dir = Path(knowledge_dir)
        self.knowledge_dir.mkdir(parents=True, exist_ok=True)
        self.cache_db = Path(cache_db) if cache_db else self.knowledge_dir.parent / "data" / "jarvis.db"
        self.gemini_api_key = (gemini_api_key or os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY") or "").strip()
        self.openai_api_key = (openai_api_key or os.environ.get("OPENAI_API_KEY") or "").strip()
        self.chunks: List[DocChunk] = []
        self.df: Counter = Counter()
        self.avg_dl: float = 1.0
        self.indexed_files: int = 0
        self._lock = threading.RLock()
        self._dir_signature: Tuple[Tuple[str, int, int], ...] = ()

    def _embedding_provider(self) -> Optional[str]:
        if self.gemini_api_key:
            return "gemini"
        if self.openai_api_key:
            return "openai"
        return None

    def _ensure_cache_db(self) -> None:
        from core.db import open_db
        with open_db(self.cache_db, timeout=5.0) as conn:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS embeddings (key TEXT PRIMARY KEY, provider TEXT, vector TEXT, created_at REAL)"
            )

    def _get_cached_embedding(self, text_hash: str, provider: str) -> Optional[List[float]]:
        if not self.cache_db.exists():
            return None
        try:
            from core.db import open_db
            with open_db(self.cache_db, timeout=5.0) as conn:
                row = conn.execute(
                    "SELECT vector FROM embeddings WHERE key=? AND provider=?",
                    (text_hash, provider),
                ).fetchone()
            if row and row[0]:
                vec = json.loads(row[0])
                if isinstance(vec, list) and vec:
                    return [float(v) for v in vec]
        except Exception:
            return None
        return None

    def _save_cached_embedding(self, text_hash: str, provider: str, vector: List[float]) -> None:
        try:
            from core.db import open_db
            self._ensure_cache_db()
            with open_db(self.cache_db, timeout=5.0) as conn:
                conn.execute(
                    "INSERT OR REPLACE INTO embeddings (key, provider, vector, created_at) VALUES (?, ?, ?, ?)",
                    (text_hash, provider, json.dumps(vector), time.time()),
                )
        except Exception:
            pass

    def _fetch_embedding(self, text: str) -> Optional[List[float]]:
        """Fetch an embedding vector from Gemini or OpenAI API with SQLite caching."""
        provider = self._embedding_provider()
        if not provider:
            return None
        key = _text_hash(text)
        cached = self._get_cached_embedding(key, provider)
        if cached is not None:
            return cached
        try:
            from core.http_client import request_json
            if provider == "gemini":
                url = "https://generativelanguage.googleapis.com/v1beta/models/text-embedding-004:embedContent"
                data = request_json(
                    url,
                    method="POST",
                    payload={"content": {"parts": [{"text": text[:2000]}]}},
                    headers={"x-goog-api-key": self.gemini_api_key},
                    timeout=8.0,
                )
                vec = (data.get("embedding") or {}).get("values")
            else:
                url = "https://api.openai.com/v1/embeddings"
                data = request_json(
                    url,
                    method="POST",
                    payload={"model": "text-embedding-3-small", "input": text[:2000]},
                    headers={"Authorization": f"Bearer {self.openai_api_key}"},
                    timeout=8.0,
                )
                items = data.get("data") or []
                vec = items[0].get("embedding") if items else None
            if isinstance(vec, list) and vec:
                floats = [float(v) for v in vec]
                self._save_cached_embedding(key, provider, floats)
                return floats
        except Exception:
            return None
        return None

    def _compute_signature(self) -> Tuple[Tuple[str, int, int], ...]:
        self.knowledge_dir.mkdir(parents=True, exist_ok=True)
        sig: List[Tuple[str, int, int]] = []
        for path in sorted(self.knowledge_dir.rglob("*")):
            if not path.is_file() or path.name.lower() == "readme.txt":
                continue
            if path.suffix.lower() not in (SUPPORTED_TEXT_EXTS | {".pdf"}):
                continue
            try:
                st = path.stat()
                sig.append((path.relative_to(self.knowledge_dir).as_posix(), st.st_mtime_ns, st.st_size))
            except OSError:
                continue
        return tuple(sig)

    def index(self) -> Dict[str, int]:
        with self._lock:
            self.knowledge_dir.mkdir(parents=True, exist_ok=True)
            self.chunks.clear()
            self.df.clear()
            self.indexed_files = 0
            total_len = 0

            for path in sorted(self.knowledge_dir.rglob("*")):
                if not path.is_file() or path.name.lower() == "readme.txt":
                    continue
                if path.suffix.lower() not in (SUPPORTED_TEXT_EXTS | {".pdf"}):
                    continue
                content = _read_document(path)
                if not content.strip():
                    continue
                rel = path.relative_to(self.knowledge_dir).as_posix()
                pieces = _chunk_text(content)
                for idx, piece in enumerate(pieces):
                    toks = _tokenize(piece)
                    if not toks:
                        continue
                    tf = Counter(toks)
                    for term in tf:
                        self.df[term] += 1
                    self.chunks.append(DocChunk(source=rel, chunk_index=idx, text=piece, tokens=toks, tf=tf))
                    total_len += len(toks)
                self.indexed_files += 1

            self.avg_dl = (total_len / len(self.chunks)) if self.chunks else 1.0
            self._dir_signature = self._compute_signature()
            return {"files": self.indexed_files, "chunks": len(self.chunks)}

    def search(self, query: str, top_k: int = 4, use_embeddings: bool = True) -> List[Dict[str, object]]:
        """Run hybrid semantic (API embeddings) + BM25 search with graceful BM25-only fallback."""
        with self._lock:
            cur_sig = self._compute_signature()
            if cur_sig != self._dir_signature or (not self.chunks and cur_sig):
                self.index()
            q_tokens = _tokenize(query)
            if not q_tokens or not self.chunks:
                return []

            n_docs = len(self.chunks)
            k1 = 1.5
            b = 0.75
            now_ts = time.time()
            query_low = query.strip().lower()

            q_vec: Optional[List[float]] = None
            if use_embeddings and self._embedding_provider():
                q_vec = self._fetch_embedding(query)

            scored = []
            for ch in self.chunks:
                bm25 = 0.0
                dl = len(ch.tokens)
                for term in q_tokens:
                    freq = ch.tf.get(term, 0)
                    if freq == 0:
                        continue
                    df = self.df.get(term, 0)
                    idf = math.log((n_docs - df + 0.5) / (df + 0.5) + 1.0)
                    denom = freq + k1 * (1.0 - b + b * dl / max(1.0, self.avg_dl))
                    bm25 += idf * (freq * (k1 + 1.0)) / denom

                if bm25 > 0:
                    # Exact multi-word phrase boost
                    if len(q_tokens) >= 2 and query_low in ch.text.lower():
                        bm25 *= 1.35

                vec_score = 0.0
                if q_vec is not None:
                    if ch.embedding is None:
                        ch.embedding = self._fetch_embedding(ch.text)
                    if ch.embedding is not None:
                        vec_score = max(0.0, _cosine_similarity(q_vec, ch.embedding))

                score = bm25 + (vec_score * 3.0 if q_vec is not None else 0.0)
                if score > 0:
                    # Gentle recency tie-breaker (up to +15% for newly updated notes)
                    try:
                        mtime = (self.knowledge_dir / ch.source).stat().st_mtime
                        age_days = max(0.0, (now_ts - mtime) / 86400.0)
                        score *= (1.0 + 0.15 * math.exp(-age_days / 30.0))
                    except OSError:
                        pass
                    scored.append((score, {
                        "source": ch.source,
                        "chunk": ch.chunk_index,
                        "citation": f"{ch.source}#chunk-{ch.chunk_index}",
                        "score": round(score, 3),
                        "mode": "hybrid" if (q_vec is not None and vec_score > 0) else "bm25",
                        "text": ch.text,
                    }))
            scored.sort(key=lambda x: x[0], reverse=True)
            return [item for _, item in scored[:top_k]]

    def stats(self) -> Dict[str, object]:
        with self._lock:
            return {
                "indexed_files": self.indexed_files,
                "indexed_chunks": len(self.chunks),
                "embedding_provider": self._embedding_provider() or "none (bm25-only)",
            }
