import sys
from datetime import date
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sahayi import db, seed
from sahayi.agent.loop import Agent, new_session
from sahayi.config import ROOT, Settings
from sahayi.rag.embed import HashingEmbedder
from sahayi.rag.index import KnowledgeIndex

TODAY = date(2026, 11, 21)


@pytest.fixture(scope="session")
def shared_kb(tmp_path_factory):
    """Index the documents once; it is read-only in tests."""
    con = db.connect(tmp_path_factory.mktemp("kb") / "kb.sqlite")
    db.init(con)
    ix = KnowledgeIndex(con, HashingEmbedder(), ROOT / "sahayi" / "kb")
    ix.rebuild()
    return ix


@pytest.fixture
def settings(tmp_path):
    return Settings(db_path=tmp_path / "t.sqlite", kb_dir=ROOT / "sahayi" / "kb", api_key="", model="test", embedder="hash",
                    staff_key="k", today=TODAY, port=0)


@pytest.fixture
def world(settings):
    """A fresh database with shop data and the knowledge index, for tests that change data."""
    con = db.connect(settings.db_path)
    db.init(con)
    seed.seed(con, TODAY)
    ix = KnowledgeIndex(con, HashingEmbedder(), settings.kb_dir)
    ix.rebuild()
    return con, ix, settings


def run(agent: Agent, sid: str, text: str) -> list[dict]:
    return list(agent.run_turn(sid, text))


def final_of(events: list[dict]) -> dict:
    return next(e for e in events if e["type"] == "final")


@pytest.fixture
def make_agent(world):
    con, ix, settings = world

    def make(llm, role="customer"):
        return Agent(llm, con, ix, settings), new_session(con, role)
    return make
