// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
// JSONata syntax check for transform expressions, in the browser. Only parses: expressions are
// evaluated on the server (in a worker process). The library loads on first use.

/** Why `expr` isn't valid JSONata, or null when it parses. */
export async function jsonataError(expr: string): Promise<string | null> {
  if (!expr.trim()) return 'Write an expression.';
  const { default: jsonata } = await import('jsonata');
  try {
    jsonata(expr);
    return null;
  } catch (e) {
    const err = e as { message?: string; position?: number };
    return `${err.message ?? String(e)}${typeof err.position === 'number' ? ` (at character ${err.position})` : ''}`;
  }
}
