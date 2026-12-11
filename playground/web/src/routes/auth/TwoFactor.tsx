// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
// Two-factor sign-in screens: the code after the password, first-time setup (QR code, confirm a
// code, save recovery codes), and the recovery codes view shared with the account menu.
import { useEffect, useState, type ReactNode } from 'react';
import { Button, Callout, Card, CopyButton, Field, Spinner, Stack, Text, TextInput } from '../../ui';
import { ApiError } from '../../lib/api';
import { totpEnable, totpSetup, totpVerify, type Me, type TotpSetup } from '../../lib/auth';
import css from './Auth.module.css';

function message(e: unknown): string {
  if (e instanceof ApiError && e.code === 'AUTH_THROTTLED') return 'Too many failed attempts. Wait a few minutes and try again.';
  if (e instanceof ApiError && e.code === 'AUTH_REQUIRED') return 'Your sign-in expired. Sign in again.';
  return e instanceof Error ? e.message : String(e);
}

/** A QR code drawn as SVG squares (no HTML injected); the library loads only on this screen. */
export function QrCode({ value, label }: { value: string; label: string }) {
  const [cells, setCells] = useState<boolean[][] | null>(null);
  useEffect(() => {
    let live = true;
    void import('qrcode-generator').then(({ default: qrcode }) => {
      const qr = qrcode(0, 'M');
      qr.addData(value);
      qr.make();
      const n = qr.getModuleCount();
      const grid = Array.from({ length: n }, (_, r) => Array.from({ length: n }, (_, c) => qr.isDark(r, c)));
      if (live) setCells(grid);
    });
    return () => { live = false; };
  }, [value]);
  if (!cells) return <Spinner size={20} label="Drawing the QR code" />;
  const n = cells.length;
  const quiet = 4;
  const size = n + quiet * 2;
  const d = cells.flatMap((row, r) => row.map((dark, c) => (dark ? `M${c + quiet} ${r + quiet}h1v1h-1z` : ''))).join('');
  return (
    <svg role="img" aria-label={label} viewBox={`0 0 ${size} ${size}`} width={200} height={200} shapeRendering="crispEdges" className={css.qr}>
      <rect width={size} height={size} fill="#fff" />
      <path d={d} fill="#000" />
    </svg>
  );
}

export function RecoveryCodes({ codes }: { codes: string[] }) {
  return (
    <Stack gap={3}>
      <ul className={css.codes} aria-label="Recovery codes">
        {codes.map((c) => <li key={c}><Text role="code" as="span">{c}</Text></li>)}
      </ul>
      <div><CopyButton text={codes.join('\n')} label="Copy all codes" /></div>
      <Text role="caption">Each code signs you in once if you lose your phone. Keep them somewhere safe, like a password manager. They aren&apos;t shown again.</Text>
    </Stack>
  );
}

function Screen({ title, children }: { title: string; children: ReactNode }) {
  return (
    <main className={css.page}>
      <div className={css.box}>
        <Card padding="lg">
          <Stack gap={6}>
            <Text role="h2" as="h1">{title}</Text>
            {children}
          </Stack>
        </Card>
      </div>
    </main>
  );
}

