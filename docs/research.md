# TELEINT Research Report (Phase 1 and Phase 2)

Research date: 2026-12-03. Every figure below was read from the cited source on that date.
Star counts, push dates and licenses come from the GitHub REST API (`GET /repos/{owner}/{repo}`)
and the repository search API (`GET /search/repositories`).

Scope of the GitHub survey: 24 search queries (for example `telegram osint`, `telegram username`,
`telegram channel analytics`, `telegram scraper`, `topic:telegram-osint`, `username enumeration`,
`social media osint`, `telethon`, `pyrogram`, `telegram mtproto`, `tgstat`, `telegram crawler`,
`telegram metadata`, `osint framework`, `telegram directory`), 40 results per query sorted by stars,
830 unique repositories screened, around 400 of them Telegram related. The 34 repositories that matter
for integration decisions were then read individually (metadata plus README).

## 1. FunStat API (Phase 2)

| Item | Finding |
|------|---------|
| Swagger UI | `http://funstatbot.info/swagger/index.html` redirects to `https://funstatbot.info/swagger/index.html` |
| Real OpenAPI spec URL | `https://funstatbot.info/swagger/v1/swagger.json` (found in the `configObject.urls` of `/swagger/index.js`; `swagger-initializer.js` still holds the Petstore default and is not used) |
| Spec version | OpenAPI 3.0.4, title `funstat API v1.0.1.0 (build - 11/28/2026 10:44:58)` |
| Servers | none declared, so requests go to the same origin `https://funstatbot.info` |
| Authentication | HTTP bearer (`securitySchemes.Bearer`, `bearerFormat: JWT`), policy `api_user` on every operation |
| Unauthenticated check | `GET /api/v1/users/reputation?id=...` without a token returns `401` with `application/problem+json` and `www-authenticate: Bearer`; an invalid token returns `401` with `Bearer error="invalid_token"` (live check, keyless) |
| How to get a token | not documented in the spec. The landing page `https://funstatbot.info/` only links to Telegram bots. TELEINT therefore takes the token as user-supplied configuration (`TELEINT_FUNSTAT_TOKEN`) |
| Billing model | per-request credit cost written into each operation summary; every response carries `tech.request_cost`, `tech.current_ballance` and `tech.request_duration` |
| Free tier | four operations are labelled FREE: `users/reputation`, `users/{id}/stats_min`, `users/{id}/groups_count`, `users/{id}/messages_count`. The spec `info.description` lists 19 "free id" values (numeric Telegram IDs), presumably IDs that can be queried without charge; the spec does not explain this further |
| Rate limits | not documented anywhere in the spec (no headers, no 429 response declared). TELEINT applies its own client-side limiter |
| Errors | `401` and `403` (no body schema), `500` with `AppProblem` (`detail`, `instance`, `status`, `title`, `type`, `method`, `appVersion`, `dateTime`) |
| Envelope | `{success, tech:{request_cost, current_ballance, request_duration}, data}`; paged answers add `paging:{total,currentPage,pageSize,totalPages}` or a `*PagedNoCount` object (`total,data,isLastPage,pageSize,currentPage,totalPages,isSliding`) |

The landing page states: "All statistics are based on public Telegram groups messages - no any leaks here"
and "Bot DOES NOT STORE personal data - no phones, addresses, real names, IP".

### 1.1 Documented endpoints (all `GET`)

| Path | Parameters | Cost (from summary) | Response schema |
|------|-----------|---------------------|-----------------|
| `/api/v1/users/reputation` | `id` (query, int, optional) | FREE | not declared |
| `/api/v1/users/{id}/stats_min` | `id` (path) | FREE | `user_stats_min` |
| `/api/v1/users/{id}/stats` | `id` (path) | 1 | `user_stats` |
| `/api/v1/users/{id}/groups_count` | `id`, `onlyMsg` (bool, optional) | FREE | not declared |
| `/api/v1/users/{id}/messages_count` | `id` | FREE | not declared |
| `/api/v1/users/{id}/groups` | `id` | 5 | `usr_chat_inf[]` |
| `/api/v1/users/{id}/names` | `id` | 3 | `user_name_inf[]` |
| `/api/v1/users/{id}/usernames` | `id` | 3 | `user_name_inf[]` |
| `/api/v1/users/{id}/messages` | `id`, `group_id`, `text_contains`, `media_code`, `page`*, `pageSize`* | 10 when the user has more than 100 messages | `UserMsg[]` paged |
| `/api/v1/users/{id}/stickers` | `id` | 1 if anything is found | `sticker_inf[]` |
| `/api/v1/users/{id}/common_groups_stat` | `id` | 5 | `ucommon_group_inf[]` |
| `/api/v1/users/{id}/gifts_relation` | `id`, `page`*, `pageSize`* | 5 when more than 5 relations | `gift_relations_inf[]` |
| `/api/v1/users/basic_info_by_id` | `id` (array) | 0.10 per user found | `resolved_user[]` |
| `/api/v1/users/resolve_username` | `name` (array) | 0.10 per user found | `resolved_user[]` |
| `/api/v1/users/username_usage` | `username`* | 0.1 | `username_usage_model` |
| `/api/v1/users/name_usage` | `name`*, `page`*, `pageSize`* | no cost stated | `UserResultPagedNoCount` |
| `/api/v1/groups/{id}` | `id` | 0.01 | `chat_inf_ext[]` |
| `/api/v1/groups/{id}/members` | `id` | 15 | `group_member[]` |
| `/api/v1/groups/common_groups` | `id` (array) | 0.5 | `chat_inf_ext[]` |
| `/api/v1/text/search` | `input`*, `page`*, `pageSize`* | 0.1 | `who_wrote_text` paged |

