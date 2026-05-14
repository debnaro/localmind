import asyncio
import traceback

from core import SETTINGS, close_db_pool, init_db_pool, retry_missing_embeddings, set_actor, reset_actor, sync_obsidian_notes


async def run_loop() -> None:
    await init_db_pool()
    try:
        while True:
            if not SETTINGS.obsidian_vault_path:
                print("obsidian-watcher: OBSIDIAN_VAULT_PATH not configured, sleeping")
                await asyncio.sleep(SETTINGS.obsidian_sync_interval_seconds)
                continue
            tokens = set_actor("obsidian-watcher", "obsidian")
            try:
                result = await sync_obsidian_notes()
                retry_result = await retry_missing_embeddings(limit=25, source="obsidian")
                print(
                    "obsidian-watcher: "
                    f"synced {result['processed']} files; "
                    f"embedding retry selected={retry_result['selected']} "
                    f"succeeded={retry_result['succeeded']} failed={retry_result['failed']}"
                )
            except Exception as exc:
                print(f"obsidian-watcher: sync failed: {exc}")
                traceback.print_exc()
            finally:
                reset_actor(tokens)
            await asyncio.sleep(SETTINGS.obsidian_sync_interval_seconds)
    finally:
        await close_db_pool()


if __name__ == "__main__":
    asyncio.run(run_loop())
