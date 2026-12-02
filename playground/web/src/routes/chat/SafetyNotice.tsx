// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
// What a safety check found in content: from the server (prompt injection in a tool output or
// attached file) or from the render-side scan (active code in HTML/SVG).
import { Callout, Stack, Text } from '../../ui';
import type { SafetyFinding } from '../../lib/types';
import { hasHigh } from './safety';
import css from './RichBlock.module.css';

export function SafetyNotice({ findings, title, note }: { findings: SafetyFinding[]; title: string; note?: string }) {
  if (findings.length === 0) return null;
  return (
    <Callout kind={hasHigh(findings) ? 'error' : 'warning'} title={title}>
      <Stack gap={2}>
        <ul className={css.findings}>
          {findings.map((f) => (
            <li key={f.label}>
              <Text role="small" as="span" strong>{f.label}</Text>
              {f.excerpt && <Text role="code" as="span" tone="fg2">{` “${f.excerpt}”`}</Text>}
            </li>
          ))}
        </ul>
        {note && <Text role="small" tone="fg2">{note}</Text>}
      </Stack>
    </Callout>
  );
}
