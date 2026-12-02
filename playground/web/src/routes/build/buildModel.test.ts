// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
import { describe, expect, it } from 'vitest';
import {
  aiStageIndex, applyBuildEvent, elapsedText, checklistState, checksSummary, cliStageIndex, commandLines, connectorIdError, methodCounts, servedText, costText, dataUrlToBase64,
  existingFromDetails, exposeCommand, marksFromEvent, normaliseRule, previewGenAll, type BuildView,
} from './buildModel';

const opts = { wiring: true, mcp: false, wheels: false, replace: false };

function view(over: Partial<BuildView> = {}): BuildView {
  return {
    id: 'build_1', kind: 'cli', connector_id: 'widgets', stage: 'generate', status: 'running', busy: true,
    created_at: '', updated_at: '', finished_at: null, cost_usd: null, duration_ms: null, touched: [], log: ['a'],
    options: opts, spec: null, command: null, actions: [], expose: null, checks: [], not_checked: [], gate: null,
    checks_passed: null, publish: null, error: null, ...over,
  };
}

describe('previewGenAll', () => {
  it('builds the default command (wheels and MCP host off)', () => {
    expect(previewGenAll('pgw', 'widgets-openapi.yaml', opts))
      .toBe('uv run nw gen-all --connector-id pgw --path widgets-openapi.yaml --no-wheel --no-mcp');
  });
  it('MCP host implies wheels', () => {
    expect(previewGenAll('pgw', 'a.json', { ...opts, mcp: true })).toBe('uv run nw gen-all --connector-id pgw --path a.json');
  });
  it('never adds --no-wire (config wiring is always on); adds --force, placeholders and quoting', () => {
    expect(previewGenAll('', 'my spec.yaml', { ...opts, wiring: false, replace: true }))
      .toBe('uv run nw gen-all --connector-id "<id>" --path "my spec.yaml" --no-wheel --no-mcp --force');
  });
  it('passes a URL spec straight to the CLI', () => {
    expect(previewGenAll('persona', 'https://github.com/o/r/blob/main/openapi.yaml', opts))
      .toBe('uv run nw gen-all --connector-id persona --path https://github.com/o/r/blob/main/openapi.yaml --no-wheel --no-mcp');
  });
});

describe('rules and expose command', () => {
  it('normalises selectors', () => {
    expect(normaliseRule(' method:get ')).toBe('method:GET');
    expect(normaliseRule('PATH: /results/**')).toBe('path:/results/**');
    expect(normaliseRule('list_*')).toBe('name:list_*');
    expect(normaliseRule('  ')).toBeNull();
  });
  it('renders nw expose new with selectors', () => {
    expect(exposeCommand('pgw', 'ro', ['method:GET'], ['path:/admin/*'], true))
      .toBe('uv run nw expose new pgw ro --select method:GET --exclude "path:/admin/*" --exclude method:DELETE');
    expect(exposeCommand('pgw', 'all', [], [], false)).toBe('uv run nw expose new pgw all --select "name:*"');
  });
});

describe('elapsedText', () => {
  it('formats a run time', () => {
    expect(elapsedText(7_000)).toBe('0:07');
    expect(elapsedText(64_000)).toBe('1:04');
    expect(elapsedText(3_723_000)).toBe('1:02:03');
    expect(elapsedText(-5)).toBe('0:00');
  });
});

describe('log_cleared', () => {
  it('empties the Output when a new run starts', () => {
    const j = { log: ['$ uv run nw gen-all', 'old line'] } as unknown as Parameters<typeof applyBuildEvent>[0];
    expect(applyBuildEvent(j, 'log_cleared', {})?.log).toEqual([]);
    expect(applyBuildEvent(applyBuildEvent(j, 'log_cleared', {}), 'log_line', { line: 'new' })?.log).toEqual(['new']);
  });
});

describe('applyBuildEvent', () => {
  it('replaces the view on snapshot / stage_changed / build_finished / progress views', () => {
    const next = view({ stage: 'expose', status: 'succeeded' });
    for (const ev of ['snapshot', 'stage_changed', 'build_finished', 'progress']) {
      expect(applyBuildEvent(view(), ev, next)).toBe(next);
    }
  });
  it('keeps the job for marks-only progress and unknown events', () => {
    const j = view();
    expect(applyBuildEvent(j, 'progress', { stage: 'build', marks: ['read'] })).toBe(j);
    expect(applyBuildEvent(j, 'something', {})).toBe(j);
  });
  it('appends log lines', () => {
    expect(applyBuildEvent(view(), 'log_line', { line: 'b' })?.log).toEqual(['a', 'b']);
    expect(applyBuildEvent(undefined, 'log_line', { line: 'b' })).toBeUndefined();
  });
  it('adds or replaces check results by id', () => {
    const j = applyBuildEvent(view(), 'check_result', { id: 'gate', label: 'Gate', status: 'failed' })!;
    expect(j.checks).toHaveLength(1);
    const k = applyBuildEvent(j, 'check_result', { id: 'gate', label: 'Gate', status: 'passed' })!;
    expect(k.checks).toEqual([{ id: 'gate', label: 'Gate', status: 'passed' }]);
  });
  it('extracts marks only from marks-only progress', () => {
    expect(marksFromEvent('progress', { stage: 'build', marks: ['read', 'auth'] })).toEqual(['read', 'auth']);
    expect(marksFromEvent('progress', view())).toBeNull();
    expect(marksFromEvent('log_line', { line: 'x' })).toBeNull();
  });
});

