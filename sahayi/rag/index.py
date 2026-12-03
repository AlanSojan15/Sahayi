"""The knowledge index: chunks in SQLite, a keyword index (FTS5, BM25) and a vector index (numpy), searched together."""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np

from .. import db
from .chunker import chunk_doc
from .embed import Embedder
from .loader import load_dir
from .text import content_terms, stem

RRF_K = 60


@dataclass
class Hit:
    chunk_id: int
    source_id: str
    doc_id: str
    title: str
    heading: str
    text: str
    updated: str
    audience: str
    score: float                 # the fused score used for ranking
    bm25_rank: int | None = None
    bm25_score: float | None = None
    vector_rank: int | None = None
    cosine: float | None = None

    def as_dict(self) -> dict:
        return asdict(self)


@dataclass
class Result:
    query: str
    mode: str
    hits: list[Hit]
    confidence: str              # high | medium | low
    coverage: float              # share of the question's key words found in the best chunk

    def as_dict(self) -> dict:
        return {"query": self.query, "mode": self.mode, "confidence": self.confidence, "coverage": round(self.coverage, 2),
                "hits": [h.as_dict() for h in self.hits]}


def _fts_query(query: str) -> str | None:
    terms = list(dict.fromkeys(content_terms(query)))
    return " OR ".join(f'"{t}"' for t in terms) if terms else None


