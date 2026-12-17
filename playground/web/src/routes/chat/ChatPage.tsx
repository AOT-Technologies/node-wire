// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
// Chat (board 03): rail of chats, the thread with live tool cards, the composer. `/chat` is the start
// screen (the chat is created on first send); `/chat/$chatId` is one thread.
import { useState } from 'react';
import { useNavigate, useParams } from '@tanstack/react-router';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { Button, Callout, Chip, EmptyState, LinkButton, StatusLine, Text } from '../../ui';
import { post, patch } from '../../lib/api';
import { keys, useConnectors, useEffectiveTenant, useModels, useStatus } from '../../lib/queries';
import { openAiModels } from '../../lib/aiModels';
import type { Chat, Models, ToolCall } from '../../lib/types';
import { NoTenant } from '../shared/NoTenant';
import { ChatRail } from './ChatRail';
import { ChatSettings } from './ChatSettings';
import { useChat, useChatTools, useDraftTools, chatToolsKey, type ChatTool } from './chatQueries';
import { agentStatus, connectorsOnLabel, modelLabel, transportLine, withConfig, withPendingTurn } from './chatState';
import { Composer, type Attachment } from './Composer';
import { Thread } from './Thread';
import css from './ChatPage.module.css';

export default function ChatPage() {
  const { chatId } = useParams({ strict: false }) as { chatId?: string };
  return (
    <NoTenant>
      <div className={css.page}>
        <ChatRail current={chatId} />
        {chatId ? <ChatThread key={chatId} chatId={chatId} /> : <StartScreen />}
      </div>
    </NoTenant>
  );
}

/** Shared chrome: header (title + agent status line), scrolling body, composer or the setup hint. */
function ChatFrame(props: {
  title: string;
  models: Models | undefined;
  model: string | null;
  onModel: (id: string) => void;
  tools: ChatTool[] | undefined;
  onSwitch: (id: string, on: boolean) => void;
  onConfig: (id: string, config: string | null) => void;
  transport: string | null | undefined;
  working: boolean;
  sending: boolean;
  error: string | null;
  onSend: (text: string, attachments: Attachment[]) => Promise<boolean>;
  onStop?: () => void;
  stopping?: boolean;
  draft: string;
  setDraft: (v: string) => void;
  children: React.ReactNode;
}) {
  const tenant = useEffectiveTenant();
  const [settings, setSettings] = useState(false);
  const { models, model } = props;
  const noModel = models !== undefined && models.options.length === 0;
  const on = (props.tools ?? []).filter((t) => t.enabled).length;
  const settingsLabel = `${modelLabel(models, model)} · ${connectorsOnLabel(on)}`;
  const agent = agentStatus(models, model, props.working);
  return (
    <section className={css.main} aria-labelledby="chat-title">
      <header className={css.head}>
        <Text role="h3" as="h1" id="chat-title" truncate>{props.title}</Text>
        <StatusLine status={agent.status}>{`${agent.text} · ${transportLine(props.transport)}`}</StatusLine>
      </header>
      <div className={css.scroll} data-chat-scroll="">{props.children}</div>
      <div className={css.dock}>
        {props.error && <Callout kind="error">{props.error}</Callout>}
        {noModel && (
          <Callout kind="info" title="Connect a model to start chatting"
            action={<Button size="sm" icon="plus" onClick={() => openAiModels(models.local_models.length || models.claude_available ? '' : 'choose')}>{models.local_models.length || models.claude_available ? 'Open AI models' : 'Add provider'}</Button>}>
            <Text role="small">{models.mode === 'deployed'
              ? (models.local_models.length
                ? 'Turn on a model in one of your providers in AI models.'
                : 'Add a provider in AI models with its API key (Anthropic, OpenAI, Groq, OpenRouter or NVIDIA). The playground keeps the key encrypted.')
              : models.local_models.length || models.claude_available
                ? 'Turn on a model in Claude Code or one of your providers in AI models.'
                : 'Install Claude Code on the server, or add a provider in AI models with its API key (Anthropic, OpenAI, Groq, OpenRouter or NVIDIA) or a local Ollama. The playground keeps the key encrypted on this machine.'}</Text>
          </Callout>
        )}
        <Composer value={props.draft} onChange={props.setDraft} working={props.working} sending={props.sending}
          settingsLabel={settingsLabel} onOpenSettings={() => setSettings(true)} blocked={noModel || !model}
          onSend={props.onSend} onStop={() => props.onStop?.()} stopping={!!props.stopping} />
      </div>
      <ChatSettings open={settings} onClose={() => setSettings(false)} model={model} onModel={props.onModel}
        tools={props.tools} tenant={tenant} onSwitch={props.onSwitch} onConfig={props.onConfig} transport={props.transport} />
    </section>
  );
}

