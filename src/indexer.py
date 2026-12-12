"""Index builder (runs only in the private builder Actor, ATS_MODE=builder).

1. Discover public job-board names from the Common Crawl URL index (no scraping of the boards' HTML).
2. Fetch every known board through the same official public job-board APIs the main Actor uses.
3. Write a compact, gzipped index of open jobs (no descriptions) to a named key-value store that
   the public Actor reads in search mode.
"""
from __future__ import annotations

import asyncio
import contextlib
import gzip
import io
import json
import re
import time
from datetime import datetime, timezone
from urllib.parse import unquote

import httpx

from .fetchers import FETCHERS

STORE_NAME = "ats-jobs-index"
CC_INDEX = "https://index.commoncrawl.org"

# (platform, CC url pattern, regex that pulls the board name out of a crawled URL)
PATTERNS = [
    ("greenhouse", "job-boards.greenhouse.io/*", re.compile(r"//job-boards\.greenhouse\.io/([^/?#]+)", re.I)),
    ("greenhouse", "boards.greenhouse.io/*", re.compile(r"//boards\.greenhouse\.io/([^/?#]+)", re.I)),
    ("lever", "jobs.eu.lever.co/*", re.compile(r"//jobs\.eu\.lever\.co/([^/?#]+)", re.I)),
    ("ashby", "jobs.ashbyhq.com/*", re.compile(r"//jobs\.ashbyhq\.com/([^/?#]+)", re.I)),
    ("workable", "apply.workable.com/*", re.compile(r"//apply\.workable\.com/([^/?#]+)", re.I)),
    ("smartrecruiters", "jobs.smartrecruiters.com/*", re.compile(r"//jobs\.smartrecruiters\.com/([^/?#]+)", re.I)),
    ("smartrecruiters", "careers.smartrecruiters.com/*", re.compile(r"//careers\.smartrecruiters\.com/([^/?#]+)", re.I)),
    ("recruitee", "*.recruitee.com", re.compile(r"//([a-z0-9-]+)\.recruitee\.com", re.I)),
    *[("lever", f"jobs.lever.co/{c}*", re.compile(r"//jobs\.lever\.co/([^/?#]+)", re.I))
      for c in "abcdefghijklmnopqrstuvwxyz0123456789"],  # split: the whole domain times out on the CC index
]
STOP = {"embed", "jobs", "j", "api", "www", "app", "careers", "static", "assets", "login", "signup", "oauth",
        "favicon.ico", "robots.txt", "sitemap.xml", "widget", "v1", "", "boards", "search", "help", "support",
        "privacy", "terms", "cdn", "mail", "blog", "status", "docs", "demo", "test", "sandbox", "en", "de", "fr"}
SLUG_OK = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,80}$")

# Fields kept in the index (descriptions are fetched live, only for jobs a search returns).
KEEP = ["source", "company", "board", "jobId", "title", "department", "team", "location", "allLocations",
        "country", "remote", "workplaceType", "employmentType", "postedAt", "updatedAt", "url", "applyUrl",
        "salaryMin", "salaryMax", "salaryCurrency", "salaryInterval", "salaryText"]


def board_key(platform: str, slug: str) -> str:
    return f"{platform}:{slug.lower()}"


async def _cc_get(client: httpx.AsyncClient, url: str, params: dict, log) -> str | None:
    for attempt in range(3):
        try:
            r = await client.get(url, params=params, timeout=45)
            if r.status_code == 200:
                return r.text
            if r.status_code == 404:
                return ""
        except httpx.HTTPError as e:  # Common Crawl's index is often slow; back off and retry
            log(f"CC retry {attempt + 1}: {type(e).__name__}")
        await asyncio.sleep(5 * (attempt + 1))
    return None


async def discover(client: httpx.AsyncClient, collections: list[str], log, max_pages: int = 200,
                   deadline: float | None = None, on_progress=None, done: set | None = None) -> dict[str, str]:
    """Returns {board_key: original_slug} found in the Common Crawl URL index.
    `done` holds "collection|pattern" keys already fully scanned in earlier runs; they are skipped and new
    completions are added to it, so discovery resumes across runs."""
    found: dict[str, str] = {}
    done = done if done is not None else set()
    for coll in collections:
        api = f"{CC_INDEX}/{coll}-index"
        for platform, pattern, rx in PATTERNS:
            if f"{coll}|{pattern}" in done:
                continue
            if deadline and time.monotonic() > deadline:
                log("Discovery time budget used up; continuing with boards found so far.")
                return found
            meta = await _cc_get(client, api, {"url": pattern, "showNumPages": "true"}, log)
            try:
                pages = min(int(json.loads(meta)["pages"]), max_pages) if meta else 0
                complete = meta is not None
            except (ValueError, KeyError, TypeError):
                pages, complete = 0, False  # e.g. a 504 page from the index: retry this pattern next run
            before = len(found)
            for page in range(pages):
                if deadline and time.monotonic() > deadline:
                    complete = False
                    break
                text = await _cc_get(client, api, {"url": pattern, "output": "json", "fl": "url", "page": page}, log)
                if text is None:
                    complete = False
                    break  # index unhealthy for this pattern; move on rather than burn the budget
                if not text:
                    continue
                for line in text.splitlines():
                    try:
                        u = json.loads(line)["url"]
                    except (ValueError, KeyError):
                        continue
                    m = rx.search(u)
                    if not m:
                        continue
                    slug = unquote(m.group(1)).strip()
                    if slug.lower() in STOP or not SLUG_OK.match(slug):
                        continue
                    found.setdefault(board_key(platform, slug), slug)
                await asyncio.sleep(1)  # be polite to the public index
            log(f"{coll} {pattern}: {pages} pages, +{len(found) - before} boards")
            if complete:
                done.add(f"{coll}|{pattern}")
            if on_progress:
                await on_progress(found)
    return found


