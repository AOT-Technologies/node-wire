// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
import { describe, expect, it } from 'vitest';
import { jsonataError } from './jsonataCheck';

describe('jsonataError', () => {
  it('accepts valid JSONata and explains invalid', async () => {
    expect(await jsonataError('ctx.trigger.sev = "high" ? "#oncall" : "#alerts"')).toBeNull();
    expect(await jsonataError('{"n": $count(ctx.steps.read.output.items)}')).toBeNull();
    expect(await jsonataError('ctx.a +')).toMatch(/.+/);
    expect(await jsonataError('   ')).toBe('Write an expression.');
  });
});
