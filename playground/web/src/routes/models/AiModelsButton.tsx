// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
// The header's "AI models" button (board 01): opens the shared AI models dialog from every page. A
// dot flags a provider whose last test failed or that has no models turned on.
import { Button } from '../../ui';
import { needsAttention, openAiModels, useAiModels } from '../../lib/aiModels';
import { preloadAiModelsDialog } from './AiModelsDialogMount';
import css from './AiModels.module.css';

export function AiModelsButton() {
  const attention = needsAttention(useAiModels().data);
  return (
    <span className={css.headerButton} onPointerEnter={preloadAiModelsDialog} onFocus={preloadAiModelsDialog}>
      <Button variant="quiet" icon="sparkles" onClick={() => openAiModels()} aria-label={attention ? 'AI models, needs attention' : 'AI models'}>
        AI models
      </Button>
      {attention && <span className={css.attention} aria-hidden="true" />}
    </span>
  );
}
