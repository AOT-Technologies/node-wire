// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
import { IconButton } from './Button';
import css from './ZoomControls.module.css';

export interface ZoomControlsProps {
  /** 1 = 100%. */
  zoom: number;
  onZoomIn: () => void;
  onZoomOut: () => void;
  onFit: () => void;
  onTidy?: () => void;
}

/** Canvas "− 100% + Fit Tidy" group. */
export function ZoomControls({ zoom, onZoomIn, onZoomOut, onFit, onTidy }: ZoomControlsProps) {
  return (
    <div role="group" aria-label="Zoom" className={css.group}>
      <IconButton icon="minus" label="Zoom out" size="sm" onClick={onZoomOut} />
      <output className={css.level} aria-label="Zoom level">{Math.round(zoom * 100)}%</output>
      <IconButton icon="plus" label="Zoom in" size="sm" onClick={onZoomIn} />
      <button type="button" className={css.text} data-control="" onClick={onFit}>Fit</button>
      {onTidy && <button type="button" className={css.text} data-control="" onClick={onTidy}>Tidy</button>}
    </div>
  );
}
