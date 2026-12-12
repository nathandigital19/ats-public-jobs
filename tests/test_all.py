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
    return httpx.Response(404, json={})

def test_fetch_with_fallback_and_autodetect():
    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
            p1, j1 = await F.fetch_company(c, "greenhouse:discord", True)
            p2, j2 = await F.fetch_company(c, "palantir", True)   # autodetect: GH 404 -> Lever US 404 -> Lever EU 200
            p3, j3 = await F.fetch_company(c, "ashby:ashby", True)
            p4, j4 = await F.fetch_company(c, "nosuchco", True)
            return (p1, len(j1)), (p2, len(j2)), (p3, len(j3)), (p4, j4)
    assert asyncio.run(go()) == (("greenhouse", 2), ("lever", 1), ("ashby", 1), (None, None))


# ---- v1.1: Workable, Recruitee, SmartRecruiters (fixtures trimmed from live responses, 11 Dec 2026) ----
SR_LIST = {"offset": 0, "limit": 100, "totalFound": 2, "content": [
  {"id": "744000164793960", "name": "Senior Engineering Operations Specialist", "company": {"identifier": "smartrecruiters", "name": "SmartRecruiters Inc"},
   "releasedDate": "2026-12-02T13:23:09.172Z", "location": {"city": "Poland", "region": "Remote", "country": "pl", "remote": True, "hybrid": False, "fullLocation": "Poland, Remote, Poland"},
   "department": {"id": "1", "label": "Engineering"}, "function": {"id": "it", "label": "Information Technology"}, "typeOfEmployment": {"id": "permanent", "label": "Full-time"},
   "visibility": "PUBLIC", "ref": "https://api.smartrecruiters.com/v1/companies/smartrecruiters/postings/744000164793960"},
  {"id": "2", "name": "Account Executive", "company": {"identifier": "smartrecruiters", "name": "SmartRecruiters Inc"}, "releasedDate": "2026-10-28T15:14:43.941Z",
   "location": {"city": "London", "country": "gb", "remote": False, "hybrid": True}, "visibility": "PUBLIC", "ref": "https://api.smartrecruiters.com/v1/companies/smartrecruiters/postings/2"}]}
SR_DETAIL = {"postingUrl": "https://jobs.smartrecruiters.com/smartrecruiters/744000164793960-senior", "applyUrl": "https://jobs.smartrecruiters.com/smartrecruiters/744000164793960-senior?oga=true",
  "jobAd": {"sections": {"companyDescription": {"title": "Company Description", "text": "<p>We hire.</p>"}, "jobDescription": {"title": "Job Description", "text": "<p>R&amp;D work</p>"},
                         "qualifications": {"title": "Qualifications", "text": "<ul><li>Python</li></ul>"}, "additionalInformation": {"title": "Additional Information", "text": ""}}}}
RC = {"offers": [{"id": 2861327, "title": "Finance AI & Automation Analyst", "company_name": "bunq", "department": "Finance & Treasury", "status": "published",
  "location": "Amsterdam, Noord-Holland, Netherlands", "country_code": "NL", "remote": False, "hybrid": True, "on_site": False,
  "locations": [{"name": "Amsterdam", "city": "Amsterdam", "country": "Netherlands"}], "employment_type_code": "fulltime_permanent",
  "published_at": "2026-12-09 10:27:30 UTC", "updated_at": "2026-12-09 16:26:12 UTC", "careers_url": "https://careers.bunq.com/o/finance", "careers_apply_url": "https://careers.bunq.com/o/finance/c/new",
  "salary": {"min": "60000", "max": "80000", "period": "year", "currency": "EUR"}, "description": "<p>Make life easy</p>", "requirements": "<ul><li>Finance</li></ul>"},
  {"id": 9, "title": "Draft", "status": "draft"}]}
WK = {"name": "Hugging Face", "jobs": [{"title": "Open-Source ML Engineer - EMEA Remote", "shortcode": "81B46579FE", "employment_type": "Full-time", "telecommuting": True,
  "department": "Open Source", "url": "https://apply.workable.com/j/81B46579FE", "application_url": "https://apply.workable.com/j/81B46579FE/apply",
  "published_on": "2026-05-29", "country": "France", "city": "Paris", "state": "Île-de-France", "function": "Engineering",
  "locations": [{"country": "France", "countryCode": "FR", "city": "Paris", "region": "Île-de-France", "hidden": False}], "description": "<p></p><p>Democratize good AI</p>"}]}


