-- SPDX-FileCopyrightText: 2026 AOT Technologies
-- SPDX-License-Identifier: Apache-2.0
-- Chat config choice: which config each connector uses in this chat, per tenant
-- ({"<tenant>": {"<connector_id>": "<config name>"}}). Configs belong to a tenant, so the choice is
-- kept per tenant. A connector with no entry (or whose config was since deleted) uses the
-- tenant's default config.

ALTER TABLE chats ADD COLUMN connector_configs TEXT NOT NULL DEFAULT '{}';
