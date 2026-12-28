# photo-diff

Spec-first API contract, comparator tool, and status dashboard for keeping two photo library indexes in sync:

- **`kreier/bilder`** — Local Python/Docker service on a Synology DS216+II (SQLite, ~112,000+ entries)
- **`kreier/photo-gc`** — Firebase / Google Cloud JavaScript service (Firestore)

This repository is designed to stay **public**: it defines the shared API schema, validates responses with synthetic fixtures, runs a summary-first diff, and publishes aggregate-only statistics to GitHub Pages.

## Architecture

```mermaid
flowchart LR
    subgraph Sources["Indexed Photo Libraries"]
        B["kreier/bilder\nSynology DS216+II (SQLite)"]
        P["kreier/photo-gc\nFirebase / Firestore"]
    end

    subgraph Diff["kreier/photo-diff (GitHub Actions)"]
        C["src/compare.py\nSummary-first comparator"]
        S["spec/\nOpenAPI 3.1 + JSON Schema"]
        V["tests/validate_endpoint.py"]
    end

    subgraph Outputs["Outputs"]
        PUB["out/status.json\nAggregate stats only"]
        PRIV["out/details.json\nEntry-level diff (private)"]
    end

    subgraph Views["Dashboards"]
        GHP["GitHub Pages\nsite/index.html (public)"]
        CFW["Cloudflare Worker\nAuth-gated details (planned)"]
    end

    S -. defines contract .-> B
    S -. defines contract .-> P
    V -. validates .-> S
    B -- "GET /api/v1/index\n(Bearer token)" --> C
    P -- "GET /api/v1/index\n(Bearer token)" --> C
    C --> PUB
    C --> PRIV
    PUB --> GHP
    PRIV -. future upload .-> CFW
```

## API Contract (`spec/`)

`photo-diff` is the single source of truth for the index API:

- [`spec/openapi.yaml`](spec/openapi.yaml) — OpenAPI 3.1 specification for `GET /api/v1/index` (Bearer auth, `?summary=true`, `?since=`, `?cursor=`, `?limit=`, `200`/`401`/`429`).
- [`spec/index.schema.json`](spec/index.schema.json) — JSON Schema (Draft 2020-12) for both `summary` and `full` payloads (`schema_version: "1.0"`).

Entry status model (audit-friendly):
- `active` — Present in the library and healthy.
- `quarantined` — Flagged or isolated (e.g., duplicate or pending review).
- `deleted` — Intentionally deleted (retained for audit / reappearance tracking).
- `missing` — Expected in index but missing on disk or storage.

Optional `sha256` fingerprints allow tracking reappearing duplicates across both systems.

## Secret Storage

| Secret / Variable | Where Stored | Used By | Purpose |
| --- | --- | --- | --- |
| `BILDER_API_URL` | GitHub Actions Secrets / local `.env` | `src/compare.py` | Base URL for `kreier/bilder` API |
| `BILDER_API_TOKEN` | GitHub Actions Secrets / local `.env` | `src/compare.py` | Bearer token for `kreier/bilder` |
| `PHOTO_GC_API_URL` | GitHub Actions Secrets / local `.env` | `src/compare.py` | Base URL for `kreier/photo-gc` API |
| `PHOTO_GC_API_TOKEN` | GitHub Actions Secrets / local `.env` | `src/compare.py` | Bearer token for `kreier/photo-gc` |
| `DETAILS_WORKER_URL` | Future Cloudflare config | `worker/` | Auth-gated endpoint serving `out/details.json` |

Never commit `.env`, real URLs, tokens, or `out/details.json`.

## Quickstart

1. **Install dependencies**

   ```bash
   python3 -m venv .venv
   source .venv/bin/activate
   pip install -r requirements.txt
   ```

2. **Validate the synthetic fixtures against the schema**

   ```bash
   python tests/validate_endpoint.py tests/fixtures/sample_summary.json
   python tests/validate_endpoint.py tests/fixtures/sample_index.json
   ```

3. **Validate a live endpoint**

   ```bash
   python tests/validate_endpoint.py \
     "https://bilder.example.invalid/api/v1/index?summary=true" \
     --token "$BILDER_API_TOKEN"
   ```

4. **Run the comparator locally**

   ```bash
   cp .env.example .env
   # Fill in your real URLs and tokens in .env (gitignored)
   python src/compare.py
   ```

   Outputs:
   - `out/status.json` — Public aggregate stats (safe for GitHub Pages)
   - `out/details.json` — Full entry-level diff (private; never commit or publish)

5. **Dry-run with local fixtures (no live APIs required)**

   ```bash
   python src/compare.py --dry-run
   ```

   You can also pass explicit local files:

   ```bash
   python src/compare.py --dry-run \
     --bilder-file tests/fixtures/sample_index.json \
     --photo-gc-file tests/fixtures/sample_index.json
   ```

## Private Details View

See [`worker/README.md`](worker/README.md) and [`site/details.html`](site/details.html) for how an auth-gated Cloudflare Worker can serve `out/details.json` without exposing filenames or paths publicly.

## License

See [`LICENSE`](LICENSE).