/** After the password: the 6-digit code, or a recovery code. */
export function SecondFactorPage({ onDone, onSignOut }: { onDone: (me: Me) => void; onSignOut: () => void }) {
  const [code, setCode] = useState('');
  const [recovery, setRecovery] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit() {
    if (!code.trim()) return;
    setBusy(true); setError(null);
    try { onDone(await totpVerify(code.trim())); } catch (e) {
      setError(message(e));
      setCode('');
      if (e instanceof ApiError && e.code === 'AUTH_REQUIRED') onSignOut();
    } finally { setBusy(false); }
  }

  return (
    <Screen title="Two-factor sign-in">
      <form onSubmit={(e) => { e.preventDefault(); void submit(); }}>
        <Stack gap={5}>
          <Text role="body" tone="fg2">{recovery ? 'Enter one of your recovery codes. Each works once.' : 'Enter the 6-digit code from your authenticator app.'}</Text>
          {error && <Callout kind="error">{error}</Callout>}
          <Field label={recovery ? 'Recovery code' : 'Code'} htmlFor="tf-code">
            <TextInput id="tf-code" mono autoFocus autoComplete="one-time-code" inputMode={recovery ? 'text' : 'numeric'}
              placeholder={recovery ? 'xxxxx-xxxxx' : '123456'} value={code} onChange={(e) => setCode(e.target.value)} />
          </Field>
          <Button type="submit" variant="primary" loading={busy} disabled={!code.trim()}>Continue</Button>
          <Button variant="text" onClick={() => { setRecovery(!recovery); setCode(''); setError(null); }}>
            {recovery ? 'Use the authenticator app instead' : 'Lost your phone? Use a recovery code'}
          </Button>
          <Button variant="text" onClick={onSignOut}>Sign out</Button>
        </Stack>
      </form>
    </Screen>
  );
}

/** First sign-in: scan, confirm a code, save the recovery codes, then continue. */
export function TwoFactorSetupPage({ onDone, onSignOut }: { onDone: (me: Me) => void; onSignOut: () => void }) {
  const [setup, setSetup] = useState<TotpSetup | null>(null);
  const [code, setCode] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState<{ me: Me; codes: string[] } | null>(null);
  const [saved, setSaved] = useState(false);

  useEffect(() => {
    totpSetup().then(setSetup).catch((e: unknown) => setError(message(e)));
  }, []);

  async function confirm() {
    if (!/^\d{6}$/.test(code.trim())) return;
    setBusy(true); setError(null);
    try {
      const r = await totpEnable(code.trim());
      setDone({ me: r, codes: r.recovery_codes });
    } catch (e) { setError(message(e)); setCode(''); } finally { setBusy(false); }
  }

  if (done) {
    return (
      <Screen title="Save your recovery codes">
        <Callout kind="ready" title="Two-factor is on">From now on you sign in with your password and a code from the app.</Callout>
        <RecoveryCodes codes={done.codes} />
        <label className={css.check}>
          <input type="checkbox" checked={saved} onChange={(e) => setSaved(e.target.checked)} /> I&apos;ve saved my recovery codes
        </label>
        <Button variant="primary" disabled={!saved} onClick={() => onDone(done.me)}>Continue</Button>
      </Screen>
    );
  }

  return (
    <Screen title="Set up two-factor sign-in">
      <Text role="body" tone="fg2">This playground needs a code from an authenticator app (Google Authenticator, Microsoft Authenticator, 1Password…) every time you sign in.</Text>
      {error && <Callout kind="error">{error}</Callout>}
      {!setup ? (!error && <Spinner size={20} label="Preparing" />) : (
        <form onSubmit={(e) => { e.preventDefault(); void confirm(); }}>
          <Stack gap={5}>
            <Text role="label" as="span">1. Scan this with the app</Text>
            <div className={css.qrBox}><QrCode value={setup.otpauth_uri} label="QR code for your authenticator app" /></div>
            <Stack gap={2}>
              <Text role="caption">Can&apos;t scan it? Enter this key in the app instead:</Text>
              <div className={css.secret}><Text role="code" as="span">{setup.secret.replace(/(.{4})/g, '$1 ').trim()}</Text><CopyButton text={setup.secret} label="Copy the key" /></div>
            </Stack>
            <Field label="2. Enter the 6-digit code it shows" htmlFor="tf-new">
              <TextInput id="tf-new" mono autoComplete="one-time-code" inputMode="numeric" placeholder="123456" value={code} onChange={(e) => setCode(e.target.value)} />
            </Field>
            <Button type="submit" variant="primary" loading={busy} disabled={!/^\d{6}$/.test(code.trim())}>Turn on two-factor</Button>
          </Stack>
        </form>
      )}
      <Button variant="text" onClick={onSignOut}>Sign out</Button>
    </Screen>
  );
}
