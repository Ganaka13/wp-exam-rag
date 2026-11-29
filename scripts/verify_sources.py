#!/usr/bin/env python
"""Write reports/source_inventory.csv (optionally with live HTTP checks).

    python scripts/verify_sources.py --network
"""

from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from wpxr.config import get_settings  # noqa: E402
from wpxr.scripts_verify import verify_registry  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--network", action="store_true", help="perform live HTTP checks")
    parser.add_argument("--timeout", type=float, default=20.0)
    parser.add_argument("--out", default="reports/source_inventory.csv")
    args = parser.parse_args()

    settings = get_settings()
    rows = verify_registry(settings, network=args.network, timeout=args.timeout)
    out = Path(args.out)
    if not out.is_absolute():
        out = ROOT / out
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(rows[0]) if rows else ["source_id"])
        writer.writeheader()
        writer.writerows(rows)
    failed = [r for r in rows if r.get("live_ok") is False]
    print(f"wrote {out} ({len(rows)} rows, {len(failed)} live check failures)")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
