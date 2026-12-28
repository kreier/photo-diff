#!/usr/bin/env python3
"""Compare kreier/bilder and kreier/photo-gc photo library indexes.

Fetches `?summary=true` from both APIs first and only paginates through full or
delta (`?since=`) entry lists when summaries diverge or `--force-full` is set.

Outputs:
  - out/status.json  : Public aggregate statistics ONLY (zero filenames/paths).
  - out/details.json : Full entry-level diff for an auth-gated private view.
"""

from __future__ import annotations

import argparse
import json
import os
import posixpath
import sys
import time
import unicodedata
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

STATUSES = ("active", "quarantined", "deleted", "missing")
SCHEMA_VERSION = "1.0"
MAX_RETRIES = 3


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def normalize_path(raw_path: str) -> str:
    normalized = unicodedata.normalize("NFC", raw_path).replace("\\", "/")
    normalized = normalized.lstrip("/")
    while normalized.startswith("./"):
        normalized = normalized[2:]
    return posixpath.normpath(normalized)


def build_index_url(base_url: str, params: dict[str, Any]) -> str:
    base = base_url.rstrip("/")
    if not base.endswith("/api/v1/index"):
        base = f"{base}/api/v1/index"
    clean_params = {k: v for k, v in params.items() if v is not None}
    if not clean_params:
        return base
    return f"{base}?{urlencode(clean_params)}"


def request_json(
    url: str,
    token: str | None,
    timeout: int,
) -> dict[str, Any]:
    import requests

    headers = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"

    for attempt in range(1, MAX_RETRIES + 1):
        response = requests.get(url, headers=headers, timeout=timeout)
        if response.status_code == 429 and attempt < MAX_RETRIES:
            retry_after_raw = response.headers.get("Retry-After", "5")
            try:
                wait_seconds = max(1, min(120, int(retry_after_raw)))
            except ValueError:
                wait_seconds = 5 * attempt
            print(
                f"WARN: HTTP 429 from API; retrying in {wait_seconds}s (attempt {attempt}/{MAX_RETRIES})",
                file=sys.stderr,
            )
            time.sleep(wait_seconds)
            continue

        if response.status_code == 401:
            raise RuntimeError("HTTP 401 Unauthorized — check API Bearer token secret.")
        response.raise_for_status()
        data = response.json()
        if not isinstance(data, dict):
            raise RuntimeError("Expected JSON object response from index API.")
        return data

    raise RuntimeError("Exhausted retries after repeated HTTP 429 responses.")


def empty_by_status() -> dict[str, dict[str, int]]:
    return {status: {"count": 0, "size_bytes": 0} for status in STATUSES}


def compute_summary_from_entries(entries: list[dict[str, Any]]) -> dict[str, Any]:
    by_status = empty_by_status()
    total_size = 0
    hashed_entries = 0
    last_modified: str | None = None

    for entry in entries:
        status = str(entry.get("status", "active"))
        if status not in by_status:
            by_status[status] = {"count": 0, "size_bytes": 0}
        size = int(entry.get("size_bytes", 0))
        by_status[status]["count"] += 1
        by_status[status]["size_bytes"] += size
        total_size += size
        if entry.get("sha256"):
            hashed_entries += 1
        updated_at = entry.get("updated_at")
        if isinstance(updated_at, str) and (last_modified is None or updated_at > last_modified):
            last_modified = updated_at

    return {
        "total_entries": len(entries),
        "total_size_bytes": total_size,
        "hashed_entries": hashed_entries,
        "last_modified": last_modified,
        "fingerprint": None,
        "by_status": by_status,
    }


def summaries_match(left: dict[str, Any], right: dict[str, Any]) -> bool:
    left_fp = left.get("fingerprint")
    right_fp = right.get("fingerprint")
    if left_fp and right_fp:
        return left_fp == right_fp

    if left.get("total_entries") != right.get("total_entries"):
        return False
    if left.get("total_size_bytes") != right.get("total_size_bytes"):
        return False

    left_status = left.get("by_status", {})
    right_status = right.get("by_status", {})
    for status in STATUSES:
        lb = left_status.get(status, {"count": 0, "size_bytes": 0})
        rb = right_status.get(status, {"count": 0, "size_bytes": 0})
        if lb.get("count") != rb.get("count") or lb.get("size_bytes") != rb.get("size_bytes"):
            return False
    return True


