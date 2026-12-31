# Gold price agent (India, 24K, ₹ per 10 g)

A free daily agent that:

- checks the 24K gold price in India every morning,
- **emails you only when the Hyderabad or Vijayawada price is lower than the previous day**,
- keeps the full price history in this repo,
- shows a dashboard with a **Days / Months / Years** chart.

Everything runs on GitHub's free tier: GitHub Actions does the daily run, the repo stores the data, and GitHub Pages hosts the dashboard. There are no servers, databases, paid APIs or API keys.

```
GitHub Actions (daily, 11:20 AM IST)
   └─ agent.py ─ fetch price ─► docs/data/gold.csv (history)
                └─ city price lower than previous day? ─► ntfy / Telegram / email
GitHub Pages ─► docs/index.html  (chart reads docs/data/*.csv)
```

## Setup (about 15 minutes)

1. **Create a public GitHub repo** (e.g. `gold-price-agent`) and upload everything in this folder, including the hidden `.github` folder.
   *Public repos get unlimited free Actions minutes and free Pages. Only gold prices are stored; your notification tokens stay secret (step 3).*
2. **Allow the workflow to save data:** Settings → Actions → General → Workflow permissions → **Read and write permissions** → Save.
3. **Pick a notification channel** (see below) and add its values under Settings → Secrets and variables → Actions → **Secrets**.
4. **Turn on the dashboard:** Settings → Pages → Source: *Deploy from a branch* → Branch `main`, folder **/docs** → Save.
   Your dashboard URL will be `https://<your-username>.github.io/<repo-name>/`.
   Optionally add it as a **Variable** named `DASHBOARD_URL` so notifications link to it.
5. **Test it:** Actions tab → *Gold price agent* → **Run workflow**. Open the run log to see today's price.
   The first run also back-fills monthly history, so the Months/Years charts have data right away. Drop alerts begin on the second day.

## Notification options (all free)

| Option | Best for | Secrets to add |
|---|---|---|
| **ntfy** (easiest) | Phone push notification, no account | `NTFY_TOPIC` |
| **Telegram bot** | Reliable chat message on any device | `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` |
| **Email (Gmail)** | Inbox alert | `SMTP_USER`, `SMTP_PASSWORD`, `EMAIL_TO` |

You can turn on more than one channel.

**ntfy:** install the *ntfy* app (Android / iOS) → Subscribe to topic → enter a long random name such as `gold-surya-8k2p9xq7`. Use the same name as the `NTFY_TOPIC` secret. Anyone who knows the topic name can read it, so make it hard to guess.

**Telegram:** in Telegram, message **@BotFather** → `/newbot` → copy the token (`TELEGRAM_BOT_TOKEN`). Send your new bot any message, then open
`https://api.telegram.org/bot<TOKEN>/getUpdates` in a browser and copy `"chat":{"id": ...}` (`TELEGRAM_CHAT_ID`).

**Gmail:** turn on 2-Step Verification → create an **App password** (Google Account → Security → App passwords). Use your Gmail address as `SMTP_USER`, the 16-character app password as `SMTP_PASSWORD`, and the address that should receive alerts as `EMAIL_TO`.

## Settings (optional, under Actions → **Variables**)

| Variable | Default | Meaning |
|---|---|---|
| `COMPARE_DAYS` | `3` | How many previous days to compare against |
| `COMPARE_MODE` | `all` | `all` = lower than **every** one of those days; `avg` = lower than their average |
| `ALWAYS_NOTIFY` | off | Set `true` to also get a daily price message when there is no drop |
| `INDIA_DUTY` | `0.06` | Import duty added to the international price (check the current rate) |
| `DASHBOARD_URL` | — | Link included in notifications |

To change the time, edit `RUN_AT_IST` in `.github/workflows/gold-agent.yml`. If you move it by more than an hour or two, shift the `cron` hours (UTC) by the same amount.

## How the price is calculated

The agent uses the free international spot price (gold-api.com) and the USD→INR rate (frankfurter.app). It converts that to ₹ per 10 g and adds Indian import duty. The result tracks Indian market rates closely, but it can differ from a city or jeweller rate by 1–3%. Jewellery prices also add 3% GST and making charges. Because the alert compares the price with its own earlier values, it still catches drops reliably.

If you'd rather use goldapi.io (free tier: 100 requests/month), add its key as the `GOLDAPI_KEY` secret, and the agent will switch to it.

## City prices

The dashboard has a **Location** dropdown (Hyderabad, Vijayawada, Chennai, Bengaluru, Mumbai, Delhi) and a **Purity** dropdown (24K / 22K).
Each day the agent reads the city's public gold-rate page on 5paisa.com and saves the 24K and 22K price per 10 g to `docs/data/cities.csv`.

- **Add or remove cities:** edit `cities.json`. The `slug` is the last part of the city's 5paisa address, e.g. `.../commodity-trading/gold/hyderabad` gives `hyderabad`.
- **If a city page can't be read** (site down or redesigned), the run does not fail. The price is estimated from the national price using that city's last known difference, and the dashboard marks it "est.".
- City history starts on the day you add this update, so the city Months/Years charts fill up over time.

## Good to know

- GitHub can start scheduled runs 5–30 minutes late at busy times.
- GitHub pauses scheduled workflows in repos with no activity for 60 days and emails you first. If that happens, open the Actions tab and click **Enable workflow**.
- Storage: one CSV row per day, a few KB per year.

## Test locally

```bash
GOLD_TEST_DATE=2026-12-01 GOLD_TEST_PRICE=133000 python agent.py   # simulate a day
python agent.py                                                    # real price
```
