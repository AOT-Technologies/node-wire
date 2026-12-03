// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
// Chat settings: the chat's model (from the shared AI models providers; the picker's last row opens
// the AI models dialog), the connectors this chat may use and which config each one runs with.
import { Button, Dialog, Inline, LinkButton, Select, Stack, Switch, Text, TextLink, Tile } from '../../ui';
import type { ChatTool } from './chatQueries';
import { configItems, configPick, configValue, connectorCaption, connectorsOnLabel, transportLine } from './chatState';
import { ModelPicker } from '../models/ModelPicker';
import css from './ChatPage.module.css';

export interface ChatSettingsProps {
  open: boolean;
  onClose: () => void;
  model: string | null;
  onModel: (id: string) => void;
  tools: ChatTool[] | undefined;
  tenant: string | null;
  onSwitch: (connectorId: string, on: boolean) => void;
  /** Pick the config a connector uses in this chat; null = the tenant's default. */
  onConfig: (connectorId: string, config: string | null) => void;
  transport: string | null | undefined;
}

export function ChatSettings({ open, onClose, model, onModel, tools, tenant, onSwitch, onConfig, transport }: ChatSettingsProps) {
  const on = (tools ?? []).filter((t) => t.enabled).length;
  return (
    <Dialog open={open} onClose={onClose} size="lg" title="Chat settings" description="Applies to this chat only."
      footer={
        <Inline gap={4} justify="between">
          <Text role="code" tone="muted" as="span">{`Transport: ${transportLine(transport).replace(/^MCP (via )?/, '')}`}</Text>
          <Button variant="primary" onClick={onClose}>Done</Button>
        </Inline>
      }>
      <Stack gap={8}>
        <Stack gap={4} as="section" aria-label="Model">
          <Text role="h3">Model</Text>
          <ModelPicker kinds="all" label="Model for this chat" value={model} onChange={onModel} />
          <Text role="caption">Lists the models turned on in AI models: Claude Code and your providers.</Text>
        </Stack>
        <Stack gap={4} as="section" aria-label="Connectors the agent can use">
          <Inline gap={3} justify="between">
            <Text role="h3">Connectors the agent can use</Text>
            <Text role="caption" as="span">{connectorsOnLabel(on)}</Text>
          </Inline>
          {!tools ? <Text role="small" tone="muted">Loading connectors…</Text> : tools.length === 0 ? (
            <Text role="small" tone="fg2">No connectors installed.</Text>
          ) : (
            <ul className={css.settingsList}>
              {tools.map((t) => {
                const many = t.set_up && (t.configs?.length ?? 0) > 1;
                return (
                  <li key={t.id} className={css.settingsRow}>
                    <Tile text={t.monogram} size="sm" />
                    <Stack gap={0}>
                      <Text role="small" strong tone={t.set_up ? undefined : 'muted'}>{t.name}</Text>
                      <Text role="caption">{t.set_up ? connectorCaption(t, tenant ?? 'this tenant') : `Not set up for ${tenant ?? 'this tenant'}`}</Text>
                    </Stack>
                    {t.set_up ? (
                      <span className={css.rowActions}>
                        {/* A config exists but none passed its connection test (a placeholder, or wrong credentials). */}
                        {t.health && t.health !== 'ready' && (
                          <Text role="small" as="span"><TextLink to="/connectors/$id" params={{ id: t.id }}>Configure</TextLink></Text>
                        )}
                        {/* Several configs: pick one for this chat, next to the switch it belongs with (off = disabled). */}
                        {many && (
                          <Select label={`Config for ${t.name}`} hideLabel variant="pill" size="sm" mono icon="settings"
                            disabled={!t.enabled} value={configValue(t)} items={configItems(t)}
                            onValueChange={(v) => onConfig(t.id, configPick(t, v))} />
                        )}
                        <Switch label={t.name} hideLabel checked={t.enabled} onChange={(v) => onSwitch(t.id, v)} />
                      </span>
                    ) : (
                      <LinkButton to="/connectors/$id" params={{ id: t.id }} variant="outline" size="sm">Set up</LinkButton>
                    )}
                  </li>
                );
              })}
            </ul>
          )}
        </Stack>
      </Stack>
    </Dialog>
  );
}
