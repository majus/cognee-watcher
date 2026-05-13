"""Main watcher loop.

Subscribes to filesystem events under ``watch_root`` via :mod:`watchfiles`,
debounces them, and applies the corresponding Cognee operations using the
client. One ``cognify`` is fired per dataset per burst (not per file).
"""

from __future__ import annotations

import asyncio
import fnmatch
import os
import time
from collections.abc import Iterable
from pathlib import Path

from watchfiles import Change, awatch

from .client import CogneeClient, CogneeError
from .encoding import relpath_to_name
from .log import get_logger

logger = get_logger(__name__)


class Watcher:
    def __init__(
        self,
        client: CogneeClient,
        dataset: str,
        watch_root: Path,
        *,
        debounce_ms: int = 1000,
        ignore_globs: Iterable[str] = (),
    ) -> None:
        self._client = client
        self._dataset = dataset
        self._root = watch_root.resolve()
        self._debounce_ms = debounce_ms
        self._ignore_globs = list(ignore_globs)

    # --- public --------------------------------------------------------

    async def run(self, stop_event: asyncio.Event) -> None:
        """Drive the inotify loop until ``stop_event`` is set."""
        logger.info(
            "watcher.start",
            extra={
                "watch_root": str(self._root),
                "dataset": self._dataset,
                "debounce_ms": self._debounce_ms,
            },
        )
        async for changes in awatch(
            self._root,
            stop_event=stop_event,
            debounce=self._debounce_ms,
            recursive=True,
        ):
            await self._handle_batch(changes)

    # --- batch processing ---------------------------------------------

    async def _handle_batch(self, changes: set[tuple[Change, str]]) -> None:
        collapsed = self._collapse(changes)
        if not collapsed:
            return

        # Process all events first, then cognify once.
        any_indexable_change = False
        for change, path in collapsed:
            try:
                processed = await self._apply(change, path)
                any_indexable_change = any_indexable_change or processed
            except CogneeError as e:
                logger.error("watcher.op_failed", extra={"path": path, "error": str(e)})
            except Exception:
                logger.exception("watcher.op_unexpected", extra={"path": path})

        if any_indexable_change:
            try:
                await self._client.cognify(self._dataset)
                logger.info("watcher.cognify_ok", extra={"dataset": self._dataset})
            except CogneeError as e:
                logger.error(
                    "watcher.cognify_failed", extra={"dataset": self._dataset, "error": str(e)}
                )

    def _collapse(self, changes: set[tuple[Change, str]]) -> list[tuple[Change, str]]:
        """Collapse multi-event bursts per path into one final action."""
        per_path: dict[str, Change] = {}
        for change, path in changes:
            if self._ignored(path):
                continue
            existing = per_path.get(path)
            if existing is None:
                per_path[path] = change
                continue
            # Later events override earlier ones; delete trumps add/modify.
            if change == Change.deleted:
                per_path[path] = Change.deleted
            elif existing != Change.deleted:
                per_path[path] = change
        return [(change, path) for path, change in per_path.items()]

    async def _apply(self, change: Change, abs_path: str) -> bool:
        """Apply one collapsed event. Returns True if Cognee state changed."""
        upload_name = relpath_to_name(abs_path, str(self._root))
        ctx = {"path": abs_path, "name": upload_name, "dataset": self._dataset}
        started = time.monotonic()

        if change == Change.deleted:
            existing = await self._client.find_by_name(self._dataset, upload_name)
            if existing is None:
                logger.debug("watcher.delete_skip", extra=ctx)
                return False
            await self._client.delete(self._dataset, existing.data_id)
            logger.info(
                "watcher.deleted",
                extra={**ctx, "data_id": existing.data_id, "latency_ms": _ms(started)},
            )
            return True

        # added or modified
        path = Path(abs_path)
        if not path.is_file():
            # Directory creates or vanished files: nothing to upload.
            return False

        existing = await self._client.find_by_name(self._dataset, upload_name)
        if existing is None:
            doc = await self._client.add(self._dataset, path, upload_name)
            logger.info(
                "watcher.added",
                extra={**ctx, "data_id": doc.data_id, "latency_ms": _ms(started)},
            )
        else:
            doc = await self._client.update(self._dataset, existing.data_id, path, upload_name)
            logger.info(
                "watcher.updated",
                extra={
                    **ctx,
                    "prev_data_id": existing.data_id,
                    "data_id": doc.data_id,
                    "latency_ms": _ms(started),
                },
            )
        return True

    def _ignored(self, abs_path: str) -> bool:
        try:
            rel = os.path.relpath(abs_path, self._root)
        except ValueError:
            return True
        if rel.startswith(".."):
            return True
        basename = os.path.basename(rel)
        for glob in self._ignore_globs:
            if fnmatch.fnmatch(basename, glob) or fnmatch.fnmatch(rel, glob):
                return True
        return False


def _ms(started_monotonic: float) -> int:
    return int((time.monotonic() - started_monotonic) * 1000)
