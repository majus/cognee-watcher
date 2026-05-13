# cognee-watcher — Design

A small, stateless daemon that mirrors a local directory into a remote [Cognee](https://github.com/topoteretes/cognee) instance for RAG indexing. Drop a file in the watched folder; the watcher pushes it to Cognee's REST API; queries against Cognee's MCP / search endpoints surface the content (and its knowledge-graph facts) within seconds.

Designed as the connective tissue between any process with a local filesystem and a centrally-hosted Cognee server, with strict isolation between multiple tenants sharing one Cognee instance.

---

## Goals

- **One-way sync:** local filesystem → remote Cognee. Cognee is the index, never the source of truth.
- **Stateless watcher:** no on-disk database mapping paths to Cognee `data_id`s. Source of truth lives entirely on Cognee.
- **Per-tenant isolation:** each watcher instance writes to its own Cognee *dataset*, scoped by its API key. Multiple watchers can share one Cognee server without cross-contaminating their knowledge stores.
- **Portable:** runs as a single long-lived process. No FUSE, no host privileges, no systemd. Works inside any container or directly on a host.
- **Idempotent on restart:** crashes, restarts, and missed events do not produce duplicates or stale facts in Cognee.

## Non-goals

- **Device sync** (e.g. multiple machines or mobile devices mirroring the same folder). Solve it externally with WebDAV-based sync clients, Syncthing, Nextcloud, or similar — the watcher just sees a local folder and doesn't care how files got there.
- **Bidirectional sync.** Cognee never writes back to the local folder.
- **Backups.** Object-storage mirroring lives elsewhere.
- **Cognee deployment.** The watcher assumes a reachable Cognee server with a valid API key.

---

## Architecture

```
[Watcher host]                            [Cognee host]
 ┌──────────────────────────┐              ┌─────────────────────┐
 │ /var/lib/knowledge/      │              │   Cognee server     │
 │   ├─ notes/...           │              │   - REST API        │
 │   └─ docs/...            │   HTTPS      │   - MCP             │
 │                          │ ─────────────►   - vector + KG     │
 │ cognee-watcher (daemon)  │  X-Api-Key   │                     │
 │   inotify → REST calls   │  datasetName │                     │
 └──────────────────────────┘              └─────────────────────┘
```

The watcher runs **in the same process space as the source filesystem** (typically the same container or VM). Cognee runs **anywhere reachable over HTTPS**.

Multiple tenants → multiple watchers → one Cognee:

```
[tenant-a] watcher ──► Cognee dataset "tenant-a"  (API key A)
[tenant-b] watcher ──► Cognee dataset "tenant-b"  (API key B)
[tenant-c] watcher ──► Cognee dataset "tenant-c"  (API key C)
```

Each pair `(API key, dataset)` is opaque to the others.

---

## Stateless design

Cognee identifies documents by `content_hash`. Filenames are *not* part of the identity. Consequence: re-`POST /add` of a modified file creates a **new** `data_id` instead of superseding the old one. Stale entities and edges accrete in the knowledge graph — see [topoteretes/cognee#1831](https://github.com/topoteretes/cognee/issues/1831), which documents this gap explicitly.

The watcher therefore needs to know "which `data_id` represents this path *right now*" before deciding to `POST /add` (new) vs `PATCH /update` (modify) vs `DELETE` (remove).

This design **does not keep a local `path → data_id` map**. Instead, the watcher derives a stable, path-derived `name` for each file, queries Cognee for that name in its dataset, and chooses the right action. Cognee is the single source of truth; the client is pure transformation. The trade-off is one extra `GET` per change event — negligible at typical knowledge-base write rates, and worth it for restart safety, simpler operations, and a single canonical state.

### Path-to-name encoding

The upload `filename` is the file's path relative to the watched root, with `/` replaced by `__` (and an escape for literal `__` in source paths if needed). E.g.

```
notes/projects/foo.md      →  notes__projects__foo.md
docs/architecture/v2.md    →  docs__architecture__v2.md
```

This makes `name` a stable proxy for the logical document. The original extension is preserved so Cognee's parser stack picks the right ingestor.

---

## Operations

| Filesystem event                     | Watcher action                                                                                                                                                            |
|--------------------------------------|---------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| `IN_CLOSE_WRITE` on new path         | `GET /api/v1/datasets/{ds}/data?name=<encoded>` → empty → `POST /api/v1/add` (multipart, datasetName, filename) → `POST /api/v1/cognify` for that dataset                  |
| `IN_CLOSE_WRITE` on known path       | `GET /api/v1/datasets/{ds}/data?name=<encoded>` → returns `data_id` → `PATCH /api/v1/update` (data_id, new file) → `POST /api/v1/cognify` for that dataset                |
| `IN_DELETE` / `IN_MOVED_FROM`        | `GET /api/v1/datasets/{ds}/data?name=<encoded>` → for each match → `DELETE /api/v1/datasets/{ds}/data/{data_id}`                                                          |
| `IN_MOVED_TO`                        | Treat as `IN_CLOSE_WRITE` on the new path (rename = delete-from-old + add-at-new is handled by the OS-level events).                                                      |

A small **debounce window** (default 1s) collapses bursty edits — editors that write atomic temp + rename produce several events per save.

A periodic **reconciliation sweep** (default every hour) lists the watched directory and the Cognee dataset, repairs any drift (orphaned Cognee docs whose corresponding file is gone; local files Cognee doesn't know about). This catches inotify gaps under load or after a process restart.

---

## Cognee API surface

Verified against mainline (May 2026). All endpoints under the dataset are gated by `X-Api-Key`.

- `GET    /api/v1/datasets/{dataset_id}/data` — list docs in dataset; the watcher uses `?name=` to filter (server-side filter if supported, otherwise client-side fallback; see [topoteretes/cognee#2624](https://github.com/topoteretes/cognee/issues/2624) for related batch-ingestion context).
- `POST   /api/v1/add` — multipart upload, fields: `data` (file), `datasetName`, optional `filename`. See [topoteretes/cognee#2747](https://github.com/topoteretes/cognee/issues/2747) for known filename-handling caveats in the MCP path.
- `POST   /api/v1/cognify` — JSON, `{"datasets":["<name>"]}`. Triggers chunking + graph extraction.
- `PATCH  /api/v1/update` — JSON + multipart, `{data_id, dataset_id}` + file body. Internally `DELETE + ADD` — the returned `data_id` is fresh.
- `DELETE /api/v1/datasets/{dataset_id}/data/{data_id}` — remove a document and its graph subtree. Related context: [topoteretes/cognee#2097](https://github.com/topoteretes/cognee/issues/2097) (re-ingest after delete).

Auth: API keys via `POST /api/v1/auth/api-keys` (token transport in header `X-Api-Key`). Keep authentication enabled — disabling it requires two flags ([topoteretes/cognee#2808](https://github.com/topoteretes/cognee/issues/2808)). The "remote client → central Cognee" pattern is documented in [topoteretes/cognee#2809](https://github.com/topoteretes/cognee/issues/2809) as the canonical CLI shape.

---

## Configuration

Single environment-variable surface, no config file:

| Variable                   | Purpose                                                                          |
|----------------------------|----------------------------------------------------------------------------------|
| `COGNEE_URL`               | Base URL of the Cognee server (e.g. `https://cognee.example.com`).               |
| `COGNEE_API_KEY`           | API key issued for this watcher's user.                                          |
| `COGNEE_DATASET`           | Dataset name to scope all writes.                                                |
| `WATCH_ROOT`               | Local directory to watch (recursive).                                            |
| `DEBOUNCE_MS`              | Coalesce window for bursty edits (default `1000`).                               |
| `RECONCILE_INTERVAL_SEC`   | Periodic drift-repair sweep (default `3600`, `0` to disable).                    |
| `LOG_LEVEL`                | `debug`, `info`, `warn`, `error` (default `info`).                               |
| `IGNORE_GLOBS`             | Comma-separated globs to skip (defaults exclude common scratch — `.*`, `*.tmp`). |

---

## Error handling

- **Network errors** — exponential backoff (1s, 2s, 4s, … capped at 60s). After the cap, log and continue; reconciliation will pick it up.
- **HTTP 4xx (except 404 on lookup)** — log, do not retry. Auth/permission/validation problems need human attention.
- **HTTP 404 on GET** (no such document) — expected for new-path events; proceed to POST.
- **HTTP 409 / duplicate** — should not happen with stateless lookup, but if it does, log and continue.
- **Cognify errors** — non-fatal; the document is still in Cognee, just not indexed yet. Reconciliation re-triggers cognify on the dataset.

The watcher process **never crashes on a transient error**. It logs and proceeds.

---

## Observability

- Structured JSON logs to stdout: `event`, `path`, `name`, `dataset`, `data_id`, `latency_ms`, `outcome`.
- Optional `/healthz` HTTP endpoint (off by default, enable via `HEALTHZ_PORT`).
- Metric counters (opt-in via `METRICS_PORT`): `files_added`, `files_updated`, `files_deleted`, `lookup_calls`, `cognify_calls`, `errors_total`.

---

## Implementation notes

- **Language:** Python 3.12+, using `watchfiles` for cross-platform inotify, `httpx` for HTTP, `tenacity` for retries. (Alternative: a Bash + `inotifywait` + `curl` + `jq` script — covers the happy path in ~80 lines but loses retries and structured logging.)
- **Single process:** event loop drives both inotify watching and the periodic reconciliation. No queue, no DB.
- **Distribution:** a small Docker image, or a pip-installable CLI (`pipx install cognee-watcher`).
- **Graceful shutdown:** SIGTERM drains in-flight requests, then exits.

---

## Caveats and known limitations

- **PATCH `/update` regenerates `data_id`.** That's fine here — the next event re-queries by name and finds the new id. Cited in `cognee/api/v1/update/update.py`.
- **`cognify` is not free.** Each call may trigger LLM work. The watcher batches by deferring `cognify` to the end of a debounce window (one cognify call per burst, not per file).
- **No filename-based supersede in Cognee.** Discussed upstream but not implemented — the watcher is the workaround.
- **LLM config on Cognee is process-global** ([topoteretes/cognee#2228](https://github.com/topoteretes/cognee/issues/2228)). Multiple watcher tenants share one OpenAI key (or whatever Cognee is configured with). Out of scope here.
- **No streaming for large files.** Multipart upload reads the whole file body. Acceptable for documents; reconsider for large binaries.

---

## Open questions

- **`GET /api/v1/datasets/{id}/data` filename filter** — verify it accepts `?name=` server-side. If not, fall back to listing the dataset (paginated) and filtering client-side. Cost is small while dataset size is moderate; revisit if datasets grow past ~10k docs.
- **Rate-limiting against Cognee** — useful default? Probably `8` concurrent uploads is safe for typical hosts.
- **Path-encoding for filesystems with `__` in real names** — unlikely but should escape (`_` → `_u`, `__` → `__`).
- **Subdirectory ignore semantics** — `.git/`, `node_modules/`, `__pycache__/` should be ignored by default.

---

## References

- Cognee — https://github.com/topoteretes/cognee
- Cognee docs — https://docs.cognee.ai
