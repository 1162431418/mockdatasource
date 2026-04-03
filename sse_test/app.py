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
from datetime import datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlparse
from zoneinfo import ZoneInfo


HOST = os.getenv("MOCK_SSE_HOST", "127.0.0.1")
PORT = int(os.getenv("MOCK_SSE_PORT", "8790"))
TIMEZONE_NAME = os.getenv("MOCK_SSE_TIMEZONE", "Asia/Shanghai")
HEARTBEAT_SECONDS = int(os.getenv("MOCK_SSE_HEARTBEAT_SECONDS", "5"))
MAX_MESSAGES = int(os.getenv("MOCK_SSE_MAX_MESSAGES", "200"))
AUTO_PUSH_SECONDS = int(os.getenv("MOCK_SSE_AUTO_PUSH_SECONDS", "120"))

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
DATA_FILE = DATA_DIR / "messages.json"
LOCAL_TZ = ZoneInfo(TIMEZONE_NAME)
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


def local_now() -> datetime:
    return datetime.now(LOCAL_TZ)


def iso_now() -> str:
    return local_now().isoformat()


class MessageStore:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.lock = threading.Lock()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.messages = self._load()

    def _load(self) -> list[dict[str, Any]]:
        if not self.path.exists():
            seed = self._seed_messages()
            self._save(seed)
            return seed
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            seed = self._seed_messages()
            self._save(seed)
            return seed

    def _save(self, messages: list[dict[str, Any]]) -> None:
        self.path.write_text(
            json.dumps(messages[:MAX_MESSAGES], ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def _seed_messages(self) -> list[dict[str, Any]]:
        return [
            {
                "id": "seed-1",
                "event": "system",
                "data": {
                    "title": "SSE service online",
                    "message": "The mock SSE datasource started successfully."
                },
                "timestamp": iso_now(),
            }
        ]

    def list_messages(self) -> list[dict[str, Any]]:
        with self.lock:
            return list(self.messages[:MAX_MESSAGES])

    def add_message(self, payload: dict[str, Any]) -> dict[str, Any]:
        message = {
            "id": str(payload.get("id") or f"msg-{int(time.time() * 1000)}"),
            "event": str(payload.get("event") or "message"),
            "data": payload.get("data")
            if isinstance(payload.get("data"), dict)
            else {
                "title": str(payload.get("title") or "Untitled event"),
                "message": str(payload.get("message") or ""),
            },
            "timestamp": str(payload.get("timestamp") or iso_now()),
        }
        with self.lock:
            self.messages.insert(0, message)
            self.messages = self.messages[:MAX_MESSAGES]
            self._save(self.messages)
        return message

    def reset(self) -> None:
        with self.lock:
            self.messages = self._seed_messages()
            self._save(self.messages)


class SubscriberHub:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.subscribers: set[queue.Queue[dict[str, Any]]] = set()

    def subscribe(self) -> queue.Queue[dict[str, Any]]:
        q: queue.Queue[dict[str, Any]] = queue.Queue()
        with self.lock:
            self.subscribers.add(q)
        return q

    def unsubscribe(self, q: queue.Queue[dict[str, Any]]) -> None:
        with self.lock:
            self.subscribers.discard(q)

    def publish(self, message: dict[str, Any]) -> None:
        with self.lock:
            subscribers = list(self.subscribers)
        for q in subscribers:
            q.put(message)

    def count(self) -> int:
        with self.lock:
            return len(self.subscribers)


store = MessageStore(DATA_FILE)
hub = SubscriberHub()


def sse_frame(message: dict[str, Any]) -> str:
    payload = json.dumps(message["data"], ensure_ascii=False)
    return "\n".join(
        [
            f"id: {message['id']}",
            f"event: {message['event']}",
            f"data: {payload}",
            f"data: {{\"timestamp\":\"{message['timestamp']}\"}}",
            "",
        ]
    ) + "\n"


def heartbeat_message() -> dict[str, Any]:
    return {
        "id": f"heartbeat-{int(time.time() * 1000)}",
        "event": "heartbeat",
        "data": {
            "status": "alive",
            "subscribers": hub.count(),
        },
        "timestamp": iso_now(),
    }


class AutoEventPublisher(threading.Thread):
    def __init__(self, interval_seconds: int, stop_event: threading.Event) -> None:
        super().__init__(daemon=True)
        self.interval_seconds = interval_seconds
        self.stop_event = stop_event
        self.template_index = 0

    def _next_payload(self) -> dict[str, Any]:
        template = AUTO_EVENT_TEMPLATES[self.template_index % len(AUTO_EVENT_TEMPLATES)]
        self.template_index += 1
        return {
            "id": f"auto-{int(time.time() * 1000)}",
            "event": template["event"],
            "data": dict(template["data"]),
            "timestamp": iso_now(),
        }

    def run(self) -> None:
        if self.interval_seconds <= 0:
            return

        while not self.stop_event.wait(self.interval_seconds):
            message = store.add_message(self._next_payload())
            hub.publish(message)
            print(
                f"[{local_now().strftime('%Y-%m-%d %H:%M:%S')}] "
                f"auto-generated event: {message['id']} {message['event']}"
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
                        f"Events: http://{HOST}:{PORT}/events",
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
                    "timezone": TIMEZONE_NAME,
                }
            )
            return

        if parsed.path == "/messages":
            self._send_json({"messages": store.list_messages()})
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
                    "message": message,
                    "subscribers": hub.count(),
                },
                HTTPStatus.CREATED,
            )
            return

        if parsed.path == "/reset":
            store.reset()
            self._send_json({"status": "reset", "messages": store.list_messages()})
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
                    message = q.get(timeout=HEARTBEAT_SECONDS)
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
    publisher = AutoEventPublisher(AUTO_PUSH_SECONDS, stop_event)
    publisher.start()

    server = ThreadingHTTPServer((HOST, PORT), SseHandler)
    print(f"Mock SSE datasource listening on http://{HOST}:{PORT}")
    print(f"SSE stream available at http://{HOST}:{PORT}/events")
    if AUTO_PUSH_SECONDS > 0:
        print(f"Auto SSE push enabled: every {AUTO_PUSH_SECONDS} seconds")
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
