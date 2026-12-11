import asyncio, json
import httpx, pytest
from src import normalize as N
from src import fetchers as F

GH = {"jobs": [{"absolute_url": "https://job-boards.greenhouse.io/discord/jobs/1", "id": 1, "updated_at": "2026-09-15T12:52:11-04:00",
  "title": "Commercial Policy Lead", "company_name": "Discord", "first_published": "2026-09-15T12:52:11-04:00",
  "location": {"name": "San Francisco Bay Area"}, "content": "&lt;p&gt;Hello &amp;amp; welcome&lt;/p&gt;&lt;ul&gt;&lt;li&gt;One&lt;/li&gt;&lt;/ul&gt;",
  "departments": [{"id": 4, "name": "Policy"}], "offices": [{"id": 5, "name": "San Francisco, CA", "location": "San Francisco, California, United States"}]},
  {"absolute_url": "https://x/2", "id": 2, "title": "Software Engineer", "location": {"name": "Remote - UK"}, "first_published": "2025-01-01T00:00:00Z", "offices": [], "departments": []}]}
LV = [{"id": "abc", "text": "Administrative Business Partner", "categories": {"commitment": "Full-time", "location": "London, United Kingdom", "team": "Admin", "allLocations": ["London, United Kingdom"]},
  "createdAt": 1786469891368, "descriptionPlain": "A World-Changing Company", "country": "GB", "workplaceType": "onsite",
  "hostedUrl": "https://jobs.lever.co/palantir/abc", "applyUrl": "https://jobs.lever.co/palantir/abc/apply",
  "salaryRange": {"min": 50000, "max": 70000, "currency": "GBP", "interval": "per-year-salary"}}]
AS = {"jobs": [{"id": "u1", "title": "Engineering Manager - EU", "department": "Engineering", "team": "EMEA", "employmentType": "FullTime",
  "location": "Remote - European Union", "secondaryLocations": [{"location": "Spain"}], "publishedAt": "2024-03-04T14:29:08.532+00:00",
  "isListed": True, "isRemote": True, "workplaceType": "Remote", "address": {"postalAddress": {"addressCountry": "European Union"}},
  "jobUrl": "https://jobs.ashbyhq.com/Ashby/u1", "applyUrl": "https://jobs.ashbyhq.com/Ashby/u1/application", "descriptionPlain": "Hi",
  "compensation": {"scrapeableCompensationSalarySummary": "€150K - €250K", "summaryComponents": [
    {"compensationType": "EquityPercentage", "interval": "1 YEAR", "currencyCode": None, "minValue": None, "maxValue": None},
    {"compensationType": "Salary", "interval": "1 YEAR", "currencyCode": "EUR", "minValue": 150000, "maxValue": 250000}]}},
  {"id": "u2", "title": "Hidden", "isListed": False}]}

def test_greenhouse():
    r = N.from_greenhouse(GH["jobs"][0], "discord")
    assert r["title"] == "Commercial Policy Lead" and r["company"] == "Discord" and r["department"] == "Policy"
    assert r["postedAt"] == "2026-09-15T16:52:11Z"
    assert r["description"] == "Hello & welcome\n• One"
    assert r["allLocations"] == ["San Francisco, California, United States"]
    assert N.from_greenhouse(GH["jobs"][1], "discord")["remote"] is True

def test_lever():
    r = N.from_lever(LV[0], "palantir")
    assert r["title"] == "Administrative Business Partner" and r["country"] == "GB" and r["remote"] is False
    assert r["salaryMin"] == 50000 and r["salaryCurrency"] == "GBP" and r["postedAt"].startswith("2026-08-")

def test_ashby():
    r = N.from_ashby(AS["jobs"][0], "ashby")
    assert r["salaryMin"] == 150000 and r["salaryCurrency"] == "EUR" and r["remote"] is True and r["workplaceType"] == "remote"
    assert r["allLocations"] == ["Remote - European Union", "Spain"] and r["salaryText"] == "€150K - €250K"

def test_filters():
    from datetime import datetime, timezone
    a = N.from_greenhouse(GH["jobs"][0], "d"); b = N.from_greenhouse(GH["jobs"][1], "d")
    assert N.matches(a, ["policy"], [], False, None) and not N.matches(b, ["policy"], [], False, None)
    assert N.matches(b, [], ["uk"], False, None) and not N.matches(a, [], ["uk"], False, None)
    assert N.matches(b, [], [], True, None) and not N.matches(a, [], [], True, None)
    cut = datetime(2026, 1, 1, tzinfo=timezone.utc)
    assert N.matches(a, [], [], False, cut) and not N.matches(b, [], [], False, cut)

def test_parse_company():
    assert F.parse_company("greenhouse:discord") == ("greenhouse", "discord")
    assert F.parse_company("https://jobs.lever.co/palantir/") == ("lever", "palantir")
    assert F.parse_company("https://job-boards.greenhouse.io/discord?x=1") == ("greenhouse", "discord")
    assert F.parse_company("jobs.ashbyhq.com/Ashby") == ("ashby", "Ashby")
    assert F.parse_company("acme") == (None, "acme")

def handler(request: httpx.Request):
    u = str(request.url)
    if "greenhouse.io/v1/boards/discord" in u: return httpx.Response(200, json=GH)
    if "api.lever.co/v0/postings/palantir" in u: return httpx.Response(404, json={"ok": False})
    if "api.eu.lever.co/v0/postings/palantir" in u: return httpx.Response(200, json=LV)
    if "ashbyhq.com/posting-api/job-board/ashby" in u: return httpx.Response(200, json=AS)
    if "greenhouse.io" in u or "lever.co" in u: return httpx.Response(404, json={})
    if "ashbyhq.com" in u: return httpx.Response(404, json={})
    return httpx.Response(500)

def test_fetch_with_fallback_and_autodetect():
    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
            p1, j1 = await F.fetch_company(c, "greenhouse:discord", True)
            p2, j2 = await F.fetch_company(c, "palantir", True)   # autodetect: GH 404 -> Lever US 404 -> Lever EU 200
            p3, j3 = await F.fetch_company(c, "ashby:ashby", True)
            p4, j4 = await F.fetch_company(c, "nosuchco", True)
            return (p1, len(j1)), (p2, len(j2)), (p3, len(j3)), (p4, j4)
    assert asyncio.run(go()) == (("greenhouse", 2), ("lever", 1), ("ashby", 1), (None, None))
