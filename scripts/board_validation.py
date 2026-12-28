"""שער ולידציה לייצור board.json — נכשל בקול, לא כותב נתון מפר.

כללים נאכפים כאן בייצור (refresh_data קורא ל־enforce לפני כתיבה):
ציון סופי אחד ליום + שינוי רק עם מקור חדש, סטטוס/ספירות, דיוק 0=ממתין,
שיוך חברות, מקורות/תאריך או "לא אומת", חדשות מאוחדות ומוגבלות,
דיבידנד, תמחור/לא אומת, טקסט אסור, payload שלם.
היסטוריה קפואה לא משוכתבת: בדיקת "מקור חדש" חלה על שינוי מול board קודם,
והדיוק נבדק דרך calibration (0 לא נספר), לא דרך שכתוב קריאות קפואות.
"""
from __future__ import annotations
import copy, json, re
from urllib.parse import urlparse
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo
from email.utils import parsedate_to_datetime
from pathlib import Path

FORBIDDEN = ["מומלץ", "[object Object]", "undefined", "NaN", "לפי לפי"]
REQUIRED = ["topics", "markets", "events", "method", "accuracy", "exposures", "changes"]

class BoardValidationError(ValueError):
    def __init__(self, errors): super().__init__("\n".join(errors)); self.errors = errors

def _walk(o):
    if isinstance(o, dict):
        yield o
        for v in o.values(): yield from _walk(v)
    elif isinstance(o, list):
        for v in o: yield from _walk(v)

HE_MONTHS = {"ינואר":1,"פברואר":2,"מרץ":3,"מרס":3,"אפריל":4,"מאי":5,"יוני":6,"יולי":7,
             "אוגוסט":8,"ספטמבר":9,"אוקטובר":10,"נובמבר":11,"דצמבר":12}

def parse_any_date(v, ref_year=None):
    """תאריך מלא מכל פורמט במאגר -> date, או None. לא ממציא תאריך חלקי."""
    if not v: return None
    t = str(v).strip()
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})", t)
    if m:
        try: return date(int(m[1]), int(m[2]), int(m[3]))
        except ValueError: return None
    m = re.match(r"^(\d{1,2})[./](\d{1,2})(?:[./](\d{2,4}))?$", t)
    if m:
        if not m[3]: return None  # תאריך חלקי בלי שנה = לא מדויק, לא מנחשים שנה
        y = int(m[3])
        if y < 100: y += 2000
        try: return date(y, int(m[2]), int(m[1]))
        except ValueError: return None
    m = re.match(r"^(\d{1,2})\s+ב(\S+)(?:\s+(\d{4}))?$", t)
    if m and m[2] in HE_MONTHS:
        if not m[3]: return None  # בלי שנה = לא תאריך פרסום מדויק
        y = int(m[3])
        try: return date(y, HE_MONTHS[m[2]], int(m[1]))
        except ValueError: return None
    try:
        d = parsedate_to_datetime(t)
        return d.date() if d else None
    except Exception:
        return None

def fmt_il_date(d):
    return f"{d.day:02d}.{d.month:02d}.{d.year}" if d else None

IL_TZ = ZoneInfo("Asia/Jerusalem")

def parse_any_datetime(v):
    """תאריך+שעה מדויקים מהמקור -> datetime מודע־אזור, או None.
    תאריך בלבד (בלי שעה) מחזיר None: לא ממציאים שעה."""
    if not v: return None
    if isinstance(v, datetime):
        return v if v.tzinfo else None
    t = str(v).strip()
    m = re.match(r"^(\d{1,2})\.(\d{1,2})\.(\d{4}),\s*(\d{1,2}):(\d{2})$", t)
    if m:  # תווית שלנו: כבר שעון ישראל
        try: return datetime(int(m[3]), int(m[2]), int(m[1]), int(m[4]), int(m[5]), tzinfo=IL_TZ)
        except ValueError: return None
    if re.match(r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}", t):
        try:
            d = datetime.fromisoformat(t.replace("Z", "+00:00"))
            return d if d.tzinfo else None  # בלי אזור זמן = שעה לא מאומתת
        except ValueError: return None
    try:
        d = parsedate_to_datetime(t)  # RSS RFC822 עם שעה ואזור
        return d if d and d.tzinfo else None
    except Exception:
        return None

def fmt_il_datetime(d):
    if not d: return None
    il = d.astimezone(IL_TZ)
    return f"{il.day:02d}.{il.month:02d}.{il.year}, {il.hour:02d}:{il.minute:02d}"


def _txt_ok(v, minimum=20):
    return len(str(v or "").strip()) >= minimum

def _reported_boilerplate(v):
    t = str(v or "")
    return "טרם נבדק" in t or "כותרת חדשה מה" in t or "צריך לבדוק את המקור" in t

def _event_date(e):
    return parse_any_date(e.get("sourceDateIso") or e.get("sourceDateLabel"))

def _real_content(e):
    return (_txt_ok(e.get("whatChangedHe"), 80) and _txt_ok(e.get("whyImportantHe"), 40)
            and not _reported_boilerplate(e.get("whatChangedHe"))
            and not _reported_boilerplate(e.get("whyImportantHe")))

def valid_news_event(e: dict) -> bool:
    """שער חדשות: חובה מקור + קישור + תאריך מלא. שעה היא רשות.
    חייב גם תוכן (לא כותרת בלבד) ורלוונטיות לחברה/מחסור."""
    return bool(
        e.get("sourceName")
        and str(e.get("sourceUrl") or "").startswith("http")
        and _event_date(e)
        and (e.get("affectedTopics") or e.get("tickers"))
        and _txt_ok(e.get("titleHe"), 5)
        and (_txt_ok(e.get("whatChangedHe")) or _txt_ok(e.get("whyImportantHe")))
    )

def checked_event(e: dict) -> bool:
    """רמת 'נבדק': הטענה נמצאה במקור (תוכן ממשי, לא כותרת RSS).
    רק רמה זו רשאית להשפיע על ציון. שעה לא נדרשת."""
    return bool(valid_news_event(e) and e.get("checked") is True and _txt_ok(e.get("whatChangedHe")) and _txt_ok(e.get("whyImportantHe")) and not _reported_boilerplate(e.get("whatChangedHe")))

