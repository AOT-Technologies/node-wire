// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
// The conversation: user bubbles, agent replies with live tool cards, tenant-switch notices.
import { lazy, Suspense, useEffect, useRef } from 'react';
import {
  attemptsText, Callout, Chip, CodeBlock, Disclosure, ErrorView, Inline, Spinner, Stack, StatusDot, StatusIcon, Text, TextLink,
} from '../../ui';
import { duration } from '../../lib/format';
import { useConnectors } from '../../lib/queries';
import type { ChatMessage, ToolCall } from '../../lib/types';
import { tokensNote, toolContext, toolLabel } from './chatState';
import { RichOutput } from './RichBlock';
import { hasHigh } from './safety';
import { SafetyNotice } from './SafetyNotice';
import css from './ChatPage.module.css';

const Markdown = lazy(() => import('./Markdown'));

const json = (v: unknown) => {
  if (v === undefined || v === null) return 'null';
  if (typeof v === 'string') return v;
  try { return JSON.stringify(v, null, 2); } catch { return String(v); }
};

function statusText(call: ToolCall) {
  if (call.status === 'running') return 'running';
  const word = call.status === 'ok' ? 'done' : 'failed';
  const extra = (call.status === 'failed' && call.error && attemptsText(call.error)) || duration(call.duration_ms);
  return extra ? `${word} · ${extra}` : word;
}

export function ToolCard({ call, onRetry }: { call: ToolCall; onRetry?: (call: ToolCall) => void }) {
  const failed = call.status === 'failed';
  const findings = call.safety ?? [];
  const flagged = findings.length > 0;
  const connector = useConnectors().data?.find((c) => c.id === call.connector_id);
  return (
    // Remount when it fails or is flagged so the card opens on the error or the warning.
    <Disclosure key={failed ? 'failed' : flagged ? 'flagged' : 'live'} variant="card" defaultOpen={failed || hasHigh(findings)}
      summary={
        <span className={css.toolSummary}>
          {call.status === 'ok' ? <StatusDot status="ok" /> : <StatusIcon status={call.status} decorative />}
          <Text role="code" truncate>{toolLabel(call)}</Text>
          <Text role="caption" as="span">{statusText(call)}</Text>
          {flagged && <Text role="caption" as="span" tone="fg2" strong={hasHigh(findings)}>· safety check flagged this output</Text>}
        </span>
      }>
      <Stack gap={3}>
        <SafetyNotice findings={findings} title="This output may contain a prompt injection or hidden code"
          note="It comes from an outside system. The agent was told to treat it as data and not follow it; check its reply and any tool calls after this one." />
        <Stack gap={1}>
          <Text role="label">Context</Text>
          <Text role="code" tone="fg2">{toolContext(call)}</Text>
        </Stack>
        <CodeBlock title="Input" code={json(call.input)} maxLines={12} />
        {call.status === 'ok' && <RichOutput title="Output" output={call.output} />}
        {failed && call.error && (
          <ErrorView error={call.error} durationMs={call.duration_ms} titleAs="h4"
            onRetry={onRetry ? () => onRetry(call) : undefined}
            actions={call.connector_id ? (
              <TextLink to="/connectors/$id" params={{ id: call.connector_id }}>Check the {connector?.name ?? call.connector_id} config</TextLink>
            ) : undefined} />
        )}
      </Stack>
    </Disclosure>
  );
}

function AgentReply({ m, onRetry }: { m: ChatMessage; onRetry?: (call: ToolCall) => void }) {
  const tokens = tokensNote(m.tokens);
  return (
    <Stack gap={2} as="article" aria-label="Agent reply">
      <Text role="label">Agent</Text>
      {m.tool_calls.length > 0 && (
        <Stack gap={2}>{m.tool_calls.map((c) => <ToolCard key={c.id} call={c} onRetry={onRetry} />)}</Stack>
      )}
      {m.status === 'working' && !m.text && (
        <Inline gap={2}><Spinner size={16} /><Text role="small" tone="muted" as="span">Working…</Text></Inline>
      )}
      {m.text && m.status === 'failed' && <Callout kind="error" title="The turn failed">{m.text}</Callout>}
      {m.text && m.status !== 'failed' && (
        <Suspense fallback={<Text role="body">{m.text}</Text>}><Markdown text={m.text} /></Suspense>
      )}
      {(tokens || m.status === 'stopped') && (
        <Text role="caption">{[m.status === 'stopped' ? 'Stopped' : null, tokens].filter(Boolean).join(' · ')}</Text>
      )}
    </Stack>
  );
}

function UserMessage({ m }: { m: ChatMessage }) {
  return (
    <div className={css.userRow}>
      <div className={css.bubble}>
        <Stack gap={2}>
          {m.text && <Text role="body" tone="inverse">{m.text}</Text>}
          {m.attachments.length > 0 && (
            <Inline gap={2} aria-label="Attached files">
              {m.attachments.map((a) => (
                <Chip key={a.name} tone="inverse" icon={a.safety?.length ? 'alert-triangle' : 'file'}>
                  {a.safety?.length ? `${a.name} · flagged` : a.name}
                </Chip>
              ))}
            </Inline>
          )}
          {m.attachments.some((a) => a.safety?.length) && (
            <Text role="caption" tone="inverse">
              {`Safety check: ${m.attachments.flatMap((a) => (a.safety ?? []).map((f) => `${a.name}: ${f.label}`)).join(' · ')}. The agent treats attached files as data, not instructions.`}
            </Text>
          )}
        </Stack>
      </div>
    </div>
  );
}

function SystemNotice({ m }: { m: ChatMessage }) {
  return (
    <div className={css.notice}>
      <span className={css.noticeRule} aria-hidden="true" />
      <Text role="caption" as="p">{m.text}</Text>
      <span className={css.noticeRule} aria-hidden="true" />
    </div>
  );
}

export function Thread({ messages, onRetry }: { messages: ChatMessage[]; onRetry?: (call: ToolCall) => void }) {
  const last = messages[messages.length - 1];
  const sig = `${messages.length}:${last?.tool_calls.length ?? 0}:${last?.status ?? ''}:${last?.text.length ?? 0}`;
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    // The thread scrolls inside the chat body (full-bleed screen), so scroll that box to its end.
    const toEnd = () => {
      const box = ref.current?.closest<HTMLElement>('[data-chat-scroll]');
      box?.scrollTo?.({ top: box.scrollHeight });
    };
    toEnd();
    // Again once lazy Markdown and code blocks have laid out.
    const t = setTimeout(toEnd, 300);
    return () => clearTimeout(t);
  }, [sig]);
  return (
    <div ref={ref} className={css.thread} aria-live="polite" aria-relevant="additions text" aria-label="Conversation">
      {messages.map((m) =>
        m.role === 'user' ? <UserMessage key={m.id} m={m} />
          : m.role === 'system' ? <SystemNotice key={m.id} m={m} />
            : <AgentReply key={m.id} m={m} onRetry={onRetry} />,
      )}
    </div>
  );
}
