from __future__ import annotations

import math
import os
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DOCS = ROOT / "data" / "docs"
TOKEN_RE = re.compile(r"[a-z0-9]+(?:[.,][0-9]+)?%?|[\u4e00-\u9fff]+", re.IGNORECASE)
SENTENCE_RE = re.compile(r"[^。！？\n]+[。！？]?")


def tokenize(text: str) -> list[str]:
    """Chinese character bigrams plus ASCII words/numbers for sparse vectors."""
    tokens: list[str] = []
    for raw in TOKEN_RE.findall(text.lower()):
        if raw.isascii():
            tokens.append(raw.replace(",", ""))
        elif len(raw) == 1:
            tokens.append(raw)
        else:
            tokens.extend(raw[i : i + 2] for i in range(len(raw) - 1))
            tokens.extend(list(raw))
    return tokens


@dataclass(frozen=True)
class Chunk:
    chunk_id: str
    source: str
    title: str
    heading: str
    text: str


def load_chunks(docs_dir: str | Path | None = None) -> list[Chunk]:
    directory = Path(docs_dir or os.getenv("DOCS_PATH", DEFAULT_DOCS))
    chunks: list[Chunk] = []
    for path in sorted(directory.glob("*.md")):
        title = path.stem
        heading = title
        buffer: list[str] = []
        index = 1

        def flush() -> None:
            nonlocal index, buffer
            text = "\n".join(buffer).strip()
            if text:
                chunks.append(
                    Chunk(
                        chunk_id=f"{path.stem}#{index}",
                        source=path.name,
                        title=title,
                        heading=heading,
                        text=text,
                    )
                )
                index += 1
            buffer = []

        for line in path.read_text(encoding="utf-8").splitlines():
            if line.startswith("# "):
                title = line[2:].strip()
            elif line.startswith("## "):
                flush()
                heading = line[3:].strip()
            elif line.strip():
                buffer.append(line.strip())
        flush()
    return chunks


class VectorIndex:
    """Small persistent-friendly sparse vector index with cosine similarity.

    It is intentionally dependency-free for a reliable classroom demo. The
    interface mirrors a vector database: documents are embedded as weighted
    sparse vectors, then queried by cosine similarity with exact-term boosts.
    """

    def __init__(self, chunks: list[Chunk] | None = None):
        self.chunks = chunks if chunks is not None else load_chunks()
        doc_tokens = [Counter(tokenize(f"{c.title} {c.heading} {c.text}")) for c in self.chunks]
        df: Counter[str] = Counter()
        for counts in doc_tokens:
            df.update(counts.keys())
        total = max(len(self.chunks), 1)
        self.idf = {term: math.log((total + 1) / (count + 1)) + 1.0 for term, count in df.items()}
        self.vectors = [self._vector(counts) for counts in doc_tokens]
        self.norms = [math.sqrt(sum(v * v for v in vector.values())) or 1.0 for vector in self.vectors]

    def _vector(self, counts: Counter[str]) -> dict[str, float]:
        return {
            term: (1.0 + math.log(count)) * self.idf.get(term, 1.0)
            for term, count in counts.items()
        }

    def search(self, query: str, k: int = 3, source: str | None = None) -> list[dict[str, Any]]:
        query_counts = Counter(tokenize(query))
        query_vector = self._vector(query_counts)
        query_norm = math.sqrt(sum(v * v for v in query_vector.values())) or 1.0
        results: list[dict[str, Any]] = []
        query_lower = query.lower().replace(",", "")
        for chunk, vector, norm in zip(self.chunks, self.vectors, self.norms):
            if source and chunk.source != source:
                continue
            dot = sum(value * vector.get(term, 0.0) for term, value in query_vector.items())
            score = dot / (query_norm * norm)
            text_lower = f"{chunk.title} {chunk.heading} {chunk.text}".lower().replace(",", "")
            # Hybrid retrieval: exact product names, numbers and policy phrases
            # receive a small boost in addition to vector similarity.
            exact_hits = sum(1 for term in set(query_counts) if len(term) >= 2 and term in text_lower)
            score += min(0.18, exact_hits * 0.018)
            if query_lower in text_lower:
                score += 0.08
            results.append(
                {
                    "chunk_id": chunk.chunk_id,
                    "source": chunk.source,
                    "title": chunk.title,
                    "heading": chunk.heading,
                    "text": chunk.text,
                    "score": round(score, 4),
                }
            )
        results.sort(key=lambda item: item["score"], reverse=True)
        return results[: max(1, min(k, 8))]


class RagService:
    def __init__(self, index: VectorIndex | None = None):
        self.index = index or VectorIndex()

    def search(self, query: str, k: int = 3, source: str | None = None) -> list[dict[str, Any]]:
        return self.index.search(query, k=k, source=source)

    def answer(self, question: str, k: int = 3) -> dict[str, Any]:
        hits = self.search(question, k=k)
        if not hits or hits[0]["score"] <= 0:
            return {"answer": "文件中沒有相關資訊。", "citations": [], "contexts": []}
        query_terms = set(tokenize(question))
        candidates: list[tuple[int, int, str, dict[str, Any]]] = []
        answer_hits = [hit for hit in hits if hit["score"] >= hits[0]["score"] * 0.45]
        for hit_index, hit in enumerate(answer_hits):
            sentences = [s.strip() for s in SENTENCE_RE.findall(hit["text"]) if s.strip()]
            for sentence in sentences:
                overlap = len(query_terms.intersection(tokenize(sentence)))
                if overlap:
                    candidates.append((overlap, -hit_index, sentence, hit))
        candidates.sort(key=lambda item: (item[0], item[1]), reverse=True)
        selected: list[tuple[str, dict[str, Any]]] = []
        for _, _, sentence, hit in candidates:
            if sentence not in [item[0] for item in selected]:
                selected.append((sentence, hit))
            if len(selected) >= 3:
                break
        if not selected and hits:
            first = next((s.strip() for s in SENTENCE_RE.findall(hits[0]["text"]) if s.strip()), hits[0]["text"])
            selected = [(first, hits[0])]
        answer_parts = []
        citations = []
        for sentence, hit in selected:
            citation = f"[{hit['source']}#{hit['chunk_id'].split('#')[-1]}]"
            answer_parts.append(f"{sentence}{citation}")
            if hit not in citations:
                citations.append(hit)
        return {
            "answer": "".join(answer_parts),
            "citations": [
                {
                    "chunk_id": hit["chunk_id"],
                    "source": hit["source"],
                    "heading": hit["heading"],
                    "score": hit["score"],
                    "preview": hit["text"][:120],
                }
                for hit in citations
            ],
            "contexts": [hit["text"] for hit in hits],
            "hits": hits,
        }
