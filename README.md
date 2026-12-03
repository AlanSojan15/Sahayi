# Sahayi

A support and operations assistant for a small food shop (the fictional Nadan Pantry), built to learn **RAG** and **AI agents** on one real, working project.

- **Customers** chat about delivery, refunds, products and their orders.
- **Staff** use a console to approve refunds, read every step the assistant took, try the search, and run the evals.
- The assistant **can only request** refunds. A person approves them.

Read the guide first or alongside: open `docs/index.html` in a browser (17 short pages, one per topic).

## Run it

You need Python 3.10 or newer (built and tested on 3.13).

```bash
cd sahayi
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python -m sahayi serve
```

Open http://localhost:8000 (customer chat) and http://localhost:8000/staff.html (staff console, key `staff-demo`).
The first start creates `data/sahayi.sqlite` with demo orders and builds the search index.

### Three modes

| Mode | When | What answers |
|---|---|---|
| **Demo** | no API key | A scripted rule engine. It is *not* a language model and only handles the example questions below. Search, tools, approvals, traces and evals are all real. A banner in the chat says so. |
| **Claude** | `ANTHROPIC_API_KEY` set in `.env` or the environment | The Claude API over HTTPS decides which tools to call and writes the answers. |
| **Gemini** | `GEMINI_API_KEY` set and no Anthropic key | Google Gemini through its OpenAI-compatible endpoint. Gemini has a free tier, with rate limits. |

To use a model: `cp .env.example .env`, put your key in `ANTHROPIC_API_KEY` or `GEMINI_API_KEY`, restart. A Gemini key is free at https://aistudio.google.com/apikey. If both keys are set, Claude is used.

## Try this (works in demo mode)

1. Chat: `How long do refunds take?` Click the source chip under the answer.
2. Chat: `My order is NP-10231, email anjali.menon@example.com`
3. Chat: `My kadumanga pickle jar arrived damaged, I have a photo, yes`
4. Staff console > **Approvals**: the request is waiting. Approve or reject it.
5. Staff console > **Conversations**: open the chat and expand each step.
6. Staff console > **Search playground**: try `my jar arrived broken` in `bm25` and `vector` mode.
7. Staff console > **Evals**: run both. Then read the guide's evaluation pages.

More demo orders: `NP-10252 sneha.george@example.com` (can be cancelled), `NP-10245 rahul.varma@example.com` (shipped), `NP-10198 joseph.mathew@example.com` (delivered too long ago for a refund), `NP-10240 priya.nair@example.com` (late shipment).

## Commands

```bash
python -m sahayi serve                  # web app
python -m sahayi ask "question"         # terminal; prints each tool call (add --staff for staff mode)
python -m sahayi eval retrieval         # search quality: bm25 vs vector vs hybrid
python -m sahayi eval agent             # conversation scenarios
python -m sahayi reindex                # after editing sahayi/kb/*.md or changing the embedder
python -m sahayi seed --force           # reset the demo shop data
python -m pytest                        # 61 tests
```

## Settings (environment or `.env`)

| Variable | Default | Meaning |
|---|---|---|
| `ANTHROPIC_API_KEY` | empty | Enables Claude mode |
| `SAHAYI_MODEL` | `claude-sonnet-5-5` | Claude model name sent to the API |
| `GEMINI_API_KEY` | empty | Enables Gemini mode (when no Anthropic key is set) |
| `GEMINI_MODEL` | `gemini-3-flash-preview` | Gemini model name |
| `SAHAYI_EMBEDDER` | `hash` | `hash`, `sentence-transformers` or `voyage` |
| `SAHAYI_STAFF_KEY` / `SAHAYI_OWNER_KEY` | `staff-demo` / `owner-demo` | Staff console key; owner key for refunds above Rs 1,500 |
| `SAHAYI_DATA_DIR` | `./data` | Where the database lives |
| `SAHAYI_TODAY` | real date | Pin the date for repeatable runs |
| `PORT` | `8000` | Web port |

## Where things are

```
sahayi/
  rag/          loader, chunker, embedders, hybrid index (SQLite FTS5 + numpy)
  kb/           the nine knowledge documents (edit these, then reindex)
  agent/        loop.py  tools.py  guardrails.py  prompts.py  llm.py  demo.py
  evals/        retrieval.py + golden_retrieval.json, agent.py (scenarios)
  api.py        Starlette app, chat streamed as server-sent events
  approvals.py  the only code that decides a refund
web/            customer chat (index.html) and staff console (staff.html), no build step
docs/           the learning guide (open index.html)
tests/          57 tests
```

## What has and has not been tested

Tested: search and its eval, every tool rule, the agent loop (with scripted models, including one that obeys a prompt injection), the HTTP API against a running server, both web pages in a real browser (no console errors, no horizontal scroll at 390px), and both evals with the demo model.

**Not tested:** live calls to the Claude API (the build machine could not reach it), and the optional sentence-transformers and Voyage embedders. Those are written to the documented interfaces. If something fails on your first real call, the API's error text is shown; please treat that as the first thing to debug.

## Known limits

The default embedder is lexical, not semantic (see the guide). One known retrieval miss is kept on purpose: "How long to deliver to Gangtok?". Refund approval records a decision only; no payment is made. The staff key is a shared string, not real authentication. The guide's "Toward production" page lists what to change for real use.
