#!/usr/bin/env python3
"""Daily auto-update for the standalone conversion of Space mpt-hmkhsvrym-b-vlm.

Single source of truth: board.json = exact getboard export from the live Space
(topics, markets, events, changes, accuracy, method v2, upcoming events).
This script updates ONLY what free public sources can update identically:
- Yahoo delayed/daily prices for every topic/market/method/watch ticker
  (price, change %, monthly history tail, spark)
- Method v2 trend filter (price>SMA200 and SMA50>SMA200), vs-MA200, ATR%,
  60d volatility, risk weights (inverse-vol, capped 25% per sector)
- Live frozen test benchmark value (VOO) while v2 is in cash / holdings value
- Accuracy board: fills only pending checkpoints whose due date has passed
  (frozen calls/start prices are never rewritten)
- SEC EDGAR latest filing for seeded watchlist (MU/ASML)
- Serious free economics layer (no paid key): FRED public CSV (policy rate,
  10y yield, CPI inflation, unemployment, industrial production, copper/
  aluminium prices) and EIA series served via FRED (WTI oil, Henry Hub gas,
  weekly crude stocks), plus commodity indices already in the board.
  Every value carries name/value/date/source+link and a plain-Hebrew reason
  tied to a shortage/company; a feed update is added ONLY when a new
  observation date is published (first sighting seeds state silently).
- Hourly company tracking for every exposed/leader/watchlist company: an
  update is added ONLY for a new relevant RSS headline (<=48h), a sharp
  price move (>=3% on the day), or a new SEC filing (8-K/10-Q/10-K/20-F/6-K).
  Deduped by URL/title/clusterKey + companyTracking state; Hebrew title.
  News gate: source + link + full date required, time optional. Two levels:
  "checked" (claim found in source, may affect score) vs "reported, not yet
  checked" (labelled, never affects score). Auto-collected items are reported.
- Relevance radar: scans sector/commodity ETFs, theme baskets outside the
  fixed watchlist (e.g. plastics/petrochemicals) and market leaders for
  abnormal 1d/5d moves vs the broad market, so a new strengthening theme
  is caught even if nobody was tracking it. Alerts go to the feed as
  "reported, not yet checked" with price source+date; a reason is quoted
  only from a fresh sourced headline, otherwise explicitly unknown.
  Radar never changes a score without a deep check.
It does NOT rewrite Hebrew research text or pressure scores: those come from
the Space research and flow in via a board.json re-export (see SYNC-he.md),
or later via a paid AI/data provider. No API keys, no spending.
On failure, previous values stay and the failure is recorded. Never invents.
"""
from __future__ import annotations
import json, re, statistics, sys, urllib.parse, urllib.request, xml.etree.ElementTree as ET
from datetime import datetime, timezone, date, timedelta
from email.utils import parsedate_to_datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))  # עותק זהה ל־market-engine/board_validation.py
from board_validation import enforce, BoardValidationError, fmt_il_datetime, parse_any_datetime  # שער אכיפה יומי
from build_symbols import update_symbols
from build_tase_symbols import update_tase_symbols
from hebrew_validation import enforce_new as hebrew_enforce_new, HebrewValidationError  # שער עברית קבוע
from bot_team import run_bot_team  # קבוצת בוטים: איסוף רשמי, אימות, רלוונטיות, כפילויות, כותרות, חוויית אתר
from bot_chain14 import run_bot_chain14  # בוטים 1–4 החדשים: אוסף, מאמת, מסנן, כפילויות (טיוטה בלבד)
from draft_queue import add_drafts  # כל עדכון אוטומטי = טיוטה לאישור בן, לא פרסום
BOARD, DATA = ROOT / "board.json", ROOT / "data.json"
UA = "ShortagesMap/0.2 (+personal research prototype; respectful daily polling)"
SEC_UA = "ShortagesMap research contact@example.com"
VOO_START = 669.94  # 2026-12-22 close, live frozen test start (method-v2-live-test)

