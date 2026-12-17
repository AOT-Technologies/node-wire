// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
// The signed-in user's menu in the header (deployed playground only): Admin, change password, sign out.
import { useState } from 'react';
import { useNavigate } from '@tanstack/react-router';
import { useQueryClient } from '@tanstack/react-query';
import { useQuery } from '@tanstack/react-query';
import { Button, Callout, Dialog, Field, Menu, Stack, Text, TextInput, type MenuItem } from '../../ui';
import { authKeys, can, logout, newRecoveryCodes, PERM, resetSession, totpStatus, useMe, type Me } from '../../lib/auth';
import { PasswordForm } from './AuthGate';
import { RecoveryCodes } from './TwoFactor';

export function UserMenu() {
  const me = useMe().data;
  const qc = useQueryClient();
  const navigate = useNavigate();
  const [changing, setChanging] = useState(false);
  const [twoFactor, setTwoFactor] = useState(false);
  if (!me?.auth_required || !me.user) return null;
  const user = me.user;

  async function signOut() {
    await logout().catch(() => undefined);
    await resetSession(qc);
  }

  const items: MenuItem[] = [
    { heading: `${user.username} · ${user.role}` },
    ...(can(me, PERM.users) ? [{ label: 'Admin', icon: 'settings' as const, onSelect: () => navigate({ to: '/admin' }) }] : []),
    { label: 'Change password', icon: 'lock', onSelect: () => setChanging(true) },
    { label: 'Two-factor', icon: 'key', onSelect: () => setTwoFactor(true) },
    'separator',
    { label: 'Sign out', icon: 'arrow-right', onSelect: () => void signOut() },
  ];

  return (
    <>
      <Menu label={user.username} icon="users" trigger="button" align="end" items={items} />
      <Dialog open={changing} onClose={() => setChanging(false)} title="Change password"
        description="Your other sessions are signed out.">
        <PasswordForm username={user.username} onDone={(next: Me) => { qc.setQueryData(authKeys.me, next); setChanging(false); }} />
      </Dialog>
      {twoFactor && <TwoFactorDialog onClose={() => setTwoFactor(false)} />}
    </>
  );
}

function TwoFactorDialog({ onClose }: { onClose: () => void }) {
  const status = useQuery({ queryKey: ['auth', 'totp'], queryFn: totpStatus });
  const [code, setCode] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [codes, setCodes] = useState<string[] | null>(null);

  async function regenerate() {
    setBusy(true); setError(null);
    try {
      setCodes((await newRecoveryCodes(code.trim())).recovery_codes);
      void status.refetch();
    } catch (e) { setError(e instanceof Error ? e.message : String(e)); setCode(''); } finally { setBusy(false); }
  }

  return (
    <Dialog open onClose={onClose} title="Two-factor sign-in"
      footer={<Button variant={codes ? 'primary' : 'text'} onClick={onClose}>{codes ? "I've saved them" : 'Close'}</Button>}>
      <Stack gap={5}>
        <Text role="body">Two-factor is on for your account{status.data ? `, with ${status.data.recovery_codes_left} unused recovery code${status.data.recovery_codes_left === 1 ? '' : 's'}` : ''}. Lost your phone? An admin can reset it so you set it up again.</Text>
        {codes ? <RecoveryCodes codes={codes} /> : (
          <form onSubmit={(e) => { e.preventDefault(); void regenerate(); }}>
            <Stack gap={4}>
              <Text role="label" as="span">New recovery codes</Text>
              <Text role="caption">Replaces all your recovery codes. Confirm with a code from your app.</Text>
              {error && <Callout kind="error">{error}</Callout>}
              <Field label="Code from your app" htmlFor="tf-regen">
                <TextInput id="tf-regen" mono inputMode="numeric" autoComplete="one-time-code" placeholder="123456" value={code} onChange={(e) => setCode(e.target.value)} />
              </Field>
              <Button type="submit" loading={busy} disabled={!/^\d{6}$/.test(code.trim())}>Generate new codes</Button>
            </Stack>
          </form>
        )}
      </Stack>
    </Dialog>
  );
}
