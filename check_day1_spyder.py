"""Run this file with Spyder's F5 to print the Day 1 data report."""

from __future__ import annotations

import os
import sys
from pathlib import Path


PROJECT_DIR = Path(__file__).resolve().parent
DATABASE_FILE = PROJECT_DIR / "instance" / "funding_prediction_day1.sqlite3"

os.chdir(PROJECT_DIR)
sys.path.insert(0, str(PROJECT_DIR))
DATABASE_FILE.parent.mkdir(parents=True, exist_ok=True)
os.environ["DATABASE_URL"] = f"sqlite:///{DATABASE_FILE.as_posix()}"

from funding_prediction.ingest import check_data_integrity  # noqa: E402


print(f"Project: {PROJECT_DIR}")
print(f"Database: {DATABASE_FILE}")
print("Day 1 data integrity report")
report = check_data_integrity(emit_json=False)
totals = report["totals"]
print(
    "Totals: "
    f"active_symbols={totals['tracked_symbols']}, "
    f"registered_symbols={totals['tracked_symbols_total_including_inactive']}, "
    f"spot_klines={totals['spot_klines']:,}, "
    f"futures_klines={totals['futures_klines']:,}, "
    f"funding_history={totals['funding_history']:,}"
)
print("\nSymbol       Spot   Futures  Aligned  Funding  Gaps(S/F)  6 months(S/F)")
issues = []
for row in report["symbols"]:
    spot, futures = row["spot"], row["futures"]
    spot_covers = spot["covers_requested_six_month_window"]
    futures_covers = futures["covers_requested_six_month_window"]
    print(
        f"{row['symbol']:<12} {spot['count']:>5} {futures['count']:>9} "
        f"{row['aligned_candles']:>8} {row['funding']['count']:>8} "
        f"{spot['missing_hour_slots']:>4}/{futures['missing_hour_slots']:<4} "
        f"{str(spot_covers):>5}/{str(futures_covers):<5}"
    )
    if (spot["missing_hour_slots"] or futures["missing_hour_slots"]
            or row["spot_only_candles"] or row["futures_only_candles"]
            or not spot_covers or not futures_covers):
        issues.append(row)

print("\nCoverage/alignment notes:")
if not issues:
    print("No gaps or Spot/Futures alignment issues found.")
else:
    for row in issues:
        spot, futures = row["spot"], row["futures"]
        print(
            f"{row['symbol']}: spot-only={row['spot_only_candles']}, "
            f"futures-only={row['futures_only_candles']}, "
            f"missing hours S/F={spot['missing_hour_slots']}/{futures['missing_hour_slots']}, "
            f"six-month start covered S/F="
            f"{spot['covers_requested_six_month_window']}/"
            f"{futures['covers_requested_six_month_window']}"
        )
