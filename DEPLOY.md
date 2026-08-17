# WahooPredict Stage 1 — Spread Logger

## What this does
Logs BTC 5m spread data from WahooPredict vs Polymarket to `spread_log.csv` every 3 seconds. **No trades placed.**

## Pre-deployment verification

Before deploying to Railway, run locally and check:

### 1. Polymarket slug format
```bash
export WAHOO_API_KEY=your_key
export WAHOO_API_SECRET=your_secret
python3 spread_logger.py
```

**Watch the first 5 console outputs:**
- ✅ If you see `[EDGE]` lines or normal spread logs → slug format is correct.
- ❌ If you see "No matching Poly event for window start" repeatedly → Polymarket slug format has changed. Open an issue with a live event URL slug and we'll fix the slug builder.

### 2. Wahoo option field name
In the same run, check that the script finds the "Up" option without errors. If it prints "Could not find 'Up' option on Wahoo event," the field value might be "Yes" instead — we'll adjust the matching logic.

## Railway deployment

1. **Push this repo to GitHub** (you're here).
2. **In Railway dashboard:**
   - Connect your GitHub repo.
   - Add **two environment variables:**
     - `WAHOO_API_KEY` = your key
     - `WAHOO_API_SECRET` = your secret
   - Add a **volume** mounted at `/app` (so `spread_log.csv` persists across restarts).
3. **Deploy** — Railway will build the Dockerfile automatically.
4. **Check logs** in Railway dashboard for the first 10 minutes.

## Monitoring

- Check Railway logs for errors.
- After 24 hours, download `spread_log.csv` from the volume (or SSH into the container).
- Send the CSV so we can analyze edge frequency, size, and fillability.

## Next steps (Stage 2)

Once we validate the data:
- Build paper execution against real order book depth.
- Add Telegram alerts for crossed spreads.
