// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
// Connector monogram tiles: HTTP and SMTP get a glyph (globe, mail) as on the boards; the rest use the manifest monogram.
import type { IconName } from '../ui';

const GLYPHS: Record<string, IconName> = { HTTP: 'globe', SMTP: 'mail' };

/** The glyph drawn instead of a monogram for this connector display name, if any. */
export const connectorGlyph = (name: string | undefined): IconName | undefined => (name ? GLYPHS[name] : undefined);

/** The LLM step isn't a connector but shows up in circuit connector lists. */
export const LLM_TILE = { name: 'LLM', monogram: 'AI' };
