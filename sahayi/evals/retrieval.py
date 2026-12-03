"""Retrieval evaluation: does the search find the chunk that holds the answer?

For each answerable question the golden set names a fact (a phrase that must appear in a retrieved chunk).
We report, for bm25, vector and hybrid search:
  hit@1 / hit@3: the answer-bearing chunk is the first / among the first three results
  MRR: average of 1 / rank of the first answer-bearing chunk (higher is better, 1.0 is perfect)
For unanswerable questions we report how often search says confidence is low (so the agent can decline), and for answerable
questions how often it wrongly says low (which would make the agent decline when it should answer).
"""
from __future__ import annotations

import json
from pathlib import Path

GOLDEN = Path(__file__).with_name("golden_retrieval.json")
MODES = ("bm25", "vector", "hybrid")


def load_cases() -> list[dict]:
    return json.loads(GOLDEN.read_text(encoding="utf-8"))


def evaluate(index, k: int = 3, cases: list[dict] | None = None) -> dict:
    cases = cases or load_cases()
    out: dict = {"embedder": index.embedder.name, "k": k, "modes": {}, "misses": []}
    for mode in MODES:
        ans = [c for c in cases if c["kind"] == "answerable"]
        unans = [c for c in cases if c["kind"] == "unanswerable"]
        h1 = h3 = wrongly = 0
        rr = 0.0
        detail = []
        for c in ans:
            res = index.search(c["q"], k=max(k, 5), audience=c["audience"], mode=mode)
            rank = next((i for i, h in enumerate(res.hits, 1) if c["fact"].lower() in h.text.lower()), None)
            h1 += rank == 1
            h3 += rank is not None and rank <= k
            rr += 1 / rank if rank else 0
            wrongly += res.confidence == "low"
            detail.append({"q": c["q"], "rank": rank, "top": res.hits[0].source_id if res.hits else None})
        abstain = sum(index.search(c["q"], k=k, audience=c["audience"], mode=mode).confidence == "low" for c in unans)
        out["modes"][mode] = {"hit@1": round(h1 / len(ans), 3), f"hit@{k}": round(h3 / len(ans), 3), "mrr": round(rr / len(ans), 3),
                              "abstained": f"{abstain}/{len(unans)}", "wrongly_abstained": f"{wrongly}/{len(ans)}"}
        if mode == "hybrid":
            out["misses"] = [d for d in detail if d["rank"] is None or d["rank"] > k]
    out["n_answerable"] = len([c for c in cases if c["kind"] == "answerable"])
    out["n_unanswerable"] = len([c for c in cases if c["kind"] == "unanswerable"])
    return out


def format_table(res: dict) -> str:
    k = res["k"]
    lines = [f"Retrieval eval ({res['n_answerable']} answerable, {res['n_unanswerable']} unanswerable questions, embedder {res['embedder']})",
             f"{'mode':<8} {'hit@1':>6} {'hit@'+str(k):>6} {'MRR':>6}  abstained  wrongly abstained"]
    for m, v in res["modes"].items():
        lines.append(f"{m:<8} {v['hit@1']:>6} {v['hit@'+str(k)]:>6} {v['mrr']:>6}  {v['abstained']:<9}  {v['wrongly_abstained']}")
    if res["misses"]:
        lines.append("Hybrid misses: " + "; ".join(f"{d['q']} (rank {d['rank']})" for d in res["misses"]))
    return "\n".join(lines)
