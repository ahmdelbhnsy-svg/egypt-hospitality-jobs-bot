# Handoff — 28 Dec 2026, 20:40 EET

Everything below is live and verified on the production bot (@egypthospitality_bot)
and the channel/group @EgyptHospitality1 (-1001950257452).

## What runs

- **Cloudflare Worker** `egypt-hospitality-bot` (origin
  `https://egypt-hospitality-bot.ahmd-elbhnsy.workers.dev`) owns the Telegram webhook
  and the command/button surface. Deploy with the API, never the dashboard editor:
  `PUT /accounts/<acc>/workers/scripts/egypt-hospitality-bot` with
  `metadata=@meta.json;type=application/json` and `worker.js=@worker/worker.js;type=application/javascript+module`.

  **The upload replaces the bindings.** Carry the KV binding in the metadata or
  every request that touches storage throws 1101 (the whole bot goes silent):
  `{"main_module":"worker.js","compatibility_date":"2026-12-01","bindings":[{"type":"kv_namespace","name":"SUBS","namespace_id":"<KV id>"}]}`.
  Secrets (BOT_TOKEN, GH_TOKEN, NEON_URL, SHARED_SECRET, WEBHOOK_SECRET) survive an
  upload; the KV namespace binding does not.
- **Cron** `*/5 * * * *` dispatches the GitHub Actions crawl and re-pins the welcome
  message; `* * * * *` only flushes the welcome queue. The crawler itself has a
  10-minute crawl gate (`CRAWL_INTERVAL_MINUTES`).
- **Crawler** (GitHub Actions, `bot.yml`) collects jobs/news, posts to the channel and
  DMs subscribers, then commits `data/` back to `main` every run.
- **Subscribers live in Neon Postgres** (`aurelia-hub`, table `subs`), read through KV
  in front and the repo queue behind. `NEON_URL` is an encrypted Worker secret built
  from the Railway project's `NEON_HOST/NEON_DB/NEON_USER/NEON_PASSWORD`.

## Rules the bot follows

- Anything posted to the channel is also DMed to every subscriber whose switch for that
  kind is on, same card, same text, same buttons (`dm_post` in `hospitality_jobs/bot.py`).
- Every channel post ends with the bot line and carries the "Open the bot" button
  (`with_bot_line`, `render.contact_keyboard(bot_button=True)`). DMs do not repeat the
  bot button.
- Pinned message 368 (`https://t.me/EgyptHospitality1/368`) sends channel readers to the
  bot; `keepPinned` in the Worker re-pins it if anyone unpins it. If the pinned message is
  ever replaced, change `PIN_MESSAGE_ID` in `worker/worker.js`.
- Plan slots (13:30 news, 15:30 jobs, 18:00 tips, 20:00 jobs + poll) ignore the 9/day
  channel cap and never mark themselves done without posting.
- House style: emoji-led Arabic line, English beneath, one item per message, date always
  printed, hashtags last.

## Fragile bits — read before changing

- **KV write budget**: 1000 writes/day, resets 00:00 UTC. Per-message logging and `sent:`
  records were what exhausted it; now only the owner's chat and failures are logged.
  Subscribers no longer depend on KV: Neon is written first when KV refuses.
- **The `SHARED_SECRET` copy in `/tmp/shared_secret` went stale on 28 Dec** (the sandbox
  was restored from an older snapshot). The Worker and the crawler agree with each other,
  so nothing is broken — but do not trust that file. The live value is the GitHub Actions
  secret `SHARED_SECRET`; ask main for it rather than reading the file.
- **The worker blocks requests without a User-Agent** (Cloudflare bot fight mode). Any
  script calling `/subs`, `/kv`, `/log` must send one — Python's urllib default is refused.
- **`/subscribe` counts a row as landed once Neon has it.** That is why
  `data/pending_subs.json` empties even while KV is capped.
- **News**: `news.collect()` isolates each feed; one bad feed used to empty the queue.
  The Daily News Egypt tourism tag is the highest-yield feed. Window is 14 days for news,
  7 for aggregators, 30 for brand career sites.
- **Neon free tier**: point reads hit Neon only when KV misses; `/subs` hits it every
  5 minutes. Fine on the free plan, but do not add per-message Neon queries.

## Still open

- Bin Dawood (1730077291) and Hany Mahana (1474485145) never answered the jobs-on
  question. Their answer, when it comes, is stored on the subscriber as
  `jobs_answer` + `jobs_answer_at`.
- The 20:00 poll goes to the channel only; the post text goes to DMs. Decide whether the
  poll should reach DMs too.
- The cafe ad's "شباب فقط / 18–25" wording was kept as the advertiser wrote it.
- Worth fixing next: per-chat delivery receipts (today `broadcast_at` is per item, so
  someone who subscribes later never gets older items); `/admin/timing` is in-memory and
  usually empty; the crawler still keeps state in `data/` rather than in Neon.
