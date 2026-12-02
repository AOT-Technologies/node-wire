// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
import { describe, expect, it } from 'vitest';
import {
  credentialFields, describeModel, flipModel, fieldError, modelProblem, modelShortName, needsAttention, normalizeModelId, pickerGroups,
  providerModelList, splitLocal, suggestName,
} from './aiModels';
import type { CliConnection, ModelConnection, Models } from './types';

const prov = (over: Partial<ModelConnection>): ModelConnection => ({
  id: 'groq', name: 'groq', kind: 'groq', endpoint: 'https://api.groq.com/openai/v1', models: ['llama-a'], catalog: ['llama-a', 'llama-b'],
  status: 'ok', checked_at: null, has_key: true, key_hint: '••••77d0', ...over,
});

const cli: CliConnection = {
  id: 'claude', label: 'Claude Code', installed: true, binary: '/usr/local/bin/claude', version: '2.1.3',
  models: ['opus', 'sonnet'], catalog: ['opus', 'sonnet', 'haiku'], status: 'ok', detail: null, checked_at: null,
};

const models: Models = {
  options: [], default: null, claude_available: true, cli: [cli],
  claude: [{ id: 'claude/opus', label: 'Claude Opus' }, { id: 'claude/sonnet', label: 'Claude Sonnet' }],
  kinds: [
    { kind: 'groq', label: 'Groq', endpoint: 'https://api.groq.com/openai/v1', editable: false, needs_key: true },
    { kind: 'anthropic', label: 'Anthropic', endpoint: 'https://api.anthropic.com/v1', editable: false, needs_key: true },
    { kind: 'openai', label: 'OpenAI or OpenAI-compatible', endpoint: 'https://api.openai.com/v1', editable: true, needs_key: true },
    { kind: 'ollama', label: 'Ollama', endpoint: 'http://localhost:11434', editable: true, needs_key: false },
  ],
  local_models: [
    prov({}),
    prov({ id: 'anthropic-team', name: 'anthropic-team', kind: 'anthropic', models: ['claude-sonnet-4-5'], catalog: ['claude-sonnet-4-5'] }),
  ],
};

describe('model ids', () => {
  it('normalizes the bare Claude Code ids saved before model ids', () => {
    expect(normalizeModelId('sonnet')).toBe('claude/sonnet');
    expect(normalizeModelId('local/groq/llama')).toBe('local/groq/llama');
    expect(normalizeModelId(null)).toBe('');
  });
  it('splits provider model ids, keeping slashes in the model', () => {
    expect(splitLocal('local/or/meta-llama/llama-3')).toEqual({ provider: 'or', model: 'meta-llama/llama-3' });
    expect(splitLocal('claude/sonnet')).toBeNull();
    expect(splitLocal('local/x')).toBeNull();
  });
  it('names a model without the shared state', () => {
    expect(modelShortName('sonnet')).toBe('Claude Sonnet');
    expect(modelShortName(undefined)).toBe('Claude Sonnet');
    expect(modelShortName('local/groq/llama-a')).toBe('llama-a');
  });
});

