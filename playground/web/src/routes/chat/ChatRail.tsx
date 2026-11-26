// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
// Left rail: New chat + Recent (newest first) with rename/delete.
import { useId, useState } from 'react';
import { Link, useNavigate } from '@tanstack/react-router';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { AlertDialog, Button, Dialog, Field, IconButton, InlineStatus, Menu, Spinner, Stack, Text, TextInput } from '../../ui';
import { del, patch } from '../../lib/api';
import { keys } from '../../lib/queries';
import type { Chat } from '../../lib/types';
import { useChats, type ChatRow } from './chatQueries';
import css from './ChatPage.module.css';

export function ChatRail({ current }: { current: string | undefined }) {
  const chats = useChats();
  const navigate = useNavigate();
  const qc = useQueryClient();
  const [renaming, setRenaming] = useState<ChatRow | null>(null);
  const [deleting, setDeleting] = useState<ChatRow | null>(null);
  const remove = useMutation({
    mutationFn: (id: string) => del(`chats/${id}`),
    onSuccess: (_r, id) => {
      qc.setQueryData<ChatRow[]>(keys.chats, (prev) => prev?.filter((c) => c.id !== id));
      qc.removeQueries({ queryKey: keys.chat(id) });
      qc.invalidateQueries({ queryKey: keys.chats });
      setDeleting(null);
      if (id === current) navigate({ to: '/chat' });
    },
  });
  const items = chats.data ?? [];
  return (
    <aside className={css.rail} aria-label="Conversations">
      <Stack gap={5}>
        <Button icon="plus" full onClick={() => navigate({ to: '/chat' })}>New chat</Button>
        <Stack gap={2}>
          <span className={css.railLabel}><Text role="label" as="h2">Recent</Text></span>
          {chats.isLoading ? <Text role="small" tone="muted">Loading…</Text> : items.length === 0 ? (
            <Text role="small" tone="muted">No chats yet.</Text>
          ) : (
            <ul className={css.recent}>
              {items.map((c) => (
                <li key={c.id} className={css.recentRow}>
                  <Link to="/chat/$chatId" params={{ chatId: c.id }} className={css.recentLink} data-control=""
                    aria-current={c.id === current ? 'page' : undefined}>
                    <Text role="small" as="span" truncate strong={c.id === current}>{c.title}</Text>
                    {c.working && <Spinner size={16} label="Working" />}
                  </Link>
                  <Menu label={`Options for ${c.title}`}
                    trigger={<IconButton icon="more-horizontal" label={`Options for ${c.title}`} variant="ghost" size="sm" />} items={[
                    { label: 'Rename', icon: 'pencil', onSelect: () => setRenaming(c) },
                    { label: 'Delete', icon: 'trash', danger: true, onSelect: () => setDeleting(c) },
                  ]} />
                </li>
              ))}
            </ul>
          )}
        </Stack>
      </Stack>
      {renaming && <RenameDialog chat={renaming} onClose={() => setRenaming(null)} />}
      <AlertDialog open={!!deleting} onClose={() => setDeleting(null)} title="Delete this chat?"
        body={deleting ? `“${deleting.title}” and its tool calls are removed for good.` : undefined}
        confirmLabel="Delete" busy={remove.isPending} onConfirm={() => { if (deleting) remove.mutate(deleting.id); }} />
    </aside>
  );
}

function RenameDialog({ chat, onClose }: { chat: ChatRow; onClose: () => void }) {
  const id = useId();
  const qc = useQueryClient();
  const [title, setTitle] = useState(chat.title);
  const save = useMutation({
    mutationFn: () => patch<Chat>(`chats/${chat.id}`, { title: title.trim() }),
    onSuccess: (view) => {
      qc.setQueryData<Chat>(keys.chat(chat.id), (prev) => (prev ? { ...prev, title: view.title } : view));
      qc.invalidateQueries({ queryKey: keys.chats });
      onClose();
    },
  });
  return (
    <Dialog open onClose={onClose} title="Rename chat"
      footer={<>
        <Button variant="text" onClick={onClose}>Cancel</Button>
        <Button variant="primary" type="submit" form={`${id}-f`} loading={save.isPending} disabled={!title.trim()}>Save</Button>
      </>}>
      <form id={`${id}-f`} onSubmit={(e) => { e.preventDefault(); if (title.trim()) save.mutate(); }}>
        <Stack gap={3}>
          <Field label="Title" htmlFor={`${id}-t`}>
            <TextInput id={`${id}-t`} value={title} maxLength={80} autoFocus onChange={(e) => setTitle(e.target.value)} />
          </Field>
          {save.error && <InlineStatus kind="error">{(save.error as Error).message}</InlineStatus>}
        </Stack>
      </form>
    </Dialog>
  );
}