def fetch_summary(base_url: str, token: str | None, timeout: int) -> dict[str, Any]:
    url = build_index_url(base_url, {"summary": "true"})
    payload = request_json(url, token, timeout)
    summary = payload.get("summary")
    if not isinstance(summary, dict):
        raise RuntimeError(f"Summary payload missing 'summary' object (mode={payload.get('mode')}).")
    return summary


def fetch_entries(
    base_url: str,
    token: str | None,
    *,
    since: str | None,
    limit: int,
    max_pages: int,
    timeout: int,
) -> tuple[list[dict[str, Any]], int]:
    entries: list[dict[str, Any]] = []
    cursor: str | None = None
    pages = 0

    while True:
        pages += 1
        if pages > max_pages:
            raise RuntimeError(f"Exceeded --max-pages={max_pages} while paginating index API.")

        url = build_index_url(
            base_url,
            {
                "since": since,
                "cursor": cursor,
                "limit": limit,
            },
        )
        payload = request_json(url, token, timeout)
        page_entries = payload.get("entries")
        if not isinstance(page_entries, list):
            raise RuntimeError(f"Index payload missing 'entries' array (mode={payload.get('mode')}).")
        entries.extend(page_entries)

        pagination = payload.get("pagination") or {}
        has_more = bool(pagination.get("has_more"))
        next_cursor = pagination.get("next_cursor")
        if not has_more or not next_cursor:
            break
        if next_cursor == cursor:
            raise RuntimeError("Pagination cursor did not advance; aborting to avoid infinite loop.")
        cursor = next_cursor

    return entries, pages


