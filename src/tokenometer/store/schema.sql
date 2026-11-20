-- Schema version 1 (Pflichtenheft §4). Timestamps are UTC ISO 8601 text ending in Z.

CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);

CREATE TABLE IF NOT EXISTS source_files (
  path TEXT PRIMARY KEY,
  source TEXT NOT NULL,
  size INTEGER,
  mtime_ns INTEGER,
  read_offset INTEGER,
  first_seen TEXT,
  last_ingest TEXT,
  missing_since TEXT,
  tail_hash TEXT                   -- schema 5: hash of the bytes just before read_offset (replaced-file check)
);

CREATE TABLE IF NOT EXISTS sessions (
  session_key TEXT PRIMARY KEY,
  source TEXT NOT NULL,
  category TEXT NOT NULL,
  project_key TEXT,
  cwd TEXT,
  title TEXT,
  entrypoint TEXT,
  is_background INTEGER NOT NULL DEFAULT 0,
  first_ts TEXT,
  last_ts TEXT
);

CREATE TABLE IF NOT EXISTS usage (
  uid TEXT PRIMARY KEY,
  source TEXT NOT NULL,
  category TEXT NOT NULL,
  session_key TEXT NOT NULL,
  project_key TEXT,
  ts TEXT NOT NULL,
  model TEXT NOT NULL,
  requested_model TEXT,
  effort TEXT,
  effort_source TEXT NOT NULL DEFAULT 'unknown',
  input INTEGER NOT NULL DEFAULT 0,
  output INTEGER NOT NULL DEFAULT 0,
  cache_write_5m INTEGER NOT NULL DEFAULT 0,
  cache_write_1h INTEGER NOT NULL DEFAULT 0,
  cache_read INTEGER NOT NULL DEFAULT 0,
  thinking INTEGER NOT NULL DEFAULT 0,
  web_search INTEGER NOT NULL DEFAULT 0,
  web_fetch INTEGER NOT NULL DEFAULT 0,
  speed TEXT,
  service_tier TEXT,
  is_sidechain INTEGER NOT NULL DEFAULT 0,
  is_copy INTEGER NOT NULL DEFAULT 0,
  estimated INTEGER NOT NULL DEFAULT 0,
  client_version TEXT,
  source_path TEXT,
  raw_project_key TEXT             -- schema 5: project of the line's cwd; project_key is it mapped to a root
);
CREATE INDEX IF NOT EXISTS usage_ts ON usage(ts);
CREATE INDEX IF NOT EXISTS usage_session ON usage(session_key);
CREATE INDEX IF NOT EXISTS usage_project ON usage(project_key);