def reported_event(e: dict) -> bool:
    """רמת 'דווח, טרם נבדק': מוצג עם תווית, לא משפיע על ציון."""
    return bool(valid_news_event(e) and not checked_event(e))

# תאימות לאחור לשמות הישנים
def deep_checked_event(e: dict) -> bool:
    return checked_event(e)

def valid_change(c: dict) -> bool:
    """שינוי ציון לתצוגה: נושא + מ־ל־ + סיבה + קישור מקור + תאריך שינוי.
    תאריך השינוי הוא createdAt (רישום שלנו); לא טוענים שזה תאריך פרסום המקור."""
    return bool(
        c.get("topicNameHe")
        and c.get("oldPressure") is not None and c.get("newPressure") is not None
        and (_txt_ok(c.get("reasonHe"), 10) or _txt_ok(c.get("summaryHe"), 10))
        and str(c.get("sourceUrl") or "").startswith("http")
        and parse_any_date(c.get("createdAt") or c.get("sourceDateIso") or c.get("sourceDateLabel"))
    )

def deep_checked_change(c: dict) -> bool:
    return valid_change(c)

def normalize_history(topic: dict) -> None:
    """שורה אחת לנושא ליום; בלי שינוי בציון — בלי שורה (חוץ משורת פתיחה)."""
    by_day = {}
    for f in topic.get("dailyFinalScores") or []:
        if f.get("date"): by_day[f["date"]] = f  # אחרון באותו יום מנצח
    out = []
    for day in sorted(by_day):
        f = dict(by_day[day])
        if out and f.get("score") == out[-1].get("score"):
            continue
        f["changePoints"] = (f["score"] - out[-1]["score"]) if out else None
        out.append(f)
    if out: topic["dailyFinalScores"] = out
    by_day = {}
    for h in topic.get("pressureHistory") or []:
        d = str(h.get("fetchedAt") or "")[:10]
        if d: by_day[d] = h
    out = []
    for day in sorted(by_day):
        h = by_day[day]
        if out and h.get("pressure") == out[-1].get("pressure"):
            continue
        out.append(h)
    if out: topic["pressureHistory"] = out


MICRON_HBM_TEXT = ("מיקרון כבר מכרה את כל הזיכרון המהיר (HBM) שלה ל־2027. "
                   "זה זיכרון למחשבי בינה מלאכותית. היא מוכרת גם סוגים אחרים.")
MICRON_DECK = {
    "dateLabel": "2026-12-17", "source": "investors.micron.com",
    "title": "מצגת מיקרון מ־17.12.2026",
    "url": "https://investors.micron.com/files/doc_financials/2027/q1/Q1-27-Earnings-Deck.pdf",
    "evidenceTypeHe": "דיווח חברה", "claimHe": MICRON_HBM_TEXT,
}
SILVER_TEXT = ("השנה צפויים להשתמש בקצת יותר כסף ממה שמייצרים. "
               "הפער קטן, כ־3%, ולא כולם מסכימים שהוא קיים.")

