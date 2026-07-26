"""
Service ghi log chi tiết — thread-safe, hỗ trợ callback đẩy log lên UI.
"""

from __future__ import annotations

import logging
import threading
from datetime import datetime
from pathlib import Path
from typing import Callable

from config import settings

LogCallback = Callable[[str], None]


class LoggerService:
    """
    Logger tập trung:
    - Ghi file theo ngày trong thư mục logs/
    - In console
    - Gọi callback (nếu có) để UI hiển thị realtime
    """

    _instance: "LoggerService | None" = None
    _lock = threading.Lock()

    def __new__(cls) -> "LoggerService":
        with cls._lock:
            if cls._instance is None:
                cls._instance = super().__new__(cls)
                cls._instance._initialized = False
            return cls._instance

    def __init__(self) -> None:
        if self._initialized:
            return

        self._callbacks: list[LogCallback] = []
        self._cb_lock = threading.Lock()

        log_file = Path(settings.LOG_DIR) / f"app_{datetime.now():%Y%m%d}.log"
        self._logger = logging.getLogger("AutoLoginFB")
        self._logger.setLevel(logging.DEBUG)
        self._logger.handlers.clear()

        formatter = logging.Formatter(
            "[%(asctime)s] [%(levelname)s] %(message)s",
            datefmt="%H:%M:%S",
        )

        file_handler = logging.FileHandler(log_file, encoding="utf-8")
        file_handler.setLevel(logging.DEBUG)
        file_handler.setFormatter(formatter)

        console_handler = logging.StreamHandler()
        console_handler.setLevel(logging.INFO)
        console_handler.setFormatter(formatter)

        self._logger.addHandler(file_handler)
        self._logger.addHandler(console_handler)
        self._initialized = True

    def add_callback(self, callback: LogCallback) -> None:
        with self._cb_lock:
            if callback not in self._callbacks:
                self._callbacks.append(callback)

    def remove_callback(self, callback: LogCallback) -> None:
        with self._cb_lock:
            if callback in self._callbacks:
                self._callbacks.remove(callback)

    def _emit(self, level: str, message: str) -> None:
        line = f"[{datetime.now():%H:%M:%S}] [{level}] {message}"
        with self._cb_lock:
            callbacks = list(self._callbacks)
        for cb in callbacks:
            try:
                cb(line)
            except Exception:
                # Không để callback UI làm crash logger
                pass

    def debug(self, message: str) -> None:
        self._logger.debug(message)
        self._emit("DEBUG", message)

    def info(self, message: str) -> None:
        self._logger.info(message)
        self._emit("INFO", message)

    def warning(self, message: str) -> None:
        self._logger.warning(message)
        self._emit("WARN", message)

    def error(self, message: str) -> None:
        self._logger.error(message)
        self._emit("ERROR", message)
