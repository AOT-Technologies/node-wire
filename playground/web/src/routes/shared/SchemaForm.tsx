// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
// Our own JSON-schema-driven input component (no form library).
import { useId } from 'react';
import { Field, NativeSelect, Stack, Switch, TextArea, TextInput } from '../../ui';
import type { FormValues, SchemaField } from './schema';

export function SchemaForm({ fields, values, onChange, errors = {} }: {
  fields: SchemaField[]; values: FormValues; onChange: (v: FormValues) => void; errors?: Record<string, string>;
}) {
  const base = useId();
  if (!fields.length) return null;
  const set = (k: string, v: string | boolean) => onChange({ ...values, [k]: v });
  return (
    <Stack gap={4}>
      {fields.map((f) => {
        const id = `${base}-${f.key}`;
        const v = values[f.key];
        if (f.kind === 'boolean') {
          return <Switch key={f.key} label={f.label} checked={Boolean(v)} onChange={(c) => set(f.key, c)} />;
        }
        if (f.kind === 'enum') {
          return (
            <NativeSelect key={f.key} label={f.label} value={String(v ?? '')} onChange={(x) => set(f.key, x)}
              options={[{ value: '', label: f.required ? 'Choose…' : '(none)' }, ...(f.options ?? []).map((o) => ({ value: o, label: o }))]} />
          );
        }
        return (
          <Field key={f.key} label={f.label} htmlFor={id} required={f.required} optional={!f.required}
            hint={f.description} error={errors[f.key]} suffix={<code>{f.type}</code>}>
            {f.kind === 'json'
              ? <TextArea id={id} mono rows={3} autoGrow value={String(v ?? '')} placeholder={f.type.endsWith('[]') ? '[ ]' : '{ }'} onChange={(e) => set(f.key, e.target.value)} />
              : <TextInput id={id} mono={f.kind !== 'string'} inputMode={f.kind === 'string' ? undefined : 'decimal'} value={String(v ?? '')} onChange={(e) => set(f.key, e.target.value)} />}
          </Field>
        );
      })}
    </Stack>
  );
}
