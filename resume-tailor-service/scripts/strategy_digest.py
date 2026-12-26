#!/usr/bin/env python3
"""Fetch `/api/pipeline/strategy` from Job Machine and write a daily markdown digest.

    source ~/.jm-remote && .venv/bin/python scripts/strategy_digest.py --days 14
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import httpx

SERVICE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SERVICE))

from app import service_url  # noqa: E402
from app.pipeline import strategy  # noqa: E402

DEFAULT_OUT = SERVICE.parent / "logs" / "strategy-digest-latest.md"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Write the Job Machine strategy and unblock digest.")
    parser.add_argument("--days", type=int, default=14, help="Lookback window in days (0 = all time).")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT, help="Markdown output path.")
    parser.add_argument("--stdout", action="store_true", help="Also print the digest to stdout.")
    args = parser.parse_args(argv)

    base = service_url.api_base()
    headers = service_url.api_headers()
    with httpx.Client(base_url=base, headers=headers, timeout=60.0) as client:
        resp = client.get("/api/pipeline/strategy", params={"days": args.days})
        resp.raise_for_status()
        report = resp.json()

    md = strategy.render_markdown(report)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(md, encoding="utf-8")
    if args.stdout:
        print(md)
    else:
        t = report["totals"]
        print(
            f"wrote {args.out} "
            f"(ready_qf={t['ready_quick_fill']} ready_manual={t['ready_manual_ats']} "
            f"applying={t['applying_waiting']} outreach={t['outreach_awaiting_approval']})"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
