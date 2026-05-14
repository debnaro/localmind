import asyncio
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import obsidian_watcher


class WatcherTests(unittest.TestCase):
    def test_run_loop_invokes_retry_after_sync(self):
        async def run():
            original_init_db_pool = obsidian_watcher.init_db_pool
            original_close_db_pool = obsidian_watcher.close_db_pool
            original_sync = obsidian_watcher.sync_obsidian_notes
            original_retry = obsidian_watcher.retry_missing_embeddings
            original_sleep = obsidian_watcher.asyncio.sleep
            original_vault_path = obsidian_watcher.SETTINGS.obsidian_vault_path

            calls = []

            async def fake_init_db_pool():
                return None

            async def fake_close_db_pool():
                return None

            async def fake_sync():
                calls.append("sync")
                return {"processed": 5}

            async def fake_retry(limit=25, source=None):
                calls.append(("retry", limit, source))
                return {"selected": 2, "succeeded": 2, "failed": 0}

            async def fake_sleep(_seconds):
                raise asyncio.CancelledError()

            try:
                object.__setattr__(obsidian_watcher.SETTINGS, "obsidian_vault_path", "/tmp/vault")
                obsidian_watcher.init_db_pool = fake_init_db_pool
                obsidian_watcher.close_db_pool = fake_close_db_pool
                obsidian_watcher.sync_obsidian_notes = fake_sync
                obsidian_watcher.retry_missing_embeddings = fake_retry
                obsidian_watcher.asyncio.sleep = fake_sleep

                with self.assertRaises(asyncio.CancelledError):
                    await obsidian_watcher.run_loop()
            finally:
                object.__setattr__(obsidian_watcher.SETTINGS, "obsidian_vault_path", original_vault_path)
                obsidian_watcher.init_db_pool = original_init_db_pool
                obsidian_watcher.close_db_pool = original_close_db_pool
                obsidian_watcher.sync_obsidian_notes = original_sync
                obsidian_watcher.retry_missing_embeddings = original_retry
                obsidian_watcher.asyncio.sleep = original_sleep

            self.assertEqual(calls[0], "sync")
            self.assertEqual(calls[1], ("retry", 25, "obsidian"))

        asyncio.run(run())


if __name__ == "__main__":
    unittest.main()
