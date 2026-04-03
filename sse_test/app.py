#!/usr/bin/env python3
"""Simple SSE push service for local testing.

Endpoints:
- GET  /              usage
- GET  /health        service status
- GET  /events        SSE stream
- GET  /messages      current message backlog as JSON
- POST /push          push a custom event as JSON
- POST /reset         clear backlog

The service also emits a heartbeat event every few seconds so clients can
verify the SSE connection stays alive.
"""

from __future__ import annotations

import json
import os
import queue
import threading
import time
from dataclasses import asdict, dataclass
from datetime import datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlparse
from zoneinfo import ZoneInfo


BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
DATA_FILE = DATA_DIR / "messages.json"
AUTO_EVENT_TEMPLATES = [
    {
        "event": "alert",
        "data": {
            "title": "港口作业状态更新",
            "message": "模拟一条自动推送的实时告警消息。",
            "source": "mock-sse-auto",
        },
    },
    {
        "event": "notice",
        "data": {
            "title": "仓储监控数据刷新",
            "message": "模拟一条自动推送的状态变更通知。",
            "source": "mock-sse-auto",
        },
    },
    {
        "event": "status",
        "data": {
            "title": "运输链路状态变化",
            "message": "模拟一条自动推送的链路状态消息。",
            "source": "mock-sse-auto",
        },
    },
]


@dataclass(frozen=True)
class Config:
    host: str
    port: int
    timezone_name: str
    heartbeat_seconds: int
    max_messages: int
    auto_push_seconds: int
    local_tz: ZoneInfo

    @classmethod
    def from_env(cls) -> Config:
        timezone_name = os.getenv("MOCK_SSE_TIMEZONE", "Asia/Shanghai")
        return cls(
            host=os.getenv("MOCK_SSE_HOST", "127.0.0.1"),
            port=int(os.getenv("MOCK_SSE_PORT", "8790")),
            timezone_name=timezone_name,
            heartbeat_seconds=int(os.getenv("MOCK_SSE_HEARTBEAT_SECONDS", "5")),
            max_messages=int(os.getenv("MOCK_SSE_MAX_MESSAGES", "200")),
            auto_push_seconds=int(os.getenv("MOCK_SSE_AUTO_PUSH_SECONDS", "120")),
            local_tz=ZoneInfo(timezone_name),
        )


CONFIG = Config.from_env()


def local_now() -> datetime:
    return datetime.now(CONFIG.local_tz)


def iso_now() -> str:
    return local_now().isoformat()


