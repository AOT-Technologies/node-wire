// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
// Sign-in for a deployed playground: nothing else renders (or calls the API) until a user is signed
// in and has a password of their own. Locally /auth/me says no sign-in is needed and this is a no-op.
import { useEffect, useState, type ReactNode } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { Button, Callout, Card, Field, SecretInput, Spinner, Stack, Text, TextInput } from '../../ui';
import { ApiError, AUTH_EVENT } from '../../lib/api';
import { authKeys, changePassword, login, logout, passwordProblem, resetSession, useMe, type Me } from '../../lib/auth';
import { SecondFactorPage, TwoFactorSetupPage } from './TwoFactor';
import css from './Auth.module.css';

export function AuthGate({ children }: { children: ReactNode }) {
  const qc = useQueryClient();
  const me = useMe();
  useEffect(() => {
    const refresh = () => void qc.invalidateQueries({ queryKey: authKeys.me });
    window.addEventListener(AUTH_EVENT, refresh);
    return () => window.removeEventListener(AUTH_EVENT, refresh);
  }, [qc]);

  if (me.isPending) {
    return <div className={css.loading}><Spinner size={20} label="Loading" /></div>;
  }
  // No /auth/me (an older server): behave as before.
  if (me.isError || !me.data.auth_required) return <>{children}</>;
  if (!me.data.user) return <LoginPage />;
  // In order: password (done), the second factor (or setting it up), then a password of their own.
  if (me.data.user.stage === 'mfa') return <SignInStep kind="mfa" />;
  if (me.data.user.stage === 'enroll') return <SignInStep kind="enroll" />;
  if (me.data.user.must_change_password) return <ForcedPasswordChange username={me.data.user.username} />;
  return <>{children}</>;
}

function Brand() {
  return (
    <span className={css.brand}>
      <svg viewBox="0 0 28 28" width="28" height="28" aria-hidden="true">
        <circle cx="7" cy="14" r="4.5" fill="none" stroke="currentColor" strokeWidth="2.2" />
        <circle cx="21" cy="14" r="4.5" fill="currentColor" />
        <line x1="11.5" y1="14" x2="16.5" y2="14" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" />
      </svg>
      <span className={css.wordmark}>node-wire</span>
      <Text role="small" tone="muted" as="span">Playground</Text>
    </span>
  );
}

function useSignedIn() {
  const qc = useQueryClient();
  return (me: Me) => void resetSession(qc, me);
}

function message(e: unknown): string {
  if (e instanceof ApiError && e.code === 'AUTH_THROTTLED') return 'Too many failed sign-ins. Wait a few minutes and try again.';
  return e instanceof Error ? e.message : String(e);
}

export function LoginPage() {
  const signedIn = useSignedIn();
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit() {
    if (!username || !password) return;
    setBusy(true); setError(null);
    try {
      signedIn(await login(username.trim(), password));
    } catch (e) {
      setError(message(e));
      setPassword('');
    } finally { setBusy(false); }
  }

  return (
    <main className={css.page}>
      <div className={css.box}>
        <Card padding="lg">
          <form onSubmit={(e) => { e.preventDefault(); void submit(); }}>
            <Stack gap={6}>
              <Stack gap={3}>
                <Brand />
                <Text role="h2" as="h1">Sign in</Text>
              </Stack>
              {error && <Callout kind="error">{error}</Callout>}
              <Field label="Username" htmlFor="login-username">
                <TextInput id="login-username" autoComplete="username" autoFocus value={username}
                  onChange={(e) => setUsername(e.target.value)} />
              </Field>
              <Field label="Password" htmlFor="login-password">
                <SecretInput id="login-password" autoComplete="current-password" value={password}
                  onChange={(e) => setPassword(e.target.value)} />
              </Field>
              <Button type="submit" variant="primary" loading={busy} disabled={!username || !password}>Sign in</Button>
            </Stack>
          </form>
        </Card>
      </div>
    </main>
  );
}

/** Current, new and confirm fields; used full-page (first sign-in) and in the account dialog. */
export function PasswordForm({ username, onDone, submitLabel = 'Change password', footer }: {
  username: string;
  onDone: (me: Me) => void;
  submitLabel?: string;
  footer?: ReactNode;
}) {
  const [current, setCurrent] = useState('');
  const [next, setNext] = useState('');
  const [again, setAgain] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const problem = next ? passwordProblem(next, username) : null;
  const mismatch = again && next !== again ? "The passwords don't match." : null;
  const same = next && next === current ? 'Pick a new password, not the current one.' : null;
  const ready = current && next && again && !problem && !mismatch && !same;

  async function submit() {
    if (!ready) return;
    setBusy(true); setError(null);
    try {
      onDone(await changePassword(current, next));
    } catch (e) {
      setError(message(e));
    } finally { setBusy(false); }
  }

  return (
    <form onSubmit={(e) => { e.preventDefault(); void submit(); }}>
      <Stack gap={5}>
        {error && <Callout kind="error">{error}</Callout>}
        <input type="text" name="username" autoComplete="username" value={username} readOnly hidden />
        <Field label="Current password" htmlFor="pw-current">
          <SecretInput id="pw-current" autoComplete="current-password" value={current} onChange={(e) => setCurrent(e.target.value)} />
        </Field>
        <Field label="New password" htmlFor="pw-new" error={problem ?? same ?? undefined} hint="At least 12 characters. A passphrase works well.">
          <SecretInput id="pw-new" autoComplete="new-password" value={next} onChange={(e) => setNext(e.target.value)} />
        </Field>
        <Field label="New password again" htmlFor="pw-again" error={mismatch ?? undefined}>
          <SecretInput id="pw-again" autoComplete="new-password" value={again} onChange={(e) => setAgain(e.target.value)} />
        </Field>
        <Stack gap={3}>
          <Button type="submit" variant="primary" loading={busy} disabled={!ready}>{submitLabel}</Button>
          {footer}
        </Stack>
      </Stack>
    </form>
  );
}

function SignInStep({ kind }: { kind: 'mfa' | 'enroll' }) {
  const qc = useQueryClient();
  const signedIn = useSignedIn();
  async function signOut() {
    await logout().catch(() => undefined);
    await resetSession(qc);
  }
  return kind === 'mfa'
    ? <SecondFactorPage onDone={signedIn} onSignOut={() => void signOut()} />
    : <TwoFactorSetupPage onDone={signedIn} onSignOut={() => void signOut()} />;
}

function ForcedPasswordChange({ username }: { username: string }) {
  const qc = useQueryClient();
  const signedIn = useSignedIn();
  async function signOut() {
    await logout().catch(() => undefined);
    await resetSession(qc);
  }
  return (
    <main className={css.page}>
      <div className={css.box}>
        <Card padding="lg">
          <Stack gap={6}>
            <Stack gap={3}>
              <Brand />
              <Text role="h2" as="h1">Choose your password</Text>
              <Text role="body" tone="fg2">You signed in as <strong>{username}</strong> with a temporary password. Pick your own to continue.</Text>
            </Stack>
            <PasswordForm username={username} onDone={signedIn} submitLabel="Save and continue"
              footer={<Button variant="text" onClick={() => void signOut()}>Sign out</Button>} />
          </Stack>
        </Card>
      </div>
    </main>
  );
}
