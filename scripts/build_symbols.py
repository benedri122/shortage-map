#!/usr/bin/env python3
"""Build symbols.json: every listed US symbol from the official, free
Nasdaq Trader Symbol Directory.

Sources (official, no key, no payment):
- https://www.nasdaqtrader.com/dynamic/SymDir/nasdaqlisted.txt  (NASDAQ)
- https://www.nasdaqtrader.com/dynamic/SymDir/otherlisted.txt   (NYSE,
  NYSE American/AMEX, NYSE Arca, Cboe BZX, IEX and others)

Test issues are excluded. A symbol here only proves the security is
listed and tradable on that exchange; it says nothing about shortage
exposure, quality or price. Never invents: on download/parse failure
the previous symbols.json stays untouched.
"""
from __future__ import annotations
import json, sys, urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "symbols.json"
UA = "ShortagesMap/0.2 (+personal research prototype; respectful daily polling)"
NASDAQ_URL = "https://www.nasdaqtrader.com/dynamic/SymDir/nasdaqlisted.txt"
OTHER_URL = "https://www.nasdaqtrader.com/dynamic/SymDir/otherlisted.txt"
EXCHANGES = {"Q": "NASDAQ", "N": "NYSE", "A": "NYSE American (AMEX)",
             "P": "NYSE Arca", "Z": "Cboe BZX", "V": "IEX",
             "F": "TXSE", "M": "NYSE Chicago"}


def fetch(url, timeout=30):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


def parse_nasdaq(text):
    rows = []
    for line in text.splitlines()[1:]:
        p = line.split("|")
        if len(p) < 8 or line.startswith("File Creation Time"):
            continue
        sym, name, test, etf = p[0].strip(), p[1].strip(), p[3].strip(), p[6].strip()
        if not sym or test == "Y":
            continue
        rows.append([sym, name, "Q", 1 if etf == "Y" else 0])
    return rows


def parse_other(text):
    rows = []
    for line in text.splitlines()[1:]:
        p = line.split("|")
        if len(p) < 8 or line.startswith("File Creation Time"):
            continue
        # ACT Symbol | Security Name | Exchange | CQS Symbol | ETF | ... | Test Issue | NASDAQ Symbol
        sym, name, exch, etf, test = (p[0].strip(), p[1].strip(), p[2].strip(),
                                      p[4].strip(), p[6].strip())
        if not sym or test == "Y":
            continue
        rows.append([sym, name, exch or "?", 1 if etf == "Y" else 0])
    return rows


def build():
    rows = parse_nasdaq(fetch(NASDAQ_URL)) + parse_other(fetch(OTHER_URL))
    by_sym = {}
    for r in rows:  # first listing wins; NASDAQ file parsed first
        by_sym.setdefault(r[0], r)
    symbols = sorted(by_sym.values(), key=lambda r: r[0])
    if len(symbols) < 5000:
        raise ValueError(f"only {len(symbols)} symbols parsed; refusing to overwrite")
    return {
        "updatedAt": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "source": "Nasdaq Trader Symbol Directory (מקור רשמי, חינמי)",
        "sourceUrls": [NASDAQ_URL, OTHER_URL],
        "count": len(symbols),
        "exchanges": EXCHANGES,
        "symbols": symbols,
    }


def update_symbols():
    """Refresh symbols.json; returns (count, error). Never raises and
    never overwrites a good file with a failed/partial download."""
    try:
        data = build()
    except Exception as ex:
        return None, f"symbols directory: {ex}"
    old = None
    try:
        old = json.loads(OUT.read_text(encoding="utf-8"))
    except Exception:
        pass
    if old and old.get("symbols") == data["symbols"]:
        return data["count"], None  # unchanged: keep file (and its date) as is
    OUT.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")),
                   encoding="utf-8")
    return data["count"], None


if __name__ == "__main__":
    count, err = update_symbols()
    if err:
        print(err, file=sys.stderr)
        sys.exit(1)
    print(json.dumps({"symbols": count, "file": str(OUT)}))
