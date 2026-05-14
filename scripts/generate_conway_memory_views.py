import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from conway_memory_views import (  # noqa: E402
    DEFAULT_CONWAY_LIMIT,
    DEFAULT_CONWAY_OUTPUT_DIR,
    DEFAULT_LOCALMIND_API_URL,
    DEFAULT_STALE_DAYS,
    DEFAULT_SYNTHESIS_MODEL,
    DEFAULT_SYNTHESIS_OLLAMA_URL,
    generate_conway_memory_views,
    to_pretty_json,
)


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate compiled Conway memory pages from LocalMind.")
    parser.add_argument(
        "--api-base-url",
        default=os.getenv("LOCALMIND_API_URL", DEFAULT_LOCALMIND_API_URL),
        help="LocalMind API base URL. Default: %(default)s",
    )
    parser.add_argument(
        "--api-token",
        default=os.getenv("LOCALMIND_API_TOKEN"),
        help="LocalMind API token. Falls back to LOCALMIND_API_TOKEN.",
    )
    parser.add_argument(
        "--output-dir",
        default=str(DEFAULT_CONWAY_OUTPUT_DIR),
        help="Directory for generated markdown pages. Default: %(default)s",
    )
    parser.add_argument("--limit", type=int, default=DEFAULT_CONWAY_LIMIT, help="Max conway_memory notes to inspect.")
    parser.add_argument("--stale-days", type=int, default=DEFAULT_STALE_DAYS, help="Age threshold for stale review.")
    parser.add_argument("--dry-run", action="store_true", help="Build the artifacts but do not write files.")
    parser.add_argument(
        "--enable-ai-synthesis",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Enable AI synthesis for category pages when a text-generation Ollama model is available.",
    )
    parser.add_argument(
        "--synthesis-ollama-url",
        default=os.getenv("CONWAY_SYNTHESIS_OLLAMA_URL", DEFAULT_SYNTHESIS_OLLAMA_URL),
        help="Ollama URL for Conway AI synthesis. Default: %(default)s",
    )
    parser.add_argument(
        "--synthesis-model",
        default=os.getenv("CONWAY_SYNTHESIS_OLLAMA_MODEL", DEFAULT_SYNTHESIS_MODEL),
        help="Explicit Ollama model for Conway AI synthesis. Auto-discovers a non-embedding model if omitted.",
    )
    args = parser.parse_args()

    if not args.api_token:
        raise SystemExit("LocalMind API token is required. Set --api-token or LOCALMIND_API_TOKEN.")

    report = generate_conway_memory_views(
        api_base_url=args.api_base_url,
        api_token=args.api_token,
        output_dir=Path(args.output_dir).expanduser(),
        limit=args.limit,
        stale_days=args.stale_days,
        dry_run=args.dry_run,
        enable_ai_synthesis=args.enable_ai_synthesis,
        synthesis_ollama_url=args.synthesis_ollama_url,
        synthesis_model=args.synthesis_model,
    )
    print(to_pretty_json(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
