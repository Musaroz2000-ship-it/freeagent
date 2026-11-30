"""A safe, idempotent scheduled job. Replace the TODO with your work.

Run locally:   python scripts/job.py --dry-run
Then:          python scripts/job.py
"""

from __future__ import annotations

import argparse
import datetime as dt
import sys


def run(dry_run: bool = False) -> int:
    now = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    print(f"[job] start {now}")
    if dry_run:
        print("[job] dry run: no side effects")
        return 0

    # TODO: put your automation here (fetch data, call an API, write a file).
    print("[job] done")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Scheduled job")
    parser.add_argument("--dry-run", action="store_true", help="validate without side effects")
    args = parser.parse_args(argv)
    return run(dry_run=args.dry_run)


if __name__ == "__main__":
    sys.exit(main())
