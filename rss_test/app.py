#!/usr/bin/env python3
"""Mock RSS datasource service.

Endpoints:
- GET  /              basic usage
- GET  /health        service health
- GET  /rss.xml       RSS 2.0 feed
- GET  /items         current items as JSON
- POST /push          push a new item as JSON
- POST /reset         clear all items

The service persists items to rss_test/data/items.json so the feed
survives restarts.
"""

from __future__ import annotations

import json
import os
import threading
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from email.utils import format_datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse
from xml.sax.saxutils import escape
from zoneinfo import ZoneInfo


BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
DATA_FILE = DATA_DIR / "items.json"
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


@dataclass(frozen=True)
class Config:
    host: str
    port: int
    timezone_name: str
    feed_title: str
    feed_description: str
    feed_path: str
    max_items: int
    auto_push_seconds: int
    local_tz: ZoneInfo

    @classmethod
    def from_env(cls) -> Config:
        timezone_name = os.getenv("MOCK_RSS_TIMEZONE", "Asia/Shanghai")
        return cls(
            host=os.getenv("MOCK_RSS_HOST", "127.0.0.1"),
            port=int(os.getenv("MOCK_RSS_PORT", "8787")),
            timezone_name=timezone_name,
            feed_title=os.getenv("MOCK_RSS_TITLE", "Crucix Mock RSS Feed"),
            feed_description=os.getenv(
                "MOCK_RSS_DESCRIPTION",
                "A local push-based RSS simulator for development and testing.",
            ),
            feed_path=os.getenv("MOCK_RSS_PATH", "/rss.xml"),
            max_items=int(os.getenv("MOCK_RSS_MAX_ITEMS", "100")),
            auto_push_seconds=int(os.getenv("MOCK_RSS_AUTO_PUSH_SECONDS", "120")),
            local_tz=ZoneInfo(timezone_name),
        )


CONFIG = Config.from_env()


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def local_now() -> datetime:
    return datetime.now(CONFIG.local_tz)


def normalize_timestamp(value: str | None) -> str:
    if not value:
        return local_now().isoformat()
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=CONFIG.local_tz)
        return parsed.astimezone(CONFIG.local_tz).isoformat()
    except ValueError:
        return local_now().isoformat()


@dataclass(frozen=True)
class FeedItem:
    id: str
    title: str
    description: str
    link: str
    category: str
    pub_date: str
    author: str

    @classmethod
    def from_payload(
        cls,
        payload: dict[str, Any],
        config: Config,
        *,
        default_author: str = "mockdatasource",
    ) -> FeedItem:
        item_id = str(payload.get("id") or f"item-{int(utc_now().timestamp() * 1000)}")
        return cls(
            id=item_id,
            title=str(payload.get("title") or "Untitled item"),
            description=str(payload.get("description") or ""),
            link=str(
                payload.get("link")
                or f"http://{config.host}:{config.port}/articles/{escape(item_id)}"
            ),
            category=str(payload.get("category") or "general"),
            pub_date=normalize_timestamp(payload.get("pub_date")),
            author=str(payload.get("author") or default_author),
        )

    @classmethod
    def from_dict(cls, payload: dict[str, Any], config: Config) -> FeedItem:
        return cls.from_payload(payload, config, default_author="mockdatasource")

    def to_dict(self) -> dict[str, str]:
        return asdict(self)


class FeedStore:
    def __init__(self, path: Path, config: Config) -> None:
        self.path = path
        self.config = config
        self.lock = threading.Lock()
        self.items: list[FeedItem] = []
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._load()

    def _load(self) -> None:
        if not self.path.exists():
            self.items = self._seed_items()
            self._save()
            return
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
            self.items = [FeedItem.from_dict(item, self.config) for item in payload]
        except (AttributeError, TypeError, json.JSONDecodeError, OSError):
            self.items = self._seed_items()
            self._save()

    def _save(self) -> None:
        self.path.write_text(
            json.dumps(
                [item.to_dict() for item in self.items[: self.config.max_items]],
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )

    def _seed_items(self) -> list[FeedItem]:
        now = local_now().isoformat()
        return [
            FeedItem(
                id="seed-1",
                title="Mock feed online",
                description="The mock RSS datasource started successfully.",
                link=f"http://{self.config.host}:{self.config.port}/articles/seed-1",
                category="system",
                pub_date=now,
                author="mockdatasource",
            ),
            FeedItem(
                id="seed-2",
                title="Push to /push to simulate a new article",
                description="POST JSON to /push and the item will appear in rss.xml.",
                link=f"http://{self.config.host}:{self.config.port}/articles/seed-2",
                category="guide",
                pub_date=now,
                author="mockdatasource",
            ),
        ]

    def list_items(self) -> list[FeedItem]:
        with self.lock:
            return list(self.items[: self.config.max_items])

    def add_item(self, payload: FeedItem | dict[str, Any]) -> FeedItem:
        item = (
            payload
            if isinstance(payload, FeedItem)
            else FeedItem.from_payload(payload, self.config)
        )
        with self.lock:
            self.items.insert(0, item)
            self.items = self.items[: self.config.max_items]
            self._save()
        return item

    def reset(self) -> None:
        with self.lock:
            self.items = self._seed_items()
            self._save()


store = FeedStore(DATA_FILE, CONFIG)


def rss_date(value: str) -> str:
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        dt = local_now()
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=CONFIG.local_tz)
    return format_datetime(dt.astimezone(CONFIG.local_tz))


