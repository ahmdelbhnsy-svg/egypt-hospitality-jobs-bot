# Decisions the bot runs by

The owner's rules first, then the operating choices made under them. Newest at
the bottom of each list. Every entry names why, so a later change can tell a
rule from a habit.

## The owner's rules (29 Dec 2026)

- **One 30-minute gap for the whole channel**, whatever path a post comes from
  (news-now, plan slot, organic). Quiet window 22:00–08:00 is a delay, not a
  cancel: what lands overnight goes out from 08:00, 30 minutes apart.
- **Every channel post also reaches the subscribers** whose switch for that kind
  is on, same card, same text, same buttons.
- **Nothing goes out without a design.** Cards for every kind, welcome messages
  included. A message with buttons carries the card with it.
- **Content is read at send time** from the newest data. With nothing new, the
  slot sends the latest thing available instead of going empty.
- **The welcome pack**: welcome → 15 s → post 1 → 5 min → post 2 → 10 min →
  post 3 → 15 min → post 4. After the pack, 30 minutes minimum between messages.
- **News and market go out the moment they land** (own budget, own cap), inside
  the same quiet window.
- **Admin is 464712728 only.** Nobody is added as admin without his written
  permission.
- **Free only.** No card, no paid tier, ever. A solution that needs money is the
  wrong solution.
- **No publishing, deleting or account changes without his approval**; routine
  running of the bot is delegated.

## Operating decisions (the steward's, recorded 29 Dec 2026)

- **13:30 carries a role, not news.** News leaves instantly, so by 13:30 the
  news queue is empty by design; the slot would have gone empty every day.
- **An empty jobs slot re-sends the newest role already on the channel**, channel
  only, no DM: the subscribers have had it once already and a duplicate in their
  private chat is spam. Nobody is warned about an empty slot.
- **One poll a week, Friday, in the 20:00 slot.** Four weeks with no answers and
  it gets dropped and reported.
- **The DM daily cap follows the channel** (13 = 9 organic + 4 slots). A smaller
  cap let the channel publish posts the subscribers never received.
- **The day's four slots create themselves** at the first run of the day
  (`ensure_plan`). They used to be written by hand, which meant a morning could
  start with no slots and a silent channel.
- **A press is counted**: channel posts link to the bot with `?start=ch`, the
  Worker tallies presses per day under `click:<date>:ch`, and `/admin/state`
  reports today's number.
- **Deploying the Worker needs the KV binding in the upload metadata.** A plain
  script upload drops it and every storage request throws 1101 (the bot went
  silent for a minute on 28 Dec because of this). Secrets survive an upload; the
  KV namespace binding does not.
- **`/log` reads only the newest entries.** Reading all of them took 25 seconds
  and burned the KV read budget.

- **Three roles a day on the channel, eight in anyone's DMs.** Everything else
  stays in the pool and is served by `/jobs` on request. The pick order is a
  known group first, then the freshest posting, then the one that prints pay.
- **One delivery per person per link.** Every DM path claims the link first with
  an atomic insert in Neon (`deliveries`), good for 14 days. Two paths that both
  think a role is due cannot both deliver it, and a welcome pack that had already
  gone out can no longer be restarted by a second tap.
- **A 304 is not a failure.** Feeds answer "nothing new" most runs; that is the
  normal case and is no longer printed as an error.
- **`/jobs` serves the pool**: up to six open roles with their links, searchable
  with `/jobs <word>`, on the carnelian list card, in every subscriber's menu.

- **The channel ceiling is eleven, not nine.** The day's plan is three roles
  plus four slots, and an instant news item can add two more, so a ceiling of
  nine sits under the plan and starts cancelling the evening slots. On 29 Dec
  five roles posted before the three-a-day rule took effect and the 15:30 market
  slot found no room. Eleven leaves the plan room without opening the channel to
  a flood.

- **Roles wait for their slots.** The free channel loop used to post roles the
  moment they were found, which spent the three-a-day allowance by late morning
  and left every planned jobs slot with nothing to post (30 Dec: three roles by
  11:45, the 13:30 slot skipped, the same waiting for 15:30 and 20:00). The loop
  now leaves roles to the plan whenever the day still has a jobs slot ahead, so
  they arrive at the hours the owner set.


- **A role is never repeated, and a jobs slot stays inside thirty days.** The
  empty-slot repost (send the last role again rather than let the hour pass) is
  gone: the operator's rule on 1 January is that a repeat is worse than an older
  role. A planned jobs slot now only carries a role that has never been on the
  channel, and only while the posting is at most `JOBS_SLOT_MAX_AGE_DAYS` (30)
  old. When nothing qualifies the slot stays open and the log says so, instead
  of repeating a role the channel and the subscribers already had.

- **Every source says why it came back empty.** A source that answers 304, one
  that fails to fetch, and one that lists roles none of which are new used to
  read the same in the log: `0 new (0s)`. Now `LAST_NOTE` carries "not modified
  since the last crawl", "fetch failed: ...", or "none new of N listed", and the
  same note lands in `data/sources.json`. The owner asked for this on 31
  December after forty LinkedIn runs of "0.0s" hid an HTTP 429.

- **The freeze line explains the first batch.** Everything crawled before
  `channel_since` (27 Dec 21:32 UTC) is backlog, and the free pacer only posts
  backlog when it has no fresh item at all - which, with a fresh pool every day,
  never happens. The 29 roles from the first crawl (accor 20, fourseasons 6,
  hilton 3) never reached the channel for that reason, not because of the age
  filter or a cap. The planned slots can still take them, and now do so in rank
  order while they are inside thirty days.
