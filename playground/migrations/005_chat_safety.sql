-- SPDX-FileCopyrightText: 2026 AOT Technologies
-- SPDX-License-Identifier: Apache-2.0
-- Chat content safety: what playground.api.content_safety found in a tool call's output (JSON list
-- of {kind, severity, label, excerpt}; NULL = not scanned, e.g. calls made before this migration).
-- Attachment findings live inside chat_messages.attachments, next to each file.

ALTER TABLE chat_tool_calls ADD COLUMN safety TEXT;
