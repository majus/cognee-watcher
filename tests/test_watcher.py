"""Smoke tests for the operation routing in Watcher._apply."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from watchfiles import Change

from cognee_watcher.client import CogneeDocument
from cognee_watcher.watcher import Watcher


class FakeClient:
    def __init__(self, existing: dict[str, CogneeDocument] | None = None) -> None:
        self.existing = dict(existing or {})
        self.calls: list[tuple[str, Any]] = []
        self._next_id = 0

    async def find_by_name(self, dataset: str, name: str) -> CogneeDocument | None:
        self.calls.append(("find", (dataset, name)))
        return self.existing.get(name)

    async def add(self, dataset: str, path: Path, upload_name: str) -> CogneeDocument:
        self.calls.append(("add", (dataset, upload_name)))
        self._next_id += 1
        doc = CogneeDocument(data_id=f"id-{self._next_id}", name=upload_name, raw={})
        self.existing[upload_name] = doc
        return doc

    async def update(
        self, dataset: str, data_id: str, path: Path, upload_name: str
    ) -> CogneeDocument:
        self.calls.append(("update", (dataset, data_id, upload_name)))
        self._next_id += 1
        doc = CogneeDocument(data_id=f"id-{self._next_id}", name=upload_name, raw={})
        self.existing[upload_name] = doc
        return doc

    async def delete(self, dataset: str, data_id: str) -> None:
        self.calls.append(("delete", (dataset, data_id)))
        for k, v in list(self.existing.items()):
            if v.data_id == data_id:
                del self.existing[k]

    async def cognify(self, dataset: str) -> None:
        self.calls.append(("cognify", (dataset,)))


@pytest.fixture
def root(tmp_path: Path) -> Path:
    return tmp_path


def _make_watcher(client: FakeClient, root: Path) -> Watcher:
    return Watcher(client, "ds", root, debounce_ms=0, ignore_globs=[".*", "*.tmp"])


async def test_added_event_routes_to_add(root):
    f = root / "notes" / "foo.md"
    f.parent.mkdir(parents=True)
    f.write_text("hi")
    client = FakeClient()
    w = _make_watcher(client, root)

    await w._handle_batch({(Change.added, str(f))})
    ops = [c[0] for c in client.calls]
    assert ops == ["find", "add", "cognify"]


async def test_modified_event_with_existing_routes_to_update(root):
    f = root / "doc.md"
    f.write_text("v2")
    client = FakeClient(existing={"doc.md": CogneeDocument("old-id", "doc.md", {})})
    w = _make_watcher(client, root)

    await w._handle_batch({(Change.modified, str(f))})
    ops = [c[0] for c in client.calls]
    assert ops == ["find", "update", "cognify"]


async def test_deleted_event_routes_to_delete(root):
    f_path = root / "gone.md"
    client = FakeClient(existing={"gone.md": CogneeDocument("the-id", "gone.md", {})})
    w = _make_watcher(client, root)

    await w._handle_batch({(Change.deleted, str(f_path))})
    ops = [c[0] for c in client.calls]
    assert ops == ["find", "delete", "cognify"]


async def test_deleted_event_unknown_doc_is_noop(root):
    f_path = root / "gone.md"
    client = FakeClient()
    w = _make_watcher(client, root)
    await w._handle_batch({(Change.deleted, str(f_path))})
    ops = [c[0] for c in client.calls]
    assert ops == ["find"]  # no delete, no cognify


async def test_ignore_glob_filters_dotfiles(root):
    f = root / ".hidden"
    f.write_text("x")
    client = FakeClient()
    w = _make_watcher(client, root)
    await w._handle_batch({(Change.added, str(f))})
    assert client.calls == []


async def test_collapse_add_then_delete_yields_delete(root):
    p = str(root / "a.md")
    client = FakeClient()
    w = _make_watcher(client, root)
    collapsed = w._collapse({(Change.added, p), (Change.deleted, p)})
    assert collapsed == [(Change.deleted, p)]


async def test_collapse_two_modifies_picks_last(root):
    p = str(root / "a.md")
    client = FakeClient()
    w = _make_watcher(client, root)
    collapsed = w._collapse({(Change.added, p), (Change.modified, p)})
    # Either is acceptable as long as it's an indexable (non-deleted) event;
    # the routing for added/modified is identical (it depends on Cognee state).
    assert len(collapsed) == 1
    assert collapsed[0][1] == p
    assert collapsed[0][0] != Change.deleted


async def test_batch_fires_single_cognify(root):
    a = root / "a.md"
    b = root / "b.md"
    a.write_text("a")
    b.write_text("b")
    client = FakeClient()
    w = _make_watcher(client, root)
    await w._handle_batch({(Change.added, str(a)), (Change.added, str(b))})
    cognify_calls = [c for c in client.calls if c[0] == "cognify"]
    assert len(cognify_calls) == 1
