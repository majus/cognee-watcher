
import httpx
import pytest
import respx

from cognee_watcher.client import CogneeClient, CogneeError


@pytest.fixture
def client() -> CogneeClient:
    return CogneeClient("https://cognee.example.com", "test-key", max_retries=0)


@respx.mock
async def test_find_by_name_hit(tmp_path, client):
    respx.get("https://cognee.example.com/api/v1/datasets/ds/data").mock(
        return_value=httpx.Response(
            200,
            json=[
                {"id": "abc-123", "name": "notes__foo.md"},
                {"id": "def-456", "name": "other.md"},
            ],
        )
    )
    doc = await client.find_by_name("ds", "notes__foo.md")
    assert doc is not None
    assert doc.data_id == "abc-123"
    await client.aclose()


@respx.mock
async def test_find_by_name_miss(client):
    respx.get("https://cognee.example.com/api/v1/datasets/ds/data").mock(
        return_value=httpx.Response(200, json=[])
    )
    doc = await client.find_by_name("ds", "missing.md")
    assert doc is None
    await client.aclose()


@respx.mock
async def test_find_by_name_404(client):
    respx.get("https://cognee.example.com/api/v1/datasets/ds/data").mock(
        return_value=httpx.Response(404, json={"detail": "not found"})
    )
    doc = await client.find_by_name("ds", "missing.md")
    assert doc is None
    await client.aclose()


@respx.mock
async def test_add(tmp_path, client):
    f = tmp_path / "foo.md"
    f.write_text("hello")
    respx.post("https://cognee.example.com/api/v1/add").mock(
        return_value=httpx.Response(200, json={"id": "new-id", "name": "foo.md"})
    )
    doc = await client.add("ds", f, "foo.md")
    assert doc.data_id == "new-id"
    await client.aclose()


@respx.mock
async def test_update(tmp_path, client):
    f = tmp_path / "foo.md"
    f.write_text("hello v2")
    respx.patch("https://cognee.example.com/api/v1/update").mock(
        return_value=httpx.Response(200, json={"id": "new-id-2", "name": "foo.md"})
    )
    doc = await client.update("ds", "old-id", f, "foo.md")
    assert doc.data_id == "new-id-2"
    await client.aclose()


@respx.mock
async def test_delete(client):
    respx.delete("https://cognee.example.com/api/v1/datasets/ds/data/the-id").mock(
        return_value=httpx.Response(204)
    )
    await client.delete("ds", "the-id")  # no exception
    await client.aclose()


@respx.mock
async def test_delete_404_is_no_op(client):
    respx.delete("https://cognee.example.com/api/v1/datasets/ds/data/gone").mock(
        return_value=httpx.Response(404)
    )
    await client.delete("ds", "gone")
    await client.aclose()


@respx.mock
async def test_cognify(client):
    route = respx.post("https://cognee.example.com/api/v1/cognify").mock(
        return_value=httpx.Response(200, json={"status": "queued"})
    )
    await client.cognify("ds")
    assert route.called
    payload = route.calls[0].request.read()
    assert b'"datasets"' in payload
    assert b"ds" in payload
    await client.aclose()


@respx.mock
async def test_add_raises_on_4xx(tmp_path, client):
    f = tmp_path / "foo.md"
    f.write_text("hello")
    respx.post("https://cognee.example.com/api/v1/add").mock(
        return_value=httpx.Response(401, text="unauthorised")
    )
    with pytest.raises(CogneeError):
        await client.add("ds", f, "foo.md")
    await client.aclose()


@respx.mock
async def test_payload_shape_paginated_dict(client):
    """Server may wrap the list under 'data' / 'items'."""
    respx.get("https://cognee.example.com/api/v1/datasets/ds/data").mock(
        return_value=httpx.Response(
            200,
            json={"data": [{"id": "abc", "name": "x.md"}], "total": 1},
        )
    )
    doc = await client.find_by_name("ds", "x.md")
    assert doc is not None and doc.data_id == "abc"
    await client.aclose()