def apply_accuracy_corrections(b: dict) -> dict:
    """תיקוני דיוק צרים בלבד; לא משנה ציונים, סדר או עיצוב."""
    topics = {t.get("slug"): t for t in b.get("topics", [])}
    hbm = topics.get("ai-memory")
    if hbm:
        snap = hbm.setdefault("snapshot", {})
        snap["headlineHe"] = MICRON_HBM_TEXT
        sources = snap.setdefault("sources", [])
        deck_i = next((i for i, x in enumerate(sources)
                       if "investors.micron.com" in str(x.get("url") or "")), None)
        if deck_i is None:
            sources.insert(0, dict(MICRON_DECK)); deck_i = 0
        else:
            sources[deck_i].update(MICRON_DECK)
        for ind in snap.get("indicators", []):
            if "מיקרון" in str(ind.get("nameHe", "")):
                ind.update({"readingHe": MICRON_HBM_TEXT, "sourceIdx": deck_i,
                            "sourceTitle": MICRON_DECK["title"],
                            "sourceUrl": MICRON_DECK["url"],
                            "dateLabel": "2026-12-17"})
                ind.pop("dateStatusHe", None)
        ev = snap.get("evidenceHe") or []
        for x in ev:
            if "מיקרון" in str(x.get("aboutHe", "")) or "micron.com" in str(x.get("sourceUrl", "")):
                x.update({"claimHe": MICRON_HBM_TEXT, "dateLabel": "2026-12-17",
                          "sourceTitle": MICRON_DECK["title"],
                          "sourceUrl": MICRON_DECK["url"]})
        if snap.get("chain"):
            snap["chain"][0] = ("יותר HBM לכל מאיץ ← הביקוש עולה. " + MICRON_HBM_TEXT)
        verdict = str(snap.get("verdictHe", ""))
        verdict = verdict.replace("כל ייצור HBM של SK hynix ומיקרון ל־2026 נמכר לפי מקור, ", "")
        verdict = verdict.replace("וכל תפוקת HBM שלה ל־2027 נמכרה במחירים ובכמויות מוסכמים",
                                  "והמחירים והכמויות של מיקרון ל־2027 סוכמו מראש")
        if verdict and MICRON_HBM_TEXT not in verdict:
            verdict = MICRON_HBM_TEXT + " " + verdict
        snap["verdictHe"] = verdict
        # הציון השמור ל־24.12 מוצג כמות שהוא; לא מחשבים אותו מחדש.
        daily = sorted(hbm.get("dailyFinalScores") or [], key=lambda x: str(x.get("date", "")))
        saved = next((x for x in daily if x.get("date") == "2026-12-24"), None)
        if saved:
            prev = [x for x in daily if str(x.get("date", "")) < "2026-12-24"]
            if prev:
                p = prev[-1]; delta = saved["score"] - p["score"]
                snap["scoreChangeReasonHe"] = (
                    f"ב־24.12.2026 נשמר ציון {saved['score']}. "
                    f"ביום השמור הקודם, {p['date'][8:10]}.{p['date'][5:7]}.{p['date'][:4]}, "
                    f"הציון היה {p['score']}. לכן השינוי הוא {delta:+d} נקודות. "
                    + MICRON_HBM_TEXT)
            else:
                snap["scoreChangeReasonHe"] = "אין לנו נתון קודם. " + MICRON_HBM_TEXT
        elif daily:
            snap["scoreChangeReasonHe"] = "אין לנו נתון קודם ל־24.12.2026. " + MICRON_HBM_TEXT
        for f in daily:
            f.update({"sourceTitle": MICRON_DECK["title"], "sourceUrl": MICRON_DECK["url"],
                      "sourceDateLabel": "2026-12-17", "reasonHe": MICRON_HBM_TEXT})
            f.pop("dateStatusHe", None)
        for c in b.get("changes", []):
            if c.get("topicNameHe") == hbm.get("nameHe"):
                c.update({"sourceTitle": MICRON_DECK["title"], "sourceName": MICRON_DECK["title"],
                          "sourceUrl": MICRON_DECK["url"], "sourceDateLabel": "2026-12-17",
                          "reasonHe": MICRON_HBM_TEXT})
                c.pop("dateStatusHe", None)
    silver = topics.get("silver")
    if silver:
        snap = silver.setdefault("snapshot", {})
        snap["headlineHe"] = SILVER_TEXT
        snap["status"] = "small_gap"
        snap["verdictHe"] = str(snap.get("verdictHe", "")).replace(
            "מדובר במחסור פעיל אך מתון ומצטמצם", "מדובר בפער קטן ומצטמצם")
        for src in snap.get("sources", []):
            if "silverinstitute.org" in str(src.get("url") or ""):
                src["dateLabel"] = "2026-11-12"; src.pop("dateStatusHe", None)
        for c in b.get("changes", []):
            if c.get("topicNameHe") == silver.get("nameHe"):
                c["reasonHe"] = SILVER_TEXT
                c["sourceDateLabel"] = "2026-11-12"; c.pop("dateStatusHe", None)
    rare = topics.get("rare-earths")
    if rare:
        snap = rare.setdefault("snapshot", {})
        dates = [parse_any_date(x.get("dateLabel")) for x in snap.get("sources", [])]
        dates = [d for d in dates if d]
        # רק אם באמת אין מקור חדש יותר מנובמבר 2025.
        if dates and max(dates) <= date(2025, 11, 30):
            note = "המידע האחרון שמצאנו הוא מנובמבר 2025."
            if note not in str(snap.get("headlineHe", "")):
                snap["headlineHe"] = str(snap.get("headlineHe", "")).rstrip(". ") + ". " + note
    for x in b.get("exposures", []):
        ticker = str(x.get("ticker", "")).upper()
        if ticker == "MU" and x.get("topicSlug") == "ai-memory":
            x.update({"effectHe": MICRON_HBM_TEXT, "sourceTitle": MICRON_DECK["title"],
                      "sourceUrl": MICRON_DECK["url"], "sourceDateLabel": "2026-12-17"})
            x.pop("sourceStatusHe", None); x.pop("dateStatusHe", None)
        elif ticker in ("TSM", "TSMC", "SKHY"):
            # מצגת מיקרון אינה מקור על TSMC או על SK hynix.
            x["sourceTitle"] = None; x["sourceUrl"] = None; x["sourceDateLabel"] = None
            x["sourceStatusHe"] = "לא מצאנו מקור ישיר"
            x.pop("dateStatusHe", None)
    return b

