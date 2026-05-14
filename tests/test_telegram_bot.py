import asyncio
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import telegram_bot


class TelegramBotTests(unittest.TestCase):
    def test_allowed_chat_fails_closed_without_allowlist(self):
        original_allowed = list(telegram_bot.SETTINGS.telegram_allowed_chat_ids)
        try:
            object.__setattr__(telegram_bot.SETTINGS, "telegram_allowed_chat_ids", [])
            self.assertFalse(telegram_bot.allowed_chat("123"))
        finally:
            object.__setattr__(telegram_bot.SETTINGS, "telegram_allowed_chat_ids", original_allowed)

    def test_offset_is_saved_after_successful_processing(self):
        async def run():
            original_telegram_api = telegram_bot.telegram_api
            original_handle_message = telegram_bot.handle_message
            original_save_offset = telegram_bot.save_offset
            original_init_db_pool = telegram_bot.init_db_pool
            original_close_db_pool = telegram_bot.close_db_pool
            original_sleep = telegram_bot.asyncio.sleep
            original_bot_token = telegram_bot.SETTINGS.telegram_bot_token
            original_allowed = list(telegram_bot.SETTINGS.telegram_allowed_chat_ids)

            saved_offsets = []
            handled_messages = []
            call_count = {"sleep": 0}

            async def fake_telegram_api(method, payload=None):
                if method == "getUpdates":
                    return {
                        "result": [
                            {
                                "update_id": 41,
                                "message": {
                                    "message_id": 7,
                                    "chat": {"id": 123},
                                    "text": "hello",
                                },
                            }
                        ]
                    }
                return {"ok": True}

            async def fake_handle_message(message):
                self.assertEqual(saved_offsets, [])
                handled_messages.append(message["message_id"])

            def fake_save_offset(offset):
                saved_offsets.append(offset)

            async def fake_init_db_pool():
                return None

            async def fake_close_db_pool():
                return None

            async def fake_sleep(_seconds):
                call_count["sleep"] += 1
                raise asyncio.CancelledError()

            try:
                object.__setattr__(telegram_bot.SETTINGS, "telegram_bot_token", "bot-token")
                object.__setattr__(telegram_bot.SETTINGS, "telegram_allowed_chat_ids", ["123"])
                telegram_bot.telegram_api = fake_telegram_api
                telegram_bot.handle_message = fake_handle_message
                telegram_bot.save_offset = fake_save_offset
                telegram_bot.init_db_pool = fake_init_db_pool
                telegram_bot.close_db_pool = fake_close_db_pool
                telegram_bot.asyncio.sleep = fake_sleep

                with self.assertRaises(asyncio.CancelledError):
                    await telegram_bot.run_loop()
            finally:
                object.__setattr__(telegram_bot.SETTINGS, "telegram_bot_token", original_bot_token)
                object.__setattr__(telegram_bot.SETTINGS, "telegram_allowed_chat_ids", original_allowed)
                telegram_bot.telegram_api = original_telegram_api
                telegram_bot.handle_message = original_handle_message
                telegram_bot.save_offset = original_save_offset
                telegram_bot.init_db_pool = original_init_db_pool
                telegram_bot.close_db_pool = original_close_db_pool
                telegram_bot.asyncio.sleep = original_sleep

            self.assertEqual(handled_messages, [7])
            self.assertEqual(saved_offsets, [42])

        asyncio.run(run())


if __name__ == "__main__":
    unittest.main()
