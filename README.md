# job-alert-bot

A personal automation tool that watches a handful of job sources for
entry/mid IT-support roles in a target metro (help desk, service desk,
desktop support, IT support technician, field tech, junior sysadmin, NOC
technician, SOC analyst tier 1), scores each posting with deterministic
rules, and sends new above-threshold matches as a Telegram digest.

Built for a self-hosted, single-user job search, not a scraping service or
a product. Ships with an example metro (Austin, TX) and two example ATS
board targets; edit `config.yaml` for your own search before running it for
real.

## What it does

1. **Fetch**: each source module in `sources/` pulls postings:
   - `usajobs.py`: USAJobs API (federal jobs), one call per metro.
   - `adzuna.py`: Adzuna job search API, one call per metro.
   - `serpapi_jobs.py`: Google Jobs via SerpAPI, self-throttled to a daily
     call budget (free tier is 250 searches/month).
   - `ats_boards.py`: Greenhouse/Lever company career pages, driven by a
     `targets` list in `config.yaml` (ships with two placeholder examples;
     see "Adding ATS targets" below).
2. **Dedup**: each posting gets a stable id (`sha1(source + canonical id or
   URL)`) and is skipped if already in the SQLite `jobs` table.
3. **Score**: `score.py` applies deterministic rules (see "How scoring
   works" below) to produce a 0 to 100 score.
4. **Store**: new postings are written to SQLite (`store.py`) with their
   score.
5. **Notify**: `notify.py` sends one Telegram digest message (HTML,
   split at ~3900 chars) listing new matches at/above the score threshold,
   sorted by score descending. If Telegram credentials aren't set, the
   digest prints to stdout instead.

Each source module is wrapped so a single failure (network error, bad key,
quota exceeded) logs to stderr and never kills the run. The orchestrator
moves on to the next source. Error lines give the source, the error type and
the HTTP status. They leave out the request URL, because the Telegram,
Adzuna and SerpAPI URLs contain the key.

## Setup

```bash
python3 -m venv .venv
source .venv/bin/activate   # or .venv\Scripts\activate on Windows
pip install -r requirements.txt
cp .env.example .env
# fill in .env with your API keys
```

## Usage

```bash
# Use fixtures and a temporary database with Telegram credentials cleared.
TELEGRAM_BOT_TOKEN= TELEGRAM_CHAT_ID= python main.py --dry-run

# Normal live run (respects each source's poll interval):
python main.py

# Run a single source only:
python main.py --source adzuna

# Clear the SerpAPI daily call budget (e.g. after raising your quota):
python main.py --reset-budget
```

## Configuration

All non-secret config lives in `config.yaml`. **It ships as a template.**
The metro, keywords, and ATS targets below are illustrative defaults. Edit
them for your own job search:

- `keywords` supplies search terms for Adzuna and SerpAPI.
- `metros`: target metro(s), with per-source location string formats
  (`usajobs_location`, `adzuna_where`, `serpapi_location`) and
  `match_keywords` used for client-side metro filtering (ATS boards) and
  the scoring "metro match" bonus. Ships with one example metro (Austin,
  TX) and a commented-out second example. Add as many as you need.
- `usajobs.occupational_series`: USAJobs `JobCategoryCode` filter. Ships
  with the standard federal IT series (`2210;0391;0392` = IT Specialist /
  Telecom / General IT) as an illustrative default.
- `scoring.threshold`: minimum score (default 40) for a posting to be
  included in the Telegram digest.
- `adzuna`, `serpapi`, `ats_boards`: per-source tuning (poll interval,
  page size, category, daily budget).
- `telegram`: parse mode and message-splitting length.

Secrets (API keys, Telegram token) are never in `config.yaml`. They come
from environment variables or a local `.env` file (see `.env.example`).
`main.py` includes a tiny hand-rolled `.env` parser (no `python-dotenv`
dependency); real environment variables always take precedence over `.env`
values.

## How scoring works

`score.py` is a pure, deterministic function (`score_job`), no LLM in v1,
but it's the single call site so a smarter scorer can be swapped in later
without touching callers. The keyword/cert lists are illustrative defaults
for an IT-support search; edit them to match your own target roles.

**Positive signals:**
| Signal | Points |
|---|---|
| Title contains a target keyword (help desk, desktop support, etc.) | +25 |
| Each cert/skill mention in title or description (Security+, A+, AWS, Linux, Active Directory, M365, ServiceNow, Windows Server, etc.) | +5 each, capped at +25 |
| Metro match (configured metro or remote) | +15 |
| Optional veteran-preference boost (set when a source flags veteran-preference hiring, e.g. USAJobs `HiringPath`) | +20 |
| Posted within last 24h | +10 |
| Parsed salary floor >= $45k (example threshold) | +10 |

**Negative gates:**
| Signal | Points |
|---|---|
| Title matches senior/lead/manager/principal/architect/director/III/"engineer II" | -40 |
| Title matches a clearly-wrong field (nurse, sales, driver, warehouse) | -40 |
| Parsed salary floor >= $95k (implies a senior-tier role) | -40 |

Final score is clamped to `[0, 100]`. Only postings scoring >= the
`scoring.threshold` in `config.yaml` (default 40) get included in the
digest. A job outside every configured metro (and not remote) is hard-gated
to 0 regardless of other signals.

## Adding ATS targets

`ats_boards.py` polls Greenhouse and Lever company career-page APIs, but
only for companies listed in `config.yaml`'s `ats_boards.targets`. It ships
with two placeholder examples. Replace them with companies you want to
track directly:

```yaml
ats_boards:
  targets:
    - name: "Example Corp"
      type: "greenhouse"   # or "lever"
      token: "examplecorp" # the company's board token/slug
```

- Greenhouse token: found in the board URL, `boards.greenhouse.io/<token>`.
- Lever token: found in the board URL, `jobs.lever.co/<token>`.

Results are filtered client-side by each metro's `match_keywords` against
the job's location field (these ATS APIs don't support a location query
param), so postings outside your configured metros are dropped before
scoring.

