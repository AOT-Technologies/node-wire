-- SPDX-FileCopyrightText: 2026 AOT Technologies
-- SPDX-License-Identifier: Apache-2.0
-- Chat model connections: local_models now holds every model connection the user adds in
-- Chat settings (Groq, OpenAI, Anthropic, NVIDIA, OpenRouter or Ollama). The API key is stored
-- encrypted (Fernet, key file outside the repo); it is never returned by the API.

ALTER TABLE local_models ADD COLUMN kind TEXT NOT NULL DEFAULT 'ollama';
ALTER TABLE local_models ADD COLUMN api_key_enc TEXT;
