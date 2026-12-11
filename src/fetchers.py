"""Fetch jobs from the public job-board APIs of Greenhouse, Lever, Ashby, Workable, Recruitee and SmartRecruiters."""
from __future__ import annotations

import asyncio
import re

import httpx

from .normalize import from_ashby, from_greenhouse, from_lever, from_recruitee, from_smartrecruiters, from_workable, sr_detail

UA = {"User-Agent": "ats-public-jobs-actor/1.0 (+https://apify.com)"}


async def _get(client: httpx.AsyncClient, url: str, params: dict | None = None):
    """GET JSON with polite retries on 429/5xx. Returns (status, json_or_None)."""
    for attempt in range(4):
        try:
            resp = await client.get(url, params=params, headers=UA, timeout=30)
        except httpx.HTTPError:
            await asyncio.sleep(2 ** attempt)
            continue
        if resp.status_code in (429, 500, 502, 503, 504):
            wait = 2 ** attempt
            ra = resp.headers.get("retry-after")
            if resp.status_code == 429 and ra and ra.isdigit():
                wait = min(int(ra), 30)  # respect the server's rate limit
            await asyncio.sleep(wait)
            continue
        if resp.status_code != 200:
            return resp.status_code, None
        try:
            return 200, resp.json()
        except ValueError:
            return 200, None
    return 0, None


async def fetch_greenhouse(client, board: str, with_desc: bool):
    status, data = await _get(client, f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs",
                              {"content": "true"} if with_desc else None)
    if status != 200 or not isinstance(data, dict):
        return None
    return [from_greenhouse(j, board) for j in data.get("jobs") or []]


async def fetch_lever(client, company: str, with_desc: bool):
    for host in ("https://api.lever.co", "https://api.eu.lever.co"):
        status, data = await _get(client, f"{host}/v0/postings/{company}", {"mode": "json"})
        if status == 200 and isinstance(data, list):
            return [from_lever(j, company) for j in data]
    return None


async def fetch_ashby(client, org: str, with_desc: bool):
    status, data = await _get(client, f"https://api.ashbyhq.com/posting-api/job-board/{org}",
                              {"includeCompensation": "true"})
    if status != 200 or not isinstance(data, dict) or "jobs" not in data:
        return None
    return [from_ashby(j, org) for j in data.get("jobs") or [] if j.get("isListed", True)]


async def fetch_workable(client, account: str, with_desc: bool):
    status, data = await _get(client, f"https://apply.workable.com/api/v1/widget/accounts/{account}",
                              {"details": "true"} if with_desc else None)
    if status != 200 or not isinstance(data, dict) or "jobs" not in data:
        return None
    return [from_workable(j, account, data.get("name")) for j in data.get("jobs") or []]


async def fetch_recruitee(client, slug: str, with_desc: bool):
    if not _SLUG.fullmatch(slug):
        return None
    status, data = await _get(client, f"https://{slug}.recruitee.com/api/offers/")
    if status != 200 or not isinstance(data, dict) or "offers" not in data:
        return None
    return [from_recruitee(j, slug) for j in data.get("offers") or [] if j.get("status", "published") == "published"]


SR_PAGE, SR_MAX_PAGES = 100, 100  # up to 10,000 postings per company


async def fetch_smartrecruiters(client, company: str, with_desc: bool):
    out, offset = [], 0
    for _ in range(SR_MAX_PAGES):
        status, data = await _get(client, f"https://api.smartrecruiters.com/v1/companies/{company}/postings",
                                  {"limit": SR_PAGE, "offset": offset})
        if status != 200 or not isinstance(data, dict) or "content" not in data:
            return out or None
        page = data.get("content") or []
        out += [from_smartrecruiters(j, company) for j in page if j.get("visibility", "PUBLIC") == "PUBLIC"]
        offset += SR_PAGE
        if not page or offset >= int(data.get("totalFound") or 0):
            break
    return out


async def enrich(client, recs: list[dict], concurrency: int = 8) -> None:
    """Fill in descriptions/URLs that need a per-job detail call (SmartRecruiters). Removes the private _detail key."""
    sem = asyncio.Semaphore(concurrency)

    async def one(rec):
        url = rec.pop("_detail", None)
        if not url:
            return
        async with sem:
            status, data = await _get(client, url)
        if status == 200 and isinstance(data, dict):
            sr_detail(rec, data)

    await asyncio.gather(*(one(r) for r in recs))


_SLUG = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,62}")

FETCHERS = {"greenhouse": fetch_greenhouse, "lever": fetch_lever, "ashby": fetch_ashby,
            "workable": fetch_workable, "recruitee": fetch_recruitee, "smartrecruiters": fetch_smartrecruiters}
AUTO_ORDER = ["greenhouse", "lever", "ashby", "workable", "recruitee", "smartrecruiters"]
_HOSTED = [(re.compile(r"(?:^|//|\.)([A-Za-z0-9-]+)\.recruitee\.com"), "recruitee"),
           (re.compile(r"(?:^|//)(?!apply\.|www\.|jobs\.)([A-Za-z0-9-]+)\.workable\.com"), "workable")]


def parse_company(entry: str) -> tuple[str | None, str]:
    """'greenhouse:discord' -> ('greenhouse','discord'); 'discord' -> (None,'discord'); also accepts board URLs."""
    s = entry.strip().strip("/")
    for prefix, platform in (("job-boards.greenhouse.io/", "greenhouse"), ("boards.greenhouse.io/", "greenhouse"),
                             ("jobs.lever.co/", "lever"), ("jobs.eu.lever.co/", "lever"), ("jobs.ashbyhq.com/", "ashby"),
                             ("apply.workable.com/api/v1/widget/accounts/", "workable"), ("apply.workable.com/", "workable"),
                             ("jobs.smartrecruiters.com/", "smartrecruiters"), ("careers.smartrecruiters.com/", "smartrecruiters"),
                             ("api.smartrecruiters.com/v1/companies/", "smartrecruiters")):
        if prefix in s:
            slug = s.split(prefix, 1)[1].split("/")[0].split("?")[0]
            if slug and slug != "j":
                return platform, slug
    for rx, platform in _HOSTED:
        m = rx.search(s)
        if m:
            return platform, m.group(1)
    if ":" in s and not s.startswith("http"):
        p, slug = s.split(":", 1)
        if p.lower() in FETCHERS:
            return p.lower(), slug.strip()
    return None, s


async def fetch_company(client, entry: str, with_desc: bool):
    """Returns (platform_used, jobs or None)."""
    platform, slug = parse_company(entry)
    if platform:
        jobs = await FETCHERS[platform](client, slug, with_desc)
        return (platform, jobs) if jobs is not None else (None, None)
    # Auto-detect: some boards answer 200 with an empty list for any name, so prefer a board that has jobs.
    empty = None
    for p in AUTO_ORDER:
        jobs = await FETCHERS[p](client, slug, with_desc)
        if jobs:
            return p, jobs
        if jobs is not None and empty is None:
            empty = p
    return (empty, []) if empty else (None, None)