CREATE TABLE IF NOT EXISTS activity (
  session_key TEXT NOT NULL,
  ts TEXT NOT NULL,
  kind TEXT NOT NULL,  -- turn_end | working
  PRIMARY KEY (session_key, ts, kind)
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS projects (
  project_key TEXT PRIMARY KEY,
  display_name TEXT,
  path TEXT,
  label TEXT,
  hidden INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS plan_usage (
  org_hash TEXT NOT NULL,
  t TEXT NOT NULL,
  five_hour REAL,
  seven_day REAL,
  extra REAL,
  resets_five_hour TEXT,
  resets_seven_day TEXT,
  source TEXT NOT NULL,
  PRIMARY KEY (org_hash, t, source)
);

CREATE TABLE IF NOT EXISTS audit_results (   -- schema 3 (S3): Cowork audit.jsonl result lines, numbers only
  uuid TEXT PRIMARY KEY,
  session_key TEXT NOT NULL,
  ts TEXT,
  total_cost_usd REAL NOT NULL,
  duration_ms REAL,
  duration_api_ms REAL,
  is_error INTEGER NOT NULL DEFAULT 0,
  model_usage TEXT,                       -- JSON {model: {inputTokens, ..., costUSD}}
  source_path TEXT
);
CREATE INDEX IF NOT EXISTS audit_session ON audit_results(session_key);

CREATE TABLE IF NOT EXISTS session_models (  -- schema 3 (S3): models seen in a session's own transcript file,
  session_key TEXT NOT NULL,                 -- before duplicates are attributed to the original session
  model TEXT NOT NULL,
  PRIMARY KEY (session_key, model)
);

CREATE TABLE IF NOT EXISTS session_requests (  -- schema 6 (S14): answers of a Cowork session's own transcript file
  session_key TEXT NOT NULL,                   -- (before duplicates move to the original); ids and times only,
  uid TEXT NOT NULL,                           -- tokens stay in usage. Used to split the session into audit turns
  model TEXT NOT NULL,                         -- and find hidden requests (§6.8.1, A6.3)
  ts TEXT NOT NULL,
  PRIMARY KEY (session_key, uid)
);

CREATE TABLE IF NOT EXISTS compactions (       -- schema 7 (S15): system/compact_boundary lines, numbers only.
  session_key TEXT NOT NULL,                   -- The summarizing request is not in the log (§6.1a, Frage 30);
  uuid TEXT NOT NULL,                          -- a resumed session repeats the line with the same uuid, so
  ts TEXT NOT NULL,                            -- totals count DISTINCT uuid
  trigger TEXT,
  model TEXT,                                  -- last real answer before it in the same file
  pre_tokens INTEGER NOT NULL DEFAULT 0,
  post_tokens INTEGER NOT NULL DEFAULT 0,
  duration_ms INTEGER NOT NULL DEFAULT 0,
  source_path TEXT,
  PRIMARY KEY (session_key, uuid)
);

CREATE TABLE IF NOT EXISTS snapshots (
  taken_at TEXT PRIMARY KEY,
  payload TEXT
);

-- Since schema 2: Claude Code's own cost per session (cost-state line), plausibility check only.
CREATE TABLE IF NOT EXISTS cost_state (
  session_key TEXT PRIMARY KEY,
  start_time_ms INTEGER,
  total_cost_usd REAL NOT NULL,
  api_duration_ms INTEGER NOT NULL DEFAULT 0,
  has_unknown_model_cost INTEGER NOT NULL DEFAULT 0,
  model_usage TEXT,  -- JSON {model: {numeric fields}}, numbers only
  source_path TEXT
);

-- Since schema 4 (S7, P6.4): claude.ai data export, counts only (no text, no title, R-DS-1). §6.8.3
CREATE TABLE IF NOT EXISTS chat_conversations (
  conv_uuid TEXT PRIMARY KEY,
  created_at TEXT,
  updated_at TEXT,                 -- unchanged updated_at = conversation skipped on the next import
  messages INTEGER NOT NULL DEFAULT 0,
  main_path_messages INTEGER NOT NULL DEFAULT 0,  -- length of the conversation (newest leaf to root)
  first_seen TEXT,                 -- export time of the first / last export that contained it
  last_seen TEXT,
  missing_since TEXT               -- not in a newer export ("fehlt im Export seit"); usage is kept
);
CREATE TABLE IF NOT EXISTS chat_messages (
  conv_uuid TEXT NOT NULL,
  msg_uuid TEXT NOT NULL,
  parent_uuid TEXT,
  sender TEXT NOT NULL,            -- human | assistant | unknown
  created_at TEXT,
  updated_at TEXT,
  model TEXT,                      -- the export has none (measured 05.11.2026); kept for later formats
  chars_in INTEGER NOT NULL DEFAULT 0,       -- characters the model read in this message
  chars_out INTEGER NOT NULL DEFAULT 0,      -- characters the model wrote (assistant only)
  chars_thinking INTEGER NOT NULL DEFAULT 0,
  chars TEXT,                      -- JSON {block type: characters}
  blocks TEXT,                     -- JSON {block type: count}
  on_main_path INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (conv_uuid, msg_uuid)
);
CREATE TABLE IF NOT EXISTS chat_imports (  -- import log (§6.8.3)
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  imported_at TEXT NOT NULL,
  source_path TEXT,
  variant TEXT,                    -- single | manifest
  sha256 TEXT,
  export_created_at TEXT,
  newest_update TEXT,
  conversations INTEGER, messages INTEGER, new INTEGER, changed INTEGER, unchanged INTEGER,
  missing INTEGER, returned INTEGER,
  chars_per_token REAL,
  seconds REAL
);
