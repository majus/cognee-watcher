from __future__ import annotations

import logging
import sys

try:
    from pythonjsonlogger.json import JsonFormatter  # python-json-logger >= 3.x
except ImportError:  # pragma: no cover - fallback for older releases
    from pythonjsonlogger.jsonlogger import JsonFormatter  # type: ignore[no-redef]

_LEVELS = {
    "debug": logging.DEBUG,
    "info": logging.INFO,
    "warn": logging.WARNING,
    "warning": logging.WARNING,
    "error": logging.ERROR,
    "critical": logging.CRITICAL,
}


def setup_logging(level: str = "info") -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(
        JsonFormatter(
            "%(asctime)s %(levelname)s %(name)s %(message)s",
            rename_fields={"asctime": "ts", "levelname": "level"},
        )
    )
    root = logging.getLogger()
    root.handlers.clear()
    root.addHandler(handler)
    root.setLevel(_LEVELS.get(level.lower(), logging.INFO))


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(name)
