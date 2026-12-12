"""Rolling job history: when we first and last saw each posting, plus re-post detection.

Entry per job uid "source|board|jobId": [first_seen, last_seen, posted (employer date, YYYY-MM-DD),
title_key, orig_first_seen]. orig_first_seen is set when a new posting looks like a re-post of a role
the same board removed within REPOST_WINDOW days (same normalised title), so the role's true age survives re-posting.
"""
from __future__ import annotations

import gzip
import json
import re
from datetime import date, timedelta

REPOST_WINDOW = 60
KEEP_DAYS = 120


def title_key(title: str | None) -> str:
    t = (title or "").lower()
    t = re.sub(r"\(.*?\)|\[.*?\]", " ", t)
    t = re.sub(r"[^a-z0-9 ]+", " ", t)
    return " ".join(t.split())[:80]


def uid_of(job: dict) -> str:
    return f"{job.get('source')}|{str(job.get('board', '')).lower()}|{job.get('jobId')}"


def update_history(hist: dict, jobs, crawled_boards: set[str], today: str) -> dict:
    """hist is modified and returned. jobs: iterable of index rows. crawled_boards: 'source:board' keys refreshed today."""
    d_today = date.fromisoformat(today)
    window_start = (d_today - timedelta(days=REPOST_WINDOW)).isoformat()
    # recently removed roles per board/title, to detect re-posts
    removed = {}
    for uid, e in hist.items():
        if e[1] < today and e[1] >= window_start:
            src, brd, _ = uid.split("|", 2)
            k = (src, brd, e[3])
            first = e[4] or e[0]
            if k not in removed or first < removed[k]:
                removed[k] = first
    seen_today = set()
    for j in jobs:
        brd_key = f"{j.get('source')}:{str(j.get('board', '')).lower()}"
        uid = uid_of(j)
        seen_today.add(uid)
        e = hist.get(uid)
        posted = (j.get("postedAt") or "")[:10] or None
        if e is None:
            tk = title_key(j.get("title"))
            orig = removed.get((j.get("source"), str(j.get("board", "")).lower(), tk))
            hist[uid] = [today, today if brd_key in crawled_boards else today, posted, tk, orig]
        elif brd_key in crawled_boards:
            e[1] = today
            if posted and not e[2]:
                e[2] = posted
    cutoff = (d_today - timedelta(days=KEEP_DAYS)).isoformat()
    for uid in [u for u, e in hist.items() if e[1] < cutoff]:
        del hist[uid]
    return hist


def pack_history(hist: dict) -> bytes:
    return gzip.compress(json.dumps(hist, separators=(",", ":")).encode())


def unpack_history(data) -> dict:
    if not data:
        return {}
    if isinstance(data, (bytes, bytearray)):
        return json.loads(gzip.decompress(data))
    return data
