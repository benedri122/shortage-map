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
- Hourly company tracking for every exposed/leader/watchlist company: an
  update is added ONLY for a new relevant RSS headline (<=48h), a sharp
  price move (>=3% on the day), or a new SEC filing (8-K/10-Q/10-K/20-F/6-K).
  Deduped by URL/title/clusterKey + companyTracking state; Hebrew title,
  source+date on every update, marked "טרם נבדקה לעומק", never changes scores.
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
from board_validation import enforce, BoardValidationError  # שער אכיפה יומי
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
def rss_events(board, now):
    """Free RSS -> feed events. No AI, no score change, no invented Hebrew analysis.
    Main feed title is Hebrew (known translation or plain topic update);
    original English title stays in sourceTitle for small detail. Deduped, importance 3."""
    existing = {(e.get("sourceUrl") or "") for e in board.get("events", [])}
    titles = {str(e.get("titleHe","")).lower() for e in board.get("events", [])}
    added, failures = 0, []
    next_id = max([int(e.get("id") or 0) for e in board.get("events", [])] + [1000]) + 1
    for t in board.get("topics", []):
        q = RSS_QUERIES.get(t.get("slug"))
        if not q: continue
        url = "https://news.google.com/rss/search?q=" + urllib.parse.quote(q) + "&hl=en-US&gl=US&ceid=US:en"
        try:
            root = ET.fromstring(fetch(url, timeout=20))
            for item in root.iter("item"):
                title = (item.findtext("title") or "").strip()
                link = (item.findtext("link") or "").strip()
                pub = (item.findtext("pubDate") or "").strip()
                src_el = item.find("source")
                src = (src_el.text.strip() if src_el is not None and src_el.text else "Google News RSS")
                if not title or not link or link in existing or title.lower() in titles: continue
                board.setdefault("events", []).insert(0, {
                    "id": next_id, "titleHe": RSS_TITLE_HE.get(title, "עדכון חדש בנושא " + t["nameHe"]), "categoryHe": t["nameHe"],
                    "whatChangedHe": "כותרת חדשה מה־RSS. טרם נבדקה לעומק — לא משנה ציון בלי מקור מאומת.",
                    "whyImportantHe": "קשור לנושא " + t["nameHe"] + ". צריך לבדוק את המקור לפני מסקנה.",
                    "affectedTopics": [t["slug"]], "tickers": [t["ticker"]] if t.get("ticker") else [],
                    "importance": 3, "scoreChanging": False, "clusterKey": "rss-" + link[-40:],
                    "sourceName": src, "sourceUrl": link, "sourceTitle": title,
                    "sourceDateLabel": pub, "fetchedAt": now.isoformat().replace("+00:00","Z")})
                existing.add(link); titles.add(title.lower()); next_id += 1; added += 1
                break  # one new item per topic per day: feed, not noise
        except Exception as e:
            failures.append(f"RSS {t.get('slug')}: {e}")
    return added, failures

# --- Hourly company tracking (exposures + leaders + watchlist) ---
PRICE_ALERT_PCT = 3.0          # sharp daily move threshold, percent
RSS_MAX_AGE_HOURS = 48         # only fresh headlines become updates
SEC_FORMS = ("8-K", "10-Q", "10-K", "20-F", "6-K")
SEC_FIRST_SEEN_DAYS = 7        # first run: alert only if filing is this fresh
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

