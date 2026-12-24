// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
// Fetch wrapper for /playground/api and /v1: tenant header, JSON, the REST error shape.
import { getTenant } from './tenant';

export interface ApiErrorBody {
  success: false;
  error_code: string;
  error_category: string;
  message: string;
  trace_id: string;
  details?: unknown;
}

export class ApiError extends Error {
  status: number;
  code: string;
  category: string;
  traceId: string;
  details: unknown;
  constructor(status: number, body: Partial<ApiErrorBody> & { detail?: unknown }) {
    const message = body.message ?? (typeof body.detail === 'string' ? body.detail : `Request failed (${status})`);
    super(message);
    this.status = status;
    this.code = body.error_code ?? `HTTP_${status}`;
    this.category = body.error_category ?? 'FATAL';
    this.traceId = body.trace_id ?? '';
    this.details = body.details ?? body.detail;
  }
}

export const API = '/playground/api';

/** Fired when the server says the session is gone or must change its password; AuthGate listens. */
export const AUTH_EVENT = 'nw-auth-changed';
const AUTH_CODES = new Set(['AUTH_REQUIRED', 'AUTH_PASSWORD_CHANGE_REQUIRED']);

function authSignal(status: number, body: unknown): void {
  const code = (body as { error_code?: string } | undefined)?.error_code;
  if ((status === 401 || status === 403) && code && AUTH_CODES.has(code)) window.dispatchEvent(new Event(AUTH_EVENT));
}

export async function request<T>(method: string, path: string, body?: unknown, opts: { tenant?: string | null; signal?: AbortSignal } = {}): Promise<T> {
  const headers: Record<string, string> = { Accept: 'application/json' };
  const tenant = opts.tenant === undefined ? getTenant() : opts.tenant;
  if (tenant) headers['X-Tenant-ID'] = tenant;
  if (body !== undefined) headers['Content-Type'] = 'application/json';
  const res = await fetch(path.startsWith('/') ? path : `${API}/${path}`, {
    method,
    headers,
    body: body === undefined ? undefined : JSON.stringify(body),
    signal: opts.signal,
    credentials: 'same-origin',
  });
  if (res.status === 204) return undefined as T;
  const text = await res.text();
  const data = text ? JSON.parse(text) : undefined;
  if (!res.ok) {
    authSignal(res.status, data);
    throw new ApiError(res.status, data ?? {});
  }
  return data as T;
}

export const get = <T>(path: string, opts?: { tenant?: string | null; signal?: AbortSignal }) => request<T>('GET', path, undefined, opts);
export const post = <T>(path: string, body?: unknown, opts?: { tenant?: string | null }) => request<T>('POST', path, body ?? {}, opts);
export const put = <T>(path: string, body?: unknown, opts?: { tenant?: string | null }) => request<T>('PUT', path, body ?? {}, opts);
export const patch = <T>(path: string, body?: unknown) => request<T>('PATCH', path, body ?? {});
export const del = <T>(path: string, opts?: { tenant?: string | null }) => request<T>('DELETE', path, undefined, opts);

/** Saves a file the API sends, under the name the server gives it. */
export async function download(path: string): Promise<void> {
  const res = await fetch(`${API}/${path}`, { credentials: 'same-origin' });
  if (!res.ok) {
    const data = await res.json().catch(() => ({}));
    authSignal(res.status, data);
    throw new ApiError(res.status, data);
  }
  const a = document.createElement('a');
  a.href = URL.createObjectURL(await res.blob());
  a.download = /filename="([^"]+)"/.exec(res.headers.get('Content-Disposition') ?? '')?.[1] ?? 'download';
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 10_000);
}

/** Multipart upload (build resources, chat attachments). */
export async function upload<T>(path: string, form: FormData): Promise<T> {
  const headers: Record<string, string> = {};
  const tenant = getTenant();
  if (tenant) headers['X-Tenant-ID'] = tenant;
  const res = await fetch(`${API}/${path}`, { method: 'POST', body: form, headers, credentials: 'same-origin' });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    authSignal(res.status, data);
    throw new ApiError(res.status, data);
  }
  return data as T;
}
