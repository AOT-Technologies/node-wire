// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
// /kit foundations: colour tokens (live, both themes), type roles, radius/space/motion scales.
import { useLayoutEffect, useRef, useState, type CSSProperties } from 'react';
import { Text, ThemeScope, type TextRole } from '../ui';
import css from './kit.module.css';

const COLOURS: [token: string, use: string][] = [
  ['--nw-bg', 'page'],
  ['--nw-surface', 'panels'],
  ['--nw-raised', 'cards'],
  ['--nw-sunken', 'tiles'],
  ['--nw-fg', 'text'],
  ['--nw-fg-2', 'secondary'],
  ['--nw-muted', 'captions'],
  ['--nw-line', 'hairline'],
  ['--nw-line-2', 'card borders'],
  ['--nw-control', 'control borders'],
  ['--nw-inv-bg', 'primary'],
  ['--nw-inv-fg', 'on primary'],
  ['--nw-focus', 'focus ring'],
  ['--nw-hover', 'hover tint'],
  ['--nw-ok', 'status ok'],
  ['--nw-fail', 'status failed'],
  ['--nw-run', 'running, waiting'],
  ['--nw-skip', 'skipped'],
  ['--nw-shadow', 'raised shadow'],
];

/** Reads a custom property's computed value from an element (live, follows the theme). */
function useTokenValue(token: string) {
  const ref = useRef<HTMLSpanElement>(null);
  const [value, setValue] = useState('');
  useLayoutEffect(() => {
    if (ref.current) setValue(getComputedStyle(ref.current).getPropertyValue(token).trim());
  }, [token]);
  return [ref, value] as const;
}

function Swatch({ token, use }: { token: string; use: string }) {
  const [ref, value] = useTokenValue(token);
  const shadow = token === '--nw-shadow';
  return (
    <div className={css.swatch}>
      <span ref={ref} className={css.chipColour} data-kind={shadow ? 'shadow' : undefined} style={{ '--kit-swatch': `var(${token})` } as CSSProperties} aria-hidden="true" />
      <span className={css.swatchText}>
        <span className={css.swatchName}>{token}</span>
        <span className={css.swatchValue}>{value ? `${value.toUpperCase()} · ` : ''}{use}</span>
      </span>
    </div>
  );
}

export function ColourTokens() {
  return (
    <div className={css.pair}>
      {(['light', 'dark'] as const).map((t) => (
        <ThemeScope key={t} theme={t} variant="panel" label={`Colour tokens, ${t}`}>
          <div className={css.panelHead}>
            <span className={css.panelTitle}>{t === 'light' ? 'Light' : 'Dark'}</span>
            <code className={css.meta}>data-theme=&quot;{t}&quot;</code>
          </div>
          <div className={css.swatches}>
            {COLOURS.map(([token, use]) => <Swatch key={token} token={token} use={use} />)}
          </div>
        </ThemeScope>
      ))}
    </div>
  );
}

const ROLES: [TextRole, string, string][] = [
  ['display', 'display · 700 · 88', 'Wire it.'],
  ['h1', 'h1 · 700 · 44', 'Connectors'],
  ['h2', 'h2 · 600 · 30', 'Circuit steps'],
  ['h3', 'h3 · ui 600 · 18', 'Connection settings'],
  ['body', 'body · ui 400 · 15', 'Every connector in one gallery. Set credentials, pick an action, run it and inspect the response.'],
  ['small', 'small · ui 400 · 13', 'Saved automatically · 2 configs'],
  ['caption', 'caption · ui 400 · 12', 'Stored as a secret, never shown again.'],
  ['label', 'label · mono 600 · 12', 'TRANSPORT · STDIO'],
  ['code', 'code · mono 400 · 13', 'epic_fhir.read_patient(id="12724066")'],
];

export function TypeRoles() {
  return (
    <div>
      {ROLES.map(([role, meta, sample]) => (
        <div key={role} className={css.typeRow}>
          <span className={css.meta}>{meta.toUpperCase()}</span>
          {/* Samples render as <p>/<code> so the page keeps one heading outline. */}
          <Text role={role} as={role === 'code' ? 'code' : 'p'}>{sample}</Text>
        </div>
      ))}
    </div>
  );
}

const RADII: [string, string][] = [
  ['control', '10'], ['card', '16'], ['hero', '24'], ['pill', '999'], ['round', '50%'],
];
const SPACES = [1, 2, 3, 4, 5, 6, 8, 10, 12, 16, 24];
const MOTION: [token: string, use: string][] = [
  ['--nw-dur-fast', 'hover, press'],
  ['--nw-dur-base', 'overlays open, fades'],
];

function MotionRow({ token, use }: { token: string; use: string }) {
  const [ref, value] = useTokenValue(token);
  return (
    <div className={css.row}>
      <span className={css.rowLabel}>{token} · {value || '…'} · {use}</span>
      <div className={css.motionRow}>
        <span ref={ref} className={css.motionTrack} style={{ '--kit-dur': `var(${token})` } as CSSProperties} aria-hidden="true">
          <span className={css.motionDot} />
        </span>
      </div>
    </div>
  );
}

export function Scales() {
  return (
    <div className={css.scaleGrid}>
      <div className={css.row}>
        <Text role="h3">Radius</Text>
        <div className={css.radiusRow}>
          {RADII.map(([name, px]) => (
            <div key={name} className={css.radiusItem}>
              <span className={css.radiusBox} data-shape={name} style={{ '--kit-radius': `var(--nw-radius-${name})` } as CSSProperties} aria-hidden="true" />
              <span className={css.meta}>{name} · {px}</span>
            </div>
          ))}
        </div>
      </div>
      <div className={css.row}>
        <Text role="h3">Space</Text>
        {SPACES.map((n) => (
          <div key={n} className={css.spaceRow}>
            <span className={css.meta}>space-{n} · {n * 4}</span>
            <span className={css.spaceBar} style={{ '--kit-space': `var(--nw-space-${n})` } as CSSProperties} aria-hidden="true" />
          </div>
        ))}
      </div>
      <div className={css.row}>
        <Text role="h3">Motion</Text>
        <Text role="small" tone="fg2">Opacity and transform only. Hover a track to play it; durations are 0 under prefers-reduced-motion.</Text>
        {MOTION.map(([t, use]) => <MotionRow key={t} token={t} use={use} />)}
        <span className={css.meta}>--nw-ease · cubic-bezier(0.16, 1, 0.3, 1)</span>
      </div>
    </div>
  );
}