const errorText = (e: unknown) => (e ? (e as Error).message : null);

function StartScreen() {
  const navigate = useNavigate();
  const qc = useQueryClient();
  const tenant = useEffectiveTenant();
  const status = useStatus().data;
  const models = useModels().data;
  const connectors = useConnectors().data;
  const [picked, setPicked] = useState<string | null>(null);
  const [switches, setSwitches] = useState<Record<string, boolean>>({});
  const [configs, setConfigs] = useState<Record<string, string>>({});
  const [draft, setDraft] = useState('');
  const tools = useDraftTools(switches, configs);
  const model = picked ?? models?.default ?? null;
  const ready = (tools ?? []).filter((t) => t.enabled);

  const start = useMutation({
    mutationFn: async ({ text, attachments }: { text: string; attachments: Attachment[] }) => {
      // Only picks that still exist for this tenant (the tenant may have changed since).
      const picks = Object.fromEntries((tools ?? []).filter((t) => t.config).map((t) => [t.id, t.config as string]));
      const connector_configs = tenant && Object.keys(picks).length ? { [tenant]: picks } : {};
      const chat = await post<Chat>('chats', { model, connector_switches: switches, connector_configs });
      qc.setQueryData(keys.chat(chat.id), chat);
      const ids = await post<{ message_id: string; user_message_id: string }>(`chats/${chat.id}/messages`, { text, attachments });
      qc.setQueryData<Chat>(keys.chat(chat.id), (prev) => withPendingTurn(prev ?? chat, ids,
        { text, tenant: tenant ?? '', attachments: attachments.map((a) => ({ name: a.name, size: a.size })) }));
      return chat.id;
    },
    onSuccess: (id) => {
      qc.invalidateQueries({ queryKey: keys.chats });
      setDraft('');
      navigate({ to: '/chat/$chatId', params: { chatId: id } });
    },
  });

  const examples = (connectors ?? []).filter((c) => c.status !== 'not_set_up').slice(0, 3)
    .map((c) => `What can you do with ${c.name}?`);

  return (
    <ChatFrame title="New chat" models={models} model={model} onModel={setPicked} tools={tools}
      onSwitch={(id, on) => setSwitches((s) => ({ ...s, [id]: on }))}
      onConfig={(id, config) => setConfigs((c) => { const next = { ...c }; if (config) next[id] = config; else delete next[id]; return next; })}
      transport={status?.mcp_transport}
      working={false} sending={start.isPending} error={errorText(start.error)} draft={draft} setDraft={setDraft}
      onSend={async (text, attachments) => { try { await start.mutateAsync({ text, attachments }); return true; } catch { return false; } }}>
      <div className={css.start}>
        <Text role="h2">What should the agent do?</Text>
        <span className={css.startText}>
          <Text role="body" tone="fg2">
            {ready.length === 0
              ? <>No connectors are set up for <Text role="code" as="span" tone="default">{tenant}</Text> yet. Set one up and the agent can use its actions.</>
              : <>It can use the {connectorsOnLabel(ready.length).replace(' on', '')} switched on for <Text role="code" as="span" tone="default">{tenant}</Text>. Every tool call shows up here with its input and output.{examples.length > 0 && ' Try one of these:'}</>}
          </Text>
        </span>
        {ready.length === 0 ? (
          <LinkButton to="/connectors" size="sm">Set up a connector</LinkButton>
        ) : examples.length > 0 && (
          <div className={css.suggestions} role="group" aria-label="Suggestions">
            {examples.map((e) => <Chip key={e} size="md" onClick={() => setDraft(e)}>{e}</Chip>)}
          </div>
        )}
      </div>
    </ChatFrame>
  );
}

