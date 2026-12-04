// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
import { describe, expect, it } from 'vitest';
import type { Run, StepRun } from '../../lib/types';
import { buildCtx } from './RunPanel';

const step = (step_id: string, ord: number, status: StepRun['status'], extra: Partial<StepRun> = {}) => ({ step_id, ord, status, output: null, error: null, result: null, ...extra }) as StepRun;
const err = (code: string) => ({ code, category: 'BUSINESS', message: `${code} happened` }) as StepRun['error'];

describe('the Context tab rebuilds ctx from the run', () => {
  it('sets ctx.error to the latest failure, like the engine', () => {
    const run = {
      tenant: 'acme', inputs: { x: 1 },
      // Out of order on purpose: the latest failure is the one with the highest ord.
      steps: [step('b', 3, 'failed', { error: err('B_DOWN'), handled: true }), step('trigger', 0, 'ok'), step('a', 1, 'failed', { error: err('A_DOWN'), handled: true }), step('h', 4, 'ok', { output: { y: 2 } })],
    } as unknown as Run;
    const ctx = buildCtx(run);
    expect(ctx.error).toEqual({ step: 'b', code: 'B_DOWN', category: 'BUSINESS', message: 'B_DOWN happened' });
    expect((ctx.steps as Record<string, unknown>).a).toEqual({ status: 'failed', error: err('A_DOWN') });
  });
  it('leaves ctx.error out when nothing failed', () => {
    expect(buildCtx({ tenant: 'acme', inputs: {}, steps: [step('a', 1, 'ok')] } as unknown as Run)).not.toHaveProperty('error');
  });
});