def test_smartrecruiters_and_detail():
    r = N.from_smartrecruiters(SR_LIST["content"][0], "smartrecruiters")
    assert r["company"] == "SmartRecruiters Inc" and r["remote"] is True and r["workplaceType"] == "remote" and r["country"] == "PL"
    assert r["postedAt"] == "2026-12-02T13:23:09Z" and r["employmentType"] == "Full-time" and r["department"] == "Engineering"
    assert r["_detail"].endswith("/postings/744000164793960")
    N.sr_detail(r, SR_DETAIL)
    assert r["description"] == "Company Description\nWe hire.\n\nJob Description\nR&D work\n\nQualifications\n• Python"
    assert r["url"].endswith("-senior") and r["applyUrl"].endswith("?oga=true")
    h = N.from_smartrecruiters(SR_LIST["content"][1], "smartrecruiters")
    assert h["workplaceType"] == "hybrid" and h["remote"] is False and h["location"] == "London, GB"


def test_recruitee():
    r = N.from_recruitee(RC["offers"][0], "bunq")
    assert r["company"] == "bunq" and r["workplaceType"] == "hybrid" and r["remote"] is False and r["country"] == "NL"
    assert r["postedAt"] == "2026-12-09T10:27:30Z" and r["employmentType"] == "Full-time"
    assert r["salaryMin"] == "60000" and r["salaryCurrency"] == "EUR" and r["salaryInterval"] == "year"
    assert r["description"] == "Make life easy\n\n• Finance" and r["allLocations"] == ["Amsterdam"]


def test_workable():
    r = N.from_workable(WK["jobs"][0], "huggingface", WK["name"])
    assert r["company"] == "Hugging Face" and r["jobId"] == "81B46579FE" and r["remote"] is True and r["country"] == "FR"
    assert r["location"] == "Paris, Île-de-France, France" and r["postedAt"] == "2026-05-29T00:00:00Z"
    assert r["description"] == "Democratize good AI" and r["applyUrl"].endswith("/apply")


def test_parse_company_new_platforms():
    assert F.parse_company("https://apply.workable.com/huggingface/") == ("workable", "huggingface")
    assert F.parse_company("huggingface.workable.com") == ("workable", "huggingface")
    assert F.parse_company("https://bunq.recruitee.com/o/x") == ("recruitee", "bunq")
    assert F.parse_company("https://jobs.smartrecruiters.com/Visa/123-x") == ("smartrecruiters", "Visa")
    assert F.parse_company("careers.smartrecruiters.com/Bosch") == ("smartrecruiters", "Bosch")
    assert F.parse_company("recruitee:bunq") == ("recruitee", "bunq")
    assert F.parse_company("smartrecruiters:Visa") == ("smartrecruiters", "Visa")
    assert F.parse_company("https://apply.workable.com/j/81B46579FE") == (None, "https://apply.workable.com/j/81B46579FE")


def handler2(request: httpx.Request):
    u = str(request.url)
    if "api.smartrecruiters.com/v1/companies/smartrecruiters/postings/744000164793960" in u: return httpx.Response(200, json=SR_DETAIL)
    if "api.smartrecruiters.com/v1/companies/smartrecruiters/postings/2" in u: return httpx.Response(404, json={})
    if "api.smartrecruiters.com/v1/companies/smartrecruiters/postings" in u: return httpx.Response(200, json=SR_LIST)
    if "api.smartrecruiters.com/v1/companies/" in u: return httpx.Response(200, json={"offset": 0, "limit": 100, "totalFound": 0, "content": []})
    if "bunq.recruitee.com/api/offers" in u: return httpx.Response(200, json=RC)
    if "widget/accounts/huggingface" in u: return httpx.Response(200, json=WK)
    return httpx.Response(404, json={})