describe('pickers', () => {
  const titles = (k: Parameters<typeof pickerGroups>[1]) => pickerGroups(models, k).map((g) => g.title);
  it('lists what each agent can run', () => {
    expect(titles('all')).toEqual(['Claude Code', 'Groq', 'anthropic-team · Anthropic']);
    expect(titles('connections')).toEqual(['Groq', 'anthropic-team · Anthropic']);
    expect(titles('claude')).toEqual(['Claude Code', 'anthropic-team · Anthropic']);
    expect(pickerGroups(models, 'all', 'groq').map((g) => g.title)).not.toContain('Groq');
  });
  it('offers only the models turned on', () => {
    expect(pickerGroups(models, 'connections')[0].items).toEqual([{ id: 'local/groq/llama-a', name: 'llama-a' }]);
  });
  it('says when there are no providers', () => {
    const none = { ...models, local_models: [] };
    expect(pickerGroups(none, 'connections')).toEqual([{ title: 'Providers', items: [], emptyText: 'No providers yet.' }]);
  });
  it('describes the picked model', () => {
    expect(describeModel(models, 'claude/opus')).toEqual({ name: 'Claude Opus', sub: 'claude/opus', kind: 'CLAUDE CODE' });
    expect(describeModel(models, 'local/groq/llama-a')).toEqual({ name: 'llama-a', sub: 'local/groq/llama-a', kind: 'GROQ' });
    expect(describeModel(models, '', 'claude/sonnet').name).toBe('Use default (Claude Sonnet)');
  });
  it('explains a model that can no longer run', () => {
    expect(modelProblem(models, 'local/groq/llama-a')).toBeNull();
    expect(modelProblem(models, 'local/groq/llama-b')).toMatch(/turned off in groq/);
    expect(modelProblem(models, 'local/gone/x')).toMatch(/gone was removed/);
    expect(modelProblem(models, 'claude/sonnet', 'connections')).toMatch(/Chat needs a model from a provider/);
    expect(modelProblem(models, 'local/groq/llama-a', 'claude')).toMatch(/Only Claude models/);
    expect(modelProblem({ ...models, claude_available: false }, 'sonnet')).toMatch(/isn’t installed/);
    expect(modelProblem(models, 'claude/haiku')).toMatch(/Claude Haiku is turned off in Claude Code/);
  });
});

describe('providers', () => {
  it('asks each type for what it needs', () => {
    expect(credentialFields(models.kinds[0]).map((f) => f.key)).toEqual(['api_key']);
    expect(credentialFields(models.kinds[2]).map((f) => [f.key, !!f.optional])).toEqual([['api_key', false], ['endpoint', true]]);
    const ollama = credentialFields(models.kinds[3]);
    expect(ollama).toHaveLength(1);
    expect(ollama[0]).toMatchObject({ key: 'endpoint', label: 'Server URL', initial: 'http://localhost:11434' });
  });
  it('checks credentials before testing them', () => {
    const [key] = credentialFields(models.kinds[0]);
    const [, url] = credentialFields(models.kinds[2]);
    expect(fieldError(key, '', false)).toBe('API key is required.');
    expect(fieldError(key, '', true)).toBeNull();
    expect(fieldError(url, '', false)).toBeNull();
    expect(fieldError(url, 'api.example.com', false)).toMatch(/full URL/);
  });
  it('suggests a free name', () => {
    expect(suggestName('groq', ['openai'])).toBe('groq');
    expect(suggestName('groq', ['groq', 'groq-2'])).toBe('groq-3');
  });
  it('lists the catalog then the ids added by hand', () => {
    expect(providerModelList(prov({ models: ['llama-b', 'mine'] }))).toEqual([
      { id: 'llama-a', on: false, custom: false },
      { id: 'llama-b', on: true, custom: false },
      { id: 'mine', on: true, custom: true },
    ]);
  });
  it('turns a model on in the catalog’s order, hand-added ids last', () => {
    expect(flipModel(['opus', 'sonnet', 'haiku'], ['haiku', 'mine'], 'opus', true)).toEqual(['opus', 'haiku', 'mine']);
    expect(flipModel(['opus', 'sonnet', 'haiku'], ['opus', 'mine'], 'mine', false)).toEqual(['opus']);
  });
  it('flags installed Claude Code that failed its test, not a missing one', () => {
    expect(needsAttention({ ...models, cli: [{ ...cli, status: 'fail' }] })).toBe(true);
    expect(needsAttention({ ...models, cli: [{ ...cli, installed: false, status: 'fail' }] })).toBe(false);
  });
  it('flags a provider that failed its test or offers nothing', () => {
    expect(needsAttention(models)).toBe(false);
    expect(needsAttention({ ...models, local_models: [prov({ status: 'fail' })] })).toBe(true);
    expect(needsAttention({ ...models, local_models: [prov({ models: [] })] })).toBe(true);
  });
});
