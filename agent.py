#!/usr/bin/env python3
"""Gold price agent.

Runs once a day (GitHub Actions). It:
  1. fetches today's 24K gold price in India (INR per 10 grams),
  2. saves it to docs/data/gold.csv (the dashboard reads this file),
  3. sends you a notification if today's price is LOWER than the previous N days
     (default N = 3).

Only the Python standard library is used, so there is nothing to install.
All settings come from environment variables (GitHub Secrets / Variables).
"""

import csv
import json
import os
import smtplib
import sys
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / "docs" / "data"
DAILY_CSV = DATA_DIR / "gold.csv"
LATEST_JSON = DATA_DIR / "latest.json"
TROY_OUNCE_GRAMS = 31.1034768
IST = timezone(timedelta(hours=5, minutes=30))


def env(name, default=""):
    value = os.environ.get(name, "").strip()
    return value or default


def get_json(url, headers=None):
    req = urllib.request.Request(
        url, headers={"User-Agent": "gold-price-agent/1.0", **(headers or {})}
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.load(resp)


def fetch_price():
    """Return (24K INR per 10 g, source name).

    International spot price is converted to INR, then Indian import duty is
    added (INDIA_DUTY, default 6%) so it lands close to Indian market rates.
    Jeweller prices are higher still (3% GST + making charges).
    """
    test_price = env("GOLD_TEST_PRICE")
    if test_price:
        return round(float(test_price)), "test"

    duty = float(env("INDIA_DUTY", "0.06"))

    key = env("GOLDAPI_KEY")
    if key:  # optional provider, free tier ~100 requests/month
        data = get_json("https://www.goldapi.io/api/XAU/INR", {"x-access-token": key})
        return round(data["price_gram_24k"] * 10 * (1 + duty)), "goldapi.io"

    # default: free, no sign-up
    usd_per_oz = float(get_json("https://api.gold-api.com/price/XAU")["price"])
    usd_inr = float(
        get_json("https://api.frankfurter.app/latest?from=USD&to=INR")["rates"]["INR"]
    )
    per_10g = usd_per_oz * usd_inr / TROY_OUNCE_GRAMS * 10 * (1 + duty)
    return round(per_10g), "gold-api.com + frankfurter.app"


def load_rows():
    if not DAILY_CSV.exists():
        return []
    with DAILY_CSV.open(newline="") as f:
        return [r for r in csv.DictReader(f) if r.get("date") and r.get("price")]


def save_rows(rows):
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    rows = sorted(rows, key=lambda r: r["date"])
    with DAILY_CSV.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=["date", "price", "source"])
        writer.writeheader()
        writer.writerows(rows)


def inr(n):
    """Format with Indian digit grouping: 133445 -> ₹1,33,445."""
    s = str(int(round(n)))
    if len(s) > 3:
        head, tail = s[:-3], s[-3:]
        parts = []
        while len(head) > 2:
            parts.insert(0, head[-2:])
            head = head[:-2]
        if head:
            parts.insert(0, head)
        s = ",".join(parts) + "," + tail
    return "₹" + s


def check_drop(today_price, previous, mode):
    """previous = list of (date, price) for the N days before today."""
    prices = [p for _, p in previous]
    if not prices:
        return False
    if mode == "avg":
        return today_price < sum(prices) / len(prices)
    return today_price < min(prices)  # "all": lower than every one of them


# ---------------------------------------------------------------- notifications

def notify_ntfy(title, body, link):
    topic = env("NTFY_TOPIC")
    if not topic:
        return None
    server = env("NTFY_SERVER", "https://ntfy.sh").rstrip("/")
    headers = {"Title": title.encode("utf-8"), "Tags": "chart_with_downwards_trend"}
    if link:
        headers["Click"] = link
    req = urllib.request.Request(
        f"{server}/{urllib.parse.quote(topic)}", data=body.encode("utf-8"), headers=headers
    )
    urllib.request.urlopen(req, timeout=30).read()
    return "ntfy"


