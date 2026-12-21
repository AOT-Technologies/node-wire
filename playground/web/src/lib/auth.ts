// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
// Sign-in state (GET /auth/me) and the Admin API. Locally `auth_required` is false and nothing here
// shows; on a deployed playground every screen waits for a signed-in user.
import { useQuery, type QueryClient } from '@tanstack/react-query';
import { API, ApiError, del, get, patch, post } from './api';
import type { PlaygroundMode } from './types';

export const PERM = { users: 'admin:users', security: 'admin:security', settings: 'settings:manage', export: 'admin:export' } as const;

export interface AuthUser {
  id: string;
  username: string;
  role: string;
  permissions: string[];
  must_change_password: boolean;
  /** full; mfa = enter the authenticator code next; enroll = set two-factor up next. */
  stage: 'full' | 'mfa' | 'enroll';
  totp_enabled: boolean;
}
export interface Me { auth_required: boolean; mode: PlaygroundMode; user: AuthUser | null }

export interface UserRow {
  id: string;
  username: string;
  role: string;
  disabled: boolean;
  must_change_password: boolean;
  totp_enabled: boolean;
  created_at: string;
  last_login_at: string | null;
}

export interface KeyStatus {
  loaded: boolean;
  mode: PlaygroundMode;
  error?: string;
  source?: string;
  generated?: boolean;
  fingerprint?: string;
  algorithm?: string;
  runtime_store?: string | null;
  runtime_store_exists?: boolean | null;
  provider_keys?: number;
}
export interface SecurityView { key: KeyStatus; sessions: number; users: number }
export interface AuditEvent { at: string; actor: string | null; action: string; target: string | null; ip: string | null; ok: boolean; detail: string | null }

export const authKeys = {
  me: ['auth', 'me'] as const,
  users: ['admin', 'users'] as const,
  security: ['admin', 'security'] as const,
  audit: ['admin', 'audit'] as const,
};

export const useMe = () =>
  useQuery({ queryKey: authKeys.me, queryFn: () => get<Me>('auth/me', { tenant: null }), staleTime: 60_000, retry: false });

/** After a sign-in or sign-out every cached answer belonged to someone else: drop it all except
 * `me` itself, which is updated in place (removing it would strand the gate's live observer). */
export async function resetSession(qc: QueryClient, me?: Me): Promise<void> {
  qc.removeQueries({ predicate: (q) => q.queryKey[0] !== authKeys.me[0] || q.queryKey[1] !== authKeys.me[1] });
  if (me) qc.setQueryData(authKeys.me, me);
  else await qc.invalidateQueries({ queryKey: authKeys.me });
}

export const can = (me: Me | undefined, permission: string) => !!me?.user?.permissions.includes(permission);

/** Whether this user may change shared settings (tenants, connector configs and secrets, AI model
 * providers). Always locally; deployed, only admins. The server enforces it either way. */
export function useCanManageSettings(): boolean {
  const me = useMe().data;
  return !!me && (!me.auth_required || can(me, PERM.settings));
}
export const ADMIN_ONLY_SETTINGS = 'Only an admin can change this.';

export const login = (username: string, password: string) => post<Me>('auth/login', { username, password }, { tenant: null });
export const logout = () => post<{ ok: boolean }>('auth/logout', {}, { tenant: null });
export const changePassword = (current_password: string, new_password: string) =>
  post<Me>('auth/password', { current_password, new_password }, { tenant: null });

export interface TotpSetup { secret: string; otpauth_uri: string }
export const totpSetup = () => post<TotpSetup>('auth/totp/setup', {}, { tenant: null });
export const totpEnable = (code: string) => post<Me & { recovery_codes: string[] }>('auth/totp/enable', { code }, { tenant: null });
export const totpVerify = (code: string) => post<Me>('auth/totp/verify', { code }, { tenant: null });
export const totpStatus = () => get<{ enabled: boolean; recovery_codes_left: number }>('auth/totp', { tenant: null });
export const newRecoveryCodes = (code: string) => post<{ recovery_codes: string[] }>('auth/totp/recovery-codes', { code }, { tenant: null });
export const resetTwoFactor = (id: string) => post<UserRow>(`admin/users/${encodeURIComponent(id)}/reset-2fa`, {}, { tenant: null });

export const listUsers = () => get<{ users: UserRow[]; roles: string[] }>('admin/users', { tenant: null });
export const createUser = (body: { username: string; role: string; password: string }) => post<UserRow>('admin/users', body, { tenant: null });
export const updateUser = (id: string, body: { role?: string; disabled?: boolean }) => patch<UserRow>(`admin/users/${encodeURIComponent(id)}`, body);
export const resetPassword = (id: string, password: string) =>
  post<UserRow>(`admin/users/${encodeURIComponent(id)}/reset-password`, { password }, { tenant: null });
export const deleteUser = (id: string) => del<void>(`admin/users/${encodeURIComponent(id)}`, { tenant: null });
export const getSecurity = () => get<SecurityView>('admin/security', { tenant: null });
export const getAudit = (limit = 100) => get<{ events: AuditEvent[] }>(`admin/audit?limit=${limit}`, { tenant: null });

/** The whole database as a SQL file with provider keys decrypted; saved by the browser. The admin's password is asked again. */
export async function exportData(password: string): Promise<string> {
  const res = await fetch(`${API}/admin/export`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', Accept: 'application/sql' },
    body: JSON.stringify({ password }),
    credentials: 'same-origin',
  });
  if (!res.ok) {
    const data = await res.json().catch(() => ({}));
    throw new ApiError(res.status, data);
  }
  const name = /filename="?([^";]+)"?/.exec(res.headers.get('content-disposition') ?? '')?.[1] ?? 'node-wire-export.sql';
  const url = URL.createObjectURL(await res.blob());
  const a = document.createElement('a');
  a.href = url;
  a.download = name;
  a.click();
  URL.revokeObjectURL(url);
  return name;
}

export const MIN_PASSWORD = 12;

/** The server's password rules, checked early so the form can say so before submitting. */
export function passwordProblem(password: string, username = ''): string | null {
  if (password.length < MIN_PASSWORD) return `Use at least ${MIN_PASSWORD} characters.`;
  if (password.length > 256) return 'Use at most 256 characters.';
  if (username && password.trim().toLowerCase() === username.trim().toLowerCase()) return "The password can't be the username.";
  if (new Set(password).size < 4) return 'Use more varied characters.';
  return null;
}

/** A random temporary password for a new or reset user (they must change it at first sign-in). */
export function temporaryPassword(): string {
  const alphabet = 'ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789';
  const limit = 256 - (256 % alphabet.length); // reject the tail so every character is equally likely
  let chars = '';
  while (chars.length < 18) {
    for (const b of crypto.getRandomValues(new Uint8Array(32))) {
      if (b < limit && chars.length < 18) chars += alphabet[b % alphabet.length];
    }
  }
  return `${chars.slice(0, 6)}-${chars.slice(6, 12)}-${chars.slice(12)}`;
}