describe('stages', () => {
  it('maps CLI and AI stages to stepper indexes', () => {
    expect(['generate', 'expose', 'test', 'publish', 'done'].map(cliStageIndex)).toEqual([0, 1, 2, 3, 3]);
    expect(['resources', 'review', 'build', 'test', 'publish', 'done'].map(aiStageIndex)).toEqual([0, 0, 1, 2, 3, 3]);
  });
});

describe('checklistState', () => {
  it('ticks marks, runs the next, waits the rest', () => {
    const s = checklistState({ stage: 'build', status: 'running', duration_ms: null, cost_usd: null }, ['read']);
    expect(s.map((x) => x.status)).toEqual(['ok', 'running', 'waiting', 'waiting', 'waiting']);
  });
  it('a later mark implies earlier steps', () => {
    const s = checklistState({ stage: 'build', status: 'running', duration_ms: null, cost_usd: null }, ['generate']);
    expect(s.map((x) => x.status)).toEqual(['ok', 'ok', 'ok', 'ok', 'running']);
  });
  it('marks the failed step', () => {
    const s = checklistState({ stage: 'build', status: 'failed', duration_ms: null, cost_usd: null }, ['read', 'auth']);
    expect(s.map((x) => x.status)).toEqual(['ok', 'ok', 'failed', 'not_run', 'not_run']);
  });
  it('a finished build is all done, with time and cost', () => {
    const s = checklistState({ stage: 'build', status: 'succeeded', duration_ms: 46_200, cost_usd: 0.381 }, []);
    expect(s.every((x) => x.status === 'ok')).toBe(true);
    expect(s[4].label).toBe('Done in 46 s · ≈ $0.38');
  });
});

describe('helpers', () => {
  it('validates connector ids', () => {
    expect(connectorIdError('')).toBeUndefined();
    expect(connectorIdError('pgw_ui_check')).toBeUndefined();
    expect(connectorIdError('1abc')).toBeDefined();
    expect(connectorIdError('Abc')).toBeDefined();
  });
  it('reads the overwritten list from a 400', () => {
    expect(existingFromDetails({ existing: ['packages/connectors/x'] })).toEqual(['packages/connectors/x']);
    expect(existingFromDetails(null)).toEqual([]);
  });
  it('strips the data URL prefix', () => {
    expect(dataUrlToBase64('data:application/json;base64,eyJ9')).toBe('eyJ9');
  });
  it('formats cost and the checks summary', () => {
    expect(costText(null)).toBe('');
    expect(costText(0.01)).toBe('≈ $0.01');
    expect(checksSummary([])).toBe('Not run');
    expect(checksSummary([{ id: 'a', label: 'A', status: 'passed' }, { id: 'b', label: 'B', status: 'failed' }])).toBe('1 of 2 passed');
    expect(checksSummary([{ id: 'a', label: 'A', status: 'passed' }])).toBe('All 1 passed');
  });
});

describe('display helpers', () => {
  it('breaks commands into continuation lines, keeping id and path on the first', () => {
    expect(commandLines('uv run nw gen-all --connector-id pgw --path a.json --no-wheel --no-mcp'))
      .toBe('uv run nw gen-all --connector-id pgw --path a.json \\\n  --no-wheel \\\n  --no-mcp');
    expect(commandLines('uv run nw expose new pgw ro --select method:GET', [])).toBe('uv run nw expose new pgw ro \\\n  --select method:GET');
  });
  it('describes served actions and method counts', () => {
    expect(servedText({ expose: null, actions: [{ name: 'a' }, { name: 'b' }] as never })).toBe('All 2 · no profile');
    expect(servedText({ expose: { profile: 'ro', count: 1, total: 2 } as never, actions: [] })).toBe('1 of 2 · ro');
    expect(methodCounts([{ method: 'GET' }, { method: 'POST' }, { method: 'GET' }])).toBe('GET 2 · POST 1');
  });
});
