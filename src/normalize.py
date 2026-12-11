"""Turn raw job-board API responses into one flat, consistent record per job."""
from __future__ import annotations

import html
import re
from datetime import datetime, timezone

_TAG = re.compile(r"<[^>]+>")
_WS = re.compile(r"[ \t\r\f\v]+")


def html_to_text(raw: str | None) -> str | None:
    """Strip HTML (Greenhouse escapes its HTML, so unescape first) into readable plain text."""
    if not raw:
        return None
    text = html.unescape(raw)
    text = re.sub(r"(?i)<\s*(br|/p|/div|/li|/h[1-6])\s*/?>", "\n", text)
    text = re.sub(r"(?i)<\s*li[^>]*>", "• ", text)
    text = html.unescape(_TAG.sub("", text))
    lines = [_WS.sub(" ", ln).strip() for ln in text.split("\n")]
    out, blank = [], False
    for ln in lines:
        if ln:
            out.append(ln)
            blank = False
        elif not blank and out:
            out.append("")
            blank = True
    return "\n".join(out).strip() or None


def iso(value) -> str | None:
    """ISO-8601 UTC string from an ISO string or a millisecond epoch."""
    if value in (None, ""):
        return None
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value / 1000, tz=timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _base(source: str, company: str) -> dict:
    return {
        "source": source, "company": company, "jobId": None, "title": None, "department": None, "team": None,
        "location": None, "allLocations": [], "country": None, "remote": None, "workplaceType": None,
        "employmentType": None, "postedAt": None, "updatedAt": None, "url": None, "applyUrl": None,
        "salaryMin": None, "salaryMax": None, "salaryCurrency": None, "salaryInterval": None, "salaryText": None,
        "description": None,
    }


def from_greenhouse(job: dict, company: str) -> dict:
    r = _base("greenhouse", job.get("company_name") or company)
    offices = job.get("offices") or []
    depts = job.get("departments") or []
    loc = (job.get("location") or {}).get("name")
    r.update(
        jobId=str(job.get("id")) if job.get("id") is not None else None,
        title=job.get("title"),
        department=depts[0].get("name") if depts else None,
        location=loc,
        allLocations=[o.get("location") or o.get("name") for o in offices if (o.get("location") or o.get("name"))] or ([loc] if loc else []),
        remote=(True if loc and "remote" in loc.lower() else None),
        postedAt=iso(job.get("first_published")),
        updatedAt=iso(job.get("updated_at")),
        url=job.get("absolute_url"),
        applyUrl=job.get("absolute_url"),
        description=html_to_text(job.get("content")),
    )
    return r


def from_lever(job: dict, company: str) -> dict:
    r = _base("lever", company)
    cat = job.get("categories") or {}
    sal = job.get("salaryRange") or {}
    wt = job.get("workplaceType")
    r.update(
        jobId=job.get("id"),
        title=job.get("text"),
        department=cat.get("department"),
        team=cat.get("team"),
        location=cat.get("location"),
        allLocations=cat.get("allLocations") or ([cat["location"]] if cat.get("location") else []),
        country=job.get("country"),
        remote=(wt == "remote") if wt and wt != "unspecified" else None,
        workplaceType=wt if wt and wt != "unspecified" else None,
        employmentType=cat.get("commitment"),
        postedAt=iso(job.get("createdAt")),
        url=job.get("hostedUrl"),
        applyUrl=job.get("applyUrl"),
        salaryMin=sal.get("min"), salaryMax=sal.get("max"),
        salaryCurrency=sal.get("currency"), salaryInterval=sal.get("interval"),
        description=job.get("descriptionPlain") or html_to_text(job.get("description")),
    )
    return r


def from_ashby(job: dict, company: str) -> dict:
    r = _base("ashby", company)
    comp = job.get("compensation") or {}
    salary = None
    for c in comp.get("summaryComponents") or []:
        if c.get("compensationType") == "Salary":
            salary = c
            break
    secondary = [s.get("location") for s in job.get("secondaryLocations") or [] if s.get("location")]
    addr = ((job.get("address") or {}).get("postalAddress") or {})
    wt = job.get("workplaceType")
    r.update(
        jobId=job.get("id"),
        title=job.get("title"),
        department=job.get("department"),
        team=job.get("team"),
        location=job.get("location"),
        allLocations=[x for x in [job.get("location"), *secondary] if x],
        country=addr.get("addressCountry") or None,
        remote=job.get("isRemote"),
        workplaceType=wt.lower() if isinstance(wt, str) else None,
        employmentType=job.get("employmentType"),
        postedAt=iso(job.get("publishedAt")),
        url=job.get("jobUrl"),
        applyUrl=job.get("applyUrl"),
        salaryMin=(salary or {}).get("minValue"), salaryMax=(salary or {}).get("maxValue"),
        salaryCurrency=(salary or {}).get("currencyCode"), salaryInterval=(salary or {}).get("interval"),
        salaryText=comp.get("scrapeableCompensationSalarySummary") or comp.get("compensationTierSummary"),
        description=job.get("descriptionPlain") or html_to_text(job.get("descriptionHtml")),
    )
    return r


def matches(rec: dict, keywords: list[str], locations: list[str], remote_only: bool,
            posted_after: datetime | None) -> bool:
    """Apply the user's filters. Keyword = any word/phrase in the title; location = any substring of any location."""
    title = (rec.get("title") or "").lower()
    if keywords and not any(k.lower() in title for k in keywords):
        return False
    if locations:
        locs = " | ".join([rec.get("location") or "", *rec.get("allLocations", []), rec.get("country") or ""]).lower()
        if not any(l.lower() in locs for l in locations):
            return False
    if remote_only and rec.get("remote") is not True:
        return False
    if posted_after and rec.get("postedAt"):
        if datetime.fromisoformat(rec["postedAt"].replace("Z", "+00:00")) < posted_after:
            return False
    return True
