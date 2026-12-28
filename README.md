# Egypt Hospitality jobs bot

A Telegram bot that collects hospitality jobs in Egypt (plus Egypt hospitality
news), publishes them to the Egypt Hospitality group and pushes them to
subscribers in the bot's DMs. Free tier only: GitHub Actions for the crawler,
Cloudflare Workers for the bot, no paid services anywhere.

- Bot: [@egypthospitality_bot](https://t.me/egypthospitality_bot)
- Group (the "channel"): `-1001950257452`, [@EgyptHospitality1](https://t.me/EgyptHospitality1)
- Owner/admin chat id: `464712728` (only this chat can run admin commands)
- Brand site: egypthospitality.org, contact connect@egypthospitality.org

## How it fits together

```
Cloudflare Worker cron (*/5 min)
        │  dispatches the workflow (GitHub's own scheduler never fired reliably)
        ▼
GitHub Actions: .github/workflows/bot.yml
        │  runs  python -m hospitality_jobs
        ▼
Python crawler (hospitality_jobs/)
        │  reads sources, writes data/items.json + data/state.json, commits them
        │  posts to the group and DMs subscribers directly through the Bot API
        ▼
Telegram

Telegram ──webhook──▶ Cloudflare Worker (worker/worker.js)
        │  /start, /settings, /links, /stop, /reset, admin commands
        │  subscriber records in KV, welcome packs, message log, reaction counts
        ▼
Cloudflare KV namespace SUBS
```

Two halves, two deployment paths:

- **Python half** (`hospitality_jobs/`): deployed by pushing to `main`. The
  workflow checks out the repo on every run, so a push is a deploy.
- **Worker half** (`worker/worker.js`): deployed through the Cloudflare API (see
  below). A push alone does **not** update the Worker.

## Where everything lives

| Thing | Where |
| --- | --- |
| Code | this repo, `main` branch |
| Crawler schedule | Cloudflare Worker cron `*/5 * * * *`, which calls the GitHub workflow dispatch API |
| Workflow | `.github/workflows/bot.yml` (`workflow_dispatch` only) |
| Queue + pacing counters | `data/items.json`, `data/state.json` (committed by the workflow after each run) |
| Content bank (candidate tips) | `data/content_bank.json` |
| Sources | `data/sources.json`, plus `hospitality_jobs/sources.py`, `brands.py`, `linkedin_jobs.py`, `telegram_jobs.py`, `news.py` |
| Subscribers | **Neon Postgres `aurelia-hub`, table `subs`** (the durable store), read through Cloudflare KV `b027bf00fc8f484088b2e9a928ee0cac` (`sub:<chat_id>`) in front of it, with `data/pending_subs.json` behind it for the case where both are unreachable |
| Admin switches | same KV: `admin:paused`, `admin:contact_block` |
| Message log | same KV, keys `log:<iso-ts>:<rand>`, 7-day TTL; read via `GET /log` |
| Reaction counts | same KV, keys `react:<chat>:<message>`; read via `GET /reactions?chat=<id>` |
| Welcome pack text | same KV: `welcome:job:1:<lang>`, `welcome:job:2:<lang>`, `welcome:close:<lang>`, `welcome:news:<lang>` (rewritten by the crawler every run) |
| Card template | `brand/card-template.html` + `brand/make_card.py` (fonts, logo, icons alongside) |
| Cloudflare account | `3e086536ba10cc440e2baa9311ab12a8` |
| Worker | `egypt-hospitality-bot` at https://egypt-hospitality-bot.ahmd-elbhnsy.workers.dev |

### Secrets

Set as Cloudflare Worker secrets (never in the repo):

| Name | What it is |
| --- | --- |
| `BOT_TOKEN` | Telegram bot token from BotFather |
| `WEBHOOK_SECRET` | `secret_token` on the Telegram webhook, checked on every update |
| `SHARED_SECRET` | the `x-bot-secret` header for `/subs`, `/welcome`, `/log`, `/reactions`, `/admin/state` |
| `GH_TOKEN` | classic GitHub PAT with `repo` + `workflow`, used to dispatch the crawler |

The Python side needs `BOT_TOKEN`, `CHANNEL_ID`, `ADMIN_CHAT_ID`, `WORKER_URL`,
`WORKER_SECRET` as repository secrets/environment (see `hospitality_jobs/bot.py`
`Config`). If you need the bot token, it comes from the user's vault, not from
this repo.

## Deploying

**Python half** (crawler, renderers, bot logic):

```bash
git add -A && git commit -m "..." && git push origin main
```

**Worker half** (commands, subscriber store, welcome packs):

```bash
curl -X PUT "https://api.cloudflare.com/client/v4/accounts/$ACC/workers/scripts/egypt-hospitality-bot" \
  -H "Authorization: Bearer $CF_TOKEN" \
  -F "metadata=@meta.json;type=application/json" \
  -F "worker.js=@worker/worker.js;type=application/javascript+module"
# then re-PUT each secret; a script upload drops them
for s in BOT_TOKEN WEBHOOK_SECRET SHARED_SECRET GH_TOKEN; do
  curl -X PUT "https://api.cloudflare.com/client/v4/accounts/$ACC/workers/scripts/egypt-hospitality-bot/secrets" \
    -H "Authorization: Bearer $CF_TOKEN" -H "content-type: application/json" \
    --data "{\"name\":\"$s\",\"text\":\"$VALUE\",\"type\":\"secret_text\"}"
done
```

`meta.json`:

```json
{"main_module":"worker.js","compatibility_date":"2026-12-01",
 "bindings":[{"type":"kv_namespace","name":"SUBS","namespace_id":"b027bf00fc8f484088b2e9a928ee0cac"}]}
```

**Webhook** (after deploying the Worker):

```bash
curl -X POST "https://api.telegram.org/bot$BOT_TOKEN/setWebhook" \
  -H 'content-type: application/json' \
  -d "{\"url\":\"https://egypt-hospitality-bot.ahmd-elbhnsy.workers.dev/\",
       \"secret_token\":\"$WEBHOOK_SECRET\",
       \"allowed_updates\":[\"message\",\"callback_query\",\"message_reaction\",\"message_reaction_count\"]}"
```

**Never** edit the Worker in the Cloudflare dashboard editor: it mangles Arabic
and emoji. Deploy from the file.

## Commands

Subscriber-facing (menu follows each subscriber's chosen language, set per chat
with `setMyCommands`; the bot-wide default is bilingual, Arabic first):

| Command | What it does |
| --- | --- |
| `/start` | language picker, then the topic question, then the welcome pack |
| `/settings` | language + jobs/news toggles; for the admin also the contact-block switch |
| `/links` | the brand's channels |
| `/stop` | stop DMs |
| `/reset` | erase the subscriber record and the chat's command menu |

Admin only (silence for everyone else, no refusal, no hint the command exists):

| Command | What it does |
| --- | --- |
| `/subs` | active, ever-started and stopped counts, then one line per subscriber |
| `/stats` | today's counts and the queue |
| `/queue` | what is waiting, newest first |
| `/sources` | source health |
| `/find <text>` | search open roles |
| `/pause`, `/resume` | pause/resume channel posts (`admin:paused`) |
| `/post <text>` | preview a post, publish to the group on a confirm tap |

## Pacing (as of 28 Dec 2026)

Nothing at all goes to the channel or to subscribers between 22:00 and 08:00
Cairo (`CHANNEL_FIRST_HOUR`, `CHANNEL_LAST_HOUR`). The crawl runs around the
clock, so without the window the day's whole budget went out overnight: on 28
December the posts landed at 01:30, 03:05, 04:41, 06:11, 07:45, then 09:05-11:05.

Channel/group:

- 9 posts a day in total (`CHANNEL_DAILY_CAP`)
- at most 5 of them may be backlog (`CHANNEL_BACKLOG_PER_DAY`)
- backlog posts at least 90 minutes apart (`CHANNEL_BACKLOG_GAP_MINUTES`)
- new items at least 75 minutes apart (`CHANNEL_NEW_GAP_MINUTES`), which spreads
  the day's nine posts from morning to evening instead of emptying the day by
  noon
- new items always go before backlog
- a freeze line (`channel_since` in state) stops anything found before it from
  ever being published

DMs:

- one item per run
- 30 minutes minimum between DMs
- 9 a day

Candidate tips (`post_tip` in `bot.py`, switch `tips` in state, default off):

- one a day at most, from 18:00 Cairo (`TIP_HOUR`)
- out of the same nine-post budget, never an extra post
- one slot is held back for it until 18:00 (`tip_reserved_slot`), so a busy
  morning cannot spend the slot the evening post was meant to have; once the tip
  posts, the reservation lifts and the remaining budget is free again
- the tip is checked before the job and news posts in each run, so it gets the
  slot it reserved
- only when at least 4 fresh jobs are waiting (`TIP_MIN_JOBS_WAITING`)

Freshness: 7 days for news and aggregators, 30 days for brand careers sites
(`MAX_ITEM_AGE_DAYS`, `BRAND_MAX_AGE_DAYS`).

## Instant news and market

`post_fresh_news` in `bot.py` runs on every bot run and publishes a story the
moment it is seen, outside the channel's nine-a-day queue:

- News: `NEWS_NOW_CAP` 4 a day, sapphire card.
- Market: `MARKET_NOW_CAP` 3 a day, aubergine card. A story counts as market when
  `MARKET_RE` matches its headline or summary (openings, expansions, deals,
  numbers, and the Arabic equivalents).
- `NEWS_NOW_MIN_GAP` 20 minutes between instant posts, inside the same 22:00-08:00
  quiet window, and an item already marked as posted is never sent again.
- Subscribers get the same card by file id when they have that kind switched on.

Feeds are free RSS only: Egypt Independent (tourism), Al Borsa, Amwal Al Ghad,
Skift and Travel Daily News (both Egypt-filtered). The crawler refreshes every
10 minutes; the Worker dispatches a run every 5.

## Post shapes

One item per message, never bundled. Each post: emoji-led Arabic line, the same
line in English, place and date on one line, one apply line with the link,
short hashtags. With the contact block on (default), every post carries two
buttons: an email copy button (`copy_text`) and the WhatsApp URL button.

The welcome pack is at most two roles, each its own message, then a closing
line, then at most one news item, three seconds apart, rendered by the crawler
and stored in KV.

## The card template

`brand/make_card.py` renders a 1080x1350 job card with the real logo, brand
fonts and the contact row (a cluster of the four icons that share a handle, then
the handle once, then X, WhatsApp, Telegram and the email):

```bash
python3 brand/make_card.py --role "Executive Sales" --hotel "Marriott Mena House Cairo" \
    --city Cairo --posted "28 Dec 2026" --out /tmp/card.png
```

Needs headless Google Chrome. The logo is cut from the brand plate (transparent
PNG, `brand/logo-base.png`); the icons are Tabler outline glyphs (MIT), drawn at
25px in the band. Type: Cormorant Garamond for the role and hotel lines, Poppins
for the labels and the contact handles, Amiri for the Arabic. The display size
steps down with the length of the role or hotel name (`tier()` in
`make_card.py`) so a long title stays inside the glass panel instead of
overflowing it. Cards are
for the first post of the day and for department-head roles only, not for
routine entry-level posts.

The posting path is wired (`post_channel` in `bot.py`), behind the state switch
`cards` (`"cards": "on"` in `data/state.json`, the same place `"tips": "on"`
lives). It was turned on for the owner on 28 December after he signed the design
off and the first card post went live (message 362).

Cards cover three content types - jobs, news and tips (`CARD_KINDS` in
`bot.py`) - in the channel and in subscriber DMs. DMs reuse the channel's upload
by Telegram file id (`card_files` in state), so a card costs one upload however
many subscribers there are. Anything that is a question, a button or a pointer
(the setup and settings screens, the welcome pack's closing line, admin replies)
stays text.

`make_card.py` takes the type colours and labels as arguments, so every message
type can share the layout and differ only in its band: `--band` (hex),
`--eyebrow` and `--city-line`. The palette in use: jobs `#8C1D18` (carnelian),
news `#1B2F4E` (sapphire), tips `#14402F` (emerald), market `#3B1C36`
(aubergine). The runner's Chrome is checked by a step in `bot.yml`, so a missing
renderer shows up in the log instead of silently degrading every card to text.

When it is on, the first job post of the day and any department-head role
(`DEPT_HEAD_RE`) go out as a `sendPhoto` with the post text as the caption and
the usual two contact buttons, so it is still one message. A Telegram caption
holds 1024 characters and a job post is about 435, so the text always fits; if
it ever does not, that post falls back to text. If Chrome is missing or the
render fails, the post still goes out as text and the log says
`card failed, sending text: ...`. `card_day` in state records the day the first
card went out.

## Banners for messages that carry buttons

`brand/make_banner.py` renders a 1080x620 banner in the same system (ground,
glass panel, bronze border, band with the contact row on two lines). It is for
messages whose point is a button: the language chooser, the welcome, settings,
links, the feedback prompt and its thank-you. Banners are uploaded once to the
Worker (`POST /asset?key=banner-...`, header `x-bot-secret`) and served from KV
at `GET /asset/<key>`; the Worker sends them with `sendPhoto` and the message
text as the caption, so the buttons sit right under a short banner instead of
below a tall card. If an asset is missing the Worker falls back to plain text.

Standing rule from the owner, 28 December: every message the bot sends carries
the design - channel, group, subscriber DMs, welcome, confirmations. Banners in
KV: `banner-choose`, `banner-welcome`, `banner-settings`, `banner-links`,
`banner-feedback`, `banner-thanks`, `banner-close`, `banner-empty`,
`banner-info`. Re-render with `brand/make_banner.py` and `POST /asset?key=...`.

Content kinds: `jobs`, `news`, `tips`, `market`. `/settings` and step two of
`/start` both show the four as toggles (`t:<kind>` callbacks, `fdone` to finish
setup); the flags are `jobs_on`, `news_on`, `tips_on`, `market_on` on the
subscriber record and travel to the crawler through `/subs`. DMs honour them;
the channel is shared, so it carries every kind for everyone.

## Subscribers live in Neon

The subscriber table is Neon Postgres, project `aurelia-hub`, table `subs`
(`chat_id, name, username, lang, jobs, news, tips, market, active, joined_at, source, updated_at`).
Neon answers SQL over plain HTTP, so the Worker needs no driver: one POST to
`https://<host>/sql` with the connection string in the `Neon-Connection-String` header.

- The Worker holds the connection string as the encrypted secret `NEON_URL`.
  The pieces it is built from (`NEON_HOST`, `NEON_DB`, `NEON_USER`,
  `NEON_PASSWORD`) are the variables on the Railway project `aurelia-hub`; the
  password is also in the vault as "AURELIA Neon Postgres (aurelia-hub)".
- Read order: KV (fast, in front) then Neon then `data/pending_subs.json`.
  The list a broadcast or the admin view uses (`allSubs`) reads Neon first and
  merges KV and the queue in, so nobody is ever missing from it.
- Write order: KV, mirrored to Neon behind the reply; when KV refuses, Neon is
  written first and the queue is the last resort. `/subscribe` (the replay the
  crawler calls) counts a row as landed once Neon has it, even while KV is
  refusing writes.
- `/admin/state` reports `neon: <row count>`; if it is `null`, the store is
  unreachable and everything falls back to KV and the queue.

## The KV write budget (read this before adding writes)

Cloudflare KV on the free plan allows **1,000 writes a day**, resetting at
00:00 UTC (02:00 Cairo). Reads are effectively unlimited for us. On 28 December
the crawler republished the ten welcome-pack keys on every run - about 120 writes
an hour - and the quota ran out at 12:35 EET. Writes then returned 500 (Worker
error 1101) while reads kept working, which meant new subscribers could not be
saved and onboarding went silent until the reset.

Rules now:

- `publish_welcome_packs` and `publish_welcome_cards` publish only when the
  pack's item ids change (`welcome_pack_stamp`, `welcome_cards_stamp`).
- `/start` probes the store first and tells the person plainly if the write is
  refused, instead of failing silently.
- Before adding anything that writes to KV per run, ask what it costs per day.

## Known limitations

- The "channel" is a **supergroup**, not a channel. Telegram shows no view counts
  there, and the bot's privacy mode is on, so it cannot see member messages or
  replies. Reactions are the only engagement signal, recorded per message.
- Scoped command menus need the chat to exist: `setMyCommands` with a chat scope
  for an unknown chat fails with "chat not found", so menus cannot be tested with
  fake chats.
- KV is eventually consistent (~1 minute). A record or log line can appear to be
  missing right after it is written.
- LinkedIn is read from guest/public pages only, never through the owner's
  session. On 429/999 the source backs off for the day.
- The Worker cron dispatches the workflow; GitHub's own `schedule` never fired,
  which is why the cron lives on the Worker.
- No subscriber count is ever shown to a subscriber (owner decision).

## Local checks

```bash
python3 -c "import ast;ast.parse(open('hospitality_jobs/bot.py').read())"
node --check worker/worker.js
```

Both are worth running before a push: a syntax error in `bot.py` fails the whole
crawler run, and a syntax error in the Worker takes the bot offline.