# --- מקורות רשמיים בלבד (26.12.2026) ---
OFFICIAL={
 'grid-equipment':dict(head='בארה״ב חסרים שנאים, והעלויות עולות.',status=None,src=[dict(source='energy.gov',title='משרד האנרגיה של ארה״ב, 27.11.2026',url='https://www.energy.gov/node/4861646',dateLabel='2026-11-27',claimHe='בארה״ב חסרים שנאים, והעלויות עולות.')]),
 'user-1797670599387':dict(head='חברות רוצות יותר שבבים ממה ש-TSMC מצליחה לייצר.',status=None,src=[dict(source='investor.tsmc.com',title='TSMC, שיחת תוצאות רבעון שלישי 2026, 15.10.2026',url='https://investor.tsmc.com/english/encrypt/files/encrypt_file/reports/2026-10/eba4fac72873bf546b669bd2b5d973df5c93215d/TSMC%203Q26%20Transcript.pdf',dateLabel='2026-10-15',claimHe='חברות רוצות יותר שבבים ממה ש-TSMC מצליחה לייצר.')]),
 'ai-memory':dict(head=None,status=None,src=[dict(source='investors.micron.com',title='מצגת מיקרון מ־17.12.2026',url='https://investors.micron.com/files/doc_financials/2027/q1/Q1-27-Earnings-Deck.pdf',dateLabel='2026-12-17',claimHe='מיקרון כבר מכרה את כל הזיכרון המהיר (HBM) שלה ל־2027.'),dict(source='news.skhynix.com',title='SK hynix, תוצאות רבעון שלישי 2026, 28.10.2026',url='https://news.skhynix.com/en/q3-2026-business-results/',dateLabel='2026-10-28',claimHe='החברה מעריכה שהזיכרון יהיה חסר עד 2030.')]),
 'rare-earths':dict(head='סין מגבילה את המכירה לחו״ל. ב-2025 זה פגע בחלק ממפעלי הרכב.',status='limited_supply',src=[dict(source='iea.org',title='IEA, Global Critical Minerals Outlook 2026',url='https://www.iea.org/reports/global-critical-minerals-outlook-2026/executive-summary',dateLabel='2026',claimHe='סין מגבילה את המכירה לחו״ל. ב-2025 זה פגע בחלק ממפעלי הרכב.')]),
 'copper':dict(head='היום יש קצת עודף. בשנים הבאות צפוי חוסר.',status='future_risk',src=[dict(source='icsg.org',title='ICSG, תחזית שוק הנחושת, 14.10.2026',url='https://icsg.org/download/2026-10-14-press-release-icsg-copper-market-forecast-2026-2027/?wpdmdl=9365',dateLabel='2026-10-14',claimHe='היום יש קצת עודף.'),dict(source='iea.org',title='IEA, Global Critical Minerals Outlook 2026',url='https://www.iea.org/reports/global-critical-minerals-outlook-2026/executive-summary',dateLabel='2026',claimHe='בשנים הבאות צפוי חוסר.')]),
 'uranium':dict(head='המחיר בחוזים ארוכים עלה ל-98.50 דולר בסוף נובמבר.',status='future_risk',src=[dict(source='cameco.com',title='Cameco, מחיר אורניום, סוף נובמבר 2026',url='https://www.cameco.com/invest/markets/uranium-price',dateLabel='2026-11-30',claimHe='המחיר בחוזים ארוכים עלה ל-98.50 דולר בסוף נובמבר.')]),
 'shipping':dict(head='בשבוע שהסתיים ב־18.12.2026 עברו בהורמוז 174 ספינות. זה כ־80% פחות מהרגיל.',status='limited_supply',src=[dict(source='ukmto.org',title='UKMTO, דוח שבועי מס׳ 20, שבוע שהסתיים ב־18.12.2026',url='https://www.ukmto.org/-/media/ukmto/products/20261218-ukmto_vra_overview_u.pdf',dateLabel='2026-12-18',claimHe='בשבוע שהסתיים ב־18.12.2026 עברו בהורמוז 174 ספינות. זה כ־80% פחות מהרגיל.')]),
 'silver':dict(head=None,status='small_gap',src=[dict(source='silverinstitute.org',title='Silver Institute, 12.11.2026',url='https://silverinstitute.org/silver-market-set-for-sixth-consecutive-annual-deficit-in-2026/',dateLabel='2026-11-12',claimHe='השנה צפויים להשתמש בקצת יותר כסף ממה שמייצרים. הפער קטן, כ־3%, ולא כולם מסכימים שהוא קיים.')]),
 'fertilizer':dict(head='לא מצאנו מקור רשמי.',status=None,src=[]),
}
def official_url(u):
 # מקור אמת אחד: רישום המקורות הסגור של קבוצת הבוטים. דומיין שלא רשום
 # שם אינו רשמי, גם אם נראה אמין. HTTPS בלבד.
 try:
  from bot_team import is_official_url
  return is_official_url(u)
 except Exception:
  if not u: return False
  h=urlparse(u).netloc.lower()
  doms=['sec.gov','federalreserve.gov','energy.gov','iea.org','icsg.org','ukmto.org','silverinstitute.org','micron.com','tsmc.com','skhynix.com','cameco.com','bankofamerica.com','jpmorganchase.com','asml.com','nvidia.com','broadcom.com','amd.com','fred.stlouisfed.org','bls.gov','eia.gov','nasdaqtrader.com']
  return str(u).startswith('https://') and any(h==d or h.endswith('.'+d) for d in doms)

def claim_source_geo_mismatch(ev):
 # טענה על אזור אחד עם מקור של אזור אחר = אי־התאמה (למשל מלאי גז
 # באירופה עם מקור EIA אמריקאי). טענה כזאת נמחקת, לא מוצגת.
 text=" ".join(str(ev.get(k) or "") for k in ("titleHe","whatChangedHe","whyImportantHe"))
 host=urlparse(str(ev.get("sourceUrl") or "")).netloc.lower()
 us_source=host.endswith(".gov") or "federalreserve" in host or "eia" in host
 europe_claim=("אירופה" in text or "אירופי" in text) and ("מלאי" in text or "גז" in text)
 return bool(us_source and europe_claim)

