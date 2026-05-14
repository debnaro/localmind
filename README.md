# LocalMind

LocalMind is a local-first memory layer for AI agents.

It captures notes from APIs, MCP clients, Obsidian, Telegram, and optional device/app imports, stores them in PostgreSQL with pgvector, embeds them with Ollama, and exposes fast retrieval through REST and MCP.

The goal is simple: give Codex, Claude, ChatGPT, Cursor, or your own agents a durable context layer that you own.

LocalMind is built for developers who want practical agent memory without handing their private context to another SaaS.

## What It Does

- Captures notes, decisions, project logs, tasks, and memories.
- Searches memory semantically with pgvector and Ollama embeddings.
- Exposes a Streamable HTTP MCP server for AI clients.
- Syncs Markdown notes from an Obsidian vault.
- Captures Telegram text, links, and voice notes.
- Retries failed embeddings instead of losing notes.
- Generates compact `brain_prime` packets for new agent threads.
- Supports lightweight task coordination for agent work.
- Supports note graph links such as `supersedes`, `contradicts`, and `supports`.
- Creates `memory_digest` notes from old low-value notes without deleting raw data.

## Architecture

```text
Obsidian / Telegram / REST / MCP / Omi
                  |
                  v
              FastAPI API
                  |
                  v
        PostgreSQL + pgvector
                  |
                  v
          Ollama embeddings
                  |
                  v
      MCP tools for AI agents
```

## Core Services

- `server.py`: REST API for capture, search, notes, tasks, health, maintenance, and reports.
- `mcp_server.py`: Streamable HTTP MCP server for AI clients.
- `obsidian_watcher.py`: periodic Obsidian ingest plus embedding retry batches.
- `telegram_bot.py`: Telegram capture bot.
- `scripts/run_memory_compaction.py`: creates digest notes from old low-level notes.
- `scripts/generate_localmind_reports.py`: generates Markdown health/source/task/prime reports.

## Requirements

- macOS or Linux
- Python 3.12+
- PostgreSQL with `pgvector`
- Ollama
- An embedding model, for example `nomic-embed-text`

Optional:

- Obsidian vault
- Telegram bot token
- Omi local database
- launchd on macOS for background services

## Quick Start

1. Install PostgreSQL, pgvector, and Ollama.

```bash
brew install postgresql@16 pgvector ollama python@3.12
ollama pull nomic-embed-text
```

2. Create a database.

```bash
createdb localmind
psql localmind -c 'CREATE EXTENSION IF NOT EXISTS vector;'
psql localmind -f schema.sql
```

3. Create a virtual environment.

```bash
python3.12 -m venv .venv
./.venv/bin/pip install --upgrade pip
./.venv/bin/pip install -r requirements.txt
```

4. Configure environment.

```bash
cp .env.example .env
```

Edit `.env` and set at least:

```env
DATABASE_URL=postgresql://localhost/localmind
LOCALMIND_API_TOKEN=replace-with-a-long-random-secret
MCP_CLIENT_TOKENS_JSON={"codex":"replace-with-another-long-random-secret"}
```

5. Run the REST API.

```bash
./.venv/bin/uvicorn server:app --host 127.0.0.1 --port 8765
```

6. Run the MCP server.

```bash
./.venv/bin/uvicorn mcp_server:app --host 127.0.0.1 --port 8766
```

## Capture A Note

```bash
curl -X POST http://127.0.0.1:8765/capture \
  -H "X-API-Token: $LOCALMIND_API_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "content": "LocalMind is now capturing local notes.",
    "note_type": "thought",
    "source": "manual",
    "tags": ["demo"]
  }'
```

## Search Memory

```bash
curl "http://127.0.0.1:8765/search?q=local%20notes&limit=5" \
  -H "X-API-Token: $LOCALMIND_API_TOKEN"
```

## MCP Client Configuration

For clients that support Streamable HTTP MCP:

```toml
[mcp_servers.localmind]
url = "http://127.0.0.1:8766/mcp"
bearer_token_env_var = "LOCALMIND_MCP_TOKEN"
```

For clients that only support stdio MCP, use the proxy:

```json
{
  "mcpServers": {
    "localmind": {
      "command": "/path/to/localmind/.venv/bin/python",
      "args": ["/path/to/localmind/scripts/localmind-mcp-proxy.py"],
      "env": {
        "LOCALMIND_MCP_URL": "http://127.0.0.1:8766/mcp",
        "LOCALMIND_MCP_TOKEN": "replace-with-client-token"
      }
    }
  }
}
```

