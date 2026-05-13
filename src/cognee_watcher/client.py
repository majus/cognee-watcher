"""Async REST client for the Cognee server.

Wraps the small subset of endpoints the watcher needs:
- list documents in a dataset (filtered by name)
- multipart add
- patch update
- delete
- cognify
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import httpx
from tenacity import (
    AsyncRetrying,
    retry_if_exception,
    stop_after_attempt,
    wait_exponential,
)

from .log import get_logger

logger = get_logger(__name__)


class CogneeError(RuntimeError):
    """Non-retryable error from Cognee (typically 4xx)."""


@dataclass(slots=True)
class CogneeDocument:
    data_id: str
    name: str
    raw: dict


def _should_retry(exc: BaseException) -> bool:
    if isinstance(exc, httpx.HTTPStatusError):
        return exc.response.status_code >= 500 or exc.response.status_code == 429
    return isinstance(exc, httpx.TransportError | httpx.TimeoutException)


class CogneeClient:
    def __init__(
        self,
        base_url: str,
        api_key: str,
        *,
        timeout: float = 30.0,
        max_retries: int = 6,
        max_backoff: float = 60.0,
    ) -> None:
        self._base = base_url.rstrip("/")
        self._headers = {"X-Api-Key": api_key, "Accept": "application/json"}
        self._timeout = timeout
        self._max_retries = max_retries
        self._max_backoff = max_backoff
        self._client = httpx.AsyncClient(
            base_url=self._base,
            headers=self._headers,
            timeout=timeout,
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    async def __aenter__(self) -> CogneeClient:
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        await self.aclose()

    # --- internal -------------------------------------------------------

    def _retrying(self) -> AsyncRetrying:
        return AsyncRetrying(
            stop=stop_after_attempt(self._max_retries + 1),
            wait=wait_exponential(multiplier=1, min=1, max=self._max_backoff),
            retry=retry_if_exception(_should_retry),
            reraise=True,
        )

    async def _request(
        self,
        method: str,
        url: str,
        *,
        json: dict | None = None,
        files: dict | None = None,
        data: dict | None = None,
        params: dict | None = None,
    ) -> httpx.Response:
        async for attempt in self._retrying():
            with attempt:
                response = await self._client.request(
                    method,
                    url,
                    json=json,
                    files=files,
                    data=data,
                    params=params,
                )
                response.raise_for_status()
                return response
        raise AssertionError("unreachable")  # pragma: no cover

    # --- public API ----------------------------------------------------

    async def find_by_name(self, dataset: str, name: str) -> CogneeDocument | None:
        """Return the document with the given upload name in the dataset, or None.

        Tries server-side filter first; falls back to client-side scan if the
        server ignores the ``name`` query.
        """
        params = {"name": name}
        try:
            response = await self._request(
                "GET", f"/api/v1/datasets/{dataset}/data", params=params
            )
        except httpx.HTTPStatusError as e:
            if e.response.status_code == 404:
                return None
            raise CogneeError(f"GET /data failed: {e.response.status_code}") from e

        items = _coerce_list(response.json())
        match = next((d for d in items if d.get("name") == name), None)
        if match is None:
            return None
        return CogneeDocument(data_id=str(match["id"]), name=match["name"], raw=match)

    async def add(self, dataset: str, path: Path, upload_name: str) -> CogneeDocument:
        """Multipart-upload a new document. Returns the created doc."""
        with path.open("rb") as fh:
            files = {"data": (upload_name, fh, "application/octet-stream")}
            data = {"datasetName": dataset}
            try:
                response = await self._request(
                    "POST", "/api/v1/add", files=files, data=data
                )
            except httpx.HTTPStatusError as e:
                raise CogneeError(
                    f"POST /add failed: {e.response.status_code} {e.response.text[:200]}"
                ) from e
        body = response.json()
        return CogneeDocument(data_id=str(body["id"]), name=body.get("name", upload_name), raw=body)

    async def update(
        self, dataset: str, data_id: str, path: Path, upload_name: str
    ) -> CogneeDocument:
        """Supersede an existing document. Returns the doc with the new ``data_id``."""
        with path.open("rb") as fh:
            files = {"data": (upload_name, fh, "application/octet-stream")}
            data = {"datasetId": dataset, "dataId": data_id}
            try:
                response = await self._request(
                    "PATCH", "/api/v1/update", files=files, data=data
                )
            except httpx.HTTPStatusError as e:
                raise CogneeError(
                    f"PATCH /update failed: {e.response.status_code} {e.response.text[:200]}"
                ) from e
        body = response.json()
        return CogneeDocument(data_id=str(body["id"]), name=body.get("name", upload_name), raw=body)

    async def delete(self, dataset: str, data_id: str) -> None:
        try:
            await self._request(
                "DELETE", f"/api/v1/datasets/{dataset}/data/{data_id}"
            )
        except httpx.HTTPStatusError as e:
            if e.response.status_code == 404:
                return
            raise CogneeError(
                f"DELETE failed: {e.response.status_code} {e.response.text[:200]}"
            ) from e

    async def cognify(self, dataset: str) -> None:
        try:
            await self._request("POST", "/api/v1/cognify", json={"datasets": [dataset]})
        except httpx.HTTPStatusError as e:
            raise CogneeError(
                f"POST /cognify failed: {e.response.status_code} {e.response.text[:200]}"
            ) from e

    async def list_dataset(self, dataset: str) -> list[CogneeDocument]:
        """Return all documents in the dataset (used by the reconcile sweep)."""
        try:
            response = await self._request("GET", f"/api/v1/datasets/{dataset}/data")
        except httpx.HTTPStatusError as e:
            if e.response.status_code == 404:
                return []
            raise CogneeError(
                f"GET /data list failed: {e.response.status_code}"
            ) from e
        items = _coerce_list(response.json())
        return [
            CogneeDocument(data_id=str(d["id"]), name=d["name"], raw=d) for d in items if "id" in d
        ]


def _coerce_list(payload) -> list[dict]:
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        for key in ("data", "items", "results"):
            value = payload.get(key)
            if isinstance(value, list):
                return value
    return []
