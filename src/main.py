"""Apify Actor entry point: live open jobs for named companies from Greenhouse, Lever and Ashby."""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

import httpx
from apify import Actor

from .fetchers import fetch_company
from .normalize import matches

EVENT = "job"


async def main() -> None:
    async with Actor:
        inp = await Actor.get_input() or {}
        companies = [c for c in (inp.get("companies") or []) if isinstance(c, str) and c.strip()]
        if not companies:
            await Actor.fail(status_message="Add at least one company, e.g. 'greenhouse:discord' or 'lever:palantir'.")
            return
        keywords = [k for k in inp.get("titleKeywords") or [] if k]
        locations = [l for l in inp.get("locations") or [] if l]
        remote_only = bool(inp.get("remoteOnly"))
        days = inp.get("postedWithinDays")
        posted_after = datetime.now(timezone.utc) - timedelta(days=int(days)) if days else None
        with_desc = bool(inp.get("includeDescription", True))
        max_jobs = int(inp.get("maxJobs") or 0)

        pushed, summary = 0, []
        limits = httpx.Limits(max_connections=8)
        async with httpx.AsyncClient(limits=limits, follow_redirects=True) as client:
            sem = asyncio.Semaphore(6)

            async def one(entry):
                async with sem:
                    return entry, *(await fetch_company(client, entry, with_desc))

            results = await asyncio.gather(*(one(c) for c in companies))

        stop = False
        for entry, platform, jobs in results:
            if jobs is None:
                summary.append({"company": entry, "found": False, "platform": None, "openJobs": 0, "matched": 0})
                Actor.log.warning(f"No public job board found for '{entry}'. Use e.g. 'greenhouse:<board>'.")
                continue
            matched = 0
            for rec in jobs:
                if stop:
                    break
                if not matches(rec, keywords, locations, remote_only, posted_after):
                    continue
                if not with_desc:
                    rec["description"] = None
                res = await Actor.push_data(rec, charged_event_name=EVENT)
                pushed += 1
                matched += 1
                if (max_jobs and pushed >= max_jobs) or (res is not None and res.event_charge_limit_reached):
                    stop = True
            summary.append({"company": entry, "found": True, "platform": platform, "openJobs": len(jobs), "matched": matched})
            if stop:
                break

        await Actor.set_value("SUMMARY", {"jobsReturned": pushed, "companies": summary})
        found = sum(1 for s in summary if s["found"])
        await Actor.set_status_message(f"{pushed} jobs from {found}/{len(companies)} companies.")
