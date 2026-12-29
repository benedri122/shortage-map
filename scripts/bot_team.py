#!/usr/bin/env python3
"""קבוצת בוטים חינמית, בלי AI, לעדכון עצמאי של מפת המחסורים.

חלוקת תפקידים (כל בוט עושה דבר אחד, ובודק את הקודם):
1. WorldCollectorBot  — אוסף הודעות רק מפידים רשמיים רשומים מראש.
2. SourceVerifierBot  — מאמת 100% מקור רשמי: רשימת דומיינים סגורה,
   HTTPS בלבד, קישור באותו גוף רשמי, תאריך מדויק מהמקור. כל ספק = דחייה.
3. RelevanceBot       — משאיר רק מה שקשור למחסור/תחום/מניה במעקב,
   עם כותרת בעברית שאומרת מה קרה ולמה זה חשוב. בלי ניחושים.
4. DedupBot           — מונע כפילויות: קישור קנוני, מזהה מקור, כותרת
   מנורמלת ודמיון תוכן. אותו מידע לא נכנס פעמיים, גם ממקורות שונים.
5. HeadlineBot        — מתקן כותרות חוזרות/גנריות: כותרת עברית ספציפית
   ומגוונת, בנויה רק ממה שכתוב בכותרת המקורית (נושא, מקום, תקופה,
   כיוון, אחוז). יצירתי בניסוח, לא בעובדות: לא ממציא דבר.
6. UxAuditBot         — בודק חוויית אתר ונתונים: פיד דל/ישן, כפילויות,
   כותרות חוזרות, מקור חסר, תאריך חסר, טקסט אסור, גרסת מטמון.
   מדווח, לא משנה אתר.

אין כאן AI ואין מפתחות: רץ ב־GitHub Actions החינמי כל שעה.
פריט אוטומטי הוא תמיד "דווח, טרם נבדק" ואינו משפיע על ציון.
"""
from __future__ import annotations

import hashlib
import re
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
UA = "ShortagesMapBotTeam/1.0 (+personal research prototype; official feeds only)"

# ---------------------------------------------------------------------------
# רישום מקורות רשמיים — רשימה סגורה. מקור שלא כאן לא נכנס, נקודה.
# kind: government / central-bank / regulator / professional-org / company
# feeds: פידים רשמיים לאיסוף אוטומטי (נבדקו חיים לפני הוספה).
# domains: דומיינים שמותר לקישור להצביע אליהם עבור אותו גוף.
# ---------------------------------------------------------------------------
SOURCES = [
    # --- בנקים מרכזיים וכלכלה ---
    dict(id="fed", short="Federal Reserve", nameHe="הבנק המרכזי של ארה״ב (Federal Reserve)",
         kind="central-bank", domains=["federalreserve.gov"],
         feeds=["https://www.federalreserve.gov/feeds/press_monetary.xml",
                "https://www.federalreserve.gov/feeds/press_all.xml",
                "https://www.federalreserve.gov/feeds/g17.xml"]),
    dict(id="ecb", short="ECB", nameHe="הבנק המרכזי האירופי (ECB)", kind="central-bank",
         domains=["ecb.europa.eu"],
         feeds=["https://www.ecb.europa.eu/rss/press.html",
                "https://www.ecb.europa.eu/rss/statpress.html"]),
    dict(id="boi", nameHe="בנק ישראל", kind="central-bank",
         domains=["boi.org.il"], feeds=[]),
    dict(id="bls", short="BLS", nameHe="הלשכה האמריקאית לסטטיסטיקה של עבודה (BLS)",
         kind="government", domains=["bls.gov"], feeds=[]),  # פיד BLS לא אומת חי מהמחשב הזה
    dict(id="bea", short="BEA", nameHe="הלשכה האמריקאית לניתוח כלכלי (BEA)",
         kind="government", domains=["bea.gov"],
         feeds=["https://apps.bea.gov/rss/rss.xml"]),
    dict(id="treasury", nameHe="משרד האוצר של ארה״ב", kind="government",
         domains=["treasury.gov"], feeds=[]),
    dict(id="fred", nameHe="FRED / הבנק המרכזי של סנט לואיס",
         kind="central-bank", domains=["fred.stlouisfed.org", "stlouisfed.org"],
         feeds=[]),
    # --- אנרגיה וסחורות ---
    dict(id="eia", short="EIA", nameHe="מנהל המידע האנרגטי של ארה״ב (EIA)",
         kind="government", domains=["eia.gov"],
         feeds=["https://www.eia.gov/rss/todayinenergy.xml"]),
    dict(id="doe", short="משרד האנרגיה", nameHe="משרד האנרגיה של ארה״ב", kind="government",
         domains=["energy.gov"],
         feeds=["https://www.energy.gov/rss/hgeo/2282977"]),
    dict(id="iea", nameHe="סוכנות האנרגיה הבין־לאומית (IEA)",
         kind="professional-org", domains=["iea.org"], feeds=[]),
    dict(id="usda", short="USDA", nameHe="משרד החקלאות של ארה״ב (USDA)",
         kind="government", domains=["usda.gov"], feeds=[]),  # פיד USDA חסום מהמחשב הזה, לא עוקפים
    dict(id="ferc", nameHe="הוועדה הפדרלית לרגולציית אנרגיה (FERC)",
         kind="regulator", domains=["ferc.gov"], feeds=[]),
    dict(id="nrc", nameHe="הוועדה האמריקאית לרגולציה גרעינית (NRC)",
         kind="regulator", domains=["nrc.gov"], feeds=[]),
    # --- סחר, שבבים וביטחון ---
    dict(id="bis-export", nameHe="הלשכה האמריקאית לתעשייה וביטחון (BIS)",
         kind="government", domains=["bis.gov", "bis.doc.gov"], feeds=[]),
    dict(id="commerce", nameHe="משרד המסחר של ארה״ב", kind="government",
         domains=["commerce.gov"], feeds=[]),
    dict(id="ustr", nameHe="נציג הסחר של ארה״ב (USTR)", kind="government",
         domains=["ustr.gov"], feeds=[]),
    dict(id="defense", nameHe="משרד ההגנה של ארה״ב", kind="government",
         domains=["defense.gov", "war.gov"], feeds=[]),
    dict(id="fda", short="FDA", nameHe="מנהל המזון והתרופות של ארה״ב (FDA)",
         kind="regulator", domains=["fda.gov"], feeds=[]),  # פיד FDA לא אומת חי
    dict(id="noaa", nameHe="מנהל האוקיינוסים והאטמוספרה של ארה״ב (NOAA)",
         kind="government", domains=["noaa.gov", "weather.gov"], feeds=[]),
    # --- שוק ההון ודיווחי חברות ---
    dict(id="sec", nameHe="רשות ניירות הערך של ארה״ב (SEC EDGAR)",
         kind="regulator", domains=["sec.gov"],
         feeds=["https://www.sec.gov/news/pressreleases.rss"]),
    dict(id="cftc", nameHe="הוועדה האמריקאית למסחר בחוזים עתידיים (CFTC)",
         kind="regulator", domains=["cftc.gov"],
         feeds=["https://www.cftc.gov/rss.xml"]),
    dict(id="bis-org", nameHe="בנק הסליקה הבין־לאומי (BIS)",
         kind="central-bank", domains=["bis.org"],
         feeds=["https://www.bis.org/doclist/all_pressrels.rss"]),
    dict(id="boe", nameHe="הבנק המרכזי של אנגליה (Bank of England)",
         kind="central-bank", domains=["bankofengland.co.uk"],
         feeds=["https://www.bankofengland.co.uk/rss/news",
                "https://www.bankofengland.co.uk/rss/statistics"]),
    dict(id="nasdaqtrader", nameHe="Nasdaq Trader (רשימת מניות רשמית)",
         kind="professional-org", domains=["nasdaqtrader.com"], feeds=[]),
    dict(id="tase", nameHe="הבורסה לניירות ערך בתל אביב",
         kind="professional-org", domains=["tase.co.il"], feeds=[]),
    # --- ארגונים מקצועיים מוכרים בתחומי המחסורים ---
    dict(id="icsg", nameHe="קבוצת המחקר הבין־לאומית לנחושת (ICSG)",
         kind="professional-org", domains=["icsg.org"], feeds=[]),
    dict(id="silverinstitute", nameHe="מכון הכסף (Silver Institute)",
         kind="professional-org", domains=["silverinstitute.org"], feeds=[]),
    dict(id="ukmto", nameHe="UKMTO (דיווחי שילוח רשמיים)",
         kind="professional-org", domains=["ukmto.org"], feeds=[]),
    # --- חברות במעקב: אתר החברה / משקיעים בלבד ---
    dict(id="micron", nameHe="מיקרון", kind="company",
         domains=["micron.com"], feeds=[]),
    dict(id="tsmc", nameHe="TSMC", kind="company",
         domains=["tsmc.com"], feeds=[]),
    dict(id="skhynix", nameHe="SK hynix", kind="company",
         domains=["skhynix.com"], feeds=[]),
    dict(id="asml", nameHe="ASML", kind="company",
         domains=["asml.com"], feeds=[]),
    dict(id="nvidia", nameHe="אינבידיה", kind="company",
         domains=["nvidia.com"], feeds=[]),
    dict(id="broadcom", nameHe="ברודקום", kind="company",
         domains=["broadcom.com"], feeds=[]),
    dict(id="amd", nameHe="AMD", kind="company", domains=["amd.com"], feeds=[]),
    dict(id="cameco", nameHe="Cameco", kind="company",
         domains=["cameco.com"], feeds=[]),
    dict(id="bankofamerica", nameHe="Bank of America", kind="company",
         domains=["bankofamerica.com"], feeds=[]),
    dict(id="jpmorgan", nameHe="JPMorgan", kind="company",
         domains=["jpmorganchase.com", "jpmorgan.com"], feeds=[]),
]

