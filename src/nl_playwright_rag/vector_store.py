from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from .embeddings import EmbeddingClient
from .utils.fs import read_json, write_json
from .token_utils import estimate_token_count, split_text_safely


@dataclass
class SearchHit:
    score: float
    chunk: dict[str, Any]


class LocalVectorStore:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.rows: list[dict[str, Any]] = []
        if self.path.exists():
            data = read_json(self.path)
            self.rows = data.get("rows", [])

    def build(self, chunks: list[dict[str, Any]], embedder: EmbeddingClient, batch_size: int | None = None) -> None:
        rows: list[dict[str, Any]] = []
        embedding_chunks = expand_chunks_for_embedding(
            chunks,
            embedder.settings.embedding_max_input_tokens,
            embedder.settings.embedding_chunk_overlap_tokens,
        )
        effective_batch_size = batch_size or embedder.settings.embedding_batch_size
        for i in range(0, len(embedding_chunks), effective_batch_size):
            batch = embedding_chunks[i:i + effective_batch_size]
            texts = [chunk_to_embedding_text(c) for c in batch]
            vectors = embedder.embed_texts(texts)
            for chunk, vector in zip(batch, vectors):
                rows.append({"chunk": chunk, "embedding": vector})
        self.rows = rows
        write_json(self.path, {
            "rows": rows,
            "sourceChunkCount": len(chunks),
            "embeddingChunkCount": len(embedding_chunks),
        })

    def search(self, query: str, embedder: EmbeddingClient, top_k: int = 8, filters: dict[str, str] | None = None) -> list[SearchHit]:
        if not self.rows:
            return []
        q = np.array(embedder.embed_text(query), dtype=np.float32)
        q_norm = np.linalg.norm(q) or 1.0
        hits: list[SearchHit] = []
        for row in self.rows:
            chunk = row["chunk"]
            if filters and any(chunk.get(k) != v for k, v in filters.items()):
                continue
            v = np.array(row["embedding"], dtype=np.float32)
            score = float(np.dot(q, v) / (q_norm * (np.linalg.norm(v) or 1.0)))
            # Keyword bonus keeps retrieval useful even for small projects.
            score += keyword_bonus(query, chunk_to_embedding_text(chunk))
            hits.append(SearchHit(score=score, chunk=chunk))
        hits.sort(key=lambda h: h.score, reverse=True)
        return hits[:top_k]


def expand_chunks_for_embedding(chunks: list[dict[str, Any]], max_tokens: int, overlap_tokens: int) -> list[dict[str, Any]]:
    expanded: list[dict[str, Any]] = []
    for chunk in chunks:
        text = chunk_to_embedding_text(chunk)
        if estimate_token_count(text) <= max_tokens:
            expanded.append(chunk)
            continue
        # Keep source mapping intact while splitting only the vector-index view.
        parts = split_text_safely(
            str(chunk.get("text") or ""),
            max_tokens=max(1000, max_tokens - 500),
            overlap_tokens=overlap_tokens,
        )
        if not parts:
            expanded.append(chunk)
            continue
        for idx, part in enumerate(parts, start=1):
            sub = dict(chunk)
            sub["id"] = f"{chunk.get('id', 'chunk')}::embed_part_{idx}"
            sub["text"] = part
            metadata = dict(chunk.get("metadata") or {})
            metadata["parentChunkId"] = chunk.get("id")
            metadata["embeddingPart"] = idx
            metadata["embeddingPartCount"] = len(parts)
            metadata["embeddingSplit"] = True
            sub["metadata"] = metadata
            sub["summary"] = f"{chunk.get('summary', '')} [embedding split {idx}/{len(parts)}]"
            expanded.append(sub)
    return expanded


def chunk_to_embedding_text(chunk: dict[str, Any]) -> str:
    fields = [
        chunk.get("kind", ""),
        chunk.get("file", ""),
        chunk.get("className", ""),
        chunk.get("methodName", ""),
        chunk.get("summary", ""),
        chunk.get("text", ""),
    ]
    return "\n".join(str(f) for f in fields if f)


def keyword_bonus(query: str, text: str) -> float:
    q_words = {w.lower() for w in query.replace("_", " ").split() if len(w) > 2}
    t = text.lower()
    if not q_words:
        return 0.0
    matches = sum(1 for w in q_words if w in t)
    return min(0.25, matches * 0.025)
