"""Command line: python -m sahayi <command>

  serve            start the web app (chat at /, staff console at /staff.html)
  seed [--force]   create the demo shop data (orders, stock)
  reindex          rebuild the knowledge search index
  ask "question"   ask the agent from the terminal (shows each tool call)
  eval retrieval   measure search quality (bm25 vs vector vs hybrid)
  eval agent       run the conversation scenarios
"""
from __future__ import annotations

import argparse
import sys

from . import db, seed
from .agent.loop import Agent, new_session
from .config import load_settings
from .evals import agent as agent_eval
from .evals import retrieval as retrieval_eval
from .rag.embed import get_embedder
from .rag.index import KnowledgeIndex


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="sahayi", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("serve")
    s = sub.add_parser("seed"); s.add_argument("--force", action="store_true")
    sub.add_parser("reindex")
    a = sub.add_parser("ask"); a.add_argument("question"); a.add_argument("--staff", action="store_true")
    e = sub.add_parser("eval"); e.add_argument("which", choices=["retrieval", "agent"])
    args = p.parse_args(argv)

    settings = load_settings()
    if args.cmd == "serve":
        import uvicorn
        from .api import create_app
        print(f"Sahayi on http://localhost:{settings.port}  (model: {'Claude ' + settings.model if settings.api_key else 'scripted demo, no API key'})")
        uvicorn.run(create_app(settings), host="127.0.0.1", port=settings.port, log_level="warning")
        return 0

    con = db.connect(settings.db_path)
    db.init(con)
    if args.cmd == "seed":
        seed.seed(con, settings.today, force=args.force)
        print("Demo shop data is in place.")
        return 0
    if not con.execute("select 1 from products limit 1").fetchone():
        seed.seed(con, settings.today)
    index = KnowledgeIndex(con, get_embedder(settings.embedder), settings.kb_dir)
    if args.cmd == "reindex":
        print(index.rebuild())
        return 0
    index.ensure()
    if args.cmd == "ask":
        from .api import make_llm
        agent = Agent(make_llm(settings), con, index, settings)
        sid = new_session(con, "staff" if args.staff else "customer")
        for ev in agent.run_turn(sid, args.question):
            if ev["type"] == "tool_call":
                print(f"  -> {ev['name']}({ev['input']})")
            elif ev["type"] == "tool_result":
                print(f"     {'ok' if ev['ok'] else 'refused'}: {ev['summary']}")
            elif ev["type"] == "final":
                print("\n" + ev["text"])
            elif ev["type"] == "error":
                print("\nError:", ev["message"])
        return 0
    if args.cmd == "eval":
        if args.which == "retrieval":
            print(retrieval_eval.format_table(retrieval_eval.evaluate(index)))
        else:
            from .api import make_llm
            print(agent_eval.format_table(agent_eval.evaluate(make_llm(settings), settings, index.embedder, settings.kb_dir, demo=settings.mode == "demo")))
    return 0


if __name__ == "__main__":
    sys.exit(main())