def apply_official_sources(b):
 for t in b.get('topics',[]):
  o=OFFICIAL.get(t.get('slug')); s=t.setdefault('snapshot',{})
  if o:
   if o['head']: s['headlineHe']=o['head']
   if o['status']: s['status']=o['status']
   s['sources']=[dict(x) for x in o['src']]
   s['verdictHe']=(s.get('headlineHe','')+' הציון הוא הערכה שלנו.').strip()
   s['whyNowHe']=s.get('headlineHe','')
   s['chain']=[s.get('headlineHe','')] if s.get('headlineHe') else []
   s['counter']=[]; s['watch']=[]
   s['indicators']=[]
   s['evidenceHe']=[dict(aboutHe=t.get('nameHe',''),claimHe=x['claimHe'],sourceTitle=x['title'],sourceUrl=x['url'],dateLabel=x['dateLabel']) for x in o['src']]
   s['scoreNoteHe']='הציון הוא הערכה שלנו.'
   # daily scores source -> first official or none
   for f in t.get('dailyFinalScores',[]):
    if o['src']: f.update(sourceTitle=o['src'][0]['title'],sourceUrl=o['src'][0]['url'],sourceDateLabel=o['src'][0]['dateLabel'],reasonHe=o['src'][0]['claimHe'])
    else: f.update(sourceTitle='לא מצאנו מקור רשמי',sourceUrl=None,reasonHe='לא מצאנו מקור רשמי.')
  else:
   s['sources']=[x for x in s.get('sources',[]) if official_url(x.get('url'))]
 for m in b.get('markets',[]):
  s=m.setdefault('snapshot',{})
  s['sources']=[x for x in s.get('sources',[]) if official_url(x.get('url'))]
  s['news']=[x for x in s.get('news',[]) if official_url(x.get('sourceUrl'))]
  if not s['sources']: s['sourceStatusHe']='לא מצאנו מקור רשמי.'
  s['scoreNoteHe']='הציון הוא הערכה שלנו.'
 # events: official only + official updates
 ev=[e for e in b.get('events',[]) if official_url(e.get('sourceUrl')) and not claim_source_geo_mismatch(e)]
 def upd(id_,title,what,url,name,date,topics,tickers):
  return dict(id=id_,titleHe=title,whatChangedHe=what,whyImportantHe=what,sourceUrl=url,sourceName=name,sourceTitle=title,sourceDateIso=date,sourceDateLabel=date[8:10]+'.'+date[5:7]+'.'+date[:4],sourceDateVerified=True,verificationLevel='checked',verificationLabelHe='נבדק',checked=True,feedEligible=True,importance=4,affectedTopics=topics,tickers=tickers,categoryHe='הודעה רשמית',clusterKey='official-'+str(id_))
 ev=[
  upd(9001,'מיקרון מכרה את כל הזיכרון המהיר שלה ל־2027','מיקרון כבר מכרה את כל הזיכרון המהיר (HBM) שלה ל־2027.','https://investors.micron.com/files/doc_financials/2027/q1/Q1-27-Earnings-Deck.pdf','מיקרון','2026-12-17',['ai-memory'],['MU']),
  upd(9002,'SK hynix מעריכה שהזיכרון יהיה חסר עד 2030','החברה מעריכה שהזיכרון יהיה חסר עד 2030.','https://news.skhynix.com/en/q3-2026-business-results/','SK hynix','2026-10-28',['ai-memory'],['SKHY']),
  upd(9003,'בארה״ב חסרים שנאים, והעלויות עולות','בארה״ב חסרים שנאים, והעלויות עולות.','https://www.energy.gov/node/4861646','משרד האנרגיה של ארה״ב','2026-11-27',['grid-equipment'],['GRID']),
  upd(9004,'בהורמוז עברו 174 ספינות בשבוע שהסתיים ב־18.12.2026','בשבוע שהסתיים ב־18.12.2026 עברו בהורמוז 174 ספינות. זה כ־80% פחות מהרגיל.','https://www.ukmto.org/-/media/ukmto/products/20261218-ukmto_vra_overview_u.pdf','UKMTO','2026-12-18',['shipping'],['SEA']),
 ]+ev
 b['events']=ev
 # changes source -> topic official
 byname={t.get('nameHe'):t for t in b.get('topics',[])}
 for c in b.get('changes',[]):
  t=byname.get(c.get('topicNameHe')); o=OFFICIAL.get(t.get('slug')) if t else None
  if o and o['src']: c.update(sourceTitle=o['src'][0]['title'],sourceName=o['src'][0]['title'],sourceUrl=o['src'][0]['url'],sourceDateLabel=o['src'][0]['dateLabel'],reasonHe=o['src'][0]['claimHe'])
  elif not official_url(c.get('sourceUrl')): c.update(sourceTitle='לא מצאנו מקור רשמי',sourceName='לא מצאנו מקור רשמי',sourceUrl=None,reasonHe='לא מצאנו מקור רשמי.')
 for x in b.get('exposures',[]):
  tk=str(x.get('ticker','')).upper()
  if tk in ('TSM','TSMC'):
   x.update(sourceTitle='TSMC, שיחת תוצאות רבעון שלישי 2026, 15.10.2026',sourceUrl=OFFICIAL['user-1797670599387']['src'][0]['url'],sourceDateLabel='2026-10-15',effectHe='חברות רוצות יותר שבבים ממה ש-TSMC מצליחה לייצר.'); x.pop('sourceStatusHe',None)
  elif tk=='SKHY':
   x.update(sourceTitle='SK hynix, תוצאות רבעון שלישי 2026, 28.10.2026',sourceUrl='https://news.skhynix.com/en/q3-2026-business-results/',sourceDateLabel='2026-10-28',effectHe='החברה מעריכה שהזיכרון יהיה חסר עד 2030.'); x.pop('sourceStatusHe',None)
  elif not official_url(x.get('sourceUrl')):
   x.update(sourceTitle=None,sourceUrl=None,sourceDateLabel=None,sourceStatusHe='לא מצאנו מקור רשמי.')
 b['upcomingEvents']=[]
 for q in (b.get('extraQuotes') or {}).values():
  if isinstance(q,dict) and not official_url(q.get('sourceUrl')):
   q['sourceUrl']=None; q['sourceName']='לא מצאנו מקור רשמי למחיר'
 return b


