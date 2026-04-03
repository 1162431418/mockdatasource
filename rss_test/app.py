#!/usr/bin/env python3
"""Mock RSS datasource service.

Endpoints:
- GET  /              basic usage
- GET  /health        service health
- GET  /rss.xml       RSS 2.0 feed
- GET  /items         current items as JSON
- POST /push          push a new item as JSON
- POST /reset         clear all items

The service persists items to mockdatasource/data/items.json so the feed
survives restarts.
"""

from __future__ import annotations

import json
import os
import threading
import time
from datetime import datetime, timezone
from email.utils import format_datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse
from xml.sax.saxutils import escape
from zoneinfo import ZoneInfo


HOST = os.getenv("MOCK_RSS_HOST", "127.0.0.1")
PORT = int(os.getenv("MOCK_RSS_PORT", "8787"))
TIMEZONE_NAME = os.getenv("MOCK_RSS_TIMEZONE", "Asia/Shanghai")
FEED_TITLE = os.getenv("MOCK_RSS_TITLE", "Crucix Mock RSS Feed")
FEED_DESCRIPTION = os.getenv(
    "MOCK_RSS_DESCRIPTION",
    "A local push-based RSS simulator for development and testing.",
)
FEED_PATH = os.getenv("MOCK_RSS_PATH", "/rss.xml")
MAX_ITEMS = int(os.getenv("MOCK_RSS_MAX_ITEMS", "100"))
AUTO_PUSH_SECONDS = int(os.getenv("MOCK_RSS_AUTO_PUSH_SECONDS", "120"))

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
DATA_FILE = DATA_DIR / "items.json"
LOCAL_TZ = ZoneInfo(TIMEZONE_NAME)
AUTO_NEWS_TEMPLATES = [
    {
        "title": "港口作业效率回升",
        "description": "模拟一条自动生成的航运动态，用于验证 RSS 更新。",
        "category": "shipping",
    },
    {
        "title": "仓储周转出现波动",
        "description": "模拟一条自动生成的仓储新闻，用于本地联调。",
        "category": "warehouse",
    },
    {
        "title": "跨境运输时效变化",
        "description": "模拟一条自动生成的物流资讯，用于测试订阅刷新。",
        "category": "logistics",
    },
    {
        "title": "供应链预警等级调整",
        "description": "模拟一条自动生成的风险提醒，用于观察 Feed 最新项变化。",
        "category": "alert",
    },
]


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def local_now() -> datetime:
    return datetime.now(LOCAL_TZ)


def normalize_timestamp(value: str | None) -> str:
    if not value:
        return local_now().isoformat()
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=LOCAL_TZ)
        return parsed.astimezone(LOCAL_TZ).isoformat()
    except ValueError:
        return local_now().isoformat()


