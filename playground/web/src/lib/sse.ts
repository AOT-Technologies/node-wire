// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
// SSE: a `snapshot` first, then small events. Reconnects get a fresh snapshot. Streams are
// opened only for what's on screen and close when the server says the thing finished.
import { useEffect, useRef } from 'react';

export type SseHandler = (event: string, data: any) => void;

export function useEventStream(url: string | null, onEvent: SseHandler, finalEvents: string[] = []) {
  const handler = useRef(onEvent);
  handler.current = onEvent;
  const finals = finalEvents.join(',');
  useEffect(() => {
    if (!url) return;
    let es: EventSource | null = null;
    let closed = false;
    let retry: ReturnType<typeof setTimeout> | undefined;
    const done = new Set(finals ? finals.split(',') : []);
    const open = () => {
      es = new EventSource(url);
      const listen = (name: string) => es!.addEventListener(name, (e) => {
        const data = JSON.parse((e as MessageEvent).data);
        handler.current(name, data);
        if (done.has(name)) { closed = true; es?.close(); }
      });
      ['snapshot', 'step_started', 'step_finished', 'run_finished', 'tool_started', 'tool_finished', 'answer', 'turn_finished', 'notice',
        'log_line', 'log_cleared', 'stage_changed', 'check_result', 'build_finished', 'progress', 'review_ready'].forEach(listen);
      es.onerror = () => {
        es?.close();
        if (!closed) retry = setTimeout(open, 1500);
      };
    };
    open();
    return () => { closed = true; clearTimeout(retry); es?.close(); };
  }, [url, finals]);
}
