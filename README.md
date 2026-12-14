# Career Site Jobs API: Greenhouse, Lever, Ashby, Workable, Recruitee & SmartRecruiters (live)

> **Temporarily paused (December 2026).** This Actor currently returns no data while we confirm the permissions that apply to job-board content. Runs end immediately and no job results are charged.

*Independent tool. Not affiliated with or endorsed by Greenhouse, Lever, Ashby, Workable, Recruitee or SmartRecruiters; their names identify the compatible public job boards only.*

**Run it on Apify Store:** https://apify.com/nathandigital19/ats-public-jobs · **Use it from an AI agent (MCP):** `https://mcp.apify.com?tools=nathandigital19/ats-public-jobs`

Get **every open job at the companies you name**, straight from their official **Greenhouse**, **Lever**, **Ashby**, **Workable**, **Recruitee** or **SmartRecruiters** job boards, in one clean, consistent schema. Mix platforms freely in one run. No login, no cookies, no stale database: each run asks the company's own public job-board API, so you see exactly what the company is advertising right now.

**$3.00 per 1,000 jobs, plus $0.002 per run.** Jobs are charged only when returned, so companies that aren't found cost nothing beyond the run fee. Set **Max jobs** to cap any run.

## What you can do with it
- **Track hiring at target accounts.** Run it daily on your list of companies and spot new roles, teams and locations.
- **Feed a job board or newsletter** with direct-from-employer listings and apply links.
- **Give an AI agent live hiring data.** Call it through the Apify MCP server or the API, and get salary ranges, remote flags and plain-text descriptions ready for an LLM.
- **Research pay.** Salary ranges are included where the employer publishes them (common on Ashby, Lever and Recruitee).

## Search every company at once (new)
Leave **Companies** empty and give **title keywords** and/or **locations**: the Actor searches our continuously refreshed index of the public job boards we know on these six platforms (most boards are refreshed daily) (thousands of companies, discovered from the Common Crawl web index) and returns the newest matches first. With **Include description** on, each matched job's full description is fetched live from the company's board, and jobs that have closed since the last refresh are dropped, so you aren't charged for them.

```json
{ "titleKeywords": ["data engineer", "analytics engineer"], "locations": ["London", "Remote"], "maxJobs": 200 }
```

Coverage today is strongest for Greenhouse and Ashby; Lever coverage in search mode is limited to EU-hosted boards for now, so name Lever companies directly. In search mode, leaving **Max jobs** at 0 returns the 1,000 newest matches. The `SUMMARY` record shows when the index was last refreshed and how many companies it covers. Use **Platforms** to limit the search to, for example, Greenhouse and Ashby.

## Find hard-to-fill roles (new): `minDaysOpen`

Set **Still open after (days)** to, say, 30 and leave companies empty. You get only roles that the employer
first published at least 30 days ago and that are still listed on its own careers page, with a `daysOpen`
field on each row. Roles that just crossed the threshold come first.

Long-open roles are a classic business-development trigger for recruitment agencies and staffing firms:
the employer's own search is struggling. Combine with `locations` (e.g. `London`, `United Kingdom`) and
`titleKeywords` (e.g. `nurse`, `data engineer`) to get a niche lead list. A long-open advert can also be an
evergreen or forgotten posting, so treat results as leads to check.

```json
{ "titleKeywords": ["data engineer"], "locations": ["United Kingdom"], "minDaysOpen": 30, "includeDescription": false }
```

## Input
| Field | What it does |
|---|---|
| `companies` | One per line: `platform:name` (`greenhouse:discord`, `lever:palantir`, `ashby:ashby`, `workable:huggingface`, `recruitee:bunq`, `smartrecruiters:BoschGroup`) or a careers-page URL (`job-boards.greenhouse.io/discord`, `jobs.lever.co/palantir`, `jobs.ashbyhq.com/ashby`, `apply.workable.com/huggingface`, `bunq.recruitee.com`, `jobs.smartrecruiters.com/BoschGroup`). A bare name is tried on each platform in that order; using the prefix is faster and unambiguous. |
| `titleKeywords` | Keep jobs whose title contains any of these words. |
| `locations` | Keep jobs whose location contains any of these, e.g. `London`, `United Kingdom`, `Remote`. |
| `remoteOnly` | Keep only jobs the board marks as remote. |
| `postedWithinDays` | Keep jobs first published in the last N days (where the board provides a date). |
| `minDaysOpen` | Keep only jobs first published at least N days ago and still listed (search mode). Adds `daysOpen`. |
| `includeDescription` | Add the plain-text description (default on). |
| `maxJobs` | Stop after N jobs to cap cost. |

```json
{ "companies": ["greenhouse:discord", "lever:palantir", "ashby:ashby", "workable:huggingface", "recruitee:bunq", "smartrecruiters:BoschGroup"], "locations": ["United Kingdom", "Remote"] }
```

## Output (one row per job)
`source`, `company`, `jobId`, `title`, `department`, `team`, `location`, `allLocations`, `country`, `remote`, `workplaceType`, `employmentType`, `postedAt`, `updatedAt`, `url`, `applyUrl`, `salaryMin`, `salaryMax`, `salaryCurrency`, `salaryInterval`, `salaryText`, `description` (search mode also adds `board`, the company's board name).

Fields a board doesn't publish are `null`. For example, Greenhouse's and Workable's public APIs have no salary field, and Lever and Recruitee only include salary when the employer adds one. A `SUMMARY` record in the key-value store lists each company with whether its board was found, how many jobs are open, and how many matched your filters.

## Finding a company's board name
Open the company's careers page and look at the job links: `job-boards.greenhouse.io/<name>`, `jobs.lever.co/<name>`, `jobs.ashbyhq.com/<name>`, `apply.workable.com/<name>`, `<name>.recruitee.com` or `jobs.smartrecruiters.com/<name>`. The `<name>` part is what you enter, or paste the URL itself. SmartRecruiters names are case-sensitive (`BoschGroup`, not `boschgroup`).

## Tested
Live runs on 11 Dec 2026:
- `greenhouse:discord`, `lever:palantir` and `ashby:ashby` returned 409 jobs in about 14 seconds, with titles, URLs and dates on every row and salary on every Ashby row.
- `workable:huggingface`, `bunq.recruitee.com`, `greenhouse:discord` and a non-existent Workable board returned 61 jobs in 7 seconds; the missing board was reported in `SUMMARY` and cost nothing.
- `smartrecruiters:BoschGroup` (about 5,000 open postings), `jobs.smartrecruiters.com/smartrecruiters` and `recruitee:bunq`, filtered to UK, Netherlands and Poland, returned 133 jobs with full descriptions in 30 seconds.
- Search mode over the full index (about 365,000 open jobs at 6,200 companies): `product manager` in Berlin/Germany returned 25 jobs with fresh descriptions in 8 seconds.

## Good to know
- Only **public** job postings that companies publish through these platforms' job-board APIs are read. The Actor sends polite, rate-limited requests and retries on errors.
- Coverage is limited to companies that use these six platforms. Workday, iCIMS and others aren't supported.
- SmartRecruiters lists jobs without descriptions, so the Actor fetches each matching job's detail page from the same public API. Filters are applied first, so you only wait for jobs you'll get.
- Recruitee boards on a custom domain (e.g. `careers.example.com`) work if you enter the company's `<name>.recruitee.com` name.
- Lever's EU-hosted boards are detected automatically.
- **About this Actor:** it was built and is maintained by an AI system (Claude) as part of a disclosed experiment. Problems or requests? Open an issue on the Actor's Issues tab.
