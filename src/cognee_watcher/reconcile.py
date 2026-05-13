"""Periodic reconciliation sweep.

Lists the watched directory and the Cognee dataset, repairs any drift:
- local file present, no matching Cognee doc → POST /add
- local file present, Cognee doc with different name (rare) → no-op (handled by watcher)
- Cognee doc present, no matching local file → DELETE
- Always finishes with one /cognify if anything changed
"""

from __future__ import annotations

import asyncio
import fnmatch
import os
import time
from collections.abc import Iterable
from pathlib import Path

from .client import CogneeClient, CogneeError
from .encoding import relpath_to_name
from .log import get_logger

logger = get_logger(__name__)


class Reconciler:
    def __init__(
        self,
        client: CogneeClient,
        dataset: str,
        watch_root: Path,
        *,
        interval_sec: int = 3600,
        ignore_globs: Iterable[str] = (),
    ) -> None:
        self._client = client
        self._dataset = dataset
        self._root = watch_root.resolve()
        self._interval = interval_sec
        self._ignore_globs = list(ignore_globs)

    async def run(self, stop_event: asyncio.Event) -> None:
        if self._interval <= 0:
            logger.info("reconcile.disabled")
            return
        logger.info("reconcile.start", extra={"interval_sec": self._interval})
        while not stop_event.is_set():
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=self._interval)
                return  # stop_event fired
            except TimeoutError:
                pass
            try:
                await self.sweep_once()
            except Exception:
                logger.exception("reconcile.failed")

    async def sweep_once(self) -> None:
        started = time.monotonic()
        local = self._scan_local()  # name -> Path
        remote_docs = await self._client.list_dataset(self._dataset)
        remote = {d.name: d for d in remote_docs}

        local_names = set(local.keys())
        remote_names = set(remote.keys())

        to_add = local_names - remote_names
        to_delete = remote_names - local_names

        changed = False
        for name in sorted(to_add):
            try:
                doc = await self._client.add(self._dataset, local[name], name)
                logger.info(
                    "reconcile.added",
                    extra={"name": name, "data_id": doc.data_id},
                )
                changed = True
            except CogneeError as e:
                logger.error("reconcile.add_failed", extra={"name": name, "error": str(e)})

        for name in sorted(to_delete):
            try:
                await self._client.delete(self._dataset, remote[name].data_id)
                logger.info(
                    "reconcile.deleted",
                    extra={"name": name, "data_id": remote[name].data_id},
                )
                changed = True
            except CogneeError as e:
                logger.error("reconcile.delete_failed", extra={"name": name, "error": str(e)})

        if changed:
            try:
                await self._client.cognify(self._dataset)
            except CogneeError as e:
                logger.error("reconcile.cognify_failed", extra={"error": str(e)})

        logger.info(
            "reconcile.done",
            extra={
                "added": len(to_add),
                "deleted": len(to_delete),
                "latency_ms": int((time.monotonic() - started) * 1000),
            },
        )

    def _scan_local(self) -> dict[str, Path]:
        result: dict[str, Path] = {}
        for dirpath, dirnames, filenames in os.walk(self._root):
            # In-place prune ignored directories.
            dirnames[:] = [d for d in dirnames if not self._is_ignored_basename(d)]
            for fname in filenames:
                if self._is_ignored_basename(fname):
                    continue
                abs_path = Path(dirpath) / fname
                try:
                    name = relpath_to_name(str(abs_path), str(self._root))
                except ValueError:
                    continue
                result[name] = abs_path
        return result

    def _is_ignored_basename(self, basename: str) -> bool:
        return any(fnmatch.fnmatch(basename, glob) for glob in self._ignore_globs)
