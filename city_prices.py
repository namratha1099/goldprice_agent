"""City-wise gold prices for the gold price agent.

Reads each city's public gold-rate page once a day, takes the 24K and 22K
price per 10 grams, checks the numbers make sense, and saves them to
docs/data/cities.csv.

If a city's page can't be read (website down, layout changed), the agent does
NOT fail. It estimates that city's price from today's national price using the
city's last known relationship to it, and marks the row as "estimate".
"""

import csv
import html
import json
import re
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CONFIG = ROOT / "cities.json"
CITY_CSV = ROOT / "docs" / "data" / "cities.csv"
FIELDS = ["date", "city", "price_24k", "price_22k", "ratio_to_national", "source"]
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")

# "10 gram 1,26,980" / "10 grams ₹ 1,26,980" / "10 gm 126980"
TEN_GRAM = re.compile(r"\b10\s*(?:grams?|gms?|g)\b\s*(?:₹|Rs\.?|INR)?\s*([\d,]{5,})", re.I)


def load_config():
    with CONFIG.open(encoding="utf-8") as f:
        cfg = json.load(f)
    return cfg["source"], cfg["cities"]


def page_text(url):
    req = urllib.request.Request(url, headers={
        "User-Agent": UA, "Accept-Language": "en-IN,en;q=0.9", "Accept": "text/html"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        raw = resp.read().decode("utf-8", "replace")
    raw = re.sub(r"(?is)<(script|style|noscript)[^>]*>.*?</\1>", " ", raw)
    text = html.unescape(re.sub(r"<[^>]+>", " ", raw))
    return re.sub(r"\s+", " ", text)


def _num(s):
    return int(s.replace(",", ""))


def parse_prices(text):
    """Return (price_24k, price_22k) per 10 g, or raise ValueError."""
    low = text.lower()

    def first_after(label):
        i = low.find(label)
        if i < 0:
            return None
        m = TEN_GRAM.search(text, i)
        return _num(m.group(1)) if m else None

    p24 = first_after("24 carat gold rate")
    p22 = first_after("22 carat gold rate")
    if p24 is None or p22 is None:  # fall back to page order: 24K table comes first
        vals = [_num(v) for v in TEN_GRAM.findall(text)]
        if len(vals) < 2:
            raise ValueError("could not find 10-gram prices on the page")
        p24, p22 = vals[0], vals[1]
    if p22 > p24:
        p24, p22 = p22, p24
    ratio = p22 / p24
    if not 0.89 <= ratio <= 0.935:  # 22K is ~91.6% of 24K; anything else = wrong numbers
        raise ValueError(f"numbers don't look right (24K {p24}, 22K {p22})")
    return p24, p22


def load_rows():
    if not CITY_CSV.exists():
        return []
    with CITY_CSV.open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def save_rows(rows):
    CITY_CSV.parent.mkdir(parents=True, exist_ok=True)
    rows = sorted(rows, key=lambda r: (r["date"], r["city"]))
    with CITY_CSV.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(rows)


def last_real_row(rows, city):
    real = [r for r in rows if r["city"] == city and r["source"] != "estimate"
            and r.get("ratio_to_national")]
    return max(real, key=lambda r: r["date"]) if real else None


def update_cities(today, national_price, fetch=page_text):
    """Fetch every city, save rows for `today`, return list of today's rows."""
    source_tpl, cities = load_config()
    rows = [r for r in load_rows() if r["date"] != today]
    todays = []
    for i, c in enumerate(cities):
        name = c["name"]
        url = source_tpl.format(slug=c["slug"])
        try:
            if i:
                time.sleep(1.5)  # be polite to the website
            p24, p22 = parse_prices(fetch(url))
            if national_price and not 0.8 <= p24 / national_price <= 1.5:
                raise ValueError(f"24K {p24} is far from national {national_price}")
            row = {"price_24k": p24, "price_22k": p22, "source": "5paisa"}
            print(f"  {name}: 24K {p24:,} | 22K {p22:,} per 10 g")
        except Exception as e:
            prev = last_real_row(rows, name)
            if not (prev and national_price):
                print(f"  {name}: could not read page ({e}); no earlier data to estimate from, skipped")
                continue
            ratio = float(prev["ratio_to_national"])
            p24 = round(national_price * ratio)
            p22 = round(p24 * int(prev["price_22k"]) / int(prev["price_24k"]))
            row = {"price_24k": p24, "price_22k": p22, "source": "estimate"}
            print(f"  {name}: could not read page ({e}); estimated 24K {p24:,}")
        row.update(date=today, city=name,
                   ratio_to_national=round(row["price_24k"] / national_price, 5) if national_price else "")
        todays.append(row)
    save_rows(rows + todays)
    return todays, [c["name"] for c in cities]
