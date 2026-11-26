-- SPDX-FileCopyrightText: 2026 AOT Technologies
-- SPDX-License-Identifier: Apache-2.0
-- Playground state. JSON columns are TEXT. Nothing secret is stored (inputs are masked).

CREATE TABLE circuits (
  id          TEXT PRIMARY KEY,
  name        TEXT NOT NULL,
  definition  TEXT NOT NULL,             -- {trigger, steps, edges, layout}
  version     INTEGER NOT NULL DEFAULT 1, -- bumped per autosave
  created_at  TEXT NOT NULL,
  updated_at  TEXT NOT NULL
);
CREATE INDEX circuits_updated ON circuits (updated_at DESC);

CREATE TABLE runs (
  id              TEXT PRIMARY KEY,
  circuit_id      TEXT NOT NULL REFERENCES circuits (id) ON DELETE CASCADE,
  number          INTEGER NOT NULL,
  status          TEXT NOT NULL,          -- running | succeeded | failed | cancelled
  tenant          TEXT NOT NULL,
  inputs          TEXT NOT NULL DEFAULT '{}',
  definition      TEXT NOT NULL,          -- snapshot the run executed
  retry_of        TEXT,
  from_step       TEXT,
  handled_errors  INTEGER NOT NULL DEFAULT 0,
  failed_step     TEXT,
  message         TEXT,
  started_at      TEXT NOT NULL,
  finished_at     TEXT,
  UNIQUE (circuit_id, number)
);
CREATE INDEX runs_circuit ON runs (circuit_id, number DESC);
CREATE INDEX runs_status ON runs (status);

CREATE TABLE run_steps (
  run_id           TEXT NOT NULL REFERENCES runs (id) ON DELETE CASCADE,
  step_id          TEXT NOT NULL,
  ord              INTEGER NOT NULL,
  status           TEXT NOT NULL,         -- waiting | running | ok | failed | skipped | not_run
  started_at       TEXT,
  finished_at      TEXT,
  duration_ms      INTEGER,
  inputs           TEXT,                  -- resolved inputs, secrets masked
  output           TEXT,
  error            TEXT,                  -- {code, category, message, details, attempts, trace_id, retried}
  result           INTEGER,               -- conditions only
  handled          INTEGER NOT NULL DEFAULT 0,
  config_used      TEXT,
  trace_id         TEXT,
  reused_from_run  TEXT,
  note             TEXT,
  PRIMARY KEY (run_id, step_id)
);

CREATE TABLE chats (
  id                  TEXT PRIMARY KEY,
  title               TEXT NOT NULL,
  model               TEXT,
  connector_switches  TEXT NOT NULL DEFAULT '{}',
  created_at          TEXT NOT NULL,
  updated_at          TEXT NOT NULL
);
CREATE INDEX chats_updated ON chats (updated_at DESC);

CREATE TABLE chat_messages (
  id           TEXT PRIMARY KEY,
  chat_id      TEXT NOT NULL REFERENCES chats (id) ON DELETE CASCADE,
  ord          INTEGER NOT NULL,
  role         TEXT NOT NULL,             -- user | assistant | system
  tenant       TEXT,
  text         TEXT NOT NULL DEFAULT '',
  attachments  TEXT NOT NULL DEFAULT '[]',
  tokens       INTEGER,
  status       TEXT NOT NULL DEFAULT 'done', -- working | done | stopped | failed
  created_at   TEXT NOT NULL
);
CREATE INDEX chat_messages_chat ON chat_messages (chat_id, ord);

CREATE TABLE chat_tool_calls (
  id            TEXT PRIMARY KEY,
  message_id    TEXT NOT NULL REFERENCES chat_messages (id) ON DELETE CASCADE,
  ord           INTEGER NOT NULL,
  tool          TEXT NOT NULL,
  connector_id  TEXT,
  action        TEXT,
  tenant        TEXT,
  config        TEXT,
  input         TEXT,
  output        TEXT,
  error         TEXT,
  status        TEXT NOT NULL,            -- running | ok | failed
  duration_ms   INTEGER,
  created_at    TEXT NOT NULL
);
CREATE INDEX chat_tool_calls_message ON chat_tool_calls (message_id, ord);

CREATE TABLE local_models (
  id          TEXT PRIMARY KEY,
  name        TEXT NOT NULL UNIQUE,
  endpoint    TEXT NOT NULL,
  models      TEXT NOT NULL DEFAULT '[]',
  created_at  TEXT NOT NULL
);

CREATE TABLE build_jobs (
  id            TEXT PRIMARY KEY,
  kind          TEXT NOT NULL,            -- cli | ai
  connector_id  TEXT NOT NULL,
  stage         TEXT NOT NULL,
  status        TEXT NOT NULL,            -- idle | running | succeeded | failed | cancelled | published | discarded
  argv          TEXT,
  folder        TEXT NOT NULL,
  session_id    TEXT,
  touched       TEXT NOT NULL DEFAULT '[]',
  state         TEXT NOT NULL DEFAULT '{}',
  cost_usd      REAL,
  duration_ms   INTEGER,
  created_at    TEXT NOT NULL,
  updated_at    TEXT NOT NULL,
  finished_at   TEXT
);
CREATE INDEX build_jobs_created ON build_jobs (created_at DESC);

CREATE TABLE config_tests (
  tenant        TEXT NOT NULL,
  connector_id  TEXT NOT NULL,
  config_name   TEXT NOT NULL,
  passed        INTEGER NOT NULL,
  live          INTEGER NOT NULL DEFAULT 0,
  stage         TEXT,
  fingerprint   TEXT,                   -- config doc + secret names at test time; edits clear Ready
  error_code    TEXT,
  message       TEXT,
  tested_at     TEXT NOT NULL,
  PRIMARY KEY (tenant, connector_id, config_name)
);
