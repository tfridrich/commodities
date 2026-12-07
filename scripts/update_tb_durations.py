"""
Day-ahead arbitrage revenue of batteries of 1 to 8 hours (1 MW / 1 MWh ... 1 MW / 8 MWh), one
full cycle a day, from the day-ahead prices that scripts/update_tb.py stores in docs/data/prices/.
Writes docs/data/tb_durations.json for the TB spreads tab of the power page.

For each delivery day and each duration n (hours), with hourly prices (quarter-hour prices are
averaged to hours, as for the TB spreads):
    top_n    = average of the n highest hourly prices   (discharging)
    bottom_n = average of the n lowest hourly prices    (charging)
    TBn      = top_n - bottom_n
A 1 MW battery with n MWh that charges in the n cheapest hours and discharges in the n dearest
hours earns n x TBn EUR per MW and day (perfect foresight, no losses). With a round-trip
efficiency e it buys n / e MWh to sell n MWh: n x (top_n - bottom_n / e). The page applies e, so
the file stores the monthly sums of top_n and bottom_n separately.

Usage:  python scripts/update_tb_durations.py
"""
import datetime as dt
import json
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import update_tb as tb  # noqa: E402  (stored prices)

OUT_FILE = tb.DATA_DIR / "tb_durations.json"
ZONES = ("AT", "DE_LU")
DURATIONS = range(1, 9)


def hourly(minutes, values):
    if minutes >= 60:
        return list(values)
    k = 60 // minutes
    return [sum(values[i:i + k]) / len(values[i:i + k]) for i in range(0, len(values), k)]


def main():
    out = {"updated": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
           "durations": list(DURATIONS), "markets": {}}
    for zone in ZONES:
        prices = tb.load_prices(zone)
        months = defaultdict(lambda: {"days": 0, "top": [0.0] * len(DURATIONS), "bottom": [0.0] * len(DURATIONS)})
        for d, (minutes, values) in sorted(prices.items()):
            h = sorted(hourly(minutes, values))
            if len(h) < 23:
                continue          # complete delivery days only (23/24/25 hours)
            m = months[d[:7]]
            m["days"] += 1
            for i, n in enumerate(DURATIONS):
                m["top"][i] += sum(h[-n:]) / n
                m["bottom"][i] += sum(h[:n]) / n
        out["markets"][zone] = {k: {"days": v["days"], "top": [round(x, 2) for x in v["top"]],
                                    "bottom": [round(x, 2) for x in v["bottom"]]}
                                for k, v in sorted(months.items())}
        last = max(out["markets"][zone]) if out["markets"][zone] else "-"
        print(f"{zone:6} {len(out['markets'][zone])} months, latest {last}")
    OUT_FILE.write_text(json.dumps(out, separators=(",", ":")))
    print(f"Wrote {OUT_FILE}")


if __name__ == "__main__":
    main()