OFFICIAL_DOMAINS = sorted({d for s in SOURCES for d in s["domains"]})
_SOURCE_BY_DOMAIN = {}
for _s in SOURCES:
    for _d in _s["domains"]:
        _SOURCE_BY_DOMAIN[_d] = _s


def host_of(url):
    try:
        return (urllib.parse.urlparse(str(url or "")).hostname or "").lower()
    except Exception:
        return ""


def domain_match(host, domain):
    return host == domain or host.endswith("." + domain)


def official_source_for_url(url):
    """הגוף הרשמי של הקישור, או None. HTTPS בלבד, בלי פרטי כניסה בכתובת."""
    p = urllib.parse.urlparse(str(url or ""))
    if p.scheme != "https" or p.username or p.password:
        return None
    host = (p.hostname or "").lower()
    if not host or re.fullmatch(r"[0-9.]+", host):  # כתובת IP אינה מקור רשמי
        return None
    for domain, source in _SOURCE_BY_DOMAIN.items():
        if domain_match(host, domain):
            return source
    return None


def is_official_url(url):
    return official_source_for_url(url) is not None


# ---------------------------------------------------------------------------
# בוט 2: אימות מקור — כל ספק נדחה. אין "כנראה רשמי".
# ---------------------------------------------------------------------------
class SourceVerifierBot:
    name = "מאמת מקור רשמי"

    @staticmethod
    def verify_feed_url(url):
        """פיד חייב להיות רשום מראש, מילה במילה, ברישום המקורות."""
        for s in SOURCES:
            if url in s["feeds"]:
                return s
        return None

    @staticmethod
    def verify_item(source, title, link, pub, now):
        """מחזיר (תקין, סיבת דחייה)."""
        if not title or len(title.strip()) < 8:
            return False, "כותרת חסרה"
        if not link:
            return False, "קישור חסר"
        owner = official_source_for_url(link)
        if owner is None:
            return False, "קישור לא רשמי"
        if owner["id"] != source["id"]:
            return False, "קישור לגוף אחר מהפיד"
        if pub is None:
            return False, "אין תאריך מדויק מהמקור"
        if pub > now + timedelta(hours=6):
            return False, "תאריך עתידי"
        if now - pub > timedelta(days=180):
            return False, "ישן מדי לפיד"
        return True, ""