def build_rss(items: list[FeedItem], base_url: str) -> str:
    latest = rss_date(items[0].pub_date) if items else rss_date(local_now().isoformat())
    parts = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<rss version="2.0">',
        "<channel>",
        f"<title>{escape(CONFIG.feed_title)}</title>",
        f"<link>{escape(base_url + CONFIG.feed_path)}</link>",
        f"<description>{escape(CONFIG.feed_description)}</description>",
        "<language>zh-cn</language>",
        f"<lastBuildDate>{latest}</lastBuildDate>",
    ]
    for item in items:
        parts.extend(
            [
                "<item>",
                f"<guid>{escape(item.id)}</guid>",
                f"<title>{escape(item.title)}</title>",
                f"<description>{escape(item.description)}</description>",
                f"<link>{escape(item.link)}</link>",
                f"<category>{escape(item.category)}</category>",
                f"<author>{escape(item.author)}</author>",
                f"<pubDate>{rss_date(item.pub_date)}</pubDate>",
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

    def _next_item(self) -> FeedItem:
        template = AUTO_NEWS_TEMPLATES[self.template_index % len(AUTO_NEWS_TEMPLATES)]
        self.template_index += 1
        item_id = f"auto-{int(utc_now().timestamp() * 1000)}"
        return FeedItem(
            id=item_id,
            title=template["title"],
            description=template["description"],
            link=f"http://{CONFIG.host}:{CONFIG.port}/articles/{item_id}",
            category=template["category"],
            pub_date=local_now().isoformat(),
            author="mockdatasource-auto",
        )

    def run(self) -> None:
        if self.interval_seconds <= 0:
            return

        while not self.stop_event.wait(self.interval_seconds):
            item = store.add_item(self._next_item())
            print(
                f"[{local_now().strftime('%Y-%m-%d %H:%M:%S')}] "
                f"auto-generated item: {item.id} {item.title}"
            )


class MockRssHandler(BaseHTTPRequestHandler):
    server_version = "MockRSS/1.0"

    def _base_url(self) -> str:
        host = self.headers.get("Host") or f"{CONFIG.host}:{CONFIG.port}"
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
                        f"Feed: {self._base_url()}{CONFIG.feed_path}",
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
                    "feed_url": f"{self._base_url()}{CONFIG.feed_path}",
                }
            )
            return

        if parsed.path == "/items":
            query = parse_qs(parsed.query)
            limit = min(int(query.get("limit", [str(CONFIG.max_items)])[0]), CONFIG.max_items)
            self._send_json({"items": [item.to_dict() for item in store.list_items()[:limit]]})
            return

        if parsed.path == CONFIG.feed_path:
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
                    "item": item.to_dict(),
                    "feed_url": f"{self._base_url()}{CONFIG.feed_path}",
                },
                HTTPStatus.CREATED,
            )
            return

        if parsed.path == "/reset":
            store.reset()
            self._send_json(
                {
                    "status": "reset",
                    "items": [item.to_dict() for item in store.list_items()],
                }
            )
            return

        self.send_error(HTTPStatus.NOT_FOUND, "Not found")

    def log_message(self, fmt: str, *args: Any) -> None:
        timestamp = local_now().strftime("%Y-%m-%d %H:%M:%S")
        print(f"[{timestamp}] {self.address_string()} {fmt % args}")


def main() -> None:
    stop_event = threading.Event()
    publisher = AutoNewsPublisher(CONFIG.auto_push_seconds, stop_event)
    publisher.start()

    server = ThreadingHTTPServer((CONFIG.host, CONFIG.port), MockRssHandler)
    print(f"Mock RSS datasource listening on http://{CONFIG.host}:{CONFIG.port}")
    print(f"RSS feed available at http://{CONFIG.host}:{CONFIG.port}{CONFIG.feed_path}")
    if CONFIG.auto_push_seconds > 0:
        print(f"Auto mock news enabled: every {CONFIG.auto_push_seconds} seconds")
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
