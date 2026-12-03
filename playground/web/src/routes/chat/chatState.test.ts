// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
import { describe, expect, it } from 'vitest';
import type { Chat, Models, ToolCall } from '../../lib/types';
import {
  agentStatus, applyChatEvent, attachmentProblem, configItems, configPick, configValue, connectorCaption, modelLabel, tokensNote, toolContext, toolLabel, transportLine, withConfig, withPendingTurn,
} from './chatState';

const chat = (over: Partial<Chat> = {}): Chat => ({
  id: 'chat_1', title: 'New chat', model: 'groq/llama', connector_switches: {}, created_at: 't0', updated_at: 't0',
  working: false, transport: 'in-process', messages: [], ...over,
});

const call = (over: Partial<ToolCall> = {}): ToolCall => ({
  id: 'call_1', message_id: 'msg_2', tool: 'http_generic_get', connector_id: 'http_generic', action: 'get',
  tenant: 'acme', config: 'default', input: { url: 'x' }, output: null, error: null, status: 'running',
  duration_ms: null, created_at: 't1', ...over,
});

const pending = () => withPendingTurn(chat(), { message_id: 'msg_2', user_message_id: 'msg_1' },
  { text: 'hi', tenant: 'acme', attachments: [{ name: 'a.txt', size: 3 }] });

describe('withPendingTurn', () => {
  it('adds the user message and a working reply, and marks the chat working', () => {
    const c = pending();
    expect(c.working).toBe(true);
    expect(c.messages.map((m) => [m.id, m.role, m.status])).toEqual([['msg_1', 'user', 'done'], ['msg_2', 'assistant', 'working']]);
    expect(c.messages[0].attachments).toEqual([{ name: 'a.txt', size: 3 }]);
  });

  it('is idempotent when the snapshot already has the rows', () => {
    const c = pending();
    expect(withPendingTurn(c, { message_id: 'msg_2', user_message_id: 'msg_1' }, { text: 'hi', tenant: 'acme', attachments: [] }).messages).toHaveLength(2);
  });

  it('a retry adds only the reply', () => {
    const c = withPendingTurn(chat(), { message_id: 'msg_9' });
    expect(c.messages.map((m) => m.role)).toEqual(['assistant']);
  });
});

describe('applyChatEvent', () => {
  it('snapshot replaces the chat', () => {
    const snap = chat({ title: 'From server' });
    expect(applyChatEvent(pending(), 'snapshot', snap)).toBe(snap);
    expect(applyChatEvent(undefined, 'snapshot', snap)).toBe(snap);
  });

  it('ignores small events before any snapshot', () => {
    expect(applyChatEvent(undefined, 'tool_started', call())).toBeUndefined();
  });

  it('tool_started appends a running call; tool_finished replaces it in place', () => {
    let c = applyChatEvent(pending(), 'tool_started', call())!;
    expect(c.messages[1].tool_calls).toHaveLength(1);
    expect(c.messages[1].tool_calls[0].status).toBe('running');
    c = applyChatEvent(c, 'tool_started', call({ id: 'call_2' }))!;
    c = applyChatEvent(c, 'tool_finished', call({ status: 'ok', output: { a: 1 }, duration_ms: 12 }))!;
    const calls = c.messages[1].tool_calls;
    expect(calls.map((x) => [x.id, x.status])).toEqual([['call_1', 'ok'], ['call_2', 'running']]);
    expect(calls[0].output).toEqual({ a: 1 });
    expect(calls[0].duration_ms).toBe(12);
  });

  it('a tool event for an unknown reply adds the reply row', () => {
    const c = applyChatEvent(chat(), 'tool_started', call({ message_id: 'msg_x' }))!;
    expect(c.messages).toHaveLength(1);
    expect(c.messages[0]).toMatchObject({ id: 'msg_x', role: 'assistant', status: 'working' });
  });

  it('answer fills the reply text, status and tokens', () => {
    const c = applyChatEvent(pending(), 'answer', { message_id: 'msg_2', text: 'Done.', status: 'done', tokens: 1234 })!;
    expect(c.messages[1]).toMatchObject({ text: 'Done.', status: 'done', tokens: 1234 });
    expect(c.working).toBe(true);
  });

  it('turn_finished ends the turn', () => {
    const c = applyChatEvent(pending(), 'turn_finished', { message_id: 'msg_2', status: 'stopped' })!;
    expect(c.working).toBe(false);
    expect(c.messages[1].status).toBe('stopped');
  });

  it('leaves the chat alone for unknown events and messages', () => {
    const c = pending();
    expect(applyChatEvent(c, 'heartbeat', {})).toBe(c);
    expect(applyChatEvent(c, 'answer', { message_id: 'nope', text: 'x' })).toBe(c);
  });
});

describe('attachmentProblem', () => {
  it('accepts small text files', () => {
    for (const n of ['a.txt', 'B.MD', 'c.json', 'd.csv', 'e.yaml', 'f.yml']) expect(attachmentProblem({ name: n, size: 10 })).toBeNull();
  });
  it('rejects other types and files over 1 MB', () => {
    expect(attachmentProblem({ name: 'scan.pdf', size: 10 })).toMatch(/text files only/);
    expect(attachmentProblem({ name: 'big.txt', size: 1_000_001 })).toMatch(/larger than 1 MB/);
  });
});

