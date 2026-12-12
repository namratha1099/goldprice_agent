#!/usr/bin/env python3
"""One-time backfill of monthly history so the Months / Years charts are not
empty on day one. Runs automatically the first time the workflow runs.

Sources (free, no keys):
  - monthly gold price in USD/oz: github.com/datasets/gold-prices
  - USD->INR rates since 1999:   frankfurter.app (European Central Bank data)

Output: docs/data/monthly_history.csv  (month,price)  24K INR per 10 g, approx.
"""

import csv
import io
import json
import os
import urllib.request
from collections import defaultdict
from datetime import date
from pathlib import Path

OUT = Path(__file__).resolve().parent / "docs" / "data" / "monthly_history.csv"
GOLD_URL = "https://raw.githubusercontent.com/datasets/gold-prices/main/data/monthly.csv"
TROY_OUNCE_GRAMS = 31.1034768


def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": "gold-price-agent/1.0"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.read().decode("utf-8")


def main():
    duty = float(os.environ.get("INDIA_DUTY", "").strip() or "0.06")

    gold = {}
    for row in csv.DictReader(io.StringIO(fetch(GOLD_URL))):
        month = row["Date"][:7]
        gold[month] = float(row["Price"])

    fx_sum, fx_n = defaultdict(float), defaultdict(int)
    url = f"https://api.frankfurter.app/1999-01-04..{date.today().isoformat()}?from=USD&to=INR"
    for day, rates in json.loads(fetch(url))["rates"].items():
        if "INR" in rates:
            fx_sum[day[:7]] += rates["INR"]
            fx_n[day[:7]] += 1

    rows = []
    for month in sorted(gold):
        if fx_n.get(month):
            usd_inr = fx_sum[month] / fx_n[month]
            price = gold[month] * usd_inr / TROY_OUNCE_GRAMS * 10 * (1 + duty)
            rows.append({"month": month, "price": round(price)})

    OUT.parent.mkdir(parents=True, exist_ok=True)
    with OUT.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["month", "price"])
        w.writeheader()
        w.writerows(rows)
    print(f"Wrote {len(rows)} months ({rows[0]['month']} to {rows[-1]['month']})" if rows else "No rows")


if __name__ == "__main__":
    main()
