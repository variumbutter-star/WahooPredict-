"""
Stage 1: BTC 5m spread logger — WahooPredict vs Polymarket
============================================================
Does NOT place any trades. It watches the current live BTC "Up or Down 5m"
event on WahooPredict, finds the matching Polymarket 5m window, and logs
both sides' best bid/ask every few seconds to a CSV.

Run this for at least a full day before touching Stage 2 (paper execution).
You're trying to answer three questions from the CSV afterward:
  1. How often does the spread cross your fee+slippage threshold?
  2. How long does a crossed spread stay open (is a bot even fast enough)?
  3. Is the "cheap" side's orderbook actually deep enough to fill, or is it
     one stale resting order for $2?

CONFIG — set these as environment variables (don't hardcode secrets):
  WAHOO_API_KEY
  WAHOO_API_SECRET

Run:
  pip install requests --break-system-packages
  export WAHOO_API_KEY=...
  export WAHOO_API_SECRET=...
  python3 spread_logger.py
"""

import os
import time
import json
import hmac
import hashlib
import csv
import datetime as dt
from pathlib import Path

import requests

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------

WAHOO_BASE = "https://api.wahoopredict.com/oapi/v2"
POLY_GAMMA_BASE = "https://gamma-api.polymarket.com"
POLY_CLOB_BASE = "https://clob.polymarket.com"

WAHOO_API_KEY = os.environ.get("WAHOO_API_KEY", "")
WAHOO_API_SECRET = os.environ.get("WAHOO_API_SECRET", "")

POLL_INTERVAL_SEC = 3
LOG_PATH = Path("spread_log.csv")

# ---------------------------------------------------------------------------
# WahooPredict client
# ---------------------------------------------------------------------------


class WahooClient:
    def __init__(self, api_key: str, api_secret: str):
        self.api_key = api_key
        self.api_secret = api_secret
        self.session = requests.Session()

    def _sign(self, timestamp: str, body_str: str) -> str:
        data_to_sign = f"{self.api_key}{timestamp}{body_str}"
        return hmac.new(
            self.api_secret.encode(), data_to_sign.encode(), hashlib.sha256
        ).hexdigest()

    def _headers(self, body_str: str) -> dict:
        timestamp = str(int(time.time()))
        signature = self._sign(timestamp, body_str)
        return {
            "X-API-KEY": self.api_key,
            "X-TIMESTAMP": timestamp,
            "X-SIGNATURE": signature,
            "Content-Type": "application/json",
        }

    def get_events_list(self, search: str = "BTC go Up or Down", limit: int = 5):
        body = {
            "page": 1,
            "limit": limit,
            "sort": {"sortBy": "estimatedEnd", "sortOrder": "asc"},
            "filter": {"status": ["LIVE"], "search": search},
        }
        body_str = json.dumps(body, separators=(",", ":"))
        resp = self.session.post(
            f"{WAHOO_BASE}/event/events-list",
            headers=self._headers(body_str),
            data=body_str,
            timeout=10,
        )
        resp.raise_for_status()
        return resp.json()

    def get_orderbook(self, outcome_option_id: str):
        # GET endpoint — sign against empty body per docs (query params only)
        body_str = ""
        resp = self.session.get(
            f"{WAHOO_BASE}/event/orderbook",
            params={"outcomeOptionId": outcome_option_id},
            headers=self._headers(body_str),
            timeout=10,
        )
        resp.raise_for_status()
        return resp.json()

    def get_current_btc_5m_event(self):
        """Return the currently LIVE BTC 5m up/down event, or None."""
        data = self.get_events_list()
        for event in data.get("data", []):
            title = event.get("title", "")
            if "BTC" in title and "Up or Down" in title:
                return event
        return None


# ---------------------------------------------------------------------------
# Polymarket client (public, no auth needed for read)
# ---------------------------------------------------------------------------


class PolyClient:
    def __init__(self):
        self.session = requests.Session()

    def get_event_by_window_start(self, window_start: dt.datetime):
        """
        Polymarket's 5m BTC up/down events use slugs of the form
        'btc-updown-5m-<unix_epoch_of_window_start>'. Verify this still
        holds by comparing a live slug against a known window before
        relying on it — Polymarket can change slug conventions.
        """
        epoch = int(window_start.replace(tzinfo=dt.timezone.utc).timestamp())
        slug = f"btc-updown-5m-{epoch}"
        resp = self.session.get(
            f"{POLY_GAMMA_BASE}/events", params={"slug": slug}, timeout=10
        )
        resp.raise_for_status()
        events = resp.json()
        if not events:
            return None
        return events[0]

    def get_yes_no_token_ids(self, market: dict):
        outcomes = json.loads(market.get("outcomes", "[]"))
        token_ids = json.loads(market.get("clobTokenIds", "[]"))
        mapping = dict(zip(outcomes, token_ids))
        return mapping  # e.g. {"Up": "123...", "Down": "456..."}

    def get_book(self, token_id: str):
        resp = self.session.get(
            f"{POLY_CLOB_BASE}/book", params={"token_id": token_id}, timeout=10
        )
        resp.raise_for_status()
        return resp.json()  # {"bids": [...], "asks": [...]}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def best_price(orderbook: dict, side: str):
    """side = 'bids' or 'asks'. Returns float or None."""
    levels = orderbook.get(side, [])
    if not levels:
        return None
    prices = [float(level["price"]) for level in levels]
    return max(prices) if side == "bids" else min(prices)


