"""CLI entry point: wires config, client, watcher, reconciler, and signals."""

from __future__ import annotations

import asyncio
import signal

from .client import CogneeClient
from .config import Settings
from .log import get_logger, setup_logging
from .reconcile import Reconciler
from .watcher import Watcher


async def _amain(settings: Settings) -> None:
    setup_logging(settings.log_level)
    logger = get_logger("cognee_watcher")
    logger.info(
        "boot",
        extra={
            "cognee_url": settings.cognee_base,
            "dataset": settings.cognee_dataset,
            "watch_root": str(settings.watch_root),
        },
    )

    async with CogneeClient(
        settings.cognee_base,
        settings.cognee_api_key,
        timeout=settings.request_timeout_sec,
        max_retries=settings.max_retries,
        max_backoff=settings.retry_max_backoff_sec,
    ) as client:
        stop_event = asyncio.Event()
        _install_signal_handlers(stop_event)

        watcher = Watcher(
            client,
            settings.cognee_dataset,
            settings.watch_root,
            debounce_ms=settings.debounce_ms,
            ignore_globs=settings.ignore_glob_list,
        )
        reconciler = Reconciler(
            client,
            settings.cognee_dataset,
            settings.watch_root,
            interval_sec=settings.reconcile_interval_sec,
            ignore_globs=settings.ignore_glob_list,
        )

        # Initial reconciliation: snapshot state on startup. Best-effort.
        try:
            await reconciler.sweep_once()
        except Exception:
            logger.exception("boot.initial_sweep_failed")

        await asyncio.gather(
            watcher.run(stop_event),
            reconciler.run(stop_event),
        )
    logger.info("shutdown.done")


def _install_signal_handlers(stop_event: asyncio.Event) -> None:
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop_event.set)


def run() -> None:
    settings = Settings()  # type: ignore[call-arg]  # populated from env
    asyncio.run(_amain(settings))


if __name__ == "__main__":  # pragma: no cover
    run()
