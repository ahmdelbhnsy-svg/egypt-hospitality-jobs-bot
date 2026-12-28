CREATE TABLE IF NOT EXISTS subs (
  chat_id       TEXT PRIMARY KEY,
  lang          TEXT,
  jobs_on       INTEGER NOT NULL DEFAULT 1,
  news_on       INTEGER NOT NULL DEFAULT 1,
  tips_on       INTEGER NOT NULL DEFAULT 1,
  market_on     INTEGER NOT NULL DEFAULT 1,
  active        INTEGER NOT NULL DEFAULT 1,
  username      TEXT,
  first_name    TEXT,
  subscribed_at TEXT,
  welcomed      INTEGER NOT NULL DEFAULT 0,
  updated_at    TEXT
);
CREATE INDEX IF NOT EXISTS subs_active ON subs (active);
