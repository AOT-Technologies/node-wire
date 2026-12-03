// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
// Helpers shared by Select (Select.tsx) and the other overlays (overlays.tsx).

export const noop = () => {};

/** Consecutive items with the same `group`, in order. */
export function groupBy<T extends { group?: string }>(items: T[]): [string | undefined, T[]][] {
  const out: [string | undefined, T[]][] = [];
  for (const it of items) {
    const last = out[out.length - 1];
    if (last && last[0] === it.group) last[1].push(it);
    else out.push([it.group, [it]]);
  }
  return out;
}
