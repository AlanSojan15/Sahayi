"""SQLite storage for shop data, conversations, approvals, traces and the knowledge index."""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from .config import IST

SCHEMA = """
create table if not exists products (
  sku text primary key, name text not null, price integer not null, unit text not null, category text not null);
create table if not exists stock (
  sku text primary key references products(sku), qty integer not null, restock_date text);
create table if not exists customers (
  id integer primary key, name text not null, email text not null, phone text not null);
create table if not exists orders (
  id text primary key, customer_id integer not null references customers(id), status text not null
    check (status in ('placed','packing','shipped','delivered','cancelled')),
  created_at text not null, delivered_at text, total integer not null, shipping integer not null,
  payment text not null, city text not null, pin text not null);
create table if not exists order_items (
  order_id text not null references orders(id), sku text not null references products(sku),
  qty integer not null, price integer not null);
create table if not exists shipments (
  order_id text primary key references orders(id), carrier text not null, tracking_no text not null,
  status text not null, eta text, events_json text not null default '[]');

create table if not exists sessions (
  id text primary key, role text not null, created_at text not null, verified_json text not null default '[]');
create table if not exists messages (
  session_id text not null references sessions(id), idx integer not null, role text not null,
  content_json text not null, created_at text not null, primary key (session_id, idx));
create table if not exists approvals (
  id integer primary key autoincrement, session_id text, order_id text not null, kind text not null,
  amount integer not null, reason text not null, evidence text not null default '',
  status text not null default 'pending' check (status in ('pending','approved','rejected')),
  needs_owner integer not null default 0, created_at text not null, decided_at text, decided_note text);
create table if not exists handoffs (
  id integer primary key autoincrement, session_id text, reason text not null, summary text not null,
  status text not null default 'open', created_at text not null);
create table if not exists traces (
  id integer primary key autoincrement, session_id text, turn integer not null, kind text not null,
  name text not null, input_json text not null, output_json text not null, ms integer not null,
  tokens_in integer, tokens_out integer, ok integer not null default 1, created_at text not null);
create index if not exists traces_session on traces(session_id, id);

create table if not exists kb_docs (
  id text primary key, title text not null, updated text, audience text not null, path text not null, n_chunks integer not null);
create table if not exists kb_chunks (
  id integer primary key, doc_id text not null references kb_docs(id), ord integer not null, heading text not null,
  text text not null, embedding blob);
create virtual table if not exists kb_fts using fts5(text, heading, content='kb_chunks', content_rowid='id', tokenize='porter unicode61');
create table if not exists kb_meta (key text primary key, value text not null);
create table if not exists eval_runs (
  id integer primary key autoincrement, kind text not null, created_at text not null, summary_json text not null, detail_json text not null);
"""


def now_iso() -> str:
    return datetime.now(IST).isoformat(timespec="seconds")


def connect(path: str | Path) -> sqlite3.Connection:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path, check_same_thread=False, isolation_level=None, timeout=10)
    con.row_factory = sqlite3.Row
    con.execute("pragma foreign_keys = on")
    con.execute("pragma journal_mode = wal")
    return con


def init(con: sqlite3.Connection) -> None:
    con.executescript(SCHEMA)


@contextmanager
def transaction(con: sqlite3.Connection):
    con.execute("begin immediate")
    try:
        yield con
    except BaseException:
        con.execute("rollback")
        raise
    else:
        con.execute("commit")


def rows(con, sql: str, params=()) -> list[dict]:
    return [dict(r) for r in con.execute(sql, params).fetchall()]


def one(con, sql: str, params=()) -> dict | None:
    r = con.execute(sql, params).fetchone()
    return dict(r) if r else None


def dumps(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, default=str)