def company_events(board, now, get_rows, fetch_fn=fetch):
    """Add an update only when something relevant actually happened.
    Returns (added, failures, stats). Deduped; Hebrew title; source+date;
    every auto update is marked not-yet-checked and never moves a score."""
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
        nonlocal added, next_id
        if ev["clusterKey"] in seen_cluster or (ev["sourceUrl"] and ev["sourceUrl"] in seen_url): return False
        if str(ev.get("sourceTitle") or "").strip().lower() in seen_title: return False
        ev["id"] = next_id; next_id += 1
        ev.setdefault("scoreChanging", False)
        ev["fetchedAt"] = now.isoformat().replace("+00:00", "Z")
        events.insert(0, ev)
        seen_cluster.add(ev["clusterKey"]); seen_url.add(ev["sourceUrl"])
        seen_title.add(str(ev.get("sourceTitle") or "").strip().lower())
        added += 1
        return True
    def base(c, kind):
        return {"categoryHe": (c["topicNames"][0] if c["topicNames"] else "מעקב חברות"),
                "affectedTopics": c["topics"], "tickers": [c["ticker"]],
                "whatChangedHe": "", "whyImportantHe":
                f"{c['nameHe']} ({c['ticker']}) במעקב כי היא חשופה ל"
                + (", ".join(c["topicNames"]) if c["topicNames"] else "נושא במאגר")
                + ". טרם נבדקה לעומק — לא משנה ציון בלי מקור מאומת."}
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
                       "whatChangedHe": f"המחיר זז {chg:+.2f}% ביום המסחר {pdate}, מעל סף ההתראה של {PRICE_ALERT_PCT:.0f}%. טרם נבדקה לעומק — הסיבה לא אומתה כאן.",
                       "importance": 4 if abs(chg) >= 5 else 3,
                       "clusterKey": f"price-{tk}-{pdate}",
                       "sourceName": "Yahoo Finance (מושהה)",
                       "sourceUrl": f"https://finance.yahoo.com/quote/{urllib.parse.quote(tk)}",
                       "sourceTitle": f"{tk} {chg:+.2f}% on {pdate}",
                       "sourceDateLabel": pdate})
            if push(ev): stats["price"] += 1; st["lastPriceAlertDate"] = pdate
    # 2) New relevant RSS headline per company (fresh only, title must name it)
    rss_fail = []
    for c in companies:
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
            pub_raw = (item.findtext("pubDate") or "").strip()
            pub = _pub_dt(pub_raw)
            src_el = item.find("source")
            src = (src_el.text.strip() if src_el is not None and src_el.text else "Google News RSS")
            if not title or not link or not pub: continue
            if now - pub > timedelta(hours=RSS_MAX_AGE_HOURS) or pub > now + timedelta(hours=6): continue
            if not any(re.search(r"(?<![a-z0-9])" + re.escape(n) + r"(?![a-z0-9])", title.lower()) for n in names): continue
            if link in seen_url or title.lower() in seen_title: continue
            ev = base(c, "rss")
            ev.update({"titleHe": RSS_TITLE_HE.get(title, f"עדכון חדש על {c['nameHe']} ({tk})"),
                       "whatChangedHe": "כותרת חדשה מה־RSS על החברה. טרם נבדקה לעומק — לא משנה ציון בלי מקור מאומת.",
                       "importance": 3, "clusterKey": "company-rss-" + link[-40:],
                       "sourceName": src, "sourceUrl": link, "sourceTitle": title,
                       "sourceDateLabel": pub.date().isoformat()})
            if push(ev):
                stats["rss"] += 1
                state.setdefault(tk, {}).update({"lastRssUrl": link, "lastRssDate": pub.date().isoformat()})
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
    for c in companies:
        tk, cik = c["ticker"], cik_map.get(c["ticker"])
        if not cik: continue  # foreign/ETF without SEC CIK: no filing invented
        try:
            d = json.loads(fetch_fn(f"https://data.sec.gov/submissions/CIK{cik}.json", ua=SEC_UA, timeout=15))
        except Exception as e:
            sec_fail.append(f"{tk}: {e}"); continue
        r = d.get("filings", {}).get("recent", {})
        st = state.setdefault(tk, {"nameHe": c["nameHe"]})
        for form, fdate, acc, doc in zip(r.get("form", []), r.get("filingDate", []),
                                         r.get("accessionNumber", []), r.get("primaryDocument", [])):
            if form not in SEC_FORMS: continue
            if st.get("lastSecAccession") == acc: break  # already known, nothing new
            fresh = False
            try: fresh = (now.date() - date.fromisoformat(fdate)).days <= SEC_FIRST_SEEN_DAYS
            except Exception: pass
            is_new = bool(st.get("lastSecAccession")) or fresh
            st.update({"lastSecAccession": acc, "lastSecForm": form, "lastSecDate": fdate})
            if is_new:
                ev = base(c, "sec")
                ev.update({"titleHe": f"דוח חדש של {c['nameHe']} ({tk}): טופס {form}",
                           "whatChangedHe": f"החברה הגישה דוח {form} ל־SEC בתאריך {fdate}. טרם נבדקה לעומק — צריך לקרוא את הדוח לפני מסקנה.",
                           "importance": 4 if form in ("10-Q", "10-K", "20-F") else 3,
                           "clusterKey": f"sec-{tk}-{acc}",
                           "sourceName": "SEC EDGAR",
                           "sourceUrl": f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{acc.replace('-', '')}/{doc}",
                           "sourceTitle": f"{tk} {form} filed {fdate}",
                           "sourceDateLabel": fdate})
                if push(ev): stats["sec"] += 1
            break  # only the latest relevant filing per company
    if sec_fail:
        failures.append(f"company SEC failed for {len(sec_fail)}: " + "; ".join(sec_fail[:3]))
    board["companyTracking"]["updatedAt"] = now.isoformat().replace("+00:00", "Z")
    board["companyTracking"]["stats"] = stats
    return added, failures, stats


def main():
    now = datetime.now(timezone.utc)
    board = json.loads(BOARD.read_text(encoding="utf-8"))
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
    comp_added, comp_failures, comp_stats = company_events(board, now, get)
    failures += comp_failures
    board["companyUpdatesAdded"] = comp_added
    rss_added, rss_failures = rss_events(board, now)
    failures += rss_failures
    board["rssAdded"] = rss_added
    board["updatedAt"] = now.isoformat().replace("+00:00", "Z")
    board["refreshFailures"] = failures
    try:
        board = enforce(board, previous)  # נכשל בקול: לא כותב board מפר
    except BoardValidationError as ex:
        print("BOARD VALIDATION FAILED - board.json untouched:\n" + "\n".join(ex.errors), file=sys.stderr)
        return 2
    BOARD.write_text(json.dumps(board, ensure_ascii=False), encoding="utf-8")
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
    print(json.dumps({"updated": board["updatedAt"], "quotes_ok": ok, "trend_ok": len(live), "company_tracking": comp_stats, "company_updates_added": comp_added,
                      "failures": failures}, ensure_ascii=False))
    return 0

if __name__ == "__main__":
    sys.exit(main())
