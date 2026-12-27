"""Local RAG / Second Brain indexing the knowledge/ folder using pure Python BM25."""
from __future__ import annotations

import math
import re
import threading
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Set, Tuple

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


@dataclass
class DocChunk:
    source: str
    chunk_index: int
    text: str
    tokens: List[str]
    tf: Counter


class LocalRAG:
    """Lightweight BM25 local document search engine with zero ML downloads."""

    def __init__(self, knowledge_dir: Path):
        self.knowledge_dir = Path(knowledge_dir)
        self.knowledge_dir.mkdir(parents=True, exist_ok=True)
        self.chunks: List[DocChunk] = []
        self.df: Counter = Counter()
        self.avg_dl: float = 1.0
        self.indexed_files: int = 0
        self._lock = threading.RLock()
        self._dir_signature: Tuple[Tuple[str, int, int], ...] = ()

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

    def search(self, query: str, top_k: int = 4) -> List[Dict[str, object]]:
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
            now_ts = __import__("time").time()
            query_low = query.strip().lower()
            scored = []
            for ch in self.chunks:
                score = 0.0
                dl = len(ch.tokens)
                for term in q_tokens:
                    freq = ch.tf.get(term, 0)
                    if freq == 0:
                        continue
                    df = self.df.get(term, 0)
                    idf = math.log((n_docs - df + 0.5) / (df + 0.5) + 1.0)
                    denom = freq + k1 * (1.0 - b + b * dl / max(1.0, self.avg_dl))
                    score += idf * (freq * (k1 + 1.0)) / denom
                if score > 0:
                    # Exact multi-word phrase boost
                    if len(q_tokens) >= 2 and query_low in ch.text.lower():
                        score *= 1.35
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
                        "text": ch.text,
                    }))
            scored.sort(key=lambda x: x[0], reverse=True)
            return [item for _, item in scored[:top_k]]

    def stats(self) -> Dict[str, int]:
        with self._lock:
            return {"indexed_files": self.indexed_files, "indexed_chunks": len(self.chunks)}
