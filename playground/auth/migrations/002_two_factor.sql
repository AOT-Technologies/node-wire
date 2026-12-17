-- SPDX-FileCopyrightText: 2026 AOT Technologies
-- SPDX-License-Identifier: Apache-2.0
-- Two-factor sign-in (authenticator-app codes), required for every account.
-- totp_secret_enc: the active secret, encrypted with the master key (bound to the user id).
-- totp_pending_enc: a secret being set up, active only once a code from it is confirmed.
-- totp_last_step: the last 30-second step a code was used for (a code works once).
-- auth_sessions.stage: 'full', 'mfa' (password ok, code pending) or 'enroll' (must set up first).

ALTER TABLE auth_users ADD COLUMN totp_secret_enc TEXT;
ALTER TABLE auth_users ADD COLUMN totp_pending_enc TEXT;
ALTER TABLE auth_users ADD COLUMN totp_enabled_at TEXT;
ALTER TABLE auth_users ADD COLUMN totp_last_step INTEGER NOT NULL DEFAULT 0;

ALTER TABLE auth_sessions ADD COLUMN stage TEXT NOT NULL DEFAULT 'full';
ALTER TABLE auth_sessions ADD COLUMN mfa_failures INTEGER NOT NULL DEFAULT 0;

CREATE TABLE auth_recovery_codes (
    user_id TEXT NOT NULL REFERENCES auth_users(id) ON DELETE CASCADE,
    code_hash TEXT NOT NULL,
    used_at TEXT,
    PRIMARY KEY (user_id, code_hash)
);

-- Sessions from before two-factor existed would otherwise count as 'full': sign everyone out.
DELETE FROM auth_sessions;
