#!/usr/bin/env python3
"""Gold price agent.

Runs once a day (GitHub Actions). It:
  1. fetches today's 24K gold price in India (INR per 10 grams),
  2. saves it to docs/data/gold.csv (the dashboard reads this file),
  3. saves city prices to docs/data/cities.csv,
  4. emails you when 24K gold in an ALERT_CITIES city is lower than on ANY ONE
     of the previous CITY_ALERT_DAYS days (default 1 = the previous day). If Gmail secrets are not set, it
     opens a GitHub issue instead, and GitHub emails the repo owner.

ALERT_RULE only controls the national "dropped" flag shown on the dashboard.

If a notification should have been sent but could not be, the run FAILS
(red cross in GitHub) and the log says why, so problems are never silent.

Only the Python standard library is used, so there is nothing to install.
All settings come from environment variables (GitHub Secrets / Variables).
"""

import csv
import json
import os
import smtplib
import sys
import urllib.error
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

RULES = {
    # rule name: how many previous days it needs
    "below_prev_day": 1,   # lower than yesterday
    "below_all": None,     # lower than EACH of the last COMPARE_DAYS days
    "below_avg": None,     # lower than the AVERAGE of the last COMPARE_DAYS days
}
OLD_MODE_NAMES = {"all": "below_all", "avg": "below_avg", "prev": "below_prev_day"}


def env(name, default=""):
    value = os.environ.get(name, "").strip()
    return value or default


def get_json(url, headers=None):
    req = urllib.request.Request(
        url, headers={"User-Agent": "gold-price-agent/1.1", **(headers or {})}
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


def check_drop(today_price, previous, rule, min_drop_pct):
    """Return (dropped, reference_price, drop_pct).

    previous = list of (date, price) before today, oldest first.
    """
    prices = [p for _, p in previous]
    if not prices:
        return False, None, 0.0
    if rule == "below_prev_day":
        ref = prices[-1]
    elif rule == "below_avg":
        ref = sum(prices) / len(prices)
    else:  # below_all
        ref = min(prices)
    drop_pct = (ref - today_price) / ref * 100
    return today_price < ref and drop_pct >= min_drop_pct, ref, drop_pct


# ---------------------------------------------------------------- notifications

def check_city_drops(rows, today, cities, n_days):
    """Return one dict per city whose 24K price today is below any previous day.

    Looks at the n_days calendar days before today. Estimated prices are
    ignored, so a guess can never trigger (or hide) an alert.
    """
    start = (datetime.strptime(today, "%Y-%m-%d") - timedelta(days=n_days)).strftime("%Y-%m-%d")
    alerts = []
    for city in cities:
        real = {r["date"]: int(r["price_24k"]) for r in rows
                if r["city"].lower() == city.lower() and r["source"] != "estimate"}
        if today not in real:
            print(f"{city}: no real price today, so no alert check")
            continue
        price = real[today]
        previous = [(d, real[d]) for d in sorted(real) if start <= d < today]
        higher = [(d, p) for d, p in previous if p > price]
        print(f"{city}: {inr(price)} today | previous: "
              + (", ".join(f"{d[5:]}: {inr(p)}" for d, p in previous) or "no data")
              + f" | {'DROP' if higher else 'no drop'}")
        if higher:
            alerts.append({"city": city, "price": price, "higher": higher})
    return alerts


def notify_github_issue(title, body, link):
    """Fallback email without any password: GitHub emails the @mentioned owner."""
    token, repo = env("GITHUB_TOKEN"), env("GITHUB_REPOSITORY")
    if not (token and repo) or channel_report()["email"]:
        return None
    text = f"@{repo.split('/')[0]}\n\n{body}" + (f"\n\nDashboard: {link}" if link else "")
    req = urllib.request.Request(
        f"{env('GITHUB_API_URL', 'https://api.github.com')}/repos/{repo}/issues",
        data=json.dumps({"title": title, "body": text}).encode("utf-8"),
        headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
                 "User-Agent": "gold-price-agent/1.1"},
    )
    urllib.request.urlopen(req, timeout=30).read()
    return "GitHub issue email"


def notify_ntfy(title, body, link):
    topic = env("NTFY_TOPIC")
    if not topic:
        return None
    server = env("NTFY_SERVER", "https://ntfy.sh").rstrip("/")
    # JSON publishing handles ₹ and other non-English characters safely
    payload = {"topic": topic, "title": title, "message": body,
               "tags": ["chart_with_downwards_trend"], "priority": 4}
    if link:
        payload["click"] = link
    req = urllib.request.Request(
        server, data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "User-Agent": "gold-price-agent/1.1"},
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        print(f"ntfy answered HTTP {resp.status} for topic of length {len(topic)}")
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


def channel_report():
    return {
        "ntfy": bool(env("NTFY_TOPIC")),
        "telegram": bool(env("TELEGRAM_BOT_TOKEN") and env("TELEGRAM_CHAT_ID")),
        "email": bool(env("SMTP_USER") and env("SMTP_PASSWORD") and env("EMAIL_TO")),
    }


