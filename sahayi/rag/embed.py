"""Turn text into vectors.

HashingEmbedder needs nothing installed and gives the same answer every time. It hashes words, word pairs
and character n-grams into a fixed-size vector, so it matches spelling variants ("pikle") and overlapping words
but does NOT understand meaning ("refund" is not close to "money back"). For real semantic search use
SentenceTransformerEmbedder (local) or VoyageEmbedder (API). Switch with SAHAYI_EMBEDDER.
"""
from __future__ import annotations

import os
import zlib

import numpy as np

from .text import STOPWORDS, stem, words


class Embedder:
    name = "base"
    dim = 0

    def encode(self, texts: list[str]) -> np.ndarray:  # pragma: no cover - interface
        raise NotImplementedError


def _h(token: str) -> int:
    return zlib.crc32(token.encode("utf-8"))


class HashingEmbedder(Embedder):
    name = "hash-512"

    def __init__(self, dim: int = 512):
        self.dim = dim

    def _features(self, text: str) -> dict[str, float]:
        toks = [stem(w) for w in words(text) if w not in STOPWORDS]
        feats: dict[str, float] = {}
        for t in toks:
            feats["w:" + t] = feats.get("w:" + t, 0.0) + 1.0
            padded = f"<{t}>"
            for n in (3, 4):
                for i in range(len(padded) - n + 1):
                    g = "c:" + padded[i:i + n]
                    feats[g] = feats.get(g, 0.0) + 0.25
        for a, b in zip(toks, toks[1:]):
            feats[f"b:{a}_{b}"] = feats.get(f"b:{a}_{b}", 0.0) + 0.8
        return feats

    def encode(self, texts: list[str]) -> np.ndarray:
        out = np.zeros((len(texts), self.dim), dtype=np.float32)
        for row, text in enumerate(texts):
            for feat, weight in self._features(text).items():
                h = _h(feat)
                sign = 1.0 if (h >> 31) & 1 else -1.0
                out[row, h % self.dim] += sign * (1.0 + np.log(weight) if weight > 1 else weight)
        norms = np.linalg.norm(out, axis=1, keepdims=True)
        norms[norms == 0] = 1.0
        return out / norms


class SentenceTransformerEmbedder(Embedder):
    """Local semantic embeddings. Needs: pip install sentence-transformers (downloads a model on first use)."""

    def __init__(self, model: str = "sentence-transformers/all-MiniLM-L6-v2"):
        from sentence_transformers import SentenceTransformer  # imported here so the project runs without it

        self._m = SentenceTransformer(model)
        self.name = f"st:{model}"
        self.dim = self._m.get_sentence_embedding_dimension()

    def encode(self, texts: list[str]) -> np.ndarray:
        return np.asarray(self._m.encode(texts, normalize_embeddings=True), dtype=np.float32)


class VoyageEmbedder(Embedder):
    """Embeddings through Voyage AI's HTTP API. Needs VOYAGE_API_KEY."""

    def __init__(self, model: str | None = None):
        self.model = model or os.environ.get("VOYAGE_MODEL", "voyage-3")
        self.name = f"voyage:{self.model}"
        self.dim = len(self.encode(["dimension probe"])[0])

    def encode(self, texts: list[str]) -> np.ndarray:
        import requests

        out: list[list[float]] = []
        for i in range(0, len(texts), 64):
            r = requests.post("https://api.voyageai.com/v1/embeddings", timeout=30,
                              headers={"Authorization": f"Bearer {os.environ['VOYAGE_API_KEY']}"},
                              json={"input": texts[i:i + 64], "model": self.model})
            r.raise_for_status()
            out.extend(d["embedding"] for d in r.json()["data"])
        m = np.asarray(out, dtype=np.float32)
        return m / np.maximum(np.linalg.norm(m, axis=1, keepdims=True), 1e-9)


def get_embedder(name: str) -> Embedder:
    if name in ("hash", "hashing"):
        return HashingEmbedder()
    if name in ("st", "sentence-transformers"):
        return SentenceTransformerEmbedder()
    if name == "voyage":
        return VoyageEmbedder()
    raise ValueError(f"Unknown embedder {name!r}. Use hash, sentence-transformers or voyage.")
