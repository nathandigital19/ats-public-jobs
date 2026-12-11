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
    text = str(value).strip()
    if text.endswith(" UTC"):  # Recruitee: "2026-12-09 10:27:30 UTC"
        text = text[:-4] + "+00:00"
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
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


def _label(obj) -> str | None:
    return obj.get("label") if isinstance(obj, dict) else None


def from_smartrecruiters(job: dict, company: str) -> dict:
    """List-endpoint posting. The description and canonical URL come from the detail endpoint (see sr_detail)."""
    r = _base("smartrecruiters", (job.get("company") or {}).get("name") or company)
    loc = job.get("location") or {}
    slug = (job.get("company") or {}).get("identifier") or company
    full = loc.get("fullLocation") or ", ".join(x for x in [loc.get("city"), loc.get("region"), (loc.get("country") or "").upper()] if x) or None
    remote, hybrid = loc.get("remote"), loc.get("hybrid")
    wt = "remote" if remote else ("hybrid" if hybrid else ("onsite" if remote is False else None))
    jid = str(job.get("id")) if job.get("id") is not None else None
    r.update(
        jobId=jid,
        title=job.get("name"),
        department=_label(job.get("department")),
        team=_label(job.get("function")),
        location=full,
        allLocations=[full] if full else [],
        country=(loc.get("country") or "").upper() or None,
        remote=remote if isinstance(remote, bool) else None,
        workplaceType=wt,
        employmentType=_label(job.get("typeOfEmployment")),
        postedAt=iso(job.get("releasedDate")),
        url=f"https://jobs.smartrecruiters.com/{slug}/{jid}" if jid else None,
        applyUrl=f"https://jobs.smartrecruiters.com/{slug}/{jid}" if jid else None,
    )
    r["_detail"] = job.get("ref") or (f"https://api.smartrecruiters.com/v1/companies/{slug}/postings/{jid}" if jid else None)
    return r


def sr_detail(rec: dict, detail: dict) -> dict:
    """Merge a SmartRecruiters detail response into a record (description sections, canonical URLs)."""
    sections = ((detail.get("jobAd") or {}).get("sections") or {})
    parts = []
    for key in ("companyDescription", "jobDescription", "qualifications", "additionalInformation"):
        sec = sections.get(key) or {}
        body = html_to_text(sec.get("text"))
        if body:
            parts.append(f"{sec.get('title') or key}\n{body}")
    rec["description"] = "\n\n".join(parts) or rec.get("description")
    rec["url"] = detail.get("postingUrl") or rec.get("url")
    rec["applyUrl"] = detail.get("applyUrl") or rec.get("applyUrl")
    return rec


_RC_EMPLOYMENT = {"fulltime": "Full-time", "parttime": "Part-time", "contract": "Contract", "internship": "Internship",
                  "freelance": "Freelance", "temporary": "Temporary", "traineeship": "Traineeship", "volunteer": "Volunteer"}


def from_recruitee(job: dict, company: str) -> dict:
    r = _base("recruitee", job.get("company_name") or company)
    locs = [l.get("name") or ", ".join(x for x in [l.get("city"), l.get("country")] if x) for l in job.get("locations") or []]
    locs = [l for l in locs if l]
    sal = job.get("salary") or {}
    remote, hybrid, onsite = job.get("remote"), job.get("hybrid"), job.get("on_site")
    wt = "remote" if remote else ("hybrid" if hybrid else ("onsite" if onsite else None))
    code = job.get("employment_type_code") or ""
    desc = "\n\n".join(x for x in [html_to_text(job.get("description")), html_to_text(job.get("requirements"))] if x) or None
    r.update(
        jobId=str(job.get("id")) if job.get("id") is not None else None,
        title=job.get("title"),
        department=job.get("department"),
        location=job.get("location") or (locs[0] if locs else None),
        allLocations=locs or ([job["location"]] if job.get("location") else []),
        country=job.get("country_code"),
        remote=bool(remote) if remote is not None else None,
        workplaceType=wt,
        employmentType=_RC_EMPLOYMENT.get(code.split("_")[0], code or None),
        postedAt=iso(job.get("published_at")),
        updatedAt=iso(job.get("updated_at")),
        url=job.get("careers_url"),
        applyUrl=job.get("careers_apply_url"),
        salaryMin=sal.get("min"), salaryMax=sal.get("max"),
        salaryCurrency=sal.get("currency"), salaryInterval=sal.get("period"),
        description=desc,
    )
    return r


def from_workable(job: dict, company: str, company_name: str | None = None) -> dict:
    r = _base("workable", company_name or company)
    locs = []
    for l in job.get("locations") or []:
        if l.get("hidden"):
            continue
        txt = ", ".join(x for x in [l.get("city"), l.get("region"), l.get("country")] if x)
        if txt:
            locs.append(txt)
    first = ", ".join(x for x in [job.get("city"), job.get("state"), job.get("country")] if x) or (locs[0] if locs else None)
    countries = [l.get("countryCode") for l in job.get("locations") or [] if l.get("countryCode")]
    tele = job.get("telecommuting")
    r.update(
        jobId=job.get("shortcode"),
        title=job.get("title"),
        department=job.get("department") or None,
        team=job.get("function") or None,
        location=first,
        allLocations=locs or ([first] if first else []),
        country=countries[0] if countries else None,
        remote=tele if isinstance(tele, bool) else None,
        workplaceType="remote" if tele else None,
        employmentType=job.get("employment_type") or None,
        postedAt=iso(job.get("published_on")),
        url=job.get("url") or job.get("shortlink"),
        applyUrl=job.get("application_url"),
        description=html_to_text(job.get("description")),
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
