// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
// Chat data: the chat list, one chat (kept live by its SSE stream), the tools a chat may use.
import { useCallback } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { API, get } from '../../lib/api';
import { keys, useConnectors, useEffectiveTenant } from '../../lib/queries';
import { useEventStream } from '../../lib/sse';
import type { Chat } from '../../lib/types';
import { applyChatEvent } from './chatState';

export interface ChatRow { id: string; title: string; model: string | null; updated_at: string; created_at: string; working: boolean }
export interface ChatTool {
  id: string; name: string; monogram: string; set_up: boolean; enabled: boolean;
  default_config?: string | null;
  /** The tenant's configs for this connector. */
  configs?: string[];
  /** The config picked in this chat; null = the tenant's default. */
  config?: string | null;
  /** ready: a config passed its connection test; failed / untested otherwise (null = not set up). */
  health?: ConfigHealth | null;
}
export type ConfigHealth = 'ready' | 'failed' | 'untested';

export const chatToolsKey = (id: string, tenant: string | null) => ['chat-tools', id, tenant] as const;

export const useChats = () =>
  useQuery({ queryKey: keys.chats, queryFn: () => get<{ items: ChatRow[] }>('chats').then((r) => r.items) });

/** One chat; while it's working, its SSE stream writes events straight into the cache. */
export function useChat(id: string | undefined) {
  const qc = useQueryClient();
  const q = useQuery({ queryKey: keys.chat(id ?? ''), enabled: !!id, queryFn: () => get<Chat>(`chats/${id}`) });
  const chat = q.data;
  const last = chat?.messages[chat.messages.length - 1]?.id ?? '';
  // A new turn appends a reply row, so the URL changes and a fresh stream opens for it.
  const url = id && chat?.working ? `${API}/chats/${encodeURIComponent(id)}/events?turn=${encodeURIComponent(last)}` : null;
  const onEvent = useCallback((event: string, data: any) => {
    if (!id) return;
    qc.setQueryData<Chat>(keys.chat(id), (prev) => applyChatEvent(prev, event, data));
    if (event === 'turn_finished' || (event === 'snapshot' && !data.working)) {
      qc.invalidateQueries({ queryKey: keys.chats });
    }
  }, [id, qc]);
  useEventStream(url, onEvent, ['turn_finished']);
  return q;
}

export function useChatTools(id: string | undefined) {
  const tenant = useEffectiveTenant();
  return useQuery({
    queryKey: chatToolsKey(id ?? '', tenant),
    enabled: !!id && tenant !== null,
    queryFn: () => get<{ tenant: string; transport: string; items: ChatTool[] }>(`chats/${id}/tools`),
  });
}

/** Before the chat exists (start screen): the tenant's connectors with draft switches and configs. */
export function useDraftTools(switches: Record<string, boolean>, configs: Record<string, string> = {}): ChatTool[] | undefined {
  const connectors = useConnectors().data;
  return connectors?.map((c) => ({
    id: c.id, name: c.name, monogram: c.monogram,
    set_up: c.status !== 'not_set_up',
    enabled: c.status !== 'not_set_up' && switches[c.id] !== false,
    default_config: c.default_config ?? null,
    configs: c.configs,
    config: configs[c.id] && c.configs.includes(configs[c.id]) ? configs[c.id] : null,
    health: c.status === 'not_set_up' ? null : c.status === 'ready' ? 'ready' : (c.failed_configs ?? 0) > 0 ? 'failed' : 'untested',
  }));
}
