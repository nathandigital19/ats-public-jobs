"""Search mode: keyword/location search across every company in the shared job-board index."""
from __future__ import annotations

import asyncio
import os

import httpx

from .fetchers import FETCHERS, enrich
from .indexer import iter_jobs
from .normalize import matches

# Public, read-only key-value store written daily by the private index-builder Actor.
INDEX_STORE_ID = os.environ.get("ATS_INDEX_STORE_ID", "AjnkztrtI3VDf5d0D")  # nathandigital19/ats-jobs-index
INDEX_URL = "https://api.apify.com/v2/key-value-stores/{store}/records/{key}"
SEARCH_DEFAULT_CAP = 1000
DESC_MAX_BOARDS = 150


async def load_index(client: httpx.AsyncClient, store_id: str):
    meta_r = await client.get(INDEX_URL.format(store=store_id, key="INDEX_META"), timeout=60)
    meta = meta_r.json() if meta_r.status_code == 200 else {}
    r = await client.get(INDEX_URL.format(store=store_id, key="INDEX"), timeout=300)
    r.raise_for_status()
    return meta, iter_jobs(r.content)  # lazy: jobs are decoded and filtered one at a time


def select(index, keywords, locations, remote_only, posted_after, platforms, cap: int,
           posted_before=None) -> list[dict]:
    """posted_before set (minDaysOpen): keep only roles first published before that time and still listed,
    sorted so roles that most recently crossed the threshold come first (the freshest 'stuck' leads)."""
    plats = {p.lower() for p in platforms or []}
    hits = [j for j in index
            if (not plats or j.get("source") in plats)
            and matches(j, keywords, locations, remote_only, posted_after)
            and (posted_before is None or (j.get("postedAt") and _dt(j["postedAt"]) <= posted_before))]
    hits.sort(key=lambda j: j.get("postedAt") or "", reverse=True)  # newest first
    return hits[:cap] if cap else hits


def _dt(s):
    from datetime import datetime
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def days_open(rec, now) -> int | None:
    try:
        return max(0, (now - _dt(rec["postedAt"])).days) if rec.get("postedAt") else None
    except Exception:  # noqa: BLE001
        return None


async def add_descriptions(client: httpx.AsyncClient, jobs: list[dict], log) -> None:
    """Fetch full descriptions live from each matched company's board (fresh, and nothing stored)."""
    boards: dict[tuple, list[dict]] = {}
    for j in jobs:
        boards.setdefault((j["source"], j["board"]), []).append(j)
    keys = list(boards)[:DESC_MAX_BOARDS]
    if len(boards) > DESC_MAX_BOARDS:
        log(f"Descriptions added for the first {DESC_MAX_BOARDS} companies only; narrow the search for more.")
    sem = asyncio.Semaphore(8)
    sr_jobs: list[dict] = []

    async def one(key):
        platform, slug = key
        if platform == "smartrecruiters":  # list API has no descriptions; use per-job detail calls
            for j in boards[key]:
                j["_detail"] = f"https://api.smartrecruiters.com/v1/companies/{slug}/postings/{j['jobId']}"
                sr_jobs.append(j)
            return
        async with sem:
            try:
                fresh = await FETCHERS[platform](client, slug, True)
            except Exception:  # noqa: BLE001
                fresh = None
        by_id = {f.get("jobId"): f for f in fresh or []}
        for j in boards[key]:
            f = by_id.get(j.get("jobId"))
            if f:
                j["description"] = f.get("description")
            else:
                j["closed"] = True  # no longer on the board since the last index refresh

    await asyncio.gather(*(one(k) for k in keys))
    if sr_jobs:
        await enrich(client, sr_jobs)