def fetch(url, ua=UA, timeout=25):
    req = urllib.request.Request(url, headers={"User-Agent": ua, "Accept": "*/*"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()

def bars(ticker):
    url = ("https://query1.finance.yahoo.com/v8/finance/chart/"
           + urllib.parse.quote(ticker) + "?range=2y&interval=1d&includePrePost=false")
    res = json.loads(fetch(url))["chart"]["result"][0]
    ts, q = res.get("timestamp") or [], res["indicators"]["quote"][0]
    rows = []
    for i, t in enumerate(ts):
        c = (q.get("close") or [None]*len(ts))[i]
        if c is None: continue
        rows.append({"date": datetime.fromtimestamp(t, timezone.utc).date().isoformat(),
                     "close": float(c),
                     "high": (q.get("high") or [None]*len(ts))[i],
                     "low": (q.get("low") or [None]*len(ts))[i]})
    if len(rows) < 60: raise ValueError(f"only {len(rows)} bars for {ticker}")
    return rows

def pct(closes, n): return (closes[-1]/closes[-1-n]-1)*100 if len(closes) > n and closes[-1-n] else 0.0
def sma(closes, n): return statistics.mean(closes[-n:]) if len(closes) >= n else None

def update_quote(snap, rows, ticker):
    closes = [r["close"] for r in rows]
    q = snap.get("quote") or {}
    monthly = {}
    for r in rows: monthly[r["date"][:7]] = r["close"]
    q.update({"ticker": ticker, "price": round(closes[-1], 2),
              "changePercent": round(pct(closes, 1), 4),
              "asOf": rows[-1]["date"] + "T21:00:00.000Z", "freshness": "delayed",
              "history": [{"date": k + "-01", "close": round(v, 2)} for k, v in sorted(monthly.items())],
              "spark": [round(c, 2) for c in closes[-30:]]})
    snap["quote"] = q

def atr_pct(rows, n=14):
    trs = []
    for i in range(1, len(rows)):
        h, l, pc = rows[i]["high"], rows[i]["low"], rows[i-1]["close"]
        if h and l: trs.append(max(h-l, abs(h-pc), abs(l-pc)))
    return statistics.mean(trs[-n:]) / rows[-1]["close"] * 100 if trs else 0.0

def sec_latest(cik):
    d = json.loads(fetch(f"https://data.sec.gov/submissions/CIK{cik}.json", ua=SEC_UA))
    r = d["filings"]["recent"]
    for form, dt in zip(r["form"], r["filingDate"]):
        if form in ("10-Q", "10-K", "20-F", "6-K"): return form, dt
    raise ValueError("no periodic filing")


RSS_QUERIES = {"ai-memory":"HBM memory shortage Micron","copper":"copper shortage supply","uranium":"uranium supply shortage",
 "rare-earths":"rare earth export restrictions","grid-equipment":"transformer lead time shortage",
 "silver":"silver deficit supply","fertilizer":"fertilizer potash supply","shipping":"shipping strait disruption"}
RSS_TITLE_HE = {
 "Copper faces $332B mining investment gap as prices retreat from record highs - Anadolu Ajansı":"נחושת: פער השקעות בכרייה של 332 מיליארד דולר, והמחירים יורדים מהשיאים",
 "A Transformer Shortage Threatens the Age of Electricity - Carnegie Endowment for International Peace":"מחסור בשנאים מאיים על עידן החשמל",
 "Micron Just Revealed Why the AI Memory Shortage Could Last Longer Than Expected - Nasdaq":"מיקרון הסבירה למה מחסור זיכרון הבינה המלאכותית עלול להימשך יותר מהצפוי",
 "EXCLUSIVE: China weighs broader rare earth export curbs in showdown over US chip bill, sources say - Reuters":"סין שוקלת מגבלות רחבות יותר על יצוא מתכות נדירות, על רקע חוק השבבים האמריקאי",
 "Uranium market entering a structural deficit as demand grows - Benchmark Source":"שוק האורניום נכנס לגירעון מבני כשהביקוש גדל",
 "Silver Falls 63% From Record Despite a Sixth Straight Supply Deficit - Crux Investor":"הכסף ירד 63% מהשיא, למרות גירעון אספקה שישי ברציפות",
 "Potash prices in 2027: Why this fertilizer could offer farmers greater cost stability - AgroLatam":"מחירי האשלג ב־2027: למה הדשן הזה עשוי לתת לחקלאים יציבות גדולה יותר בעלויות",
 "Strait Of Hormuz Crisis: Uneven Gains And Rising Costs For Global Shipping Companies - Forbes Middle East":"משבר מצר הורמוז: רווחים לא אחידים ועלויות עולות לחברות שילוח עולמיות"}

def rss_pub(item):
    """Exact publication date from RSS/Atom item, or None (reject, never guess).
    Tries pubDate (RSS), published/updated (Atom), dc:date."""
    for tag in ("pubDate", "published", "updated",
                "{http://purl.org/dc/elements/1.1/}date", "date"):
        raw = (item.findtext(tag) or "").strip()
        if not raw: continue
        d = _pub_dt(raw)
        if d: return d
        try: return datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except Exception: continue
    return None

def stamp_source_date(ev, iso, origin_he):
    """Source publication date; time optional.

    Datetime with timezone -> label "25.12.2026, 14:30" (Israel).
    Date only -> label "25.12.2026" exactly as sourced, no timezone
    conversion and no invented time; the item is NOT deleted for that."""
    dt = parse_any_datetime(iso)
    if dt:
        ev["sourceDateIso"] = dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
        ev["sourceDateLabel"] = fmt_il_datetime(dt)
        ev["sourceDateVerified"] = True
        ev["sourceTimeVerified"] = True
        ev["dateStatusHe"] = "תאריך ושעת פרסום מאומתים מהמקור (שעון ישראל)"
    else:
        d = date.fromisoformat(str(iso)[:10])  # raises on garbage -> caller rejects
        ev["sourceDateIso"] = d.isoformat()
        ev["sourceDateLabel"] = f"{d.day:02d}.{d.month:02d}.{d.year}"
        ev["sourceDateVerified"] = True
        ev["sourceTimeVerified"] = False
        ev["dateStatusHe"] = "תאריך פרסום מאומת מהמקור; שעה לא צוינה במקור"
    ev["feedEligible"] = True
    ev["sourceDateOriginHe"] = origin_he
    return ev

def mark_reported(ev):
    """Auto-collected = reported, not yet checked: labelled, no score effect."""
    ev["checked"] = False
    ev["verificationLevel"] = "reported"
    ev["verificationLabelHe"] = "דווח, טרם נבדק"
    ev["scoreChanging"] = False
    return ev

def rss_events(board, now, fetch_fn=fetch):
    """Topic RSS headlines as reported (not yet checked) news.

    Gate: source + link + full publication date (time optional) + content
    beyond the headline. Labelled "דווח, טרם נבדק", never affects score.
    Deduped by URL/title/cluster; at most one new headline per topic/run."""
    return 0, []  # מקורות רשמיים בלבד: אין חדשות RSS
    events = board.setdefault("events", [])
    seen_url = {(e.get("sourceUrl") or "") for e in events}
    seen_title = {str(e.get("sourceTitle") or e.get("titleHe") or "").strip().lower() for e in events}
    seen_cluster = {e.get("clusterKey") for e in events if e.get("clusterKey")}
    topics = {t.get("slug"): t for t in board.get("topics", [])}
    next_id = max([int(e.get("id") or 0) for e in events] + [1000]) + 1
    added, failures = 0, []
    for slug, query in RSS_QUERIES.items():
        topic = topics.get(slug)
        if not topic:
            continue
        url = "https://news.google.com/rss/search?q=" + urllib.parse.quote(query) + "&hl=en-US&gl=US&ceid=US:en"
        try:
            root = ET.fromstring(fetch_fn(url, timeout=15))
        except Exception as e:
            failures.append(f"rss {slug}: {e}")
            continue
        for item in root.iter("item"):
            title = (item.findtext("title") or "").strip()
            link = (item.findtext("link") or "").strip()
            pub = rss_pub(item)
            src_el = item.find("source")
            src = (src_el.text.strip() if src_el is not None and src_el.text else "Google News RSS")
            if not title or not link or not pub:
                continue  # no source/link/date -> not displayed
            if pub > now + timedelta(hours=6):
                continue
            cluster = "rss-" + link[-40:]
            if link in seen_url or title.lower() in seen_title or cluster in seen_cluster:
                continue
            title_he = RSS_TITLE_HE.get(title, f"עדכון חדש בנושא {topic.get('nameHe')}")
            ev = {"id": next_id, "titleHe": title_he, "categoryHe": topic.get("nameHe"),
                  "whatChangedHe": f"דווח במקור: {title_he}. הטענה טרם נבדקה מול תוכן המקור.",
                  "whyImportantHe": f"קשור לנושא {topic.get('nameHe')}. מוצג כדיווח בלבד ולא משפיע על הציון עד בדיקה.",
                  "affectedTopics": [slug],
                  "tickers": [topic["ticker"]] if topic.get("ticker") else [],
                  "importance": 3, "clusterKey": cluster,
                  "sourceName": src, "sourceUrl": link, "sourceTitle": title,
                  "fetchedAt": now.isoformat().replace("+00:00", "Z")}
            next_id += 1
            stamp_source_date(ev, pub, "תאריך ושעת פרסום מה־RSS של המקור")
            mark_reported(ev)
            events.insert(0, ev)
            seen_url.add(link); seen_title.add(title.lower()); seen_cluster.add(cluster)
            added += 1
            break
    return added, failures


# --- Official updates only: government / central bank / energy agency ---
# Ben's rule (26.12.2026): updates come only from official announcements.
# These are the official RSS feeds of the Federal Reserve (monetary policy),
# the U.S. Energy Information Administration and the U.S. Department of
# Energy. Every item carries source + link + exact publication date, a
# Hebrew headline that says what happened, and the original title small
# underneath. Level is "reported, not yet checked": the announcement is
# official, but its content was not deep-checked, so it never moves a score.
OFFICIAL_FEEDS = [
    ("https://www.federalreserve.gov/feeds/press_monetary.xml",
     "הבנק המרכזי של ארה״ב (Federal Reserve)"),
    ("https://www.eia.gov/rss/todayinenergy.xml",
     "מנהל המידע האנרגטי של ארה״ב (EIA)"),
    ("https://www.energy.gov/rss/hgeo/2282977",
     "משרד האנרגיה של ארה״ב"),
]
# keyword -> (Hebrew headline, topics, tickers, why it matters)
OFFICIAL_KEYWORDS = [
    (("fomc statement",), "הבנק המרכזי בארה״ב פרסם החלטת ריבית",
     ["grid-equipment", "ai-memory"], ["GRID", "MU"],
     "הריבית קובעת כמה יקר לממן מפעלים ורשת חשמל. ריבית גבוהה יכולה לדחות הרחבת אספקה."),
    (("economic projections",), "הבנק המרכזי בארה״ב פרסם תחזיות כלכליות חדשות",
     ["grid-equipment", "ai-memory"], ["GRID", "MU"],
     "התחזיות מראות לאן הבנק המרכזי חושב שהריבית והכלכלה הולכות, וזה משפיע על מחיר הכסף לחברות."),
    (("minutes of",), "פורסמו פרוטוקולי הדיונים של הבנק המרכזי בארה״ב",
     ["grid-equipment"], ["GRID"],
     "הפרוטוקולים מראים איך מקבלי ההחלטות רואים את הכלכלה, ולכן לאן הריבית עשויה לזוז."),
    (("natural gas storage", "gas inventories", "gas storage"),
     "פורסם נתון רשמי על מלאי הגז הטבעי",
     ["fertilizer", "grid-equipment"], ["MOO", "NEE"],
     "מלאי גז נמוך אומר כרית ביטחון קטנה: מחיר הגז, הדשנים והחשמל יכול לקפוץ מהר."),
    (("nuclear",), "פורסם עדכון רשמי על חשמל גרעיני בארה״ב",
     ["uranium", "grid-equipment"], ["URA", "GRID"],
     "יותר חשמל גרעיני אומר יותר ביקוש לאורניום, ופחות לחץ על שאר מקורות החשמל."),
    (("diesel", "refiner", "petroleum", "crude oil", "oil inventories", "oil flows", "chokepoint"),
     "פורסם נתון רשמי על נפט ודלקים",
     ["shipping", "fertilizer"], ["SEA", "XOM", "CVX"],
     "נפט ודלקים יקרים מייקרים שילוח ודשנים, ומעלים הכנסות לחברות אנרגיה."),
    (("electricity", "generation", "grid", "power"),
     "פורסם נתון רשמי על חשמל ורשת החשמל",
     ["grid-equipment", "copper"], ["GRID", "COPX"],
     "ביקוש לחשמל הוא ביקוש לשנאים, כבלים ונחושת. כשהוא גדל מהר, המחסור בציוד מחמיר."),
    (("lng", "natural gas"), "פורסם עדכון רשמי על גז טבעי",
     ["fertilizer", "grid-equipment"], ["MOO", "NEE"],
     "גז הוא חומר גלם לדשנים ודלק לתחנות כוח. המחיר שלו קובע עלות ייצור."),
    (("critical mineral", "mining", "minerals"),
     "פורסם עדכון רשמי על מינרלים חיוניים",
     ["rare-earths", "copper"], ["REMX", "COPX"],
     "מינרלים חיוניים הם חומרי הגלם של מגנטים, שבבים ורשת חשמל. אספקה שלהם היא צוואר בקבוק."),
    (("coal",), "פורסם עדכון רשמי על פחם ואנרגיה",
     ["shipping"], ["SEA"],
     "פחם עדיין מייצר חלק מהחשמל בעולם, ומחירו משפיע על שילוח ועל עלות החשמל."),
]
OFFICIAL_FALLBACK = ("פורסמה הודעה רשמית חדשה על אנרגיה וכלכלה",
                     ["grid-equipment"], ["GRID"],
                     "הודעה רשמית מהגוף שמפרסם את הנתונים עצמו. הכותרת המקורית מוצגת מתחת.")

def official_updates(board, now, fetch_fn=fetch, draft_sink=None):
    """קבוצת הבוטים: אוסף מהעולם -> מאמת מקור רשמי -> מסנן רלוונטיות ->
    מונע כפילויות -> מתקן כותרות -> מפרסם -> בודק חוויית אתר. רק מקורות רשמיים רשומים,
    תאריך מדויק מהמקור, "דווח, טרם נבדק", בלי השפעה על ציון."""
    # בבדיקות מוזרק fetch_fn; בייצור fetch_fn הוא fetch הרגיל, ואז הבוטים
    # משתמשים בשליפה המאובטחת שלהם (בדיקת הפניות לדומיין לא רשמי).
    injected = fetch_fn if fetch_fn is not fetch else None
    added, failures, _stats = run_bot_team(
        board, now, stamp_source_date, mark_reported, fetch_fn=injected,
        draft_sink=draft_sink)
    # בוטים 1–4 החדשים, באישור בן 28.12.2026: אותה ריצה שעתית,
    # פרסום רק כ"דווח, טרם נבדק" ובלי השפעה על ציון (אין עדיין 5–9).
    chain_added, chain_failures = run_bot_chain14(
        board, now, fetch_fn=injected, draft_sink=draft_sink)
    return added + chain_added, failures + chain_failures

# --- Hourly company tracking (exposures + leaders + watchlist) ---
PRICE_ALERT_PCT = 3.0          # sharp daily move threshold, percent
RSS_MAX_AGE_HOURS = 48         # only fresh headlines become updates
SEC_FORMS = ("8-K", "10-Q", "10-K", "20-F", "6-K",
             "8-K/A", "10-Q/A", "10-K/A", "20-F/A", "6-K/A")  # כולל תיקונים
SEC_FIRST_SEEN_DAYS = 180       # טיוטות לאישור בן: חלון חצי שנה, תאריך גלוי על כל דוח
TICKER_ALIASES = {"TSMC": "TSM"}  # board label -> traded ticker
COMPANY_EN = {"MU": "Micron", "NVDA": "Nvidia", "TSM": "TSMC", "AMD": "AMD",
 "AVGO": "Broadcom", "ASML": "ASML", "SKHY": "SK hynix", "SIL": "silver miners ETF",
 "COPX": "copper miners ETF", "SEA": "shipping ETF", "GRID": "smart grid ETF",
 "GOOGL": "Alphabet", "AMZN": "Amazon", "MSFT": "Microsoft", "AAPL": "Apple",
 "XOM": "Exxon Mobil", "CVX": "Chevron", "NEE": "NextEra Energy",
 "CEG": "Constellation Energy", "GEV": "GE Vernova", "ETN": "Eaton",
 "PWR": "Quanta Services", "FCX": "Freeport-McMoRan", "BHP": "BHP",
 "RIO": "Rio Tinto", "NEM": "Newmont", "LMT": "Lockheed Martin", "RTX": "RTX",
 "GD": "General Dynamics", "RHM.DE": "Rheinmetall", "LLY": "Eli Lilly",
 "NVO": "Novo Nordisk", "PFE": "Pfizer", "AZN": "AstraZeneca", "JPM": "JPMorgan",
 "BAC": "Bank of America", "IBN": "ICICI Bank", "HDB": "HDFC Bank"}

def fix_known_hebrew(obj):
    """מתקן ניסוח שבור שכבר נוצר בעבר (למשל «להשוק» מהדבקת ל+השוק)."""
    if isinstance(obj, str):
        return obj.replace("להשוק", "לשוק")
    if isinstance(obj, dict):
        return {k: fix_known_hebrew(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [fix_known_hebrew(v) for v in obj]
    return obj

def tracked_companies(board):
    """Every company we must follow: exposures, market leaders, watchlist.
    One entry per traded ticker; topics/roles merged, nothing invented."""
    out = {}
    def add(ticker, name, topic_slug=None, topic_name=None):
        if not ticker: return
        tk = TICKER_ALIASES.get(str(ticker).strip().upper(), str(ticker).strip().upper())
        c = out.setdefault(tk, {"ticker": tk, "nameHe": name or tk, "topics": [], "topicNames": []})
        if name and (c["nameHe"] == tk or len(str(name)) > len(c["nameHe"])): c["nameHe"] = name
        if topic_slug and topic_slug not in c["topics"]: c["topics"].append(topic_slug)
        if topic_name and topic_name not in c["topicNames"]: c["topicNames"].append(topic_name)
    valid_topics = {t.get("slug") for t in board.get("topics", [])}
    for x in board.get("exposures", []):
        add(x.get("ticker"), x.get("nameHe"),
            x.get("topicSlug") if x.get("topicSlug") in valid_topics else None, x.get("topicNameHe"))
    for m in board.get("markets", []):
        for l in (m.get("snapshot") or {}).get("leaders", []):
            add(l.get("ticker"), l.get("name"), None, m.get("nameHe"))
    for w in (board.get("seedWatchlist") or []) + (board.get("watchlist") or []):
        if isinstance(w, dict): add(w.get("ticker"), w.get("nameHe"))
    return [out[k] for k in sorted(out)]

def _pub_dt(text):
    try:
        d = parsedate_to_datetime(text)
        return d.astimezone(timezone.utc) if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except Exception:
        return None

def company_events(board, now, get_rows, fetch_fn=fetch, draft_sink=None):
    """Add an update only when something relevant actually happened.
    Returns (added, failures, stats). Deduped; Hebrew title; source+date;
    auto-collected items are rejected at the deep-check gate and never displayed."""
    companies = tracked_companies(board)
    state = board.setdefault("companyTracking", {}).setdefault("companies", {})
    events = board.setdefault("events", [])
    seen_url = {(e.get("sourceUrl") or "") for e in events}
    seen_title = {str(e.get("sourceTitle") or e.get("titleHe") or "").strip().lower() for e in events}
    seen_cluster = {e.get("clusterKey") for e in events if e.get("clusterKey")}
    next_id = max([int(e.get("id") or 0) for e in events] + [2000]) + 1
    added, failures = 0, []
    stats = {"tracked": len(companies), "rss": 0, "price": 0, "sec": 0}
    def push(ev):
        # איסוף אוטומטי = "דווח, טרם נבדק": מוצג עם תווית, לא משפיע על ציון.
        # חובה מקור+קישור+תאריך (שעה רשות) ותוכן מעבר לכותרת.
        if not (ev.get("sourceName") and str(ev.get("sourceUrl") or "").startswith("http")
                and ev.get("sourceDateIso") and ev.get("titleHe")
                and (ev.get("whatChangedHe") or ev.get("whyImportantHe"))):
            return False
        mark_reported(ev)
        nonlocal added, next_id
        if ev["clusterKey"] in seen_cluster or (ev["sourceUrl"] and ev["sourceUrl"] in seen_url): return False
        if str(ev.get("sourceTitle") or "").strip().lower() in seen_title: return False
        ev["id"] = next_id; next_id += 1
        ev.setdefault("scoreChanging", False)
        ev["fetchedAt"] = now.isoformat().replace("+00:00", "Z")
        if draft_sink is not None:
            draft_sink.append(ev)  # טיוטה לאישור בן, לא לאתר
        else:
            events.insert(0, ev)
        seen_cluster.add(ev["clusterKey"]); seen_url.add(ev["sourceUrl"])
        seen_title.add(str(ev.get("sourceTitle") or "").strip().lower())
        added += 1
        return True
    def base(c, kind):
        return {"categoryHe": (c["topicNames"][0] if c["topicNames"] else "מעקב חברות"),
                "affectedTopics": c["topics"], "tickers": [c["ticker"]],
                "whatChangedHe": "", "whyImportantHe":
                f"{c['nameHe']} ({c['ticker']}) במעקב. נושאים קשורים: "
                + (", ".join(c["topicNames"]) if c["topicNames"] else "מעקב חברות")
                + "."}
    # 1) Sharp price move (also refreshes extraQuotes for every tracked company)
    quotes = board.setdefault("extraQuotes", {})
    for c in companies:
        tk = c["ticker"]; rows = get_rows(tk)
        if not rows: continue
        closes = [r["close"] for r in rows]
        price, chg, pdate = round(closes[-1], 2), round(pct(closes, 1), 2), rows[-1]["date"]
        old = quotes.get(tk) or {}
        if old.get("dividendPerShare") and old.get("priceDate") == pdate:
            chg = old.get("changePercent", chg)  # dividend day: total change, not raw drop
        else:
            for k in ("dividendPerShare", "dividendExDate", "dividendLabelHe",
                      "dividendSourceTypeHe", "prevClose", "rawChangePercent"):
                old.pop(k, None)
            old.update({"ticker": tk, "nameHe": c["nameHe"], "price": price,
                        "changePercent": chg, "priceDate": pdate,
                        "sourceName": "Yahoo Finance (מושהה)",
                        "sourceUrl": f"https://finance.yahoo.com/quote/{urllib.parse.quote(tk)}",
                        "sourceDateLabel": pdate})
            old.pop("dateStatusHe", None)
            quotes[tk] = old
        st = state.setdefault(tk, {"nameHe": c["nameHe"]})
        st.update({"nameHe": c["nameHe"], "lastPrice": price,
                   "lastChangePercent": chg, "priceDate": pdate})
        if abs(chg) >= PRICE_ALERT_PCT and st.get("lastPriceAlertDate") != pdate:
            direction = "עלתה" if chg > 0 else "ירדה"
            ev = base(c, "price")
            ev.update({"titleHe": f"{c['nameHe']} ({tk}) {direction} בחדות היום: {chg:+.2f}%",
                       "whatChangedHe": f"המחיר זז {chg:+.2f}% ביום המסחר {pdate}, מעל סף ההתראה של {PRICE_ALERT_PCT:.0f}%.",
                       "importance": 4 if abs(chg) >= 5 else 3,
                       "clusterKey": f"price-{tk}-{pdate}",
                       "sourceName": "Yahoo Finance (מושהה)",
                       "sourceUrl": f"https://finance.yahoo.com/quote/{urllib.parse.quote(tk)}",
                       "sourceTitle": f"{tk} {chg:+.2f}% on {pdate}"})
            try: stamp_source_date(ev, pdate, "תאריך יום המסחר מהמקור (בלי שעת פרסום)")
            except Exception: continue
            if push(ev): stats["price"] += 1; st["lastPriceAlertDate"] = pdate
    # 2) New relevant RSS headline per company (fresh only, title must name it)
    rss_fail = []
    for c in []:  # מקורות רשמיים בלבד: אין RSS חברות
        if stats["rss"] >= 12: break  # feed, not noise: cap new headlines per run
        tk, en = c["ticker"], COMPANY_EN.get(c["ticker"], c["nameHe"])
        q = f'"{en}" stock' if " " in en else f"{en} {tk} stock"
        url = "https://news.google.com/rss/search?q=" + urllib.parse.quote(q) + "&hl=en-US&gl=US&ceid=US:en"
        try:
            root = ET.fromstring(fetch_fn(url, timeout=15))
        except Exception as e:
            rss_fail.append(f"{tk}: {e}"); continue
        names = {en.lower(), tk.lower(), tk.split(".")[0].lower()}
        for item in root.iter("item"):
            title = (item.findtext("title") or "").strip()
            link = (item.findtext("link") or "").strip()
            pub = rss_pub(item)  # exact source date or reject below
            src_el = item.find("source")
            src = (src_el.text.strip() if src_el is not None and src_el.text else "Google News RSS")
            if not title or not link or not pub: continue
            if now - pub > timedelta(hours=RSS_MAX_AGE_HOURS) or pub > now + timedelta(hours=6): continue
            if not any(re.search(r"(?<![a-z0-9])" + re.escape(n) + r"(?![a-z0-9])", title.lower()) for n in names): continue
            if link in seen_url or title.lower() in seen_title: continue
            ev = base(c, "rss")
            ev.update({"titleHe": RSS_TITLE_HE.get(title, f"עדכון חדש על {c['nameHe']} ({tk})"),
                       "whatChangedHe": f"דווח במקור על {c['nameHe']} ({tk}): כותרת חדשה מה־RSS. הטענה טרם נבדקה מול תוכן המקור.",
                       "importance": 3, "clusterKey": "company-rss-" + link[-40:],
                       "sourceName": src, "sourceUrl": link, "sourceTitle": title})
            stamp_source_date(ev, pub, "תאריך ושעת פרסום מה־RSS של המקור")
            if push(ev):
                stats["rss"] += 1
                state.setdefault(tk, {}).update({"lastRssUrl": link, "lastRssDate": pub.isoformat()})
            break  # one new headline per company per run
    if rss_fail:
        failures.append(f"company RSS failed for {len(rss_fail)}/{len(companies)}: " + "; ".join(rss_fail[:3]))
    # 3) New SEC filing (CIK from SEC's own ticker map; state prevents repeats)
    try:
        cik_map = {str(v.get("ticker", "")).upper(): str(v["cik_str"]).zfill(10)
                   for v in json.loads(fetch_fn("https://www.sec.gov/files/company_tickers.json", ua=SEC_UA, timeout=20)).values()}
    except Exception as e:
        cik_map = {}; failures.append(f"SEC ticker map: {e}")
    sec_fail = []
    import time as _time
    # הרחבת כמות ממקור מאושר אחד: SEC. כל חברות התחומים שכבר באתר
    # (domains.json) נכנסות למעקב דיווחים, בלי דומיינים חדשים.
    sec_companies = {c["ticker"]: c for c in companies}
    try:
        for dom in json.loads((ROOT / "domains.json").read_text(
                encoding="utf-8")).get("domains", []):
            for t in dom.get("tickers", []):
                tk = str(t.get("ticker") or "").upper()
                if tk and "." not in tk and tk not in sec_companies:
                    sec_companies[tk] = {
                        "ticker": tk, "nameHe": t.get("nameHe") or tk,
                        "topics": [], "topicNames": [dom.get("nameHe") or ""]}
    except Exception as e:
        failures.append(f"domains SEC expansion: {e}")
    stats["secTracked"] = len(sec_companies)
    for c in sec_companies.values():
        tk, cik = c["ticker"], cik_map.get(c["ticker"])
        if not cik: continue  # foreign/ETF without SEC CIK: no filing invented
        _time.sleep(0.2)  # SEC fair access: לכל היותר 5 בקשות/שנייה מצידנו
        try:
            d = json.loads(fetch_fn(f"https://data.sec.gov/submissions/CIK{cik}.json", ua=SEC_UA, timeout=15))
        except Exception as e:
            sec_fail.append(f"{tk}: {e}")
            if "403" in str(e) or "429" in str(e):
                sec_fail.append("SEC עצר אותנו (403/429): מפסיקים את ריצת ה־SEC, לא מנסים שוב")
                break
            continue
        r = d.get("filings", {}).get("recent", {})
        st = state.setdefault(tk, {"nameHe": c["nameHe"]})
        seen_acc = list(st.get("seenSecAccessions") or
                        ([st["lastSecAccession"]] if st.get("lastSecAccession") else []))
        first_run = not seen_acc
        new_acc = []
        _n = len(r.get("form", []))
        def _col(name):
            return list(r.get(name, [])) + [None] * _n
        for form, fdate, acc, doc, accepted, items, report_date, doc_desc in zip(
                r.get("form", []), _col("filingDate"),
                _col("accessionNumber"), _col("primaryDocument"),
                _col("acceptanceDateTime"), _col("items"),
                _col("reportDate"), _col("primaryDocDescription")):
            if form not in SEC_FORMS: continue
            if acc in seen_acc: break  # הגענו לדיווח מוכר: כל מה שמתחתיו ישן יותר
            new_acc.append(acc)
            if len(new_acc) > 10: break  # תקרה לריצה לטיוטה
            fresh = False
            try: fresh = (now.date() - date.fromisoformat(fdate)).days <= SEC_FIRST_SEEN_DAYS
            except Exception: pass
            if first_run and not fresh:
                continue  # ריצה ראשונה: רק דיווח טרי, לא היסטוריה
            ev = base(c, "sec")
            ev.update({"titleHe": f"דוח חדש של {c['nameHe']} ({tk}): טופס {form}",
                       "whatChangedHe": f"החברה הגישה דוח {form} ל־SEC בתאריך {fdate}.",
                       "importance": 4 if form.split("/")[0] in ("10-Q", "10-K", "20-F") else 3,
                       "clusterKey": f"sec-{tk}-{acc}",
                       "sourceName": "SEC EDGAR (רשות ניירות הערך של ארה״ב)",
                       "sourceGuid": acc, "officialVerified": True,
                       "sourceDomain": "www.sec.gov", "sourceKind": "regulator",
                       "officialVerificationHe": "מקור רשמי מאומת: דיווח SEC EDGAR עם מזהה דיווח ייחודי ותאריך קבלה מהמקור.",
                       # עמוד אינדקס הדיווח קריא תמיד; המסמך הראשי לפעמים XML גולמי.
                       "sourceUrl": f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{acc.replace('-', '')}/{acc}-index.htm",
                       # מטא־נתונים רשמיים של הדיווח: מהם בוט הכותרות
                       # בונה כותרת עם משמעות, בלי לקרוא פרשנות לתוכו.
                       "secForm": form,
                       "secItems": [i.strip() for i in str(items or "").split(",") if i.strip()],
                       "secReportDate": report_date or None,
                       "secPrimaryDocDescription": doc_desc or None,
                       "sourceTitle": f"{tk} {form} filed {fdate}"
                       + (f" items {items}" if items else "")
                       + (f" period {report_date}" if report_date else "")})
            try: stamp_source_date(ev, accepted or fdate, "תאריך ושעת קבלה ב־SEC EDGAR" if accepted else "תאריך הגשה ל־SEC EDGAR")
            except Exception: continue
            if push(ev): stats["sec"] += 1
        if new_acc:
            st.update({"lastSecAccession": new_acc[0],
                       "seenSecAccessions": (new_acc + seen_acc)[:20]})
    if sec_fail:
        failures.append(f"company SEC failed for {len(sec_fail)}: " + "; ".join(sec_fail[:3]))
    board["companyTracking"]["updatedAt"] = now.isoformat().replace("+00:00", "Z")
    board["companyTracking"]["stats"] = stats
    return added, failures, stats


# --- Serious free economics layer: FRED public CSV + EIA (via FRED) ---
# No API key, no spending. Values are never invented: a failed fetch keeps
# the previous indicator and records the failure.
ECON_SERIES = [
 # id, nameHe, unitHe, transform, sourceName, topics, tickers, whyHe
 ("DFF", "ריבית הבנק המרכזי בארה״ב", "%", "level", "FRED / Federal Reserve",
  ["grid-equipment", "ai-memory"], ["GRID", "MU"],
  "ריבית גבוהה מייקרת מימון לפרויקטי חשמל ומפעלי שבבים, ולכן יכולה לדחות הרחבת אספקה."),
 ("DGS10", "תשואת אג״ח ממשלתי אמריקאי ל־10 שנים", "%", "level", "FRED / U.S. Treasury",
  ["grid-equipment", "ai-memory"], ["GRID", "MU"],
  "זו עלות הכסף ארוכת הטווח: כשהיא עולה, פרויקטים גדולים כמו רשת חשמל ומפעלי שבבים יקרים יותר למימון."),
 ("CPIAUCSL", "אינפלציה בארה״ב (מדד מחירים לצרכן, שינוי שנתי)", "% בשנה", "yoy", "FRED / BLS",
  ["copper", "fertilizer", "shipping"], ["COPX", "MOO", "SEA"],
  "אינפלציה גבוהה לוחצת על הבנק המרכזי להשאיר ריבית גבוהה ומייקרת חומרי גלם ושילוח לחברות."),
 ("UNRATE", "אבטלה בארה״ב", "%", "level", "FRED / BLS",
  ["ai-memory", "copper"], ["MU", "COPX"],
  "אבטלה נמוכה אומרת ביקוש חזק ועובדים קשים לגיוס במפעלים; עלייה חדה מסמנת האטה בביקוש."),
 ("INDPRO", "ייצור תעשייתי בארה״ב (שינוי שנתי)", "% בשנה", "yoy", "FRED / Federal Reserve",
  ["copper", "rare-earths", "grid-equipment"], ["COPX", "REMX", "GRID"],
  "כשמפעלים מייצרים יותר, הם צורכים יותר נחושת, מתכות וציוד חשמל — ביקוש ישיר למחסורים שאנחנו עוקבים אחריהם."),
 ("PCOPPUSDM", "מחיר נחושת עולמי", "דולר לטון", "level", "FRED / IMF",
  ["copper", "grid-equipment"], ["COPX", "FCX"],
  "מחיר הנחושת הוא הלב של מחסור הנחושת: עלייה מתמשכת מעלה רווח לכורים ועלות ליצרני כבלים ורשת."),
 ("PALUMUSDM", "מחיר אלומיניום עולמי", "דולר לטון", "level", "FRED / IMF",
  ["grid-equipment", "shipping"], ["GRID", "SEA"],
  "אלומיניום הוא חומר מרכזי בכבלי חשמל ובתעשייה; מחירו משפיע על עלות הרחבת רשת החשמל."),
 ("DCOILWTICO", "מחיר נפט WTI", "דולר לחבית", "level", "EIA (דרך FRED)",
  ["shipping", "fertilizer"], ["SEA", "XOM", "CVX"],
  "נפט יקר מייקר שילוח ודשנים ומעלה הכנסות לחברות אנרגיה; זול עושה את ההפך."),
 ("DHHNGSP", "מחיר גז טבעי Henry Hub", "דולר ל־MMBtu", "level", "EIA (דרך FRED)",
  ["fertilizer", "grid-equipment"], ["MOO", "NEE"],
  "גז הוא חומר גלם לדשנים ודלק לתחנות כוח; מחירו קובע עלות ייצור דשן וחשמל."),
 ("WCESTUS1", "מלאי נפט גולמי מסחרי בארה״ב (בלי רזרבה אסטרטגית)", "אלף חביות", "level", "EIA (דרך FRED)",
  ["shipping"], ["SEA", "XOM", "CVX"],
  "מלאי נמוך אומר כרית ביטחון קטנה: כל תקלת אספקה מזיזה את מחיר הנפט חזק יותר."),
]

def _fred_rows(series_id, fetch_fn, today):
    start = (today - timedelta(days=3 * 366)).isoformat()
    url = f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={series_id}&cosd={start}"
    text = fetch_fn(url, timeout=10).decode("utf-8", "replace")
    rows = []
    for line in text.splitlines()[1:]:
        parts = line.strip().split(",")
        if len(parts) < 2 or parts[1] in ("", "."):
            continue
        try:
            rows.append((parts[0], float(parts[1])))
        except ValueError:
            continue
    if len(rows) < 2:
        raise ValueError(f"only {len(rows)} observations")
    return rows

def economy_layer(board, now, fetch_fn=fetch, draft_sink=None):
    """Refresh serious macro/commodity indicators; feed only on new print."""
    state = board.setdefault("economy", {}).setdefault("state", {})
    prev_ind = {i.get("id"): i for i in (board.get("economy") or {}).get("indicators", [])}
    indicators, failures, added = [], [], 0
    events = board.setdefault("events", [])
    seen_cluster = {e.get("clusterKey") for e in events if e.get("clusterKey")}
    next_id = max([int(e.get("id") or 0) for e in events] + [3000]) + 1
    valid_topics = {t.get("slug") for t in board.get("topics", [])}
    from concurrent.futures import ThreadPoolExecutor
    def _get(spec):
        try: return spec[0], _fred_rows(spec[0], fetch_fn, now.date()), None
        except Exception as e: return spec[0], None, e
    with ThreadPoolExecutor(max_workers=5) as ex:
        fetched = {sid: (rows, err) for sid, rows, err in ex.map(_get, ECON_SERIES)}
    for sid, name, unit, transform, source, topics, tickers, why in ECON_SERIES:
        rows, err = fetched[sid]
        if err is not None:
            e = err
            failures.append(f"economy {sid}: {e}")
            if sid in prev_ind:
                indicators.append(prev_ind[sid])  # keep last verified value
            continue
        if transform == "yoy":
            # monthly index: compare with observation ~12 months earlier
            cur_date, cur_raw = rows[-1]
            target = (date.fromisoformat(cur_date) - timedelta(days=365)).isoformat()
            base = min(rows, key=lambda r: abs((date.fromisoformat(r[0]) - date.fromisoformat(target)).days))
            if abs((date.fromisoformat(base[0]) - date.fromisoformat(target)).days) > 45 or not base[1]:
                failures.append(f"economy {sid}: no year-ago base")
                if sid in prev_ind: indicators.append(prev_ind[sid])
                continue
            value = round((cur_raw / base[1] - 1) * 100, 2)
            # previous YoY for change display
            p_date, p_raw = rows[-2]
            p_target = (date.fromisoformat(p_date) - timedelta(days=365)).isoformat()
            p_base = min(rows, key=lambda r: abs((date.fromisoformat(r[0]) - date.fromisoformat(p_target)).days))
            prev_value = round((p_raw / p_base[1] - 1) * 100, 2) if p_base[1] else None
            obs_date, prev_date = cur_date, p_date
        else:
            obs_date, value = rows[-1][0], round(rows[-1][1], 4)
            prev_date, prev_value = rows[-2][0], round(rows[-2][1], 4)
        ind = {"id": sid, "nameHe": name, "value": value, "unitHe": unit,
               "date": obs_date, "prevValue": prev_value, "prevDate": prev_date,
               "change": round(value - prev_value, 4) if prev_value is not None else None,
               "sourceName": source,
               "sourceUrl": f"https://fred.stlouisfed.org/series/{sid}",
               "whyHe": why,
               "affectedTopics": [t for t in topics if t in valid_topics],
               "tickers": tickers}
        indicators.append(ind)
        last_seen = state.get(sid, {}).get("lastDate")
        state[sid] = {"lastDate": obs_date, "lastValue": value}
        cluster = f"econ-{sid}-{obs_date}"
        # Feed ONLY on a genuinely new publication; first sighting seeds silently.
        # Daily series print every day: feed only on a material move, not noise.
        material = True
        if sid in ("DFF", "DGS10"):
            material = abs(ind["change"] or 0) >= 0.05
        elif sid in ("DCOILWTICO", "DHHNGSP"):
            material = bool(prev_value) and abs((ind["change"] or 0) / prev_value * 100) >= 1.0
        # נתון רשמי חדש: הטענה (הערך) נמצאה במקור, לכן רמת "נבדק".
        # תאריך בלבד (בלי שעה) תקין; לא משנה ציון לבדו.
        if last_seen and obs_date != last_seen and material and cluster not in seen_cluster:
            ev = {"id": next_id, "titleHe": f"{name}: {value} {unit}",
                  "categoryHe": "כלכלה",
                  "whatChangedHe": f"פורסם נתון רשמי חדש: {name} עומד על {value} {unit} נכון ל־{obs_date}, לעומת {prev_value} {unit} ב־{prev_date}. הערך נלקח ישירות מהמקור הרשמי.",
                  "whyImportantHe": why + " הנתון עצמו נבדק מול המקור; הוא לא משנה ציון לבדו.",
                  "affectedTopics": ind["affectedTopics"], "tickers": tickers,
                  "importance": 3, "clusterKey": cluster, "checked": True,
                  "verificationLevel": "checked", "verificationLabelHe": "נבדק",
                  "scoreChanging": False,
                  "sourceName": source, "sourceUrl": ind["sourceUrl"],
                  "sourceTitle": f"{sid} {obs_date}",
                  "fetchedAt": now.isoformat().replace("+00:00", "Z")}
            next_id += 1
            stamp_source_date(ev, obs_date, "תאריך הנתון הרשמי מהמקור (בלי שעת פרסום)")
            if draft_sink is not None:
                draft_sink.append(ev)
            else:
                events.insert(0, ev)
            seen_cluster.add(cluster)
            added += 1
    # Commodity indices already verified in the board (topic quotes)
    commodity = []
    for t in board.get("topics", []):
        q = (t.get("snapshot") or {}).get("quote") or {}
        if t.get("ticker") and q.get("price") is not None:
            commodity.append({"topicSlug": t.get("slug"), "nameHe": t.get("nameHe"),
                              "ticker": t["ticker"], "price": q["price"],
                              "changePercent": q.get("changePercent"),
                              "date": str(q.get("asOf") or "")[:10],
                              "sourceName": "Yahoo Finance (מושהה)",
                              "sourceUrl": f"https://finance.yahoo.com/quote/{urllib.parse.quote(t['ticker'])}",
                              "whyHe": "מדד הסחורה/התחום מהמאגר: מראה אם השוק כבר מתמחר את המחסור."})
    board["economy"].update({"updatedAt": now.isoformat().replace("+00:00", "Z"),
                             "indicators": indicators, "commodityIndices": commodity,
                             "noteHe": "נתוני כלכלה רשמיים וחינמיים (FRED/EIA) עם מקור ותאריך. לא משנה ציון לבד."})
    return added, failures, {"indicators": len(indicators), "commodityIndices": len(commodity)}


# --- Relevance radar: catch a new strengthening theme outside the watchlist ---
# Scans sector/commodity ETFs, theme baskets (e.g. plastics) and market
# leaders for abnormal moves. Alert = reported, not yet checked; a reason is
# quoted only from a fresh sourced headline, never invented; no score effect.
RADAR_COMMODITIES = [  # ticker, nameHe
    ("GLD", "זהב"), ("SLV", "כסף"), ("USO", "נפט"), ("UNG", "גז טבעי"),
    ("DBA", "סחורות חקלאיות"), ("COPX", "כורי נחושת"), ("URA", "אורניום"),
    ("REMX", "מתכות נדירות"), ("SIL", "כורי כסף"), ("MOO", "דשנים וחקלאות"),
    ("SEA", "שילוח ימי"), ("GRID", "רשת חשמל"), ("SMH", "שבבים"),
]
RADAR_THEMES = [  # key, nameHe, basket tickers, RSS query, title keywords (en)
    ("plastics", "פלסטיק ופטרוכימיה", ["LYB", "DOW", "WLK", "EMN", "CE"],
     "plastic resin petrochemical prices supply", ["plastic", "resin", "petrochemical", "polyethylene"]),
    ("lithium", "ליתיום וסוללות", ["LIT", "ALB", "SQM"],
     "lithium prices supply shortage", ["lithium"]),
    ("solar", "אנרגיה סולארית", ["TAN", "ENPH", "FSLR"],
     "solar panel prices supply", ["solar"]),
    ("water", "מים ותשתיות מים", ["PHO", "AWK", "XYL"],
     "water infrastructure spending", ["water"]),
    ("cyber", "אבטחת סייבר", ["HACK", "CRWD", "PANW"],
     "cybersecurity spending demand", ["cyber", "cybersecurity"]),
    ("biotech", "ביוטכנולוגיה", ["XBI", "REGN", "VRTX"],
     "biotech drug approval FDA", ["biotech", "fda"]),
    ("airlines", "תעופה", ["JETS", "DAL", "UAL"],
     "airline fares demand fuel costs", ["airline", "airlines"]),
    ("homebuilders", "בניית בתים", ["XHB", "DHI", "LEN"],
     "homebuilder housing starts demand", ["homebuilder", "housing"]),
    ("steel", "פלדה", ["SLX", "NUE", "STLD"],
     "steel prices tariffs supply", ["steel"]),
    ("defense", "ביטחון וחלל", ["ITA", "LMT", "RTX"],
     "defense spending contracts", ["defense", "military"]),
]
RADAR_MAX_ALERTS = 15        # feed, not noise: strongest moves only per run
RADAR_ETF_1D, RADAR_ETF_5D, RADAR_ETF_REL5 = 2.5, 6.0, 4.0
RADAR_STOCK_1D, RADAR_STOCK_5D, RADAR_STOCK_REL5 = 5.0, 10.0, 8.0
RADAR_THEME_1D, RADAR_THEME_5D = 3.0, 5.0

def _move_metrics(rows, bench_d5):
    closes = [r["close"] for r in rows]
    d5 = round(pct(closes, 5), 2)
    return {"price": round(closes[-1], 2), "priceDate": rows[-1]["date"],
            "change1dPercent": round(pct(closes, 1), 2), "change5dPercent": d5,
            "change20dPercent": round(pct(closes, 20), 2),
            "relative5dVsVooPercent": round(d5 - bench_d5, 2)}

def _radar_reason(query, keywords, now, fetch_fn):
    return None  # מקורות רשמיים בלבד
    """Fresh sourced headline near the move, or None. A headline is reported
    as reported at the time, never claimed as the proven cause."""
    url = "https://news.google.com/rss/search?q=" + urllib.parse.quote(query) + "&hl=en-US&gl=US&ceid=US:en"
    root = ET.fromstring(fetch_fn(url, timeout=15))
    for item in root.iter("item"):
        title = (item.findtext("title") or "").strip()
        link = (item.findtext("link") or "").strip()
        pub = rss_pub(item)
        if not title or not link or not pub:
            continue
        if now - pub > timedelta(days=7) or pub > now + timedelta(hours=6):
            continue
        if keywords and not any(k in title.lower() for k in keywords):
            continue
        src_el = item.find("source")
        src = (src_el.text.strip() if src_el is not None and src_el.text else "Google News RSS")
        return {"sourceName": src, "sourceUrl": link, "sourceTitle": title,
                "sourceDateLabel": f"{pub.day:02d}.{pub.month:02d}.{pub.year}"}
    return None

def relevance_radar(board, now, get_rows, fetch_fn=fetch, draft_sink=None):
    """Scan beyond the fixed watchlist for abnormal sector/commodity/theme/
    leader moves. Returns (added, failures, stats). Deduped by key+trading
    day; alerts are reported-not-checked and never change a score."""
    events = board.setdefault("events", [])
    seen_cluster = {e.get("clusterKey") for e in events if e.get("clusterKey")}
    radar = board.setdefault("relevanceRadar", {})
    state = radar.setdefault("state", {})
    bench_rows = get_rows("VOO")
    bench_d5 = round(pct([r["close"] for r in bench_rows], 5), 2) if bench_rows else 0.0
    candidates, scanned = [], 0
    def consider(key, kind, name_he, tickers, metrics, strength, query, keywords, topic_slug=None):
        if state.get(key, {}).get("lastAlertDate") == metrics["priceDate"]:
            return
        if f"radar-{key}-{metrics['priceDate']}" in seen_cluster:
            return
        candidates.append({"key": key, "kind": kind, "nameHe": name_he,
                           "tickers": tickers, "metrics": metrics,
                           "strength": strength, "query": query,
                           "keywords": keywords, "topicSlug": topic_slug})
    # 1) Sector ETFs (method sectors, broad market excluded) + commodities
    etfs = {}
    for s in (board.get("method") or {}).get("sectors", []):
        if s.get("ticker") and s["ticker"] != "VOO":
            etfs[s["ticker"]] = s.get("nameHe") or s["ticker"]
    for tk, name in RADAR_COMMODITIES:
        etfs.setdefault(tk, name)
    for tk, name in sorted(etfs.items()):
        rows = get_rows(tk); scanned += 1
        if not rows:
            continue
        m = _move_metrics(rows, bench_d5)
        if (abs(m["change1dPercent"]) >= RADAR_ETF_1D or abs(m["change5dPercent"]) >= RADAR_ETF_5D
                or abs(m["relative5dVsVooPercent"]) >= RADAR_ETF_REL5):
            consider(f"etf-{tk}", "sector-commodity", name, [tk], m,
                     max(abs(m["change5dPercent"]), abs(m["change1dPercent"]) * 2),
                     f"{name} {tk} ETF stock market", [tk.lower()])
    # 2) Theme baskets: a new theme strengthening (e.g. plastics) is caught
    #    even when no single tracked company moved enough on its own.
    for key, name, basket, query, keywords in RADAR_THEMES:
        members = []
        for tk in basket:
            rows = get_rows(tk); scanned += 1
            if rows:
                members.append((tk, _move_metrics(rows, bench_d5)))
        if len(members) < 2:
            continue
        avg1 = round(statistics.mean(m["change1dPercent"] for _, m in members), 2)
        avg5 = round(statistics.mean(m["change5dPercent"] for _, m in members), 2)
        same_dir = sum(1 for _, m in members if (m["change5dPercent"] > 0) == (avg5 > 0))
        if (abs(avg5) >= RADAR_THEME_5D or abs(avg1) >= RADAR_THEME_1D) and same_dir * 2 >= len(members):
            m = dict(members[0][1])
            m.update({"change1dPercent": avg1, "change5dPercent": avg5,
                      "relative5dVsVooPercent": round(avg5 - bench_d5, 2),
                      "basketMembers": [tk for tk, _ in members],
                      "membersUp5d": sum(1 for _, mm in members if mm["change5dPercent"] > 0)})
            consider(f"theme-{key}", "theme", name, [tk for tk, _ in members], m,
                     max(abs(avg5), abs(avg1) * 2), query, keywords)
    # 3) Market leaders: bigger bar than company tracking (which alerts at
    #    3% daily); radar adds the 5-day / relative-strength view.
    tracked = {c["ticker"] for c in tracked_companies(board)}
    leaders = {}
    for mk in board.get("markets", []):
        for l in (mk.get("snapshot") or {}).get("leaders", []):
            if l.get("ticker"):
                leaders[TICKER_ALIASES.get(l["ticker"].upper(), l["ticker"].upper())] = l.get("name") or l["ticker"]
    for tk, name in sorted(leaders.items()):
        rows = get_rows(tk); scanned += 1
        if not rows:
            continue
        m = _move_metrics(rows, bench_d5)
        if f"price-{tk}-{m['priceDate']}" in seen_cluster:
            continue  # company tracking already alerted this move today
        if (abs(m["change1dPercent"]) >= RADAR_STOCK_1D or abs(m["change5dPercent"]) >= RADAR_STOCK_5D
                or abs(m["relative5dVsVooPercent"]) >= RADAR_STOCK_REL5):
            consider(f"leader-{tk}", "leader", name, [tk], m,
                     max(abs(m["change5dPercent"]), abs(m["change1dPercent"]) * 2),
                     f'"{COMPANY_EN.get(tk, name)}" stock', [tk.lower(), COMPANY_EN.get(tk, name).lower()])
    # Strongest first, capped; reason lookup only for alerts that will show.
    candidates.sort(key=lambda c: -c["strength"])
    added, failures = 0, []
    next_id = max([int(e.get("id") or 0) for e in events] + [4000]) + 1
    for c in candidates[:RADAR_MAX_ALERTS]:
        m, tk0 = c["metrics"], c["tickers"][0]
        direction = "מתחזק" if m["change5dPercent"] > 0 else "נחלש"
        if c["kind"] == "theme":
            title = f"רדאר: {c['nameHe']} {direction} — {m['change5dPercent']:+.1f}% בחמישה ימי מסחר"
            what = (f"סל {c['nameHe']} ({', '.join(c['tickers'])}) זז בממוצע {m['change1dPercent']:+.2f}% היום "
                    f"ו־{m['change5dPercent']:+.2f}% בחמישה ימי מסחר, {m['relative5dVsVooPercent']:+.2f} נקודות אחוז מול השוק הרחב (VOO). "
                    f"{m.get('membersUp5d', 0)} מתוך {len(c['tickers'])} חברות בסל עלו בחמישה ימים. נכון ליום המסחר {m['priceDate']}.")
        else:
            title = f"רדאר: {c['nameHe']} ({tk0}) {direction} — {m['change5dPercent']:+.1f}% בחמישה ימי מסחר"
            what = (f"{c['nameHe']} ({tk0}) זז {m['change1dPercent']:+.2f}% היום ו־{m['change5dPercent']:+.2f}% בחמישה ימי מסחר "
                    f"({m['change20dPercent']:+.2f}% בעשרים ימים), {m['relative5dVsVooPercent']:+.2f} נקודות אחוז מול השוק הרחב (VOO). "
                    f"מחיר {m['price']} נכון ליום המסחר {m['priceDate']}.")
        reason, reason_failed = None, False
        try:
            reason = _radar_reason(c["query"], c["keywords"], now, fetch_fn)
        except Exception as e:
            reason_failed = True
            failures.append(f"radar reason {c['key']}: {e}")
        if reason:
            what += (f" מקור שדיווח באותו זמן: \"{reason['sourceTitle']}\" ({reason['sourceName']}, {reason['sourceDateLabel']}). "
                     "לא אומת שזו הסיבה לתנועה — טרם נבדק לעומק.")
        elif reason_failed:
            what += " בדיקת המקור לסיבה נכשלה בריצה זו, ולכן הסיבה לא ידועה — לא ממציאים סיבה. טרם נבדק לעומק."
        else:
            what += " לא נמצא מקור שמסביר את התנועה בבדיקה האוטומטית; הסיבה לא ידועה ולא ממציאים סיבה. טרם נבדק לעומק."
        ev = {"id": next_id, "titleHe": title, "categoryHe": "רדאר רלוונטיות",
              "whatChangedHe": what,
              "whyImportantHe": ("תנועה חריגה מחוץ לרשימת המעקב הקבועה יכולה לסמן נושא חדש שמתחזק, "
                                 "כמו פלסטיק פתאום. מוצג כדווח, טרם נבדק, ולא משנה ציון עד בדיקה מול מקור."),
              "affectedTopics": [c["topicSlug"]] if c["topicSlug"] else [],
              "tickers": c["tickers"],
              "importance": 4 if (abs(m["change5dPercent"]) >= 8 or abs(m["change1dPercent"]) >= 5) else 3,
              "clusterKey": f"radar-{c['key']}-{m['priceDate']}",
              "radar": True, "radarKind": c["kind"], "radarMetrics": m,
              "sourceName": "Yahoo Finance (מושהה)",
              "sourceUrl": f"https://finance.yahoo.com/quote/{urllib.parse.quote(tk0)}",
              "sourceTitle": f"{tk0} {m['change5dPercent']:+.2f}% in 5 sessions to {m['priceDate']}",
              "fetchedAt": now.isoformat().replace("+00:00", "Z")}
        if reason:
            ev.update({"reasonSourceName": reason["sourceName"], "reasonSourceUrl": reason["sourceUrl"],
                       "reasonSourceTitle": reason["sourceTitle"],
                       "reasonSourceDateLabel": reason["sourceDateLabel"],
                       "reasonVerified": False})
        next_id += 1
        try:
            stamp_source_date(ev, m["priceDate"], "תאריך יום המסחר מהמקור (בלי שעת פרסום)")
        except Exception:
            continue
        mark_reported(ev)  # דווח, טרם נבדק: לא משנה ציון בלי בדיקה
        if draft_sink is not None:
            draft_sink.append(ev)
        else:
            events.insert(0, ev)
        seen_cluster.add(ev["clusterKey"])
        state[c["key"]] = {"nameHe": c["nameHe"], "lastAlertDate": m["priceDate"],
                           "change5dPercent": m["change5dPercent"]}
        added += 1
    radar.update({"updatedAt": now.isoformat().replace("+00:00", "Z"),
                  "scanned": scanned, "candidates": len(candidates), "alertsAdded": added,
                  "noteHe": "רדאר רלוונטיות: סריקת סקטורים, סחורות, סלי נושאים ומניות מובילות לתנועות חריגות. התראה כדווח, טרם נבדק, עם מקור ותאריך; סיבה רק ממקור, אחרת לא ידועה. לא משנה ציון בלי בדיקה."})
    return added, failures, {"scanned": scanned, "candidates": len(candidates), "alerts": added}


def main():
    now = datetime.now(timezone.utc)
    board = fix_known_hebrew(json.loads(BOARD.read_text(encoding="utf-8")))
    previous = json.loads(json.dumps(board))  # להשוואת ציון מול מקור חדש
    failures, cache = [], {}
    def get(ticker):
        if ticker not in cache:
            try: cache[ticker] = bars(ticker)
            except Exception as e: cache[ticker] = None; failures.append(f"{ticker}: {e}")
        return cache[ticker]
    ok = 0
    for t in board.get("topics", []):
        if t.get("ticker") and (rows := get(t["ticker"])):
            update_quote(t["snapshot"], rows, t["ticker"]); ok += 1
    for m in board.get("markets", []):
        if m.get("ticker") and (rows := get(m["ticker"])):
            update_quote(m["snapshot"], rows, m["ticker"]); ok += 1
    # Method v2 sectors
    sectors = (board.get("method") or {}).get("sectors", [])
    for s in sectors:
        rows = get(s["ticker"])
        if not rows: continue
        closes = [r["close"] for r in rows]; s50, s200 = sma(closes, 50), sma(closes, 200)
        rets = [(closes[i]/closes[i-1]-1) for i in range(1, len(closes)) if closes[i-1]]
        s.update({"price": round(closes[-1], 2), "closeDate": rows[-1]["date"],
                  "ma50AboveMa200": bool(s50 and s200 and s50 > s200),
                  "vsMa200Percent": round((closes[-1]/s200-1)*100, 4) if s200 else None,
                  "trendOk": bool(s50 and s200 and closes[-1] > s200 and s50 > s200),
                  "atrPercent": round(atr_pct(rows), 4),
                  "vol60Percent": round(statistics.pstdev(rets[-60:]) * (252 ** .5) * 100, 4) if len(rets) >= 20 else s.get("vol60Percent")})
    live = [s for s in sectors if s.get("trendOk")]
    if live:
        inv = {s["ticker"]: 1/max(s.get("vol60Percent") or 20, 1) for s in live}
        for _ in range(20):  # cap 25%, redistribute
            tot = sum(inv.values()); w = {k: v/tot*100 for k, v in inv.items()}
            over = [k for k, v in w.items() if v > 25]
            if not over: break
            for k in over: inv[k] *= 25/w[k]
        tot = sum(inv.values())
        for s in sectors:
            s["weightPercent"] = round(inv[s["ticker"]]/tot*100, 4) if s["ticker"] in inv else 0
    if board.get("method"):
        board["method"]["trendOkCount"] = len(live)
        board["method"]["closeDate"] = max((s.get("closeDate") or "" for s in sectors), default=board["method"].get("closeDate"))
        lt = board["method"].get("liveTest") or {}
        voo = get("VOO")
        if voo and lt:
            lt["benchmarkValue"] = round(lt.get("startCapital", 30000) * voo[-1]["close"] / VOO_START, 2)
            lt["benchmarkPnl"] = round(lt["benchmarkValue"] - lt.get("startCapital", 30000), 2)
            if not lt.get("holdings"):
                lt["v2Value"] = lt.get("cash", 30000); lt["v2Pnl"] = 0
            hist = lt.setdefault("history", [])
            entry = {"dateIso": voo[-1]["date"], "v2Value": lt["v2Value"], "benchmarkValue": lt["benchmarkValue"]}
            if hist and hist[-1]["dateIso"] == entry["dateIso"]: hist[-1] = entry
            elif not hist or hist[-1]["dateIso"] < entry["dateIso"]: hist.append(entry)
    # Accuracy: fill only due pending stock checkpoints
    acc = board.get("accuracy") or {}
    bench = get("SPY")
    for call in acc.get("calls", []):
        if call.get("kind") != "stock" or not call.get("startPrice"): continue
        rows = get(call["refKey"])
        if not rows: continue
        for chk in call.get("checks", []):
            if chk.get("verdict") != "pending" or chk.get("dueDate", "9999") > date.today().isoformat(): continue
            due = [r for r in rows if r["date"] >= chk["dueDate"]]
            if not due: continue
            price = due[0]["close"]
            ret = (price/call["startPrice"]-1)*100
            bret = None
            if bench and acc.get("benchmarkStartPrice"):
                bd = [r for r in bench if r["date"] >= chk["dueDate"]]
                if bd: bret = (bd[0]["close"]/acc["benchmarkStartPrice"]-1)*100
            chk.update({"price": round(price, 2), "returnPercent": round(ret, 2),
                        "benchmarkReturnPercent": round(bret, 2) if bret is not None else None,
                        "checkedAt": now.isoformat().replace("+00:00", "Z"),
                        "verdict": "pending" if ret == 0 else ("win" if (bret is None and ret > 0) or (bret is not None and ret > bret) else "loss")})  # 0 = ממתין, לא הצלחה
    # Seeded watchlist (personal watchlist/paper stay on each user's device)
    seed = []
    for ticker, name, why, cik in [("MU", "מיקרון", "מחסור HBM מול ציפיות השוק", "0000723125"),
                                   ("SKHY", "SK hynix", "זיכרון HBM", None),
                                   ("ASML", "ASML", "מכונות ייצור שבבים", "0000937966")]:
        e = {"ticker": ticker, "nameHe": name, "whyHe": why}
        if rows := get(ticker):
            closes = [r["close"] for r in rows]
            e.update({"price": round(closes[-1], 2), "changePercent": round(pct(closes, 1), 2), "priceDate": rows[-1]["date"]})
        if cik:
            try:
                form, dt = sec_latest(cik); e["statusHe"] = f"דוח SEC אחרון: {form} מ־{dt}"
            except Exception as ex:
                failures.append(f"{ticker} SEC: {ex}"); e["statusHe"] = "דוח SEC לא אומת ברענון האחרון"
        else:
            e["statusHe"] = "אין דוח SEC מאומת — מעקב בלבד, בלי כניסה"
        seed.append(e)
    board["seedWatchlist"] = seed
    if ok == 0:
        print("ALL PRICE SOURCES FAILED - board.json untouched", failures, file=sys.stderr); return 1
    draft_sink = []  # כל עדכון חדש = טיוטה לאישור בן (29.12.2026)
    comp_added, comp_failures, comp_stats = company_events(
        board, now, get, draft_sink=draft_sink)
    failures += comp_failures
    board["companyUpdatesAdded"] = comp_added
    econ_added, econ_failures, econ_stats = economy_layer(board, now, draft_sink=draft_sink)
    failures += econ_failures
    board["economyUpdatesAdded"] = econ_added
    rss_added, rss_failures = rss_events(board, now)
    failures += rss_failures
    board["rssAdded"] = rss_added
    official_added, official_failures = official_updates(board, now, draft_sink=draft_sink)
    failures += official_failures
    radar_added, radar_failures, radar_stats = relevance_radar(board, now, get, draft_sink=draft_sink)
    failures += radar_failures
    board["radarUpdatesAdded"] = radar_added
    drafts_added = add_drafts(draft_sink, "hourly-refresh", now,
                              board_events=board.get("events") or [])
    board["draftsPendingAdded"] = drafts_added
    board["updatedAt"] = now.isoformat().replace("+00:00", "Z")
    board["refreshFailures"] = failures
    try:
        board = enforce(board, previous)  # נכשל בקול: לא כותב board מפר
        hebrew_enforce_new(board, previous)  # שער עברית: שום עברית חדשה שבורה/מומצאת
    except (BoardValidationError, HebrewValidationError) as ex:
        print("VALIDATION FAILED - board.json untouched:\n" + "\n".join(ex.errors), file=sys.stderr)
        return 2
    BOARD.write_text(json.dumps(board, ensure_ascii=False), encoding="utf-8")
    # Full listed-symbol directory (official Nasdaq Trader, free). Failure
    # keeps the previous symbols.json; it never blocks the board update.
    symbols_count, symbols_err = update_symbols()
    if symbols_err: failures.append(symbols_err)
    # Israeli shares (official TASE). Failure keeps the previous
    # documented tase-symbols.json; never blocks, never invents.
    tase_count, tase_err = update_tase_symbols()
    if tase_err: failures.append(tase_err)
    # Derived summary (widget / fallback), same values as board
    topics = sorted(board["topics"], key=lambda t: t["snapshot"]["pressure"], reverse=True)
    DATA.write_text(json.dumps({
        "updated": board["updatedAt"],
        "note": "מתעדכן אוטומטית כל שעה בשעות המסחר: מחירים מושהים, מעקב חברות חשופות (כותרת/תנועה חדה/דוח SEC בלבד), מגמות ושיטה. מחקר המחסורים בעברית מגיע מהאפליקציה המקורית. לא המלצת קנייה.",
        "shortages": [{"name": t["nameHe"], "score": t["snapshot"]["pressure"], "ticker": t.get("ticker"),
                       "headline": t["snapshot"]["headlineHe"],
                       "change": f"{(t['snapshot'].get('quote') or {}).get('changePercent', 0):+.2f}%",
                       "trend": "חיובית" if (t['snapshot'].get('quote') or {}).get('changePercent', 0) > 0 else "שלילית"}
                      for t in topics],
        "watchlist": seed, "failures": failures}, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({"updated": board["updatedAt"], "quotes_ok": ok, "trend_ok": len(live), "symbols": symbols_count, "tase_symbols": tase_count, "company_tracking": comp_stats, "company_updates_added": comp_added, "economy": econ_stats, "economy_updates_added": econ_added, "relevance_radar": radar_stats, "radar_updates_added": radar_added, "bot_team": {k: (board.get("botTeam") or {}).get(k) for k in ("candidates","added","rejected","duplicatesRemoved","eventsTotal")}, "ux_findings": len((board.get("botTeam") or {}).get("uxFindings") or []), "bot_chain14": {k: (board.get("botChain14") or {}).get(k) for k in ("stage","added","feedFailures")},
                      "failures": failures}, ensure_ascii=False))
    return 0

if __name__ == "__main__":
    sys.exit(main())