def test_new_fetchers_autodetect_and_enrich():
    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler2)) as c:
            a = await F.fetch_company(c, "huggingface", True)          # auto-detect -> workable
            b = await F.fetch_company(c, "bunq", True)                 # auto-detect -> recruitee (draft dropped)
            s = await F.fetch_company(c, "smartrecruiters", True)      # auto-detect -> smartrecruiters
            e = await F.fetch_company(c, "nosuchco", True)             # SR answers empty for anything -> found, 0 jobs
            x = await F.fetch_company(c, "workable:nosuchco", True)    # explicit platform, missing -> not found
            await F.enrich(c, s[1])
            return a, b, s, e, x
    a, b, s, e, x = asyncio.run(go())
    assert a[0] == "workable" and len(a[1]) == 1
    assert b[0] == "recruitee" and len(b[1]) == 1
    assert s[0] == "smartrecruiters" and len(s[1]) == 2 and "_detail" not in s[1][0]
    assert s[1][0]["description"].startswith("Company Description") and s[1][1]["description"] is None
    assert e == ("smartrecruiters", []) and x == (None, None)


# ---- v1.2: index + search mode ----
from src import indexer as I
from src import search as SR


def test_index_slug_patterns_and_pack():
    seen = {}
    urls = ["https://job-boards.greenhouse.io/discord/jobs/123", "https://boards.greenhouse.io/embed/job_board?for=x",
            "https://jobs.lever.co/palantir/abc", "https://jobs.ashbyhq.com/Ashby/u1", "https://apply.workable.com/j/ABC",
            "https://apply.workable.com/huggingface/", "https://bunq.recruitee.com/o/x", "https://www.recruitee.com/",
            "https://jobs.smartrecruiters.com/BoschGroup/1-x"]
    for u in urls:
        for platform, _pat, rx in I.PATTERNS:
            m = rx.search(u)
            if m:
                slug = m.group(1)
                if slug.lower() not in I.STOP and I.SLUG_OK.match(slug):
                    seen.setdefault(I.board_key(platform, slug), slug)
    assert set(seen) == {"greenhouse:discord", "lever:palantir", "ashby:ashby", "workable:huggingface",
                         "recruitee:bunq", "smartrecruiters:boschgroup"}
    assert seen["smartrecruiters:boschgroup"] == "BoschGroup"
    assert I.unpack(I.pack([{"a": "é"}])) == [{"a": "é"}]


IDX = [dict(N.from_greenhouse(GH["jobs"][0], "discord"), board="discord"),
       dict(N.from_greenhouse(GH["jobs"][1], "discord"), board="discord"),
       dict(N.from_workable(WK["jobs"][0], "huggingface", "Hugging Face"), board="huggingface")]


def test_search_select():
    assert [j["jobId"] for j in SR.select(IDX, ["engineer"], [], False, None, None, 10)] == ["81B46579FE", "2"]
    assert [j["jobId"] for j in SR.select(IDX, [], ["uk"], False, None, ["greenhouse"], 10)] == ["2"]
    assert len(SR.select(IDX, ["engineer"], [], False, None, None, 1)) == 1


def test_search_descriptions_and_closed():
    jobs = [dict(j) for j in SR.select(IDX, ["engineer"], [], False, None, None, 10)]
    gh_only = {"jobs": [GH["jobs"][0]]}  # job 2 has closed since the index refresh
    def h(request):
        u = str(request.url)
        if "greenhouse.io/v1/boards/discord" in u: return httpx.Response(200, json=gh_only)
        if "widget/accounts/huggingface" in u: return httpx.Response(200, json=WK)
        return httpx.Response(404, json={})
    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(h)) as c:
            await SR.add_descriptions(c, jobs, lambda m: None)
    asyncio.run(go())
    by = {j["jobId"]: j for j in jobs}
    assert by["81B46579FE"]["description"] == "Democratize good AI" and by["2"].get("closed") is True


def test_index_lines_roundtrip_and_stream_search():
    lines = [I.json.dumps(j, separators=(",", ":")) for j in IDX]
    blob = I.pack_lines(lines)
    assert [j["jobId"] for j in I.iter_jobs(blob)] == [j["jobId"] for j in IDX]
    assert [j["jobId"] for j in I.iter_jobs(I.pack(IDX))] == [j["jobId"] for j in IDX]  # older array format
    assert [j["jobId"] for j in SR.select(I.iter_jobs(blob), ["engineer"], [], False, None, None, 10)] == ["81B46579FE", "2"]


