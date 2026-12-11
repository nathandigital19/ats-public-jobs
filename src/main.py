"""Apify Actor entry point: live open jobs for named companies from six ATS public job-board APIs."""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

import httpx
from apify import Actor

from .fetchers import enrich, fetch_company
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
