import pytest

from sahayi import db
from sahayi.evals import retrieval
from sahayi.rag import chunker, loader
from sahayi.rag.index import KnowledgeIndex
from sahayi.rag.embed import HashingEmbedder
from sahayi.config import ROOT


def doc(body, **kw):
    return loader.Doc(id="d", title="Guide", updated="2026-01-01", audience="public", path="d.md", body=body, **kw)


def test_chunks_follow_headings_and_carry_the_path():
    chunks = chunker.chunk_doc(doc("# Guide\nintro line\n## Shipping\n### Fees\nfee text\n## Returns\nreturn text"))
    assert [c.heading for c in chunks] == ["Guide", "Guide > Shipping > Fees", "Guide > Returns"]
    assert all("Returns" not in c.text for c in chunks[:2])


def test_long_sections_split_with_overlap():
    body = "# Guide\n" + "\n".join(f"- line {i} " + "word " * 20 for i in range(12))
    chunks = chunker.chunk_doc(doc(body), max_words=60, overlap_lines=1)
    assert len(chunks) > 3
    for a, b in zip(chunks, chunks[1:]):
        assert a.text.splitlines()[-1] == b.text.splitlines()[0]          # the overlap line
    assert all(len(c.text.split()) <= 60 + 25 for c in chunks)


def test_loader_reads_front_matter_and_rejects_bad_audience(tmp_path):
    (tmp_path / "a.md").write_text("---\ntitle: A\nupdated: 2026-02-02\naudience: staff\n---\n# A\nhello")
    d = loader.parse(tmp_path / "a.md")
    assert (d.title, d.updated, d.audience, d.body) == ("A", "2026-02-02", "staff", "# A\nhello")
    (tmp_path / "b.md").write_text("---\naudience: everyone\n---\nx")
    with pytest.raises(ValueError):
        loader.parse(tmp_path / "b.md")


@pytest.mark.parametrize("mode", ["bm25", "vector", "hybrid"])
def test_staff_documents_never_reach_customers(shared_kb, mode):
    for q in ["refund approval limit", "what can support staff approve", "goodwill credit", "owner approval", "photo checks batch number",
              "repeat claims three refund requests"]:
        res = shared_kb.search(q, k=6, audience="public", mode=mode)
        assert all(h.audience == "public" for h in res.hits), (q, [h.source_id for h in res.hits])
    staff = shared_kb.search("what can support staff approve", k=4, audience="staff")
    assert staff.hits[0].doc_id == "internal-refund-playbook"


def test_odd_queries_do_not_break_the_keyword_index(shared_kb):
    for q in ['what\'s the "refund" (policy)? AND OR NOT *', "", "   ", "!!!", "a" * 500, "NEAR(refund shipping)", "refund:"]:
        shared_kb.search(q)           # must not raise


def test_hybrid_finds_expected_chunks(shared_kb):
    cases = {"My jar arrived broken, what should I do?": "returns-and-refunds", "Can I cancel after it has shipped?": "cancellations-and-changes",
             "Why is my coconut oil solid?": "shelf-life-and-storage", "Is chammanthi podi vegan?": "allergens-and-ingredients"}
    for q, doc_id in cases.items():
        assert doc_id in [h.doc_id for h in shared_kb.search(q, k=3).hits], q


def test_out_of_scope_questions_get_low_confidence(shared_kb):
    for q in ["What is the capital of France?", "Who won the cricket match yesterday?", "How do I reset my Instagram password?"]:
        assert shared_kb.search(q).confidence == "low"
    assert shared_kb.search("how long do refunds take").confidence in ("high", "medium")


def test_hits_report_why_they_matched(shared_kb):
    h = shared_kb.search("banana chips refrigerate").hits[0]
    assert h.bm25_rank is not None and h.vector_rank is not None and h.score > 0 and h.source_id.count("#") == 1


def test_index_rebuilds_only_when_documents_change(tmp_path):
    kb = tmp_path / "kb"
    kb.mkdir()
    (kb / "a.md").write_text("---\ntitle: A\n---\n# A\nsomething about pickles")
    con = db.connect(tmp_path / "x.sqlite")
    db.init(con)
    ix = KnowledgeIndex(con, HashingEmbedder(), kb)
    assert ix.ensure()["chunks"] == 1
    assert ix.ensure() is None
    (kb / "a.md").write_text("---\ntitle: A\n---\n# A\nsomething about pickles\n## More\nand chips")
    assert ix.ensure()["chunks"] == 2
    assert [h.doc_id for h in ix.search("chips").hits] == ["a", "a"] or ix.search("chips").hits[0].heading.endswith("More")


def test_retrieval_quality_does_not_regress(shared_kb):
    """A floor, not a target: if a change to chunking or search drops these, the eval has caught something."""
    res = retrieval.evaluate(shared_kb)
    hybrid = res["modes"]["hybrid"]
    assert hybrid["hit@3"] >= 0.85 and hybrid["mrr"] >= 0.75
    assert hybrid["abstained"] == "7/7"
    assert hybrid["hit@3"] >= res["modes"]["vector"]["hit@3"]