`*` marks required parameters. The full spec is stored verbatim in `docs/specs/funstat-openapi.json`.

### 1.2 Integration decision

FunStat exposes per-user group memberships (`users/{id}/groups`) and per-user message history
(`users/{id}/messages`, `text/search`). TELEINT integrates only documented operations, and splits them:

* Default set (identity and aggregate statistics): `resolve_username`, `basic_info_by_id`, `stats_min`,
  `stats`, `reputation`, `groups_count`, `messages_count`, `names`, `usernames`, `username_usage`, `groups/{id}`.
* Opt-in set (`TELEINT_FUNSTAT_SENSITIVE=1` and the `funstat_sensitive` workflow input): `users/{id}/groups`
  and `users/{id}/messages`. Group membership claims from it are labelled `Observed (FunStat)`, never
  `Confirmed`. Messages whose group carries `isPrivate: true` are dropped.
* Not integrated: `groups/{id}/members` (bulk harvesting of third parties), `users/{id}/common_groups_stat`,
  `groups/common_groups` and `users/{id}/gifts_relation` (social-graph mapping of third parties),
  `users/{id}/stickers`, `users/name_usage`. Fields `birth_day`, `birth_month`, `birth_year` of
  `user_stats` are discarded during normalization.

## 2. Telegram access layers