async def crawl(client: httpx.AsyncClient, boards: dict[str, dict], concurrency: int, log, deadline: float):
    """Fetch every board. Updates board status in place; returns list of compact job records."""
    sem = asyncio.Semaphore(concurrency)
    # Gentler per-platform limits: Workable's public widget API rate-limits bursts.
    plat_sem = {"workable": asyncio.Semaphore(2), "recruitee": asyncio.Semaphore(4)}
    jobs: list[str] = []  # one compact JSON line per job (dicts for 200k+ jobs would exhaust memory)
    crawled: set[str] = set()
    seen: set[tuple] = set()  # (source, board, jobId): boards that page through results can repeat a job
    done = 0

    async def one(key: str, info: dict):
        nonlocal done
        if time.monotonic() > deadline:
            return
        platform, slug = info["platform"], info["slug"]
        psem = plat_sem.get(platform) or contextlib.nullcontext()
        async with psem:  # take the per-platform slot first so waiting boards don't hold global slots
            async with sem:
                if time.monotonic() > deadline:  # budget ran out while queued
                    return
                try:
                    recs = await FETCHERS[platform](client, slug, False)
                except Exception:  # noqa: BLE001 - one bad board must not stop the crawl
                    recs = None
        done += 1
        if done % 500 == 0:
            log(f"crawled {done}/{len(boards)} boards, {len(jobs)} jobs so far")
        info["checkedAt"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        if recs is None:
            info["misses"] = info.get("misses", 0) + 1
            return
        info["misses"] = 0
        info["openJobs"] = len(recs)
        crawled.add(board_key(platform, slug))
        for r in recs:
            r.pop("description", None)
            r.pop("_detail", None)
            r["board"] = slug
            uid = (platform, slug.lower(), r.get("jobId"))
            if uid in seen:
                continue
            seen.add(uid)
            jobs.append(json.dumps({k: r[k] for k in KEEP if r.get(k) not in (None, "", [])},
                                   separators=(",", ":"), ensure_ascii=False))  # compact: omit empty fields
        recs.clear()

    import gc
    items = [(k, v) for k, v in boards.items() if v.get("misses", 0) < 7]  # a week of misses before dropping
    items.sort(key=lambda kv: kv[1].get("checkedAt") or "")  # stalest first, so a time budget rotates fairly
    for i in range(0, len(items), 500):  # batches keep peak memory flat on 1 GB
        await asyncio.gather(*(one(k, v) for k, v in items[i:i + 500]))
        gc.collect()
    return jobs, crawled, seen


def pack(obj) -> bytes:
    return gzip.compress(json.dumps(obj, separators=(",", ":"), ensure_ascii=False).encode("utf-8"), 6)


def pack_lines(lines: list[str]) -> bytes:
    return gzip.compress("\n".join(lines).encode("utf-8"), 6)


def iter_jobs(data):
    """Yield job dicts from an INDEX record: gzipped JSON lines (current) or a JSON array (older format).
    Streams line by line, so a 400k-job index never sits in memory as one string."""
    if data is None:
        return
    if isinstance(data, list):
        yield from data
        return
    if isinstance(data, str):
        data = data.encode("utf-8")
    stream = io.BytesIO(data)
    if data[:2] == b"\x1f\x8b":
        stream = gzip.GzipFile(fileobj=stream)
    first = stream.read(1)
    while first in (b" ", b"\n", b"\r", b"\t"):
        first = stream.read(1)
    if first == b"[":
        yield from json.loads(first + stream.read())
        return
    pending = first
    for line in stream:
        line = pending + line
        pending = b""
        if line.strip():
            yield json.loads(line)
    if pending.strip():
        yield json.loads(pending)


def unpack(data) -> object:
    if data is None:
        return None
    if isinstance(data, (bytes, bytearray)):
        try:
            data = gzip.decompress(data)
        except OSError:
            pass
        return json.loads(data)
    return data


async def run_builder(Actor, inp: dict) -> None:
    log = Actor.log.info
    started = time.monotonic()
    # Hard caps keep the daily refresh inside Apify's free monthly credit whatever the input says.
    max_minutes = min(float(inp.get("builderMaxMinutes") or 8), float(inp.get("builderHardCapMinutes") or 10))
    deadline = started + max_minutes * 60
    store = await Actor.open_key_value_store(name=STORE_NAME)
    boards: dict[str, dict] = unpack(await store.get_value("BOARDS")) or {}
    log(f"Loaded {len(boards)} known boards")

    async with httpx.AsyncClient(follow_redirects=True, limits=httpx.Limits(max_connections=40)) as client:
        if inp.get("builderDiscover", True):
            colls = inp.get("builderCollections") or []
            if not colls:
                r = await client.get(f"{CC_INDEX}/collinfo.json", timeout=60)
                colls = [c["id"] for c in r.json()[: int(inp.get("builderCollectionCount") or 1)]]
            done = set(await store.get_value("DISCOVERY_DONE") or [])
            done |= {f"{c}|{p}" for c in colls for p in inp.get("builderSkipPatterns") or []}

            async def merge(found: dict[str, str]) -> int:
                await store.set_value("DISCOVERY_DONE", sorted(done))
                new = 0
                for key, slug in found.items():
                    if key not in boards:
                        boards[key] = {"platform": key.split(":", 1)[0], "slug": slug, "misses": 0}
                        new += 1
                await store.set_value("BOARDS", pack(boards), content_type="application/gzip")
                return new

            disc_deadline = time.monotonic() + min(float(inp.get("builderDiscoverMinutes") or 2), 4) * 60
            found = await discover(client, colls, log, int(inp.get("builderMaxPages") or 30),
                                   disc_deadline, merge, done)
            await store.set_value("DISCOVERY_DONE", sorted(done))
            new = await merge(found)
            log(f"Discovery: {len(found)} boards seen, {new} new, {len(boards)} total")

        limit = int(inp.get("builderMaxBoards") or 0)
        todo = dict(list(boards.items())[:limit]) if limit else boards
        deadline = time.monotonic() + max_minutes * 60  # crawl budget starts after discovery
        jobs, crawled, seen = await crawl(client, todo, min(int(inp.get("builderConcurrency") or 12), 16), log, deadline)

    # Carry over jobs from boards this run didn't reach (time budget), so the index stays complete.
    kept = 0
    prev_uids: set | None = set()
    old_index = await store.get_value("INDEX")
    if not old_index:
        prev_uids = None
    for old in iter_jobs(old_index):
        if prev_uids is not None:
            prev_uids.add((old.get("source"), str(old.get("board", "")).lower(), old.get("jobId")))
        key = board_key(old.get("source", ""), str(old.get("board", "")))
        info = boards.get(key)
        uid = (old.get("source"), str(old.get("board", "")).lower(), old.get("jobId"))
        if key not in crawled and info and info.get("misses", 0) < 7 and uid not in seen:
            seen.add(uid)
            jobs.append(json.dumps(old, separators=(",", ":"), ensure_ascii=False))
            kept += 1
    log(f"Refreshed {len(crawled)} boards this run; carried over {kept} jobs from boards not reached")

    live = {k: v for k, v in boards.items() if v.get("openJobs") and v.get("misses", 0) < 7}
    per_platform: dict[str, int] = {}
    for line in jobs:
        src = line[11:line.index('"', 11)] if line.startswith('{"source":"') else "?"
        per_platform[src] = per_platform.get(src, 0) + 1
    meta = {
        "updatedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "boardsKnown": len(boards), "boardsWithJobs": len(live), "jobs": len(jobs),
        "jobsPerPlatform": per_platform, "crawlSeconds": round(time.monotonic() - started),
        "boardsRefreshedThisRun": len(crawled), "jobsCarriedOver": kept,
        "partial": time.monotonic() > deadline,
    }
    await store.set_value("BOARDS", pack(boards), content_type="application/gzip")
    await store.set_value("INDEX", pack_lines(jobs), content_type="application/gzip")
    await store.set_value("INDEX_META", meta)
    # Daily hiring snapshot (time series). Failure here must never break the index update.
    try:
        from .snapshot import build_snapshot, pack_snapshot
        snap = build_snapshot((json.loads(line) for line in jobs), prev_uids, set(crawled))
        await store.set_value(f"SNAP-{snap['date']}", pack_snapshot(snap), content_type="application/gzip")
        dates = sorted(set((await store.get_value("SNAP_DATES")) or []) | {snap["date"]})
        await store.set_value("SNAP_DATES", dates)
        log(f"Snapshot {snap['date']}: {json.dumps(snap['totals'])}")
    except Exception as e:  # noqa: BLE001
        log(f"Snapshot skipped: {e!r}")
    # Rolling job history (first/last seen, re-post detection). Also must never break the index update.
    try:
        from .history import update_history, pack_history, unpack_history
        hist = unpack_history(await store.get_value("JOB_HISTORY"))
        today = datetime.now(timezone.utc).date().isoformat()
        update_history(hist, (json.loads(line) for line in jobs), set(crawled), today)
        await store.set_value("JOB_HISTORY", pack_history(hist), content_type="application/gzip")
        log(f"History: {len(hist)} postings tracked")
        del hist
    except Exception as e:  # noqa: BLE001
        log(f"History skipped: {e!r}")
    await Actor.set_value("OUTPUT", meta)
    await Actor.set_status_message(f"Index: {len(jobs)} jobs from {len(live)} boards ({meta['crawlSeconds']} s)")
    log(json.dumps(meta))
