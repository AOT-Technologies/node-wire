# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
"""Server-sent events: a ``snapshot`` first, then small events, a heartbeat, close when done.

A :class:`Hub` fans events out per topic (``run:<id>``, ``chat:<id>``, ``build:<id>``). A stream
subscribes *before* reading its snapshot so no event falls in between; reconnecting simply gets a
fresh snapshot (no event ids, no replay). SSE responses are never compressed.
"""

from __future__ import annotations

import asyncio
import json
import weakref
from collections import defaultdict
from typing import Any, AsyncIterator, Awaitable, Callable

from fastapi import Request
from fastapi.responses import StreamingResponse

HEARTBEAT_SECONDS = 15.0
_CLOSE = object()


_HUBS: "weakref.WeakSet[Hub]" = weakref.WeakSet()


class Hub:
    def __init__(self) -> None:
        self._subs: dict[str, set[asyncio.Queue[Any]]] = defaultdict(set)
        self._closing = False
        _HUBS.add(self)

    def subscribe(self, topic: str) -> asyncio.Queue[Any]:
        queue: asyncio.Queue[Any] = asyncio.Queue()
        if self._closing:  # the server is stopping: end the stream after its snapshot
            queue.put_nowait(_CLOSE)
        self._subs[topic].add(queue)
        return queue

    def close_everything(self) -> None:
        """End every open stream, and any opened from now on (the server is shutting down)."""
        self._closing = True
        for topic in list(self._subs):
            self.close(topic)

    def unsubscribe(self, topic: str, queue: asyncio.Queue[Any]) -> None:
        subs = self._subs.get(topic)
        if subs is not None:
            subs.discard(queue)
            if not subs:
                self._subs.pop(topic, None)

    def publish(self, topic: str, event: str, data: Any) -> None:
        for queue in list(self._subs.get(topic, ())):
            queue.put_nowait((event, data))

    def close(self, topic: str) -> None:
        """Tell every open stream on ``topic`` that it's finished."""
        for queue in list(self._subs.get(topic, ())):
            queue.put_nowait(_CLOSE)

    def subscribers(self, topic: str) -> int:
        return len(self._subs.get(topic, ()))


def close_all_streams() -> None:
    """End every open SSE stream at once. Called when shutdown starts: uvicorn waits for open
    responses before it runs the app's shutdown, and a stream only ends when its tab closes, so
    one open page would otherwise hold the server up indefinitely. Tabs reconnect on their own."""
    for hub in list(_HUBS):
        hub.close_everything()


def format_event(event: str, data: Any) -> str:
    payload = json.dumps(data, separators=(",", ":"), default=str)
    return f"event: {event}\ndata: {payload}\n\n"


def stream(
    request: Request,
    hub: Hub,
    topic: str,
    snapshot: Callable[[], Awaitable[dict[str, Any]]],
    *,
    finished: Callable[[dict[str, Any]], bool],
    final_events: frozenset[str] = frozenset(),
    heartbeat: float = HEARTBEAT_SECONDS,
) -> StreamingResponse:
    """An SSE response: snapshot, then events until ``finished`` or a final event."""

    async def gen() -> AsyncIterator[str]:
        queue = hub.subscribe(topic)
        try:
            snap = await snapshot()
            yield format_event("snapshot", snap)
            if finished(snap):
                return
            while True:
                if await request.is_disconnected():
                    return
                try:
                    item = await asyncio.wait_for(queue.get(), timeout=heartbeat)
                except asyncio.TimeoutError:
                    yield ": heartbeat\n\n"
                    continue
                if item is _CLOSE:
                    return
                event, data = item
                yield format_event(event, data)
                if event in final_events:
                    return
        finally:
            hub.unsubscribe(topic, queue)

    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "X-Accel-Buffering": "no",
            "Content-Encoding": "identity",
        },
    )
