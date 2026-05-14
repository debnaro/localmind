import asyncio
import os
import tempfile
import traceback
from pathlib import Path
from typing import Any

import httpx
from dotenv import load_dotenv
from mlx_whisper import transcribe

from core import (
    SETTINGS,
    capture_note,
    close_db_pool,
    extract_urls,
    get_brain_state,
    init_db_pool,
    recent_notes,
    search_notes,
    set_actor,
    reset_actor,
)

load_dotenv()

API_BASE = f"https://api.telegram.org/bot{SETTINGS.telegram_bot_token}"
FILE_BASE = f"https://api.telegram.org/file/bot{SETTINGS.telegram_bot_token}"
OFFSET_PATH = Path(__file__).resolve().parent / "telegram.offset"


def load_offset() -> int:
    if OFFSET_PATH.exists():
        return int(OFFSET_PATH.read_text(encoding="utf-8").strip() or "0")
    return 0


def save_offset(offset: int) -> None:
    OFFSET_PATH.write_text(str(offset), encoding="utf-8")


async def telegram_api(method: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    async with httpx.AsyncClient(timeout=120.0) as client:
        try:
            response = await client.post(f"{API_BASE}/{method}", json=payload or {})
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            status = exc.response.status_code
            body = exc.response.text[:500]
            raise RuntimeError(f"Telegram API error for {method}: status={status} body={body}") from exc
        return response.json()


async def send_message(chat_id: str, text: str) -> None:
    await telegram_api("sendMessage", {"chat_id": chat_id, "text": text})


def allowed_chat(chat_id: str) -> bool:
    if not SETTINGS.telegram_allowed_chat_ids:
        return False
    return chat_id in SETTINGS.telegram_allowed_chat_ids


def summarize_recent(rows: list[dict[str, Any]]) -> str:
    if not rows:
        return "No recent notes."
    return "\n".join(
        f"- {row['note_type']} [{row['source']}]: {row['content'][:120]}"
        for row in rows[:5]
    )


def summarize_search(rows: list[dict[str, Any]]) -> str:
    if not rows:
        return "No matching notes."
    return "\n".join(
        f"- {row['note_type']} [{row['source']}] {row['similarity']}: {row['content'][:120]}"
        for row in rows[:5]
    )


async def download_telegram_file(file_id: str) -> str:
    file_info = await telegram_api("getFile", {"file_id": file_id})
    file_path = file_info["result"]["file_path"]
    suffix = Path(file_path).suffix or ".bin"
    fd, temp_path = tempfile.mkstemp(prefix="brain-voice-", suffix=suffix)
    os.close(fd)

    async with httpx.AsyncClient(timeout=120.0) as client:
        async with client.stream("GET", f"{FILE_BASE}/{file_path}") as response:
            response.raise_for_status()
            content_length = int(response.headers.get("content-length", "0") or "0")
            if content_length and content_length > SETTINGS.max_telegram_file_bytes:
                raise RuntimeError("Telegram file exceeds size limit")
            total = 0
            with open(temp_path, "wb") as handle:
                async for chunk in response.aiter_bytes():
                    total += len(chunk)
                    if total > SETTINGS.max_telegram_file_bytes:
                        raise RuntimeError("Telegram file exceeds size limit")
                    handle.write(chunk)
    return temp_path


async def transcribe_voice_file(path: str) -> str | None:
    loop = asyncio.get_running_loop()
    result = await loop.run_in_executor(
        None,
        lambda: transcribe(path, path_or_hf_repo=SETTINGS.whisper_model),
    )
    text = result.get("text", "").strip()
    if not text:
        return None
    return text


async def handle_message(message: dict[str, Any]) -> None:
    chat_id = str(message["chat"]["id"])
    if not allowed_chat(chat_id):
        return

    text = message.get("text", "").strip()
    actor_tokens = set_actor(f"telegram:{chat_id}", "telegram")
    try:
        if text.startswith("/recent"):
            recent = await recent_notes(limit=5)
            await send_message(chat_id, summarize_recent(recent))
            return

        if text.startswith("/search"):
            query = text.replace("/search", "", 1).strip()
            if not query:
                await send_message(chat_id, "Usage: /search your query")
                return
            results = await search_notes(query, limit=5)
            await send_message(chat_id, summarize_search(results))
            return

        if text.startswith("/focus"):
            focus = await get_brain_state("focus")
            await send_message(chat_id, f"Current focus: {focus.get('current', '')}")
            return

        if text.startswith("/capture"):
            text = text.replace("/capture", "", 1).strip()

        if message.get("voice"):
            temp_path = await download_telegram_file(message["voice"]["file_id"])
            try:
                text = await transcribe_voice_file(temp_path)
            finally:
                Path(temp_path).unlink(missing_ok=True)

        if not text and message.get("caption"):
            text = message["caption"].strip()

        if not text:
            await send_message(chat_id, "Nothing to capture.")
            return

        urls = extract_urls(text)
        metadata = {
            "telegram_chat_id": chat_id,
            "telegram_message_id": message["message_id"],
            "urls": urls,
        }
        result = await capture_note(
            content=text,
            note_type="thought",
            source="telegram",
            source_ref=f"{chat_id}:{message['message_id']}",
            metadata=metadata,
            tags=["telegram"] + (["link"] if urls else []),
            sensitivity="S0",
            ingest_status="captured",
        )
        await send_message(chat_id, f"Captured note {result['id']} ({result['status']}).")
    finally:
        reset_actor(actor_tokens)


async def run_loop() -> None:
    if not SETTINGS.telegram_bot_token:
        print("telegram-bot: TELEGRAM_BOT_TOKEN not configured, exiting")
        return
    if not SETTINGS.telegram_allowed_chat_ids:
        print("telegram-bot: TELEGRAM_ALLOWED_CHAT_IDS not configured, exiting")
        return

    await init_db_pool()
    offset = load_offset()
    try:
        while True:
            try:
                payload = {"timeout": 30, "offset": offset}
                response = await telegram_api("getUpdates", payload)
                for update in response.get("result", []):
                    message = update.get("message")
                    if message:
                        await handle_message(message)
                    offset = update["update_id"] + 1
                    save_offset(offset)
            except Exception as exc:
                print(f"telegram-bot: loop error: {exc}")
                traceback.print_exc()
            await asyncio.sleep(SETTINGS.telegram_poll_interval_seconds)
    finally:
        await close_db_pool()


if __name__ == "__main__":
    asyncio.run(run_loop())