function ChatThread({ chatId }: { chatId: string }) {
  const qc = useQueryClient();
  const tenant = useEffectiveTenant();
  const models = useModels().data;
  const q = useChat(chatId);
  const toolsQ = useChatTools(chatId);
  const [draft, setDraft] = useState('');
  const chat = q.data;

  const update = useMutation({
    mutationFn: (body: Partial<Pick<Chat, 'model' | 'connector_switches' | 'connector_configs'>>) => patch<Chat>(`chats/${chatId}`, body),
    onSuccess: (view) => {
      qc.setQueryData<Chat>(keys.chat(chatId), (prev) => (prev
        ? { ...prev, model: view.model, connector_switches: view.connector_switches, connector_configs: view.connector_configs }
        : view));
      qc.invalidateQueries({ queryKey: chatToolsKey(chatId, tenant) });
      qc.invalidateQueries({ queryKey: keys.chats });
    },
  });
  const send = useMutation({
    mutationFn: ({ text, attachments }: { text: string; attachments: Attachment[] }) =>
      post<{ message_id: string; user_message_id: string }>(`chats/${chatId}/messages`, { text, attachments }),
    onSuccess: (ids, { text, attachments }) => {
      qc.setQueryData<Chat>(keys.chat(chatId), (prev) => prev && withPendingTurn(prev, ids,
        { text, tenant: tenant ?? '', attachments: attachments.map((a) => ({ name: a.name, size: a.size })) }));
      qc.invalidateQueries({ queryKey: keys.chats });
      setDraft('');
    },
  });
  const stop = useMutation({
    mutationFn: () => post(`chats/${chatId}/stop`),
    onSettled: () => qc.invalidateQueries({ queryKey: keys.chat(chatId) }),
  });
  const retry = useMutation({
    mutationFn: (call: ToolCall) => post<{ message_id: string }>(`chats/${chatId}/tool-calls/${call.id}/retry`),
    onSuccess: (ids) => qc.setQueryData<Chat>(keys.chat(chatId), (prev) => prev && withPendingTurn(prev, ids)),
  });

  if (q.isError) {
    return (
      <section className={css.main}>
        <div className={css.column}>
          <EmptyState icon="message-square" title="Chat not found" body="It may have been deleted."
            action={<LinkButton to="/chat" size="sm" icon="plus">New chat</LinkButton>} />
        </div>
      </section>
    );
  }

  const switches = chat?.connector_switches ?? {};
  return (
    <ChatFrame title={chat?.title ?? 'Loading…'} models={models} model={chat?.model ?? null}
      onModel={(model) => update.mutate({ model })} tools={toolsQ.data?.items}
      onSwitch={(id, on) => update.mutate({ connector_switches: { ...switches, [id]: on } })}
      onConfig={(id, config) => tenant && update.mutate({ connector_configs: withConfig(chat?.connector_configs, tenant, id, config) })}
      transport={chat?.transport ?? toolsQ.data?.transport} working={!!chat?.working} sending={send.isPending}
      error={errorText(send.error ?? update.error ?? stop.error ?? retry.error)} draft={draft} setDraft={setDraft}
      onSend={async (text, attachments) => { try { await send.mutateAsync({ text, attachments }); return true; } catch { return false; } }}
      onStop={() => stop.mutate()} stopping={stop.isPending}>
      {chat && chat.messages.length === 0 ? (
        <div className={css.start}><Text role="body" tone="fg2">Send a message to start.</Text></div>
      ) : (
        <div className={css.column}>
          <Thread messages={chat?.messages ?? []} onRetry={chat?.working ? undefined : (call) => retry.mutate(call)} />
        </div>
      )}
    </ChatFrame>
  );
}
