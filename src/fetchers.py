"""Fetch jobs from the public job-board APIs published by Greenhouse, Lever and Ashby."""
from __future__ import annotations

import asyncio
import httpx

from .normalize import from_ashby, from_greenhouse, from_lever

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
            await asyncio.sleep(2 ** attempt)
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


FETCHERS = {"greenhouse": fetch_greenhouse, "lever": fetch_lever, "ashby": fetch_ashby}


def parse_company(entry: str) -> tuple[str | None, str]:
    """'greenhouse:discord' -> ('greenhouse','discord'); 'discord' -> (None,'discord'); also accepts board URLs."""
    s = entry.strip().strip("/")
    for prefix, platform in (("job-boards.greenhouse.io/", "greenhouse"), ("boards.greenhouse.io/", "greenhouse"),
                             ("jobs.lever.co/", "lever"), ("jobs.eu.lever.co/", "lever"), ("jobs.ashbyhq.com/", "ashby")):
        if prefix in s:
            return platform, s.split(prefix, 1)[1].split("/")[0].split("?")[0]
    if ":" in s and not s.startswith("http"):
        p, slug = s.split(":", 1)
        if p.lower() in FETCHERS:
            return p.lower(), slug.strip()
    return None, s


async def fetch_company(client, entry: str, with_desc: bool):
    """Returns (platform_used, jobs or None)."""
    platform, slug = parse_company(entry)
    order = [platform] if platform else ["greenhouse", "lever", "ashby"]
    for p in order:
        jobs = await FETCHERS[p](client, slug, with_desc)
        if jobs is not None:
            return p, jobs
    return None, None