def fetch_official(url, timeout=20):
    """שליפה עם בדיקת כל הפניה: הפניה לדומיין לא רשמי עוצרת הכול."""
    if official_source_for_url(url) is None:
        raise ValueError(f"refusing non-official URL: {host_of(url)}")

    class Guard(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            if official_source_for_url(newurl) is None:
                raise ValueError(f"redirect to non-official host: {host_of(newurl)}")
            return super().redirect_request(req, fp, code, msg, headers, newurl)

    opener = urllib.request.build_opener(Guard)
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*"})
    with opener.open(req, timeout=timeout) as r:
        if official_source_for_url(r.geturl()) is None:
            raise ValueError(f"final URL not official: {host_of(r.geturl())}")
        return r.read()


# ---------------------------------------------------------------------------
# בוט 1: איסוף מהעולם — רק פידים רשומים, בלי חיפוש חופשי באינטרנט.
# ---------------------------------------------------------------------------
def _item_date(item):
    for tag in ("pubDate", "published", "updated",
                "{http://purl.org/dc/elements/1.1/}date", "date"):
        raw = (item.findtext(tag) or "").strip()
        if not raw:
            continue
        try:
            d = parsedate_to_datetime(raw)
            if d:
                return d.astimezone(timezone.utc) if d.tzinfo else d.replace(tzinfo=timezone.utc)
        except Exception:
            pass
        try:
            d = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            return d.astimezone(timezone.utc) if d.tzinfo else d.replace(tzinfo=timezone.utc)
        except Exception:
            continue
    return None


def _item_link(item):
    link = (item.findtext("link") or "").strip()
    if link:
        return link
    for el in item.findall("{http://www.w3.org/2005/Atom}link"):
        href = (el.get("href") or "").strip()
        if href and el.get("rel") in (None, "alternate"):
            return href
    return ""


class WorldCollectorBot:
    name = "אוסף הודעות מהעולם"

    def __init__(self, fetch_fn=None):
        # fetch_fn מוזרק בבדיקות; בייצור תמיד fetch_official עם מגן הפניות.
        self.fetch_fn = fetch_fn or (lambda url, timeout=20: fetch_official(url, timeout))

    def collect(self):
        """מחזיר (מועמדים, כשלונות). מועמד = הודעה גולמית מהפיד הרשמי."""
        candidates, failures = [], []
        for source in SOURCES:
            for feed_url in source["feeds"]:
                if SourceVerifierBot.verify_feed_url(feed_url) is None:
                    failures.append(f"{source['id']}: פיד לא רשום נדחה")
                    continue
                try:
                    root = ET.fromstring(self.fetch_fn(feed_url, timeout=20))
                except Exception as e:
                    failures.append(f"{source['nameHe']}: {e}")
                    continue
                items = list(root.iter("item")) or \
                    list(root.iter("{http://www.w3.org/2005/Atom}entry"))
                # ממיינים מהחדש לישן לפני התקרה: פיד עם ארכיון ארוך
                # לא ידחוק את הידיעות הטריות מחוץ לחלון האיסוף.
                dated = [(_item_date(it), it) for it in items]
                dated.sort(key=lambda x: x[0] or datetime.min.replace(
                    tzinfo=timezone.utc), reverse=True)
                for pub, item in dated[:250]:
                    title = re.sub(r"\s+", " ", (item.findtext("title") or
                        item.findtext("{http://www.w3.org/2005/Atom}title") or "")).strip()
                    guid = (item.findtext("guid") or
                            item.findtext("{http://www.w3.org/2005/Atom}id") or "").strip()
                    desc = ""
                    for tag in ("{http://purl.org/rss/1.0/modules/content/}encoded",
                                "description", "summary",
                                "{http://www.w3.org/2005/Atom}summary",
                                "{http://www.w3.org/2005/Atom}content"):
                        raw = item.findtext(tag) or ""
                        desc = re.sub(r"\s+", " ", re.sub(
                            r"<[^>]+>", " ", raw)).strip()
                        if desc:
                            break
                    candidates.append(dict(source=source, feedUrl=feed_url,
                                           title=title, description=desc[:1200],
                                           link=_item_link(item),
                                           guid=guid, pub=pub))
        return candidates, failures


# ---------------------------------------------------------------------------
# בוט 3: רלוונטיות — כלל מדויק לכל תחום. אין התאמה = לא נכנס.
# (מילות מפתח, כותרת עברית, נושאי מחסור, מניות, למה חשוב, חשיבות)
# ---------------------------------------------------------------------------
RELEVANCE_RULES = [
    (("fomc statement", "federal funds rate"),
     "הבנק המרכזי בארה״ב פרסם החלטת ריבית",
     ["grid-equipment", "ai-memory"], ["GRID", "MU"],
     "הריבית קובעת כמה יקר לממן מפעלים ורשת חשמל. ריבית גבוהה יכולה לדחות הרחבת אספקה.", 4),
    (("monetary policy decision", "monetary policy decisions", "interest rate decision"),
     "פורסמה החלטת ריבית רשמית של בנק מרכזי",
     ["grid-equipment", "ai-memory"], ["GRID", "MU"],
     "הריבית קובעת כמה יקר לממן מפעלים ורשת חשמל. ריבית גבוהה יכולה לדחות הרחבת אספקה.", 4),
    (("economic projections", "summary of economic projections"),
     "הבנק המרכזי בארה״ב פרסם תחזיות כלכליות חדשות",
     ["grid-equipment", "ai-memory"], ["GRID", "MU"],
     "התחזיות מראות לאן הבנק המרכזי חושב שהריבית והכלכלה הולכות, וזה משפיע על מחיר הכסף לחברות.", 4),
    (("minutes of the federal open market", "fomc minutes"),
     "פורסמו פרוטוקולי הדיונים של הבנק המרכזי בארה״ב",
     ["grid-equipment"], ["GRID"],
     "הפרוטוקולים מראים איך מקבלי ההחלטות רואים את הכלכלה, ולכן לאן הריבית עשויה לזוז.", 3),
    (("consumer price index", "cpi for", "inflation"),
     "פורסם נתון רשמי על אינפלציה",
     ["copper", "fertilizer", "shipping"], ["COPX", "MOO", "SEA"],
     "אינפלציה גבוהה לוחצת להשאיר ריבית גבוהה ומייקרת חומרי גלם ושילוח לחברות.", 3),
    (("employment situation", "unemployment rate", "nonfarm payroll", "jobs report"),
     "פורסם נתון רשמי על שוק העבודה בארה״ב",
     ["ai-memory", "copper"], ["MU", "COPX"],
     "שוק עבודה חזק אומר ביקוש חזק ועובדים קשים לגיוס במפעלים; היחלשות מסמנת האטה בביקוש.", 3),
    (("gross domestic product", "gdp"),
     "פורסם נתון רשמי על צמיחת הכלכלה בארה״ב",
     ["copper", "grid-equipment"], ["COPX", "GRID"],
     "צמיחה מהירה מגדילה ביקוש לחשמל, מתכות וציוד; האטה מורידה את הלחץ על האספקה.", 3),
    (("retail sales", "consumer spending", "personal income"),
     "פורסם נתון רשמי על הוצאות הצרכנים בארה״ב",
     ["ai-memory", "shipping"], ["MU", "SEA"],
     "הוצאות צרכנים חזקות מגדילות ביקוש למוצרים, לשילוח ולשבבים.", 3),
    (("housing starts", "building permits", "new residential construction"),
     "פורסם נתון רשמי על בניית בתים בארה״ב",
     ["copper", "grid-equipment"], ["COPX", "GRID"],
     "יותר בנייה אומרת יותר ביקוש לנחושת, כבלים וציוד חשמל.", 3),
    (("industrial production", "manufacturing output", "factory orders"),
     "פורסם נתון רשמי על הייצור התעשייתי בארה״ב",
     ["copper", "rare-earths", "grid-equipment"], ["COPX", "REMX", "GRID"],
     "כשמפעלים מייצרים יותר, הם צורכים יותר נחושת, מתכות וציוד חשמל.", 3),
    (("semiconductor", "chip export", "export controls", "advanced computing"),
     "פורסם עדכון רשמי על שבבים ובקרת יצוא",
     ["ai-memory", "rare-earths"], ["MU", "NVDA", "ASML"],
     "מגבלות יצוא ושבבים קובעות מי יכול לקנות כוח מחשוב, ומחמירות מחסור קיים.", 4),
    (("artificial intelligence", "data center", "datacenter"),
     "פורסם עדכון רשמי על בינה מלאכותית ומרכזי נתונים",
     ["ai-memory", "grid-equipment"], ["MU", "NVDA", "GRID"],
     "מרכזי נתונים צורכים זיכרון מהיר וחשמל בכמויות גדולות, וזה לב המחסור.", 4),
    (("critical mineral", "rare earth", "lithium", "cobalt", "graphite"),
     "פורסם עדכון רשמי על מינרלים חיוניים",
     ["rare-earths", "copper"], ["REMX", "COPX"],
     "מינרלים חיוניים הם חומרי הגלם של מגנטים, סוללות ורשת חשמל. האספקה שלהם היא צוואר בקבוק.", 4),
    (("copper",),
     "פורסם עדכון רשמי על נחושת",
     ["copper", "grid-equipment"], ["COPX", "FCX"],
     "נחושת היא חומר מרכזי בכבלים וברשת החשמל; אספקה הדוקה מעלה מחיר לכורים ועלות ליצרנים.", 3),
    (("transformer", "grid interconnection", "transmission line", "power grid"),
     "פורסם עדכון רשמי על רשת החשמל וציוד חשמל",
     ["grid-equipment", "copper"], ["GRID", "COPX"],
     "שנאים וקווי הולכה הם צוואר בקבוק: בלעדיהם אי אפשר לחבר מפעלים ומרכזי נתונים לחשמל.", 4),
    (("electricity generation", "electric power", "power plant", "electricity prices"),
     "פורסם נתון רשמי על חשמל וייצור חשמל",
     ["grid-equipment", "copper"], ["GRID", "COPX"],
     "ביקוש לחשמל הוא ביקוש לשנאים, כבלים ונחושת. כשהוא גדל מהר, המחסור בציוד מחמיר.", 3),
    (("natural gas storage", "gas inventories", "working gas"),
     "פורסם נתון רשמי על מלאי הגז הטבעי",
     ["fertilizer", "grid-equipment"], ["MOO", "NEE"],
     "מלאי גז נמוך אומר כרית ביטחון קטנה: מחיר הגז, הדשנים והחשמל יכול לקפוץ מהר.", 3),
    (("liquefied natural gas", "lng export", "natural gas prices"),
     "פורסם עדכון רשמי על גז טבעי",
     ["fertilizer", "grid-equipment"], ["MOO", "NEE"],
     "גז הוא חומר גלם לדשנים ודלק לתחנות כוח. המחיר שלו קובע עלות ייצור.", 3),
    (("crude oil inventories", "petroleum status", "oil inventories",
      "crude oil prices", "gasoline prices", "diesel prices"),
     "פורסם נתון רשמי על נפט ודלקים",
     ["shipping", "fertilizer"], ["SEA", "XOM", "CVX"],
     "נפט ודלקים יקרים מייקרים שילוח ודשנים, ומעלים הכנסות לחברות אנרגיה.", 3),
    (("nuclear reactor", "nuclear power", "uranium"),
     "פורסם עדכון רשמי על חשמל גרעיני ואורניום",
     ["uranium", "grid-equipment"], ["URA", "GRID"],
     "יותר חשמל גרעיני אומר יותר ביקוש לאורניום, ופחות לחץ על שאר מקורות החשמל.", 3),
    (("solar", "wind turbine", "battery storage", "renewable"),
     "פורסם עדכון רשמי על אנרגיה מתחדשת ואגירה",
     ["grid-equipment", "copper", "silver"], ["GRID", "COPX", "SIL"],
     "אנרגיה מתחדשת ואגירה צורכות כבלים, שנאים, כסף ונחושת, ומגדילות את הלחץ על האספקה.", 3),
    (("fertilizer", "potash", "ammonia", "crop production", "wheat", "corn crop"),
     "פורסם עדכון רשמי על חקלאות ודשנים",
     ["fertilizer", "shipping"], ["MOO", "SEA"],
     "דשנים ויבולים קובעים מחירי מזון ועלות לחקלאים; מחסור בהם מתגלגל לכל שרשרת המזון.", 3),
    (("shipping", "strait", "port congestion", "maritime", "vessel"),
     "פורסם עדכון רשמי על שילוח ימי",
     ["shipping", "fertilizer"], ["SEA", "MOO"],
     "שילוח תקוע מייקר הובלת סחורות ומאריך זמני אספקה לכל התעשייה.", 3),
    (("tariff", "trade deficit", "imports and exports", "trade agreement"),
     "פורסם עדכון רשמי על סחר ומכסים",
     ["copper", "rare-earths", "shipping"], ["COPX", "REMX", "SEA"],
     "מכסים וסחר קובעים מאיפה חומרי גלם מגיעים ובאיזה מחיר, ויכולים להחמיר מחסור.", 3),
    (("defense contract", "military aid", "missile", "ammunition"),
     "פורסם עדכון רשמי על ביטחון וציוד צבאי",
     ["rare-earths", "copper"], ["REMX", "LMT", "RTX"],
     "ייצור ביטחוני צורך מתכות נדירות, שבבים ונחושת, ומתחרה על אותה אספקה מוגבלת.", 3),
    (("fda approves", "drug approval", "vaccine", "medical device"),
     "פורסם עדכון רשמי על תרופות ובריאות",
     ["ai-memory"], ["LLY", "PFE"],
     "אישורי תרופות מזיזים חברות בריאות גדולות, והן חלק מהתחומים במעקב.", 3),
    (("bank stress test", "banking supervision", "financial stability"),
     "פורסם עדכון רשמי על בנקים ויציבות פיננסית",
     ["grid-equipment"], ["JPM", "BAC"],
     "בנקים חזקים מממנים מפעלים ורשת חשמל; לחץ בבנקים מייקר את המימון לכולם.", 3),
    (("hurricane", "wildfire", "flood damage", "severe weather"),
     "פורסם עדכון רשמי על מזג אוויר קיצוני",
     ["shipping", "fertilizer", "grid-equipment"], ["SEA", "MOO", "GRID"],
     "מזג אוויר קיצוני פוגע בנמלים, ביבולים וברשת החשמל, ויכול ליצור מחסור פתאומי.", 3),
]


class RelevanceBot:
    name = "מסנן רלוונטיות"

    @staticmethod
    def classify(title, valid_topics):
        """מחזיר dict עם כותרת עברית/נושאים/מניות/למה, או None אם לא רלוונטי."""
        low = " " + title.lower() + " "
        best = None
        for keys, he, topics, tickers, why, importance in RELEVANCE_RULES:
            hits = [k for k in keys if k in low]
            if not hits:
                continue
            # מילה מוקדמת בכותרת היא נושא הידיעה; מאוחרת היא פרט משני.
            score = (max(len(k) for k in hits) + 10 * len(hits)
                     + max(0, 40 - min(low.find(k) for k in hits)))
            if best is None or score > best[0]:
                best = (score, he, topics, tickers, why, importance, hits)
        if best is None:
            return None
        _, he, topics, tickers, why, importance, hits = best
        return dict(titleHe=he, topics=[t for t in topics if t in valid_topics],
                    tickers=tickers, whyHe=why, importance=importance,
                    matchedKeywords=hits, relevanceScore=best[0])


# ---------------------------------------------------------------------------
# בוט 4: מניעת כפילויות — אותו מידע לא נכנס פעמיים, בשום צורה.
# ---------------------------------------------------------------------------
_TRACKING_PARAMS = {"utm_source", "utm_medium", "utm_campaign", "utm_term",
                    "utm_content", "fbclid", "gclid", "mc_cid", "mc_eid"}


def canonical_url(url):
    p = urllib.parse.urlparse(str(url or ""))
    host = (p.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    path = re.sub(r"/+$", "", p.path or "/") or "/"
    query = urllib.parse.urlencode(sorted(
        (k, v) for k, v in urllib.parse.parse_qsl(p.query)
        if k.lower() not in _TRACKING_PARAMS))
    return f"{host}{path}" + (f"?{query}" if query else "")


def normalize_title(title):
    t = re.sub(r"[^a-z0-9\u0590-\u05ff ]+", " ", str(title or "").lower())
    return re.sub(r"\s+", " ", t).strip()


def _tokens(title):
    return {w for w in normalize_title(title).split() if len(w) > 2}


def fingerprint(url):
    return hashlib.sha256(canonical_url(url).encode()).hexdigest()[:16]


class DedupBot:
    name = "מונע כפילויות"

    def __init__(self, existing_events):
        self.urls, self.titles, self.clusters, self.guids = set(), set(), set(), set()
        self.recent = []  # (tokens, date) לדמיון תוכן
        for e in existing_events or []:
            self.register(e)

    def register(self, e):
        if e.get("sourceUrl"):
            self.urls.add(canonical_url(e["sourceUrl"]))
        for t in (e.get("sourceTitle"), e.get("titleHe")):
            if t:
                self.titles.add(normalize_title(t))
        if e.get("clusterKey"):
            self.clusters.add(e["clusterKey"])
        if e.get("sourceGuid"):
            self.guids.add(e["sourceGuid"])
        toks = _tokens(e.get("sourceTitle") or e.get("titleHe") or "")
        if toks:
            self.recent.append((toks, str(e.get("sourceDateIso") or "")[:10]))

    def is_duplicate(self, title, link, guid, pub, cluster):
        if canonical_url(link) in self.urls:
            return "אותו קישור כבר קיים"
        if guid and guid in self.guids:
            return "אותו מזהה מקור כבר קיים"
        if cluster in self.clusters:
            return "אותו אירוע כבר קיים"
        norm = normalize_title(title)
        pub_day = pub.date().isoformat() if pub else ""
        if norm in self.titles:
            # אותה כותרת בדיוק באותו יום = כפילות; כותרת חוזרת בחודש אחר
            # (למשל נתון חודשי) היא מידע חדש.
            for toks, day in self.recent:
                if day == pub_day and toks == _tokens(title):
                    return "אותה כותרת באותו יום"
        toks = _tokens(title)
        if len(toks) >= 5:
            for other, day in self.recent:
                if day and pub_day and abs(
                        (datetime.fromisoformat(pub_day) -
                         datetime.fromisoformat(day)).days) > 3:
                    continue
                union = toks | other
                if union and len(toks & other) / len(union) >= 0.82:
                    return "תוכן כמעט זהה לידיעה קיימת"
        return ""


def dedupe_events(events):
    """מנקה כפילויות קיימות: שומר נבדק > דווח, חשיבות, חדש יותר."""
    kept, removed = [], 0
    ranked = sorted(events or [], key=lambda e: (
        1 if e.get("verificationLevel") == "checked" else 0,
        e.get("importance") or 0, str(e.get("fetchedAt") or "")), reverse=True)
    bot = DedupBot([])
    for e in ranked:
        pub = None
        try:
            pub = datetime.fromisoformat(
                str(e.get("sourceDateIso") or "")[:10]).replace(tzinfo=timezone.utc)
        except Exception:
            pass
        dup = bot.is_duplicate(e.get("sourceTitle") or e.get("titleHe") or "",
                               e.get("sourceUrl") or "", e.get("sourceGuid") or "",
                               pub, e.get("clusterKey") or "")
        if dup:
            removed += 1
            continue
        bot.register(e)
        kept.append(e)
    return kept, removed


# ---------------------------------------------------------------------------
# בוט 5: כותרות — מתקן כותרות חוזרות/גנריות. יצירתי בניסוח, לא בעובדות:
# כל פרט בכותרת החדשה (נושא, מקום, תקופה, כיוון, אחוז) נלקח מהכותרת
# המקורית של המקור הרשמי או מהמטא־נתונים (מקור, תאריך). אין פרט במקור =
# אין פרט בכותרת. כותרת ידנית/נבדקת לא נוגעים בה.
# ---------------------------------------------------------------------------
_HEADLINE_SUBJECTS = [
    ("natural gas storage", "מלאי הגז הטבעי במאגרים"),
    ("working gas in storage", "מלאי הגז הטבעי במאגרים"),
    ("liquefied natural gas exports", "יצוא הגז הנוזלי"),
    ("lng exports", "יצוא הגז הנוזלי"),
    ("crude oil inventories", "מלאי הנפט הגולמי"),
    ("petroleum status report", "דוח מצב הנפט"),
    ("crude oil prices", "מחירי הנפט הגולמי"),
    ("natural gas prices", "מחירי הגז הטבעי"),
    ("gasoline prices", "מחירי הבנזין"),
    ("diesel prices", "מחירי הסולר"),
    ("electricity prices", "מחירי החשמל"),
    ("electricity generation", "ייצור החשמל"),
    ("consumer spending by state", "הוצאות הצרכנים לפי מדינה"),
    ("personal income and outlays", "ההכנסה האישית וההוצאות"),
    ("personal consumption expenditures", "הוצאות הצרכנים"),
    ("consumer spending", "הוצאות הצרכנים"),
    ("personal income", "ההכנסה האישית"),
    ("retail sales", "המכירות הקמעונאיות"),
    ("gross domestic product by state", "התוצר לפי מדינה"),
    ("gross domestic product by county", "התוצר לפי מחוז"),
    ("gross domestic product", "התוצר המקומי הגולמי"),
    ("consumer price index", "מדד המחירים לצרכן"),
    ("federal funds rate", "הריבית בארה״ב"),
    ("fomc statement", "החלטת ריבית בארה״ב"),
    ("monetary policy decision", "החלטת ריבית"),
    ("interest rate decision", "החלטת ריבית"),
    ("economic projections", "תחזיות הבנק המרכזי"),
    ("fomc minutes", "פרוטוקולי הבנק המרכזי"),
    ("employment situation", "מצב התעסוקה"),
    ("unemployment rate", "שיעור האבטלה"),
    ("semiconductor export controls", "בקרת יצוא השבבים"),
    ("export controls", "בקרת היצוא"),
    ("semiconductors", "השבבים"),
    ("semiconductor", "השבבים"),
    ("artificial intelligence", "הבינה המלאכותית"),
    ("data centers", "מרכזי הנתונים"),
    ("data center", "מרכזי הנתונים"),
    ("critical minerals", "המינרלים החיוניים"),
    ("rare earths", "המתכות הנדירות"),
    ("rare earth", "המתכות הנדירות"),
    ("grid interconnection", "חיבור לרשת החשמל"),
    ("transmission lines", "קווי ההולכה"),
    ("transmission line", "קווי ההולכה"),
    ("power grid", "רשת החשמל"),
    ("transformers", "השנאים"),
    ("transformer", "השנאים"),
    ("battery storage", "אגירת האנרגיה בסוללות"),
    ("wind turbines", "טורבינות הרוח"),
    ("wind turbine", "טורבינות הרוח"),
    ("solar power", "האנרגיה הסולארית"),
    ("nuclear power", "החשמל הגרעיני"),
    ("nuclear reactors", "הכורים הגרעיניים"),
    ("housing starts", "בניית הבתים"),
    ("building permits", "היתרי הבנייה"),
    ("industrial production", "הייצור התעשייתי"),
    ("manufacturing output", "תפוקת הייצור"),
    ("factory orders", "הזמנות המפעלים"),
    ("trade deficit", "הגירעון המסחרי"),
    ("bank stress test", "מבחני הלחץ לבנקים"),
    ("financial stability", "היציבות הפיננסית"),
    ("defense contracts", "החוזים הביטחוניים"),
    ("defense contract", "החוזים הביטחוניים"),
    ("drug approval", "אישורי התרופות"),
    ("port congestion", "העומס בנמלים"),
    ("refineries", "בתי הזיקוק"),
    ("refinery", "בתי הזיקוק"),
    ("inflation", "האינפלציה"),
    ("unemployment", "האבטלה"),
    ("copper", "הנחושת"),
    ("lithium", "הליתיום"),
    ("cobalt", "הקובלט"),
    ("graphite", "הגרפיט"),
    ("uranium", "האורניום"),
    ("fertilizers", "הדשנים"),
    ("fertilizer", "הדשנים"),
    ("potash", "האשלג"),
    ("ammonia", "האמוניה"),
    ("wheat", "החיטה"),
    ("corn crop", "התירס"),
    ("shipping", "השילוח הימי"),
    ("maritime", "השילוח הימי"),
    ("tariffs", "המכסים"),
    ("tariff", "המכסים"),
    ("missiles", "הטילים"),
    ("missile", "הטילים"),
    ("ammunition", "התחמושת"),
    ("hurricane", "ההוריקן"),
    ("wildfires", "שרפות היער"),
    ("wildfire", "שרפות היער"),
    ("flooding", "השיטפונות"),
    ("flood", "השיטפונות"),
    ("solar", "האנרגיה הסולארית"),
    ("renewable energy", "האנרגיה המתחדשת"),
    ("coal", "הפחם"),
    ("silver", "הכסף"),
    ("gold", "הזהב"),
    ("natural gas", "הגז הטבעי"),
    ("crude oil", "הנפט הגולמי"),
    ("petroleum", "הנפט"),
    ("oil", "הנפט"),
    ("gdp", "התוצר המקומי הגולמי"),
    ("cpi", "מדד המחירים לצרכן"),
]
# מקום -> צורת "במקום" תקינה בעברית
_HEADLINE_PLACES = [
    ("pacific northwest", "בצפון־מערב ארה״ב"),
    ("gulf coast", "בחוף המפרץ"),
    ("euro area", "בגוש האירו"),
    ("united kingdom", "בבריטניה"),
    ("south korea", "בדרום קוריאה"),
    ("saudi arabia", "בערב הסעודית"),
    ("red sea", "בים האדום"),
    ("suez canal", "בתעלת סואץ"),
    ("strait of hormuz", "במצר הורמוז"),
    ("hormuz", "במצר הורמוז"),
    ("alaska", "באלסקה"), ("arizona", "באריזונה"),
    ("california", "בקליפורניה"), ("texas", "בטקסס"),
    ("florida", "בפלורידה"), ("new york", "בניו יורק"),
    ("midwest", "במערב התיכון של ארה״ב"),
    ("europe", "באירופה"), ("china", "בסין"), ("japan", "ביפן"),
    ("india", "בהודו"), ("russia", "ברוסיה"), ("ukraine", "באוקראינה"),
    ("israel", "בישראל"), ("taiwan", "בטאיוואן"), ("canada", "בקנדה"),
    ("mexico", "במקסיקו"), ("australia", "באוסטרליה"),
    ("chile", "בצ׳ילה"), ("peru", "בפרו"), ("indonesia", "באינדונזיה"),
    ("iran", "באיראן"), ("germany", "בגרמניה"), ("france", "בצרפת"),
]
_HEADLINE_MONTHS = {
    "january": "ינואר", "february": "פברואר", "march": "מרץ",
    "april": "אפריל", "may": "מאי", "june": "יוני", "july": "יולי",
    "august": "אוגוסט", "september": "ספטמבר", "october": "אוקטובר",
    "november": "נובמבר", "december": "דצמבר",
}
_HEADLINE_QUARTERS = {"1": "הראשון", "2": "השני", "3": "השלישי", "4": "הרביעי",
                      "first": "הראשון", "second": "השני",
                      "third": "השלישי", "fourth": "הרביעי"}
_RISE_WORDS = ("rise", "rises", "rose", "rising", "increase", "increases",
               "increased", "increasing", "climb", "climbs", "climbed",
               "jump", "jumps", "jumped", "surge", "surges", "surged",
               "grow", "grows", "grew", "growth accelerates")
_FALL_WORDS = ("fall", "falls", "fell", "falling", "decrease", "decreases",
               "decreased", "decreasing", "drop", "drops", "dropped",
               "decline", "declines", "declined", "slump", "slumps",
               "slumped", "shrink", "shrinks", "shrank")
_GENERIC_TITLES = {rule[1] for rule in RELEVANCE_RULES} | {
    "פורסמה הודעה רשמית חדשה על אנרגיה וכלכלה"}
_GENERIC_PREFIXES = ("פורסם נתון רשמי על", "פורסם עדכון רשמי על",
                     "פורסמה הודעה רשמית", "פורסמה החלטת ריבית רשמית",
                     "פורסם נתון רשמי", "פורסם עדכון רשמי")


def _headline_subject(source_title, old_title):
    low = " " + source_title.lower() + " "
    best = None
    for key, he in _HEADLINE_SUBJECTS:
        m = re.search(r"(?<![a-z])" + re.escape(key) + r"(?![a-z])", low)
        if m and (best is None or len(key) > best[0]
                  or (len(key) == best[0] and m.start() < best[1])):
            best = (len(key), m.start(), he)
    if best:
        return best[2]
    # נפילה חזרה: הנושא מתוך הכותרת הגנרית הישנה עצמה, בלי להמציא.
    m = re.match(r"פורסם (?:נתון|עדכון) רשמי על (.+?)(?: \([^)]+\))?$",
                 old_title or "")
    return m.group(1).strip() if m else ""


def _headline_detail(source_title):
    """מקום/תקופה/כיוון/אחוז — רק אם כתובים בכותרת המקורית."""
    low = " " + source_title.lower() + " "
    place = next((he for key, he in _HEADLINE_PLACES
                  if re.search(r"(?<![a-z])" + re.escape(key) + r"(?![a-z])", low)), "")
    period = ""
    m = re.search(r"\bq([1-4])\s*(20\d\d)\b", low) or \
        re.search(r"\b(first|second|third|fourth) quarter(?: of)?\s*(20\d\d)?", low)
    if m:
        period = f"הרבעון {_HEADLINE_QUARTERS[m.group(1)]}"
        if m.group(2):
            period += f" של {m.group(2)}"
    else:
        m = re.search(r"\b(" + "|".join(_HEADLINE_MONTHS) + r")\s+(20\d\d)\b", low)
        if m:
            period = f"{_HEADLINE_MONTHS[m.group(1)]} {m.group(2)}"
    direction = ""
    if any(re.search(r"(?<![a-z])" + w + r"(?![a-z])", low) for w in _RISE_WORDS):
        direction = "בעלייה"
    elif any(re.search(r"(?<![a-z])" + w + r"(?![a-z])", low) for w in _FALL_WORDS):
        direction = "בירידה"
    m = re.search(r"(\d+(?:\.\d+)?)\s*(?:%|percent\b)", low)
    percent = f"{m.group(1)}%" if m else ""
    return place, period, direction, percent



# --- דיווחי SEC: כותרת מהמטא־נתונים הרשמיים של הדיווח עצמו ---
# סעיף 8-K אומר על מה הדיווח (תוצאות, הנהלה, הסכם...), reportDate אומר
# לאיזו תקופה. זה כל מה שהכותרת רשאית לומר: בלי כיוון, בלי "היכה תחזית",
# בלי סיבה שלא כתובה בדיווח. סעיף לא מוכר = לא מנחשים מה הוא.
_SEC_ITEMS_HE = {
    "1.01": "הסכם מהותי חדש",
    "1.02": "סיום הסכם מהותי",
    "1.03": "הליך פשיטת רגל או כינוס נכסים",
    "1.04": "בטיחות במכרות",
    "1.05": "אירוע אבטחת סייבר מהותי",
    "2.01": "רכישה או מכירה של נכסים",
    "2.02": "תוצאות כספיות",
    "2.03": "התחייבות כספית חדשה",
    "2.04": "האצת התחייבות כספית",
    "2.05": "עלויות יציאה או צמצום פעילות",
    "2.06": "ירידת ערך נכסים",
    "3.01": "התראה על מחיקה מהמסחר או אי־עמידה בכללי רישום",
    "3.02": "מכירת מניות שלא בהנפקה ציבורית",
    "3.03": "שינוי בזכויות בעלי המניות",
    "4.01": "החלפת רואה החשבון המבקר",
    "4.02": "דוחות קודמים שאין להסתמך עליהם",
    "5.01": "שינוי בשליטה בחברה",
    "5.02": "שינוי בנושאי משרה או בדירקטורים",
    "5.03": "שינוי בתקנון החברה",
    "5.04": "הקפאת תוכניות הטבה לעובדים",
    "5.05": "שינוי בקוד האתי",
    "5.06": "שינוי במעמד החברה כחברה מדווחת",
    "5.07": "תוצאות הצבעת בעלי מניות",
    "5.08": "מועמדים לדירקטוריון מבעלי מניות",
    "6.01": "דיווח על ניירות ערך מגובי נכסים",
    "7.01": "מידע שפורסם לציבור המשקיעים",
    "8.01": "אירוע אחר שדווח לרשות",
    # 9.01 = נספחים בלבד, לא נושא בפני עצמו.
}
_SEC_FORM_HE = {
    "8-K": "דיווח על אירוע",
    "10-Q": "דוח רבעוני",
    "10-K": "דוח שנתי",
    "20-F": "דוח שנתי של חברה זרה",
    "6-K": "דיווח של חברה זרה",
}
_SEC_MONTHS_HE = ["ינואר", "פברואר", "מרץ", "אפריל", "מאי", "יוני",
                  "יולי", "אוגוסט", "ספטמבר", "אוקטובר", "נובמבר", "דצמבר"]


def _sec_period_he(report_date):
    """'2026-09-30' -> 'הרבעון שהסתיים בספטמבר 2026'. בלי תאריך = ''."""
    m = re.match(r"^(20\d\d)-(\d{2})-(\d{2})$", str(report_date or ""))
    if not m:
        return ""
    month = int(m.group(2))
    if not 1 <= month <= 12:
        return ""
    return f"התקופה שהסתיימה ב{_SEC_MONTHS_HE[month - 1]} {m.group(1)}"


def _sec_company_he(event):
    """שם החברה מהכותרת המקורית שלנו ('דוח חדש של X (TK): ...')."""
    old = str(event.get("headlineOriginalHe") or event.get("titleHe") or "")
    m = re.match(r"דוח חדש של (.+?) \([A-Z.]{1,6}\):", old)
    if m:
        return m.group(1).strip()
    tickers = event.get("tickers") or []
    return str(tickers[0]) if tickers else ""


def compose_sec_headline(event):
    """כותרת מעניינת לדיווח SEC, רק ממה שהדיווח עצמו אומר.

    מעניין בניסוח (שאלה, פתיחה, מבט), מדויק בעובדות: חברה, סוג דוח,
    נושא הסעיף ותקופה — כולם מהמטא־נתונים של SEC. אין כיוון ואין
    פרשנות: תוצאות כספיות אינן "תוצאות חזקות" עד שקוראים אותן.
    """
    form = str(event.get("secForm") or "").upper()
    if not form:
        m = re.search(r"\b(8-K|10-Q|10-K|20-F|6-K)(/A)?\b",
                      str(event.get("sourceTitle") or ""))
        form = (m.group(1) + (m.group(2) or "")) if m else ""
    if not form:
        return ""
    company = _sec_company_he(event)
    if not company:
        return ""
    ticker = (event.get("tickers") or [""])[0]
    amended = form.endswith("/A")
    base_form = form[:-2] if amended else form
    form_he = _SEC_FORM_HE.get(base_form, "דיווח")
    items = [str(i).strip() for i in (event.get("secItems") or [])]
    topics = [_SEC_ITEMS_HE[i] for i in items if i in _SEC_ITEMS_HE]
    period = _sec_period_he(event.get("secReportDate"))
    day = str(event.get("sourceDateIso") or "")[:10]
    date_he = f"{day[8:10]}.{day[5:7]}.{day[:4]}" if len(day) == 10 else ""
    if amended:
        core = f"{company} תיקנה דיווח קודם"
        detail = topics[0] if topics else form_he
        templates = [
            "{core}: {detail} (תיקון {form})",
            "תיקון אצל {company}: דיווח על {detail} הוגש מחדש",
            "{company} הגישה תיקון ל־SEC — {detail}",
        ]
    elif topics:
        detail = topics[0]
        if len(topics) > 1:
            detail += f" וגם {topics[1]}"
        templates = [
            "{company}: {detail} — דיווח רשמי ל־SEC",
            "מה {company} דיווחה? {detail}",
            "{detail} אצל {company}: הדיווח הרשמי פורסם",
            "על השולחן אצל {company}: {detail}",
            "דיווח חדש של {company}: {detail}",
        ]
        core = company
    elif period and base_form in ("10-Q", "10-K", "20-F"):
        detail = period
        templates = [
            "{company} פרסמה {form_he}: {detail}",
            "המספרים של {company} על השולחן: {form_he}, {detail}",
            "{form_he} של {company} — {detail}",
            "מה כתוב בדיווח של {company}? {form_he}, {detail}",
        ]
        core = company
    else:
        detail = form_he
        templates = [
            "{company} הגישה {form_he} ל־SEC",
            "דיווח חדש של {company}: {form_he} פורסם",
            "{form_he} של {company}: מה כתוב בו?",
        ]
        core = company
    seed = str(event.get("clusterKey") or event.get("sourceUrl") or company)
    pick = int(hashlib.sha256(seed.encode()).hexdigest(), 16) % len(templates)
    title = templates[pick].format(core=core, company=company,
                                   detail=detail, form=form,
                                   form_he=form_he)
    if ticker and f"({ticker})" not in title:
        title += f" ({ticker})"
    return title


class HeadlineBot:
    name = "בוט כותרות"

    @staticmethod
    def is_bad(title, title_counts):
        base = re.sub(r"\s*\([^)]+\)\s*$", "", title or "").strip()
        return (base in _GENERIC_TITLES
                or base.startswith(_GENERIC_PREFIXES)
                or (base.startswith("דוח חדש של") and "טופס" in base)
                or title_counts.get(title, 0) > 1)

    @staticmethod
    def compose(event):
        """כותרת חדשה מהכותרת המקורית בלבד, או '' אם אין ממה לבנות."""
        # דיווח SEC: כותרת מהסעיפים/תקופה של הדיווח עצמו.
        if (str(event.get("clusterKey") or "").startswith("sec-")
                or event.get("sourceDomain") == "www.sec.gov"
                or event.get("secForm")):
            sec_title = compose_sec_headline(event)
            if sec_title:
                return sec_title
        source_title = str(event.get("sourceTitle") or "")
        old = str(event.get("headlineOriginalHe") or event.get("titleHe") or "")
        subject = _headline_subject(source_title, old)
        if not subject:
            return ""
        place, period, direction, percent = _headline_detail(source_title)
        core = subject
        if place:
            core = f"{subject} {place}"
        if direction:
            core = f"{core} {direction}"
        if percent:
            core = f"{core} ({percent})"
        if period:
            core = f"{core}, {period}"
        # ניסוחים מגוונים שלא מוסיפים טענה: שאלה, מבט, מרכז.
        templates = [
            "{core}: מה אומר העדכון הרשמי?",
            "מבט רשמי על {core}",
            "{core} במרכז העדכון הרשמי",
            "מה קורה עם {core}? נתון רשמי חדש",
            "{core}: עדכון רשמי שכדאי להכיר",
            "עדכון רשמי על {core}",
        ]
        seed = str(event.get("clusterKey") or event.get("sourceUrl")
                   or source_title)
        pick = int(hashlib.sha256(seed.encode()).hexdigest(), 16) % len(templates)
        return templates[pick].format(core=core)

    @staticmethod
    def fix(events):
        """מתקן כותרות רעות ומבטיח ייחודיות. מחזיר (שונו, דוגמאות)."""
        counts = {}
        for e in events:
            counts[e.get("titleHe")] = counts.get(e.get("titleHe"), 0) + 1
        fixable, taken = [], set()
        for e in events:
            title = str(e.get("titleHe") or "")
            manual = (e.get("verificationLevel") == "checked"
                      or not e.get("sourceTitle")
                      or str(e.get("sourceTitle")) == title)
            if not manual and (e.get("headlineByBot")
                               or HeadlineBot.is_bad(title, counts)):
                fixable.append(e)
            elif title:
                taken.add(title)
        changed, examples = 0, []
        for e in fixable:
            old = str(e.get("titleHe") or "")
            new = HeadlineBot.compose(e) or old
            if new in taken:  # ייחודיות: תאריך, אחר כך מקור, אחר כך מונה
                day = str(e.get("sourceDateIso") or "")[:10]
                suffix = ""
                if len(day) == 10:
                    suffix = f" · {day[8:10]}.{day[5:7]}"
                if new + suffix in taken or not suffix:
                    src = official_source_for_url(e.get("sourceUrl") or "")
                    short = (src or {}).get("short") or e.get("sourceName") or ""
                    suffix = f"{suffix} ({short})" if short else suffix
                candidate, n = new + suffix, 2
                while candidate in taken:
                    candidate = f"{new}{suffix} · עדכון נוסף {n}"
                    n += 1
                new = candidate
            taken.add(new)
            if new != old:
                e.setdefault("headlineOriginalHe", old)
                e["titleHe"] = new
                e["headlineByBot"] = True
                body = str(e.get("whatChangedHe") or "")
                base = re.sub(r"\s*\([^)]+\)\s*$", "", old).strip()
                for prefix in (old, base):
                    if prefix and body.startswith(prefix + "."):
                        e["whatChangedHe"] = new + body[len(prefix):]
                        break
                changed += 1
                if len(examples) < 5:
                    examples.append(dict(beforeHe=old, afterHe=new))
        return changed, examples


# ---------------------------------------------------------------------------
# בוט 6: חוויית אתר — בודק ומדווח, לא משנה אתר ולא חוסם עדכון נתונים.
# ---------------------------------------------------------------------------
class UxAuditBot:
    name = "בודק חוויית אתר"

    @staticmethod
    def audit(board, now, root=ROOT):
        findings = []
        events = board.get("events") or []
        cutoff = (now - timedelta(days=30)).date().isoformat()
        recent = [e for e in events if str(e.get("sourceDateIso") or "")[:10] >= cutoff]
        if len(recent) < 10:
            findings.append(dict(severity="גבוה", check="feed-thin",
                titleHe=f"פיד העדכונים דל: {len(recent)} עדכונים ב־30 הימים האחרונים",
                evidenceHe="יעד: לפחות 10 עדכונים רשמיים בחודש."))
        for e in events:
            if e.get("sourceUrl") and not is_official_url(e["sourceUrl"]):
                findings.append(dict(severity="קריטי", check="non-official",
                    titleHe="עדכון עם קישור לא רשמי",
                    evidenceHe=f"{e.get('titleHe')} · {host_of(e['sourceUrl'])}"))
            if not e.get("sourceDateIso"):
                findings.append(dict(severity="גבוה", check="no-date",
                    titleHe="עדכון בלי תאריך מקור",
                    evidenceHe=str(e.get("titleHe") or e.get("id"))))
        _, dup_removed = dedupe_events(events)
        if dup_removed:
            findings.append(dict(severity="גבוה", check="duplicates",
                titleHe=f"נמצאו {dup_removed} כפילויות בעדכונים",
                evidenceHe="בוט הכפילויות מנקה אותן בכל ריצה."))
        title_counts = {}
        for e in events:
            t = str(e.get("titleHe") or "")
            if t:
                title_counts[t] = title_counts.get(t, 0) + 1
        repeated = {t: n for t, n in title_counts.items() if n > 1}
        if repeated:
            findings.append(dict(severity="גבוה", check="repeated-headlines",
                titleHe=f"כותרות חוזרות בעדכונים: {len(repeated)} כותרות",
                evidenceHe="; ".join(f"«{t}» ×{n}" for t, n in
                                     list(repeated.items())[:3])
                + ". בוט הכותרות מתקן אותן בכל ריצה."))
        try:
            html = (root / "index.html").read_text(encoding="utf-8")
            sw = (root / "sw.js").read_text(encoding="utf-8")
            ids = re.findall(r'\bid="([^"]+)"', html)
            dup_ids = sorted({i for i in ids if ids.count(i) > 1})
            if dup_ids:
                findings.append(dict(severity="בינוני", check="dup-id",
                    titleHe="מזהי HTML כפולים", evidenceHe=", ".join(dup_ids[:5])))
            m = re.search(r"shortages-v(\d+)", sw)
            r = re.search(r"register\('sw\.js\?v=(\d+)'\)", html)
            if m and r and m.group(1) != r.group(1):
                findings.append(dict(severity="גבוה", check="sw-version",
                    titleHe="גרסת מטמון לא תואמת לרישום",
                    evidenceHe=f"sw=v{m.group(1)} register=v{r.group(1)}"))
            for bad in ("[object Object]", "undefined", "NaN"):
                visible = re.sub(r"<script.*?</script>", "", html, flags=re.S)
                if bad in visible:
                    findings.append(dict(severity="גבוה", check="broken-text",
                        titleHe=f"טקסט שבור באתר: {bad}", evidenceHe="נמצא ב־HTML הנראה."))
            if 'name="viewport"' not in html:
                findings.append(dict(severity="בינוני", check="viewport",
                    titleHe="חסר viewport למובייל", evidenceHe="index.html"))
            if len(html) > 400_000:
                findings.append(dict(severity="בינוני", check="page-weight",
                    titleHe="דף כבד", evidenceHe=f"{len(html)//1024}KB"))
        except Exception as e:
            findings.append(dict(severity="בינוני", check="ux-read",
                titleHe="לא הצלחנו לקרוא את האתר לבדיקה", evidenceHe=str(e)))
        return findings


# ---------------------------------------------------------------------------
# מנהל הצוות: אוסף -> מאמת -> מסנן -> מנקה כפילויות -> מפרסם -> בודק אתר.
# ---------------------------------------------------------------------------
MAX_PER_SOURCE = 50
MAX_PER_RUN = 400
MAX_AUTO_EVENTS = 600


def run_bot_team(board, now, stamp_fn, mark_reported_fn, fetch_fn=None,
                 draft_sink=None):
    """מריץ את כל הבוטים על board. מחזיר (נוספו, כשלונות, סטטיסטיקה)."""
    events = board.setdefault("events", [])
    valid_topics = {t.get("slug") for t in board.get("topics", [])}
    collector = WorldCollectorBot(fetch_fn)
    candidates, failures = collector.collect()
    rejected = {}
    def reject(reason):
        rejected[reason] = rejected.get(reason, 0) + 1

    dedup = DedupBot(events)
    per_source, added = {}, 0
    next_id = max([int(e.get("id") or 0) for e in events] + [5000]) + 1
    # החדשים קודם, כדי שמכסת הריצה תלך למידע הכי עדכני.
    candidates.sort(key=lambda c: c["pub"] or datetime.min.replace(tzinfo=timezone.utc),
                    reverse=True)
    for c in candidates:
        if added >= MAX_PER_RUN:
            reject("מכסת ריצה")
            continue
        source = c["source"]
        if per_source.get(source["id"], 0) >= MAX_PER_SOURCE:
            reject("מכסת מקור")
            continue
        ok, reason = SourceVerifierBot.verify_item(
            source, c["title"], c["link"], c["pub"], now)
        if not ok:
            reject(reason)
            continue
        # רלוונטיות נבדקת גם על תיאור הפיד הרשמי עצמו, לא רק על
        # הכותרת: כותרת כללית עם תוכן מחסור בתיאור לא תיפסל.
        rel = RelevanceBot.classify(
            c["title"] + " " + (c.get("description") or ""), valid_topics)
        if rel is None:
            reject("לא רלוונטי למחסורים/תחומים")
            continue
        cluster = "official-" + fingerprint(c["link"])
        dup = dedup.is_duplicate(c["title"], c["link"], c["guid"], c["pub"], cluster)
        if dup:
            reject("כפילות: " + dup)
            continue
        title_he = rel["titleHe"]
        if any(e.get("titleHe") == title_he for e in events):
            # אותה כותרת עברית מגוף אחר נראית ככפילות במסך: מוסיפים מי פרסם.
            title_he = f"{title_he} ({source.get('short') or source['nameHe']})"
        ev = dict(
            id=next_id, titleHe=title_he, categoryHe="הודעה רשמית",
            whatChangedHe=(f"{rel['titleHe']}. ההודעה פורסמה באתר הרשמי של "
                           f"{source['nameHe']}, והכותרת המקורית מוצגת מתחת. "
                           "התוכן טרם נבדק לעומק."),
            exactQuote=(c.get("description") or "")[:600],
            whyImportantHe=rel["whyHe"] + " מוצג כדיווח רשמי ואינו משפיע על הציון.",
            affectedTopics=rel["topics"], tickers=rel["tickers"],
            importance=rel["importance"], clusterKey=cluster,
            sourceName=source["nameHe"], sourceUrl=c["link"],
            sourceTitle=c["title"], sourceGuid=c["guid"] or None,
            sourceDomain=host_of(c["link"]), sourceKind=source["kind"],
            officialVerified=True,
            officialVerificationHe="מקור רשמי מאומת: דומיין ברשימה הסגורה, קישור באותו גוף, תאריך מהמקור.",
            relevanceHe="רלוונטי כי: " + ", ".join(rel["matchedKeywords"]),
            fetchedAt=now.isoformat().replace("+00:00", "Z"))
        next_id += 1
        try:
            stamp_fn(ev, c["pub"], "תאריך ושעת פרסום מההודעה הרשמית")
        except Exception:
            reject("תאריך לא תקין")
            continue
        mark_reported_fn(ev)
        if draft_sink is not None:
            draft_sink.append(ev)  # טיוטה לאישור בן, לא לאתר
        else:
            events.insert(0, ev)
        dedup.register(ev)
        per_source[source["id"]] = per_source.get(source["id"], 0) + 1
        added += 1

    # ניקוי כפילויות קיימות + תקרה: לא צוברים אותו מידע ולא מנפחים קובץ.
    cleaned, dup_removed = dedupe_events(events)
    auto = [e for e in cleaned if str(e.get("clusterKey") or "").startswith("official-")
            and e.get("verificationLevel") == "reported"]
    if len(auto) > MAX_AUTO_EVENTS:
        auto.sort(key=lambda e: str(e.get("sourceDateIso") or ""), reverse=True)
        drop = {id(e) for e in auto[MAX_AUTO_EVENTS:]}
        cleaned = [e for e in cleaned if id(e) not in drop]
    board["events"] = cleaned

    # בוט כותרות: מתקן כותרות חוזרות/גנריות, גם של עדכונים קיימים.
    headlines_fixed, headline_examples = HeadlineBot.fix(
        cleaned + (draft_sink or []))

    ux = UxAuditBot.audit(board, now)
    stats = dict(
        updatedAt=now.isoformat().replace("+00:00", "Z"),
        roles=[WorldCollectorBot.name, SourceVerifierBot.name,
               RelevanceBot.name, DedupBot.name, HeadlineBot.name,
               UxAuditBot.name],
        headlinesFixed=headlines_fixed,
        headlineExamples=headline_examples,
        sourcesRegistered=len(SOURCES),
        feedsRegistered=sum(len(s["feeds"]) for s in SOURCES),
        candidates=len(candidates), added=added,
        rejected=rejected, duplicatesRemoved=dup_removed,
        eventsTotal=len(cleaned),
        uxFindings=ux,
        draftOnly=draft_sink is not None,
        noteHe=("בוטים חינמיים בלי AI: איסוף רק ממקורות רשמיים רשומים, "
                "אימות דומיין ותאריך, סינון רלוונטיות, מניעת כפילויות "
                "ובדיקת חוויית אתר. פריט חדש הולך לטיוטה לאישור בן "
                "ולא עולה לאתר לבד."))
    board["botTeam"] = stats
    board["officialUpdatesAdded"] = added
    return added, failures, stats
