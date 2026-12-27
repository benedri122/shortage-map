#!/usr/bin/env python3
"""בדיקות קבוצת הבוטים: מקור רשמי בלבד, רלוונטיות, כפילויות, חוויית אתר."""
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import bot_team as bt
import refresh_data as rd

PASS = FAIL = 0
def ok(name, cond):
    global PASS, FAIL
    PASS, FAIL = PASS + bool(cond), FAIL + (not cond)
    print(("PASS " if cond else "FAIL ") + name)

NOW = datetime(2026, 12, 27, tzinfo=timezone.utc)
TOPICS = [{"slug": s} for s in
          ["grid-equipment", "ai-memory", "fertilizer", "uranium",
           "shipping", "copper", "rare-earths", "silver"]]

# --- מאמת מקור: רשימה סגורה ---
ok("official gov url accepted", bt.is_official_url("https://www.eia.gov/todayinenergy/detail.php?id=1"))
ok("blog rejected", not bt.is_official_url("https://someblog.com/fed-news"))
ok("stock site rejected", not bt.is_official_url("https://stockanalysis.com/stocks/mu/"))
ok("http rejected", not bt.is_official_url("http://www.eia.gov/x"))
ok("lookalike domain rejected", not bt.is_official_url("https://eia.gov.evil.com/x"))
ok("credentials in url rejected", not bt.is_official_url("https://user:pass@www.eia.gov/x"))
ok("ip rejected", not bt.is_official_url("https://8.8.8.8/x"))
ok("unregistered feed rejected",
   bt.SourceVerifierBot.verify_feed_url("https://news.google.com/rss/search?q=chips") is None)
ok("registered feed accepted",
   bt.SourceVerifierBot.verify_feed_url("https://www.eia.gov/rss/todayinenergy.xml") is not None)

# --- רלוונטיות ---
ok("fomc relevant", bt.RelevanceBot.classify(
    "Federal Reserve issues FOMC statement", {"grid-equipment"})["titleHe"].find("החלטת ריבית") >= 0)
ok("celebrity irrelevant", bt.RelevanceBot.classify(
    "Local celebrity opens new restaurant downtown", {"grid-equipment"}) is None)
ok("semiconductor export relevant", bt.RelevanceBot.classify(
    "BIS announces new semiconductor export controls", {"ai-memory"}) is not None)

# --- כפילויות ---
ok("canonical strips tracking",
   bt.canonical_url("https://www.eia.gov/a/?utm_source=x&id=3") == "eia.gov/a?id=3")
existing = [dict(sourceUrl="https://www.eia.gov/todayinenergy/detail.php?id=9",
                 sourceTitle="Natural gas storage levels fall sharply this week",
                 titleHe="גז", clusterKey="official-x", sourceDateIso="2026-12-20")]
dedup = bt.DedupBot(existing)
ok("same link duplicate", bool(dedup.is_duplicate(
    "Other title here", "https://www.eia.gov/todayinenergy/detail.php?id=9&utm_source=rss",
    "", NOW, "official-y")))
ok("near-identical title duplicate", bool(dedup.is_duplicate(
    "Natural gas storage levels fall sharply this week!",
    "https://www.eia.gov/other", "", datetime(2026, 12, 21, tzinfo=timezone.utc), "official-z")))
ok("monthly repeat next month not duplicate", not dedup.is_duplicate(
    "Consumer Price Index summary", "https://www.bls.gov/news.release/cpi.htm",
    "", NOW, "official-cpi"))
cleaned, removed = bt.dedupe_events(existing + [dict(existing[0], id=2)])
ok("dedupe_events removes exact copy", removed == 1 and len(cleaned) == 1)

# --- ריצה מלאה עם פיד מדומה: רשמי נכנס, לא רשמי/לא רלוונטי/כפול נדחים ---
XML = b"""<?xml version="1.0"?><rss><channel>
<item><title>Federal Reserve issues FOMC statement</title>
<link>https://www.federalreserve.gov/newsevents/pressreleases/monetary20261209a.htm</link>
<pubDate>Wed, 09 Dec 2026 19:00:00 GMT</pubDate><guid>fed-1</guid></item>
<item><title>Federal Reserve issues FOMC statement</title>
<link>https://www.federalreserve.gov/newsevents/pressreleases/monetary20261209a.htm?utm_source=rss</link>
<pubDate>Wed, 09 Dec 2026 19:00:00 GMT</pubDate><guid>fed-1</guid></item>
<item><title>Semiconductor export controls shock markets</title>
<link>https://someblog.com/chips</link>
<pubDate>Mon, 21 Dec 2026 14:00:00 GMT</pubDate></item>
<item><title>Annual office holiday party photos</title>
<link>https://www.federalreserve.gov/party.htm</link>
<pubDate>Mon, 21 Dec 2026 14:00:00 GMT</pubDate></item>
<item><title>Old FOMC statement from summer</title>
<link>https://www.federalreserve.gov/old.htm</link>
<pubDate>Mon, 01 Jun 2026 14:00:00 GMT</pubDate></item>
</channel></rss>"""
board = {"topics": TOPICS, "events": []}
added, failures = rd.official_updates(board, NOW, fetch_fn=lambda url, timeout=20: XML)
added2, _ = rd.official_updates(board, NOW, fetch_fn=lambda url, timeout=20: XML)
evs = board["events"]
ok("only one official relevant item added", added == 1 and len(evs) == 1)
ok("second run adds nothing (no duplicates)", added2 == 0 and len(board["events"]) == 1)
ok("item marked official verified", evs[0].get("officialVerified") is True
   and evs[0].get("sourceDomain") == "www.federalreserve.gov")
ok("item reported, no score effect", evs[0]["verificationLevel"] == "reported"
   and evs[0]["scoreChanging"] is False)
ok("item has exact date + hebrew headline",
   evs[0]["sourceDateLabel"].startswith("09.12.2026") and "החלטת ריבית" in evs[0]["titleHe"])
stats = board["botTeam"]
ok("bot team stats recorded", stats["sourcesRegistered"] >= 25
   and stats["feedsRegistered"] >= 5 and len(stats["roles"]) == 5)
ok("rejections counted with reasons", bool(stats["rejected"]))

# --- בוט חוויית אתר ---
thin = {"events": []}
findings = bt.UxAuditBot.audit(thin, NOW)
ok("ux bot flags thin feed", any(f["check"] == "feed-thin" for f in findings))
bad = {"events": [dict(titleHe="x", sourceUrl="https://blog.example.com/a",
                       sourceDateIso="2026-12-26")]}
findings = bt.UxAuditBot.audit(bad, NOW)
ok("ux bot flags non-official event", any(f["check"] == "non-official" for f in findings))

# --- שער הלוח חולק את אותו רישום מקורות ---
from board_validation import official_url
ok("board gate accepts registered official", official_url("https://www.bls.gov/news.release/cpi.htm"))
ok("board gate rejects blog", not official_url("https://blog.example.com/a"))

print(f"\n{PASS}/{PASS + FAIL} passed")
sys.exit(1 if FAIL else 0)
