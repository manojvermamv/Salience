"""A provider on this computer that answers as Anthropic does, or as all those with chat completions do."""

from __future__ import annotations

import http.server
import json
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

Answers = Callable[[dict[str, Any]], tuple[int, Any]]


class StandInProvider:
    def __init__(self) -> None:
        self.asked: list[tuple[str, dict[str, str], dict[str, Any]]] = []  # path, headers and body
        self.says: Answers = lambda body: (200, {"says": "hello"})
        self.stop_reason = "end_turn"
        self.url = ""

    def answer(self, path: str, headers: dict[str, str], body: dict[str, Any]) -> tuple[int, Any]:
        self.asked.append((path, headers, body))
        status, made = self.says(body)
        if status != 200:
            return status, {"type": "error", "error": {"type": "some_error", "message": "no"}}
        text = made if isinstance(made, str) else json.dumps(made)
        if path.endswith("/chat/completions"):
            usage = {"prompt_tokens": 1000, "completion_tokens": 200}
            return 200, {"choices": [{"message": {"role": "assistant", "content": text}}], "usage": usage}
        return 200, {
            "id": "msg_1", "type": "message", "role": "assistant", "model": body["model"], "stop_reason": self.stop_reason,
            "stop_sequence": None, "usage": {"input_tokens": 1000, "output_tokens": 200},
            "content": [{"type": "thinking", "thinking": "", "signature": "s"}, {"type": "text", "text": text}],
        }  # fmt: skip


@contextmanager
def stand_in_provider() -> Iterator[StandInProvider]:
    provider = StandInProvider()

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            headers = {name.lower(): value for name, value in self.headers.items()}
            status, answer = provider.answer(self.path.split("?")[0], headers, body)
            data = json.dumps(answer).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *_: Any) -> None:
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    provider.url = f"http://127.0.0.1:{server.server_port}"
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield provider
    finally:
        server.shutdown()
        server.server_close()
