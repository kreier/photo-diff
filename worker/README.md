# Cloudflare Worker — Private `details.json` Gateway (Placeholder)

This directory is a placeholder for the future Cloudflare Worker that will serve `out/details.json` behind authentication.

## Why Separate From GitHub Pages?

GitHub Pages for a public repository is always public. `out/details.json` contains:
- Relative library paths
- File sizes and audit statuses
- SHA-256 content digests for mismatched entries

Keeping `details.json` off GitHub Pages ensures `kreier/photo-diff` can remain public safely.

## Planned Architecture

1. **Storage**: Upload `out/details.json` from the `compare.yml` workflow to a private Cloudflare R2 bucket or KV namespace (or download directly from private workflow artifacts when needed).
2. **Auth**: Protect the Worker route with **Cloudflare Access** (email/OIDC login for browser access) or a Bearer token header for CLI access.
3. **Endpoints**:
   - `GET /details.json` — Returns the latest `out/details.json` with `Cache-Control: no-store`.
   - `GET /health` — Optional unauthenticated liveness check returning `{ "ok": true }`.
4. **Configuration**: Store the Worker URL, R2/KV bindings, and API tokens exclusively as Cloudflare Secrets / GitHub Actions Secrets — never commit real URLs or credentials to this repository.
