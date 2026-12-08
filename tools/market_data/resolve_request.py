#!/usr/bin/env python3
"""Resolve the market data placeholders of a Quantra request.

    resolve_request.py REQUEST.json|-  (--offline DIR | --download DIR | --estimate-cost)
                       [--out FILLED.json] [--report REPORT.json] [--post URL]

Reads a normal Quantra JSON request in which some values are placeholders
(`{"$databento": {...}}`, see placeholders.py and README.md), fills them
from the sources and writes the ordinary request (stdout by default).
`--post URL` then sends it to that full Quantra JSON endpoint URL and
prints the response. `--estimate-cost` prints the sources' cost estimate of
all placeholders and downloads nothing.

Sources registered here: `databento` (databento_source.DatabentoSource).
Standard library only, except the Databento live paths (`--download`,
`--estimate-cost`), which need the `databento` package and the
DATABENTO_API_KEY environment variable.
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import placeholders  # noqa: E402
from databento_source import DatabentoSource  # noqa: E402


def make_sources(args) -> dict:
    if args.offline:
        return {"databento": DatabentoSource.offline(args.offline)}
    if args.download:
        return {"databento": DatabentoSource.download(args.download)}
    # --estimate-cost: the download source, asked only for costs
    return {"databento": DatabentoSource.download(None)}


def post(url: str, request: dict, timeout: float = 120.0):
    body = json.dumps(request).encode("utf-8")
    req = urllib.request.Request(url, data=body, method="POST",
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read().decode("utf-8")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Fill the market data placeholders of a Quantra request.")
    p.add_argument("request", help="request JSON file, or - for stdin")
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--offline", metavar="DIR", help="read saved Databento responses from DIR")
    mode.add_argument("--download", metavar="DIR",
                      help="query Databento (DATABENTO_API_KEY) and save the responses in DIR")
    mode.add_argument("--estimate-cost", action="store_true",
                      help="print the cost estimate of all placeholders; download nothing")
    p.add_argument("--out", help="write the filled request here (default: stdout)")
    p.add_argument("--report", help="write the placeholder report (JSON) here")
    p.add_argument("--post", metavar="URL",
                   help="POST the filled request to this full endpoint URL and print the response")
    args = p.parse_args(argv)

    try:
        text = sys.stdin.read() if args.request == "-" else Path(args.request).read_text()
        request = json.loads(text)
    except (OSError, json.JSONDecodeError) as e:
        print(f"error [BadInput]: cannot read the request: {e}", file=sys.stderr)
        return 2

    sources = make_sources(args)
    try:
        if args.estimate_cost:
            cost = placeholders.estimate_request_cost(request, sources)
            for row in cost["placeholders"]:
                usd = "n/a" if row["usd"] is None else f"USD {row['usd']:.6f}"
                note = "" if row.get("counted", True) else " (same query as above, not counted)"
                print(f"{row['path']}: {row['source']} {row['key']}: {usd}{note}")
            print(f"total: USD {cost['total']:.6f}")
            return 0
        resolved = placeholders.resolve_request(request, sources)
    except placeholders.PlaceholderError as e:
        print(f"error [{e.reason}]: {e}", file=sys.stderr)
        return 2

    out = json.dumps(resolved.request, indent=2) + "\n"
    if args.out:
        Path(args.out).write_text(out)
    elif not args.post:
        sys.stdout.write(out)
    if args.report:
        Path(args.report).write_text(json.dumps(resolved.report, indent=2) + "\n")
    for row in resolved.report["placeholders"]:
        f, v = row.get("filled", {}), row.get("vendor", {})
        print(f"{row['path']}: {row['source']} {v.get('session_date', '')} "
              f"{f.get('months_priced', '?')}/{len(f.get('months', []))} months settled",
              file=sys.stderr)

    if args.post:
        status, body = post(args.post, resolved.request)
        print(f"HTTP {status}", file=sys.stderr)
        sys.stdout.write(body if body.endswith("\n") else body + "\n")
        return 0 if status < 400 else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