def send_all(title, body):
    """Send on every configured channel. Returns list of errors (empty = OK)."""
    link = env("DASHBOARD_URL")
    sent, errors = [], []
    for fn in (notify_ntfy, notify_telegram, notify_email, notify_github_issue):
        try:
            channel = fn(title, body, link)
            if channel:
                sent.append(channel)
        except urllib.error.HTTPError as e:
            errors.append(f"{fn.__name__}: HTTP {e.code} {e.read()[:200]!r}")
        except Exception as e:  # one failing channel must not stop the others
            errors.append(f"{fn.__name__}: {e}")
    if not sent and not errors:
        print("No notification channel is set up, so nothing was sent "
              "(this is fine if you only use the dashboard).")
    print(f"Notification sent via: {', '.join(sent) or 'NOTHING'}")
    for e in errors:
        print(f"[error] {e}", file=sys.stderr)
    return errors


# ---------------------------------------------------------------- main

def main():
    rule = env("ALERT_RULE") or OLD_MODE_NAMES.get(env("COMPARE_MODE"), "below_all")
    if rule not in RULES:
        sys.exit(f"Unknown ALERT_RULE '{rule}'. Use one of: {', '.join(RULES)}")
    n_days = RULES[rule] or int(env("COMPARE_DAYS", "3"))
    min_drop_pct = float(env("MIN_DROP_PCT", "0"))
    always = env("ALWAYS_NOTIFY").lower() in ("1", "true", "yes")
    today = env("GOLD_TEST_DATE") or datetime.now(IST).strftime("%Y-%m-%d")

    print(f"Rule: {rule} | compare days: {n_days} | min drop: {min_drop_pct}% | "
          f"always notify: {always}")
    print("Channels configured: " + ", ".join(
        f"{k}={'yes' if v else 'no'}" for k, v in channel_report().items()))

    price, source = fetch_price()
    print(f"{today}: 24K gold = {inr(price)} per 10 g (source: {source})")

    rows = [r for r in load_rows() if r["date"] != today]  # re-runs replace today
    previous = [(r["date"], float(r["price"]))
                for r in sorted(rows, key=lambda r: r["date"]) if r["date"] < today][-n_days:]
    rows.append({"date": today, "price": price, "source": source})
    if env("GOLD_TEST_PRICE") and not env("GOLD_TEST_DATE"):
        print("(test price, not saved)")
    else:
        save_rows(rows)

    city_rows, city_names = [], []
    if env("SKIP_CITIES").lower() not in ("1", "true", "yes"):
        print("City prices:")
        try:
            from city_prices import update_cities
            city_rows, city_names = update_cities(today, price)
        except Exception as e:  # city prices are extra; never let them stop the run
            print(f"  [warn] city prices skipped: {e}", file=sys.stderr)

    enough = len(previous) == n_days
    dropped, ref, drop_pct = check_drop(price, previous, rule, min_drop_pct) if enough else (False, None, 0.0)

    LATEST_JSON.write_text(json.dumps({
        "date": today, "price": price, "source": source, "dropped": dropped,
        "alert_rule": rule, "compare_days": n_days, "min_drop_pct": min_drop_pct,
        "previous": [{"date": d, "price": p} for d, p in previous],
        "cities": city_names,
        "city_prices": city_rows,
        "updated_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }, indent=2))

    cities = [c.strip() for c in env("ALERT_CITIES", "Hyderabad,Vijayawada").split(",") if c.strip()]
    city_days = int(env("CITY_ALERT_DAYS", "1"))
    print("City alert: lower than " + ("the previous day" if city_days == 1
                                       else f"any one of the previous {city_days} days"))
    from city_prices import load_rows as load_city_rows
    alerts = check_city_drops(load_city_rows(), today, cities, city_days)

    if alerts:
        title = "Gold price dropped: " + ", ".join(f"{a['city']} {inr(a['price'])}" for a in alerts)
        body = "\n\n".join(
            f"{a['city']}: 24K gold is {inr(a['price'])} per 10 g today ({today}). Lower than:\n"
            + "\n".join(f"- {d}: {inr(p)} (down {inr(p - a['price'])}, {(p - a['price']) / p * 100:.2f}%)"
                        for d, p in a["higher"])
            for a in alerts)
    elif always:
        title = f"Gold price today ({today}): no drop"
        body = "\n".join(f"{r['city']}: 24K {inr(int(r['price_24k']))} per 10 g"
                         for r in city_rows if r["city"].lower() in [c.lower() for c in cities]
                         ) or "No city prices could be read today."
    else:
        print("No city drop, so no email.")
        return

    print(body)
    errors = send_all(title, body)
    if errors:
        sys.exit("Price was saved, but the notification FAILED - see [error] lines above.")


if __name__ == "__main__":
    main()
