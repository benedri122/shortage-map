#!/usr/bin/env python3
"""Build tase-symbols.json: Israeli shares from the official Tel Aviv
Stock Exchange (TASE) website data service.

Source (official exchange, free, no key): the index-components service
behind market.tase.co.il, for TA-AllShare (index 168, all shares in the
TAMAR equity universe meeting the index criteria) and TA-125 (index 137,
for the documented leading shares). Hebrew names come from the exchange
itself (lang=0), English names from lang=1.

Only listing facts are kept: symbol, Hebrew/English name, TASE security
number, index weight and sector classification when the exchange
publishes it. Prices are deliberately NOT stored: a listing proves the
share trades in Tel Aviv, nothing about its price. Never invents: on
download/parse failure the previous tase-symbols.json stays untouched.

The stored list (548 traded shares, 2026-12-27) came from a public
non-official list, with Hebrew names completed the same day from public
non-official sources (TradingView he_IL, kesef360, Sponser, plus 27 names from
public sources and company filings to the exchange; all 548). A successful official refresh only
enriches that list (see merge_official); it never shrinks it or removes
a Hebrew name.
"""
from __future__ import annotations
import json, sys, urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "tase-symbols.json"
UA = "ShortagesMap/0.2 (+personal research prototype; respectful daily polling)"
# The exchange site's own data service (found in market.tase.co.il's
# public JS bundle, 2026-12-27): POST index/components on the micro
# host. From some networks it answers 403/timeout; then the previous
# documented tase-symbols.json stays untouched and nothing is invented.
API = "https://marketapi.tase.co.il/api/v1/index/components"
ALLSHARE_ID, TA125_ID = 168, 137
PAGE_URL = "https://market.tase.co.il/he/market_data/index/168/major_data"


def fetch_components(index, lang, timeout=15):
    """One respectful request per index/language. Body keys follow the
    site's own service conventions (oId + lang)."""
    body = json.dumps({"oId": index, "lang": lang}).encode()
    req = urllib.request.Request(API, data=body, method="POST", headers={
        "User-Agent": UA, "Accept": "application/json",
        "Content-Type": "application/json",
        "Referer": "https://market.tase.co.il/",
    })
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def component_rows(payload):
    """Find the component list in the exchange payload, whatever the
    wrapper key is called this year."""
    if isinstance(payload, list):
        return payload
    if not isinstance(payload, dict):
        return []
    for key in ("Components", "components", "IndexComponents",
                "IndexComponentsList", "Items", "items", "Data", "data"):
        rows = payload.get(key)
        if isinstance(rows, list) and rows and isinstance(rows[0], dict):
            return rows
        if isinstance(rows, dict):
            inner = component_rows(rows)
            if inner:
                return inner
    for rows in payload.values():
        if isinstance(rows, list) and rows and isinstance(rows[0], dict) \
                and any("ymbol" in k for k in rows[0]):
            return rows
    return []


def pick(row, *names):
    lowered = {str(k).lower(): v for k, v in row.items()}
    for name in names:
        value = lowered.get(name.lower())
        if value not in (None, ""):
            return value
    return None


def parse_components(payload):
    out = {}
    for row in component_rows(payload):
        symbol = str(pick(row, "Symbol", "SecuritySymbol", "Ticker") or "").strip().upper()
        name = str(pick(row, "Name", "SecurityName", "CompanyName") or "").strip()
        if not symbol or not name:
            continue
        weight = pick(row, "Weight", "IndexWeight", "WeightPercent")
        try:
            weight = round(float(weight), 5) if weight is not None else None
        except (TypeError, ValueError):
            weight = None
        out[symbol] = {
            "symbol": symbol,
            "name": name,
            "securityId": pick(row, "SecurityId", "SecurityID", "Id"),
            "weight": weight,
            "sector": pick(row, "SectorName", "Sector", "SubSectorName",
                           "MarketSector", "Classification"),
        }
    return out


def build():
    he = parse_components(fetch_components(ALLSHARE_ID, 0))
    en = parse_components(fetch_components(ALLSHARE_ID, 1))
    ta125 = parse_components(fetch_components(TA125_ID, 0))
    if len(he) < 200:
        raise ValueError(f"only {len(he)} TASE shares parsed; refusing to overwrite")
    symbols = []
    for symbol, row in he.items():
        symbols.append([
            symbol + ".TA",                 # app key, avoids US collisions
            row["name"],                    # Hebrew name from the exchange
            (en.get(symbol) or {}).get("name", ""),
            row["securityId"],
            row["weight"],
            row["sector"] or (en.get(symbol) or {}).get("sector") or "",
            1 if symbol in ta125 else 0,
        ])
    symbols.sort(key=lambda r: (-(r[4] or 0), r[0]))
    return {
        "updatedAt": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "source": "הבורסה לניירות ערך בתל אביב, הרכב מדד ת״א־כל־מניות (מקור רשמי)",
        "sourceUrls": [PAGE_URL],
        "complete": True,
        "count": len(symbols),
        "ta125Count": sum(r[6] for r in symbols),
        "noteHe": "רשימת המניות במדד ת״א־כל־מניות של הבורסה בתל אביב, עם שמות בעברית מהבורסה. אין כאן מחירים.",
        "symbols": symbols,
    }


def merge_official(old, official):
    """Enrich the documented list with official-exchange rows without
    shrinking it: the stored list holds all 548 traded shares with
    Hebrew names completed from public (non-official) sources on
    2026-12-27, while the exchange AllShare index is a subset. Official
    rows fill security number/weight/sector/TA-125 and any missing
    Hebrew name; existing Hebrew names are never removed. New official
    symbols are appended."""
    rows = {r[0]: list(r) for r in old.get("symbols", [])}
    for r in official["symbols"]:
        cur = rows.get(r[0])
        if cur is None:
            rows[r[0]] = list(r)
            continue
        if not cur[1] and r[1]:
            cur[1] = r[1]                      # Hebrew name
        if r[2]:
            cur[2] = r[2]                      # English name
        for i in (3, 4, 5):                    # securityId, weight, sector
            if r[i] not in (None, ""):
                cur[i] = r[i]
        cur[6] = r[6]                          # TA-125 flag (official)
    merged = dict(old)
    merged["symbols"] = list(rows.values())
    merged["count"] = len(merged["symbols"])
    merged["ta125Count"] = sum(r[6] for r in merged["symbols"])
    merged["hebrewNameCount"] = sum(
        1 for r in merged["symbols"]
        if r[1] and any("\u0590" <= c <= "\u05ff" for c in r[1]))
    merged["hebrewMissing"] = [r[0] for r in merged["symbols"]
                               if not (r[1] and any(
                                   "\u0590" <= c <= "\u05ff" for c in r[1]))]
    merged["updatedAt"] = official["updatedAt"]
    return merged


def update_tase_symbols():
    """Refresh tase-symbols.json; returns (count, error). Never raises
    and never overwrites a good file with a failed/partial download."""
    old = None
    try:
        old = json.loads(OUT.read_text(encoding="utf-8"))
    except Exception:
        pass
    try:
        official = build()
    except Exception as ex:
        return None, f"tase symbols: {ex}"
    data = merge_official(old, official) if old and old.get("symbols") else official
    if old and old.get("symbols") == data["symbols"]:
        return data["count"], None
    OUT.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")),
                   encoding="utf-8")
    return data["count"], None


if __name__ == "__main__":
    count, err = update_tase_symbols()
    if err:
        print(err, file=sys.stderr)
        sys.exit(1)
    print(json.dumps({"taseSymbols": count, "file": str(OUT)}))