@dataclass(frozen=True)
class SseMessage:
    id: str
    event: str
    data: dict[str, Any]
    timestamp: str

    @classmethod
    def from_payload(cls, payload: dict[str, Any]) -> SseMessage:
        raw_data = payload.get("data")
        data = (
            dict(raw_data)
            if isinstance(raw_data, dict)
            else {
                "title": str(payload.get("title") or "Untitled event"),
                "message": str(payload.get("message") or ""),
            }
        )
        return cls(
            id=str(payload.get("id") or f"msg-{int(time.time() * 1000)}"),
            event=str(payload.get("event") or "message"),
            data=data,
            timestamp=str(payload.get("timestamp") or iso_now()),
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class MessageStore:
    def __init__(self, path: Path, config: Config) -> None:
        self.path = path
        self.config = config
        self.lock = threading.Lock()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.messages = self._load()

    def _load(self) -> list[SseMessage]:
        if not self.path.exists():
            seed = self._seed_messages()
            self._save(seed)
            return seed
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
            return [SseMessage.from_payload(message) for message in payload]
        except (AttributeError, OSError, TypeError, json.JSONDecodeError):
            seed = self._seed_messages()
            self._save(seed)
            return seed

    def _save(self, messages: list[SseMessage]) -> None:
        self.path.write_text(
            json.dumps(
                [message.to_dict() for message in messages[: self.config.max_messages]],
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )

    def _seed_messages(self) -> list[SseMessage]:
        return [
            SseMessage(
                id="seed-1",
                event="system",
                data={
                    "title": "SSE service online",
                    "message": "The mock SSE datasource started successfully.",
                },
                timestamp=iso_now(),
            )
        ]

    def list_messages(self) -> list[SseMessage]:
        with self.lock:
            return list(self.messages[: self.config.max_messages])

    def add_message(self, payload: SseMessage | dict[str, Any]) -> SseMessage:
        message = payload if isinstance(payload, SseMessage) else SseMessage.from_payload(payload)
        with self.lock:
            self.messages.insert(0, message)
            self.messages = self.messages[: self.config.max_messages]
            self._save(self.messages)
        return message

    def reset(self) -> None:
        with self.lock:
            self.messages = self._seed_messages()
            self._save(self.messages)


class SubscriberHub:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.subscribers: set[queue.Queue[SseMessage]] = set()

    def subscribe(self) -> queue.Queue[SseMessage]:
        q: queue.Queue[SseMessage] = queue.Queue()
        with self.lock:
            self.subscribers.add(q)
        return q

    def unsubscribe(self, q: queue.Queue[SseMessage]) -> None:
        with self.lock:
            self.subscribers.discard(q)

    def publish(self, message: SseMessage) -> None:
        with self.lock:
            subscribers = list(self.subscribers)
        for q in subscribers:
            q.put(message)

    def count(self) -> int:
        with self.lock:
            return len(self.subscribers)


store = MessageStore(DATA_FILE, CONFIG)
hub = SubscriberHub()


def sse_frame(message: SseMessage) -> str:
    payload = json.dumps(message.data, ensure_ascii=False)
    return "\n".join(
        [
            f"id: {message.id}",
            f"event: {message.event}",
            f"data: {payload}",
            f"data: {{\"timestamp\":\"{message.timestamp}\"}}",
            "",
        ]
    ) + "\n"


def heartbeat_message() -> SseMessage:
    return SseMessage(
        id=f"heartbeat-{int(time.time() * 1000)}",
        event="heartbeat",
        data={
            "status": "alive",
            "subscribers": hub.count(),
        },
        timestamp=iso_now(),
    )


class AutoEventPublisher(threading.Thread):
    def __init__(self, interval_seconds: int, stop_event: threading.Event) -> None:
        super().__init__(daemon=True)
        self.interval_seconds = interval_seconds
        self.stop_event = stop_event
        self.template_index = 0

    def _next_message(self) -> SseMessage:
        template = AUTO_EVENT_TEMPLATES[self.template_index % len(AUTO_EVENT_TEMPLATES)]
        self.template_index += 1
        return SseMessage(
            id=f"auto-{int(time.time() * 1000)}",
            event=template["event"],
            data=dict(template["data"]),
            timestamp=iso_now(),
        )

    def run(self) -> None:
        if self.interval_seconds <= 0:
            return

        while not self.stop_event.wait(self.interval_seconds):
            message = store.add_message(self._next_message())
            hub.publish(message)
            print(
                f"[{local_now().strftime('%Y-%m-%d %H:%M:%S')}] "
                f"auto-generated event: {message.id} {message.event}"
            )


class SseHandler(BaseHTTPRequestHandler):
    server_version = "MockSSE/1.0"

    def _read_json(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length) if length > 0 else b"{}"
        return json.loads(raw.decode("utf-8"))

    def _send_json(self, payload: dict[str, Any], status: HTTPStatus = HTTPStatus.OK) -> None:
        data = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store, no-cache, must-revalidate, max-age=0")
        self.send_header("Pragma", "no-cache")
        self.send_header("Expires", "0")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _send_text(self, text: str, content_type: str = "text/plain; charset=utf-8") -> None:
        data = text.encode("utf-8")
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", content_type)
        self.send_header("Cache-Control", "no-store, no-cache, must-revalidate, max-age=0")
        self.send_header("Pragma", "no-cache")
        self.send_header("Expires", "0")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)

        if parsed.path == "/":
            self._send_text(
                "\n".join(
                    [
                        "Mock SSE datasource is running.",
                        f"Events: http://{CONFIG.host}:{CONFIG.port}/events",
                        "POST /push with JSON to broadcast an event.",
                    ]
                )
            )
            return

        if parsed.path == "/health":
            self._send_json(
                {
                    "status": "ok",
                    "subscribers": hub.count(),
                    "messages": len(store.list_messages()),
                    "timezone": CONFIG.timezone_name,
                }
            )
            return

        if parsed.path == "/messages":
            self._send_json({"messages": [message.to_dict() for message in store.list_messages()]})
            return

        if parsed.path == "/events":
            self._handle_sse()
            return

        self.send_error(HTTPStatus.NOT_FOUND, "Not found")

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)

        if parsed.path == "/push":
            try:
                payload = self._read_json()
            except json.JSONDecodeError:
                self._send_json(
                    {"error": "invalid_json", "message": "Request body must be valid JSON."},
                    HTTPStatus.BAD_REQUEST,
                )
                return

            message = store.add_message(payload)
            hub.publish(message)
            self._send_json(
                {
                    "status": "accepted",
                    "message": message.to_dict(),
                    "subscribers": hub.count(),
                },
                HTTPStatus.CREATED,
            )
            return

        if parsed.path == "/reset":
            store.reset()
            self._send_json(
                {
                    "status": "reset",
                    "messages": [message.to_dict() for message in store.list_messages()],
                }
            )
            return

        self.send_error(HTTPStatus.NOT_FOUND, "Not found")

    def _handle_sse(self) -> None:
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-store, no-cache, must-revalidate, max-age=0")
        self.send_header("Connection", "keep-alive")
        self.end_headers()

        q = hub.subscribe()

        try:
            for message in reversed(store.list_messages()[:10]):
                self.wfile.write(sse_frame(message).encode("utf-8"))
                self.wfile.flush()

            while True:
                try:
                    message = q.get(timeout=CONFIG.heartbeat_seconds)
                except queue.Empty:
                    message = heartbeat_message()

                self.wfile.write(sse_frame(message).encode("utf-8"))
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            pass
        finally:
            hub.unsubscribe(q)

    def log_message(self, fmt: str, *args: Any) -> None:
        timestamp = local_now().strftime("%Y-%m-%d %H:%M:%S")
        print(f"[{timestamp}] {self.address_string()} {fmt % args}")


def main() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    stop_event = threading.Event()
    publisher = AutoEventPublisher(CONFIG.auto_push_seconds, stop_event)
    publisher.start()

    server = ThreadingHTTPServer((CONFIG.host, CONFIG.port), SseHandler)
    print(f"Mock SSE datasource listening on http://{CONFIG.host}:{CONFIG.port}")
    print(f"SSE stream available at http://{CONFIG.host}:{CONFIG.port}/events")
    if CONFIG.auto_push_seconds > 0:
        print(f"Auto SSE push enabled: every {CONFIG.auto_push_seconds} seconds")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop_event.set()
        publisher.join(timeout=1)
        server.server_close()


if __name__ == "__main__":
    main()
