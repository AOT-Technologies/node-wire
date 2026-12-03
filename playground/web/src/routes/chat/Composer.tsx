// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
// Message box: text, text-file attachments (read in the browser, sent inline), Send ↔ Stop.
import { useId, useRef, useState } from 'react';
import { Chip, IconButton, Inline, InlineStatus, Stack, Text, TextArea } from '../../ui';
import { ATTACHMENT_ACCEPT, attachmentProblem } from './chatState';
import css from './ChatPage.module.css';

export interface Attachment { name: string; size: number; content: string }

export interface ComposerProps {
  value: string;
  onChange: (v: string) => void;
  working: boolean;
  sending: boolean;
  settingsLabel: string;
  onOpenSettings: () => void;
  /** Resolves true when the message was accepted (the box is then cleared). */
  onSend: (text: string, attachments: Attachment[]) => Promise<boolean>;
  onStop: () => void;
  stopping: boolean;
  /** No model to send to yet: typing and chat settings still work, Send waits. */
  blocked?: boolean;
}

export function Composer({ value, onChange, working, sending, settingsLabel, onOpenSettings, onSend, onStop, stopping, blocked = false }: ComposerProps) {
  const id = useId();
  const file = useRef<HTMLInputElement>(null);
  const [files, setFiles] = useState<Attachment[]>([]);
  const [problem, setProblem] = useState<string | null>(null);
  const canSend = !blocked && !working && !sending && (value.trim() !== '' || files.length > 0);

  const pick = async (list: FileList | null) => {
    if (!list) return;
    const problems: string[] = [];
    const read: Attachment[] = [];
    for (const f of Array.from(list)) {
      const p = attachmentProblem(f);
      if (p) { problems.push(p); continue; }
      read.push({ name: f.name, size: f.size, content: await f.text() });
    }
    setFiles((prev) => [...prev.filter((x) => !read.some((r) => r.name === x.name)), ...read]);
    setProblem(problems.length ? problems.join(' · ') : null);
    if (file.current) file.current.value = '';
  };

  const send = async () => {
    if (!canSend) return;
    if (await onSend(value.trim(), files)) { setFiles([]); setProblem(null); }
  };

  return (
    <Stack gap={2}>
      <div className={css.composer}>
        <Stack gap={3}>
          <label htmlFor={`${id}-msg`} className="nw-visually-hidden">Message</label>
          <TextArea id={`${id}-msg`} bare autoGrow rows={2} value={value} placeholder="Ask the agent to read, look up or send something"
            onChange={(e) => onChange(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); void send(); }
            }} />
          {files.length > 0 && (
            <Inline gap={2} aria-label="Files to send">
              {files.map((f) => (
                <Chip key={f.name} icon="x" label={`Remove ${f.name}`} onClick={() => setFiles((p) => p.filter((x) => x.name !== f.name))}>{f.name}</Chip>
              ))}
            </Inline>
          )}
          {problem && <InlineStatus kind="error">{problem}</InlineStatus>}
          <Inline gap={2} justify="between" align="center" wrap={false}>
            <Inline gap={2} align="center">
              <IconButton icon="paperclip" label="Attach text files (Text files only for now: .txt .md .json .csv .yaml, up to 1 MB)" variant="outline"
                onClick={() => file.current?.click()} disabled={working} />
              <input ref={file} type="file" multiple accept={ATTACHMENT_ACCEPT} className="nw-visually-hidden" tabIndex={-1} aria-hidden="true"
                onChange={(e) => void pick(e.target.files)} />
              <Chip icon="sliders" size="md" label={`Chat settings: ${settingsLabel}`} onClick={onOpenSettings}>{settingsLabel}</Chip>
            </Inline>
            {working ? (
              <IconButton icon="square" label="Stop" variant="solid" onClick={onStop} disabled={stopping} />
            ) : (
              <IconButton icon="arrow-up" label="Send" variant="solid" onClick={() => void send()} disabled={!canSend} aria-busy={sending || undefined} />
            )}
          </Inline>
        </Stack>
      </div>
      <div className={css.composerFoot}>
        <Text role="caption" as="span">Text files only for now</Text>
      </div>
    </Stack>
  );
}
