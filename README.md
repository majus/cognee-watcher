# cognee-watcher

A small, stateless daemon that mirrors a local directory into a remote [Cognee](https://github.com/topoteretes/cognee) instance for RAG indexing. Drop a file in the watched folder; the watcher pushes it to Cognee; queries against Cognee's MCP / search endpoints surface the content within seconds.

Designed as the connective tissue between any process with a local filesystem and a centrally-hosted Cognee server, with strict per-tenant isolation via Cognee datasets.

See [DESIGN.md](DESIGN.md) for the architecture and rationale.

## Quick start

```bash
pip install -e .
cp .env.example .env  # fill in COGNEE_URL, COGNEE_API_KEY, COGNEE_DATASET, WATCH_ROOT
cognee-watcher
```

Or via Docker:

```bash
docker build -t cognee-watcher .
docker run --rm \
  -e COGNEE_URL=https://cognee.example.com \
  -e COGNEE_API_KEY=$KEY \
  -e COGNEE_DATASET=my-dataset \
  -v /path/to/knowledge:/data \
  cognee-watcher
```

## Configuration

All configuration is via environment variables — see [.env.example](.env.example) for the full list with defaults.

| Variable | Required | Purpose |
|---|---|---|
| `COGNEE_URL` | yes | Base URL of the Cognee server |
| `COGNEE_API_KEY` | yes | API key for the watcher's user |
| `COGNEE_DATASET` | yes | Dataset name to scope all writes |
| `WATCH_ROOT` | yes | Local directory to watch (recursive) |
| `DEBOUNCE_MS` | no | Coalesce window for bursty edits (default `1000`) |
| `RECONCILE_INTERVAL_SEC` | no | Periodic drift-repair sweep (default `3600`, `0` to disable) |
| `LOG_LEVEL` | no | `debug`/`info`/`warn`/`error` (default `info`) |
| `IGNORE_GLOBS` | no | Comma-separated globs to skip |

## Development

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
pytest
```

## License

MIT.
