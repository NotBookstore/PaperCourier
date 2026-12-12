"""Keep recent log lines in memory for the web console."""

from __future__ import annotations

import logging
import threading
from collections import deque
from datetime import datetime
from typing import Any

CAPACITY = 400


class RingBuffer(logging.Handler):
    def __init__(self, capacity: int = CAPACITY):
        super().__init__()
        self._items: deque[dict[str, Any]] = deque(maxlen=capacity)
        self._lock = threading.Lock()
        self._seq = 0

    def emit(self, record: logging.LogRecord) -> None:
        try:
            message = record.getMessage()
        except Exception:  # pragma: no cover - never let logging break the app
            message = str(record.msg)
        with self._lock:
            self._seq += 1
            self._items.append(
                {
                    "id": self._seq,
                    "time": datetime.fromtimestamp(record.created).strftime("%H:%M:%S"),
                    "level": record.levelname,
                    "name": record.name,
                    "message": message[:600],
                }
            )

    def snapshot(self, limit: int = 200) -> list[dict[str, Any]]:
        with self._lock:
            items = list(self._items)[-limit:]
            seq = self._seq
        for item in items:
            item["seq"] = seq
        return items


RING = RingBuffer()


class ShortFormatter(logging.Formatter):
    LEVEL_MAP = {
        "DEBUG": "调试",
        "INFO": "信息",
        "WARNING": "警告",
        "ERROR": "错误",
        "CRITICAL": "严重",
    }

    def format(self, record: logging.LogRecord) -> str:
        level = self.LEVEL_MAP.get(record.levelname, record.levelname)
        name = record.name
        if name.startswith("papercourier."):
            name = name[len("papercourier.") :]
        message = record.getMessage()
        prefix = f"{self.formatTime(record, '%H:%M:%S')}  {level}"
        if name and record.levelno >= logging.WARNING:
            return f"{prefix}  [{name}] {message}"
        return f"{prefix}  {message}"