class KnowledgeIndex:
    def __init__(self, con, embedder: Embedder, kb_dir: Path):
        self.con, self.embedder, self.kb_dir = con, embedder, Path(kb_dir)
        self._matrix: np.ndarray | None = None
        self._ids: list[int] = []

    # ----- building ---------------------------------------------------------------------------
    def _fingerprint(self) -> str:
        h = hashlib.sha256(self.embedder.name.encode())
        for p in sorted(self.kb_dir.glob("*.md")):
            h.update(p.name.encode())
            h.update(p.read_bytes())
        return h.hexdigest()

    def ensure(self) -> dict | None:
        """Rebuild only when documents or the embedder changed."""
        row = db.one(self.con, "select value from kb_meta where key = 'fingerprint'")
        if row and row["value"] == self._fingerprint():
            return None
        return self.rebuild()

    def rebuild(self) -> dict:
        docs = load_dir(self.kb_dir)
        chunks = [(d, c) for d in docs for c in chunk_doc(d)]
        vectors = self.embedder.encode([f"{c.heading}\n{c.text}" for _, c in chunks]) if chunks else np.zeros((0, self.embedder.dim), np.float32)
        with db.transaction(self.con):
            for table in ("kb_chunks", "kb_docs"):
                self.con.execute(f"delete from {table}")
            self.con.execute("insert into kb_fts(kb_fts) values ('delete-all')")
            for d in docs:
                n = sum(1 for dd, _ in chunks if dd.id == d.id)
                self.con.execute("insert into kb_docs values (?,?,?,?,?,?)", (d.id, d.title, d.updated, d.audience, d.path, n))
            for (d, c), vec in zip(chunks, vectors):
                cur = self.con.execute("insert into kb_chunks(doc_id, ord, heading, text, embedding) values (?,?,?,?,?)",
                                       (c.doc_id, c.ord, c.heading, c.text, vec.astype(np.float32).tobytes()))
                self.con.execute("insert into kb_fts(rowid, text, heading) values (?,?,?)", (cur.lastrowid, c.text, c.heading))
            for k, v in (("fingerprint", self._fingerprint()), ("embedder", self.embedder.name), ("dim", str(self.embedder.dim))):
                self.con.execute("insert into kb_meta values (?,?) on conflict(key) do update set value = excluded.value", (k, v))
        self._matrix = None
        return {"docs": len(docs), "chunks": len(chunks), "embedder": self.embedder.name}

    def stats(self) -> dict:
        return {"docs": db.one(self.con, "select count(*) n from kb_docs")["n"], "chunks": db.one(self.con, "select count(*) n from kb_chunks")["n"],
                "embedder": self.embedder.name}

    def docs(self) -> list[dict]:
        return db.rows(self.con, "select id, title, updated, audience, path, n_chunks from kb_docs order by audience, title")

    # ----- searching --------------------------------------------------------------------------
    def _load_matrix(self):
        if self._matrix is None:
            rows = self.con.execute("select id, embedding from kb_chunks order by id").fetchall()
            self._ids = [r["id"] for r in rows]
            self._matrix = (np.vstack([np.frombuffer(r["embedding"], dtype=np.float32) for r in rows])
                            if rows else np.zeros((0, self.embedder.dim), np.float32))
        return self._matrix

    def _bm25(self, query: str, audiences: tuple[str, ...], limit: int) -> list[tuple[int, float]]:
        q = _fts_query(query)
        if not q:
            return []
        marks = ",".join("?" * len(audiences))
        rows = self.con.execute(
            f"""select c.id as id, bm25(kb_fts, 1.0, 2.0) as s from kb_fts
                join kb_chunks c on c.id = kb_fts.rowid join kb_docs d on d.id = c.doc_id
                where kb_fts match ? and d.audience in ({marks}) order by s limit ?""", (q, *audiences, limit)).fetchall()
        return [(r["id"], -r["s"]) for r in rows]

    def _vector(self, query: str, audiences: tuple[str, ...], limit: int) -> list[tuple[int, float]]:
        m = self._load_matrix()
        if not len(m):
            return []
        sims = m @ self.embedder.encode([query])[0]
        allowed = {r["id"] for r in self.con.execute(
            f"select c.id from kb_chunks c join kb_docs d on d.id = c.doc_id where d.audience in ({','.join('?' * len(audiences))})", audiences)}
        order = [i for i in np.argsort(-sims) if self._ids[i] in allowed][:limit]
        return [(self._ids[i], float(sims[i])) for i in order]

    def search(self, query: str, k: int = 4, audience: str = "public", mode: str = "hybrid", pool: int = 20) -> Result:
        """audience='public' sees only public documents; 'staff' sees everything. The filter is applied inside both searches."""
        audiences = ("public",) if audience == "public" else ("public", "staff")
        bm = self._bm25(query, audiences, pool) if mode in ("hybrid", "bm25") else []
        vec = self._vector(query, audiences, pool) if mode in ("hybrid", "vector") else []
        fused: dict[int, float] = {}
        info: dict[int, dict] = {}
        for rank, (cid, s) in enumerate(bm, 1):
            fused[cid] = fused.get(cid, 0) + 1 / (RRF_K + rank)
            info.setdefault(cid, {}).update(bm25_rank=rank, bm25_score=round(s, 3))
        for rank, (cid, s) in enumerate(vec, 1):
            fused[cid] = fused.get(cid, 0) + 1 / (RRF_K + rank)
            info.setdefault(cid, {}).update(vector_rank=rank, cosine=round(s, 3))
        top = sorted(fused, key=fused.get, reverse=True)[:k]
        hits = []
        for cid in top:
            r = db.one(self.con, """select c.id, c.doc_id, c.ord, c.heading, c.text, d.title, d.updated, d.audience
                                    from kb_chunks c join kb_docs d on d.id = c.doc_id where c.id = ?""", (cid,))
            hits.append(Hit(chunk_id=cid, source_id=f"{r['doc_id']}#{r['ord']}", doc_id=r["doc_id"], title=r["title"], heading=r["heading"],
                            text=r["text"], updated=r["updated"], audience=r["audience"], score=round(fused[cid], 5), **info[cid]))
        coverage = self._coverage(query, hits[0]) if hits else 0.0
        return Result(query, mode, hits, self._confidence(coverage), coverage)

    @staticmethod
    def _coverage(query: str, best: Hit) -> float:
        terms = {stem(t) for t in content_terms(query)}
        if not terms:
            return 0.0
        have = {stem(t) for t in content_terms(best.heading + " " + best.text)}
        return len(terms & have) / len(terms)

    @staticmethod
    def _confidence(coverage: float) -> str:
        """A simple, explainable rule: how many of the question's key words does the best chunk contain?"""
        return "high" if coverage >= 0.6 else "medium" if coverage >= 0.4 else "low"
