// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
// Pure chat logic: SSE events folded into the cached chat view, attachment checks, labels.
import { modelProblem, splitLocal } from '../../lib/aiModels';
import type { Chat, ChatMessage, Models, ToolCall } from '../../lib/types';

/** Fold one SSE event from `/chats/{id}/events` into the cached chat. Unknown events are ignored. */
export function applyChatEvent(chat: Chat | undefined, event: string, data: any): Chat | undefined {
  if (event === 'snapshot') return data as Chat;
  if (!chat) return chat;
  switch (event) {
    case 'tool_started':
    case 'tool_finished':
      return upsertToolCall(chat, data as ToolCall);
    case 'answer':
      return updateMessage(chat, data.message_id, (m) => ({
        ...m,
        text: data.text ?? m.text,
        status: data.status ?? m.status,
        tokens: data.tokens ?? null,
      }));
    case 'turn_finished': {
      const next = updateMessage(chat, data.message_id, (m) => ({ ...m, status: data.status ?? m.status }));
      return { ...next, working: false };
    }
    default:
      return chat;
  }
}

function updateMessage(chat: Chat, id: string, fn: (m: ChatMessage) => ChatMessage): Chat {
  if (!chat.messages.some((m) => m.id === id)) return chat;
  return { ...chat, messages: chat.messages.map((m) => (m.id === id ? fn(m) : m)) };
}

function upsertToolCall(chat: Chat, call: ToolCall): Chat {
  const blank: Partial<ToolCall> = { output: null, error: null, duration_ms: null };
  if (!chat.messages.some((m) => m.id === call.message_id)) {
    // The reply row isn't cached yet (event raced the optimistic insert): add it.
    const reply: ChatMessage = {
      id: call.message_id, role: 'assistant', tenant: call.tenant, text: '', attachments: [], tokens: null,
      status: 'working', created_at: call.created_at, tool_calls: [],
    };
    chat = { ...chat, messages: [...chat.messages, reply] };
  }
  return updateMessage(chat, call.message_id, (m) => {
    const i = m.tool_calls.findIndex((c) => c.id === call.id);
    const merged = { ...blank, ...(i >= 0 ? m.tool_calls[i] : {}), ...call } as ToolCall;
    const tool_calls = i >= 0 ? m.tool_calls.map((c, j) => (j === i ? merged : c)) : [...m.tool_calls, merged];
    return { ...m, tool_calls };
  });
}

/** Optimistic rows right after a send / retry, until the stream's snapshot replaces them. */
export function withPendingTurn(
  chat: Chat,
  ids: { message_id: string; user_message_id?: string },
  user?: { text: string; tenant: string; attachments: { name: string; size: number }[] },
): Chat {
  const stamp = new Date().toISOString();
  const rows: ChatMessage[] = [];
  if (user && ids.user_message_id && !chat.messages.some((m) => m.id === ids.user_message_id)) {
    rows.push({
      id: ids.user_message_id, role: 'user', tenant: user.tenant, text: user.text, attachments: user.attachments,
      tokens: null, status: 'done', created_at: stamp, tool_calls: [],
    });
  }
  if (!chat.messages.some((m) => m.id === ids.message_id)) {
    rows.push({
      id: ids.message_id, role: 'assistant', tenant: user?.tenant ?? null, text: '', attachments: [], tokens: null,
      status: 'working', created_at: stamp, tool_calls: [],
    });
  }
  return { ...chat, working: true, messages: [...chat.messages, ...rows] };
}

// ---- attachments --------------------------------------------------------------------------
export const ATTACHMENT_EXTS = ['.txt', '.md', '.json', '.csv', '.yaml', '.yml'];
export const ATTACHMENT_ACCEPT = ATTACHMENT_EXTS.join(',');
export const ATTACHMENT_MAX_BYTES = 1_000_000;

/** Why a file can't be attached, or null when it can. */
export function attachmentProblem(file: { name: string; size: number }): string | null {
  const lower = file.name.toLowerCase();
  if (!ATTACHMENT_EXTS.some((e) => lower.endsWith(e))) return `${file.name}: text files only for now (.txt .md .json .csv .yaml)`;
  if (file.size > ATTACHMENT_MAX_BYTES) return `${file.name}: larger than 1 MB`;
  return null;
}

// ---- labels -------------------------------------------------------------------------------
/** `connector.action` when the server resolved both, else the raw MCP tool name. */
export function toolLabel(call: Pick<ToolCall, 'tool' | 'connector_id' | 'action'>): string {
  return call.connector_id && call.action ? `${call.connector_id}.${call.action}` : call.tool;
}

export function toolContext(call: Pick<ToolCall, 'tenant' | 'config'>): string {
  return `X-Tenant-ID: ${call.tenant} · config: ${call.config ?? 'none'}`;
}

export function transportLine(transport: string | null | undefined): string {
  return transport === 'proxy' ? 'MCP via ToolHive proxy · auto-retry on' : 'MCP in-process · auto-retry on';
}

export const tokensNote = (n: number | null | undefined) => (n ? `≈ ${n.toLocaleString('en-US')} tokens` : null);

export function modelLabel(models: Models | undefined, id: string | null | undefined): string {
  if (!id) return 'No model';
  const found = models?.options.find((o) => o.id === id)?.label;
  if (found) return found;
  // A model that's no longer offered (turned off, provider removed): "<provider> · <model>".
  const local = splitLocal(id);
  return local ? `${local.provider} · ${local.model}` : id;
}

/** The header status: "Agent online" only when the chat's model is turned on in a provider. */
export function agentStatus(models: Models | undefined, model: string | null | undefined, working: boolean): { status: 'ok' | 'run' | 'idle'; text: string } {
  if (working) return { status: 'run', text: 'Working' };
  if (!models) return { status: 'idle', text: 'Checking the model' };
  if (models.options.length === 0 && models.local_models.length === 0) return { status: 'idle', text: 'No model connected' };
  if (!model) return { status: 'idle', text: 'No model picked' };
  return modelProblem(models, model, 'connections') ? { status: 'idle', text: 'Model unavailable' } : { status: 'ok', text: 'Agent online' };
}

export const connectorsOnLabel = (n: number) => `${n} connector${n === 1 ? '' : 's'} on`;
