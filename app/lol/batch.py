"""Batch independent LCU lookups without retaining player data across requests."""
import asyncio


async def gatherOrCancel(*coros):
    """Unlike gather alone, stop queued work when a sibling fails."""
    tasks = [asyncio.ensure_future(coro) for coro in coros]
    try:
        return await asyncio.gather(*tasks)
    except BaseException:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        raise


async def fetchIndexed(*groups):
    """One result dict per (fetch, keys) pair. Share eight slots across the batch."""
    limit = asyncio.Semaphore(8)

    async def load(fetch, key, results):
        async with limit:
            results[key] = await fetch(key)

    results = [dict.fromkeys(keys) for _, keys in groups]
    await gatherOrCancel(*(load(fetch, key, dest)
                           for (fetch, _), dest in zip(groups, results) for key in dest))
    return results
