#!/usr/bin/env python3
"""Free no-AI refresh of big-event earnings dates from the Nasdaq calendar.

Rules (never invent):
- A curated date the company itself announced (dateStatus=confirmed) is
  never overwritten by a calendar estimate.
- Nasdaq calendar dates are labelled estimated with source + fetch date,
  because the calendar does not prove the company announced the day.
- If the fetch fails, the existing file is kept untouched and we exit 0,
  so a calendar outage never blanks the app or blocks the daily update.
"""
import json
import sys
import urllib.request
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EVENTS_FILE = ROOT / "big-events.json"
NASDAQ_URL = "https://api.nasdaq.com/api/calendar/earnings?date={day}"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; shortage-map/1.0)",
    "Accept": "application/json",
}
TIMING_HE = {
    "time-pre-market": "לפני פתיחת המסחר (לפי לוח Nasdaq)",
    "time-after-hours": "אחרי סגירת המסחר (לפי לוח Nasdaq)",
    "time-not-supplied": "שעה לא צוינה בלוח Nasdaq",
}


def parse_nasdaq_day(payload, day_iso):
    """Return {ticker: {dateIso, timingHe}} from one Nasdaq calendar payload."""
    rows = (((payload or {}).get("data") or {}).get("rows")) or []
    out = {}
    for row in rows:
        ticker = str(row.get("symbol") or "").strip().upper()
        if not ticker:
            continue
        out[ticker] = {
            "dateIso": day_iso,
            "timingHe": TIMING_HE.get(row.get("time"), "שעה לא צוינה בלוח Nasdaq"),
        }
    return out


def merge_events(data, calendar, fetched_label):
    """Apply calendar estimates; confirmed company dates always win."""
    changed = 0
    for ev in data.get("events", []):
        if ev.get("dateStatus") == "confirmed":
            continue
        hit = calendar.get(str(ev.get("ticker") or "").upper())
        if not hit:
            continue
        if ev.get("dateIso") != hit["dateIso"] or ev.get("dateStatus") != "estimated":
            ev["dateIso"] = hit["dateIso"]
            ev["dateStatus"] = "estimated"
            ev["timingHe"] = hit["timingHe"]
            ev["sourceName"] = "Nasdaq, לוח דיווחים רשמי (תאריך משוער, החברה טרם הכריזה)"
            ev["sourceUrl"] = "https://www.nasdaq.com/market-activity/earnings"
            ev["sourceDateLabel"] = fetched_label
            changed += 1
    return changed


def fetch_calendar(tickers, days_ahead=120):
    calendar = {}
    today = date.today()
    for offset in range(days_ahead + 1):
        day = today + timedelta(days=offset)
        if day.weekday() >= 5:
            continue
        req = urllib.request.Request(
            NASDAQ_URL.format(day=day.isoformat()), headers=HEADERS
        )
        with urllib.request.urlopen(req, timeout=20) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        for ticker, hit in parse_nasdaq_day(payload, day.isoformat()).items():
            if ticker in tickers and ticker not in calendar:
                calendar[ticker] = hit
    return calendar


def main():
    data = json.loads(EVENTS_FILE.read_text(encoding="utf-8"))
    tickers = {str(e.get("ticker") or "").upper() for e in data.get("events", [])}
    tickers.discard("FED")
    try:
        calendar = fetch_calendar(tickers)
    except Exception as exc:  # keep curated file, never blank the app
        print(f"refresh_events: Nasdaq calendar unavailable ({exc}); keeping file")
        return 0
    if not calendar:
        print("refresh_events: no calendar rows for tracked tickers; keeping file")
        return 0
    label = "נשלף מלוח Nasdaq ב־" + date.today().strftime("%d.%m.%Y")
    changed = merge_events(data, calendar, label)
    if changed:
        data["updatedAt"] = date.today().isoformat()
        EVENTS_FILE.write_text(
            json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8"
        )
    print(f"refresh_events: {len(calendar)} tickers in calendar, {changed} updated")
    return 0


if __name__ == "__main__":
    sys.exit(main())
