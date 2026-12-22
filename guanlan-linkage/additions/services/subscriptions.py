"""Only overlap identical, still-in-progress reads of the shared notification log."""
import asyncio
from starlette.concurrency import run_in_threadpool


async def poll(pending, generation, cursor, read):
    key = generation, cursor
    if key in pending:
        return await asyncio.shield(pending[key])
    task = asyncio.create_task(run_in_threadpool(read, cursor))
    pending[key] = task

    def retire(finished):
        pending.pop(key, None)
        if not finished.cancelled():
            finished.exception()

    task.add_done_callback(retire)
    return await asyncio.shield(task)
