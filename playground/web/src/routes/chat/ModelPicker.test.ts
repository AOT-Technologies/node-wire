// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
import { describe, expect, it } from 'vitest';
import type { Models } from '../../lib/types';
import { connectionOf, kindLabel } from './ModelPicker';

const models: Models = {
  options: [], default: null,
  kinds: [{ kind: 'groq', label: 'Groq', endpoint: 'https://api.groq.com/openai/v1', editable: false, needs_key: true }],
  local_models: [{ id: 'lm_1', name: 'My Groq', kind: 'groq', endpoint: 'https://api.groq.com/openai/v1', models: ['llama'], has_key: true }],
};

describe('model picker helpers', () => {
  it('finds the connection in a chat model id', () => {
    expect(connectionOf('local/lm_1/llama-3.3-70b')).toBe('lm_1');
    expect(connectionOf('local/lm_1/meta/llama:free')).toBe('lm_1');
    expect(connectionOf('groq/llama')).toBeNull();
    expect(connectionOf(null)).toBeNull();
  });
  it('labels a provider kind', () => {
    expect(kindLabel(models, 'groq')).toBe('Groq');
    expect(kindLabel(models, 'other')).toBe('other');
  });
});
