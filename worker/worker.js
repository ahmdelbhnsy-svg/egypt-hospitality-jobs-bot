// Egypt Hospitality bot - inbound side.
// Telegram posts every update here; we answer in milliseconds.
// Subscribers live in KV (key sub:<chat_id>). The crawl on GitHub Actions
// reads them through GET /subs with the shared secret and sends the posts.

const API = (env, m) => `https://api.telegram.org/bot${env.BOT_TOKEN}/${m}`;

// The free KV plan allows a thousand writes a day and offers no way to read the
// count, so: count what this isolate does, learn from the first refusal, and keep
// subscriber records flowing when everything else is cut off.
const KV_WARN = 700;
const KV_STOP = 900;
let kvWrites = 0;
let kvBlocked = false;

// What each update actually cost, so a slow tap can be traced instead of
// guessed at. The isolate keeps the last sixty.
const TIMINGS = [];
let REQ_CTX = null;

function markTiming(label, startedAt, extra) {
  try {
    TIMINGS.push({ label, ms: Date.now() - startedAt, ...extra, at: new Date().toISOString() });
    if (TIMINGS.length > 60) TIMINGS.shift();
  } catch (e) { /* timing must never break a reply */ }
}

async function kvPut(env, key, value, opts = {}) {
  const essential = Boolean(opts.essential);
  if (!essential && (kvBlocked || kvWrites >= KV_STOP)) return false;
  try {
    await env.SUBS.put(key, value, opts.put);
    kvWrites += 1;
    if (kvWrites === KV_WARN) {
      await tg(env, "sendMessage", {
        chat_id: ADMIN_CHAT_ID,
        text: "\u26A0\uFE0F KV writes this run: " + kvWrites + ". From 900 only new subscribers are written.",
      });
    }
    return true;
  } catch (e) {
    kvBlocked = true;
    if (!essential) return false;
    throw e;
  }
}

async function logEvent(env, kind, data) {
  // A log line per message costs one KV write per message, and a thousand
  // writes a day is the whole budget: the owner's own traffic and failures are
  // worth a line, a stranger's every tap is not.
  if (kind !== "err" && !isAdmin(data && data.chat)) return;
  const work = (async () => {
    try {
      const at = new Date().toISOString();
      const k = "log:" + at + ":" + Math.random().toString(36).slice(2, 8);
      await kvPut(env, k, JSON.stringify({ kind, at, ...data }),
        { put: { expirationTtl: 604800 } });
    } catch (e) { /* logging must never break a reply */ }
  })();
  // Off the reply path: nobody waits on a log line.
  if (REQ_CTX) { REQ_CTX.waitUntil(work); return; }
  await work;
}

let CALLS = null;

