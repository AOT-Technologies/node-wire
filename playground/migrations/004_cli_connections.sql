-- SPDX-FileCopyrightText: 2026 AOT Technologies
-- SPDX-License-Identifier: Apache-2.0
-- AI models: a CLI on the playground server used with its own login instead of an API key (today
-- only Claude Code, id 'claude'). models = the models turned on for the pickers; status/detail =
-- the last connection test. No row means the defaults: every built-in model on, not tested.

CREATE TABLE cli_connections (
  id          TEXT PRIMARY KEY,
  models      TEXT NOT NULL DEFAULT '[]',
  status      TEXT NOT NULL DEFAULT 'untested',
  detail      TEXT,
  checked_at  TEXT
);
