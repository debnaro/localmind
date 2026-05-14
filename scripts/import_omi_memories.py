import argparse
import asyncio
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from omi_import import DEFAULT_LOCALMIND_API_URL, compact_sync_report, resolve_omi_db_path, sync_omi_memories_to_localmind


def main() -> int:
    parser = argparse.ArgumentParser(description="Import high-value Omi memories into LocalMind.")
    parser.add_argument("--db-path", help="Path to Omi sqlite database. Defaults to newest ~/Library/Application Support/Omi/users/*/omi.db")
    parser.add_argument(
        "--api-base-url",
        default=os.getenv("LOCALMIND_API_URL", DEFAULT_LOCALMIND_API_URL),
        help="LocalMind API base URL. Default: %(default)s",
    )
    parser.add_argument(
        "--api-token",
        default=os.getenv("LOCALMIND_API_TOKEN"),
        help="LocalMind API token. Falls back to LOCALMIND_API_TOKEN env vars.",
    )
    parser.add_argument("--limit", type=int, help="Optional limit on Omi memories to inspect.")
    parser.add_argument("--dry-run", action="store_true", help="Show what would be imported without sending to LocalMind.")
    parser.add_argument("--verbose", action="store_true", help="Include per-memory result details in output.")
    args = parser.parse_args()

    if not args.dry_run and not args.api_token:
        raise SystemExit("LocalMind API token is required. Set --api-token or LOCALMIND_API_TOKEN.")

    db_path = resolve_omi_db_path(args.db_path)
    report = asyncio.run(
        sync_omi_memories_to_localmind(
            db_path=db_path,
            api_base_url=args.api_base_url,
            api_token=args.api_token or "",
            limit=args.limit,
            dry_run=args.dry_run,
            include_details=args.verbose,
        )
    )
    if not args.dry_run and not args.verbose:
        report = compact_sync_report(report)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
