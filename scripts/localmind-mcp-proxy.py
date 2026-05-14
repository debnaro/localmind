#!/usr/bin/env python3
import argparse
import json
import os
import sys
from typing import Any, Dict, Optional

import httpx


DEFAULT_URL = os.getenv("LOCALMIND_MCP_URL", "http://127.0.0.1:8766/mcp")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="LocalMind stdio-to-HTTP MCP proxy")
    parser.add_argument("--token", help="Bearer token for the remote MCP server")
    parser.add_argument("--url", default=DEFAULT_URL, help="Remote MCP URL")
    return parser.parse_args()


def read_message(stdin: Any) -> Optional[Dict[str, Any]]:
    headers: Dict[str, str] = {}
    line = stdin.readline()
    if not line:
        return None

    if line.startswith(b"Content-Length:"):
        while line and line.strip():
            key, value = line.decode("utf-8").split(":", 1)
            headers[key.strip().lower()] = value.strip()
            line = stdin.readline()
        length = int(headers["content-length"])
        body = stdin.read(length)
        if not body:
            return None
        return json.loads(body.decode("utf-8"))

    return json.loads(line.decode("utf-8"))


def write_message(stdout: Any, payload: Dict[str, Any]) -> None:
    body = json.dumps(payload, separators=(",", ":"))
    stdout.write((body + "\n").encode("utf-8"))
    stdout.flush()


def error_response(message_id: Any, message: str) -> Dict[str, Any]:
    return {
        "jsonrpc": "2.0",
        "id": message_id,
        "error": {"code": -32000, "message": message},
    }


def main() -> int:
    args = parse_args()
    token = args.token or os.getenv("LOCALMIND_MCP_TOKEN", "").strip()
    if not token:
        sys.stderr.write("LOCALMIND_MCP_TOKEN is required\n")
        return 1

    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json, text/event-stream",
        "Content-Type": "application/json",
    }

    with httpx.Client(timeout=120.0) as client:
        while True:
            message: Optional[Dict[str, Any]] = None
            try:
                message = read_message(sys.stdin.buffer)
                if message is None:
                    return 0
                sys.stderr.write(f"[proxy] → {json.dumps(message)}\n")
                sys.stderr.flush()
                # Notifications have no "id" — fire and forget, no response to stdout
                if "id" not in message:
                    client.post(args.url, headers=headers, json=message)
                    continue
                response = client.post(args.url, headers=headers, json=message)
                response.raise_for_status()

                content_type = response.headers.get("content-type", "")
                if "text/event-stream" in content_type:
                    # Parse SSE: collect all data: lines, prefer result over error
                    candidates = []
                    for line in response.text.splitlines():
                        if line.startswith("data:"):
                            data_str = line[len("data:"):].strip()
                            if data_str and data_str != "[DONE]":
                                try:
                                    candidates.append(json.loads(data_str))
                                except json.JSONDecodeError:
                                    pass
                    # Prefer a response with "result" over one with "error"
                    payload = next((c for c in candidates if "result" in c), None)
                    if payload is None:
                        payload = candidates[0] if candidates else error_response(message.get("id"), "Empty SSE response")
                else:
                    payload = response.json()
                    # FastMCP may return a batch list — unwrap single-item batches
                    if isinstance(payload, list):
                        payload = payload[0] if payload else error_response(message.get("id"), "Empty batch response")

                sys.stderr.write(f"[proxy] ← {json.dumps(payload)}\n")
                sys.stderr.flush()
            except json.JSONDecodeError as exc:
                payload = error_response(message.get("id") if message else None, f"Invalid JSON input: {exc}")
            except httpx.HTTPError as exc:
                payload = error_response(message.get("id") if message else None, f"HTTP proxy error: {exc}")
            except Exception as exc:
                payload = error_response(message.get("id") if message else None, f"Proxy error: {exc}")

            write_message(sys.stdout.buffer, payload)


if __name__ == "__main__":
    raise SystemExit(main())