Ready-to-edit examples are included in `examples/`:

- `examples/codex-mcp.example.toml`
- `examples/claude_desktop_config.example.json`
- `examples/capture-note.example.json`
- `examples/capture-decision.example.json`

## Main MCP Tools

- `brain_search`
- `brain_recent`
- `brain_get_note`
- `brain_capture`
- `brain_capture_decision`
- `brain_prime`
- `brain_task_create`
- `brain_task_ready`
- `brain_task_claim`
- `brain_task_close`
- `brain_note_link`
- `brain_note_links`
- `brain_note_backlinks`
- `brain_compaction_backlog`
- `brain_run_default_compaction`

## Prime Packet

`brain_prime(project="Your Project")` returns a compact startup packet for a new agent thread:

- current focus
- goals
- ready/in-progress/blocked tasks
- recent decisions
- recent memory digests
- relevant notes
- source quality summary

Use it instead of pasting large context into every agent prompt.

Example agent prompt:

```text
Start by calling brain_prime(project="My Project"). Use the result as context, then continue the task.
```

## Obsidian Ingest

Set:

```env
OBSIDIAN_VAULT_PATH=/absolute/path/to/your/vault
OBSIDIAN_INBOX_DIR=Inbox
OBSIDIAN_DAILY_NOTES_DIR=Daily Notes
```

Run once:

```bash
curl -X POST http://127.0.0.1:8765/ingest/obsidian/sync \
  -H "X-API-Token: $LOCALMIND_API_TOKEN"
```

Or run the watcher:

```bash
./.venv/bin/python obsidian_watcher.py
```

## Embedding Retry

Notes are still stored when Ollama fails. They keep `embedding = NULL` and `ingest_status = embedding_failed`.

```bash
curl http://127.0.0.1:8765/maintenance/embeddings/backlog \
  -H "X-API-Token: $LOCALMIND_API_TOKEN"

curl -X POST "http://127.0.0.1:8765/maintenance/embeddings/retry?limit=25" \
  -H "X-API-Token: $LOCALMIND_API_TOKEN"
```

## Memory Compaction

LocalMind can create compact `memory_digest` notes from old low-level notes.

It does not delete raw notes. Raw notes are tagged as `compacted`, and agents can read digests first.

```bash
./.venv/bin/python scripts/run_memory_compaction.py --defaults
```

Default policies:

- Telegram `thought` notes older than 60 days.
- Omi `memory` notes older than 30 days.
- MCP `youtube_summary` notes older than 30 days.

## Decision Notes

Use `brain_capture_decision` for durable implementation or operational decisions.

Decision notes use:

```md
# Title

## Context
...

## Decision
...

## Why
...

## Next
...
```

## Note Graph Links

Use note links for durable relationships:

- `relates_to`
- `duplicates`
- `supersedes`
- `contradicts`
- `supports`
- `replies_to`
- `evidence`
- `decision`
- `source`
- `context`

Example:

```text
brain_note_link(from_note_id="new-note", to_note_id="old-note", link_type="supersedes")
```

## Reports

Generate Markdown reports:

```bash
export LOCALMIND_API_TOKEN="replace-with-your-api-token"
./.venv/bin/python scripts/generate_localmind_reports.py \
  --api-base-url http://127.0.0.1:8765 \
  --output-dir ./generated
```

Generated reports:

- `LocalMind Health.md`
- `LocalMind Sources.md`
- `LocalMind Tasks.md`
- `LocalMind Prime.md`

## Tests

```bash
./.venv/bin/python -m unittest discover -s tests -p "test_*.py" -v
```

## macOS launchd

The `launchd/` directory contains templates with placeholders:

- `__LOCALMIND_DIR__`
- `__HOME_DIR__`
- `__LOCALMIND_API_TOKEN__`

Use `deploy.sh` after filling `.env`.

```bash
./deploy.sh
```

## Security Notes

- Never commit `.env`.
- Use long random API and MCP tokens.
- Bind services to `127.0.0.1` unless you know what you are doing.
- Do not expose the REST or MCP ports to the public internet without an authenticated reverse proxy.
- Review imported notes before publishing any database dump or generated report.

## Project Status

This is an early but usable local-first memory system. The architecture is intentionally simple: PostgreSQL, pgvector, Ollama, FastAPI, and MCP.

The project is built for people who want an owned context layer for AI agents, not a hosted SaaS memory product.
