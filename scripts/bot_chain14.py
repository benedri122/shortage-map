#!/usr/bin/env python3
"""חיבור בוטים 1–4 לאתר (28.12.2026, באישור בן).

שרשרת אחת בתוך העדכון השעתי (`refresh_data.official_updates`),
אחרי קבוצת הבוטים הקיימת:
בוט 1 אוסף -> בוט 2 מאמת מקור -> בוט 3 מסנן רלוונטיות ->
בוט 4 מונע כפילויות (מול האירועים שכבר באתר) -> פרסום לאתר.

כללי בטיחות, כי בוטים 5–9 עוד לא נבנו:
- רק פידים רשמיים שכבר אומתו חיים בעבר ושהדומיין שלהם ברשימת
  14 הדומיינים המאושרים של בוט 1. לא ממציאים כתובת פיד.
  דומיין מאושר בלי פיד מאומת פשוט לא נאסף, וזה נרשם בסטטיסטיקה.
- מה שעבר את ארבעת הבוטים מתפרסם רק כ"דווח, טרם נבדק",
  בלי השפעה על ציון. אין בוט עובדות ואין שומר סף עדיין.
- הכותרת בעברית היא תבנית עובדתית בלבד (נושא + מקור), כי בוט
  הכותרות החדש עוד לא נבנה. הטענה עצמה מוצגת כציטוט מדויק
  מהמקור, עם הכותרת המקורית מתחת וקישור לעמוד עצמו.
- כשל של פיד נרשם במפורש (לא כישלון שקט): בסטטיסטיקה
  `board.botChain14` וברשימת הכשלונות של הריצה.
- לא משייכים מניות: בוט 3 במפורש לא עושה את זה.
"""
from __future__ import annotations

import hashlib
from datetime import date, timedelta

from bot1_collector import APPROVED_DOMAINS, collect_from_feed
from bot2_source_verifier import owner_approval_requests, verify_cards
from bot3_relevance_filter import filter_cards
from bot4_dedup import dedupe_cards

# פידים מאומתים חיים בעבר (מהרישום הקיים ב־bot_team.py), ורק כאלה
# שהדומיין שלהם ברשימה המאושרת של בוט 1.
VERIFIED_FEEDS = (
    "https://www.federalreserve.gov/feeds/press_all.xml",
    "https://www.federalreserve.gov/feeds/press_monetary.xml",
    "https://www.energy.gov/rss/hgeo/2282977",
    "https://www.sec.gov/news/pressreleases.rss",
)

SOURCE_NAME_HE = {
    "investors.micron.com": "מיקרון (הודעת חברה)",
    "news.skhynix.com": "SK hynix (הודעת חברה)",
    "investor.tsmc.com": "TSMC (הודעת חברה)",
    "investor.asml.com": "ASML (הודעת חברה)",
    "newsroom.bankofamerica.com": "Bank of America (הודעת חברה)",
    "cameco.com": "Cameco (הודעת חברה)",
    "iea.org": "סוכנות האנרגיה הבין־לאומית (IEA)",
    "icsg.org": "קבוצת המחקר הבין־לאומית לנחושת (ICSG)",
    "silverinstitute.org": "מכון הכסף (Silver Institute)",
    "worldbank.org": "הבנק העולמי",
    "energy.gov": "משרד האנרגיה של ארה״ב",
    "federalreserve.gov": "הבנק המרכזי של ארה״ב (Federal Reserve)",
    "ukmto.org": "UKMTO (דיווחי שילוח רשמיים)",
    "sec.gov": "רשות ניירות הערך של ארה״ב (SEC)",
}

# נושא בוט 3 -> slug של מחסור באתר.
TOPIC_SLUG = {
    "hbm": "ai-memory",
    "transformers": "grid-equipment",
    "chips": "user-1797670599387",
    "rare-earths": "rare-earths",
    "shipping": "shipping",
    "fertilizers": "fertilizer",
    "silver": "silver",
    "uranium": "uranium",
    "copper": "copper",
}