// An Arabic sentence that carries a Latin command name gets its slash and word
// reordered on the phone ("settings/ من"). A left-to-right mark on each side of
// the command keeps it whole, and does nothing to text that is already Latin.
function rtlSafe(value) {
  if (!value || typeof value !== "string") return value;
  return value.replace(/(^|[\s(«"'،:])(\/[a-zA-Z][a-zA-Z0-9_]*)/g,
    (match, before, command) => before + "\u200E" + command + "\u200E");
}

async function tg(env, method, payload) {
  if (payload) {
    if (typeof payload.text === "string") payload.text = rtlSafe(payload.text);
    if (typeof payload.caption === "string") payload.caption = rtlSafe(payload.caption);
  }
  const started = Date.now();
  const res = await fetch(API(env, method), {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(payload),
  });
  const json = await res.json().catch(() => ({}));
  if (CALLS) CALLS.push({ m: method, ms: Date.now() - started, ok: Boolean(json && json.ok),
    id: (json && json.result && json.result.message_id) || null });
  // Remember what we sent and where: a message we can name is a message we can
  // take back inside Telegram's forty-eight hour window. Best effort, and never
  // in front of the reply.
  if (json && json.ok && json.result && json.result.message_id &&
      (method === "sendMessage" || method === "sendPhoto")) {
    // Only the owner's chat: /admin/del exists to take back test messages, and a
    // record per message for every chat is what ate the daily write budget.
    const work = isAdmin(payload.chat_id)
      ? kvPut(env, "sent:" + payload.chat_id + ":" + json.result.message_id,
        new Date().toISOString(), { put: { expirationTtl: 172800 } })
      : Promise.resolve(false);
    if (REQ_CTX) REQ_CTX.waitUntil(work); else work.catch(() => 0);
  }
  if (method === "sendMessage") {
    await logEvent(env, "out", { chat: String(payload.chat_id), text: String(payload.text || "").slice(0, 900) });
  }
  return json;
}

const LINKS = [
  ["LinkedIn", "https://www.linkedin.com/company/egypthospitality/"],
  ["Facebook", "https://www.facebook.com/egypthospitality"],
  ["X", "https://x.com/egyhospitality?s=11"],
  ["Telegram", "https://t.me/EgyptHospitality1"],
  ["WhatsApp Channel", "https://whatsapp.com/channel/0029VaD4MeT0wajoKplCMc02"],
  ["WhatsApp · HR", "https://chat.whatsapp.com/FFo2Savn2LPYKhZIvH3dEqN"],
  ["WhatsApp · Jobs", "https://chat.whatsapp.com/HYmWoV42VPYIzZ47WYAvp2"],
  ["WhatsApp · Community", "https://chat.whatsapp.com/EhPHIbL6YqB0lwioFT2ZRO"],
];

const linksKeyboard = () => {
  const rows = [];
  for (let i = 0; i < LINKS.length; i += 2) {
    rows.push(LINKS.slice(i, i + 2).map(([text, url]) => ({ text, url })));
  }
  return { inline_keyboard: rows };
};

// Step two asks the same four kinds /settings offers, each one a toggle, so a
// new subscriber and a returning one see one system rather than two.
const topicKeyboard = (lang, sub) => {
  const s = sub || {};
  const on = (kind) => s[kind + "_on"] !== false;
  const done = lang === "en" ? "Done" : lang === "ar" ? "\u062a\u0645" : "\u062a\u0645 / Done";
  return {
    inline_keyboard: [
      [
        { text: feedLabel(lang, "jobs", on("jobs")), callback_data: "t:jobs" },
        { text: feedLabel(lang, "news", on("news")), callback_data: "t:news" },
      ],
      [
        { text: feedLabel(lang, "tips", on("tips")), callback_data: "t:tips" },
        { text: feedLabel(lang, "market", on("market")), callback_data: "t:market" },
      ],
      [
        { text: allLabel(lang, allOn(s)), callback_data: "tall" },
        { text: done, callback_data: "fdone" },
      ],
    ],
  };
};

const langKeyboard = () => ({
  inline_keyboard: [[
    { text: "العربية", callback_data: "l:ar" },
    { text: "English", callback_data: "l:en" },
    { text: "الاتنين / Both", callback_data: "l:both" },
  ]],
});

// Short labels: Telegram cuts a two-column button at about twenty characters,
// so the mark goes first and the label stays short enough to read whole on a
// phone in both languages.
const KIND_LABELS = {
  jobs: { ar: "وظائف", en: "Jobs" },
  news: { ar: "أخبار", en: "News" },
  tips: { ar: "نصايح", en: "Tips" },
  market: { ar: "سوق", en: "Market" },
};
function feedLabel(lang, kind, on) {
  const mark = on ? "\u2705 " : "\u274C ";
  const t = KIND_LABELS[kind] || KIND_LABELS.jobs;
  if (lang === "en") return mark + t.en;
  if (lang === "ar") return mark + t.ar;
  return mark + t.ar + " / " + t.en;
}
const allOn = (sub) => ["jobs", "news", "tips", "market"].every((k) => sub[k + "_on"] !== false);
function allLabel(lang, on) {
  const mark = on ? "\u2705 " : "\u274C ";
  if (lang === "en") return mark + "All";
  if (lang === "ar") return mark + "الكل";
  return mark + "الكل / All";
}

function settingsKeyboard(sub) {
  const lang = sub.lang || "both";
  const on = (kind) => sub[kind + "_on"] !== false;
  const label = (code, text) => ({ text: code === lang ? "• " + text : text, callback_data: "l:" + code });
  return {
    inline_keyboard: [
      [label("ar", "العربية"), label("en", "English"), label("both", "الاتنين / Both")],
      [
        { text: feedLabel(lang, "jobs", on("jobs")), callback_data: "t:jobs" },
        { text: feedLabel(lang, "news", on("news")), callback_data: "t:news" },
      ],
      [
        { text: feedLabel(lang, "tips", on("tips")), callback_data: "t:tips" },
        { text: feedLabel(lang, "market", on("market")), callback_data: "t:market" },
      ],
      [{ text: allLabel(lang, allOn(sub)), callback_data: "tall" }],
    ],
  };
}

const TEXT = {
  choose: "\u{1F30D} <b>اختار اللغة / Choose your language</b>\n\nهبعتلك الرسائل بأي لغة تحب. تقدر تغيّرها في أي وقت من /settings",
  welcome: {
    ar: (n) => "\u{1F3E8} <b>أهلاً بيك في Egypt Hospitality</b>\n\n" +
      "وظايف الضيافة الجديدة في مصر · فنادق ومطاعم ومنتجعات · وأخبار القطاع.\n" +
      "المصدر: مواقع التوظيف الرسمية للفنادق نفسها.\n" +
      "مجانًا، ومن غير أي رسوم.\n\n" +
      "كل وظيفة بتوصلك كاملة: المسمى، المدينة، تاريخ النشر، ولينك التقديم.\n" +
      "والخبر في سطرين.\n\n" +
      "اللي يوصلك تحدده أنت من /settings\n" +
      "وظايف · أخبار · نصائح للمرشحين · أخبار السوق\n\n" +
      "ولو تعرف حد في الضيافة بيدوّر على شغل، ابعتله البوت.",
    en: (n) => "\u{1F3E8} <b>Welcome to Egypt Hospitality</b>\n\n" +
      "New hospitality jobs in Egypt · hotels, restaurants and resorts · and the industry news.\n" +
      "Source: the hotels' own careers pages.\n" +
      "Free, with no fees.\n\n" +
      "Each role arrives whole: the title, the city, the date it was posted, and the link to apply.\n" +
      "News comes in two lines.\n\n" +
      "What reaches you is yours to set in /settings:\n" +
      "jobs · news · candidate tips · market news\n\n" +
      "And if you know someone in hospitality who is looking for work, send them this bot.",
  },
  settings: {
    ar: "⚙️ <b>إعداداتك</b>\nاختار اللغة، وشغّل أو اقفل اللي يوصلك.",
    en: "⚙️ <b>Your settings</b>\nPick your language, and turn each feed on or off.",
  },
  links: {
    ar: "\u{1F4E3} <b>قنوات Egypt Hospitality</b>\nتابعنا في أي مكان تحبه، وكل قناة بتنزل نفس الوظائف والأخبار.",
    en: "\u{1F4E3} <b>Egypt Hospitality channels</b>\nFollow us wherever you like - every channel carries the same jobs and news.",
  },
  stopped: {
    ar: "تم إيقاف الرسائل ✅\nلو عايز ترجع تاني في أي وقت ابعت /start",
    en: "Messages stopped ✅\nSend /start whenever you want them back.",
  },
  step2: {
    ar: "\u{1F4EC} <b>تحب يوصلك إيه؟</b>\nكل نوع تحت زرار: دوس عليه يشتغل أو يقف. وظايف، أخبار، نصايح مهنية، سوق وافتتاحات. لما تخلص دوس تم.",
    en: "\u{1F4EC} <b>What would you like to receive?</b>\nEach kind is a button: tap to turn it on or off - jobs, news, career tips, market and openings. Tap Done when you are set.",
  },
  allset: {
    ar: (n, jobs, news) => "\u2705 <b>تمام، كل حاجة جاهزة</b>\n\n" +
      (jobs && news ? "هبعتلك وظائف الضيافة الجديدة في مصر وأخبار القطاع أول ما تنزل."
        : jobs ? "هبعتلك وظائف الضيافة الجديدة في مصر أول ما تنزل."
          : "هبعتلك أخبار الضيافة والسياحة في مصر أول ما تنزل.") +
      "\n\n• /settings تغيّر اللغة أو توقف أي نوع في أي وقت\n• /links كل قنواتنا عشان تتابعنا بره تليجرام",
    en: (n, jobs, news) => "\u2705 <b>All set</b>\n\n" +
      (jobs && news ? "I will send you new hospitality jobs in Egypt and industry news as soon as they are published."
        : jobs ? "I will send you new hospitality jobs in Egypt as soon as they are published."
          : "I will send you hospitality and tourism news from Egypt as soon as it is published.") +
      "\n\n• /settings to change the language or pause either feed at any time\n• /links all our channels outside Telegram",
  },
  resetAsk: {
    ar: "\u26A0\uFE0F <b>متأكد إنك عايز تمسح بياناتك؟</b>\nهشيل اشتراكك واللغة والاختيارات، ومش هتوصلك رسايل تاني غير لما تعمل /start من جديد.",
    en: "\u26A0\uFE0F <b>Erase your record?</b>\nThis removes your subscription, language and choices. You will get nothing until you send /start again.",
  },
  resetNo: {
    ar: "تمام، مسحنا ولا حاجة \u2705 اشتراكك زي ما هو.",
    en: "Cancelled \u2705 Nothing was erased, your subscription is unchanged.",
  },
  reset: {
    ar: "تم مسح اشتراكك \u2705\nمفيش أي حاجة متسجلة عنك دلوقتي. لو عايز تبدأ من الأول ابعت /start",
    en: "Your record is erased \u2705\nNothing is stored about you now. Send /start to begin again.",
  },
  gone: {
    ar: "مفيش اشتراك مسجل عندك دلوقتي. ابعت /start عشان تبدأ.",
    en: "You are not subscribed right now. Send /start to begin.",
  },
  help: {
    ar: "<b>البوت بيعمل إيه؟</b>\nبيراقب صفحات التوظيف الرسمية للفنادق ومجموعات الضيافة في مصر، ومواقع الأخبار المصرية، وأول ما ينزل جديد بيبعتهولك هنا.\n\n/start الاشتراك\n/settings اللغة والاختيارات\n/links قنواتنا\n/stop إيقاف الرسائل",
    en: "<b>What this bot does</b>\nIt watches the official careers sites of hotel groups in Egypt and Egyptian news feeds, and sends you anything new here.\n\n/start subscribe\n/settings language and feeds\n/links our channels\n/stop stop messages",
  },
};

// "Both" has to mean both: Arabic first, English underneath, the same order
// the channel posts use.
const pick = (obj, lang) => {
  const ar = typeof obj.ar === "function" ? obj.ar : () => obj.ar;
  const en = typeof obj.en === "function" ? obj.en : () => obj.en;
  if (lang === "en") return en();
  if (lang === "ar") return ar();
  return ar() + "\n\n" + en();
};
const pickN = (obj, lang, n) => {
  if (lang === "en") return obj.en(n);
  if (lang === "ar") return obj.ar(n);
  return obj.ar(n) + "\n\n" + obj.en(n);
};
const key = (chatId) => "sub:" + chatId;

// ---- Neon Postgres: the durable subscriber store -------------------------
// Neon answers SQL over plain HTTP, so a Worker needs no driver: one POST per
// query. KV stays in front for speed, and the repo queue stays behind for the
// case where both are unreachable.
const NEON_COLS = "chat_id,name,username,lang,jobs,news,tips,market,active,joined_at,source";

function neonHost(env) {
  const dsn = env.NEON_URL;
  if (!dsn) return null;
  const m = /@([^/]+)\//.exec(dsn);
  return m ? m[1] : null;
}

async function neonSql(env, query, params) {
  const host = neonHost(env);
  if (!host) return null;
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), 8000);
  try {
    const res = await fetch("https://" + host + "/sql", {
      method: "POST",
      headers: {
        "content-type": "application/json",
        "Neon-Connection-String": env.NEON_URL,
        "Neon-Raw-Text-Output": "true",
      },
      body: JSON.stringify({ query, params: params || [] }),
      signal: ctrl.signal,
    });
    if (!res.ok) {
      console.warn("neon " + res.status + " " + (await res.text()).slice(0, 160));
      return null;
    }
    return await res.json();
  } catch (e) {
    console.warn("neon failed: " + String((e && e.message) || e));
    return null;
  } finally {
    clearTimeout(timer);
  }
}

const neonTrue = (v) => v === true || v === "t" || v === "true";

function rowToSub(r) {
  return {
    chat_id: String(r.chat_id),
    first_name: r.name || "",
    username: r.username || "",
    lang: r.lang || "both",
    jobs_on: neonTrue(r.jobs), news_on: neonTrue(r.news),
    tips_on: neonTrue(r.tips), market_on: neonTrue(r.market),
    active: neonTrue(r.active),
    subscribed_at: r.joined_at || "",
    source: r.source || "",
  };
}

async function neonGetSub(env, chatId) {
  const out = await neonSql(env, "select " + NEON_COLS + " from subs where chat_id = $1",
    [String(chatId)]);
  return out && out.rows && out.rows[0] ? rowToSub(out.rows[0]) : null;
}

async function neonAllSubs(env) {
  const out = await neonSql(env, "select " + NEON_COLS + " from subs");
  if (!out || !out.rows) return null;
  return out.rows.map(rowToSub);
}

async function neonPutSub(env, sub) {
  const out = await neonSql(env,
    "insert into subs (chat_id,name,username,lang,jobs,news,tips,market,active,joined_at,source,updated_at) " +
    "values ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,now()) " +
    "on conflict (chat_id) do update set name=excluded.name, username=excluded.username, lang=excluded.lang, " +
    "jobs=excluded.jobs, news=excluded.news, tips=excluded.tips, market=excluded.market, active=excluded.active, " +
    "joined_at=coalesce(subs.joined_at, excluded.joined_at), updated_at=now()",
    [String(sub.chat_id), sub.first_name || null, sub.username || null, sub.lang || "both",
     sub.jobs_on !== false, sub.news_on !== false, sub.tips_on !== false, sub.market_on !== false,
     sub.active !== false, sub.subscribed_at || null, sub.parked ? "parked" : "kv"]);
  return Boolean(out && out.command);
}

async function neonDeleteSub(env, chatId) {
  const out = await neonSql(env, "delete from subs where chat_id = $1", [String(chatId)]);
  return Boolean(out && out.command);
}

async function getSub(env, chatId) {
  // Neon is the record. KV only held a copy and stopped accepting writes when
  // its budget ran out, so a KV-first read could hand back a stale choice and
  // then write it over the real one. KV is now the last resort when Neon is
  // unreachable, and the repo queue covers a record that reached neither.
  const neon = await neonGetSub(env, chatId).catch(() => null);
  if (neon) return neon;
  const raw = await env.SUBS.get(key(chatId)).catch(() => null);
  if (raw) { try { return JSON.parse(raw); } catch (e) { /* fall through */ } }
  const parked = await getParked(env, chatId);
  if (parked) return { ...parked, parked: true };
  return null;
}

async function putSub(env, chatId, sub) {
  sub.chat_id = String(chatId);
  sub.updated_at = new Date().toISOString();
  // One store, written once: Neon. The KV copy is gone, so the 1000-writes-a-day
  // budget belongs to the assets and the log again. A record that Neon refuses
  // still goes to the repo queue, and a reply is never held up by storage.
  const saved = await neonPutSub(env, sub).catch(() => false);
  if (!saved) {
    const work = parkSub(env, sub);
    if (REQ_CTX) REQ_CTX.waitUntil(work); else await work;
  }
  return sub;
}

// Every subscriber record lives under sub:<chat_id>. One listing feeds the
// count, the admin views and the sync the crawler asks for.
async function listSubs(env) {
  const out = [];
  let cursor;
  do {
    const page = await env.SUBS.list({ cursor, limit: 1000 });
    for (const k of page.keys) {
      if (!k.name.startsWith("sub:")) continue;
      const raw = await env.SUBS.get(k.name);
      if (!raw) continue;
      try { out.push(JSON.parse(raw)); } catch (e) { /* skip a torn record */ }
    }
    cursor = page.list_complete ? null : page.cursor;
  } while (cursor);
  return out;
}

// The repo queue holds people whose KV write was refused. They are subscribers
// in every sense, so one function is the only place a recipient list is built:
// KV first, then the queue, deduped by chat id.
async function parkedSubs(env) {
  try {
    const res = await githubFile(env, "GET");
    if (!res.ok) return [];
    const data = await res.json();
    const list = JSON.parse(decodeURIComponent(escape(atob((data.content || "").replace(/\n/g, ""))))) || [];
    return list.filter((r) => r && r.chat_id && r.active !== false);
  } catch (e) { return []; }
}

async function allSubs(env) {
  // Neon holds the list; KV is the fast copy in front of it and the repo queue
  // catches anyone whose record never reached either.
  const neon = await neonAllSubs(env).catch(() => null);
  const kv = await listSubs(env);
  const seen = new Set((neon || []).map((r) => String(r.chat_id)));
  const out = (neon || []).map((r) => ({ ...r, neon: true }));
  for (const row of kv) {
    const id = String(row.chat_id);
    if (seen.has(id)) continue;
    seen.add(id);
    out.push({ ...row, chat_id: id });
  }
  for (const row of await parkedSubs(env)) {
    const id = String(row.chat_id);
    if (seen.has(id)) continue;
    seen.add(id);
    out.push({ ...row, chat_id: id, parked: true, lang: row.lang || "both",
      jobs_on: row.jobs_on !== false, news_on: row.news_on !== false,
      tips_on: row.tips_on !== false, market_on: row.market_on !== false });
  }
  return out;
}

async function deleteSub(env, chatId) {
  try { await env.SUBS.delete(key(chatId)); } catch (e) { /* a missing record is already gone */ }
  await neonDeleteSub(env, chatId).catch(() => false);
}

async function countSubs(env) {
  // Counts people, not keys: KV plus the parked queue, active only.
  return (await allSubs(env)).filter((r) => r.active !== false).length;
}


// The owner's chat: 464712728 is Ahmed Elbahnasy, @Ahmd_Albhnsy - checked with
// getChat, not assumed. 903354900 is a different Telegram account (Dina Soliman),
// a subscriber, so it gets the subscriber menu and never an admin view.
const ADMIN_IDS = ["464712728"];
const ADMIN_CHAT_ID = ADMIN_IDS[0];

const isAdmin = (chatId) => ADMIN_IDS.includes(String(chatId));
const WORKER_ORIGIN = "https://egypt-hospitality-bot.ahmd-elbhnsy.workers.dev";
const PARKED_PATH = "data/pending_subs.json";

// A subscriber whose record could not be written is parked in the repo through
// the GitHub API. That file is committed with the code, so it survives the
// Worker, and the crawler replays it into KV once the budget resets.
async function githubFile(env, method, body, path) {
  return fetch("https://api.github.com/repos/" + REPO + "/contents/" + (path || PARKED_PATH), {
    method,
    headers: {
      authorization: "Bearer " + env.GH_TOKEN,
      accept: "application/vnd.github+json",
      "user-agent": "egypt-hospitality-bot",
      "content-type": "application/json",
    },
    body: body ? JSON.stringify(body) : undefined,
  });
}

// The open roles are prepared by the crawler on every run, so the answer here
// costs one cached read and no rendering.
const JOBS_JSON = "https://raw.githubusercontent.com/ahmdelbhnsy-svg/egypt-hospitality-jobs-bot/main/data/open_jobs.json";

async function openJobs(env) {
  try {
    const res = await fetch(JOBS_JSON, { cf: { cacheTtl: 300, cacheEverything: true } });
    if (!res.ok) return null;
    const doc = await res.json();
    return Array.isArray(doc.jobs) ? doc.jobs : null;
  } catch (e) { return null; }
}

function filterJobs(jobs, keyword) {
  const k = String(keyword || "").toLowerCase();
  if (!k) return jobs;
  return jobs.filter((j) => [j.title, j.title_ar, j.title_en, j.employer, j.city]
    .some((v) => String(v || "").toLowerCase().includes(k)));
}

function jobsCaption(rows, lang, keyword) {
  const head = lang === "en"
    ? "\u{1F9FE} <b>Open roles right now</b>"
    : lang === "ar"
      ? "\u{1F9FE} <b>\u0627\u0644\u0648\u0638\u0627\u064a\u0641 \u0627\u0644\u0645\u062a\u0627\u062d\u0629 \u062f\u0644\u0648\u0642\u062a\u064a</b>"
      : "\u{1F9FE} <b>\u0627\u0644\u0648\u0638\u0627\u064a\u0641 \u0627\u0644\u0645\u062a\u0627\u062d\u0629 \u062f\u0644\u0648\u0642\u062a\u064a \u00b7 Open roles right now</b>";
  const foot = lang === "en"
    ? "Search any word: <code>/jobs chef</code> or <code>/jobs Cairo</code>"
    : lang === "ar"
      ? "للبحث اكتب كلمة بعد الأمر: <code>/jobs \u0634\u064a\u0641</code> \u0648\u0644\u0627 <code>/jobs \u0627\u0644\u0642\u0627\u0647\u0631\u0629</code>"
      : "للبحث / Search: <code>/jobs \u0634\u064a\u0641</code> \u00b7 <code>/jobs Cairo</code>";
  const shown = [];
  let budget = 900 - head.length - foot.length;
  for (const j of rows) {
    const line = "\u2022 " + (j.title || "") + (j.employer ? " \u2014 " + j.employer : "")
      + (j.city ? " \u00b7 " + j.city : "") + (j.url ? "\n" + j.url : "");
    if (line.length > budget) break;
    budget -= line.length + 2;
    shown.push(line);
  }
  const more = rows.length > shown.length
    ? "\n\n+" + (rows.length - shown.length) + (lang === "en" ? " more in the bot" : " \u0643\u0645\u0627\u0646 \u0641\u064a \u0627\u0644\u0628\u0648\u062a")
    : "";
  return head + "\n\n" + shown.join("\n\n") + more + "\n\n" + foot;
}

// One send per person per link. The claim is a single atomic insert, so two
// runs, two paths, or a retried piece cannot put the same role in the same
// chat twice. A link older than the window is allowed again.
let DELIVERIES_READY = false;

async function claimDelivery(env, chatId, url) {
  const link = String(url || "").trim();
  if (!link) return true;
  try {
    if (!DELIVERIES_READY) {
      const made = await neonSql(env,
        "create table if not exists deliveries (chat_id text not null, url text not null, " +
        "sent_at timestamptz not null default now(), primary key (chat_id, url))");
      DELIVERIES_READY = Boolean(made);
      if (!DELIVERIES_READY) return true;
    }
    const out = await neonSql(env,
      "insert into deliveries (chat_id, url) values ($1,$2) " +
      "on conflict (chat_id, url) do update set sent_at = now() " +
      "where deliveries.sent_at < now() - interval '14 days' " +
      "returning chat_id", [String(chatId), link]);
    return Boolean(out && out.rows && out.rows.length);
  } catch (e) {
    // A guard that cannot answer never stops a message: a missed job is worse
    // than a rare repeat.
    console.warn("claim failed", chatId, e && e.message);
    return true;
  }
}

// A record that KV refused lives in the repo instead. Until the budget resets,
// that parked row is the person's real record, so it is read like one.
async function getParked(env, chatId) {
  try {
    const res = await githubFile(env, "GET");
    if (!res.ok) return null;
    const data = await res.json();
    const list = JSON.parse(decodeURIComponent(escape(atob((data.content || "").replace(/\n/g, ""))))) || [];
    const hit = (list || []).find((r) => String(r.chat_id) === String(chatId));
    return hit || null;
  } catch (e) { return null; }
}

async function removeParked(env, chatId) {
  try {
    const res = await githubFile(env, "GET");
    if (!res.ok) return false;
    const data = await res.json();
    const list = JSON.parse(decodeURIComponent(escape(atob((data.content || "").replace(/\n/g, ""))))) || [];
    const kept = (list || []).filter((r) => String(r.chat_id) !== String(chatId));
    if (kept.length === list.length) return true;
    const put = await githubFile(env, "PUT", {
      message: "parked: erase " + chatId,
      content: btoa(unescape(encodeURIComponent(JSON.stringify(kept, null, 1)))),
      sha: data.sha,
    });
    return put.ok;
  } catch (e) { return false; }
}

// Feedback that KV refused goes into the repo, beside the parked subscribers,
// so the owner still gets it and the crawler can replay it.
async function parkFeedback(env, record) {
  const path = "data/pending_feedback.json";
  try {
    let list = [];
    let sha = null;
    const cur = await githubFile(env, "GET", null, path);
    if (cur.ok) {
      const data = await cur.json();
      sha = data.sha;
      try { list = JSON.parse(decodeURIComponent(escape(atob((data.content || "").replace(/\n/g, ""))))) || []; }
      catch (e) { list = []; }
    }
    list.push(record);
    const put = await githubFile(env, "PUT", {
      message: "parked feedback " + record.chat_id,
      content: btoa(unescape(encodeURIComponent(JSON.stringify(list, null, 1)))),
      ...(sha ? { sha } : {}),
    }, path);
    return put.ok;
  } catch (e) { return false; }
}

async function parkSub(env, sub) {
  try {
    let list = [];
    let sha = null;
    const cur = await githubFile(env, "GET");
    if (cur.ok) {
      const data = await cur.json();
      sha = data.sha;
      try {
        list = JSON.parse(decodeURIComponent(escape(atob((data.content || "").replace(/\n/g, ""))))) || [];
      } catch (e) { list = []; }
    }
    list = list.filter((r) => String(r.chat_id) !== String(sub.chat_id));
    list.push(sub);
    const put = await githubFile(env, "PUT", {
      message: "parked subscriber " + sub.chat_id,
      content: btoa(unescape(encodeURIComponent(JSON.stringify(list, null, 1)))),
      sha: sha || undefined,
    });
    console.warn("parked subscriber", sub.chat_id, put.status);
    return put.ok;
  } catch (e) {
    console.warn("parking failed:", e && e.message);
    return false;
  }
}

// ------------------------------------------------- welcome schedule ---
// The pack does not go out in one burst. The welcome message lands at once,
// then the first post five minutes later, then one every ten minutes, and after
// the last one nobody hears from us again for half an hour. The plan lives in
// the repo, not in a timer inside this request: a person closes Telegram right
// after they join, and a delay held open by their own request would die with it.
const WELCOME_PATH = "data/welcome_queue.json";
// The gap before each post, measured from the message before it: the welcome
// to the first is fifteen seconds, then five, ten and fifteen minutes. The whole
// pack is done thirty minutes and fifteen seconds after the welcome.
const WELCOME_GAPS_MS = [15 * 1000, 5 * 60000, 10 * 60000, 15 * 60000];
const DM_MIN_GAP_MIN = 30;

function ghDecode(data) {
  try {
    return JSON.parse(decodeURIComponent(escape(atob(String((data && data.content) || "").replace(/\n/g, ""))))) || [];
  } catch (e) { return []; }
}

async function readWelcome(env) {
  const doc = { queue: [], pacing: {} };
  try {
    const res = await githubFile(env, "GET", null, WELCOME_PATH);
    if (!res.ok) return doc;
    const data = await res.json();
    const parsed = ghDecode(data);
    if (parsed && !Array.isArray(parsed)) {
      doc.queue = Array.isArray(parsed.queue) ? parsed.queue : [];
      doc.pacing = parsed.pacing && typeof parsed.pacing === "object" ? parsed.pacing : {};
    } else if (Array.isArray(parsed)) {
      doc.queue = parsed;
    }
    doc.sha = data.sha;
  } catch (e) { /* no file yet, or GitHub is having a minute */ }
  return doc;
}

async function writeWelcome(env, doc) {
  const body = { queue: doc.queue || [], pacing: doc.pacing || {} };
  const content = btoa(unescape(encodeURIComponent(JSON.stringify(body, null, 1))));
  return githubFile(env, "PUT", {
    message: "welcome queue " + new Date().toISOString().slice(0, 19) + "Z",
    content,
    sha: doc.sha || undefined,
  }, WELCOME_PATH);
}

// What the pack carries, in order. Read at send time so a piece always shows
// the newest role the crawler has prepared.
// If the schedule could not be stored anywhere, the pack still goes out now:
// spaced a few seconds apart, which is worse than the plan but never silent.
async function sendPackNow(env, chatId, sub, ctx) {
  const pack = await welcomePack(env, sub);
  if (!pack.length) return;
  const sendPiece = async (piece) => {
    if (piece.key) return sendCard(env, chatId, piece.key, piece.text, null);
    return tg(env, "sendMessage", { chat_id: chatId, text: piece.text, parse_mode: "HTML" });
  };
  await sendPiece(pack[0]);
  const rest = pack.slice(1);
  if (!rest.length) return;
  const job = (async () => {
    for (const piece of rest) {
      await new Promise((resolve) => setTimeout(resolve, 3000));
      await sendPiece(piece);
    }
  })();
  if (ctx) ctx.waitUntil(job); else await job;
}

// The welcome pack is a file in the repo: read it over HTTPS so the content
// keeps refreshing all day without spending KV writes. A minute of caching keeps
// a burst of sends to one fetch.
let PACK_CACHE = { at: 0, doc: null };

async function readPack(env) {
  if (PACK_CACHE.doc && Date.now() - PACK_CACHE.at < 60000) return PACK_CACHE.doc;
  try {
    const res = await fetch("https://raw.githubusercontent.com/" + REPO + "/main/data/welcome_pack.json",
      { cf: { cacheTtl: 30 } });
    if (res.ok) {
      const doc = await res.json();
      PACK_CACHE = { at: Date.now(), doc };
      return doc;
    }
  } catch (e) { /* fall back to whatever we had, or to KV */ }
  return PACK_CACHE.doc || null;
}

async function welcomePiece(env, entry, index) {
  const lang = entry.lang || "both";
  const kind = (entry.kinds || [])[index];
  const pack = await readPack(env);
  if (kind === "close") {
    const text = (pack && pack["close:" + lang]) || (await env.SUBS.get("welcome:close:" + lang));
    return text ? { text, key: "banner-close" } : null;
  }
  if (kind === "news") {
    const text = (pack && pack["news:" + lang]) || (await env.SUBS.get("welcome:news:" + lang));
    if (!text) return null;
    const card = (pack && pack["news:card"]) || (await env.SUBS.get("welcome:newscard"));
    return { text, key: card || null };
  }
  // A job piece always asks for the freshest role this chat has not had yet, so
  // a role that lands between two pieces is the one that goes out. The schedule
  // carries only the kind; the content is read here, at send time.
  const sent = entry.sent_uids || [];
  // Newest first, and only what this chat has not had. If everything on offer is
  // already sent, the newest one goes again: a slot is never left empty.
  for (const pass of ["unsent", "repeat"]) {
    for (const n of [1, 2]) {
      const uid = (pack && pack["job:" + n + ":uid"]) || (await env.SUBS.get("welcome:job:" + n + ":uid")) || ("slot:" + n);
      if (pass === "unsent" && sent.includes(uid)) continue;
      if (pass === "repeat" && !sent.includes(uid)) continue;
      const text = (pack && pack["job:" + n + ":" + lang]) || (await env.SUBS.get("welcome:job:" + n + ":" + lang));
      if (!text) continue;
      const card = (pack && pack["job:" + n + ":card"]) || (await env.SUBS.get("welcome:jobcard:" + n));
      return { text, key: card || null, uid };
    }
  }
  return null;
}

// The last resort for a slot with nothing behind it at all: say so plainly
// rather than let a scheduled message disappear.
function welcomeFallback(lang) {
  if (lang === "en") return "Nothing new has landed in this moment. The next role reaches you here the second it is out.";
  if (lang === "ar") return "مفيش جديد في اللحظة دي. أول وظيفة تنزل هتوصلك هنا على طول.";
  return "مفيش جديد في اللحظة دي. أول وظيفة تنزل هتوصلك هنا على طول.\n\nNothing new has landed in this moment. The next role reaches you here the second it is out.";
}

async function queueWelcome(env, chatId, sub) {
  const kinds = [];
  if (sub.jobs_on !== false) kinds.push("job:1", "job:2");
  kinds.push("close");
  if (sub.news_on !== false) kinds.push("news");
  const now = Date.now();
  const due = [];
  let at = now;
  for (let i = 0; i < kinds.length; i += 1) {
    at += WELCOME_GAPS_MS[i] || WELCOME_GAPS_MS[WELCOME_GAPS_MS.length - 1];
    due.push(new Date(at).toISOString());
  }
  const entry = {
    // The moment the welcome went out: the schedule is measured from here, and
    // keeping it makes the gap checkable afterwards instead of assumed.
    queued_at: new Date(now).toISOString(),
    chat_id: String(chatId), lang: sub.lang || "both",
    jobs_on: sub.jobs_on !== false, news_on: sub.news_on !== false,
    kinds, due, i: 0,
  };
  for (let attempt = 0; attempt < 3; attempt += 1) {
    const doc = await readWelcome(env);
    // A pack already on its way is never restarted: two taps on the last step
    // used to queue it twice, and the second entry began the pack again, so the
    // first two roles arrived a second time minutes later.
    const already = (doc.queue || []).some((r) => String(r.chat_id) === String(chatId));
    if (already) return true;
    doc.queue = (doc.queue || []).filter((r) => String(r.chat_id) !== String(chatId));
    doc.queue.push(entry);
    const put = await writeWelcome(env, doc);
    if (put && put.ok) return true;
  }
  return false;
}

// One piece per chat per pass, and the piece after it is pushed back to keep
// the ten-minute gap even when this Worker was asleep through the due time.
async function flushWelcome(env) {
  const now = Date.now();
  for (let attempt = 0; attempt < 3; attempt += 1) {
    const doc = await readWelcome(env);
    const queue = doc.queue || [];
    if (!queue.length) return 0;
    doc.pacing = doc.pacing || {};
    const keep = [];
    const claim = [];
    for (const entry of queue) {
      const due = entry.due || [];
      if (entry.i >= due.length) continue;
      if (Date.parse(due[entry.i]) > now) { keep.push(entry); continue; }
      const index = entry.i;
      // Resolve the content now, before the claim, so the record of what this
      // chat has already been sent travels with the queue entry.
      const piece = await welcomePiece(env, entry, index);
      entry.i += 1;
      if (piece && piece.uid) entry.sent_uids = (entry.sent_uids || []).concat(piece.uid);
      if (entry.i < due.length) {
        entry.due[entry.i] = new Date(now + (WELCOME_GAPS_MS[entry.i] || WELCOME_GAPS_MS[WELCOME_GAPS_MS.length - 1])).toISOString();
        keep.push(entry);
      } else {
        doc.pacing[String(entry.chat_id)] = new Date(now + DM_MIN_GAP_MIN * 60000).toISOString();
      }
      claim.push({ chat_id: entry.chat_id, entry, index, piece });
    }
    if (!claim.length) return 0;
    // Anything older than a day is no longer pacing anyone.
    const fresh = {};
    for (const [id, iso] of Object.entries(doc.pacing)) {
      if (Date.parse(iso) > now - 86400000) fresh[id] = iso;
    }
    doc.pacing = fresh;
    doc.queue = keep;
    const put = await writeWelcome(env, doc);
    if (!put || !put.ok) continue; // someone else claimed it first
    let sent = 0;
    for (const c of claim) {
      try {
        const piece = c.piece || { text: welcomeFallback(c.entry.lang || "both"), key: null };
        const link = (String(piece.text || "").match(/https?:\/\/[^\s<]+/) || [])[0] || ("uid:" + (piece.uid || ""));
        if (!(await claimDelivery(env, c.chat_id, link))) {
          console.log("welcome piece already delivered", c.chat_id, link);
          continue;
        }
        if (piece.key) await sendCard(env, c.chat_id, piece.key, piece.text, null);
        else await tg(env, "sendMessage", { chat_id: c.chat_id, text: piece.text, parse_mode: "HTML" });
        sent += 1;
      } catch (e) { console.warn("welcome piece failed", c.chat_id, e && e.message); }
    }
    return sent;
  }
  return 0;
}

// How long this chat should stay quiet before the next broadcast.
async function pacingFor(env, chatIds) {
  const doc = await readWelcome(env);
  const out = {};
  const now = Date.now();
  for (const id of chatIds) {
    const iso = doc.pacing[String(id)];
    if (iso && Date.parse(iso) > now) out[String(id)] = iso;
  }
  return out;
}

// Every message carries the design. Banners are rendered once on the Python
// side and stored in KV, so the Worker sends them by URL and keeps the text as
// the caption; the buttons ride under a short banner, never under a tall card.
// Bumped whenever a banner picture is replaced: Telegram caches a picture by
// its URL, so a new query string is what makes the new design show up.
const ASSET_VERSION = "2";

async function sendCard(env, chatId, key, text, markup) {
  const plain = { chat_id: chatId, text, parse_mode: "HTML" };
  if (markup) plain.reply_markup = markup;
  // A banner that has been sent before is sent again by its Telegram file id:
  // no six-hundred-kilobyte read, and no image for Telegram to fetch before it
  // can answer. The first send of each banner pays that once.
  if (String(key).startsWith("http")) {
    const direct = { chat_id: chatId, photo: key };
    if (text && text.length <= 1024) { direct.caption = text; direct.parse_mode = "HTML"; }
    if (markup) direct.reply_markup = markup;
    const sent = await tg(env, "sendPhoto", direct);
    if (sent && sent.ok) {
      if (!direct.caption) await tg(env, "sendMessage", plain);
      return sent;
    }
    return tg(env, "sendMessage", plain);
  }
  let fid = null;
  try { fid = await env.SUBS.get("assetfid:" + key); } catch (e) { fid = null; }
  if (!fid) {
    let has = null;
    try { has = await env.SUBS.get("asset:" + key, { type: "arrayBuffer" }); } catch (e) { has = null; }
    if (!has) return tg(env, "sendMessage", plain);
  }
  const payload = { chat_id: chatId, photo: fid || (WORKER_ORIGIN + "/asset/" + key + "?v=" + ASSET_VERSION) };
  if (text && text.length <= 1024) {
    payload.caption = text;
    payload.parse_mode = "HTML";
  }
  if (markup) payload.reply_markup = markup;
  const res = await tg(env, "sendPhoto", payload);
  if (res && res.ok) {
    if (!fid && res.result && Array.isArray(res.result.photo) && res.result.photo.length) {
      const biggest = res.result.photo[res.result.photo.length - 1].file_id;
      const work = kvPut(env, "assetfid:" + key, biggest,
        { put: { expirationTtl: 60 * 60 * 24 * 60 } });
      if (REQ_CTX) REQ_CTX.waitUntil(work); else await work;
    }
    if (!payload.caption) await tg(env, "sendMessage", plain);
    return res;
  }
  return tg(env, "sendMessage", plain);
}

// -------------------------------------------------------------- feedback ---
// A complaint, a problem or a suggestion: the type is a tap, the text is one
// message, the phone is optional and only ever comes from a share tap. Every
// record is stored so the day can be summarised, and it reaches the owner as a
// DM the moment it is sent.
const FB_TYPES = {
  c: { ar: "شكوى", en: "Complaint", emoji: "\u26A0\uFE0F" },
  p: { ar: "مشكلة", en: "Problem", emoji: "\u{1F6E0}" },
  s: { ar: "اقتراح", en: "Suggestion", emoji: "\u{1F4A1}" },
};
const FB = {
  pick: {
    ar: "عندك شكوى أو مشكلة أو اقتراح؟\nاختار النوع الأول:",
    en: "A complaint, a problem or a suggestion?\nPick the type first:",
  },
  ask: {
    ar: "اكتب كلامك في رسالة واحدة، وأنا هوصّله.\nلو تحب نرجعلك، ابعت رقمك بالزرار تحت — من غير الرقم عادي، الاسم والـ username كفاية.",
    en: "Write it in one message and I will pass it on.\nIf you want a reply, share your number with the button below - without it is fine, your name and username are enough.",
  },
  contactOk: {
    ar: "وصل الرقم. اكتب كلامك دلوقتي في رسالة واحدة.",
    en: "Got the number. Now write it in one message.",
  },
  thanks: {
    ar: "وصلني كلامك \u2705 هيتقرا وهيتعامل بجدية. مفيش وعد بوقت رد، بس مش هيضيع.",
    en: "Got it \u2705 It will be read and taken seriously. No promised reply time, but it will not be lost.",
  },
  nothing: {
    ar: "مفيش كلام لسه. ابعت /feedback تاني لو حابب.",
    en: "Nothing was pending. Send /feedback again if you like.",
  },
};
const fbLabel = (code, lang) => {
  const t = FB_TYPES[code];
  if (!t) return code;
  return lang === "ar" ? t.emoji + " " + t.ar : lang === "en" ? t.emoji + " " + t.en : t.emoji + " " + t.ar + " / " + t.en;
};
const fbPickKeyboard = () => ({
  inline_keyboard: [
    [{ text: fbLabel("c", "both"), callback_data: "fbt:c" }],
    [{ text: fbLabel("p", "both"), callback_data: "fbt:p" }],
    [{ text: fbLabel("s", "both"), callback_data: "fbt:s" }],
  ],
});
const contactKeyboard = () => ({
  keyboard: [
    [{ text: "\u{1F4F1} شارك رقمك / Share my number", request_contact: true }],
    [{ text: "من غير الرقم / Without it" }],
  ],
  resize_keyboard: true,
  one_time_keyboard: true,
});
const fbKey = (chatId) => "fb:state:" + chatId;
// Where a feedback conversation has got to. KV first; when KV refuses writes the
// state lives in the repo instead, so a complaint typed after a refused write is
// still read as a complaint instead of being answered with the help line.
async function fbState(env, chatId) {
  const raw = await env.SUBS.get(fbKey(chatId)).catch(() => null);
  if (raw) { try { return JSON.parse(raw); } catch (e) { /* fall through */ } }
  const parked = await readParkedFb(env);
  return parked[String(chatId)] || null;
}

const FB_PARKED_PATH = "data/pending_fb.json";

async function readParkedFb(env) {
  try {
    const res = await githubFile(env, "GET", null, FB_PARKED_PATH);
    if (!res.ok) return {};
    const data = await res.json();
    const parsed = JSON.parse(decodeURIComponent(escape(atob((data.content || "").replace(/\n/g, ""))))) || {};
    return parsed && typeof parsed === "object" ? parsed : {};
  } catch (e) { return {}; }
}

async function writeParkedFb(env, all) {
  try {
    let sha = null;
    const cur = await githubFile(env, "GET", null, FB_PARKED_PATH);
    if (cur.ok) { const d = await cur.json(); sha = d.sha; }
    const put = await githubFile(env, "PUT", {
      message: "parked feedback state",
      content: btoa(unescape(encodeURIComponent(JSON.stringify(all, null, 1)))),
      ...(sha ? { sha } : {}),
    }, FB_PARKED_PATH);
    return put.ok;
  } catch (e) { return false; }
}

async function parkFbState(env, chatId, st) {
  const all = await readParkedFb(env);
  all[String(chatId)] = st;
  return writeParkedFb(env, all);
}

async function clearParkedFb(env, chatId) {
  const all = await readParkedFb(env);
  if (!(String(chatId) in all)) return true;
  delete all[String(chatId)];
  return writeParkedFb(env, all);
}
function cairoStamp(date) {
  return new Intl.DateTimeFormat("en-GB", {
    timeZone: "Africa/Cairo", day: "2-digit", month: "short", year: "numeric",
    hour: "2-digit", minute: "2-digit", hour12: false,
  }).format(date) + " EET";
}

// ---------------------------------------------------------- command menus ---
// Telegram shows a chat's own command list when one is set for that chat, and the
// bot's default list otherwise. So a subscriber's menu follows the language they
// chose inside the bot, not their Telegram app language. The default list (set on
// the bot itself) is bilingual, Arabic first.
const CMD_BASE = {
  ar: { start: "\u0627\u0628\u062f\u0623", jobs: "\u0627\u0644\u0648\u0638\u0627\u064a\u0641 \u0627\u0644\u0645\u062a\u0627\u062d\u0629", settings: "\u0627\u0644\u0625\u0639\u062f\u0627\u062f\u0627\u062a \u0648\u0627\u0644\u0644\u063a\u0629", links: "\u0642\u0646\u0648\u0627\u062a\u0646\u0627", feedback: "\u0634\u0643\u0648\u0649 \u0623\u0648 \u0627\u0642\u062a\u0631\u0627\u062d", reset: "\u0627\u0645\u0633\u062d \u0628\u064a\u0627\u0646\u0627\u062a\u064a", stop: "\u0625\u064a\u0642\u0627\u0641 \u0627\u0644\u0631\u0633\u0627\u0626\u0644" },
  en: { start: "Start", jobs: "Open roles", settings: "Settings and language", links: "Our channels", feedback: "Complaint or suggestion", reset: "Erase my record", stop: "Stop messages" },
};
const CMD_ADMIN = {
  ar: { fb: "\u0627\u0644\u0634\u0643\u0627\u0648\u0649 \u0648\u0627\u0644\u0627\u0642\u062a\u0631\u0627\u062d\u0627\u062a (\u0623\u062f\u0645\u0646)", subs: "\u0627\u0644\u0645\u0634\u062a\u0631\u0643\u064a\u0646 (\u0623\u062f\u0645\u0646)", stats: "\u0627\u0644\u0646\u0647\u0627\u0631\u062f\u0629 \u0648\u0627\u0644\u0637\u0627\u0628\u0648\u0631 (\u0623\u062f\u0645\u0646)", queue: "\u0627\u0644\u0637\u0627\u0628\u0648\u0631 (\u0623\u062f\u0645\u0646)", sources: "\u062d\u0627\u0644\u0629 \u0627\u0644\u0645\u0635\u0627\u062f\u0631 (\u0623\u062f\u0645\u0646)", find: "\u062f\u0648\u0651\u0631 \u0639\u0644\u0649 \u0648\u0638\u064a\u0641\u0629 (\u0623\u062f\u0645\u0646)", pause: "\u0648\u0642\u0651\u0641 \u0627\u0644\u0642\u0646\u0627\u0629 (\u0623\u062f\u0645\u0646)", resume: "\u0634\u063a\u0651\u0644 \u0627\u0644\u0642\u0646\u0627\u0629 (\u0623\u062f\u0645\u0646)", post: "\u0627\u0646\u0634\u0631 \u0641\u064a \u0627\u0644\u0642\u0646\u0627\u0629 (\u0623\u062f\u0645\u0646)" },
  en: { subs: "Subscribers (admin)", stats: "Today and queue (admin)", queue: "Queue (admin)", sources: "Source health (admin)", find: "Search open roles (admin)", pause: "Pause channel (admin)", resume: "Resume channel (admin)", post: "Publish to channel (admin)", fb: "Feedback today (admin)" },
};
function commandsFor(lang, admin) {
  const pick2 = (table, c) => (lang === "ar" ? table.ar[c] : lang === "en" ? table.en[c] : table.ar[c] + " / " + table.en[c]);
  const out = ["start", "jobs", "settings", "links", "feedback", "reset", "stop"].map((c) => ({ command: c, description: pick2(CMD_BASE, c) }));
  if (admin) {
    for (const c of ["subs", "stats", "queue", "sources", "find", "pause", "resume", "post", "fb"]) {
      out.push({ command: c, description: pick2(CMD_ADMIN, c) });
    }
  }
  return out;
}
// A menu is cosmetic: if Telegram refuses (scope limit, old API), the chat keeps
// the default list and the flow carries on. Returns the API result for reporting.
async function applyMenu(env, chatId, lang, admin) {
  const res = await tg(env, "setMyCommands", {
    commands: commandsFor(lang || "both", Boolean(admin)),
    scope: { type: "chat", chat_id: Number(chatId) },
  });
  if (!res || !res.ok) console.warn("setMyCommands failed for", chatId, res && res.description);
  return res;
}
// The command menu is a nicety that can land a moment after the answer.
function applyMenuSoon(env, chatId, lang, admin) {
  const work = applyMenu(env, chatId, lang, admin);
  if (REQ_CTX) { REQ_CTX.waitUntil(work); return work; }
  return work;
}

async function clearMenu(env, chatId) {
  const res = await tg(env, "deleteMyCommands", { scope: { type: "chat", chat_id: Number(chatId) } });
  if (!res || !res.ok) console.warn("deleteMyCommands failed for", chatId, res && res.description);
  return res;
}

// ------------------------------------------------------------ admin views ---
const CHANNEL_ID = "-1001950257452";
// The pinned welcome: "the jobs reach you in a DM, open the bot".
const PIN_MESSAGE_ID = 368;

async function keepPinned(env) {
  const chat = await tg(env, "getChat", { chat_id: CHANNEL_ID });
  const pinned = chat && chat.ok && chat.result && chat.result.pinned_message;
  if (pinned && Number(pinned.message_id) === PIN_MESSAGE_ID) return "ok";
  const res = await tg(env, "pinChatMessage", {
    chat_id: CHANNEL_ID, message_id: PIN_MESSAGE_ID, disable_notification: true,
  });
  return res && res.ok ? "repinned" : "failed";
}
const CHANNEL_HANDLE = "EgyptHospitality1";
const REPO = "ahmdelbhnsy-svg/egypt-hospitality-jobs-bot";

async function repoJson(env, path) {
  if (!env.GH_TOKEN) return null;
  const res = await fetch("https://api.github.com/repos/" + REPO + "/contents/" + path, {
    headers: {
      authorization: "Bearer " + env.GH_TOKEN,
      accept: "application/vnd.github.raw",
      "user-agent": "egypt-hospitality-bot",
    },
  });
  if (!res.ok) return null;
  try { return JSON.parse(await res.text()); } catch (e) { return null; }
}

function cairoToday() {
  return new Intl.DateTimeFormat("en-CA", { timeZone: "Africa/Cairo",
    year: "numeric", month: "2-digit", day: "2-digit" }).format(new Date());
}

function minutesSince(iso) {
  if (!iso) return null;
  const t = Date.parse(iso);
  if (isNaN(t)) return null;
  return Math.max(0, Math.round((Date.now() - t) / 60000));
}

function waitingItems(state, items) {
  const since = (state && state.channel_since) || "";
  return Object.values(items || {})
    .filter((i) => i.kind === "jobs" && !i.channel_at && (!since || String(i.first_seen || "") >= since))
    .sort((a, b) => String(b.posted_at || "").localeCompare(String(a.posted_at || "")));
}

function shortDate(iso) {
  return iso ? String(iso).slice(0, 10) : "no date";
}

async function statsText(env) {
  const state = await repoJson(env, "data/state.json") || {};
  const items = await repoJson(env, "data/items.json") || {};
  const today = cairoToday();
  const used = state.channel_day === today ? Number(state.channel_count || 0) : 0;
  const dms = state.dm_day === today ? Number(state.dm_count || 0) : 0;
  const queue = waitingItems(state, items).length;
  const active = await countSubs(env);
  const crawlMins = minutesSince(state.last_crawl_at);
  const paused = await env.SUBS.get("admin:paused");
  const health = crawlMins === null ? "unknown" : crawlMins <= 25 ? "✅ " + crawlMins + " min ago" : "⚠️ " + crawlMins + " min ago";
  return [
    "📊 <b>Stats</b>",
    "",
    "channel today: <b>" + used + "/9</b> · " + Math.max(0, 9 - used) + " left",
    "queue waiting: <b>" + queue + "</b>",
    "subscribers active: <b>" + active + "</b>",
    "DMs today: <b>" + dms + "/9</b>",
    "crawl: " + health,
    "channel: " + (paused ? "⏸ paused since " + String(paused).slice(11, 16) + " UTC" : "▶️ running"),
  ].join("\n");
}

async function queueText(env) {
  const state = await repoJson(env, "data/state.json") || {};
  const items = await repoJson(env, "data/items.json") || {};
  const waiting = waitingItems(state, items);
  if (!waiting.length) return "📭 <b>Queue</b>\n\nNothing waiting. Everything found has been posted.";
  const lines = ["📭 <b>Queue</b> — " + waiting.length + " waiting, newest first", ""];
  for (const item of waiting.slice(0, 15)) {
    lines.push("• " + shortDate(item.posted_at) + " — " + String(item.title || "").slice(0, 50) +
      " — " + String(item.employer || "").slice(0, 34) + " — " + (item.city || "Egypt"));
  }
  if (waiting.length > 15) lines.push("", "and " + (waiting.length - 15) + " more");
  return lines.join("\n");
}

async function sourcesText(env) {
  const report = await repoJson(env, "data/sources.json");
  if (!report || !report.sources) return "🔌 <b>Sources</b>\n\nNo report yet from the last crawl.";
  const lines = ["🔌 <b>Sources</b> — last run " + String(report.at || "").slice(11, 16) + " UTC", ""];
  for (const [name, info] of Object.entries(report.sources)) {
    const mark = info.state === "live" ? "✅" : "⚠️";
    lines.push(mark + " <b>" + name + "</b> — " + (info.found || 0) + " found, " +
      (info.picked || 0) + " new" + (info.seconds ? ", " + info.seconds + "s" : "") +
      (info.state === "live" ? "" : " — " + String(info.note || "error").slice(0, 60)));
  }
  lines.push("", "🚫 <b>Not usable</b>", "ihg, hyatt, radisson — 403 to any non-browser client");
  lines.push("marriott-emea, emaar — Oracle instance holds no Egypt roles");
  lines.push("pickalbatros — single Zenats apply link, no listing");
  lines.push("jaz — jazhotels.com/careers returns 404");
  return lines.join("\n");
}

async function findText(env, keyword) {
  const items = await repoJson(env, "data/items.json") || {};
  const needle = keyword.toLowerCase();
  const rows = Object.values(items)
    .filter((i) => i.kind === "jobs" && (
      String(i.title || "").toLowerCase().includes(needle) ||
      String(i.employer || "").toLowerCase().includes(needle) ||
      String(i.city || "").toLowerCase().includes(needle)))
    .sort((a, b) => String(b.posted_at || "").localeCompare(String(a.posted_at || "")))
    .slice(0, 10);
  if (!rows.length) return "🔎 No open role matches \"" + keyword + "\".";
  const lines = ["🔎 <b>" + keyword + "</b> — " + rows.length + " match(es)", ""];
  for (const r of rows) {
    lines.push("• " + String(r.title || "").slice(0, 46) + " — " + String(r.employer || "").slice(0, 30) +
      " — " + (r.city || "Egypt") + " — " + shortDate(r.posted_at));
    if (r.url) lines.push("  " + r.url);
  }
  return lines.join("\n");
}

const DRAFTS_PATH = "data/pending_drafts.json";

async function readParkedDrafts(env) {
  try {
    const res = await githubFile(env, "GET", null, DRAFTS_PATH);
    if (!res.ok) return {};
    const data = await res.json();
    const parsed = JSON.parse(decodeURIComponent(escape(atob((data.content || "").replace(/\n/g, ""))))) || {};
    return parsed && typeof parsed === "object" ? parsed : {};
  } catch (e) { return {}; }
}

async function writeParkedDrafts(env, all) {
  try {
    let sha = null;
    const cur = await githubFile(env, "GET", null, DRAFTS_PATH);
    if (cur.ok) { const d = await cur.json(); sha = d.sha; }
    const put = await githubFile(env, "PUT", {
      message: "parked drafts",
      content: btoa(unescape(encodeURIComponent(JSON.stringify(all, null, 1)))),
      ...(sha ? { sha } : {}),
    }, DRAFTS_PATH);
    return put.ok;
  } catch (e) { return false; }
}

async function parkDraft(env, id, text) {
  const all = await readParkedDrafts(env);
  all[id] = text;
  return writeParkedDrafts(env, all);
}

async function dropParkedDraft(env, id) {
  const all = await readParkedDrafts(env);
  if (!(id in all)) return true;
  delete all[id];
  return writeParkedDrafts(env, all);
}

async function postDraft(env, chatId, text) {
  if (!text) {
    await sendCard(env, chatId, "banner-info", "Usage: /post followed by the text to publish.", null);
    return;
  }
  const id = Math.random().toString(36).slice(2, 10);
  const kept = await kvPut(env, "draft:" + id, text, { put: { expirationTtl: 3600 } });
  if (!kept) await parkDraft(env, id, text);
  await tg(env, "sendMessage", {
    chat_id: chatId,
    text: "📝 <b>Preview</b>\n\n" + text + "\n\n<i>Nothing is published until you tap Publish.</i>",
    parse_mode: "HTML",
    reply_markup: { inline_keyboard: [[
      { text: "✅ Publish to channel", callback_data: "pd:y:" + id },
      { text: "✖️ Cancel", callback_data: "pd:n:" + id },
    ]] },
  });
}


// The first message a new subscriber gets: real roles, right away, so joining
// is never followed by silence. The crawl renders the packs into KV after each
// run; the Worker only picks and sends them.
async function welcomePack(env, sub) {
  // One item per message: at most two roles, then a short closing line, then at
  // most one news item. The crawler renders every piece at crawl time, so a pack
  // always carries the current post shape - the old single bundled key is gone.
  const lang = sub.lang || "both";
  const jobsOn = sub.jobs_on !== false;
  const newsOn = sub.news_on !== false;
  const out = [];
  if (jobsOn) {
    for (const n of [1, 2]) {
      const text = await env.SUBS.get("welcome:job:" + n + ":" + lang);
      if (text) out.push({ text, key: await env.SUBS.get("welcome:jobcard:" + n) });
    }
  }
  const close = await env.SUBS.get("welcome:close:" + lang);
  if (close) out.push({ text: close, key: "banner-close" });
  if (newsOn) {
    const news = await env.SUBS.get("welcome:news:" + lang);
    if (news) out.push({ text: news, key: await env.SUBS.get("welcome:newscard") });
  }
  if (!out.length) {
    const empty = lang === "en"
      ? "Nothing is open right now. The first roles will arrive here the moment they are found."
      : lang === "ar"
        ? "مفيش وظائف متاحة دلوقتي. أول ما نلاقي وظائف جديدة هتوصلك هنا."
        : "مفيش وظائف متاحة دلوقتي. أول ما نلاقي وظائف جديدة هتوصلك هنا.\n\nNothing is open right now - the first roles will arrive here the moment they are found.";
    out.push({ text: empty, key: "banner-empty" });
  }
  return out;
}

// Under the welcome: the two things they just chose, on one line each language.
function choiceLine(sub, lang) {
  const on = ["jobs", "news", "tips", "market"].filter((k) => sub[k + "_on"] !== false);
  const chosen = sub.lang || "both";
  // One line, in one language: the language the person reads.
  if (lang === "en") {
    const name = { ar: "Arabic", en: "English", both: "Arabic and English" }[chosen];
    return "Language: " + name + " · You get: " +
      (on.length ? on.map((k) => KIND_LABELS[k].en.toLowerCase()).join(", ") : "nothing switched on");
  }
  const name = { ar: "العربية", en: "الإنجليزية", both: "عربي وإنجليزي" }[chosen];
  return "لغتك: " + name + " · بيوصلك: " +
    (on.length ? on.map((k) => KIND_LABELS[k].ar).join("، ") : "مفيش حاجة مفعّلة");
}

function welcomeText(sub) {
  const lang = sub.lang || "both";
  return pickN(TEXT.welcome, lang, 0) + "\n\n<i>" + choiceLine(sub, lang) + "</i>";
}

function feedState(sub, lang) {
  const on = (kind) => sub[kind + "_on"] !== false;
  const ar = ["jobs", "news", "tips", "market"]
    .map((k) => KIND_LABELS[k].ar + ": " + (on(k) ? "شغالة \u2705" : "مقفولة \u274C")).join(" · ");
  const en = ["jobs", "news", "tips", "market"]
    .map((k) => KIND_LABELS[k].en.toLowerCase() + ": " + (on(k) ? "on \u2705" : "off \u274C")).join(" · ");
  if (lang === "en") return en;
  if (lang === "ar") return ar;
  return ar + "\n" + en;
}

function when(iso) {
  if (!iso) return "unknown";
  const d = new Date(iso);
  if (isNaN(d.getTime())) return "unknown";
  return d.toISOString().slice(0, 10);
}

async function subsReport(env) {
  // The same merged list the broadcast uses: a person in the parked queue is a
  // subscriber, and the owner's list must not quietly leave them out.
  const all = await allSubs(env);

  const active = all.filter((s) => s.active !== false);
  const stopped = all.length - active.length;
  active.sort((a, b) => String(b.subscribed_at || "").localeCompare(String(a.subscribed_at || "")));

  const lines = [
    "\u{1F465} <b>المشتركين / Subscribers</b>",
    "",
    "نشطين / active: <b>" + active.length + "</b>",
    "بدأوا من الأول / ever started: <b>" + all.length + "</b>",
    "وقفوا / stopped: <b>" + stopped + "</b>",
    "",
  ];
  if (!active.length) {
    lines.push("مفيش مشتركين لسه. / No subscribers yet.");
  } else {
    // Telegram rejects anything over 4096 characters, so the list is cut by
    // budget, not only by count.
    let used = lines.join("\n").length;
    let shown = 0;
    for (const s of active.slice(0, 50)) {
      const line =
        (shown + 1) + ". " + (s.first_name || "unknown") +
        (s.username ? " — @" + s.username : " — no username") +
        " — " + (s.chat_id || "unknown") +
        " — " + (s.lang || "both") +
        " — jobs " + (s.jobs_on === false ? "off" : "on") +
        " — news " + (s.news_on === false ? "off" : "on") +
        " — tips " + (s.tips_on === false ? "off" : "on") +
        " — market " + (s.market_on === false ? "off" : "on") +
        " — " + when(s.subscribed_at);
      if (used + line.length + 1 > 3600) break;
      lines.push(line);
      used += line.length + 1;
      shown += 1;
    }
    if (active.length > shown) {
      lines.push("");
      lines.push("و " + (active.length - shown) + " كمان / and " + (active.length - shown) + " more");
    }
  }
  return lines.join("\n");
}

async function recordReaction(env, update) {
  // Engagement is the only signal a group gives us: it has no view counts. Both
  // shapes are handled: the channel tally and the per-member change.
  const ev = update.message_reaction_count || update.message_reaction;
  const chat = ev && ev.chat && ev.chat.id;
  const mid = ev && ev.message_id;
  if (!chat || !mid) return;
  const key2 = "react:" + chat + ":" + mid;
  let cur = {};
  try { cur = JSON.parse((await env.SUBS.get(key2)) || "{}"); } catch (e) { cur = {}; }
  const name = (r) => (r && r.type && (r.type.emoji || r.type.custom_emoji_id)) || "?";
  if (update.message_reaction_count) {
    for (const r of ev.reactions || []) cur[name(r)] = r.total_count || 0;
  } else {
    const before = new Set((ev.old_reaction || []).map(name));
    const after = new Set((ev.new_reaction || []).map(name));
    for (const e of after) if (!before.has(e)) cur[e] = (cur[e] || 0) + 1;
    for (const e of before) if (!after.has(e)) { cur[e] = Math.max(0, (cur[e] || 0) - 1); if (!cur[e]) delete cur[e]; }
  }
  cur._at = new Date().toISOString();
  // A reaction tally is nice to have, never worth a failed webhook: a refused
  // write drops the tally, and Telegram gets its 200.
  await kvPut(env, key2, JSON.stringify(cur), { put: { expirationTtl: 60 * 60 * 24 * 45 } });
}

const fbEscape = (t) => String(t || "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
const FB_SKIP = /^(\u0645\u0646 \u063a\u064a\u0631 \u0627\u0644\u0631\u0642\u0645|without it)/i;

async function deliverFeedback(env, msg, st, lang) {
  const chatId = msg.chat.id;
  const text = String(msg.text || "").trim().slice(0, 3000);
  if (!text) return;
  const type = FB_TYPES[st.type] ? st.type : "s";
  const at = new Date();
  const name = [msg.chat.first_name, msg.chat.last_name].filter(Boolean).join(" ") || "\u2014";
  const username = msg.chat.username ? "@" + msg.chat.username : "\u2014";
  const phone = st.phone || "\u0645\u0634 \u0645\u062a\u0627\u062d / not shared";
  const record = { type, text, name, username: msg.chat.username || "", phone: st.phone || "", chat_id: chatId, at: at.toISOString(), lang: lang || "both" };
  // A refused write must not lose what the person took the trouble to write.
  const stored = await kvPut(env, "fb:rec:" + at.toISOString() + ":" + chatId,
    JSON.stringify(record), { put: { expirationTtl: 60 * 60 * 24 * 120 } });
  if (!stored) await parkFeedback(env, record);
  const dayKey = "fb:day:" + cairoToday();
  let day = [];
  try { day = JSON.parse((await env.SUBS.get(dayKey)) || "[]"); } catch (e) { day = []; }
  day.push({ type, chat_id: chatId, name, at: at.toISOString() });
  const dayStored = await kvPut(env, dayKey, JSON.stringify(day), { put: { expirationTtl: 60 * 60 * 24 * 120 } });
  if (!dayStored && stored) await parkFeedback(env, record);
  const t = FB_TYPES[type];
  const body = [
    t.emoji + " <b>" + t.ar + " / " + t.en + "</b>",
    "",
    "<b>\u0645\u0646 / From:</b> " + fbEscape(name),
    "<b>\u0627\u0644\u0631\u0642\u0645 / Phone:</b> " + fbEscape(phone),
    "<b>Username:</b> " + fbEscape(username),
    "<b>Chat:</b> " + chatId,
    "<b>\u0627\u0644\u0648\u0642\u062a / When:</b> " + cairoStamp(at),
    "",
    "\u2014\u2014\u2014",
    fbEscape(text),
  ].join("\n");
  for (const owner of ADMIN_IDS) await sendCard(env, owner, "banner-feedback", body, null);
  await sendCard(env, chatId, "banner-thanks", FB.thanks.ar + "\n\n" + FB.thanks.en, { remove_keyboard: true });
  try { await env.SUBS.delete(fbKey(chatId)); } catch (e) { /* the state expires on its own */ }
  await clearParkedFb(env, chatId);
}

async function handleUpdate(env, update, ctx) {
  if (update.message_reaction || update.message_reaction_count) {
    await recordReaction(env, update);
    return;
  }
  if (update.callback_query) {
    const q = update.callback_query;
    const chatId = q.message && q.message.chat ? q.message.chat.id : null;
    if (!chatId) return;
    // Stopping the spinner and drawing the answer are independent: send the
    // answer now and let the callback answer ride behind it, so a tap costs one
    // round trip instead of two.
    const answered = tg(env, "answerCallbackQuery", { callback_query_id: q.id });
    if (REQ_CTX) REQ_CTX.waitUntil(answered); else await answered;
    let sub = await getSub(env, chatId);
    if (!sub) sub = await getParked(env, chatId);
    // The owner is an admin and a subscriber at once. His record can be missing
    // for a moment (a refused write, a fresh account), and a tap must still work.
    if (!sub && isAdmin(chatId)) {
      sub = { chat_id: String(chatId), jobs_on: true, news_on: true, lang: null, active: true };
    }
    if (!sub && !isAdmin(chatId)) {
      // Buttons live in old messages forever. After a /reset, a tap on one must
      // not quietly put the person back in the store.
      // A record that could not be written is a different story: someone who
      // started a minute ago and tapped a button is still in their signup, so
      // keep them in it. The tapped message carries its own age.
      const tappedAt = Number(q.message && q.message.date) || 0;
      const freshTap = tappedAt && (Math.floor(Date.now() / 1000) - tappedAt) < 1800;
      if (freshTap) {
        sub = { chat_id: String(chatId), jobs_on: true, news_on: true, lang: null, active: true };
      } else {
        await sendCard(env, chatId, "banner-info", TEXT.gone.ar + "\n\n" + TEXT.gone.en, null);
        return;
      }
    }
    const data = q.data || "";
    // The one question asked of someone whose jobs feed is switched off: answer
    // it in place, turn the feed on, and say so. Nothing else moves.
    if (data === "jt" || data === "jk") {
      const on = data === "jt";
      sub.jobs_on = on;
      // Record the answer itself, not just the resulting switch: "kept it off"
      // and "never answered" look the same in the toggle alone.
      sub.jobs_answer = on ? "on" : "off";
      sub.jobs_answer_at = new Date().toISOString();
      await putSub(env, chatId, sub);
      const langJ = sub.lang || "both";
      const answer = on
        ? pick({ ar: "\u2705 \u062a\u0645\u0627\u0645\u060c \u0627\u0644\u0648\u0637\u0627\u064a\u0641 \u0627\u062a\u0641\u0639\u0651\u0644\u062a.\n\u0647\u062a\u0648\u0635\u0644\u0643 \u0623\u0648\u0644 \u0645\u0627 \u062a\u0646\u0632\u0644.", en: "\u2705 Done, jobs are on.\nYou will get them as they come." }, langJ)
        : pick({ ar: "\u{1F44D} \u062a\u0645\u0627\u0645\u060c \u0633\u0627\u064a\u0628\u0647\u0627 \u0645\u0642\u0641\u0648\u0644\u0629.", en: "\u{1F44D} Kept off." }, langJ);
      if (q.message && q.message.message_id) {
        const done = await tg(env, "editMessageText", {
          chat_id: chatId, message_id: q.message.message_id, text: answer,
          parse_mode: "HTML", reply_markup: { inline_keyboard: [] },
        });
        if (done && done.ok) return;
      }
      await sendCard(env, chatId, "banner-info", answer, null);
      return;
    }
    if (data.startsWith("fbt:")) {
      const type = data.slice(4);
      if (!FB_TYPES[type]) return;
      const st = { type, at: new Date().toISOString() };
      const kept = await kvPut(env, fbKey(chatId), JSON.stringify(st),
        { put: { expirationTtl: 60 * 60 * 24 } });
      if (!kept) await parkFbState(env, chatId, st);
      await sendCard(env, chatId, "banner-feedback", FB.ask.ar + "\n\n" + FB.ask.en, contactKeyboard());
      return;
    }
    if (data.startsWith("c:")) {
      if (!isAdmin(chatId)) return;
      const was = (await env.SUBS.get("admin:contact_block").catch(() => null)) !== "off";
      const saved = await kvPut(env, "admin:contact_block", was ? "off" : "on");
      if (!saved) {
        await sendCard(env, chatId, "banner-info",
          "\u26A0\uFE0F KV refused the write, so the contact block stayed as it was. Try again after 02:00.", null);
        return;
      }
      const nowOn = !was;
      const markup = settingsKeyboard(sub);
      markup.inline_keyboard.push([
        { text: nowOn ? "📩 Contact block: ON" : "📩 Contact block: OFF", callback_data: "c:t" },
      ]);
      await tg(env, "editMessageText", {
        chat_id: chatId,
        message_id: q.message.message_id,
        text: pick(TEXT.settings, sub.lang || "both") + "\n\n" +
          (nowOn ? "📩 Contact block on: every post ends with the email line and the WhatsApp button."
                 : "📩 Contact block off: posts end at the hashtags."),
        parse_mode: "HTML",
        reply_markup: markup,
      });
      return;
    }
    if (data.startsWith("pd:")) {
      if (!isAdmin(chatId)) return;
      const parts = data.split(":");
      let draft = await env.SUBS.get("draft:" + parts[2]).catch(() => null);
      if (!draft) draft = (await readParkedDrafts(env))[parts[2]] || null;
      if (!draft) {
        await tg(env, "editMessageText", { chat_id: chatId, message_id: q.message.message_id, text: "⌛ That draft expired. Send /post again." });
        return;
      }
      if (parts[1] === "n") {
        try { await env.SUBS.delete("draft:" + parts[2]); } catch (e) { /* gone is gone */ }
        await dropParkedDraft(env, parts[2]);
        await tg(env, "editMessageText", { chat_id: chatId, message_id: q.message.message_id, text: "✖️ Cancelled. Nothing was published." });
        return;
      }
      const sent = await tg(env, "sendMessage", { chat_id: CHANNEL_ID, text: draft, parse_mode: "HTML" });
      try { await env.SUBS.delete("draft:" + parts[2]); } catch (e) { /* the TTL clears it */ }
      await dropParkedDraft(env, parts[2]);
      const msgId = sent && sent.result && sent.result.message_id;
      await tg(env, "editMessageText", {
        chat_id: chatId,
        message_id: q.message.message_id,
        text: sent && sent.ok
          ? "✅ Published.\n" + (msgId ? "https://t.me/" + CHANNEL_HANDLE + "/" + msgId : "")
          : "⚠️ Telegram refused it: " + String((sent && sent.description) || "unknown"),
      });
      return;
    }
    if (data.startsWith("l:")) {
      const wanted = data.slice(2);
      sub.lang = wanted;
      await putSub(env, chatId, sub);
      applyMenuSoon(env, chatId, sub.lang, isAdmin(chatId));
      // Always show step two, even when the language is the one already chosen:
      // someone pressing the button again expects the flow to continue, not to
      // sit there doing nothing.
      // Step two is asked in the chosen language only. In both mode it shows the
      // Arabic line then the English one, the way the rest of the bot speaks.
      const stepTwo = pick(TEXT.step2, sub.lang);
      const markup = topicKeyboard(sub.lang, sub);
      if (q.message && q.message.message_id) {
        const edited = await tg(env, "editMessageText", {
          chat_id: chatId,
          message_id: q.message.message_id,
          text: stepTwo,
          parse_mode: "HTML",
          reply_markup: markup,
        });
        if (edited && edited.ok) return;
        // Telegram refuses an edit that would change nothing; that is fine, the
        // message already shows step two.
        if (edited && /not modified/i.test(String(edited.description || ""))) return;
      }
      await sendCard(env, chatId, "banner-settings", stepTwo, markup);
    } else if (data.startsWith("f:")) {
      const choice = data.slice(2);
      sub.jobs_on = choice === "jobs" || choice === "both";
      sub.news_on = choice === "news" || choice === "both";
      await putSub(env, chatId, sub);
      applyMenuSoon(env, chatId, sub.lang, isAdmin(chatId));
      const text = welcomeText(sub);
      const edited2 = q.message && q.message.message_id
        ? await tg(env, "editMessageText", { chat_id: chatId, message_id: q.message.message_id, text, parse_mode: "HTML", reply_markup: { inline_keyboard: [] } })
        : null;
      if (!edited2 || !edited2.ok) {
        await tg(env, "sendMessage", { chat_id: chatId, text, parse_mode: "HTML" });
      }
      if (!sub.welcomed) {
        sub.welcomed = true;
        await putSub(env, chatId, sub);
        queueWelcome(env, chatId, sub).then((ok) => { if (!ok) return sendPackNow(env, chatId, sub, ctx); }).catch(() => 0);
      }
      return;
    } else if (data.startsWith("t:")) {
      const feed = data.slice(2);
      if (KIND_LABELS[feed]) sub[feed + "_on"] = sub[feed + "_on"] === false;
      await putSub(env, chatId, sub);
      const firstRun = !sub.welcomed;
      const stateText = firstRun
        ? pick(TEXT.step2, sub.lang || "both") + "\n\n" + feedState(sub, sub.lang || "both")
        : pick(TEXT.settings, sub.lang || "both") + "\n\n" + feedState(sub, sub.lang || "both");
      const board = firstRun ? topicKeyboard(sub.lang || "both", sub) : settingsKeyboard(sub);
      const redrawn = await tg(env, "editMessageText", {
        chat_id: chatId,
        message_id: q.message.message_id,
        text: stateText,
        parse_mode: "HTML",
        reply_markup: board,
      });
      if (!redrawn || !redrawn.ok) {
        await tg(env, "editMessageReplyMarkup", {
          chat_id: chatId,
          message_id: q.message.message_id,
          reply_markup: board,
        });
      }
    } else if (data === "ryes" || data === "rno") {
      if (data === "rno") {
        await sendCard(env, chatId, "banner-info", TEXT.resetNo.ar + "\n\n" + TEXT.resetNo.en, null);
        return;
      }
      const langR = (sub && sub.lang) || "both";
      await deleteSub(env, chatId);
      const unparked = removeParked(env, chatId);
      if (REQ_CTX) REQ_CTX.waitUntil(unparked); else await unparked;
      await clearMenu(env, chatId);
      await sendCard(env, chatId, "banner-info", pick(TEXT.reset, langR), null);
    } else if (data === "tall") {
      const turnOn = !allOn(sub);
      for (const k of ["jobs", "news", "tips", "market"]) sub[k + "_on"] = turnOn;
      await putSub(env, chatId, sub);
      const firstRun2 = !sub.welcomed;
      const board2 = firstRun2 ? topicKeyboard(sub.lang || "both", sub) : settingsKeyboard(sub);
      const stateText2 = (firstRun2 ? pick(TEXT.step2, sub.lang || "both") : pick(TEXT.settings, sub.lang || "both"))
        + "\n\n" + feedState(sub, sub.lang || "both");
      const redrawn2 = q.message && q.message.message_id
        ? await tg(env, "editMessageText", { chat_id: chatId, message_id: q.message.message_id, text: stateText2, parse_mode: "HTML", reply_markup: board2 })
        : null;
      if (!redrawn2 || !redrawn2.ok) {
        await tg(env, "editMessageReplyMarkup", { chat_id: chatId, message_id: q.message.message_id, reply_markup: board2 });
      }
    } else if (data === "fdone") {
      // Done on step two: keep the four toggles as they are and send the pack.
      applyMenuSoon(env, chatId, sub.lang, isAdmin(chatId));
      const text2 = welcomeText(sub);
      // The welcome is clean: the toggles stay on /settings, and the message this
      // replaces loses the keyboard it was showing.
      const edited3 = q.message && q.message.message_id
        ? await tg(env, "editMessageText", { chat_id: chatId, message_id: q.message.message_id, text: text2, parse_mode: "HTML", reply_markup: { inline_keyboard: [] } })
        : null;
      if (!edited3 || !edited3.ok) {
        await tg(env, "sendMessage", { chat_id: chatId, text: text2, parse_mode: "HTML" });
      }
      if (!sub.welcomed) {
        sub.welcomed = true;
        await putSub(env, chatId, sub);
        queueWelcome(env, chatId, sub).then((ok) => { if (!ok) return sendPackNow(env, chatId, sub, ctx); }).catch(() => 0);
      }
    }
    return;
  }

  const msg = update.message;
  if (!msg || !msg.chat) return;
  if (msg.contact) {
    const st0 = await fbState(env, msg.chat.id);
    const phone = (msg.contact.phone_number || "").trim();
    if (st0 && phone) {
      st0.phone = phone;
      await kvPut(env, fbKey(msg.chat.id), JSON.stringify(st0), { put: { expirationTtl: 60 * 60 * 24 } });
      await sendCard(env, msg.chat.id, "banner-feedback", FB.contactOk.ar + "\n\n" + FB.contactOk.en, { remove_keyboard: true });
    }
    return;
  }
  if (!msg.text) {
    // photos, stickers, voice notes: say what this bot reads instead of silence
    const s0 = await getSub(env, msg.chat.id);
    const l0 = (s0 && s0.lang) || "both";
    await sendCard(env, msg.chat.id, "banner-info", l0 === "en"
        ? "I read text only. Send /start to join, /settings to pick what you get, or /links for our channels."
        : l0 === "ar"
          ? "أنا بقرا الرسائل النصية بس. ابعت /start للاشتراك، أو /settings تختار اللي يوصلك، أو /links قنواتنا."
          : "أنا بقرا الرسائل النصية بس. ابعت /start للاشتراك، أو /settings تختار اللي يوصلك، أو /links قنواتنا.\n\nI read text only - send /start to join, /settings to pick what you get, or /links for our channels.", null);
    return;
  }
  const chatId = msg.chat.id;
  const cmd = msg.text.split(" ")[0].split("@")[0].toLowerCase();
  let sub = await getSub(env, chatId);
  const lang = (sub && sub.lang) || "both";

  const fbPending = await fbState(env, chatId);
  if (fbPending && !msg.text.startsWith("/")) {
    if (FB_SKIP.test(msg.text.trim())) {
      await tg(env, "sendMessage", {
        chat_id: chatId,
        text: FB.ask.ar.split("\n")[0] + "\n\n" + FB.ask.en.split("\n")[0],
        parse_mode: "HTML",
        reply_markup: { remove_keyboard: true },
      });
      return;
    }
    await deliverFeedback(env, msg, fbPending, lang);
    return;
  }

  if (cmd === "/start") {
    // A channel post sends people here with ?start=ch, so the press is counted
    // and the next morning it is a number instead of a guess.
    const startPayload = String(msg.text || "").split(" ").slice(1).join(" ").trim().slice(0, 32);
    sub = sub || { jobs_on: true, news_on: true };
    if (startPayload && !sub.source) sub.source = "post";
    if (!sub.subscribed_at) sub.subscribed_at = new Date().toISOString();
    sub.active = true;
    sub.username = msg.chat.username || sub.username;
    sub.first_name = msg.chat.first_name || sub.first_name;
    await putSub(env, chatId, sub);
    if (startPayload) {
      const clickKey = "click:" + cairoToday() + ":" + startPayload;
      const count = (async () => {
        const n = Number((await env.SUBS.get(clickKey)) || 0) + 1;
        await kvPut(env, clickKey, String(n), { essential: true });
      })();
      if (ctx) ctx.waitUntil(count.catch(() => 0)); else await count.catch(() => 0);
    }
    if (sub.lang) applyMenuSoon(env, chatId, sub.lang, isAdmin(chatId));
    if (!sub.lang) {
      await sendCard(env, chatId, "banner-choose", TEXT.choose, langKeyboard());
    } else {
      await sendCard(env, chatId, "banner-welcome", welcomeText(sub), null);
    }
    return;
  }
  if (cmd === "/jobs") {
    const keyword = String(msg.text || "").split(" ").slice(1).join(" ").trim();
    const lang = (sub && sub.lang) || "both";
    const jobs = await openJobs(env);
    if (!jobs || !jobs.length) {
      await sendCard(env, chatId, "banner-empty",
        lang === "en" ? "No open roles in the list right now. The next one lands here the moment it is out."
          : "مفيش وظايف في اللستة دلوقتي. أول واحدة تنزل هتوصلك هنا على طول.", null);
      return;
    }
    const rows = keyword ? filterJobs(jobs, keyword) : jobs;
    if (!rows.length) {
      await sendCard(env, chatId, "banner-empty",
        (lang === "en" ? "Nothing matches \"" : "مفيش حاجة مطابقة لـ \"") + keyword + "\". "
          + (lang === "en" ? "Try a city, a hotel or a job title." : "جرّب مدينة أو فندق أو مسمى وظيفي."), null);
      return;
    }
    await sendCard(env, chatId, "banner-jobs", jobsCaption(rows, lang, keyword), null);
    return;
  }
  if (cmd === "/feedback") {
    await sendCard(env, chatId, "banner-feedback", FB.pick.ar + "\n\n" + FB.pick.en, fbPickKeyboard());
    return;
  }
  const ADMIN_ONLY = ["/subs", "/stats", "/queue", "/sources", "/find", "/pause", "/resume", "/post", "/fb"];
  if (ADMIN_ONLY.includes(cmd) && !isAdmin(chatId)) return; // silence, always
  if (cmd === "/fb") {
    if (!isAdmin(chatId)) return;
    const dayKey = "fb:day:" + cairoToday();
    let day = [];
    try { day = JSON.parse((await env.SUBS.get(dayKey)) || "[]"); } catch (e) { day = []; }
    if (!day.length) {
      await sendCard(env, chatId, "banner-info", "\u0645\u0641\u064a\u0634 \u0634\u0643\u0627\u0648\u0649 \u0623\u0648 \u0627\u0642\u062a\u0631\u0627\u062d\u0627\u062a \u0627\u0644\u0646\u0647\u0627\u0631\u062f\u0629.\nNo feedback today.", null);
      return;
    }
    const counts = { c: 0, p: 0, s: 0 };
    for (const r of day) counts[r.type] = (counts[r.type] || 0) + 1;
    const lines = [
      "\u{1F4CB} <b>\u0627\u0644\u0634\u0643\u0627\u0648\u0649 \u0648\u0627\u0644\u0627\u0642\u062a\u0631\u0627\u062d\u0627\u062a \u0627\u0644\u0646\u0647\u0627\u0631\u062f\u0629 / Feedback today</b>",
      "",
      "\u0627\u0644\u0625\u062c\u0645\u0627\u0644\u064a / total: <b>" + day.length + "</b>",
      "\u26A0\uFE0F \u0634\u0643\u0627\u0648\u0649 / complaints: " + (counts.c || 0),
      "\u{1F6E0} \u0645\u0634\u0627\u0643\u0644 / problems: " + (counts.p || 0),
      "\u{1F4A1} \u0627\u0642\u062a\u0631\u0627\u062d\u0627\u062a / suggestions: " + (counts.s || 0),
      "",
    ];
    for (const r of day.slice(-8)) {
      const t = FB_TYPES[r.type] || FB_TYPES.s;
      lines.push(t.emoji + " " + fbEscape(r.name || "") + " \u00b7 " + cairoStamp(new Date(r.at)));
    }
    await sendCard(env, chatId, "banner-info", lines.join("\n"), null);
    return;
  }
  if (cmd === "/stats") {
    await sendCard(env, chatId, "banner-info", await statsText(env), null);
    return;
  }
  if (cmd === "/queue") {
    await sendCard(env, chatId, "banner-info", await queueText(env), null);
    return;
  }
  if (cmd === "/sources") {
    await sendCard(env, chatId, "banner-info", await sourcesText(env), null);
    return;
  }
  if (cmd === "/find") {
    const keyword = msg.text.split(" ").slice(1).join(" ").trim();
    if (!keyword) {
      await sendCard(env, chatId, "banner-info", "Usage: /find keyword (title, venue or city).", null);
      return;
    }
    await sendCard(env, chatId, "banner-info", await findText(env, keyword), null);
    return;
  }
  if (cmd === "/pause") {
    const already = await env.SUBS.get("admin:paused");
    if (already) {
      await sendCard(env, chatId, "banner-info", "⏸ Already paused since " + String(already).slice(11, 16) + " UTC.", null);
      return;
    }
    const at = new Date().toISOString();
    await env.SUBS.put("admin:paused", at);
    await sendCard(env, chatId, "banner-info", "⏸ <b>Channel posting paused</b>\n\nSince " + at.slice(11, 16) + " UTC.\nThe crawl keeps running and nothing is lost; /resume starts posting again.", null);
    return;
  }
  if (cmd === "/resume") {
    const was = await env.SUBS.get("admin:paused");
    await env.SUBS.delete("admin:paused");
    await sendCard(env, chatId, "banner-info", was ? "▶️ <b>Posting resumed</b>\n\nWas paused since " + String(was).slice(11, 16) + " UTC." : "▶️ Posting was not paused.", null);
    return;
  }
  if (cmd === "/post") {
    const body = msg.text.replace(/^\/post(@\w+)?\s*/i, "").trim();
    await postDraft(env, chatId, body);
    return;
  }
  if (cmd === "/subs") {
    // Admin only, and silence for everyone else: no reply, no refusal, no hint
    // that the command exists.
    if (!isAdmin(chatId)) return;
    const report = await subsReport(env);
    await sendCard(env, chatId, "banner-info", report, null);
    return;
  }
  if (cmd === "/reset") {
    if (!sub) sub = await getParked(env, chatId);
    if (!sub) {
      await sendCard(env, chatId, "banner-info", TEXT.gone.ar + "\n\n" + TEXT.gone.en, null);
      return;
    }
    // Nothing is erased until the person taps the confirmation: this is the one
    // command that destroys a record, so it never happens on a single tap.
    await sendCard(env, chatId, "banner-info", TEXT.resetAsk.ar + "\n\n" + TEXT.resetAsk.en, {
      inline_keyboard: [[
        { text: "\u{1F5D1} متأكد؟ / Yes, erase", callback_data: "ryes" },
        { text: "\u21A9\uFE0F إلغاء / Cancel", callback_data: "rno" },
      ]],
    });
    return;
  }
  if (cmd === "/stop") {
    if (sub) { sub.active = false; await putSub(env, chatId, sub); }
    await sendCard(env, chatId, "banner-info", pick(TEXT.stopped, lang), null);
    return;
  }
  if (cmd === "/settings") {
    sub = sub || (await putSub(env, chatId, { jobs_on: true, news_on: true, active: true }));
    const markup = settingsKeyboard(sub);
    if (isAdmin(chatId)) {
      const on = (await env.SUBS.get("admin:contact_block")) !== "off";
      markup.inline_keyboard.push([
        { text: on ? "📩 Contact block: ON" : "📩 Contact block: OFF", callback_data: "c:t" },
      ]);
    }
    await sendCard(env, chatId, "banner-settings", pick(TEXT.settings, lang), markup);
    return;
  }
  if (cmd === "/links") {
    await sendCard(env, chatId, "banner-links", pick(TEXT.links, lang), linksKeyboard());
    return;
  }
  await sendCard(env, chatId, "banner-info", pick(TEXT.help, lang), null);
}


// The collection run lives in GitHub Actions (Python). GitHub's own scheduler
// never fired the 5-minute cron on this repo, so the Worker's cron trigger
// starts the run instead.
async function startCrawlRun(env) {
  if (!env.GH_TOKEN) return "no token";
  const r = await fetch("https://api.github.com/repos/ahmdelbhnsy-svg/egypt-hospitality-jobs-bot/actions/workflows/bot.yml/dispatches", {
    method: "POST",
    headers: {
      authorization: "Bearer " + env.GH_TOKEN,
      accept: "application/vnd.github+json",
      "user-agent": "egypt-hospitality-bot",
      "content-type": "application/json",
    },
    body: JSON.stringify({ ref: "main" }),
  });
  return "dispatch " + r.status;
}

function labelFor(update) {
  if (update && update.callback_query) return "tap:" + String((update.callback_query.data || "")).slice(0, 20);
  const t = (update && update.message && update.message.text) || "";
  return "cmd:" + (t ? t.split(" ")[0].split("@")[0] : "[other]");
}

export default {
  async scheduled(event, env, ctx) {
    const cron = (event && event.cron) || "";
    ctx.waitUntil(flushWelcome(env).catch(() => 0));
    // The per-minute wake exists for the welcome queue alone; only the
    // five-minute one starts a crawl.
    if (cron.indexOf("* * * * *") === 0) return;
    // The welcome post that sends people to the bot has to stay on top: if
    // someone unpins it, the next five-minute pass puts it back.
    ctx.waitUntil(keepPinned(env).catch(() => "failed"));
    ctx.waitUntil(startCrawlRun(env));
  },
  async fetch(request, env, ctx) {
    const url = new URL(request.url);

    // The crawl reads the subscriber list here.
    if (url.pathname === "/subs") {
      if (request.headers.get("x-bot-secret") !== env.SHARED_SECRET) {
        return new Response("forbidden", { status: 403 });
      }
      // KV plus the parked queue, from the one function that builds it.
      const out = (await allSubs(env)).filter((r) => r.active !== false)
        .map((r) => ({ chat_id: String(r.chat_id), lang: r.lang || "both",
          jobs_on: r.jobs_on !== false, news_on: r.news_on !== false,
          tips_on: r.tips_on !== false, market_on: r.market_on !== false,
          parked: Boolean(r.parked), neon: Boolean(r.neon), first_name: r.first_name || "",
          username: r.username || "", subscribed_at: r.subscribed_at || "" }));
      const pacing = await pacingFor(env, out.map((r) => r.chat_id));
      for (const row of out) if (pacing[String(row.chat_id)]) row.next_at = pacing[String(row.chat_id)];
      return Response.json({ count: out.length, subscribers: out });
    }

    // Deleting by explicit id only: a guessed id can take a person's own message
    // with it, so nothing here ever guesses.
    if (url.pathname === "/admin/del") {
      if (request.headers.get("x-bot-secret") !== env.SHARED_SECRET) {
        return new Response("forbidden", { status: 403 });
      }
      const chat = url.searchParams.get("chat");
      const ids = String(url.searchParams.get("ids") || "").split(",").map((x) => x.trim()).filter(Boolean);
      if (!chat || !ids.length) {
        return Response.json({ ok: false, reason: "chat and ids are both required" }, { status: 400 });
      }
      const deleted = [];
      for (const id of ids) {
        const res = await tg(env, "deleteMessage", { chat_id: chat, message_id: Number(id) });
        deleted.push({ id, ok: Boolean(res && res.ok), description: (res && res.description) || "" });
      }
      return Response.json({ chat, deleted });
    }

    if (url.pathname === "/admin/sent") {
      if (request.headers.get("x-bot-secret") !== env.SHARED_SECRET) {
        return new Response("forbidden", { status: 403 });
      }
      const chat = url.searchParams.get("chat") || "";
      const out = [];
      let cursor;
      do {
        const page = await env.SUBS.list({ prefix: "sent:" + chat + ":", cursor, limit: 1000 });
        for (const k of page.keys) out.push(k.name.slice(("sent:" + chat + ":").length));
        cursor = page.list_complete ? null : page.cursor;
      } while (cursor);
      return Response.json({ chat, ids: out });
    }

    if (url.pathname === "/admin/timing") {
      if (request.headers.get("x-bot-secret") !== env.SHARED_SECRET) {
        return new Response("forbidden", { status: 403 });
      }
      return Response.json({ count: TIMINGS.length, timings: TIMINGS });
    }

    // A hand on the welcome queue: run one pass now and say what it did.
    if (url.pathname === "/admin/flush") {
      if (request.headers.get("x-bot-secret") !== env.SHARED_SECRET) {
        return new Response("forbidden", { status: 403 });
      }
      try {
        const sent = await flushWelcome(env);
        const doc = await readWelcome(env);
        return Response.json({ sent, error: null, queue: doc.queue.map((q) => ({ chat: q.chat_id, i: q.i, due: q.due })) });
      } catch (e) {
        return Response.json({ sent: 0, error: String((e && e.stack) || e) });
      }
    }

    // One call re-applies the subscriber menu to every chat that has one: the
    // per-chat scope for people in KV, the parked ones too, and the default
    // scope that anything else falls back to.
    if (url.pathname === "/admin/menu") {
      if (request.headers.get("x-bot-secret") !== env.SHARED_SECRET) {
        return new Response("forbidden", { status: 403 });
      }
      const chats = new Map();
      for (const row of await allSubs(env)) chats.set(String(row.chat_id), row.lang || "both");
      const base = await tg(env, "setMyCommands", { commands: commandsFor("both", false) });
      let applied = 0;
      for (const [chatId, lang] of chats) {
        const res = await applyMenu(env, chatId, lang, isAdmin(chatId));
        if (res && res.ok) applied += 1;
      }
      return Response.json({
        default_ok: Boolean(base && base.ok), chats: chats.size, applied,
        subscriber_menu: commandsFor("both", false).map((c) => "/" + c.command),
      });
    }

    if (url.pathname === "/admin/state") {
      if (request.headers.get("x-bot-secret") !== env.SHARED_SECRET) {
        return new Response("forbidden", { status: 403 });
      }
      const pausedAt = await env.SUBS.get("admin:paused");
      const neon = await neonSql(env, "select count(*) as n from subs");
      const contact = await env.SUBS.get("admin:contact_block");
      const today = cairoToday();
      const clicks = {};
      const clickKeys = await env.SUBS.list({ prefix: "click:" + today + ":", limit: 50 });
      for (const k of clickKeys.keys) {
        clicks[k.name.slice(("click:" + today + ":").length)] = Number((await env.SUBS.get(k.name)) || 0);
      }
      return Response.json({
        paused: Boolean(pausedAt),
        paused_at: pausedAt || null,
        contact_block: contact !== "off",
        neon: neon && neon.rows && neon.rows[0] ? Number(neon.rows[0].n) : null,
        clicks,
      });
    }

    if (url.pathname === "/claim" && request.method === "POST") {
      if (request.headers.get("x-bot-secret") !== env.SHARED_SECRET) {
        return new Response("forbidden", { status: 403 });
      }
      const body = await request.json().catch(() => null);
      if (!body || !body.chat_id || !body.url) {
        return Response.json({ ok: false, reason: "chat_id and url are both required" }, { status: 400 });
      }
      return Response.json({ ok: await claimDelivery(env, body.chat_id, body.url) });
    }

    if (url.pathname === "/welcome" && request.method === "POST") {
      if (request.headers.get("x-bot-secret") !== env.SHARED_SECRET) {
        return new Response("forbidden", { status: 403 });
      }
      const packs = await request.json().catch(() => null);
      if (!packs) return new Response("bad", { status: 400 });
      for (const [key, text] of Object.entries(packs)) {
        await kvPut(env, "welcome:" + key, String(text || ""));
      }
      return Response.json({ ok: true, keys: Object.keys(packs).length });
    }

    if (url.pathname === "/reactions") {
      if (request.headers.get("x-bot-secret") !== env.SHARED_SECRET) return new Response("forbidden", { status: 403 });
      const chat = url.searchParams.get("chat") || "-1001950257452";
      const prefix = "react:" + chat + ":";
      const list = await env.SUBS.list({ prefix, limit: 200 });
      const out = [];
      for (const k of list.keys) {
        let counts = {};
        try { counts = JSON.parse((await env.SUBS.get(k.name)) || "{}"); } catch (e) { counts = {}; }
        out.push({ message_id: k.name.slice(prefix.length), counts });
      }
      return Response.json({ chat, reactions: out });
    }
    if (url.pathname.startsWith("/asset/")) {
      const key = url.pathname.slice("/asset/".length);
      const buf = await env.SUBS.get("asset:" + key, { type: "arrayBuffer" });
      if (!buf) return new Response("not found", { status: 404 });
      return new Response(buf, {
        headers: { "content-type": "image/png", "cache-control": "public, max-age=86400" },
      });
    }
    if (url.pathname === "/asset" && request.method === "POST") {
      if (request.headers.get("x-bot-secret") !== env.SHARED_SECRET) {
        return new Response("forbidden", { status: 403 });
      }
      const key = url.searchParams.get("key");
      if (!key) return new Response("bad", { status: 400 });
      const buf = await request.arrayBuffer();
      const stored = await kvPut(env, "asset:" + key, buf);
      return Response.json({ ok: stored, key, bytes: buf.byteLength, skipped: !stored });
    }
    if (url.pathname === "/subscribe" && request.method === "POST") {
      // The crawler replays parked subscribers through here once KV accepts
      // writes again.
      if (request.headers.get("x-bot-secret") !== env.SHARED_SECRET) {
        return new Response("forbidden", { status: 403 });
      }
      const sub = await request.json().catch(() => null);
      if (!sub || !sub.chat_id) return new Response("bad", { status: 400 });
      // Neon is the durable store: a replay that reaches it has landed, even
      // while KV is still refusing writes.
      const neonOk = await neonPutSub(env, {
        chat_id: String(sub.chat_id), first_name: sub.first_name || "", username: sub.username || "",
        lang: sub.lang || "both", jobs_on: sub.jobs_on !== false, news_on: sub.news_on !== false,
        tips_on: sub.tips_on !== false, market_on: sub.market_on !== false,
        active: sub.active !== false, subscribed_at: sub.subscribed_at || "",
      }).catch(() => false);
      let kvOk = false;
      try {
        await kvPut(env, key(sub.chat_id), JSON.stringify(sub), { essential: true });
        kvOk = true;
      } catch (e) { /* Neon already holds it */ }
      if (!neonOk && !kvOk) {
        return Response.json({ ok: false, reason: "both stores refused" }, { status: 503 });
      }
      return Response.json({ ok: true, chat_id: String(sub.chat_id), neon: neonOk, kv: kvOk });
    }
    if (url.pathname === "/migrate" && request.method === "POST") {
      // One-off: copy every subscriber out of KV into D1. Idempotent, so running
      // it twice is harmless; it reports what it found on each side.
      if (request.headers.get("x-bot-secret") !== env.SHARED_SECRET) {
        return new Response("forbidden", { status: 403 });
      }
      if (!env.DB) return new Response("no D1 binding", { status: 400 });
      const fromKv = await listSubs({ SUBS: env.SUBS });
      let moved = 0;
      for (const sub of fromKv) {
        try {
          await putSub({ SUBS: env.SUBS, DB: env.DB }, sub.chat_id, sub);
          moved += 1;
        } catch (e) {
          console.warn("migrate: failed for", sub.chat_id, e && e.message);
        }
      }
      const inDb = await env.DB.prepare("SELECT COUNT(*) AS n FROM subs").first();
      return Response.json({
        kv_count: fromKv.length,
        migrated: moved,
        d1_count: (inDb && inDb.n) || 0,
      });
    }
    if (url.pathname === "/kv" && request.method === "POST") {
      if (request.headers.get("x-bot-secret") !== env.SHARED_SECRET) {
        return new Response("forbidden", { status: 403 });
      }
      const key = url.searchParams.get("key");
      if (!key) return new Response("bad", { status: 400 });
      const stored = await kvPut(env, key, await request.text());
      return Response.json({ ok: stored, key });
    }
    if (url.pathname === "/admin/wq") {
      if (request.headers.get("x-bot-secret") !== env.SHARED_SECRET) {
        return new Response("forbidden", { status: 403 });
      }
      const out = {};
      const res = await githubFile(env, "GET", null, WELCOME_PATH);
      out.get_status = res.status;
      if (res.ok) {
        const data = await res.json();
        out.sha = String(data.sha || "").slice(0, 8);
        const doc = ghDecode(data);
        out.queue = (doc.queue || []).length;
        out.pacing = Object.keys(doc.pacing || {}).length;
        // Read-only: a probe that writes leaves a commit behind on every call.
        out.chats = (doc.queue || []).map((r) => String(r.chat_id));
      } else {
        out.get_body = (await res.text()).slice(0, 400);
      }
      return Response.json(out);
    }

    if (url.pathname === "/log") {
      if (request.headers.get("x-bot-secret") !== env.SHARED_SECRET) {
        return new Response("forbidden", { status: 403 });
      }
      // Names carry an ISO timestamp, so sorting the keys and reading only the
      // newest ones keeps this endpoint fast: reading all 400+ entries made it
      // take over 25 seconds and burned the KV read budget.
      const names = [];
      let cursor;
      do {
        const page = await env.SUBS.list({ cursor, limit: 1000, prefix: "log:" });
        for (const k of page.keys) names.push(k.name);
        cursor = page.list_complete ? null : page.cursor;
      } while (cursor);
      names.sort();
      const want = Math.max(1, Math.min(300, Number(url.searchParams.get("limit") || 60)));
      const raw = await Promise.all(names.slice(-want).map((n) => env.SUBS.get(n)));
      const events = [];
      for (const body of raw) {
        if (!body) continue;
        try { events.push(JSON.parse(body)); } catch (e) { /* skip a broken entry */ }
      }
      return Response.json({ count: names.length, events });
    }

    if (request.method !== "POST") return new Response("ok");

    if (request.headers.get("x-telegram-bot-api-secret-token") !== env.WEBHOOK_SECRET) {
      return new Response("forbidden", { status: 403 });
    }
    REQ_CTX = ctx || null;
    CALLS = [];
    const tStart = Date.now();
    const update = await request.json().catch(() => null);
    if (!update) return new Response("bad request", { status: 400 });
    const m0 = update.message;
    const q0 = update.callback_query;
    logEvent(env, "in", m0
      ? { chat: String(m0.chat && m0.chat.id), text: String(m0.text || (m0.photo ? "[photo]" : m0.sticker ? "[sticker]" : "[other]")).slice(0, 900) }
      : { chat: String(q0 && q0.message && q0.message.chat && q0.message.chat.id), text: "[" + String(q0 && q0.data) + "]" });
    const tHandled = Date.now();
    try {
      await handleUpdate(env, update, ctx);
    } catch (err) {
      markTiming(labelFor(update), tStart, { failed: String((err && err.message) || err) });
      const alert = tg(env, "sendMessage", {
        chat_id: ADMIN_CHAT_ID,
        text: "\u26A0\uFE0F " + labelFor(update) + " failed: " + String((err && err.message) || err).slice(0, 300),
      });
      if (ctx) ctx.waitUntil(alert); else await alert;
      return new Response("error", { status: 500 });
    }
    markTiming(labelFor(update), tStart, { handled: tHandled - tStart });
    if (request.headers.get("x-timing") === "1") {
      return Response.json({
        label: labelFor(update),
        total_ms: Date.now() - tStart,
        handled_ms: tHandled - tStart,
        calls: CALLS || [],
      });
    }
    return new Response("ok");
  },
};
