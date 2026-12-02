-- SPDX-FileCopyrightText: 2026 AOT Technologies
-- SPDX-License-Identifier: Apache-2.0
-- AI models: a provider (a row of local_models) now keeps what it serves (catalog) apart from the
-- models turned on for the pickers (models), and the result of its last connection test.
-- Existing providers keep every model on, so nothing that uses them stops working.

ALTER TABLE local_models ADD COLUMN catalog TEXT NOT NULL DEFAULT '[]';
ALTER TABLE local_models ADD COLUMN status TEXT NOT NULL DEFAULT 'untested';
ALTER TABLE local_models ADD COLUMN checked_at TEXT;
UPDATE local_models SET catalog = models, status = 'ok';