MAX_AGE_DAYS = 30        # כמו חלון הכפילויות של בוט 4
MAX_ADDED_PER_RUN = 10
MAX_PER_SOURCE = 4
FEED_ITEM_LIMIT = 20
PAGE_FALLBACK_LIMIT = 8  # לא מעמיסים על המקור בכל שעה


def _history_cards(board):
    """אירועים שכבר באתר, ככרטיסי היסטוריה לבוט 4."""
    cards = []
    for e in board.get("events") or []:
        link = e.get("sourceUrl") or ""
        published = str(e.get("sourceDateIso") or "")[:10]
        if not link or len(published) != 10:
            continue
        cards.append({
            "headline": e.get("sourceTitle") or e.get("titleHe") or "",
            "claim": e.get("exactQuote") or e.get("whatChangedHe") or "",
            "exactQuote": e.get("exactQuote") or e.get("whatChangedHe") or "",
            "link": link,
            "publishedDate": published,
            "dataDate": None,
            "sourceDomain": e.get("sourceDomain") or "",
            "sourceKind": e.get("sourceKind") or "",
            "status": "עבר",
            "reason": "",
        })
    return cards


def _event_from_card(card, event_id, now):
    topic_he = card.get("shortageTopicHe") or "מחסור במעקב"
    source_he = SOURCE_NAME_HE.get(card.get("sourceDomain") or "",
                                   card.get("sourceDomain") or "מקור רשמי")
    title_he = f"עדכון רשמי על {topic_he}: {source_he}"
    if card.get("isCorrection"):
        title_he = "תיקון: " + title_he
    published = str(card.get("publishedDate") or "")[:10]
    label = (f"{published[8:10]}.{published[5:7]}.{published[:4]}"
             if len(published) == 10 else None)
    return {
        "id": event_id,
        "titleHe": title_he,
        # קצר בכוונה: תוכן ארוך היה מקודם אוטומטית ל"נבדק" בשער הלוח,
        # ואין עדיין בוט עובדות. הציטוט המדויק מוצג בנפרד.
        "whatChangedHe": "ציטוט מדויק מהמקור מוצג למטה. טרם נבדק.",
        "whyImportantHe": (card.get("relevanceReason") or "")
        + " מוצג כדיווח רשמי ואינו משפיע על הציון.",
        "exactQuote": card.get("exactQuote") or "",
        "claimAttribution": card.get("claimAttribution") or "",
        "relevanceReason": card.get("relevanceReason") or "",
        "isCorrection": bool(card.get("isCorrection")),
        "correctionOf": card.get("correctionOf"),
        "supportingSources": card.get("supportingSources") or [],
        "sourceUrl": card.get("link") or "",
        "sourceName": source_he,
        "sourceTitle": card.get("headline") or "",
        "sourceDomain": card.get("sourceDomain") or "",
        "sourceKind": card.get("sourceKind") or "",
        "sourceDateIso": published or None,
        "sourceDateLabel": label,
        "sourceDateVerified": bool(published),
        "dataDateIso": card.get("dataDate"),
        "verificationLevel": "reported",
        "verificationLabelHe": "דווח, טרם נבדק",
        "checked": False,
        "scoreChanging": False,
        "feedEligible": bool(published),
        "importance": 3,
        "affectedTopics": [TOPIC_SLUG[card["shortageTopic"]]]
        if card.get("shortageTopic") in TOPIC_SLUG else [],
        "tickers": [],
        "categoryHe": "תיקון רשמי" if card.get("isCorrection")
        else "הודעה רשמית",
        "clusterKey": "official-botchain-"
        + hashlib.sha1((card.get("link") or "").encode()).hexdigest()[:12],
        "collectedBy": "bot1-collector",
        "verifiedBy": "bot2-source-verifier",
        "filteredBy": "bot3-relevance-filter",
        "dedupedBy": "bot4-dedup",
        "fetchedAt": now.isoformat().replace("+00:00", "Z"),
    }