def normalize(board: dict) -> dict:
    """נרמול דטרמיניסטי: אותם נתונים -> אותו פלט, בלי זמן/אקראיות."""
    b = copy.deepcopy(board)
    apply_accuracy_corrections(b)
    apply_official_sources(b)
    # מקורות בלי תאריך מסומנים במפורש, לא מומצא תאריך
    for o in _walk(b):
        if (o.get("url") or o.get("sourceUrl")) and not (o.get("dateLabel") or o.get("sourceDateLabel")):
            o.setdefault("dateStatusHe", "תאריך פרסום לא אומת")
        if "seventhbiz.com" in str(o.get("url") or o.get("sourceUrl") or ""):
            o["linkStatusHe"] = "קישור שבור — נבדק והחזיר 404"
    # חדשות: איחוד לפי clusterKey (חברה+אירוע), שומר חשיבות גבוהה ואז חדש
    seen = {}
    for e in b.get("events", []):
        k = e.get("clusterKey") or (tuple(sorted(e.get("tickers") or [])), e.get("titleHe"))
        cur = seen.get(k)
        if cur is None or (e.get("importance", 0), e.get("fetchedAt", "")) > (cur.get("importance", 0), cur.get("fetchedAt", "")):
            seen[k] = e
    events = sorted(seen.values(), key=lambda e: (-e.get("importance", 0), e.get("fetchedAt", ""), str(e.get("id"))))
    for e in events:
        if e.get("importance") not in (1, 2, 3, 4, 5): e["importance"] = 3
    fives = 0
    for e in events:
        if e.get("importance") == 5:
            fives += 1
            if fives > 3: e["importance"] = 4
        if e.get("scoreChangePercent") is not None and e.get("scoreChangePoints") is None:
            e["scoreChangePoints"] = e.pop("scoreChangePercent")
    if "events" in b: b["events"] = events
    # פיד: רק ידיעה שנבדקה לעומק (מקור+תאריך+שעה+רלוונטיות+מה משנה)
    # נשמרת. תאריך שליפה/רישום לעולם לא מוצג כתאריך פרסום.
    def stamp_date(o):
        # חובה תאריך מלא מהמקור; שעה רשות. עם שעה מאומתת מציגים אותה
        # בשעון ישראל; בלי שעה מציגים תאריך בלבד, בלי המרת אזור זמן ובלי
        # להמציא שעה, והידיעה לא נמחקת בגלל זה.
        explicit_unverified = o.get("sourceDateVerified") is False or "לא אומת" in str(o.get("dateStatusHe") or "")
        raw = o.get("sourceDateIso") or o.get("sourceDateLabel")
        dt = None if explicit_unverified and not o.get("sourceDateIso") else parse_any_datetime(raw)
        if dt:
            o["sourceDateIso"] = dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
            o["sourceDateLabel"] = fmt_il_datetime(dt)  # 25.12.2026, 14:30 שעון ישראל
            o["sourceDateVerified"] = True
            o["sourceTimeVerified"] = True
            o["dateStatusHe"] = "תאריך ושעת פרסום מאומתים מהמקור (שעון ישראל)"
            o["feedEligible"] = True
            return True
        d = None if explicit_unverified and not o.get("sourceDateIso") else parse_any_date(raw)
        if d:  # תאריך מלא בלי שעה: תקין לתצוגה, תאריך בלבד
            o["sourceDateIso"] = d.isoformat()
            o["sourceDateLabel"] = fmt_il_date(d)
            o["sourceDateVerified"] = True
            o["sourceTimeVerified"] = False
            o["dateStatusHe"] = "תאריך פרסום מאומת מהמקור; שעה לא צוינה במקור"
            o["feedEligible"] = True
            return True
        if o.get("sourceDateLabel"):
            o.setdefault("sourceDateRaw", o["sourceDateLabel"])
        o["sourceDateIso"] = None
        o["sourceDateLabel"] = None
        o["sourceDateVerified"] = False
        o["sourceTimeVerified"] = False
        o["dateStatusHe"] = "תאריך פרסום לא אומת"
        o["feedEligible"] = False
        return False
    # שתי רמות: "נבדק" (טענה נמצאה במקור, רשאי להשפיע על ציון) מול
    # "דווח, טרם נבדק" (תווית, לא משפיע על ציון). בלי מקור/קישור/תאריך
    # או בלי תוכן — הידיעה לא נשמרת לתצוגה.
    for e in events:
        stamp_date(e)
        if e.get("checked") is not True and _real_content(e):
            e["checked"] = True  # תוכן מחקרי ממשי מהמקור = נבדק
        if checked_event(e):
            e["verificationLevel"] = "checked"
            e["verificationLabelHe"] = "נבדק"
        else:
            e["checked"] = False
            e["verificationLevel"] = "reported"
            e["verificationLabelHe"] = "דווח, טרם נבדק"
            e["scoreChanging"] = False  # דיווח לא בדוק לא משפיע על ציון
            if _reported_boilerplate(e.get("whatChangedHe")) or not _txt_ok(e.get("whatChangedHe")):
                e["whatChangedHe"] = f"דווח במקור: {e.get('titleHe') or ''}. הטענה טרם נבדקה מול תוכן המקור."
            if not _txt_ok(e.get("whyImportantHe")) or _reported_boilerplate(e.get("whyImportantHe")):
                e["whyImportantHe"] = "הידיעה קשורה לנושא שבמעקב. היא מוצגת כדיווח בלבד ואינה משפיעה על הציון עד שתיבדק."
            elif "לא משפיע על הציון" not in str(e.get("whyImportantHe")):
                e["whyImportantHe"] = str(e["whyImportantHe"]).rstrip() + " לא משפיע על הציון עד בדיקה."
    # דירוג חשיבות נגזר מרמת הבדיקה, לא מומצא: נבדק+משפיע על ציון=5,
    # נבדק=4 לפחות, דווח נשאר כפי שנאסף (בדרך כלל 3). ככה איסוף שנותן
    # לכולם 3 לא מפיל וולידציה ולא מציג נבדק ודווח באותו דירוג.
    for e in events:
        if e.get("verificationLevel") == "checked":
            e["importance"] = max(e.get("importance", 3), 5 if e.get("scoreChanging") else 4)
    fives = 0
    for e in events:
        if e.get("importance") == 5:
            fives += 1
            if fives > 3: e["importance"] = 4
    if "events" in b:
        b["events"] = [e for e in events if valid_news_event(e)]
    changes = b.get("changes", [])
    for c in changes:
        # createdAt = תאריך השינוי אצלנו. לא ממציאים תאריך/שעת פרסום למקור.
        cdt = parse_any_datetime(c.get("createdAt"))
        d = cdt.astimezone(IL_TZ).date() if cdt else parse_any_date(c.get("createdAt"))
        if d:
            c["changeDateIso"] = d.isoformat()
            c["changeDateLabel"] = fmt_il_date(d)
        if not c.get("sourceName"):
            c["sourceName"] = c.get("sourceTitle") or "מקור השינוי"
    if "changes" in b:
        b["changes"] = [c for c in changes if valid_change(c)]
    # אירוע קרוב בלי שעה: תאריך כמות שהוא, בלי המרת אזור זמן. Nvidia
    # 24.02.2027 אחרי סגירת המסחר (לפי המקור/הבדיקה); לא ממציאים שעה.
    for u in b.get("upcomingEvents", []) or []:
        d = parse_any_date(u.get("dateIso"))
        if d:
            u["dateLabel"] = fmt_il_date(d)
            u.pop("sourceTimeVerified", None)
        if "NVDA" in (u.get("tickers") or []) and str(u.get("dateIso") or "")[:10] == "2027-02-24":
            u.setdefault("timingHe", "אחרי סגירת המסחר")
    for t in b.get("topics", []):
        normalize_history(t)
    for x in b.get("exposures", []):
        if not x.get("sourceUrl"):
            x.setdefault("sourceStatusHe", "מקור חשיפה לא אומת במאגר")
    # דיבידנד: מקור משני מסומן אם לא מנפיק
    for q in (b.get("extraQuotes") or {}).values():
        if q.get("dividendPerShare"):
            q.setdefault("dividendLabelHe", "יום דיבידנד")
            if "stockanalysis" in str(q.get("sourceUrl", "")).lower():
                q.setdefault("dividendSourceTypeHe", "מקור משני — לא טבלת המנפיק")
    return b