| Layer | Source | Status | What TELEINT uses it for | Limits |
|-------|--------|--------|--------------------------|--------|
| t.me public preview pages | `https://t.me/<username>`, `https://t.me/s/<channel>` | live, keyless (checked: `t.me/telegram` shows title, `9 011 310 subscribers`, description; `t.me/s/telegram` returns 20 posts with `data-post`, views, `<time datetime>`, and a `?before=` cursor) | Public entity resolution, public channel posts | Only public usernames; user pages show name, bio and photo only; unknown usernames return a generic "Contact @x" page with `noindex` |
| Telethon | PyPI `Telethon` 1.46.0 (uploaded 2026-11-17), MIT. GitHub `LonamiWebs/Telethon` was archived 2026-02-21; README says "Moved to https://codeberg.org/Lonami/Telethon" (Codeberg repo active, updated 2026-12-01) | maintained | Resolve public usernames (`contacts.ResolveUsername`), full user and channel info, public channel message iteration with a user-supplied `StringSession` | MTProto flood waits; requires `api_id`/`api_hash` from my.telegram.org |
| Pyrogram | `pyrogram/pyrogram`, LGPL-3.0, archived 2024-12-24; last PyPI release 2.0.106 (2023-04-30) | unmaintained | not used | |
| Kurigram | `kurigram-org/kurigram`, LGPL-3.0, PyPI 2.2.28 (2026-11-27) | maintained Pyrogram fork | documented as an alternative backend | |
| Telegram Bot API | `https://core.telegram.org/bots/api` (Bot API 10.5, 2026-11-22) | maintained | `getChat` on `@channel` or `@supergroup` usernames | Bots cannot look up arbitrary users by username; broadcast limit 30 messages/s |
| TDLib | `tdlib/td`, BSL-1.0, active | maintained | not used (C++ build in CI is heavy) | |
| gotd/td (Go), mtcute (TS), gramjs (archived), MadelineProto (PHP), WTelegramClient (C#), grammers (Rust, archived) | GitHub | mixed | reference only | |

Telegram API Terms of Service (`https://core.telegram.org/api/terms`), section 1.5: data obtained from the
platform may not be used to train or develop AI or ML models. TELEINT does not do that, and the README states it.

## 3. Search APIs

| Service | Status (2026-12-03) | Limits | TELEINT use |
|---------|--------------------|--------|-------------|
| Google Custom Search JSON API (`https://developers.google.com/custom-search/v1/overview`, last updated 2026-11-19) | "closed to new customers"; existing customers "have until January 1, 2027 to transition" | 100 free queries/day, then $5 per 1000, up to 10k/day; 10 results per request (`num` 1..10), `start` pagination | Implemented as an adapter for existing keys only. After 2027-01-01 the adapter reports itself unavailable through its health check |
| Vertex AI Search / Agent Search | Google's named replacement, limited to 50 domains | paid | Not integrated (not a web search API) |
| SearXNG JSON API (`https://docs.searxng.org/dev/search_api.html`) | self-hosted metasearch, `format=json` must be enabled on the instance | instance defined | Implemented as the vendor-neutral web search fallback, using an operator-supplied instance URL |
| GitHub REST search (`https://docs.github.com/en/rest/search/search`) | live | search: 10 req/min unauthenticated, 30 req/min authenticated; code search requires authentication; 1000 results per query | Digital footprint (users, repos), discovery engine |
| GitHub GraphQL | live, requires a token | point based | Discovery engine (topic and README metadata in one call when a token is present) |

## 4. Username enumeration and cross-platform tools

| Tool | URL | License | Stars | Last push | Maintenance | Capabilities | Integration recommendation |
|------|-----|---------|-------|-----------|-------------|--------------|----------------------------|
| Sherlock | https://github.com/sherlock-project/sherlock | MIT | 120 560 | 2026-12-03 | active | Username presence on 482 sites; site manifest `sherlock_project/resources/data.json` with `errorType` (`status_code`, `message`, `response_url`), `regexCheck`, `url` | Integrated as data: TELEINT downloads the JSON manifest at runtime and evaluates it with its own async checker. No Sherlock code is executed |
| Maigret | https://github.com/soxoj/maigret | MIT | 41 538 | 2026-12-03 | active | Dossier by username across thousands of sites, 6 MB `maigret/resources/data.json` | Manifest format documented; supported as an optional external CLI through the discovery engine's review gate only |
| WhatsMyName | https://github.com/WebBreacher/WhatsMyName | CC BY-SA 4.0 data | 3 068 | 2026-11-09 | archived 2026-11-09 ("final dataset of 691 websites") | `wmn-data.json` with `uri_check`, `e_code`, `e_string`, `m_code`, `m_string` | Integrated as an alternative manifest format (frozen dataset) |
| social-analyzer | https://github.com/qeeqbox/social-analyzer | AGPL-3.0 | 24 656 | 2026-11-08 | active | Profile finding on 1000 sites with scoring | Not integrated: AGPL copyleft conflicts with MIT distribution |
| Blackbird | https://github.com/antoniaci/blackbird | none declared | 10 388 | 2026-11-03 | active | Username and email search | Not integrated: no license, and email search is out of scope |
| socialscan | https://github.com/iojw/socialscan | MPL-2.0 | 1 877 | 2026-10-28 | active | Accurate username availability on a small set of platforms | Candidate plugin; MPL file-level copyleft is compatible as a dependency |
| user-scanner | https://github.com/kaifcodec/user-scanner | MIT | 5 843 | 2026-11-25 | active | Email and username OSINT, MCP server | Discovery catalog only |
| Marple | https://github.com/soxoj/marple | MIT | 333 | 2026-11-26 | active | Collects profile links by username through search engines | Its approach (search engine queries with username-in-URL filtering) is reimplemented in TELEINT's footprint module |
| osint-namecheckers-list | https://github.com/soxoj/osint-namecheckers-list | MIT | 797 | 2026-11-21 | active | Curated list of name checkers | Seed list for the discovery engine |

## 5. Telegram OSINT tools

| Tool | URL | License | Stars | Last push | Maintenance | Capabilities | Recommendation |
|------|-----|---------|-------|-----------|-------------|--------------|----------------|
| Telepathy-Community | https://github.com/prose-intelligence-ltd/Telepathy-Community | MIT | 1 272 | 2026-08-13 | README says "not actively maintained"; source last changed 2024-07-12; default branch has a syntax error | Telethon based archiving of public chats, basic chat scan (title, participants, first post date) | Architecture reference only |
| tosint | https://github.com/drego85/tosint | GPL-3.0 | 884 | 2026-11-30 | active | Bot token analysis (getMe, getWebhookInfo, getMyCommands) and getChat metadata | Not integrated: analysing third-party bot tokens is outside a public-data scope |
| telegram-tracker | https://github.com/estebanpdl/telegram-tracker | Apache-2.0 | 386 | 2026-11-11 | active | Collects public channels via Telethon, builds message datasets and forward networks | Design reference for the public channel collector and forward-source extraction |
| maltego-telegram | https://github.com/vognik/maltego-telegram | GPL-3.0 | 603 | 2026-10-19 | active | Maltego transforms: sticker pack owners, similar channels, forward authors, message ID gaps | Reference; GPL code not reused. Message ID gap detection is reimplemented independently |
| TEx (Telegram Explorer) | https://github.com/guibacellar/TEx | Apache-2.0 | 372 | 2025-06-10 | slowing (beta) | Group sync, member scraping, listeners, reporting | Not integrated: member scraping and listeners exceed scope |
| tgspyder | https://github.com/Darksight-Analytics/tgspyder | MIT | 368 | 2025-12-14 | moderate | Members and messages from public and private groups, sticker creator inference | Not integrated: private group scraping and deanonymisation features |
| tgscan | https://github.com/tgscan/tgscan | GPL-3.0 | 710 | 2023-10-31 | stale | Channel and group search engine (Elasticsearch) | Catalog only |
| telegram-bot-dumper | https://github.com/soxoj/telegram-bot-dumper | MIT | 434 | 2026-11-23 | active | Dumps bot chats from a bot token | Not integrated (token abuse risk) |
| matkap | https://github.com/0x6rss/matkap | MIT | 1 053 | 2026-08-26 | active | Hunting malicious bots via leaked tokens | Not integrated |
| telegram-osint-lib | https://github.com/Postuf/telegram-osint-lib | MIT | 322 | 2024-03-16 | stale | PHP scenario based MTProto OSINT | Reference only |
| MarshalX/telegram-crawler | https://github.com/MarshalX/telegram-crawler | MIT | 369 | 2026-12-02 | active | Tracks changes to Telegram sites and apps | Useful as an upstream change signal for the t.me parser |
| sn0int | https://github.com/kpcyrd/sn0int | GPL-3.0 | 2 581 | 2026-09-20 | active | Semi-automatic OSINT framework with sandboxed modules | Plugin sandbox design reference |
| Awesome-Telegram-OSINT | https://github.com/ItIsMeCall911/Awesome-Telegram-OSINT | none | 2 967 | 2024-08-03 | stale | Curated list | Discovery seed |
| The-Osint-Toolbox/Telegram-OSINT | https://github.com/The-Osint-Toolbox/Telegram-OSINT | none | 2 107 | 2026-11-14 | active | Curated resources | Discovery seed |
| TGrpg/awesome-telegram | https://github.com/TGrpg/awesome-telegram | NOASSERTION | 2 212 | 2026-12-02 | active, daily updates | Directory of channels and groups | Discovery seed for public directories |
| Bot frameworks: python-telegram-bot | https://github.com/python-telegram-bot/python-telegram-bot | GPL-3.0 (LGPL in package) | 29 635 | 2026-12-02 | active | Bot API wrapper | Not needed; TELEINT calls the Bot API directly with httpx |
| aiogram | https://github.com/aiogram/aiogram | MIT | 5 958 | 2026-12-02 | active | Async Bot API framework | Not needed for the same reason |

Projects rejected on principle during screening (not integrated, not recommended): Geogramint
(nearby-user geolocation), CCTV (location tracking), TelegramOnlineSpy (online status logging),
member adders and member scrapers, phoneinfoga and other phone lookup tools, informer
("mass surveillance bot"), and any tool whose purpose is deanonymisation.

## 6. Integration recommendations (what TELEINT builds)

1. FunStat: async httpx adapter generated against the stored OpenAPI spec, bearer token, retries with
   exponential backoff on 5xx and network errors, no retry on 401/403, TTL cache, client-side rate limiter,
   credit-cost tracking from `tech.request_cost`, health check by probing a FREE endpoint.
2. Telegram: t.me preview parser (keyless, default), Telethon adapter (optional extra, user-supplied
   `StringSession`, public entities only), Bot API `getChat` adapter for public channels and supergroups.
3. Search: Google CSE adapter with a hard sunset date check, SearXNG adapter, GitHub REST adapter.
4. Username enumeration: Sherlock and WhatsMyName manifests evaluated by TELEINT's own checker.
5. Discovery engine: GitHub search plus web search, OpenAPI (JSON and YAML) and Postman v2 parsing,
   weighted compatibility scoring, discovery DB, scheduled workflow, and adapter scaffold generation
   that stays disabled until a human sets `reviewed: true`.
