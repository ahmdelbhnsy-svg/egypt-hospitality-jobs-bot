// Egypt Hospitality bot - inbound side.
// Telegram posts every update here; we answer in milliseconds.
// Subscribers live in KV (key sub:<chat_id>). The crawl on GitHub Actions
// reads them through GET /subs with the shared secret and sends the posts.

const API = (env, m) => `https://api.telegram.org/bot${env.BOT_TOKEN}/${m}`;

async function tg(env, method, payload) {
  const res = await fetch(API(env, method), {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(payload),
  });
  return res.json().catch(() => ({}));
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

const langKeyboard = () => ({
  inline_keyboard: [[
    { text: "العربية", callback_data: "l:ar" },
    { text: "English", callback_data: "l:en" },
    { text: "الاتنين / Both", callback_data: "l:both" },
  ]],
});

function settingsKeyboard(sub) {
  const lang = sub.lang || "both";
  const jobs = sub.jobs_on !== false;
  const news = sub.news_on !== false;
  const label = (code, text) => ({ text: code === lang ? "• " + text : text, callback_data: "l:" + code });
  return {
    inline_keyboard: [
      [label("ar", "العربية"), label("en", "English"), label("both", "الاتنين / Both")],
      [
        { text: jobs ? "وظائف ✅" : "وظائف ❌", callback_data: "t:jobs" },
        { text: news ? "أخبار ✅" : "أخبار ❌", callback_data: "t:news" },
      ],
    ],
  };
}

const TEXT = {
  choose: "\u{1F30D} <b>اختار اللغة / Choose your language</b>\n\nهبعتلك الرسائل بأي لغة تحب. تقدر تغيّرها في أي وقت من /settings.",
  welcome: {
    ar: (n) => "\u{1F3E8} <b>أهلاً بيك في Egypt Hospitality</b>\n\nهبعتلك وظائف الضيافة الجديدة في مصر، وأخبار القطاع، أول ما تنزل.\n\n• /settings تغيّر اللغة أو تختار وظائف بس أو أخبار بس\n• /links كل قنواتنا\n• /stop توقف الرسائل، و/start ترجع تشترك\n\nمشتركين معانا دلوقتي: <b>" + n + "</b>",
    en: (n) => "\u{1F3E8} <b>Welcome to Egypt Hospitality</b>\n\nI will send you new hospitality jobs in Egypt and industry news as soon as they are published.\n\n• /settings to change your language, or take jobs only or news only\n• /links all our channels\n• /stop to pause, /start to join again\n\nSubscribers so far: <b>" + n + "</b>",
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
  help: {
    ar: "<b>البوت بيعمل إيه؟</b>\nبيراقب صفحات التوظيف الرسمية للفنادق ومجموعات الضيافة في مصر، ومواقع الأخبار المصرية، وأول ما ينزل جديد بيبعتهولك هنا.\n\n/start الاشتراك\n/settings اللغة والاختيارات\n/links قنواتنا\n/stop إيقاف الرسائل",
    en: "<b>What this bot does</b>\nIt watches the official careers sites of hotel groups in Egypt and Egyptian news feeds, and sends you anything new here.\n\n/start subscribe\n/settings language and feeds\n/links our channels\n/stop stop messages",
  },
};

const pick = (obj, lang) => obj[lang === "en" ? "en" : "ar"] || obj.ar;
const key = (chatId) => "sub:" + chatId;

async function getSub(env, chatId) {
  const raw = await env.SUBS.get(key(chatId));
  return raw ? JSON.parse(raw) : null;
}

async function putSub(env, chatId, sub) {
  sub.chat_id = String(chatId);
  sub.updated_at = new Date().toISOString();
  await env.SUBS.put(key(chatId), JSON.stringify(sub));
  return sub;
}

async function countSubs(env) {
  let n = 0;
  let cursor;
  do {
    const page = await env.SUBS.list({ cursor, limit: 1000 });
    n += page.keys.filter((k) => !k.name.includes(":off:")).length;
    cursor = page.list_complete ? null : page.cursor;
  } while (cursor);
  return n;
}

async function handleUpdate(env, update) {
  if (update.callback_query) {
    const q = update.callback_query;
    const chatId = q.message && q.message.chat ? q.message.chat.id : null;
    if (!chatId) return;
    await tg(env, "answerCallbackQuery", { callback_query_id: q.id });
    let sub = (await getSub(env, chatId)) || { jobs_on: true, news_on: true };
    const data = q.data || "";
    if (data.startsWith("l:")) {
      sub.lang = data.slice(2);
      await putSub(env, chatId, sub);
      const n = await countSubs(env);
      await tg(env, "sendMessage", {
        chat_id: chatId,
        text: pick(TEXT.welcome, sub.lang)(n),
        parse_mode: "HTML",
        reply_markup: settingsKeyboard(sub),
      });
    } else if (data.startsWith("t:")) {
      const feed = data.slice(2);
      if (feed === "jobs") sub.jobs_on = sub.jobs_on === false;
      if (feed === "news") sub.news_on = sub.news_on === false;
      await putSub(env, chatId, sub);
      await tg(env, "editMessageReplyMarkup", {
        chat_id: chatId,
        message_id: q.message.message_id,
        reply_markup: settingsKeyboard(sub),
      });
    }
    return;
  }

  const msg = update.message;
  if (!msg || !msg.chat || !msg.text) return;
  const chatId = msg.chat.id;
  const cmd = msg.text.split(" ")[0].split("@")[0].toLowerCase();
  let sub = await getSub(env, chatId);
  const lang = (sub && sub.lang) || "both";

  if (cmd === "/start") {
    sub = sub || { jobs_on: true, news_on: true };
    sub.active = true;
    sub.username = msg.chat.username || sub.username;
    sub.first_name = msg.chat.first_name || sub.first_name;
    await putSub(env, chatId, sub);
    if (!sub.lang) {
      await tg(env, "sendMessage", { chat_id: chatId, text: TEXT.choose, parse_mode: "HTML", reply_markup: langKeyboard() });
    } else {
      const n = await countSubs(env);
      await tg(env, "sendMessage", { chat_id: chatId, text: pick(TEXT.welcome, lang)(n), parse_mode: "HTML", reply_markup: settingsKeyboard(sub) });
    }
    return;
  }
  if (cmd === "/stop") {
    if (sub) { sub.active = false; await putSub(env, chatId, sub); }
    await tg(env, "sendMessage", { chat_id: chatId, text: pick(TEXT.stopped, lang), parse_mode: "HTML" });
    return;
  }
  if (cmd === "/settings") {
    sub = sub || (await putSub(env, chatId, { jobs_on: true, news_on: true, active: true }));
    await tg(env, "sendMessage", { chat_id: chatId, text: pick(TEXT.settings, lang), parse_mode: "HTML", reply_markup: settingsKeyboard(sub) });
    return;
  }
  if (cmd === "/links") {
    await tg(env, "sendMessage", { chat_id: chatId, text: pick(TEXT.links, lang), parse_mode: "HTML", reply_markup: linksKeyboard() });
    return;
  }
  await tg(env, "sendMessage", { chat_id: chatId, text: pick(TEXT.help, lang), parse_mode: "HTML" });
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

export default {
  async scheduled(event, env, ctx) {
    ctx.waitUntil(startCrawlRun(env));
  },
  async fetch(request, env) {
    const url = new URL(request.url);

    // The crawl reads the subscriber list here.
    if (url.pathname === "/subs") {
      if (request.headers.get("x-bot-secret") !== env.SHARED_SECRET) {
        return new Response("forbidden", { status: 403 });
      }
      const out = [];
      let cursor;
      do {
        const page = await env.SUBS.list({ cursor, limit: 1000 });
        for (const k of page.keys) {
          const raw = await env.SUBS.get(k.name);
          if (!raw) continue;
          const sub = JSON.parse(raw);
          if (sub.active !== false) out.push({ chat_id: sub.chat_id, lang: sub.lang || "both", jobs_on: sub.jobs_on !== false, news_on: sub.news_on !== false });
        }
        cursor = page.list_complete ? null : page.cursor;
      } while (cursor);
      return Response.json({ count: out.length, subscribers: out });
    }

    if (request.method !== "POST") return new Response("ok");

    if (request.headers.get("x-telegram-bot-api-secret-token") !== env.WEBHOOK_SECRET) {
      return new Response("forbidden", { status: 403 });
    }
    const update = await request.json().catch(() => null);
    if (!update) return new Response("bad request", { status: 400 });
    try {
      await handleUpdate(env, update);
    } catch (err) {
      return new Response("error", { status: 500 });
    }
    return new Response("ok");
  },
};