class FeedStore:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.lock = threading.Lock()
        self.items: list[dict[str, Any]] = []
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._load()

    def _load(self) -> None:
        if not self.path.exists():
            self.items = self._seed_items()
            self._save()
            return
        try:
            self.items = json.loads(self.path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            self.items = self._seed_items()
            self._save()

    def _save(self) -> None:
        self.path.write_text(
            json.dumps(self.items[:MAX_ITEMS], ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def _seed_items(self) -> list[dict[str, Any]]:
        now = local_now().isoformat()
        return [
            {
                "id": "seed-1",
                "title": "Mock feed online",
                "description": "The mock RSS datasource started successfully.",
                "link": "http://localhost:8787/articles/seed-1",
                "category": "system",
                "pub_date": now,
                "author": "mockdatasource",
            },
            {
                "id": "seed-2",
                "title": "Push to /push to simulate a new article",
                "description": "POST JSON to /push and the item will appear in rss.xml.",
                "link": "http://localhost:8787/articles/seed-2",
                "category": "guide",
                "pub_date": now,
                "author": "mockdatasource",
            },
        ]

    def list_items(self) -> list[dict[str, Any]]:
        with self.lock:
            return list(self.items[:MAX_ITEMS])

    def add_item(self, payload: dict[str, Any]) -> dict[str, Any]:
        item_id = str(payload.get("id") or f"item-{int(utc_now().timestamp() * 1000)}")
        item = {
            "id": item_id,
            "title": str(payload.get("title") or "Untitled item"),
            "description": str(payload.get("description") or ""),
            "link": str(
                payload.get("link")
                or f"http://{HOST}:{PORT}/articles/{escape(item_id)}"
            ),
            "category": str(payload.get("category") or "general"),
            "pub_date": normalize_timestamp(payload.get("pub_date")),
            "author": str(payload.get("author") or "mockdatasource"),
        }
        with self.lock:
            self.items.insert(0, item)
            self.items = self.items[:MAX_ITEMS]
            self._save()
        return item

    def reset(self) -> None:
        with self.lock:
            self.items = self._seed_items()
            self._save()


store = FeedStore(DATA_FILE)


def rss_date(value: str) -> str:
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        dt = local_now()
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=LOCAL_TZ)
    return format_datetime(dt.astimezone(LOCAL_TZ))


def build_rss(items: list[dict[str, Any]], base_url: str) -> str:
    latest = rss_date(items[0]["pub_date"]) if items else rss_date(local_now().isoformat())
    parts = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<rss version="2.0">',
        "<channel>",
        f"<title>{escape(FEED_TITLE)}</title>",
        f"<link>{escape(base_url + FEED_PATH)}</link>",
        f"<description>{escape(FEED_DESCRIPTION)}</description>",
        "<language>zh-cn</language>",
        f"<lastBuildDate>{latest}</lastBuildDate>",
    ]
    for item in items:
        parts.extend(
            [
                "<item>",
                f"<guid>{escape(item['id'])}</guid>",
                f"<title>{escape(item['title'])}</title>",
                f"<description>{escape(item['description'])}</description>",
                f"<link>{escape(item['link'])}</link>",
                f"<category>{escape(item['category'])}</category>",
                f"<author>{escape(item['author'])}</author>",
                f"<pubDate>{rss_date(item['pub_date'])}</pubDate>",
                "</item>",
            ]
        )
    parts.extend(["</channel>", "</rss>"])
    return "\n".join(parts)


class AutoNewsPublisher(threading.Thread):
    def __init__(self, interval_seconds: int, stop_event: threading.Event) -> None:
        super().__init__(daemon=True)
        self.interval_seconds = interval_seconds
        self.stop_event = stop_event
        self.template_index = 0

    def _next_payload(self) -> dict[str, Any]:
        template = AUTO_NEWS_TEMPLATES[self.template_index % len(AUTO_NEWS_TEMPLATES)]
        self.template_index += 1
        item_id = f"auto-{int(utc_now().timestamp() * 1000)}"
        return {
            "id": item_id,
            "title": template["title"],
            "description": template["description"],
            "link": f"http://{HOST}:{PORT}/articles/{item_id}",
            "category": template["category"],
            "pub_date": local_now().isoformat(),
            "author": "mockdatasource-auto",
        }

    def run(self) -> None:
        if self.interval_seconds <= 0:
            return

        while not self.stop_event.wait(self.interval_seconds):
            item = store.add_item(self._next_payload())
            print(
                f"[{local_now().strftime('%Y-%m-%d %H:%M:%S')}] "
                f"auto-generated item: {item['id']} {item['title']}"
            )


class MockRssHandler(BaseHTTPRequestHandler):
    server_version = "MockRSS/1.0"

    def _base_url(self) -> str:
        host = self.headers.get("Host") or f"{HOST}:{PORT}"
        return f"http://{host}"

    def _get_request_charset(self) -> str | None:
        content_type = self.headers.get("Content-Type", "")
        for part in content_type.split(";")[1:]:
            key, sep, value = part.strip().partition("=")
            if sep and key.lower() == "charset":
                return value.strip().strip('"').lower()
        return None

    def _decode_request_body(self, raw: bytes) -> str:
        charset = self._get_request_charset()
        candidates = []
        if charset:
            candidates.append(charset)
        candidates.extend(["utf-8", "utf-8-sig", "gb18030", "gbk"])

        tried: set[str] = set()
        for encoding in candidates:
            if encoding in tried:
                continue
            tried.add(encoding)
            try:
                return raw.decode(encoding)
            except UnicodeDecodeError:
                continue

        return raw.decode("utf-8", errors="replace")

    def _read_json_body(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length) if length > 0 else b"{}"
        return json.loads(self._decode_request_body(raw) or "{}")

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
                        "Mock RSS datasource is running.",
                        f"Feed: {self._base_url()}{FEED_PATH}",
                        "POST /push with JSON to add an item.",
                    ]
                )
            )
            return

        if parsed.path == "/health":
            self._send_json(
                {
                    "status": "ok",
                    "items": len(store.list_items()),
                    "feed_url": f"{self._base_url()}{FEED_PATH}",
                }
            )
            return

        if parsed.path == "/items":
            query = parse_qs(parsed.query)
            limit = min(int(query.get("limit", [str(MAX_ITEMS)])[0]), MAX_ITEMS)
            self._send_json({"items": store.list_items()[:limit]})
            return

        if parsed.path == FEED_PATH:
            rss = build_rss(store.list_items(), self._base_url())
            self._send_text(rss, "application/rss+xml; charset=utf-8")
            return

        self.send_error(HTTPStatus.NOT_FOUND, "Not found")

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        if parsed.path == "/push":
            try:
                payload = self._read_json_body()
            except json.JSONDecodeError:
                self._send_json(
                    {"error": "invalid_json", "message": "Request body must be valid JSON."},
                    HTTPStatus.BAD_REQUEST,
                )
                return

            item = store.add_item(payload)
            self._send_json(
                {
                    "status": "accepted",
                    "item": item,
                    "feed_url": f"{self._base_url()}{FEED_PATH}",
                },
                HTTPStatus.CREATED,
            )
            return

        if parsed.path == "/reset":
            store.reset()
            self._send_json({"status": "reset", "items": store.list_items()})
            return

        self.send_error(HTTPStatus.NOT_FOUND, "Not found")

    def log_message(self, fmt: str, *args: Any) -> None:
        timestamp = local_now().strftime("%Y-%m-%d %H:%M:%S")
        print(f"[{timestamp}] {self.address_string()} {fmt % args}")


def main() -> None:
    stop_event = threading.Event()
    publisher = AutoNewsPublisher(AUTO_PUSH_SECONDS, stop_event)
    publisher.start()

    server = ThreadingHTTPServer((HOST, PORT), MockRssHandler)
    print(f"Mock RSS datasource listening on http://{HOST}:{PORT}")
    print(f"RSS feed available at http://{HOST}:{PORT}{FEED_PATH}")
    if AUTO_PUSH_SECONDS > 0:
        print(f"Auto mock news enabled: every {AUTO_PUSH_SECONDS} seconds")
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