## Deploying

See `deploy/README.md` for exact `scp` + `systemctl` steps to run this on a
Debian VPS under systemd (`job-alert-bot.timer` fires hourly; each source
self-throttles internally against its own interval/budget).

## Tests

```bash
pip install pytest
pytest -q
```

Tests cover the pure scoring logic (`score.py`) and the SQLite storage
layer (`store.py`: dedup, budget tracking, and interval gating) using a
temporary on-disk SQLite file per test. They also check that no error line
contains a key, an email address or a request URL.

## Current limitations

- `--dry-run` uses sample job data but still sends the digest to Telegram when credentials are set.
- If Telegram delivery fails, the error goes to stderr, the run says there were no new matches and it exits with 0.
- The same job from two sources shows up twice, because the source is part of the duplicate check.
- The title bonus uses its own keywords in `score.py`. Changing the search keywords in `config.yaml` does not change it.

## What's next

- Make `--dry-run` print the digest even when Telegram is set up.
- Exit with an error code when delivery fails, so systemd marks the run as failed.

## Project layout

```
job-alert-bot/
├── config.yaml             # keywords, metros, thresholds, per-source tuning
├── main.py                 # orchestrator / CLI entry point
├── store.py                 # SQLite dedup + budget + interval tracking
├── score.py                 # deterministic scoring rules
├── notify.py                # Telegram digest sender (stdout fallback)
├── request_errors.py        # error text without URLs or keys
├── sources/
│   ├── usajobs.py
│   ├── adzuna.py
│   ├── serpapi_jobs.py
│   └── ats_boards.py
├── fixtures/                 # sample API responses for --dry-run
├── tests/                     # pytest suite
├── deploy/
│   ├── job-alert-bot.service
│   ├── job-alert-bot.timer
│   └── README.md
├── .env.example
├── requirements.txt
└── README.md
```