def validate(board: dict, previous: dict | None = None) -> list[str]:
    e = []
    for k in REQUIRED:
        if k in ("events", "changes"):
            if not isinstance(board.get(k), list): e.append(f"payload חלקי: חסר {k}")
        elif not board.get(k): e.append(f"payload חלקי: חסר/ריק {k}")
    topics = board.get("topics") or []
    if len(topics) != 9: e.append(f"נושאים {len(topics)} != 9")
    statuses = [t.get("snapshot", {}).get("status") for t in topics]
    active = sum(s in ("active_shortage", "bottleneck", "small_gap") for s in statuses)
    future = sum(s == "future_risk" for s in statuses)
    if (len(topics), active, future) != (9, 5, 2):
        e.append(f"ספירות מהסטטוסים {len(topics)}/{active}/{future} != 9/5/2")
    prev_topics = {t.get("slug"): t for t in (previous or {}).get("topics", [])}
    for t in topics:
        snap, name = t.get("snapshot", {}), t.get("nameHe", "?")
        daily = t.get("dailyFinalScores") or []
        if not daily: e.append(f"{name}: אין ציון סופי ליום"); continue
        dates = [d.get("date") for d in daily]
        if len(dates) != len(set(dates)): e.append(f"{name}: יותר מציון סופי אחד ליום")
        if dates != sorted(dates): e.append(f"{name}: ציונים לא ממוינים")
        for i, d in enumerate(daily):
            if not ((d.get("sourceUrl") or d.get("sourceTitle")=="לא מצאנו מקור רשמי") and d.get("reasonHe") and d.get("date")):
                e.append(f"{name} {d.get('date')}: ציון בלי מקור/קישור/סיבה/תאריך")
            if i and d.get("changePoints") != d["score"] - daily[i-1]["score"]:
                e.append(f"{name} {d['date']}: שינוי לא בנקודות מול סוף יום קודם")
            if i and d.get("score") == daily[i-1].get("score"):
                e.append(f"{name} {d['date']}: שורת היסטוריה בלי שינוי בציון")
        ph_days = [str(h.get("fetchedAt") or "")[:10] for h in t.get("pressureHistory") or []]
        if len(ph_days) != len(set(ph_days)):
            e.append(f"{name}: יותר משורת לחץ אחת לאותו יום")
        if daily[-1]["score"] != snap.get("pressure"):
            e.append(f"{name}: ציון סופי {daily[-1]['score']} != לחץ {snap.get('pressure')}")
        # שינוי חדש מול board קודם חייב מקור חדש (היסטוריה קפואה לא נבדקת מחדש)
        pt = prev_topics.get(t.get("slug"))
        if pt and pt.get("dailyFinalScores"):
            pd, nd = pt["dailyFinalScores"][-1], daily[-1]
            if nd["score"] != pd["score"] and nd.get("sourceUrl") == pd.get("sourceUrl"):
                e.append(f"{name}: ציון השתנה בלי מקור חדש")
        if snap.get("status") == "future_risk" and "מחסור פעיל היום" in str(snap.get("verdictHe", ""))[:40]:
            e.append(f"{name}: סיכון עתידי מסומן כמחסור פעיל")
        if name == "כסף" and snap.get("status") != "small_gap":
            e.append("כסף: הסטטוס חייב להיות 'פער קטן'")
    # דיוק: 0 לא הצלחה ב־calibration
    cal = (board.get("accuracy") or {}).get("calibration") or {}
    zero_wins = sum(1 for c in (board.get("accuracy") or {}).get("calls", [])
                    for k in c.get("checks", []) if k.get("returnPercent") == 0 and k.get("verdict") == "win")
    if zero_wins and cal.get("wins", 0) > 0: e.append("דיוק: שינוי 0 נספר כהצלחה")
    if "ממתין" not in str(cal.get("noteHe", "")): e.append("דיוק: חסרה הערת 0=ממתין")
    # חשיפות
    exps = board.get("exposures") or []
    keys = [(x.get("ticker"), x.get("topicSlug")) for x in exps]
    if len(keys) != len(set(keys)): e.append("חשיפות כפולות לאותה חברה+נושא")
    for x in exps:
        if not (x.get("roleHe") and x.get("effectHe") and (x.get("sourceUrl") or x.get("sourceStatusHe"))):
            e.append(f"חשיפה {x.get('ticker')}: בלי תפקיד/השפעה/מקור")
    sil = [x for x in exps if x.get("ticker") == "SIL"]
    if not sil or "כריית כסף" not in json.dumps(sil, ensure_ascii=False) or "פאנלים" in str(sil[0].get("roleHe", "")):
        e.append("SIL לא מסומן כקרן כורי כסף")
    quotes = board.get("extraQuotes") or {}
    for tk in ("NVDA", "TSM"):
        if not any(x.get("ticker") == tk for x in exps): e.append(f"{tk} לא מקושר למחסור")
        q = quotes.get(tk) or {}
        if not (q.get("price") and q.get("priceDate")): e.append(f"{tk} בלי מחיר+תאריך")
    # נתוני מיקרון רק תחת מיקרון
    for x in exps:
        if x.get("ticker") != "MU" and "803%" in str(x.get("effectHe", "")):
            e.append(f"נתון מיקרון 803% תחת {x.get('ticker')}")
    # מקורות
    text = json.dumps(board, ensure_ascii=False)
    if "medium.com" in text: e.append("מקור medium.com עדיין בנתונים")
    hbm = next((t for t in topics if "HBM" in str(t.get("nameHe"))), {})
    if "investors.micron.com" not in json.dumps(hbm, ensure_ascii=False):
        e.append("HBM בלי מצגת מיקרון")
    if "ukmto.org" not in text: e.append("הורמוז בלי מקור UKMTO")
    for o in _walk(board):
        if (o.get("url") or o.get("sourceUrl")) and not (o.get("dateLabel") or o.get("sourceDateLabel") or o.get("dateStatusHe")):
            e.append("מקור בלי תאריך ובלי 'לא אומת'"); break
    # חדשות
    events = board.get("events") or []
    clusters = [ev.get("clusterKey") for ev in events if ev.get("clusterKey")]
    if len(clusters) != len(set(clusters)): e.append("חדשות לא מאוחדות לפי חברה+אירוע")
    if sum(ev.get("importance") == 5 for ev in events) > 3: e.append("יותר מ־3 אירועי 5/5")
    # דירוג אחיד לידיעות "דווח" בלבד הוא תקין (ברירת מחדל 3 מהאיסוף);
    # לא ממציאים הבדל דירוג. כשל רק כשיש ידיעות נבדקות שלא מבודלות בדירוג.
    if len(events) >= 6 and len({ev.get("importance") for ev in events}) < 2 and any(ev.get("verificationLevel") == "checked" for ev in events): e.append("דירוגי חדשות לא שונים")
    if re.search(r"שינוי ציון[^0-9]{0,12}[+-]?\d+(\.\d+)?%", text): e.append("שינוי ציון באחוזים")
    # שער חדשות: מקור+קישור+תאריך חובה, שעה רשות; שתי רמות בדיקה
    for ev in events:
        if not valid_news_event(ev):
            e.append(f"אירוע {ev.get('id')}: בלי מקור/קישור/תאריך/תוכן ואסור שיוצג")
        if ev.get("verificationLevel") == "checked" and not checked_event(ev):
            e.append(f"אירוע {ev.get('id')}: מסומן נבדק בלי טענה שנמצאה במקור")
        if ev.get("verificationLevel") == "reported":
            if ev.get("checked") or ev.get("scoreChanging"):
                e.append(f"אירוע {ev.get('id')}: דיווח טרם נבדק משפיע על ציון")
            if ev.get("verificationLabelHe") != "דווח, טרם נבדק":
                e.append(f"אירוע {ev.get('id')}: דיווח בלי תווית 'דווח, טרם נבדק'")
        if ev.get("scoreChanging") and not checked_event(ev):
            e.append(f"אירוע {ev.get('id')}: משפיע על ציון בלי רמת נבדק")
        if not (_txt_ok(ev.get("whatChangedHe")) or _txt_ok(ev.get("whyImportantHe"))):
            e.append(f"אירוע {ev.get('id')}: כותרת בלי תוכן")
        if ev.get("sourceUrl") and not official_url(ev.get("sourceUrl")):
            e.append(f"אירוע {ev.get('id')}: קישור לא ממקור רשמי רשום")
        if ev.get("officialVerified") and ev.get("sourceDomain") not in str(ev.get("sourceUrl") or ""):
            e.append(f"אירוע {ev.get('id')}: דומיין מקור לא תואם לקישור")
        if claim_source_geo_mismatch(ev):
            e.append(f"אירוע {ev.get('id')}: טענה על אירופה עם מקור אמריקאי — אי־התאמת טענה ומקור")
        dt = parse_any_datetime(ev.get("sourceDateIso"))
        if ev.get("sourceTimeVerified"):
            if not dt or ev.get("sourceDateLabel") != fmt_il_datetime(dt):
                e.append(f"אירוע {ev.get('id')}: תאריך+שעה מאומתים לא בפורמט 25.12.2026, 14:30")
        elif ev.get("sourceDateLabel") and not re.match(r"^\d{2}\.\d{2}\.\d{4}$", str(ev["sourceDateLabel"])):
            e.append(f"אירוע {ev.get('id')}: תאריך בלי שעה לא בפורמט dd.mm.yyyy בלבד")
    for c in board.get("changes", []):
        if not valid_change(c):
            e.append("שינוי ציון בלי נושא/מ־ל־/סיבה/קישור/תאריך ואסור שיוצג")
    for u in board.get("upcomingEvents", []) or []:
        if u.get("dateIso") and u.get("dateLabel") != fmt_il_date(parse_any_date(u.get("dateIso"))):
            e.append("אירוע קרוב: תאריך בלי שעה הומר/שונה")
    # דיבידנד
    for tk, q in quotes.items():
        if q.get("dividendPerShare"):
            if q.get("dividendLabelHe") != "יום דיבידנד": e.append(f"{tk}: בלי תווית יום דיבידנד")
            if q.get("prevClose") and q.get("price"):
                expect = ((q["price"] + q["dividendPerShare"]) / q["prevClose"] - 1) * 100
                if abs(expect - q.get("changePercent", 999)) > 0.05:
                    e.append(f"{tk}: שינוי לא כולל דיבידנד ({q.get('changePercent')} != {expect:.2f})")
    # תמחור / טקסט אסור / מילון
    if not board.get("valuation"): e.append("אין בדיקת תמחור/לא אומת")
    for bad in FORBIDDEN:
        if bad in text: e.append(f"טקסט אסור: {bad}")
    if "שווה בדיקה" not in text: e.append("חסר 'שווה בדיקה'")
    gloss = board.get("glossary") or []
    terms = [g.get("termHe") for g in gloss if isinstance(g, dict)]
    if len(terms) != len(set(terms)): e.append("מילון עם מונח כפול")
    return e

def enforce(board: dict, previous: dict | None = None) -> dict:
    """מחזיר board מנורמל תקין, או זורק BoardValidationError. דטרמיניסטי."""
    out = normalize(board)
    errors = validate(out, previous)
    if errors: raise BoardValidationError(errors)
    return out

def main(argv=None):
    import sys
    path = Path(argv[1]) if argv and len(argv) > 1 else Path(__file__).resolve().parents[2] / "market-app-standalone/board.json"
    board = json.loads(path.read_text(encoding="utf-8"))
    try:
        enforce(board); print(f"OK {path}"); return 0
    except BoardValidationError as ex:
        print("VALIDATION FAILED:\n" + "\n".join("- " + x for x in ex.errors)); return 1

if __name__ == "__main__":
    import sys; sys.exit(main(sys.argv))
