// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
import { describe, expect, it } from 'vitest';
import { configHealth } from './ConnectorsPage';

describe('configHealth', () => {
  it('is green when every config passed Test connection', () => {
    expect(configHealth({ configs: ['default', 'sandbox'], ready_configs: 2 })).toBe('ok');
  });
  it('is amber when only some configs passed', () => {
    expect(configHealth({ configs: ['default', 'sandbox'], ready_configs: 1 })).toBe('warn');
  });
  it('is amber when a config failed its test, even with none passing', () => {
    expect(configHealth({ configs: ['default'], ready_configs: 0, failed_configs: 1 })).toBe('warn');
  });
  it('is hollow when no config has been tested', () => {
    expect(configHealth({ configs: ['default'], ready_configs: 0, failed_configs: 0 })).toBe('idle');
    expect(configHealth({ configs: ['default'] })).toBe('idle');
  });
});