def index_by_path(entries: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    indexed: dict[str, dict[str, Any]] = {}
    for raw in entries:
        path = normalize_path(str(raw["path"]))
        sha = raw.get("sha256")
        indexed[path] = {
            "path": path,
            "size_bytes": int(raw.get("size_bytes", 0)),
            "sha256": sha.lower() if isinstance(sha, str) and sha else None,
            "status": str(raw.get("status", "active")),
            "updated_at": raw.get("updated_at"),
            "original_path": raw.get("original_path"),
            "status_reason": raw.get("status_reason"),
        }
    return indexed


def count_duplicate_hashes(indexed: dict[str, dict[str, Any]]) -> int:
    counts = Counter(
        item["sha256"] for item in indexed.values() if item.get("sha256")
    )
    return sum(1 for total in counts.values() if total > 1)


def diff_indexes(
    bilder_entries: list[dict[str, Any]],
    photo_gc_entries: list[dict[str, Any]],
) -> dict[str, Any]:
    left = index_by_path(bilder_entries)
    right = index_by_path(photo_gc_entries)

    left_paths = set(left)
    right_paths = set(right)
    common_paths = sorted(left_paths & right_paths)

    missing_in_photo_gc = [left[p] for p in sorted(left_paths - right_paths)]
    extra_in_photo_gc = [right[p] for p in sorted(right_paths - left_paths)]

    size_mismatches: list[dict[str, Any]] = []
    hash_mismatches: list[dict[str, Any]] = []
    status_drift: list[dict[str, Any]] = []

    for path in common_paths:
        l_item = left[path]
        r_item = right[path]

        if l_item["size_bytes"] != r_item["size_bytes"]:
            size_mismatches.append(
                {
                    "path": path,
                    "bilder_size_bytes": l_item["size_bytes"],
                    "photo_gc_size_bytes": r_item["size_bytes"],
                }
            )

        if l_item["sha256"] and r_item["sha256"] and l_item["sha256"] != r_item["sha256"]:
            hash_mismatches.append(
                {
                    "path": path,
                    "bilder_sha256": l_item["sha256"],
                    "photo_gc_sha256": r_item["sha256"],
                }
            )

        if l_item["status"] != r_item["status"]:
            status_drift.append(
                {
                    "path": path,
                    "bilder_status": l_item["status"],
                    "photo_gc_status": r_item["status"],
                    "bilder_reason": l_item.get("status_reason"),
                    "photo_gc_reason": r_item.get("status_reason"),
                }
            )

    return {
        "missing_in_photo_gc": missing_in_photo_gc,
        "extra_in_photo_gc": extra_in_photo_gc,
        "size_mismatches": size_mismatches,
        "hash_mismatches": hash_mismatches,
        "status_drift": status_drift,
        "bilder_duplicate_sha256_groups": count_duplicate_hashes(left),
        "photo_gc_duplicate_sha256_groups": count_duplicate_hashes(right),
    }


def load_local_payload(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as fh:
        return json.load(fh)


def write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2)
        fh.write("\n")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Compare kreier/bilder and kreier/photo-gc indexes and write status/details JSON."
    )
    parser.add_argument("--out-dir", type=Path, default=Path("out"), help="Output directory (default: out).")
    parser.add_argument("--since", default=None, help="Optional ISO 8601 UTC timestamp for delta fetch.")
    parser.add_argument("--force-full", action="store_true", help="Skip summary fast-path and fetch entries.")
    parser.add_argument("--limit", type=int, default=5000, help="Page size for paginated index fetches.")
    parser.add_argument("--max-pages", type=int, default=200, help="Safety cap on pages fetched per source.")
    parser.add_argument("--timeout", type=int, default=60, help="HTTP request timeout in seconds.")
    parser.add_argument("--bilder-file", type=Path, default=None, help="Use a local JSON file for bilder (dry run).")
    parser.add_argument(
        "--photo-gc-file", type=Path, default=None, help="Use a local JSON file for photo-gc (dry run)."
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    try:
        from dotenv import load_dotenv

        load_dotenv()
    except ImportError:
        pass

    args = parse_args(argv)
    generated_at = utc_now_iso()
    use_local = args.bilder_file is not None or args.photo_gc_file is not None

    if use_local and not (args.bilder_file and args.photo_gc_file):
        print("ERROR: Provide both --bilder-file and --photo-gc-file for local mode.", file=sys.stderr)
        return 2

    fetch_mode = "summary_only"
    bilder_pages = 0
    photo_gc_pages = 0
    details_diff: dict[str, Any] | None = None

    if use_local:
        bilder_payload = load_local_payload(args.bilder_file)
        photo_gc_payload = load_local_payload(args.photo_gc_file)

        if bilder_payload.get("mode") == "full" and photo_gc_payload.get("mode") == "full":
            fetch_mode = "local_full"
            bilder_entries = bilder_payload.get("entries", [])
            photo_gc_entries = photo_gc_payload.get("entries", [])
            bilder_summary = compute_summary_from_entries(bilder_entries)
            photo_gc_summary = compute_summary_from_entries(photo_gc_entries)
            details_diff = diff_indexes(bilder_entries, photo_gc_entries)
        else:
            fetch_mode = "local_summary"
            bilder_summary = bilder_payload.get("summary") or compute_summary_from_entries(
                bilder_payload.get("entries", [])
            )
            photo_gc_summary = photo_gc_payload.get("summary") or compute_summary_from_entries(
                photo_gc_payload.get("entries", [])
            )
    else:
        bilder_url = os.environ.get("BILDER_API_URL", "").strip()
        bilder_token = os.environ.get("BILDER_API_TOKEN", "").strip() or None
        photo_gc_url = os.environ.get("PHOTO_GC_API_URL", "").strip()
        photo_gc_token = os.environ.get("PHOTO_GC_API_TOKEN", "").strip() or None

        missing_vars = [
            name
            for name, value in (
                ("BILDER_API_URL", bilder_url),
                ("PHOTO_GC_API_URL", photo_gc_url),
            )
            if not value
        ]
        if missing_vars:
            print(
                f"ERROR: Missing required environment variable(s): {', '.join(missing_vars)}",
                file=sys.stderr,
            )
            return 2

        bilder_summary = fetch_summary(bilder_url, bilder_token, args.timeout)
        photo_gc_summary = fetch_summary(photo_gc_url, photo_gc_token, args.timeout)

        matched = summaries_match(bilder_summary, photo_gc_summary)
        if not matched or args.force_full or args.since:
            fetch_mode = "delta" if args.since else "full"
            bilder_entries, bilder_pages = fetch_entries(
                bilder_url,
                bilder_token,
                since=args.since,
                limit=args.limit,
                max_pages=args.max_pages,
                timeout=args.timeout,
            )
            photo_gc_entries, photo_gc_pages = fetch_entries(
                photo_gc_url,
                photo_gc_token,
                since=args.since,
                limit=args.limit,
                max_pages=args.max_pages,
                timeout=args.timeout,
            )
            details_diff = diff_indexes(bilder_entries, photo_gc_entries)

    diff_counts = {
        "missing_in_photo_gc": 0,
        "extra_in_photo_gc": 0,
        "size_mismatches": 0,
        "hash_mismatches": 0,
        "status_drift": 0,
        "bilder_duplicate_sha256_groups": 0,
        "photo_gc_duplicate_sha256_groups": 0,
    }
    if details_diff is not None:
        diff_counts = {
            "missing_in_photo_gc": len(details_diff["missing_in_photo_gc"]),
            "extra_in_photo_gc": len(details_diff["extra_in_photo_gc"]),
            "size_mismatches": len(details_diff["size_mismatches"]),
            "hash_mismatches": len(details_diff["hash_mismatches"]),
            "status_drift": len(details_diff["status_drift"]),
            "bilder_duplicate_sha256_groups": details_diff["bilder_duplicate_sha256_groups"],
            "photo_gc_duplicate_sha256_groups": details_diff["photo_gc_duplicate_sha256_groups"],
        }
        in_sync = (
            diff_counts["missing_in_photo_gc"] == 0
            and diff_counts["extra_in_photo_gc"] == 0
            and diff_counts["size_mismatches"] == 0
            and diff_counts["hash_mismatches"] == 0
            and diff_counts["status_drift"] == 0
        )
    else:
        in_sync = summaries_match(bilder_summary, photo_gc_summary)

    # Public aggregate status ONLY — zero filenames, paths, hashes, or URLs.
    status_payload: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "generated_at": generated_at,
        "fetch_mode": fetch_mode,
        "since": args.since,
        "in_sync": in_sync,
        "sources": {
            "bilder": {
                "total_entries": bilder_summary.get("total_entries", 0),
                "total_size_bytes": bilder_summary.get("total_size_bytes", 0),
                "hashed_entries": bilder_summary.get("hashed_entries"),
                "last_modified": bilder_summary.get("last_modified"),
                "by_status": bilder_summary.get("by_status", empty_by_status()),
                "pages_fetched": bilder_pages,
            },
            "photo_gc": {
                "total_entries": photo_gc_summary.get("total_entries", 0),
                "total_size_bytes": photo_gc_summary.get("total_size_bytes", 0),
                "hashed_entries": photo_gc_summary.get("hashed_entries"),
                "last_modified": photo_gc_summary.get("last_modified"),
                "by_status": photo_gc_summary.get("by_status", empty_by_status()),
                "pages_fetched": photo_gc_pages,
            },
        },
        "delta": {
            "entry_count_diff": int(bilder_summary.get("total_entries", 0))
            - int(photo_gc_summary.get("total_entries", 0)),
            "size_bytes_diff": int(bilder_summary.get("total_size_bytes", 0))
            - int(photo_gc_summary.get("total_size_bytes", 0)),
        },
        "diff_counts": diff_counts,
    }

    # Private detailed diff — NEVER commit or publish to GitHub Pages.
    details_payload: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "generated_at": generated_at,
        "fetch_mode": fetch_mode,
        "since": args.since,
        "in_sync": in_sync,
        "diff_counts": diff_counts,
        "missing_in_photo_gc": details_diff["missing_in_photo_gc"] if details_diff else [],
        "extra_in_photo_gc": details_diff["extra_in_photo_gc"] if details_diff else [],
        "size_mismatches": details_diff["size_mismatches"] if details_diff else [],
        "hash_mismatches": details_diff["hash_mismatches"] if details_diff else [],
        "status_drift": details_diff["status_drift"] if details_diff else [],
    }

    status_path = args.out_dir / "status.json"
    details_path = args.out_dir / "details.json"
    write_json(status_path, status_payload)
    write_json(details_path, details_payload)

    print(
        f"Wrote {status_path} and {details_path} "
        f"(mode={fetch_mode}, in_sync={in_sync})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
