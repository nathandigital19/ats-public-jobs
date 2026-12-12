"""Daily hiring snapshot: per-board open/new/removed counts and function mix.

Small (about 100 KB gzipped a day) so a year of history costs almost nothing to keep.
It builds the time series that hiring-signal buyers (sales teams, VCs, funds) pay for.
"""
from __future__ import annotations

import gzip
import json
import re
from datetime import datetime, timezone

FUNCTIONS = [
    ("engineering", r"engineer|developer|devops|sre\b|software|backend|frontend|full[- ]?stack|architect|programmer|qa\b|quality assurance|security|infrastructure|platform|mobile|ios|android|firmware|embedded"),
    ("data", r"\bdata\b|analyst|analytics|machine learning|\bml\b|\bai\b|scientist|research"),
    ("product", r"product manager|product owner|\bproduct\b|\bpm\b"),
    ("design", r"design|ux|ui\b|creative"),
    ("sales", r"sales|account executive|\bae\b|business development|\bbdr\b|\bsdr\b|account manager|partnerships|revenue"),
    ("marketing", r"marketing|growth|seo|content|brand|communications|\bpr\b|social media"),
    ("customer", r"customer|support|success|service|onboarding|implementation"),
    ("operations", r"operations|\bops\b|logistics|supply chain|warehouse|procurement|facilities"),
    ("finance", r"finance|accountant|accounting|controller|tax|treasury|payroll|financial"),
    ("people", r"recruit|talent|people|\bhr\b|human resources"),
    ("legal", r"legal|counsel|compliance|paralegal|privacy"),
]
_RX = [(name, re.compile(rx, re.I)) for name, rx in FUNCTIONS]


def job_function(title: str | None) -> str:
    t = title or ""
    for name, rx in _RX:
        if rx.search(t):
            return name
    return "other"


def board_of(job: dict) -> str:
    return f"{job.get('source', '')}:{str(job.get('board', '')).lower()}"


def build_snapshot(jobs, previous_uids: set | None, crawled_boards: set[str] | None, day: str | None = None) -> dict:
    """jobs: current index rows. previous_uids: (source, board, jobId) from yesterday's index, or None on first run.
    crawled_boards: board keys refreshed this run; 'removed' is only counted for those (others were carried over)."""
    day = day or datetime.now(timezone.utc).date().isoformat()
    boards: dict[str, dict] = {}
    current = set()
    for j in jobs:
        key = board_of(j)
        uid = (j.get("source"), str(j.get("board", "")).lower(), j.get("jobId"))
        current.add(uid)
        b = boards.setdefault(key, {"company": j.get("company"), "open": 0, "new": 0, "remote": 0, "fn": {}})
        b["open"] += 1
        if previous_uids is not None and uid not in previous_uids:
            b["new"] += 1
        if j.get("remote"):
            b["remote"] += 1
        f = job_function(j.get("title"))
        b["fn"][f] = b["fn"].get(f, 0) + 1
    if previous_uids is not None:
        for (src, brd, _jid) in previous_uids - current:
            key = f"{src}:{brd}"
            if crawled_boards is not None and key not in crawled_boards:
                continue
            b = boards.setdefault(key, {"company": None, "open": 0, "new": 0, "remote": 0, "fn": {}})
            b["removed"] = b.get("removed", 0) + 1
    totals = {"boards": len(boards), "open": sum(b["open"] for b in boards.values()),
              "new": sum(b["new"] for b in boards.values()), "removed": sum(b.get("removed", 0) for b in boards.values())}
    return {"date": day, "schema": 1, "baseline": previous_uids is None, "totals": totals, "boards": boards}


def pack_snapshot(snap: dict) -> bytes:
    return gzip.compress(json.dumps(snap, separators=(",", ":"), ensure_ascii=False).encode())
