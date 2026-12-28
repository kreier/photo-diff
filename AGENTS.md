# AGENTS.md — `kreier/photo-diff`

Guidelines for human and AI contributors working in this repository, and for the two downstream services that implement its API contract.

## Purpose & Boundaries

`kreier/photo-diff` is the **single source of truth** for comparing two photo library indexes:

- **`kreier/bilder`** — Local Python/Docker service running on a Synology DS216+II backed by SQLite (~112,000+ entries).
- **`kreier/photo-gc`** — Firebase / Google Cloud JavaScript service backed by Firestore.

This repository must remain **safe to be public**:
- Never commit secrets, API tokens, real endpoint URLs, Cloudflare Worker URLs, or personal photo filenames/paths.
- Only synthetic data is allowed in `tests/fixtures/`.
- `out/details.json` may contain relative library paths and SHA-256 digests and must **never** be committed to git or deployed to GitHub Pages.

## Repository Layout

```text
photo-diff/
├── spec/
│   ├── openapi.yaml           # OpenAPI 3.1 contract for GET /api/v1/index
│   └── index.schema.json      # JSON Schema (Draft 2020-12), schema_version: "1.0"
├── src/
│   └── compare.py             # Summary-first comparator -> out/status.json + out/details.json
├── tests/
│   ├── fixtures/              # Synthetic valid summary & full payloads
│   └── validate_endpoint.py   # Validates a local JSON file or live URL against spec/index.schema.json
├── site/
│   ├── index.html             # Public dark-mode overview reading ./status.json
│   └── details.html           # Auth-gated details placeholder UI
├── worker/
│   └── README.md              # Design notes for future Cloudflare Worker serving details.json
├── .github/workflows/
│   └── compare.yml            # Daily + manual run, fixture validation, Pages deploy (status.json only)
├── .env.example               # Environment variable placeholders
└── requirements.txt           # Minimal Python dependencies
```

## How `bilder` and `photo-gc` Consume `spec/`

Both repositories should treat `spec/index.schema.json` and `spec/openapi.yaml` as upstream contracts:

1. **Fetch the schema** in CI or local tests (pinned to a commit SHA or tag when stabilizing):
   ```bash
   curl -fsSL https://raw.githubusercontent.com/kreier/photo-diff/main/spec/index.schema.json -o index.schema.json
   ```
2. **Validate endpoint output** against the schema:
   - Python (`kreier/bilder`): run `tests/validate_endpoint.py` or use `jsonschema` (`Draft202012Validator`).
   - Node.js (`kreier/photo-gc`): use `ajv` (`ajv/dist/2020`) with `ajv-formats`.
3. **Implement all query modes** on `GET /api/v1/index`:
   - `?summary=true` — Cheap aggregate counts (`total_files`, `total_bytes`), optional `by_status` breakdown, and optional `digest_sha256`. Must **not** scan every Firestore document if cached/aggregated metadata is available.
   - `?since=<ISO8601>` — Delta query returning entries with `updated_at >= since`.
   - `?cursor=<token>&limit=<n>` — Paginated full or delta fetch to stay within Firestore free-tier read quotas and DS216+II memory limits.
4. **Follow path & hash conventions**:
   - `path`: POSIX relative path from the library root, UTF-8 NFC normalized, no leading `/`, no `..` segments.
   - `sha256`: optional lowercase 64-character hex string (or `null` if not yet computed).
   - `status`: one of `active`, `quarantined`, `deleted`, `missing`.
   - Timestamps: ISO 8601 UTC (`YYYY-MM-DDTHH:MM:SSZ`).

## Comparator Conventions (`src/compare.py`)

- Always query `?summary=true` on both APIs first and validate payloads against `spec/index.schema.json` before diffing.
- Skip full/delta fetches when summaries match (matching `digest_sha256` when both provide one, or matching `total_files`, `total_bytes`, and `by_status` breakdown).
- Support `--dry-run` (defaults to local synthetic fixtures) for credential-free verification.
- When mismatched, fetch delta (`?since=`) if `--since` is provided or a previous state timestamp is available; otherwise paginate through the full index using `next_cursor`.
- Write `out/status.json` with **aggregate statistics only** (zero filenames, zero paths, zero hashes, zero URLs).
- Write `out/details.json` with per-entry diffs (`missing_in_photo_gc`, `extra_in_photo_gc`, `hash_mismatches`, `status_drift`, `size_mismatches`) strictly for auth-gated consumption.

## Local Checks

```bash
pip install -r requirements.txt
python tests/validate_endpoint.py tests/fixtures/sample_summary.json
python tests/validate_endpoint.py tests/fixtures/sample_index.json
python src/compare.py --dry-run
```
