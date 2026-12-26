#!/usr/bin/env python3
"""שער עברית קבוע: דוחה עברית שבורה או מומצאת לפני כתיבה/פריסה.

הכלל של בן (26.12.2026): כל עברית שנכנסת לאפליקציה, אי פעם, חייבת
להיות תקינה וברורה לכולם — שפה אמיתית, לא המצאות.

איך זה עובד:
- רשימת ביטויים אסורים: ניסוחים שבורים/מומצאים שכבר תוקנו פעם אחת
  לא חוזרים. כשמתקנים ניסוח חדש, מוסיפים את הישן לכאן.
- בדיקות מבנה: מילה כפולה, "במקור 0" (הפניה בלי שם), סלאג אנגלי
  בתוך משפט עברי, שגיאת מערכת באנגלית מעורבבת בעברית, תו החלפה,
  רווח לפני פיסוק, מקף־מינוס בין מילים עבריות.
- בעדכון השעתי נבדקות רק מחרוזות חדשות/שהשתנו מול הקודם, כדי
  שטקסט ישן לא ישבור את העדכון — אבל שום עברית חדשה שבורה לא נכנסת.
- בפריסה נבדקים במלואם הקבצים הסטטיים: index.html, domains.json,
  big-events.json, briefs.json.
"""
from __future__ import annotations
import json, re, sys
from pathlib import Path

HE = r"[\u0590-\u05FF]"

# ביטויים שבורים/מומצאים שכבר תוקנו — אסור שיחזרו
BANNED_PHRASES = [
    "במקור 0", "במקור 1", "במקור 2", "במקור 3", "במקור 4",
    "כפי שדווח", "מעברים נראים", "זה מעברים", "ציפית EPS",
    "downstream", "מגדרת את מכירות", "שילוח ימי טהורה",
    "במאגר תחזית", "לא מפרסמת תחזית רווח רבעונית במאגר",
    "אין יום אחד במאגר", "לא במאגר —", "במאגר — מכפיל",
    "לפי לפי", "ההה", "מומלץ לקנות", "המלצת קנייה חמה",
    "רייל", "צ׳יפים של", "להשוק", "היום היום", "פורסם פורסם",
]

PATTERNS = [
    (re.compile(r"�"), "תו החלפה (קידוד שבור)"),
    (re.compile(rf"\b({HE}{{2,}})\s+\1\b"), "מילה כפולה"),
    (re.compile(rf"קשור ל[a-z][a-z\-]+"), "סלאג אנגלי בתוך משפט עברי"),
    (re.compile(r"(?:ב)?מקור \d"), "הפניה למקור במספר בלי שם המקור"),
    (re.compile(r"Couldn't refresh|the data couldn't"), "שגיאת מערכת באנגלית בתצוגה"),
    (re.compile(rf"{HE}\s+[,.!?;:]"), "רווח לפני סימן פיסוק"),
    (re.compile(rf"{HE}-[{HE[1:-1]}]"), "מקף־מינוס בין מילים עבריות (צריך מקף עברי ־ או קו מפריד)"),
    (re.compile(r"\[object Object\]|undefined|NaN"), "ערך תוכנה דלף לתצוגה"),
    (re.compile(r"\bלה(?:שוק|מחסור|תחום|מניה|חברה|בנק|מדד|כלכלה|ריבית|אינפלציה)\b"),
     "הדבקת ל+ה־הידיעה (למשל «להשוק» במקום «לשוק»)"),
]

class HebrewValidationError(ValueError):
    def __init__(self, errors):
        super().__init__("\n".join(errors)); self.errors = errors

def check_text(text, where=""):
    """מחזיר רשימת שגיאות למחרוזת אחת (ריקה = תקין)."""
    if not isinstance(text, str):
        return []
    if "Couldn't refresh" in text or "the data couldn't" in text:
        return [f"{where}: שגיאת מערכת באנגלית בתצוגה ב־{text[:90]!r}"]
    if not re.search(HE, text):
        return []
    errs = []
    for phrase in BANNED_PHRASES:
        if phrase in text:
            errs.append(f"{where}: ביטוי אסור «{phrase}» ב־{text[:90]!r}")
    for pat, why in PATTERNS:
        if pat.search(text):
            errs.append(f"{where}: {why} ב־{text[:90]!r}")
    return errs

def _strings(obj, path=""):
    if isinstance(obj, str):
        yield path, obj
    elif isinstance(obj, dict):
        for k, v in obj.items():
            yield from _strings(v, f"{path}.{k}")
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from _strings(v, f"{path}[{i}]")

def check_obj(obj, label=""):
    errs = []
    for path, s in _strings(obj):
        errs += check_text(s, f"{label}{path}")
    return errs

def check_new_strings(new, old, label="board"):
    """בעדכון: דוחה רק עברית חדשה/שהשתנתה שהיא שבורה."""
    old_set = {s for _, s in _strings(old)}
    errs = []
    for path, s in _strings(new):
        if s not in old_set:
            errs += check_text(s, f"{label}{path}")
    return errs

def enforce_new(new, old, label="board"):
    errs = check_new_strings(new, old, label)
    if errs:
        raise HebrewValidationError(errs)
    return new

def check_file(path: Path):
    text = path.read_text(encoding="utf-8")
    if path.suffix == ".json":
        return check_obj(json.loads(text), path.name)
    errs = []
    # כפילויות שנוצרות בזמן רינדור מחיבור תבנית+תווית — השער על
    # מחרוזות נתונים לא רואה אותן, אז בודקים את התבנית עצמה
    for pat, why in [
        (r"פורסם \$\{esc\(pubDateLabel", "«פורסם פורסם» — pubDateLabel כבר מתחיל ב«פורסם»"),
        (r"future_risk'\?' \(סיכון בהמשך, לא היום\)':' היום'", "«היום היום» — התווית כבר מסתיימת ב«היום»"),
    ]:
        if re.search(pat, text):
            errs.append(f"{path.name}: {why}")
    # index.html: רק מחרוזות תצוגה (בגרשיים) עם עברית, לא קוד
    for m in re.finditer(r"""['"`]([^'"`\n]{2,600})['"`]""", text):
        if re.search(HE, m.group(1)):
            errs += check_text(m.group(1), path.name)
    return errs

def main(argv):
    root = Path(__file__).resolve().parents[1]
    files = [Path(a) for a in argv] or [
        root / "index.html", root / "domains.json",
        root / "big-events.json", root / "briefs.json"]
    errs = []
    for f in files:
        errs += check_file(f)
    if errs:
        print("HEBREW VALIDATION FAILED — עברית שבורה/מומצאת לא נכנסת:")
        print("\n".join(errs[:80]))
        return 1
    print(f"Hebrew gate OK: {len(files)} files, no broken/invented Hebrew")
    return 0

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
