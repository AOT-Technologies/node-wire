# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
"""A tiny Ollama/OpenAI-compatible model server for chat e2e tests.

``/api/tags`` lists one model. ``/v1/chat/completions``: on the first turn of a conversation it
asks for the first tool whose name contains "validate_address" (or the first tool), then answers
with text once a tool result is in the history.
"""

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):  # quiet
        pass

    def _json(self, obj):
        body = json.dumps(obj).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path.startswith("/api/tags"):
            self._json({"models": [{"name": "stub-model:latest"}]})
        elif self.path.startswith("/v1/models"):
            self._json({"data": [{"id": "stub-model:latest"}]})
        else:
            self.send_response(404)
            self.end_headers()

    def do_POST(self):
        req = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
        msgs = req.get("messages", [])
        tools = req.get("tools") or []
        if any("please wait" in (m.get("content") or "") for m in msgs if m.get("role") == "user"):
            time.sleep(8)
        has_result = any(m.get("role") == "tool" for m in msgs)
        last_user = (
            next((m.get("content") for m in reversed(msgs) if m.get("role") == "user"), "") or ""
        )
        if tools and not has_result and "no tools" not in last_user:
            names = [t["function"]["name"] for t in tools]
            name = next((n for n in names if "validate_address" in n), names[0])
            msg = {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": "call_1",
                        "type": "function",
                        "function": {
                            "name": name,
                            "arguments": json.dumps({"addresses": ["user@example.org"]}),
                        },
                    }
                ],
            }
            finish = "tool_calls"
        else:
            msg = {"role": "assistant", "content": f"Done: {len(tools)} tools offered."}
            finish = "stop"
        self._json(
            {
                "id": "x",
                "object": "chat.completion",
                "model": req.get("model"),
                "choices": [{"index": 0, "message": msg, "finish_reason": finish}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
            }
        )


def start() -> tuple[ThreadingHTTPServer, str]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_address[1]}"
