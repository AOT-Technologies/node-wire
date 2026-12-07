// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
// Output tab: a run's final result — the last step's output on success, the stopping error on failure.
import { Callout, CodeBlock, ErrorView, Stack, Text } from '../../ui';
import type { Run, StepRun } from '../../lib/types';

const finishedAt = (s: StepRun) => (s.finished_at ? Date.parse(s.finished_at) : -Infinity);

/** The step whose output is the run's result: the last step to finish ok with an output (trigger excluded). */
export function finalStep(run: Run): StepRun | null {
  const done = run.steps.filter((s) => s.step_id !== 'trigger' && s.status === 'ok' && s.output != null);
  if (!done.length) return null;
  return done.reduce((a, b) => (finishedAt(b) > finishedAt(a) || (finishedAt(b) === finishedAt(a) && b.ord > a.ord) ? b : a));
}

/** The step that stopped the run: its recorded failed step, else the first unhandled failure. */
export function failingStep(run: Run): StepRun | null {
  return run.steps.find((s) => s.step_id === run.failed_step) ?? run.steps.find((s) => s.status === 'failed' && !s.handled) ?? null;
}

export function RunOutput({ run, numbers, title }: { run: Run; numbers: Record<string, number>; title: (stepId: string) => string }) {
  const stepName = (s: StepRun) => `step ${numbers[s.step_id] ?? s.ord} · ${title(s.step_id)}`;
  if (run.status === 'running') return <Text role="small" tone="muted">Running… the output appears when the run finishes.</Text>;

  if (run.status === 'failed') {
    const f = failingStep(run);
    return (
      <Stack gap={3}>
        <Callout kind="error" title={f ? `Failed at ${stepName(f)}` : 'Run failed'}>{run.message}</Callout>
        {f?.error && <ErrorView error={f.error} durationMs={f.duration_ms} input={f.inputs} ctxPath={`ctx.steps.${f.step_id}.error`} titleAs="h4" />}
      </Stack>
    );
  }

  if (run.status === 'cancelled') return <Callout kind="warning" title="Run cancelled">{run.message}</Callout>;

  const last = finalStep(run);
  return (
    <Stack gap={3}>
      <Callout kind="ready" title={last ? `Succeeded · output of ${stepName(last)}` : 'Succeeded'}>
        {run.handled_errors ? `${run.handled_errors} handled error${run.handled_errors === 1 ? '' : 's'} along the way.` : run.message}
      </Callout>
      {last
        ? <CodeBlock title={`Output · ctx.steps.${last.step_id}.output`} code={JSON.stringify(last.output, null, 2)} copy maxLines={40} />
        : <Text role="small" tone="muted">The run finished without producing an output.</Text>}
    </Stack>
  );
}
