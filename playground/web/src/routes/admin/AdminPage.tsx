// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
// Admin (deployed playground): Users (create, role, enable/disable, reset password, delete) and
// Security (the master key's status, sessions and the audit log). The server enforces every rule
// (permissions, last active admin, not yourself); the page only mirrors them.
import { useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import {
  AlertDialog, Button, Callout, Chip, DataTable, Dialog, EmptyState, Field, Inline, KeyValue, NativeSelect,
  SecretInput, Stack, StatusLine, Switch, TabPanel, Tabs, Text, TextInput,
} from '../../ui';
import {
  authKeys, can, createUser, deleteUser, exportData, getAudit, getSecurity, listUsers, passwordProblem, PERM,
  resetPassword, resetTwoFactor, temporaryPassword, updateUser, useMe, type Me, type UserRow,
} from '../../lib/auth';
import { ago, dateTime, plural } from '../../lib/format';
import css from './AdminPage.module.css';

const USERNAME = /^[A-Za-z0-9][A-Za-z0-9._@-]{2,63}$/;

export default function AdminPage() {
  const me = useMe().data;
  const [tab, setTab] = useState('users');
  if (!me?.auth_required) {
    return (
      <Stack gap={6}>
        <Text role="h1">Admin</Text>
        <Callout kind="info" title="Not on a local playground">Users and sign-in exist only on a deployed playground (NW_PLAYGROUND_MODE=deployed).</Callout>
      </Stack>
    );
  }
  if (!can(me, PERM.users)) {
    return (
      <Stack gap={6}>
        <Text role="h1">Admin</Text>
        <Callout kind="warning" title="Admins only">Ask an admin if you need access.</Callout>
      </Stack>
    );
  }
  return (
    <Stack gap={6}>
      <Stack gap={3}>
        <Text role="h1">Admin</Text>
        <Text role="body" tone="fg2">Manage who can sign in to this playground, and check its encryption key.</Text>
      </Stack>
      <Tabs label="Admin" value={tab} onValueChange={setTab} items={[{ value: 'users', label: 'Users' }, { value: 'security', label: 'Security' }]}>
        <TabPanel value="users"><UsersTab selfId={me.user?.id ?? ''} /></TabPanel>
        <TabPanel value="security"><SecurityTab me={me} /></TabPanel>
      </Tabs>
    </Stack>
  );
}

function errorText(e: unknown) {
  return e instanceof Error ? e.message : String(e);
}

function UsersTab({ selfId }: { selfId: string }) {
  const qc = useQueryClient();
  const users = useQuery({ queryKey: authKeys.users, queryFn: listUsers });
  const [creating, setCreating] = useState(false);
  const [resetting, setResetting] = useState<UserRow | null>(null);
  const [deleting, setDeleting] = useState<UserRow | null>(null);
  const [resetting2fa, setResetting2fa] = useState<UserRow | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const rows = users.data?.users ?? [];
  const roles = users.data?.roles ?? ['admin', 'user'];

  const refresh = () => Promise.all([
    qc.invalidateQueries({ queryKey: authKeys.users }),
    qc.invalidateQueries({ queryKey: authKeys.audit }),
    qc.invalidateQueries({ queryKey: authKeys.security }),
  ]);

  async function act(key: string, fn: () => Promise<unknown>) {
    setBusy(key); setError(null);
    try { await fn(); await refresh(); } catch (e) { setError(errorText(e)); } finally { setBusy(null); }
  }

  return (
    <Stack gap={5}>
      <div className={css.toolbar}>
        <Text role="code" tone="muted" as="span">{plural(rows.length, 'user')} · {rows.filter((r) => !r.disabled).length} enabled</Text>
        <Button variant="primary" icon="plus" onClick={() => setCreating(true)}>New user</Button>
      </div>
      {error && <Callout kind="error">{error}</Callout>}
      {users.isError && <Callout kind="error">{errorText(users.error)}</Callout>}
      <DataTable<UserRow>
        label="Users"
        rows={rows}
        rowKey={(r) => r.id}
        muted={(r) => r.disabled}
        empty={<EmptyState icon="users" title="No users" body="Create the first one." />}
        columns={[
          { key: 'user', header: 'User', rowHeader: true, render: (r) => (
            <Inline gap={2} align="center">
              <Text role="code" as="span" strong>{r.username}</Text>
              {r.id === selfId && <Chip tone="inverse">you</Chip>}
              {r.must_change_password && <Chip tone="dashed">temporary password</Chip>}
            </Inline>
          ) },
          { key: 'role', header: 'Role', width: 'md', render: (r) => (
            <NativeSelect label={`Role of ${r.username}`} hideLabel size="sm" value={r.role}
              disabled={r.id === selfId || busy !== null}
              options={roles.map((x) => ({ value: x, label: x }))}
              onChange={(v) => void act(`role-${r.id}`, () => updateUser(r.id, { role: v }))} />
          ) },
          { key: 'status', header: 'Status', width: 'md', render: (r) => (
            <Switch checked={!r.disabled} hideLabel stateLabels={['Enabled', 'Disabled']}
              disabled={r.id === selfId || busy !== null} label={`${r.username} enabled`}
              onChange={(v) => void act(`status-${r.id}`, () => updateUser(r.id, { disabled: !v }))} />
          ) },
          { key: '2fa', header: 'Two-factor', width: 'sm', render: (r) => (
            r.totp_enabled ? <Chip tone="neutral">on</Chip> : <Text role="caption" as="span">at next sign-in</Text>
          ) },
          { key: 'login', header: 'Last sign-in', width: 'md', render: (r) => (
            <span title={dateTime(r.last_login_at)}><Text role="caption" as="span">{r.last_login_at ? ago(r.last_login_at) : 'Never'}</Text></span>
          ) },
          { key: 'actions', header: 'Actions', width: 'lg', align: 'end', render: (r) => (
            <Inline gap={2} justify="end" wrap={false}>
              <Button size="sm" icon="lock" disabled={r.id === selfId} aria-label={`Reset the password of ${r.username}`}
                title={r.id === selfId ? 'Change your own password from your account menu' : undefined}
                onClick={() => setResetting(r)}>Reset password</Button>
              <Button size="sm" disabled={r.id === selfId || !r.totp_enabled} aria-label={`Reset two-factor of ${r.username}`}
                title={r.id === selfId ? 'Ask another admin to reset yours' : undefined}
                onClick={() => setResetting2fa(r)}>Reset two-factor</Button>
              <Button size="sm" variant="danger" icon="trash" disabled={r.id === selfId} aria-label={`Delete ${r.username}`}
                onClick={() => setDeleting(r)}>Delete</Button>
            </Inline>
          ) },
        ]}
      />
      <Text role="caption">New users and reset passwords are temporary: the user picks their own at the next sign-in. Everyone sets up two-factor sign-in at their first sign-in. Disabling a user, changing their role or resetting their two-factor signs them out everywhere. The last active admin can&apos;t be disabled, demoted or deleted.</Text>
      {creating && <NewUserDialog roles={roles} existing={rows.map((r) => r.username.toLowerCase())} onClose={() => setCreating(false)} onDone={refresh} />}
      {resetting && <ResetDialog user={resetting} onClose={() => setResetting(null)} onDone={refresh} />}
      {resetting2fa && (
        <AlertDialog open onClose={() => setResetting2fa(null)} title={`Reset two-factor for ${resetting2fa.username}?`}
          body="They are signed out everywhere and set up two-factor again at their next sign-in, with their current password. Do this when they've lost their phone and their recovery codes."
          confirmLabel="Reset two-factor" busy={busy === 'reset2fa'}
          onConfirm={() => act('reset2fa', async () => { await resetTwoFactor(resetting2fa.id); setResetting2fa(null); })} />
      )}
      {deleting && (
        <AlertDialog open onClose={() => setDeleting(null)} title={`Delete ${deleting.username}?`}
          body="They are signed out at once and can't sign in again. Circuits, chats and builds stay."
          confirmLabel="Delete user" confirmText={deleting.username} busy={busy === 'delete'}
          onConfirm={() => act('delete', async () => { await deleteUser(deleting.id); setDeleting(null); })} />
      )}
    </Stack>
  );
}

/** Shows a temporary password once, with a copy hint; the server never returns it again. */
function TemporaryPassword({ value }: { value: string }) {
  return (
    <Callout kind="info" title="Temporary password">
      <Stack gap={2}>
        <Text role="code" as="span" strong>{value}</Text>
        <Text role="caption" as="span">Send it to the user over a private channel. It isn&apos;t shown again; they must change it when they sign in.</Text>
      </Stack>
    </Callout>
  );
}

function NewUserDialog({ roles, existing, onClose, onDone }: { roles: string[]; existing: string[]; onClose: () => void; onDone: () => Promise<unknown> }) {
  const [username, setUsername] = useState('');
  const [role, setRole] = useState('user');
  const [password] = useState(temporaryPassword);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [created, setCreated] = useState<string | null>(null);
  const nameError = username && !USERNAME.test(username)
    ? "3 to 64 characters: letters, digits, '.', '_', '@' or '-', starting with a letter or digit."
    : existing.includes(username.toLowerCase()) ? 'That user already exists.' : undefined;

  async function submit() {
    if (!username || nameError) return;
    setBusy(true); setError(null);
    try {
      await createUser({ username, role, password });
      setCreated(username);
      await onDone();
    } catch (e) { setError(errorText(e)); } finally { setBusy(false); }
  }

  return (
    <Dialog open onClose={onClose} title={created ? `${created} can sign in` : 'New user'}
      footer={created
        ? <Inline gap={3} justify="end"><Button variant="primary" onClick={onClose}>Done</Button></Inline>
        : <Inline gap={3} justify="end"><Button variant="text" onClick={onClose}>Cancel</Button><Button variant="primary" loading={busy} disabled={!username || !!nameError} onClick={() => void submit()}>Create user</Button></Inline>}>
      {created ? <TemporaryPassword value={password} /> : (
        <form onSubmit={(e) => { e.preventDefault(); void submit(); }}>
          <Stack gap={5}>
            {error && <Callout kind="error">{error}</Callout>}
            <Field label="Username" htmlFor="new-user" error={nameError}>
              <TextInput id="new-user" mono autoFocus autoComplete="off" value={username} onChange={(e) => setUsername(e.target.value.trim())} />
            </Field>
            <NativeSelect label="Role" value={role} onChange={setRole} options={roles.map((x) => ({ value: x, label: x === 'admin' ? 'admin · can manage users' : x }))} />
            <Text role="caption">A temporary password is generated and shown once the user is created.</Text>
          </Stack>
        </form>
      )}
    </Dialog>
  );
}

function ResetDialog({ user, onClose, onDone }: { user: UserRow; onClose: () => void; onDone: () => Promise<unknown> }) {
  const [password] = useState(temporaryPassword);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState(false);
  const problem = passwordProblem(password, user.username);

  async function submit() {
    setBusy(true); setError(null);
    try { await resetPassword(user.id, password); setDone(true); await onDone(); } catch (e) { setError(errorText(e)); } finally { setBusy(false); }
  }

  return (
    <Dialog open onClose={onClose} title={`Reset the password of ${user.username}?`}
      description={done ? undefined : 'They are signed out everywhere and must pick a new password at the next sign-in.'}
      footer={done
        ? <Inline gap={3} justify="end"><Button variant="primary" onClick={onClose}>Done</Button></Inline>
        : <Inline gap={3} justify="end"><Button variant="text" onClick={onClose}>Cancel</Button><Button variant="primary" loading={busy} disabled={!!problem} onClick={() => void submit()}>Reset password</Button></Inline>}>
      {error && <Callout kind="error">{error}</Callout>}
      {done && <TemporaryPassword value={password} />}
    </Dialog>
  );
}

/** Admin-only: downloads the database as a SQL file with AI provider keys decrypted. */
function ExportSection({ onDone }: { onDone: () => void }) {
  const [open, setOpen] = useState(false);
  const [password, setPassword] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState<string | null>(null);

  function close() { setOpen(false); setPassword(''); setError(null); }

  async function submit() {
    if (!password) return;
    setBusy(true); setError(null);
    try {
      setSaved(await exportData(password));
      close();
    } catch (e) { setError(errorText(e)); } finally { setBusy(false); onDone(); }
  }

  return (
    <Stack gap={4}>
      <Text role="h3" as="h2">Export</Text>
      <Text role="caption">Download the whole database as a SQL file. AI provider API keys are decrypted in it.</Text>
      {saved && <Callout kind="info" title={`Downloaded ${saved}`}>It holds plaintext secrets. Store it like a password and delete it when you are done.</Callout>}
      <Inline gap={3}><Button icon="download" onClick={() => { setSaved(null); setOpen(true); }}>Export data</Button></Inline>
      <Text role="caption">Left out: sessions, two-factor secrets, recovery codes and password hashes. Tenant connector secrets are not in the database and are not included. It is a one-way export, not a backup to restore. Every export is written to Recent activity.</Text>
      {open && (
        <Dialog open onClose={close} title="Export the database?"
          description="The file will contain plaintext secrets. Enter your password to continue."
          footer={<Inline gap={3} justify="end"><Button variant="text" onClick={close}>Cancel</Button><Button variant="primary" loading={busy} disabled={!password} onClick={() => void submit()}>Export</Button></Inline>}>
          <form onSubmit={(e) => { e.preventDefault(); void submit(); }}>
            <Stack gap={4}>
              {error && <Callout kind="error">{error}</Callout>}
              <Field label="Your password" htmlFor="export-password">
                <SecretInput id="export-password" autoFocus autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} />
              </Field>
            </Stack>
          </form>
        </Dialog>
      )}
    </Stack>
  );
}

