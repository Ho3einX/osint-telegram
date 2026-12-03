# TELEINT

TELEINT is a modular, evidence-first Telegram OSINT framework written in Python. You give it a public Telegram username, a t.me link or a numeric ID. It queries public sources and the APIs you configure, correlates what they return, and writes an offline HTML report. Every value in the report carries its source, its URL, the collection time, a confidence score and a verification status.

It runs locally or entirely inside GitHub Actions, so you can start an investigation from the Actions tab without installing Python.

> TELEINT collects public data only. Read [Security and limitations](#security-and-limitations) before you use it.

## Contents

1. [Features](#features)
2. [Architecture](#architecture)
3. [Installation](#installation)
4. [GitHub Actions setup](#github-actions-setup)
5. [API configuration](#api-configuration)
6. [FunStat integration](#funstat-integration)
7. [Google API configuration](#google-api-configuration)
8. [Usage examples](#usage-examples)
9. [Plugin development guide](#plugin-development-guide)
10. [Database configuration](#database-configuration)
11. [Discovery engine](#discovery-engine)
12. [Security and limitations](#security-and-limitations)
13. [Dashboard screenshots](#dashboard-screenshots)
14. [Testing](#testing)
15. [Roadmap](#roadmap)

## Features

| Module | What it does | Sources |
|--------|--------------|---------|
| A. `telegram_user` | Resolves the target and collects public profile metadata: username, numeric ID, display name, bio, photo, entity type, subscriber or member counts, visible status class, flags | t.me preview pages (keyless), Telethon with your own session, Bot API `getChat` for channels and supergroups, FunStat |
| B. `username_intel` | Normalization, a comparison skeleton, variation generation, t.me checks of the variations, presence checks on other sites, FunStat username history, evidence-based cross-platform correlation | t.me, Sherlock and WhatsMyName site manifests (fetched as data), GitHub, FunStat |
| C. `public_groups` | Public groups and channels linked to the target. Each is labelled `is_target`, `observed_membership`, `public_association` or `search_match` | t.me, FunStat (membership lookups are opt-in), web search |
| D. `public_messages` | Public channel posts. Keyword and mention search, date filtering, an inverted index, URL, hashtag and mention extraction, media metadata, near-duplicate detection, ranking | `t.me/s/<channel>`, Telethon for public channels, FunStat (opt-in) |
| E. `profile_monitor` | Snapshots of explicitly enrolled targets, with a TTL. Changes TELEINT observed itself are kept apart from third-party history | TELEINT snapshots, FunStat name and username history |
| F. `digital_footprint` | Public web references and GitHub presence. Every result keeps its source URL and collection time | Google CSE, SearXNG, GitHub REST |
| Search layer | Query templates, pagination, URL canonicalization, deduplication, relevance scoring | shared by modules C and F |
| Correlation | Entity resolution, corroboration across sources, contradiction detection, username and URL correlation, timeline, source reliability, confidence | all modules |
| Discovery engine | Continuous discovery of tools and APIs, spec parsing, compatibility scoring, a catalog, adapter scaffolds that stay disabled until reviewed | GitHub REST, Google CSE, SearXNG |

### Verification statuses

| Status | Meaning |
|--------|---------|
| **Confirmed** | Telegram itself returned the value (t.me page, MTProto, Bot API), or TELEINT checked a source and the value does not exist |
| **Observed** | A third-party dataset (labelled, for example, `Observed (FunStat)`) or a TELEINT snapshot recorded the value. It was not re-verified at the platform |
| **Probable** | Several independent pieces of evidence agree, for example a GitHub profile that links back to the t.me address. This is never platform confirmation |
| **Unverified** | A search hit or a name match only |
| **Unavailable** | The source was not queried. Missing credentials appear as `Unavailable – no credentials (...)`. This never means the data does not exist |

The report keeps **Unavailable (not collected)** separate from **Checked: does not exist** (`absent: true`).

## Architecture

```mermaid
flowchart LR
    U[Operator / GitHub Actions inputs] --> V[security.validation<br/>target, phone refusal,<br/>authorization ack]
    V --> O[core.orchestrator]
    O --> A[(storage<br/>SQLite / PostgreSQL<br/>Alembic, audit log)]
    O --> E[core.engine<br/>stages, concurrency,<br/>timeouts, isolation]
    E -->|stage 0| M1[A telegram_user]
    E -->|stage 1| M2[B username_intel]
    E --> M3[C public_groups]
    E --> M4[D public_messages]
    E --> M5[E profile_monitor]
    E --> M6[F digital_footprint]
    E --> P[entry-point plugins]
    M1 & M2 & M3 & M4 & M5 & M6 & P --> I[integrations.http<br/>retry, backoff, rate limit,<br/>cache, health, call log]
    I --> S1[t.me previews] & S2[Telethon] & S3[Bot API] & S4[FunStat] & S5[Google CSE] & S6[SearXNG] & S7[GitHub] & S8[Site manifests]
    E --> C[intelligence.correlation<br/>entities, corroboration,<br/>contradictions, timeline]
    C --> R[reporting.html_generator<br/>offline single-file dashboard]
    R --> X[HTML + JSON report<br/>Actions artifact]
```

```
teleint/
  core/          config, models (Finding, Status), registry (plugins), engine, orchestrator, events, context
  modules/       telegram_user, username_intel, public_groups, public_messages, profile_monitor,
                 digital_footprint, search_engine (shared search layer)
  integrations/  http (shared service layer), funstat, telegram (tme, telethon_client, botapi),
                 google (cse), websearch (searxng), github, sites (manifest checker), factory
  intelligence/  correlation, entity_resolution, confidence, timeline, evidence (guardrails)
  storage/       database, models, cache (memory, SQL, Redis), migrations (Alembic)
  reporting/     html_generator, templates/dashboard.html, assets/dashboard.{css,js}, demo
  security/      secrets (masking, ::add-mask::), redaction, validation
  discovery/     engine, spec_parser, scoring, catalog, generator, generic_adapter, report, seeds.yaml
  plugins/       example_plugin
  utils/         logging (structured JSON, redacted), retry, rate_limiter
docs/research.md, docs/specs/funstat-openapi.json
.github/workflows/  telegram_osint.yml, discovery.yml, ci.yml
```

Design choices:

* **Stages.** `telegram_user` runs first (stage 0) and publishes the resolved identity. All other modules run concurrently in stage 1. Each module has its own timeout, and one module failing never stops another.
* **Shared HTTP layer.** Every integration subclasses `HttpService`. It adds exponential backoff with jitter (retries on 429, 5xx and network errors, never on 401 or 403), honours `Retry-After`, applies a token-bucket limiter per source, caches GETs (memory, SQL or Redis), keeps health statistics and records every call for the report.
* **Guardrails in code.** A cross-platform finding can never be `Confirmed` (`intelligence/evidence.py`). Phone-number targets are refused (`security/validation.py`). Redaction runs on logs and on the final report.

## Installation

Requires Python 3.12 or later.

```bash
git clone https://github.com/Ho3einX/osint-telegram.git
cd osint-telegram
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
pip install -e ".[telethon]"
pip install -e ".[postgres,redis]"
teleint db upgrade
teleint plugins
```

The `telethon` extra is only needed for MTProto lookups. The `postgres` and `redis` extras are only needed for larger deployments.

## GitHub Actions setup

1. Fork or clone this repository. Consider keeping your copy **private** (see the artifact warning below).
2. Optional: add credentials under *Settings → Secrets and variables → Actions*:

   | Secret | Used for |
   |--------|----------|
   | `TELEINT_FUNSTAT_TOKEN` | FunStat bearer token |
   | `TELEINT_GOOGLE_API_KEY`, `TELEINT_GOOGLE_CX` | Google Custom Search JSON API (existing customers only, until 2027-01-01) |
   | `TELEINT_SEARXNG_URL` | SearXNG instance with `format=json` enabled |
   | `TELEINT_TELEGRAM_BOT_TOKEN` | Bot API `getChat` on public channels |
   | `TELEINT_TELEGRAM_API_ID`, `TELEINT_TELEGRAM_API_HASH`, `TELEINT_TELEGRAM_SESSION` | Telethon `StringSession` for your own account |

3. Open **Actions → Telegram OSINT Investigation → Run workflow**.
4. Enter the target and tick **authorization**. Then choose the modules (empty means the default set), the depth (`quick`, `standard` or `deep`), and optionally channels, keywords, `funstat_sensitive` and `monitor`.
5. When the run finishes, download the `teleint-report-<run id>` artifact. It holds the HTML dashboard, the JSON report and the audit log.

How the workflow handles secrets:

* The first step reads the target and any per-run credential inputs from the event payload with `jq` and issues `::add-mask::` for each value **before** anything else runs. The values are never interpolated into a script.
* Repository secrets are used when a per-run input is empty. Inside Python, `SecretStore.emit_github_masks()` masks every configured secret again, and every log line and the final report pass through the redactor.
* Without a ticked authorization box, the run fails before TELEINT is installed.
* Report artifacts use `retention-days: 3`. Discovery reports use `14`.

> **Warning: artifacts on public repositories.** On a public repository, any user with read access, which means everyone, can download Actions artifacts until they expire. This repository is **public** (checked through the GitHub API on 2026-12-03). Run investigations from a private fork. On a public repository, treat every report as published. Per-run credential inputs are masked in logs, but repository secrets are the safer channel.

## API configuration

All configuration comes from environment variables. In Actions these are mapped from secrets.

| Variable | Default | Purpose |
|----------|---------|---------|
| `TELEINT_DATABASE_URL` | `sqlite:///teleint.sqlite` | SQLAlchemy URL. `postgres://` is rewritten to `postgresql+psycopg://` |
| `TELEINT_REDIS_URL` | unset | Enables the Redis cache backend |
| `TELEINT_CACHE_BACKEND` | `sqlite` (`redis` when a Redis URL is set) | `memory`, `sqlite` or `redis` |
| `TELEINT_CACHE_TTL` | `3600` | Seconds |
| `TELEINT_RETENTION_DAYS` | `30` | Investigation retention |
| `TELEINT_MONITOR_TTL_DAYS` | `30` | Monitoring enrolment and snapshot retention |
| `TELEINT_HTTP_TIMEOUT`, `TELEINT_HTTP_RETRIES`, `TELEINT_MAX_CONCURRENCY` | `20`, `4`, `8` | HTTP behaviour |
| `TELEINT_MODULE_TIMEOUT` | `180` | Per-module timeout in seconds |
| `TELEINT_FUNSTAT_*` | see below | FunStat |
| `TELEINT_GITHUB_TOKEN` | unset | Raises GitHub search limits and enables code search and GraphQL |
| `TELEINT_OUTPUT_DIR` | `reports` | Report directory |

`teleint health` shows which integrations are configured. `teleint health --live` also probes the FunStat spec and the GitHub rate limit.

## FunStat integration

Findings from the analysis of `https://funstatbot.info/swagger/index.html`, read 2026-12-03 (full details in `docs/research.md`):

* The real spec is at `https://funstatbot.info/swagger/v1/swagger.json` (OpenAPI 3.0.4, "funstat API v1.0.1.0"). A copy is stored in `teleint/integrations/funstat/openapi.json`.
* Authentication: HTTP bearer (JWT) under the `api_user` policy on every operation. A call without a token returns `401` (`application/problem+json`). The spec does not say how to obtain a token, so you supply your own.
* Billing: costs are written in each operation summary, and every answer reports `tech.request_cost` and `tech.current_ballance`. `reputation`, `stats_min`, `groups_count` and `messages_count` are labelled FREE. `info.description` lists 19 "free id" values without explaining them. The spec documents no rate limits and no 429 response.
* Documented errors: `401`, `403`, and `500` with an `AppProblem` body.

The adapter (`FunStatClient`) is asynchronous. It uses only documented paths (a test checks this against the stored spec), retries with backoff, never retries a 401, caches responses, limits its own request rate, tracks credits against a per-run budget (`TELEINT_FUNSTAT_MAX_COST`, default 25), and offers a health check that detects added or removed paths in the live spec.

| Variable | Purpose |
|----------|---------|
| `TELEINT_FUNSTAT_TOKEN` | Bearer token |
| `TELEINT_FUNSTAT_SENSITIVE=1` or `--funstat-sensitive` | Opt in to `users/{id}/groups` and `users/{id}/messages` |
| `TELEINT_FUNSTAT_MAX_COST` | Credit budget per run |
| `TELEINT_FUNSTAT_RATE` | Requests per second (default 2) |

FunStat exposes per-user group membership and message history. TELEINT therefore:

* makes both lookups opt-in;
* labels every membership claim `Observed (FunStat)`, never `Confirmed`;
* drops messages and groups flagged `isPrivate`;
* discards `birth_day`, `birth_month` and `birth_year`;
* does not integrate `groups/{id}/members`, `groups/common_groups`, `users/{id}/common_groups_stat`, `users/{id}/gifts_relation`, `users/{id}/stickers` or `users/name_usage` (bulk third-party harvesting and social-graph mapping).

## Google API configuration

Google's overview page (last updated 2026-11-19) says the **Custom Search JSON API is closed to new customers, and existing customers must migrate by January 1, 2027**. The free quota is 100 queries a day, then $5 per 1000 queries up to 10,000 a day. Each request returns at most 10 results, and `start + num` cannot exceed 100.

* If you have an existing key and engine ID, set `TELEINT_GOOGLE_API_KEY` and `TELEINT_GOOGLE_CX`. TELEINT uses `customsearch.googleapis.com/customsearch/v1` with pagination. From 2027-01-01 the adapter reports itself as `Unavailable` (sunset).
* Vendor-neutral alternative: set `TELEINT_SEARXNG_URL` to a SearXNG instance you control, with `json` enabled under `search.formats`.
* TELEINT never scrapes Google result pages.

Query templates live in `teleint/modules/search_engine/service.py`: `"t.me/<u>"`, `"@<u>"`, `site:t.me "<u>"`, the exact username, channel indexes (tgstat, telemetr, tlgrm), group-link discovery, profile references, the numeric ID and exact phrases. Which templates run depends on the depth.

## Usage examples

```bash
teleint investigate @some_public_channel --authorized yes --depth quick
teleint investigate some_user --authorized yes --modules telegram_user,username_intel,digital_footprint
teleint investigate some_user --authorized yes --depth deep --channels chan_a,chan_b --keywords "release,launch" \
    --date-from 2026-01-01 --date-to 2026-12-01
teleint investigate 100000000001 --authorized yes --modules all

teleint monitor add some_user --authorized yes --reason "own account" --ttl-days 14
teleint monitor run
teleint monitor list
teleint monitor remove some_user
teleint delete some_user --reports-dir reports
teleint purge
teleint audit --limit 50
teleint demo-report --output reports/demo
```

Each investigation writes `reports/teleint-<target>-<id>.html` and a `.json` file with the same content.

## Plugin development guide

A plugin is a class that subclasses `BasePlugin` and declares a `PluginMeta`:

```python
from teleint.core.models import Category, Status
from teleint.core.registry import BasePlugin, PluginMeta
from teleint.modules._common import finding, identity


class MySourcePlugin(BasePlugin):
    meta = PluginMeta(
        name="my_source",
        version="1.0.0",
        description="What it collects and from where",
        dependencies=["some_python_module"],
        config_schema={"type": "object", "properties": {"limit": {"type": "integer", "default": 10}}},
        investigation_types=["username"],
        default_enabled=False,
    )

    async def run(self, ctx):
        ident = identity(ctx)
        return [finding("my_source", Category.FOOTPRINT, "example", ident.get("username"), "my_source",
                        Status.UNVERIFIED, "https://example.org/ref")]
```

Register it in your package's `pyproject.toml`:

```toml
[project.entry-points."teleint.plugins"]
my_source = "my_package.plugin:MySourcePlugin"
```

Each `PluginMeta` field has a role:

* `name` and `version` identify the plugin.
* `description` documents it.
* `dependencies` lists importable modules. If one is missing, the engine skips the plugin and says why.
* `config_schema` is a JSON-schema subset (type, required, enum, minimum, maximum, default, additionalProperties) that is validated when the plugin is built.
* `investigation_types` is `username` and/or `numeric_id`.
* `output_schema` defaults to the `Finding` schema.
* `stage` sets the execution order. `run` is the execution method.

Plugins reach every integration through `ctx.integrations`, so they inherit retry, rate limiting and caching. `teleint/plugins/example_plugin.py` is a complete example, registered as `example_keywords`.

## Database configuration

* SQLite is the default. It is used with WAL mode and foreign keys, and suits single runs and GitHub Actions.
* For PostgreSQL, set `TELEINT_DATABASE_URL=postgresql://user:pass@host/db` and install the `postgres` extra.
* Redis is optional and shares the cache across workers (`TELEINT_REDIS_URL`).
* Migrations: `teleint db upgrade` applies Alembic revisions from `teleint/storage/migrations/versions`. The orchestrator runs this automatically, and a test checks that the models match the migrations.
* Tables: `investigations`, `findings`, `audit_log`, `monitored_targets`, `profile_snapshots`, `cache_entries`, `discovered_resources`, `discovery_runs`.

## Discovery engine

`teleint discovery run` performs the following steps:

1. Seeds the catalog with known resources (`teleint/discovery/seeds.yaml`).
2. Runs every GitHub query with pagination and reads READMEs for the top Telegram repositories.
3. Runs the web queries through the configured search APIs.
4. Locates and parses specs for API resources: Swagger UI pages (including `configObject.urls` in `index.js`), OpenAPI 3 and Swagger 2 in JSON or YAML, Postman v2, and common spec paths.
5. Scores each resource on ten weighted criteria: Telegram relevance, feature coverage, API availability, documentation quality, free tier, reliability, maintenance, performance, integration complexity and license compatibility.
6. Applies guardrails. Resources whose text or endpoints mention phone, leak, breach, password, deanon, geolocation, nearby, spy, stalk or credential are marked `blocked`.
7. Records changes: new endpoints, removed (deprecated) endpoints, spec digest changes, archived repositories.
8. Writes `discovery-report.md` and `discovery-report.json`.

`teleint discovery generate <key>` creates `generated_adapters/<name>/` from a resource's spec. It contains `adapter.yaml` with `enabled: false`, `reviewed: false`, a review checklist and blocked operations, plus `client.py`, `README.md` and a contract test. `OpenApiAdapter` refuses every call until a human sets both flags. Only configuration and spec documents are parsed (`json`, `yaml.safe_load`), and **code from third-party repositories is never executed**. `teleint discovery review <key> --approve|--reject` records the decision in the catalog and the audit log.

The `TELEINT Discovery` workflow runs every Monday at 04:17 UTC and on demand. It keeps the catalog between runs with `actions/cache`, so it can detect changes, and uploads the report.

## Security and limitations

These rules are enforced in code and are mandatory for every use:

* **Public data only.** TELEINT reads only what Telegram and other sources publish, plus data the operator is authorized to access with their own credentials.
* **Excluded:** phone-number lookups (refused at input validation), leaked or breach databases, stolen credentials, private chats, and any bypass of authentication or access controls. The Telethon adapter resolves only public usernames and reads only public channels.
* **No identity inference.** TELEINT never infers a real-world identity. A cross-platform match stays `Unverified`, or becomes `Probable` only when independent evidence is listed. The guardrail in `intelligence/evidence.py` downgrades any attempt to mark such a match `Confirmed`. A shared username or display name is never treated as the same person. A search co-occurrence is never treated as group membership.
* **Monitoring by consent.** Profile monitoring runs only for targets explicitly submitted with `teleint monitor add` or the workflow's `monitor` input. Enrolments and snapshots expire after a retention TTL. `teleint delete <target>` erases every stored record about a target, and `teleint purge` applies TTLs.
* **Authorization and audit.** Every investigation requires an operator authorization acknowledgement (`--authorized yes`, or the workflow's `authorization` box). Every start, finish, enrolment, deletion and discovery decision is written to the audit log. Deleting a target also redacts it from the audit log.
* **Secrets.** Secrets are masked with `::add-mask::` in Actions, redacted from structured logs and reports, never stored in the database in plain text (cache keys are hashed), and never committed.
* **Artifacts.** Report artifacts are kept for 3 days. **On a public repository, Actions artifacts can be downloaded by anyone with read access to the repository**, which means everyone. This repository is public, so run investigations from a private fork.
* **Terms and laws.** Respect source terms, rate limits and applicable law. Telegram's API Terms of Service (section 1.5) prohibit using Telegram data to train or develop AI or ML models. FunStat is a third-party service with its own terms and billing.
* **Mass targeting.** TELEINT takes one target per run. Do not use it for mass targeting or harassment.
* **Limits of public data.** A numeric ID cannot be resolved without a Telethon session or FunStat. t.me previews show only what an entity publishes. Telegram may change its preview markup without notice. The Google Custom Search JSON API stops on 2027-01-01.

## Dashboard screenshots

No screenshots are included in this version. A sample report built from clearly labelled **synthetic demo data** can be rendered with `teleint demo-report`. It shows a white "SYNTHETIC DEMO DATA" banner, fictional `teleint_demo_` usernames and only `example.com` and `example.org` domains. Playwright and Chromium headless shell were installed in the build environment, but Chromium could not start there because system libraries were missing (`libatk-1.0.so.0`, `libXcomposite.so.1`, `libXdamage.so.1`, `libatspi.so.0`), and they could not be installed without root. The dashboard was instead checked by executing it in jsdom: all 12 sections render, the browser reports no script errors, and the page loads no external scripts or stylesheets. To capture screenshots yourself:

```bash
teleint demo-report --output reports/demo
pip install playwright && playwright install --with-deps chromium
python -c "import asyncio,glob;from playwright.async_api import async_playwright as p
async def m():
  async with p() as pw:
    b=await pw.chromium.launch();pg=await b.new_page(viewport={'width':1400,'height':900})
    await pg.goto('file://'+__import__('os').path.abspath(glob.glob('reports/demo/*.html')[0]))
    await pg.screenshot(path='docs/dashboard.png',full_page=True);await b.close()
asyncio.run(m())"
```

The dashboard has 12 sections: Investigation Overview, Telegram User Profile, Username Intelligence, Public Groups and Channels, Public Message Discoveries, Profile Change Timeline, Public Digital Footprint, External API Results, Related Public Accounts, Intelligence Correlations, Source References, Investigation Logs. It is a single dark (black, white and blue) HTML file with inline SVG charts, searchable and sortable tables, expandable evidence and a strict Content-Security-Policy. It needs no network access except to display profile photos hosted on Telegram's CDN.

## Testing

```bash
ruff check teleint tests
pytest -q
```

Tests use mocked HTTP (`respx`) with synthetic fixtures only. A test fails the build if any Python file contains a `#` comment.

## Roadmap

* Telethon `channels.SearchPosts` for hashtag search across public channels.
* Optional Kurigram backend as an MTProto alternative.
* Discovery: GraphQL batch metadata, dependency analysis of candidate repositories, automatic re-scoring of active integrations.
* A persisted monitoring schedule for Actions (encrypted snapshot cache).
* A second web-search backend to replace Google CSE after its 2027-01-01 shutdown.
* Screenshots in the documentation, rendered in CI.

## License

MIT. Third-party data sources keep their own licenses and terms. The Sherlock manifest is MIT. The WhatsMyName dataset is CC BY-SA 4.0.
