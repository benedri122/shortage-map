#!/usr/bin/env python3
"""תור טיוטות לאישור בן (29.12.2026).

כלל בן: הכול עובר דרך הבוטים לבדיקה, ואז אישור שלו. שום עדכון
אוטומטי לא עולה לאתר לבד. מה שהבוטים מצאו נכנס לכאן כטיוטה,
בקובץ drafts-pending.json בריפו — הקובץ לא נארז ל-dist ולא
מוצג באתר. רק אישור מפורש (approve) מעביר פריט ל-board.json.

שימוש:
  python3 scripts/draft_queue.py list
  python3 scripts/draft_queue.py approve <draftId> [...]
  python3 scripts/draft_queue.py reject <draftId> [...]
שתיקה אינה אישור: בלי approve הפריט נשאר טיוטה.
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DRAFTS_PATH = ROOT / "drafts-pending.json"
BOARD_PATH = ROOT / "board.json"
MAX_DRAFTS = 1000


def draft_id_for(event: dict) -> str:
    key = (event.get("clusterKey") or event.get("sourceUrl")
           or event.get("sourceTitle") or event.get("titleHe") or "")
    return hashlib.sha1(str(key).encode()).hexdigest()[:12]


def load_drafts(path=DRAFTS_PATH) -> dict:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("drafts"), list):
            return data
    except Exception:
        pass
    return {"noteHe": "טיוטות ממתינות לאישור בן. לא מוצג באתר.",
            "drafts": []}


def save_drafts(data: dict, path=DRAFTS_PATH) -> None:
    Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=1),
                          encoding="utf-8")


def add_drafts(events, system: str, now, board_events=(),
               path=DRAFTS_PATH) -> int:
    """מוסיף אירועים לטיוטה, בלי כפילות מול טיוטות קיימות ומול האתר."""
    if not events:
        return 0
    data = load_drafts(path)
    seen = {d.get("draftId") for d in data["drafts"]}
    seen |= {draft_id_for(e) for e in board_events}
    seen_urls = {(d.get("event") or {}).get("sourceUrl")
                 for d in data["drafts"]}
    seen_urls |= {e.get("sourceUrl") for e in board_events}
    added = 0
    for ev in events:
        did = draft_id_for(ev)
        if did in seen or (ev.get("sourceUrl")
                           and ev["sourceUrl"] in seen_urls):
            continue
        data["drafts"].append({
            "draftId": did,
            "statusHe": "ממתין לאישור בן",
            "system": system,
            "addedAt": now.isoformat().replace("+00:00", "Z"),
            "event": ev,
        })
        seen.add(did)
        seen_urls.add(ev.get("sourceUrl"))
        added += 1
    # תקרה: שומרים את החדשות, לא מנפחים קובץ בלי סוף.
    data["drafts"] = data["drafts"][-MAX_DRAFTS:]
    data["updatedAt"] = now.isoformat().replace("+00:00", "Z")
    data["pendingCount"] = len(data["drafts"])
    save_drafts(data, path)
    return added


def _valid_event(ev: dict) -> bool:
    return bool(ev.get("titleHe") and ev.get("sourceName")
                and str(ev.get("sourceUrl") or "").startswith("https://")
                and ev.get("sourceDateIso"))


def approve(ids, drafts_path=DRAFTS_PATH, board_path=BOARD_PATH) -> int:
    """אישור מפורש בלבד: מעביר טיוטות לאירועי האתר."""
    data = load_drafts(drafts_path)
    board = json.loads(Path(board_path).read_text(encoding="utf-8"))
    events = board.setdefault("events", [])
    next_id = max([int(e.get("id") or 0) for e in events] + [9000]) + 1
    moved, keep = 0, []
    for d in data["drafts"]:
        if d.get("draftId") in ids and _valid_event(d.get("event") or {}):
            ev = dict(d["event"])
            ev["id"] = next_id
            next_id += 1
            events.insert(0, ev)
            moved += 1
        else:
            keep.append(d)
    if moved:
        Path(board_path).write_text(json.dumps(board, ensure_ascii=False),
                                    encoding="utf-8")
        data["drafts"] = keep
        data["pendingCount"] = len(keep)
        save_drafts(data, drafts_path)
    return moved


def reject(ids, drafts_path=DRAFTS_PATH) -> int:
    data = load_drafts(drafts_path)
    keep = [d for d in data["drafts"] if d.get("draftId") not in ids]
    removed = len(data["drafts"]) - len(keep)
    if removed:
        data["drafts"] = keep
        data["pendingCount"] = len(keep)
        save_drafts(data, drafts_path)
    return removed


def main(argv) -> int:
    if not argv or argv[0] == "list":
        data = load_drafts()
        for d in data["drafts"]:
            ev = d.get("event") or {}
            print(d["draftId"], ev.get("sourceDateIso"),
                  ev.get("titleHe"), "|", ev.get("sourceUrl"))
        print(f"סך הכול ממתינות לאישור: {len(data['drafts'])}")
        return 0
    if argv[0] == "approve" and len(argv) > 1:
        print(f"אושרו ועברו לאתר: {approve(set(argv[1:]))}")
        return 0
    if argv[0] == "reject" and len(argv) > 1:
        print(f"נדחו ונמחקו מהטיוטה: {reject(set(argv[1:]))}")
        return 0
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