def parse_wahoo_window(event: dict):
    """Wahoo gives estimatedEnd/endDate; window is 5 minutes."""
    end_str = event.get("endDate") or event.get("estimatedEnd")
    end = dt.datetime.fromisoformat(end_str.replace("Z", "+00:00"))
    start = end - dt.timedelta(minutes=5)
    return start, end


def ensure_csv_header():
    if not LOG_PATH.exists():
        with LOG_PATH.open("w", newline="") as f:
            csv.writer(f).writerow(
                [
                    "timestamp_utc",
                    "wahoo_event_id",
                    "window_start",
                    "window_end",
                    "wahoo_up_bid",
                    "wahoo_up_ask",
                    "poly_up_bid",
                    "poly_up_ask",
                    "spread_buy_wahoo_sell_poly",  # poly_bid - wahoo_ask
                    "spread_buy_poly_sell_wahoo",  # wahoo_bid - poly_ask
                ]
            )


def log_row(row: list):
    with LOG_PATH.open("a", newline="") as f:
        csv.writer(f).writerow(row)


# ---------------------------------------------------------------------------
# Main loop
# ---------------------------------------------------------------------------


def main():
    if not WAHOO_API_KEY or not WAHOO_API_SECRET:
        raise SystemExit("Set WAHOO_API_KEY and WAHOO_API_SECRET env vars first.")

    wahoo = WahooClient(WAHOO_API_KEY, WAHOO_API_SECRET)
    poly = PolyClient()
    ensure_csv_header()

    seen_event_ids = set()

    print("Starting spread logger. Ctrl+C to stop.")
    while True:
        try:
            event = wahoo.get_current_btc_5m_event()
            if event is None:
                print("No live BTC 5m event found, retrying...")
                time.sleep(POLL_INTERVAL_SEC)
                continue

            window_start, window_end = parse_wahoo_window(event)

            if event["id"] not in seen_event_ids:
                print(f"New window: {event['id']} {window_start} -> {window_end}")
                seen_event_ids.add(event["id"])

            # find the "Up" outcome option on wahoo
            up_option = None
            for outcome in event.get("outcomes", []):
                for opt in outcome.get("OutcomeOption", []):
                    if opt.get("option", "").lower() == "up":
                        up_option = opt
                        break
            if up_option is None:
                print("Could not find 'Up' option on Wahoo event, skipping tick.")
                time.sleep(POLL_INTERVAL_SEC)
                continue

            wahoo_book = wahoo.get_orderbook(up_option["id"])
            wahoo_up_bid = best_price(wahoo_book, "bids")
            wahoo_up_ask = best_price(wahoo_book, "asks")

            poly_event = poly.get_event_by_window_start(window_start)
            if poly_event is None:
                print(f"No matching Poly event for window start {window_start}, "
                      f"slug guess may be wrong — verify manually.")
                time.sleep(POLL_INTERVAL_SEC)
                continue

            poly_market = poly_event["markets"][0]
            token_map = poly.get_yes_no_token_ids(poly_market)
            up_token_id = token_map.get("Up") or token_map.get("Yes")
            if up_token_id is None:
                print("Could not map Poly 'Up' token, skipping tick.")
                time.sleep(POLL_INTERVAL_SEC)
                continue

            poly_book = poly.get_book(up_token_id)
            poly_up_bid = best_price(poly_book, "bids")
            poly_up_ask = best_price(poly_book, "asks")

            spread_a = (
                poly_up_bid - wahoo_up_ask
                if poly_up_bid is not None and wahoo_up_ask is not None
                else None
            )
            spread_b = (
                wahoo_up_bid - poly_up_ask
                if wahoo_up_bid is not None and poly_up_ask is not None
                else None
            )

            row = [
                dt.datetime.now(dt.timezone.utc).isoformat(),
                event["id"],
                window_start.isoformat(),
                window_end.isoformat(),
                wahoo_up_bid,
                wahoo_up_ask,
                poly_up_bid,
                poly_up_ask,
                spread_a,
                spread_b,
            ]
            log_row(row)

            if spread_a and spread_a > 0.03:
                print(f"[EDGE] Buy Wahoo Up @{wahoo_up_ask}, sell/buy-no Poly @{poly_up_bid} "
                      f"→ spread {spread_a:.3f}")
            if spread_b and spread_b > 0.03:
                print(f"[EDGE] Buy Poly Up @{poly_up_ask}, sell/buy-no Wahoo @{wahoo_up_bid} "
                      f"→ spread {spread_b:.3f}")

        except requests.HTTPError as e:
            print(f"HTTP error: {e}")
        except Exception as e:
            print(f"Unexpected error: {e}")

        time.sleep(POLL_INTERVAL_SEC)


if __name__ == "__main__":
    main()
