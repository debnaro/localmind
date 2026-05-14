from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import close_db_pool, compact_notes, compaction_backlog, init_db_pool, reset_actor, run_default_compaction, set_actor


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Create compact LocalMind memory digests without deleting raw notes.")
    parser.add_argument("--source", help="Optional source to compact, e.g. telegram or omi.")
    parser.add_argument("--note-type", help="Optional note type to compact, e.g. thought or memory.")
    parser.add_argument("--older-than-days", type=int, default=60)
    parser.add_argument("--limit", type=int, default=100)
    parser.add_argument("--backlog", action="store_true", help="Only print compaction backlog.")
    parser.add_argument("--defaults", action="store_true", help="Run safe default compaction policies.")
    return parser.parse_args()


async def run() -> dict:
    args = parse_args()
    await init_db_pool()
    tokens = set_actor("localmind-compaction", "compaction")
    try:
        if args.backlog:
            return await compaction_backlog(
                older_than_days=args.older_than_days,
                source=args.source,
                note_type=args.note_type,
            )
        if args.source:
            return await compact_notes(
                source=args.source,
                note_type=args.note_type,
                older_than_days=args.older_than_days,
                limit=args.limit,
            )
        return await run_default_compaction()
    finally:
        reset_actor(tokens)
        await close_db_pool()


def main() -> int:
    result = asyncio.run(run())
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