describe('labels', () => {
  it('names a tool connector.action, falling back to the MCP name', () => {
    expect(toolLabel(call())).toBe('http_generic.get');
    expect(toolLabel(call({ connector_id: null, action: null }))).toBe('http_generic_get');
  });
  it('builds the context line', () => {
    expect(toolContext(call())).toBe('X-Tenant-ID: acme · config: default');
  });
  it('names the transport', () => {
    expect(transportLine('in-process')).toBe('MCP in-process · auto-retry on');
    expect(transportLine('proxy')).toBe('MCP via ToolHive proxy · auto-retry on');
  });
  it('formats tokens only when reported', () => {
    expect(tokensNote(1234)).toBe('≈ 1,234 tokens');
    expect(tokensNote(null)).toBeNull();
  });
  it('labels a chat model, also one that is no longer offered', () => {
    const models: Models = {
      options: [{ id: 'local/groq/a', label: 'groq · a', provider: 'groq', model: 'a', note: null, source: 'connection' }],
      default: 'local/groq/a', kinds: [], cli: [], claude: [], claude_available: false,
      local_models: [{ id: 'groq', name: 'groq', kind: 'groq', endpoint: 'https://api.groq.com/openai/v1', models: ['a'], catalog: ['a', 'b'], status: 'ok', checked_at: null, has_key: true, key_hint: null }],
    };
    expect(modelLabel(models, 'local/groq/a')).toBe('groq · a');
    expect(modelLabel(models, 'local/groq/b')).toBe('groq · b');
    expect(agentStatus(models, 'local/groq/a', false).text).toBe('Agent online');
    expect(agentStatus(models, 'local/groq/b', false).text).toBe('Model unavailable');
  });
});

describe('agentStatus', () => {
  const conn = { id: 'lm_1', name: 'Groq', kind: 'groq', endpoint: 'https://api.groq.com/openai/v1', models: ['a'], catalog: ['a'], status: 'ok' as const, checked_at: null, has_key: true, key_hint: null };
  const none: Models = { options: [], default: null, kinds: [], local_models: [], cli: [], claude: [], claude_available: true };
  const some: Models = { ...none, options: [{ id: 'local/lm_1/a', label: 'Groq · a', provider: 'groq', model: 'a', note: null, source: 'connection' }], default: 'local/lm_1/a', local_models: [conn] };
  it('is online only with a model turned on in a provider', () => {
    expect(agentStatus(some, 'local/lm_1/a', false)).toEqual({ status: 'ok', text: 'Agent online' });
    expect(agentStatus(some, 'local/lm_1/typed', false).text).toBe('Model unavailable');
    // Claude Code runs chat like any provider: online when the model is turned on, not otherwise.
    const cli = { id: 'claude' as const, label: 'Claude Code', installed: true, binary: 'claude', version: '1', models: ['sonnet'], catalog: ['sonnet', 'opus'], status: 'ok' as const, detail: null, checked_at: null };
    expect(agentStatus({ ...some, cli: [cli] }, 'claude/sonnet', false).text).toBe('Agent online');
    expect(agentStatus({ ...some, cli: [cli] }, 'claude/opus', false).text).toBe('Model unavailable');
    expect(agentStatus({ ...some, claude_available: false }, 'claude/sonnet', false).text).toBe('Model unavailable');
  });
  it('says why it is not online', () => {
    expect(agentStatus(none, null, false)).toEqual({ status: 'idle', text: 'No model connected' });
    expect(agentStatus(some, null, false).text).toBe('No model picked');
    expect(agentStatus(some, 'local/lm_gone/a', false).text).toBe('Model unavailable');
    expect(agentStatus(undefined, null, false).status).toBe('idle');
  });
  it('shows a running turn as working', () => {
    expect(agentStatus(none, null, true)).toEqual({ status: 'run', text: 'Working' });
  });
});

describe('config picks', () => {
  it('lists every config once, marks the tenant default, and shows what calls use', () => {
    const t = { configs: ['default', 'staging'], default_config: 'default', config: null };
    expect(configItems(t)).toEqual([
      { value: 'default', label: 'default', hint: 'tenant default' }, { value: 'staging', label: 'staging', hint: undefined },
    ]);
    expect(configValue(t)).toBe('default');
    expect(configValue({ ...t, config: 'staging' })).toBe('staging');
  });
  it('picking the tenant default follows the default instead of pinning its name', () => {
    const t = { configs: ['default', 'staging'], default_config: 'default' };
    expect(configPick(t, 'default')).toBeNull();
    expect(configPick(t, 'staging')).toBe('staging');
  });
  it('keeps picks per tenant and drops a pick set back to the default', () => {
    const one = withConfig(undefined, 'acme', 'slack', 'staging');
    expect(one).toEqual({ acme: { slack: 'staging' } });
    const two = withConfig(one, 'beta', 'slack', 'prod');
    expect(two).toEqual({ acme: { slack: 'staging' }, beta: { slack: 'prod' } });
    expect(withConfig(two, 'acme', 'slack', null)).toEqual({ beta: { slack: 'prod' } });
  });
});

describe('connector caption', () => {
  it('says why a set-up connector needs configuring', () => {
    expect(connectorCaption({ configs: ['default'], default_config: 'default', health: 'ready' }, 'acme')).toBe('config: default');
    expect(connectorCaption({ configs: ['default'], default_config: 'default', health: 'failed' }, 'acme')).toBe('config: default · failed its test');
    expect(connectorCaption({ configs: ['a', 'b'], default_config: 'a', health: 'failed' }, 'acme')).toBe('2 configs for acme · none passed its test');
    expect(connectorCaption({ configs: ['default'], default_config: 'default', health: 'untested' }, 'acme')).toBe('config: default · not tested yet');
  });
});