def run_bot_chain14(board, now, fetch_fn=None):
    """מריץ בוטים 1–4 על board ומפרסם מה שעבר. מחזיר (נוספו, כשלונות)."""
    events = board.setdefault("events", [])
    valid_topics = {t.get("slug") for t in board.get("topics", [])}
    failures = []
    stage = {"collected": 0, "afterBot2": 0, "afterBot3": 0, "afterBot4": 0}
    rejected = {}

    def reject(reason):
        key = (reason or "לא ידוע").split(":")[0].strip()[:80]
        rejected[key] = rejected.get(key, 0) + 1

    # בוט 1: אוסף רק מפידים מאומתים ברשימה המאושרת.
    cards = []
    feed_failures = []
    for feed_url in VERIFIED_FEEDS:
        got = collect_from_feed(
            feed_url, fetch_fn=fetch_fn, limit=FEED_ITEM_LIMIT,
            page_fallback_limit=PAGE_FALLBACK_LIMIT)
        for card in got:
            if str(card.get("reason") or "").startswith("הפיד לא נשלף"):
                feed_failures.append(f"{feed_url}: {card['reason']}")
        cards.extend(got)
    stage["collected"] = len(cards)
    failures.extend("בוט 1: " + f for f in feed_failures)

    # בוט 2, בוט 3, בוט 4 (מול מה שכבר באתר).
    cards = verify_cards(cards)
    stage["afterBot2"] = sum(c["status"] == "עבר" for c in cards)
    approvals = owner_approval_requests(cards)
    cards = filter_cards(cards)
    stage["afterBot3"] = sum(c["status"] == "עבר" for c in cards)
    cards = dedupe_cards(cards, history=_history_cards(board))
    stage["afterBot4"] = sum(c["status"] == "עבר" for c in cards)
    for card in cards:
        if card["status"] != "עבר":
            reject(card.get("reason"))

    # פרסום: רק מה שעבר הכול, טרי, עם נושא שקיים באתר.
    today = now.date() if hasattr(now, "date") else date.today()
    cutoff = (today - timedelta(days=MAX_AGE_DAYS)).isoformat()
    passed = [c for c in cards if c["status"] == "עבר"]
    passed.sort(key=lambda c: c.get("publishedDate") or "", reverse=True)
    next_id = max([int(e.get("id") or 0) for e in events] + [6000]) + 1
    per_source, added = {}, 0
    for card in passed:
        if added >= MAX_ADDED_PER_RUN:
            reject("מכסת ריצה")
            continue
        if per_source.get(card.get("sourceDomain"), 0) >= MAX_PER_SOURCE:
            reject("מכסת מקור")
            continue
        if (card.get("publishedDate") or "") < cutoff:
            reject("ידיעה ישנה מ־30 יום")
            continue
        slug = TOPIC_SLUG.get(card.get("shortageTopic") or "")
        if not slug or (valid_topics and slug not in valid_topics):
            reject("הנושא אינו קיים באתר")
            continue
        events.insert(0, _event_from_card(card, next_id, now))
        next_id += 1
        per_source[card.get("sourceDomain")] = \
            per_source.get(card.get("sourceDomain"), 0) + 1
        added += 1

    fed_domains = sorted({f.split("/")[2].removeprefix("www.")
                          for f in VERIFIED_FEEDS})
    board["botChain14"] = {
        "updatedAt": now.isoformat().replace("+00:00", "Z"),
        "bots": ["bot1-collector", "bot2-source-verifier",
                 "bot3-relevance-filter", "bot4-dedup"],
        "feeds": list(VERIFIED_FEEDS),
        "domainsWithVerifiedFeed": fed_domains,
        "domainsWithoutVerifiedFeed": [d for d in APPROVED_DOMAINS
                                       if d not in fed_domains],
        "stage": stage,
        "added": added,
        "rejected": rejected,
        "feedFailures": feed_failures,
        "ownerApprovalRequests": approvals,
        "noteHe": ("בוטים 1 עד 4 מחוברים לעדכון השעתי. מה שעבר אותם "
                   "מתפרסם כדווח, טרם נבדק, בלי השפעה על ציון, כי "
                   "בוטים 5 עד 9 עוד לא נבנו."),
    }
    return added, failures