function SecurityTab({ me }: { me: Me }) {
  const qc = useQueryClient();
  const security = useQuery({ queryKey: authKeys.security, queryFn: getSecurity });
  const audit = useQuery({ queryKey: authKeys.audit, queryFn: () => getAudit(100) });
  const key = security.data?.key;
  return (
    <Stack gap={6}>
      {security.isError && <Callout kind="error">{errorText(security.error)}</Callout>}
      {key && !key.loaded && <Callout kind="error" title="No master key">{key.error}</Callout>}
      {key?.loaded && (
        <Stack gap={4}>
          <Text role="h3" as="h2">Master key</Text>
          <StatusLine status="ok">Loaded. Secrets are encrypted with it at rest.</StatusLine>
          <KeyValue items={[
            { key: 'Fingerprint', value: key.fingerprint, mono: true },
            { key: 'Mounted from', value: key.source, mono: true },
            { key: 'Encryption', value: key.algorithm },
            { key: 'AI provider keys', value: String(key.provider_keys ?? 0) },
            { key: 'Tenant secrets file', value: key.runtime_store ? `${key.runtime_store}${key.runtime_store_exists ? '' : ' (none saved yet)'}` : '—', mono: true },
          ]} />
          <Text role="caption">The key comes from the mounted secret file and never leaves the server. To replace it, every saved secret has to be entered again; key rotation is not available yet. Keep a copy of the key apart from the data volume: without it, saved secrets can&apos;t be read.</Text>
        </Stack>
      )}
      {security.data && (
        <KeyValue layout="grid" items={[
          { key: 'Users', value: String(security.data.users) },
          { key: 'Active sessions', value: String(security.data.sessions) },
        ]} />
      )}
      {can(me, PERM.export) && <ExportSection onDone={() => void qc.invalidateQueries({ queryKey: authKeys.audit })} />}
      <Stack gap={3}>
        <Text role="h3" as="h2">Recent activity</Text>
        <DataTable<{ i: number } & NonNullable<typeof audit.data>['events'][number]>
          label="Audit log"
          density="sm"
          rows={(audit.data?.events ?? []).map((e, i) => ({ ...e, i }))}
          rowKey={(e) => String(e.i)}
          empty={<EmptyState icon="list" title="Nothing yet" body="Sign-ins and user changes show up here." />}
          columns={[
            { key: 'at', header: 'When', width: 'md', render: (e) => <span title={dateTime(e.at)}><Text role="caption" as="span">{ago(e.at)}</Text></span> },
            { key: 'action', header: 'Event', rowHeader: true, render: (e) => (
              <Inline gap={2} align="center"><Text role="code" as="span">{e.action}</Text>{!e.ok && <Chip tone="neutral">failed</Chip>}</Inline>
            ) },
            { key: 'who', header: 'By', width: 'md', render: (e) => <Text role="code" as="span">{e.actor ?? '—'}</Text> },
            { key: 'target', header: 'Target', width: 'md', render: (e) => <Text role="code" as="span">{e.target ?? ''}</Text> },
            { key: 'detail', header: 'Detail', render: (e) => <Text role="caption" as="span">{[e.detail, e.ip].filter(Boolean).join(' · ')}</Text> },
          ]}
        />
      </Stack>
    </Stack>
  );
}
