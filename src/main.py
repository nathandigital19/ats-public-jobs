"""Apify Actor entry point: live open jobs for named companies from six ATS public job-board APIs."""
from __future__ import annotations

import asyncio
import os
from datetime import datetime, timedelta, timezone

import httpx
from apify import Actor

from .fetchers import enrich, fetch_company
from .normalize import matches
from . import search as S

EVENT = "job"
# Temporarily paused (owner decision, 14 Dec 2026) while commercial-use permissions for job-board data are confirmed.
# Set ATS_PAUSED=0 in the Actor's environment (or change the default here) to resume.
PAUSED = os.environ.get("ATS_PAUSED", "1") == "1"
PAUSE_MESSAGE = ("This Actor is temporarily paused and returns no data. No job results are charged. "
                 "Contact the developer via the Issues tab for updates.")


async def main() -> None:
    async with Actor:
        inp = await Actor.get_input() or {}
        if os.environ.get("ATS_MODE") == "builder":  # private index-builder Actor only
            from .indexer import run_builder
            await run_builder(Actor, inp)
            return
        if PAUSED:
            await Actor.fail(status_message=PAUSE_MESSAGE)
            return
        companies = [c for c in (inp.get("companies") or []) if isinstance(c, str) and c.strip()]
        keywords = [k for k in inp.get("titleKeywords") or [] if k]
        locations = [l for l in inp.get("locations") or [] if l]
        remote_only = bool(inp.get("remoteOnly"))
        days = inp.get("postedWithinDays")
        posted_after = datetime.now(timezone.utc) - timedelta(days=int(days)) if days else None
        min_open = int(inp.get("minDaysOpen") or 0)
        posted_before = datetime.now(timezone.utc) - timedelta(days=min_open) if min_open else None
        with_desc = bool(inp.get("includeDescription", True))
        max_jobs = int(inp.get("maxJobs") or 0)
        if not companies:
            if not (keywords or locations or remote_only or days or min_open):
                await Actor.fail(status_message="Name companies (e.g. 'greenhouse:discord'), or search all companies "
                                                "with title keywords and/or locations.")
                return
            await search_all(inp, keywords, locations, remote_only, posted_after, with_desc, max_jobs, posted_before)
            return

        summary, selected = [], []
        limits = httpx.Limits(max_connections=10)
        async with httpx.AsyncClient(limits=limits, follow_redirects=True) as client:
            sem = asyncio.Semaphore(6)

            async def one(entry):
                async with sem:
                    return entry, *(await fetch_company(client, entry, with_desc))

            results = await asyncio.gather(*(one(c) for c in companies))

            # Filter first (cheap), so per-job detail calls are only made for jobs we will return.
            for entry, platform, jobs in results:
                if jobs is None:
                    summary.append({"company": entry, "found": False, "platform": None, "openJobs": 0, "matched": 0})
                    Actor.log.warning(f"No public job board found for '{entry}'. Use e.g. 'greenhouse:<board>'.")
                    continue
                kept = [r for r in jobs if matches(r, keywords, locations, remote_only, posted_after)]
                if max_jobs:
                    kept = kept[: max(0, max_jobs - len(selected))]
                selected += kept
                summary.append({"company": entry, "found": True, "platform": platform, "openJobs": len(jobs), "matched": len(kept)})

            # Respect the user's "max cost per run": don't fetch details for jobs that could never be charged.
            try:
                budget = Actor.get_charging_manager().calculate_max_event_charge_count_within_limit(EVENT)
            except Exception:  # noqa: BLE001 - charging info unavailable (e.g. local run)
                budget = None
            if budget is not None and budget < len(selected):
                selected = selected[: max(0, budget)]

            if with_desc:
                await enrich(client, selected)

        pushed = 0
        for rec in selected:
            rec.pop("_detail", None)
            if not with_desc:
                rec["description"] = None
            res = await Actor.push_data(rec, charged_event_name=EVENT)
            pushed += 1
            if res is not None and res.event_charge_limit_reached:
                Actor.log.info("Maximum cost per run reached; stopping.")
                break

        await Actor.set_value("SUMMARY", {"jobsReturned": pushed, "companies": summary})
        found = sum(1 for s in summary if s["found"])
        await Actor.set_status_message(f"{pushed} jobs from {found}/{len(companies)} companies.")


async def search_all(inp, keywords, locations, remote_only, posted_after, with_desc, max_jobs,
                     posted_before=None) -> None:
    """Search mode: no companies given, so search the shared index of every known board."""
    store_id = S.INDEX_STORE_ID
    if not store_id:
        await Actor.fail(status_message="Search across all companies isn't available yet. Name companies instead.")
        return
    cap = max_jobs or S.SEARCH_DEFAULT_CAP
    if not max_jobs:
        Actor.log.info(f"Max jobs not set: returning at most {cap} newest matches. Set 'Max jobs' to change this.")
    try:
        budget = Actor.get_charging_manager().calculate_max_event_charge_count_within_limit(EVENT)
    except Exception:  # noqa: BLE001
        budget = None
    if budget is not None:
        cap = min(cap, max(0, budget))
    async with httpx.AsyncClient(follow_redirects=True, limits=httpx.Limits(max_connections=10)) as client:
        meta, index = await S.load_index(client, store_id)
        hits = S.select(index, keywords, locations, remote_only, posted_after, inp.get("platforms"),
                        cap + 50 if with_desc else cap,  # small headroom for jobs that closed since the refresh
                        posted_before=posted_before)
        if with_desc:
            await S.add_descriptions(client, hits, Actor.log.info)
            hits = [h for h in hits if not h.pop("closed", False)][:cap]
    pushed = 0
    now = datetime.now(timezone.utc)
    from .indexer import KEEP
    for rec in hits:
        rec.pop("_detail", None)
        rec = {**{k: None for k in KEEP}, "allLocations": [], **rec}  # restore the full output schema
        if not with_desc:
            rec["description"] = None
        rec.setdefault("description", None)
        rec["daysOpen"] = S.days_open(rec, now)
        res = await Actor.push_data(rec, charged_event_name=EVENT)
        pushed += 1
        if res is not None and res.event_charge_limit_reached:
            break
    await Actor.set_value("SUMMARY", {"mode": "search", "jobsReturned": pushed, "index": meta})
    await Actor.set_status_message(
        f"{pushed} jobs from the index of {meta.get('boardsWithJobs', '?')} companies (refreshed {meta.get('updatedAt', '?')}).")
