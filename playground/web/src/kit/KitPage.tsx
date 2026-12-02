// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
// /playground/kit: the component catalogue. Tokens, type, scales, then every component in light
// and dark side by side, overlays pinned open, step cards in every status, an ErrorView.
import type { ComponentType, ReactNode } from 'react';
import { Text, ThemeScope } from '../ui';
import { ColourTokens, Scales, TypeRoles } from './foundations';
import * as D from './demos';
import css from './kit.module.css';

interface Entry { id: string; title: string; meta?: string; demo: ComponentType<D.DemoProps> }

const COMPONENTS: Entry[] = [
  { id: 'button', title: 'Button', meta: 'variant=primary|outline|text|danger · size=md|sm', demo: D.ButtonDemo },
  { id: 'links', title: 'LinkButton, TextLink', demo: D.LinkDemo },
  { id: 'icon-button', title: 'IconButton', meta: 'variant=ghost|outline|solid', demo: D.IconButtonDemo },
  { id: 'inputs', title: 'Field, TextInput, SecretInput, SearchInput, TextArea', demo: D.InputDemo },
  { id: 'native-select', title: 'NativeSelect', demo: D.NativeSelectDemo },
  { id: 'toggles', title: 'Switch, SwitchChip, CheckboxRow', demo: D.ToggleDemo },
  { id: 'choices', title: 'RadioGroup, Segmented', demo: D.ChoiceDemo },
  { id: 'tabs', title: 'Tabs', demo: D.TabsDemo },
  { id: 'status', title: 'StatusDot, StatusIcon, StatusLine, Spinner', demo: D.StatusDemo },
  { id: 'chip', title: 'Chip', meta: 'tone=status|inverse|code|type|dashed|neutral', demo: D.ChipDemo },
  { id: 'card', title: 'Card, Tile', meta: 'variant=default|interactive|feature|sunken', demo: D.CardDemo },
  { id: 'callout', title: 'Callout, InlineStatus', meta: 'kind=ready|error|warning|info', demo: D.CalloutDemo },
  { id: 'empty', title: 'EmptyState, Disclosure, KeyValue', demo: D.EmptyDemo },
  { id: 'code', title: 'CodeBlock, CopyButton', demo: D.CodeDemo },
  { id: 'feeds', title: 'LiveLog, DropZone', demo: D.FeedDemo },
  { id: 'nav', title: 'Breadcrumb, Stepper, ListRow', demo: D.NavDemo },
  { id: 'table', title: 'DataTable', demo: D.TableDemo },
  { id: 'select', title: 'Select', meta: 'variant=field|pill', demo: D.SelectDemo },
  { id: 'menu', title: 'Menu', demo: D.MenuDemo },
  { id: 'popover', title: 'Popover', demo: D.PopoverDemo },
  { id: 'combobox', title: 'Combobox', demo: D.ComboboxDemo },
  { id: 'dialog', title: 'Dialog, AlertDialog', demo: D.DialogDemo },
  { id: 'zoom', title: 'ZoomControls', demo: D.ZoomDemo },
  { id: 'text', title: 'Text', demo: D.TextDemo },
  { id: 'layout', title: 'Stack, Inline, Grid', demo: D.LayoutDemo },
  { id: 'icons', title: 'Icon', meta: '16 · 20 · 24, currentColor', demo: D.IconDemo },
];

const SECTIONS = [
  { id: 'kit-colours', title: 'Colour tokens' },
  { id: 'kit-type', title: 'Type' },
  { id: 'kit-scales', title: 'Scales' },
  { id: 'kit-components', title: 'Components' },
  { id: 'kit-steps', title: 'Step cards' },
  { id: 'kit-errors', title: 'Error view' },
];

/** Renders a demo once per theme, side by side. */
function Both({ name, demo: Demo }: { name: string; demo: ComponentType<D.DemoProps> }) {
  return (
    <div className={css.pair}>
      {(['light', 'dark'] as const).map((t) => (
        <ThemeScope key={t} theme={t} variant="panel" label={`${name}, ${t}`}>
          <span className={css.rowLabel}>{t.toUpperCase()}</span>
          <Demo theme={t} />
        </ThemeScope>
      ))}
    </div>
  );
}

function Section({ id, title, meta, children }: { id: string; title: string; meta?: string; children: ReactNode }) {
  return (
    <section id={id} aria-labelledby={`${id}-h`} className={css.section}>
      <div className={css.sectionHead}>
        <Text role="h2" id={`${id}-h`}>{title}</Text>
        {meta && <span className={css.meta}>{meta}</span>}
      </div>
      {children}
    </section>
  );
}

export default function KitPage() {
  return (
    <div className={css.page}>
      <div className={css.intro}>
        <span className={css.eyebrow}>node-wire UI · catalogue</span>
        <Text role="body" tone="fg2">
          Black and white as the base, neutral greys for emphasis. Every colour is a token in theme/theme.css, so a
          subtree switches between light and dark by changing one attribute on its root.
        </Text>
      </div>

      <nav aria-label="Catalogue sections" className={css.toc}>
        <ul className={css.tocList}>
          {SECTIONS.map((s) => <li key={s.id}><a className={css.tocLink} href={`#${s.id}`}>{s.title}</a></li>)}
        </ul>
      </nav>

      <Section id="kit-colours" title="Colour tokens" meta="live values, read from each theme root">
        <ColourTokens />
      </Section>

      <Section id="kit-type" title="Type" meta="scale: 11 · 12 · 13 · 14 · 15 · 18 · 24 · 30 · 44 · 88. Nothing below 11.">
        <TypeRoles />
      </Section>

      <Section id="kit-scales" title="Scales">
        <Scales />
      </Section>

      <Section id="kit-components" title="Components" meta="every variant and state · light and dark · overlays pinned open">
        <nav aria-label="Components" className={css.toc}>
          <ul className={css.tocList}>
            {COMPONENTS.map((c) => <li key={c.id}><a className={css.tocLink} href={`#kit-c-${c.id}`}>{c.title}</a></li>)}
          </ul>
        </nav>
        {COMPONENTS.map((c) => (
          <div key={c.id} id={`kit-c-${c.id}`} className={css.group}>
            <div className={css.groupHead}>
              <Text role="h3">{c.title}</Text>
              {c.meta && <span className={css.meta}>{c.meta}</span>}
            </div>
            <Both name={c.title} demo={c.demo} />
          </div>
        ))}
      </Section>

      <Section id="kit-steps" title="Step cards" meta="ok · failed · skipped · running · not run · reused · config/inputs missing · type warning">
        <Both name="Step cards" demo={D.StepCardDemo} />
      </Section>

      <Section id="kit-errors" title="Error view" meta="code · category first, attempts, trace id; never a traceback">
        <Both name="Error view" demo={D.ErrorDemo} />
      </Section>
    </div>
  );
}
