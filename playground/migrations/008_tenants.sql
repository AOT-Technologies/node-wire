-- SPDX-FileCopyrightText: 2026 AOT Technologies
-- SPDX-License-Identifier: Apache-2.0
-- Tenants created in the playground. node-wire's config store only knows a tenant once it has a
-- connector config; this list makes a new tenant real (and visible to every user) right away.
-- The playground's tenant list is these plus every tenant the store has configs for.

CREATE TABLE tenants (
    id TEXT PRIMARY KEY,
    created_at TEXT NOT NULL
);
