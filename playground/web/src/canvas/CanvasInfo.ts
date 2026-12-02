// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
import { createContext, useContext } from 'react';
import type { Warning } from '../domain/circuit';
import type { StepRun } from '../lib/types';

export interface CanvasInfo {
  run: Record<string, StepRun> | null;
  warnings: Record<string, Warning[]>;
  connectors: Record<string, { name: string; monogram: string }>;
  numbers?: Record<string, number>;
  readOnly?: boolean;
}
export const CanvasInfoContext = createContext<CanvasInfo>({ run: null, warnings: {}, connectors: {} });
export const useCanvasInfo = () => useContext(CanvasInfoContext);
