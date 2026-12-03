// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
// The AI models dialog, loaded the first time it opens (it isn't part of the first page's code).
// Once loaded it stays mounted, exactly as when it was imported up front.
import { Suspense, lazy, useEffect, useState } from 'react';
import { useAiModelsDialog } from '../../lib/aiModels';

const load = () => import('./AiModelsDialog');
const AiModelsDialog = lazy(() => load().then((m) => ({ default: m.AiModelsDialog })));

/** Start loading the dialog's code early (pointer or focus on something that opens it). */
export const preloadAiModelsDialog = () => { void load(); };

export function AiModelsDialogMount() {
  const open = useAiModelsDialog((s) => s.open);
  const [mounted, setMounted] = useState(open);
  useEffect(() => { if (open) setMounted(true); }, [open]);
  if (!mounted && !open) return null;
  return <Suspense fallback={null}><AiModelsDialog /></Suspense>;
}