def notify_telegram(title, body, link):
    token, chat_id = env("TELEGRAM_BOT_TOKEN"), env("TELEGRAM_CHAT_ID")
    if not (token and chat_id):
        return None
    text = f"{title}\n\n{body}" + (f"\n\n{link}" if link else "")
    data = urllib.parse.urlencode({"chat_id": chat_id, "text": text}).encode()
    urllib.request.urlopen(
        f"https://api.telegram.org/bot{token}/sendMessage", data=data, timeout=30
    ).read()
    return "telegram"


def notify_email(title, body, link):
    user, password, to = env("SMTP_USER"), env("SMTP_PASSWORD"), env("EMAIL_TO")
    if not (user and password and to):
        return None
    msg = EmailMessage()
    msg["Subject"] = title
    msg["From"] = user
    msg["To"] = to
    msg.set_content(body + (f"\n\nDashboard: {link}" if link else ""))
    host = env("SMTP_HOST", "smtp.gmail.com")
    with smtplib.SMTP_SSL(host, int(env("SMTP_PORT", "465")), timeout=30) as s:
        s.login(user, password)
        s.send_message(msg)
    return "email"


def send_all(title, body):
    link = env("DASHBOARD_URL")
    sent = []
    for fn in (notify_ntfy, notify_telegram, notify_email):
        try:
            channel = fn(title, body, link)
            if channel:
                sent.append(channel)
        except Exception as e:  # one failing channel must not stop the others
            print(f"[warn] {fn.__name__} failed: {e}", file=sys.stderr)
    print(f"Notification sent via: {', '.join(sent) or 'nothing configured'}")
    return sent


# ---------------------------------------------------------------- main

def main():
    n_days = int(env("COMPARE_DAYS", "3"))
    mode = env("COMPARE_MODE", "all")  # "all" or "avg"
    today = env("GOLD_TEST_DATE") or datetime.now(IST).strftime("%Y-%m-%d")

    price, source = fetch_price()
    print(f"{today}: 24K gold = {inr(price)} per 10 g (source: {source})")

    rows = [r for r in load_rows() if r["date"] != today]  # re-runs replace today
    previous = [(r["date"], float(r["price"])) for r in sorted(rows, key=lambda r: r["date"]) if r["date"] < today][-n_days:]
    rows.append({"date": today, "price": price, "source": source})
    if env("GOLD_TEST_PRICE") and not env("GOLD_TEST_DATE"):
        print("(test price, not saved)")
    else:
        save_rows(rows)

    dropped = len(previous) == n_days and check_drop(price, previous, mode)
    high = max((p for _, p in previous), default=price)
    change = price - high

    LATEST_JSON.write_text(json.dumps({
        "date": today, "price": price, "source": source,
        "dropped": dropped, "compare_days": n_days, "compare_mode": mode,
        "previous": [{"date": d, "price": p} for d, p in previous],
        "updated_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }, indent=2))

    prev_text = ", ".join(f"{d[5:]}: {inr(p)}" for d, p in previous)
    if dropped:
        pct = change / high * 100
        title = f"Gold price dropped: {inr(price)} / 10 g"
        rule = "each of" if mode == "all" else "the average of"
        body = (
            f"24K gold today ({today}) is {inr(price)} per 10 g, lower than {rule} "
            f"the last {n_days} days.\n"
            f"Previous days: {prev_text}\n"
            f"Change vs {n_days}-day high: {inr(abs(change))} down ({pct:.2f}%)."
        )
        print(body)
        send_all(title, body)
    else:
        print(f"No drop alert (previous {n_days} days: {prev_text or 'not enough data yet'})")
        if env("ALWAYS_NOTIFY") in ("1", "true", "yes"):
            send_all(f"Gold today: {inr(price)} / 10 g",
                     f"24K gold on {today}: {inr(price)} per 10 g. No drop vs last {n_days} days.")


if __name__ == "__main__":
    main()
