#!/usr/bin/env python3
"""Validate a local JSON file or live index API endpoint against spec/index.schema.json."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator, FormatChecker

DEFAULT_SCHEMA_PATH = Path(__file__).resolve().parent.parent / "spec" / "index.schema.json"


def load_schema(schema_path: Path) -> dict[str, Any]:
    with schema_path.open("r", encoding="utf-8") as fh:
        schema = json.load(fh)
    Draft202012Validator.check_schema(schema)
    return schema


def load_payload(target: str, token: str | None, timeout: int) -> tuple[dict[str, Any], str]:
    if target.startswith(("http://", "https://")):
        import requests

        headers = {"Accept": "application/json"}
        if token:
            headers["Authorization"] = f"Bearer {token}"

        response = requests.get(target, headers=headers, timeout=timeout)
        response.raise_for_status()
        return response.json(), target

    path = Path(target)
    with path.open("r", encoding="utf-8") as fh:
        return json.load(fh), str(path)


def validate_payload(payload: Any, schema: dict[str, Any]) -> list[str]:
    validator = Draft202012Validator(schema, format_checker=FormatChecker())
    errors = sorted(validator.iter_errors(payload), key=lambda err: list(err.path))
    formatted: list[str] = []
    for err in errors:
        location = ".".join(str(part) for part in err.path) or "<root>"
        formatted.append(f"  - {location}: {err.message}")
    return formatted


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Validate a local JSON file or live API URL against spec/index.schema.json."
    )
    parser.add_argument(
        "target",
        help="Path to a local JSON file or full http(s) URL to validate.",
    )
    parser.add_argument(
        "--schema",
        type=Path,
        default=DEFAULT_SCHEMA_PATH,
        help=f"Path to JSON Schema file (default: {DEFAULT_SCHEMA_PATH}).",
    )
    parser.add_argument(
        "--token",
        default=None,
        help="Optional Bearer token when validating a live HTTP endpoint.",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=30,
        help="HTTP request timeout in seconds (default: 30).",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        schema = load_schema(args.schema)
        payload, label = load_payload(args.target, args.token, args.timeout)
    except Exception as exc:  # noqa: BLE001
        print(f"ERROR: Failed to load schema or payload: {exc}", file=sys.stderr)
        return 2

    errors = validate_payload(payload, schema)
    if errors:
        print(f"INVALID: {label} failed validation against {args.schema}:", file=sys.stderr)
        for line in errors:
            print(line, file=sys.stderr)
        return 1

    mode = payload.get("mode", "unknown") if isinstance(payload, dict) else "unknown"
    source = payload.get("source", "unknown") if isinstance(payload, dict) else "unknown"
    print(f"VALID: {label} (source={source}, mode={mode}, schema_version={payload.get('schema_version')})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