def test_snapshot_counts_new_removed_and_functions():
    from src.snapshot import build_snapshot, job_function, pack_snapshot
    import gzip, json
    assert job_function("Senior Backend Engineer") == "engineering"
    assert job_function("Account Executive, EMEA") == "sales"
    assert job_function("Head of People") == "people"
    assert job_function("Chef") == "other"
    jobs = [
        {"source": "greenhouse", "board": "Acme", "company": "Acme", "jobId": "1", "title": "Software Engineer", "remote": True},
        {"source": "greenhouse", "board": "acme", "company": "Acme", "jobId": "2", "title": "Account Executive"},
        {"source": "lever", "board": "beta", "company": "Beta", "jobId": "x", "title": "Designer"},
    ]
    first = build_snapshot(iter(jobs), None, None, day="2026-12-12")
    assert first["baseline"] is True and first["totals"]["open"] == 3 and first["totals"]["new"] == 0
    prev = {("greenhouse", "acme", "1"), ("greenhouse", "acme", "9"), ("lever", "beta", "x"), ("ashby", "gone", "z")}
    snap = build_snapshot(iter(jobs), prev, {"greenhouse:acme", "lever:beta"}, day="2026-12-13")
    a = snap["boards"]["greenhouse:acme"]
    assert a["open"] == 2 and a["new"] == 1 and a["removed"] == 1 and a["remote"] == 1
    assert a["fn"] == {"engineering": 1, "sales": 1}
    assert "ashby:gone" not in snap["boards"]  # not crawled this run, so not counted as removed
    assert snap["totals"] == {"boards": 2, "open": 3, "new": 1, "removed": 1}
    assert json.loads(gzip.decompress(pack_snapshot(snap)))["date"] == "2026-12-13"


def test_history_first_last_seen_and_reposts():
    from src.history import update_history, title_key, pack_history, unpack_history
    assert title_key("Senior Engineer (London) [Hybrid]") == "senior engineer"
    h = {}
    jobs1 = [{"source": "greenhouse", "board": "Acme", "jobId": "1", "title": "Data Engineer", "postedAt": "2026-10-01T00:00:00Z"},
             {"source": "greenhouse", "board": "acme", "jobId": "2", "title": "Designer", "postedAt": "2026-11-01T00:00:00Z"}]
    update_history(h, iter(jobs1), {"greenhouse:acme"}, "2026-12-12")
    assert h["greenhouse|acme|1"][:3] == ["2026-12-12", "2026-12-12", "2026-10-01"]
    # day 2: job 1 removed; day 3: re-posted with a new id
    update_history(h, iter(jobs1[1:]), {"greenhouse:acme"}, "2026-12-13")
    assert h["greenhouse|acme|1"][1] == "2026-12-12"
    repost = [{"source": "greenhouse", "board": "acme", "jobId": "9", "title": "Data Engineer (Remote)", "postedAt": "2026-12-14T00:00:00Z"}]
    update_history(h, iter(jobs1[1:] + repost), {"greenhouse:acme"}, "2026-12-14")
    assert h["greenhouse|acme|9"][4] == "2026-12-12"  # original first-seen carried over
    # boards not crawled today keep their last_seen
    update_history(h, iter(jobs1[1:] + repost), set(), "2026-12-15")
    assert h["greenhouse|acme|2"][1] == "2026-12-14"
    assert unpack_history(pack_history(h)) == h


def test_min_days_open_filter_and_days_open():
    from datetime import datetime, timedelta, timezone
    from src import search as S
    now = datetime.now(timezone.utc)
    def job(i, d):
        return {"source": "greenhouse", "board": "b", "jobId": str(i), "title": "Nurse", "location": "London, UK",
                "allLocations": [], "postedAt": (now - timedelta(days=d)).isoformat()}
    idx = [job(1, 5), job(2, 31), job(3, 90), {"source": "lever", "title": "Nurse", "postedAt": None}]
    hits = S.select(iter(idx), ["nurse"], ["uk"], False, None, None, 10, posted_before=now - timedelta(days=30))
    assert [h["jobId"] for h in hits] == ["2", "3"]
    assert S.days_open(hits[0], now) == 31 and S.days_open({"postedAt": None}, now) is None
