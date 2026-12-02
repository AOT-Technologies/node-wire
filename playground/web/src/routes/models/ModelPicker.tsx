// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
// The model picker (board "Component · Model picker"): one control for every agent. It lists the
// Claude Code models and the models turned on in AI models, grouped by provider, from the shared
// AI models state, and its last row opens the AI models dialog.
//   kinds="connections"  Chat (tool calling through a provider)
//   kinds="all"          circuit LLM steps
//   kinds="claude"       Build with AI (Claude Code, or an Anthropic provider's key)
import { useId, useRef, useState, type KeyboardEvent } from 'react';
import { Icon, Popover } from '../../ui';
import {
  describeModel, modelProblem, normalizeModelId, openAiModels, pickerGroups, useAiModels, type PickerKinds,
} from '../../lib/aiModels';
import css from './AiModels.module.css';

export interface ModelPickerProps {
  value: string | null | undefined;
  onChange: (id: string) => void;
  kinds?: PickerKinds;
  /** Accessible name ("Model for this chat"). */
  label?: string;
  /** Offers "Use default (<model>)" as the empty value. */
  defaultLabel?: string;
  /** Leave a provider out of the list. */
  hideProvider?: string;
  disabled?: boolean;
  /** Hide the "Add a model or provider…" row. */
  noAdd?: boolean;
}

export function ModelPicker({ value, onChange, kinds = 'all', label = 'Model', defaultLabel, hideProvider, disabled, noAdd }: ModelPickerProps) {
  const models = useAiModels().data;
  const [open, setOpen] = useState(false);
  const listRef = useRef<HTMLDivElement>(null);
  const id = useId();
  const current = normalizeModelId(value);
  const cur = describeModel(models, current, defaultLabel);
  const problem = modelProblem(models, current, kinds);
  const groups = pickerGroups(models, kinds, hideProvider);

  const pick = (v: string) => { setOpen(false); onChange(v); };
  const add = () => { setOpen(false); openAiModels(kinds === 'claude' ? 'claude-method' : ''); };

  // Up/Down/Home/End move between the options (and the Add row); Tab leaves as usual.
  const onKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    const items = Array.from(listRef.current?.querySelectorAll<HTMLButtonElement>('button:not(:disabled)') ?? []);
    const at = items.indexOf(document.activeElement as HTMLButtonElement);
    const go = (i: number) => { e.preventDefault(); items[(i + items.length) % items.length]?.focus(); };
    if (e.key === 'ArrowDown') go(at + 1);
    else if (e.key === 'ArrowUp') go(at < 0 ? items.length - 1 : at - 1);
    else if (e.key === 'Home') go(0);
    else if (e.key === 'End') go(items.length - 1);
  };
  const focusSelected = (o: boolean) => {
    setOpen(o);
    if (o) requestAnimationFrame(() => listRef.current?.querySelector<HTMLButtonElement>('[aria-selected="true"]')?.focus());
  };

  const option = (oid: string, name: string, sub: string) => {
    const on = oid === current;
    return (
      <button key={oid || '__default'} type="button" role="option" aria-selected={on} className={css.option} onClick={() => pick(oid)}>
        <span className={css.optionText}>
          <span className={css.optionName}>{name}</span>
          <span className={css.optionSub}>{sub}</span>
        </span>
        {on && <span className={css.tick}><Icon name="check" size={16} /></span>}
      </button>
    );
  };

  return (
    <div className={css.picker}>
      <Popover
        open={open}
        onOpenChange={focusSelected}
        label={label}
        width="lg"
        trigger={
          <button type="button" className={css.pickerTrigger} data-control="" data-warn={problem ? 'true' : undefined} disabled={disabled}
            aria-haspopup="listbox" aria-expanded={open} aria-label={`${label}: ${cur.name}`} aria-describedby={problem ? `${id}-problem` : undefined}>
            <span className={css.optionText}>
              <span className={css.triggerName}>{cur.name}</span>
              <span className={css.optionSub}>{cur.sub}</span>
            </span>
            <span className={css.kindBadge}>{cur.kind}</span>
            <Icon name="chevron-down" size={16} />
          </button>
        }
      >
        <div ref={listRef} className={css.list} role="listbox" aria-label={label} onKeyDown={onKeyDown}>
          {defaultLabel && (
            <>
              {option('', describeModel(models, '', defaultLabel).name, defaultLabel)}
              <span className={css.sep} aria-hidden="true" />
            </>
          )}
          {!models && <span className={css.empty}>Loading models…</span>}
          {models && groups.map((g) => (
            <div key={g.title} role="group" aria-label={g.title} className={css.group}>
              <span className={css.groupTitle}>{g.title}{g.note && <span className={css.groupNote}> · {g.note}</span>}</span>
              {g.items.map((o) => option(o.id, o.name, o.id))}
              {g.items.length === 0 && <span className={css.empty}>{g.emptyText}</span>}
            </div>
          ))}
          {!noAdd && (
            <>
              <span className={css.sep} aria-hidden="true" />
              <button type="button" className={css.option} onClick={add}>
                <span className={css.addIcon} aria-hidden="true"><Icon name="plus" size={16} /></span>
                <span className={css.optionText}>
                  <span className={css.optionName}>{kinds === 'claude' ? 'Connect Claude…' : 'Add a model or provider…'}</span>
                  <span className={css.optionHint}>Opens AI models</span>
                </span>
              </button>
            </>
          )}
        </div>
      </Popover>
      {problem && (
        <span id={`${id}-problem`} role="alert" className={css.problem}>
          <span className={css.problemIcon}><Icon name="alert-triangle" size={16} /></span>
          <span>{problem}</span>
        </span>
      )}
    </div>
  );
}
