"""
שומר שקיפות – בוט טלגרם לרשתות השיווק: בדיקת קבצי שקיפות המחירים *לפני* שהם עולים לאתר.

המהות (אורי 16/12): האחראי על פרסום הקבצים ברשת שולח קודם את הקובץ לבוט, והבוט אומר אם הוא תקין.
  1. שולחים קובץ PriceFull / PromoFull / Stores (xml, gz או zip).
  2. הבוט בודק לפי התקנות ומשווה לפרסום האחרון של הסניף (מה שהרשת פרסמה, מתוך האיסוף של קונה אישי).
  3. פסק דין: ✅ תקין | ⚠️ אפשר להעלות, כדאי לתקן | ⛔ לא להעלות – עם "פרטים" וקובץ תיקונים (CSV, נפתח באקסל).
  4. "מאשר העלאה" – נרשם ביומן: מי, מתי, איזה קובץ (טביעת אצבע), מה נמצא. אישור למרות תקלה קריטית – רק אחרי שאלה נוספת.
     היומן = הוכחה שהרשת בודקת את עצמה. בהמשך (שלב 2): אחרי האישור הבוט יעלה את הקובץ לאתר הפרסום בעצמו.

דוח בוקר והתראות על מה שכבר פורסם – כבויים כברירת מחדל (SHKIFUT_DAILY=1 מפעיל).

משתני סביבה: SHKIFUT_TOKEN (חובה), PUBLIC_URL / RENDER_EXTERNAL_URL, SHKIFUT_ADMINS (מספרי צ'אט, בפסיקים),
USERS_REPO + USERS_TOKEN (שמירת היומן והמשוב ב-repo הפרטי, קובץ shkifut.json), DATA_REPO, DRY_RUN=1 לבדיקות.
"""
import os, sys, json, time, gzip, base64, uuid, threading, urllib.request, urllib.error, traceback
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from shkifut import checks, report   # noqa: E402

TOKEN = os.environ.get("SHKIFUT_TOKEN", "")
TG = f"https://api.telegram.org/bot{TOKEN}"
PUBLIC_URL = os.environ.get("PUBLIC_URL") or os.environ.get("RENDER_EXTERNAL_URL", "")
ADMINS = {a.strip() for a in os.environ.get("SHKIFUT_ADMINS", "").split(",") if a.strip()}
DATA_REPO = os.environ.get("DATA_REPO", "orizvi15-sys/koneh-ishi")
REL_URL = f"https://github.com/{DATA_REPO}/releases/download/data-latest/"
USERS_REPO, USERS_TOKEN = os.environ.get("USERS_REPO", ""), os.environ.get("USERS_TOKEN", "")
DRY_RUN = os.environ.get("DRY_RUN") == "1"
DAILY = os.environ.get("SHKIFUT_DAILY") == "1"   # דוח בוקר + התראות על מה שפורסם – לא המהות כרגע
DIGEST_AT = (8, 30)
ALERT_HOURS = (6, 22)
REPORT_MAX_AGE_H = 30
MAX_FILE = 20 * 1024 * 1024                      # המגבלה של טלגרם לבוטים
RECENT_MIN = 60                                  # קובץ מחירים שנשלח בשעה האחרונה – בסיס לבדיקת קובץ המבצעים
# הרשתות שנאספות ב-GitHub (אלה שבשרת הישראלי עוד לא נסרקות – אפשר לבדוק להן קובץ, בלי השוואה לפרסום הקודם)
CHAINS = {"SHUFERSAL": "שופרסל", "RAMI_LEVY": "רמי לוי", "YOHANANOF": "יוחננוף", "OSHER_AD": "אושר עד", "TIV_TAAM": "טיב טעם",
          "YAYNO_BITAN_AND_CARREFOUR": "קרפור", "KESHET": "קשת טעמים", "BAREKET": "ברקת", "CITY_MARKET_SHOPS": "סיטי מרקט",
          "KING_STORE": "קינג סטור", "POLIZER": "פוליצר", "SALACH_DABACH": "סאלח דבאח", "SHEFA_BARCART_ASHEM": "שפע ברכת השם",
          "SHUK_AHIR": "שוק העיר", "STOP_MARKET": "סטופ מרקט", "SUPER_YUDA": "סופר יודה", "SUPER_SAPIR": "סופר ספיר",
          "FRESH_MARKET_AND_SUPER_DOSH": "פרש מרקט", "ZOL_VEBEGADOL": "זול ובגדול", "WOLT": "וולט מרקט", "DOR_ALON": "דור אלון",
          "YELLOW": "יילו", "CITY_MARKET_KIRYATGAT": "סיטי מרקט קריית גת", "OTHER": "רשת אחרת"}

# נשמר: chain_of (רשת לכל צ'אט), approvals (יומן אישורים), feedback, subs/alerted/digest_day (דוח בוקר – אם מופעל)
STATE = {"chain_of": {}, "approvals": [], "feedback": [], "subs": {}, "alerted": {}, "digest_day": ""}
RUN = {"checks": {}, "recent": {}, "waiting": {}}   # לא נשמר: בדיקות אחרונות (לכפתורים), מחירים אחרונים, קובץ שמחכה לבחירת רשת
OUT = []                                            # DRY_RUN: מה שנשלח
_lock = threading.RLock()
_cache = {}


def il_now():
    return datetime.now(checks.IL).replace(tzinfo=None)


# ---------- טלגרם ----------
def tg(method, payload):
    if DRY_RUN:
        OUT.append({"method": method, **payload}); return {"ok": True, "result": {"message_id": len(OUT)}}
    req = urllib.request.Request(f"{TG}/{method}", data=json.dumps(payload).encode(), headers={"Content-Type": "application/json"})
    try: return json.load(urllib.request.urlopen(req, timeout=30))
    except urllib.error.HTTPError as ex:
        print("tg error", method, ex.code, ex.read()[:300]); return {}
    except Exception as ex:
        print("tg error", method, ex); return {}


def send(chat, text, buttons=None):
    p = {"chat_id": chat, "text": text[:4096], "parse_mode": "HTML", "disable_web_page_preview": True}
    if buttons: p["reply_markup"] = {"inline_keyboard": [[{"text": t, "callback_data": d} for d, t in row] for row in buttons]}
    return tg("sendMessage", p)


def send_file(chat, name, data, caption=""):
    if DRY_RUN:
        OUT.append({"method": "sendDocument", "chat_id": chat, "name": name, "bytes": data, "caption": caption}); return
    b = uuid.uuid4().hex
    parts = [f'--{b}\r\nContent-Disposition: form-data; name="chat_id"\r\n\r\n{chat}\r\n'.encode(),
             f'--{b}\r\nContent-Disposition: form-data; name="caption"\r\n\r\n{caption}\r\n'.encode(),
             f'--{b}\r\nContent-Disposition: form-data; name="document"; filename="{name}"\r\nContent-Type: text/csv\r\n\r\n'.encode(),
             data, f"\r\n--{b}--\r\n".encode()]
    req = urllib.request.Request(f"{TG}/sendDocument", data=b"".join(parts), headers={"Content-Type": f"multipart/form-data; boundary={b}"})
    try: urllib.request.urlopen(req, timeout=60)
    except Exception as ex: print("sendDocument", ex)


# ---------- זיכרון (repo פרטי) ----------
def _gh(method, body=None):
    req = urllib.request.Request(f"https://api.github.com/repos/{USERS_REPO}/contents/shkifut.json", method=method,
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Authorization": f"Bearer {USERS_TOKEN}", "Accept": "application/vnd.github+json",
                                          "User-Agent": "shkifut-bot", "Content-Type": "application/json"})
    return json.load(urllib.request.urlopen(req, timeout=30))


def load_state():
    if DRY_RUN or not (USERS_REPO and USERS_TOKEN): return
    try:
        r = _gh("GET"); STATE.update(json.loads(base64.b64decode(r["content"]))); STATE["_sha"] = r["sha"]
    except urllib.error.HTTPError as ex:
        if ex.code != 404: print("load_state", ex)
    except Exception as ex: print("load_state", ex)


def save_state():
    if DRY_RUN or not (USERS_REPO and USERS_TOKEN): return
    with _lock:
        STATE["feedback"] = STATE["feedback"][-2000:]
        STATE["approvals"] = STATE["approvals"][-5000:]
        body = {k: v for k, v in STATE.items() if not k.startswith("_")}
        for attempt in (1, 2):
            try:
                r = _gh("PUT", {"message": "שומר שקיפות – יומן/משוב", "sha": STATE.get("_sha"),
                                "content": base64.b64encode(json.dumps(body, ensure_ascii=False).encode()).decode()})
                STATE["_sha"] = r["content"]["sha"]; return
            except urllib.error.HTTPError as ex:
                if ex.code == 409 and attempt == 1:                 # מישהו שמר בינתיים – לוקחים sha חדש ומנסים שוב
                    try: STATE["_sha"] = _gh("GET")["sha"]
                    except Exception: pass
                    continue
                print("save_state", ex); return
            except Exception as ex: print("save_state", ex); return


# ---------- נתונים ----------
def fetch(url, ttl=600):
    hit = _cache.get(url)
    if hit and time.time() - hit[0] < ttl: return hit[1]
    data = urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "shkifut-bot"}), timeout=90).read()
    _cache[url] = (time.time(), data)
    for k in [k for k, v in _cache.items() if time.time() - v[0] > 3 * ttl]: _cache.pop(k, None)
    return data


def get_baseline(chain):
    if chain in (None, "OTHER"): return None
    try: return json.loads(gzip.decompress(fetch(REL_URL + f"chain-{chain}.json.gz", ttl=3600)))
    except Exception as ex:
        print("baseline", chain, ex); return None


def get_report(chain):
    try: return json.loads(fetch(REL_URL + f"shkifut-{chain}.json"))
    except Exception as ex:
        print("report", chain, ex); return None


def report_age_h(rep):
    try: return (il_now() - datetime.strptime(rep["ts"], "%Y-%m-%d %H:%M")).total_seconds() / 3600
    except Exception: return 999


# ---------- הודעות ----------
WELCOME = ("🛡️ <b>שומר שקיפות</b>\n"
           "בודק את קבצי שקיפות המחירים <b>לפני</b> שהם עולים לאתר – כדי שתקלה לא תגיע לרשות להגנת הצרכן.\n\n"
           "<b>איך זה עובד:</b>\n"
           "1️⃣ שלחו לי קובץ PriceFull / PromoFull / Stores (xml, gz או zip)\n"
           "2️⃣ תוך דקה: ✅ תקין · ⚠️ כדאי לתקן · ⛔ לא להעלות – עם פירוט וקובץ תיקונים לאקסל\n"
           "3️⃣ לוחצים \"מאשר העלאה\" – והאישור נרשם ביומן (מי, מתי, איזה קובץ)\n\n"
           "הבוט משווה כל קובץ לפרסום האחרון של אותו סניף – ותופס מוצרים שנשמטו, סניפים שנעלמו וקפיצות מחיר.\n\n"
           "<b>לאיזו רשת הקבצים?</b>")
HELP = ("שלחו לי קובץ מחירים / מבצעים / חנויות ואבדוק אותו לפני ההעלאה.\n"
        "• <b>רשת</b> – להחליף רשת\n• <b>יומן</b> – האישורים האחרונים\n• <b>עזרה</b> – ההסבר")
VERDICT = {"ok": "✅ <b>תקין – אפשר להעלות</b>", "warn": "⚠️ <b>אפשר להעלות, אבל כדאי לתקן</b>",
           "block": "⛔ <b>לא להעלות</b> – יש תקלה מהסוג שעליו מוטלים עיצומים"}


def chain_buttons(prefix="chain"):
    items = [(f"{prefix}:{c}", he) for c, he in sorted(CHAINS.items(), key=lambda kv: (kv[0] == "OTHER", kv[1]))]
    return [items[i:i + 3] for i in range(0, len(items), 3)]


def chain_he(chat):
    return CHAINS.get(STATE["chain_of"].get(chat, ""), "")


# ---------- בדיקת קובץ ----------
def on_file(chat, doc, who=""):
    size = doc.get("file_size") or 0
    if size > MAX_FILE: return send(chat, "הקובץ גדול מ-20MB (המגבלה של טלגרם). שלחו אותו דחוס (gz או zip) – זה מקטין פי 10 בערך.")
    if not STATE["chain_of"].get(chat):                               # עוד לא בחרו רשת – שומרים את הקובץ ושואלים
        RUN["waiting"][chat] = (doc, who)
        return send(chat, "לפני שאבדוק – <b>לאיזו רשת הקובץ?</b> (כדי שאשווה לפרסום האחרון שלה)", chain_buttons())
    send(chat, "🔎 בודק את הקובץ…")
    try:
        data = doc["_bytes"] if DRY_RUN else _download(doc["file_id"])
        chain = STATE["chain_of"][chat]
        base = get_baseline(chain)
        rec = RUN["recent"].get(chat)
        known = rec["prices"] if rec and time.time() - rec["t"] < RECENT_MIN * 60 else None
        rep = checks.check_upload([(doc.get("file_name") or "file.xml", data)], base, known_prices=known)
        if rep.get("prices"): RUN["recent"][chat] = {"t": time.time(), "prices": rep["prices"]}
        if not base: rep["files"].append("(בלי השוואה לפרסום הקודם – אין לי נתונים על הרשת הזו)")
        rep.update(chain=chain, who=who, name=doc.get("file_name") or "file.xml")
        cid = uuid.uuid4().hex[:8]
        with _lock:
            RUN["checks"][cid] = rep
            while len(RUN["checks"]) > 300: RUN["checks"].pop(next(iter(RUN["checks"])))
        fs = rep["findings"]
        txt = VERDICT[rep["verdict"]] + "\n\n" + report.digest(rep, upload=True).split("\n", 1)[1] if fs else \
            VERDICT["ok"] + "\n" + "\n".join(f"📄 {report.e(x)}" for x in rep["files"])
        btn = [[(f"ok:{cid}", "✅ מאשר העלאה")]]
        if fs:
            btn[0].append((f"csv:{cid}", "📄 קובץ תיקונים"))
            btn += [[(f"udet:{cid}:{i}", f"{report.ICON[fs[i]['sev']]} פרטים {i + 1}") for i in range(j, min(j + 4, len(fs), 8))]
                    for j in range(0, min(len(fs), 8), 4)]
        send(chat, txt, btn)
    except Exception as ex:
        traceback.print_exc(); send(chat, f"לא הצלחתי לבדוק את הקובץ ({type(ex).__name__}). נסו שוב, או שלחו אותו דחוס.")


def _download(file_id):
    fp = tg("getFile", {"file_id": file_id})["result"]["file_path"]
    return urllib.request.urlopen(f"https://api.telegram.org/file/bot{TOKEN}/{fp}", timeout=60).read()


def approve(chat, cid, force=False):
    rep = RUN["checks"].get(cid)
    if not rep: return send(chat, "הבדיקה הזו כבר לא זמינה (השרת התחיל מחדש). שלחו את הקובץ שוב.")
    if rep["verdict"] == "block" and not force:
        return send(chat, "⛔ <b>בקובץ יש תקלה קריטית.</b>\nאם תעלו אותו כך – זה בדיוק סוג התקלה שעליו מוטלים עיצומים.\n"
                          "בטוחים שרוצים לאשר?", [[(f"force:{cid}", "כן, מאשר בכל זאת"), (f"csv:{cid}", "📄 קובץ תיקונים")]])
    if rep.get("approved"): return send(chat, f"כבר אושר ב-{rep['approved']}.")
    rep["approved"] = il_now().strftime("%d/%m %H:%M")
    entry = {"t": int(time.time()), "chat": chat, "who": rep.get("who", ""), "chain": rep.get("chain", ""), "file": rep.get("name", ""),
             "sha": next(iter(rep.get("sha", {}).values()), ""), "verdict": rep["verdict"], "forced": bool(force),
             "n": {s: sum(1 for f in rep["findings"] if f["sev"] == s) for s in ("critical", "high", "low")}}
    with _lock: STATE["approvals"].append(entry)
    save_state()
    send(chat, f"📝 <b>נרשם ביומן:</b> {report.e(entry['file'])} אושר להעלאה ע\"י {report.e(entry['who'] or 'האחראי')} ב-{rep['approved']}"
               + (" – <b>למרות תקלה קריטית</b>" if force else "") + ".\n"
               "<i>בשלב הבא: אחרי האישור הבוט יעלה את הקובץ לאתר הפרסום בעצמו.</i>")


def log_text(chat):
    ch = STATE["chain_of"].get(chat)
    rows = [a for a in STATE["approvals"] if a["chat"] == chat or (ch and a["chain"] == ch and chat in ADMINS)][-10:]
    if not rows: return "היומן ריק – עוד לא אושר אף קובץ."
    icon = {"ok": "✅", "warn": "⚠️", "block": "⛔"}
    L = [f"📒 <b>יומן אישורים – {report.e(chain_he(chat))}</b> (10 אחרונים)"]
    for a in reversed(rows):
        t = datetime.fromtimestamp(a["t"], checks.IL).strftime("%d/%m %H:%M")
        L.append(f"{icon.get(a['verdict'], '•')} {t} · {report.e(a['file'][:40])} · {report.e(a['who'] or '?')}"
                 + (" · <b>אושר למרות תקלה קריטית</b>" if a.get("forced") else "") + f" · <code>{a['sha'][:8]}</code>")
    return "\n".join(L)


# ---------- טיפול בעדכונים ----------
def handle(upd):
    if "callback_query" in upd:
        q = upd["callback_query"]; chat = str(q["message"]["chat"]["id"]); data = q.get("data", "")
        tg("answerCallbackQuery", {"callback_query_id": q["id"]})
        return on_button(chat, data, _who(q.get("from") or {}))
    m = upd.get("message") or {}
    if not m: return
    chat = str(m["chat"]["id"]); who = _who(m.get("from") or {})
    if m.get("document"): return on_file(chat, m["document"], who)
    if m.get("photo"): return send(chat, "צריך את הקובץ עצמו (XML / gz / zip), לא צילום מסך 🙂 – שלחו אותו כ\"קובץ\".")
    t = (m.get("text") or "").strip()
    if t.startswith("/start") or t in ("היי", "שלום", "התחל"): return send(chat, WELCOME, chain_buttons())
    if t in ("/chain", "רשת", "רשתות", "/chains"): return send(chat, "לאיזו רשת הקבצים?", chain_buttons())
    if t in ("/log", "יומן"): return send(chat, log_text(chat))
    if t in ("/help", "עזרה", "?"): return send(chat, WELCOME if not chain_he(chat) else HELP)
    if t in ("/dyuk", "דיוק") and chat in ADMINS: return send(chat, accuracy_text())
    if DAILY and t in ("/report", "דוח"): return on_button(chat, "report", who)
    send(chat, HELP + (f"\n\nרשת: <b>{report.e(chain_he(chat))}</b>" if chain_he(chat) else ""))


def _who(u):
    return " ".join(x for x in (u.get("first_name"), u.get("last_name")) if x) or u.get("username") or ""


def on_button(chat, data, who=""):
    if data.startswith("chain:"):
        c = data.split(":", 1)[1]
        if c not in CHAINS: return
        STATE["chain_of"][chat] = c; save_state()
        w = RUN["waiting"].pop(chat, None)
        send(chat, f"✅ רשת: <b>{CHAINS[c]}</b>." + ("" if w else " עכשיו שלחו לי קובץ לבדיקה."))
        if w: on_file(chat, *w)
        return
    kind, _, rest = data.partition(":")
    if kind == "ok": return approve(chat, rest)
    if kind == "force": return approve(chat, rest, force=True)
    if kind == "csv":
        rep = RUN["checks"].get(rest)
        if not rep: return send(chat, "הבדיקה כבר לא זמינה – שלחו את הקובץ שוב.")
        base = os.path.splitext(os.path.basename(rep.get("name", "file")))[0][:40]
        return send_file(chat, f"תיקונים-{base}.csv", checks.findings_csv(rep), "כל השורות שצריך לבדוק – נפתח באקסל")
    if kind == "udet":
        cid, _, i = rest.partition(":")
        rep = RUN["checks"].get(cid)
        if not rep: return send(chat, "הבדיקה כבר לא זמינה – שלחו את הקובץ שוב.")
        fs = rep["findings"]; i = int(i) if i.isdigit() else 99
        if i >= len(fs): return send(chat, "לא מצאתי את הממצא הזה.")
        code = fs[i]["code"]; c = rep.get("chain", "")
        d = report.details({"findings": [dict(fs[i], ex=fs[i]["ex"][:15])]}, 0)
        if len(fs[i]["ex"]) > 15: d += f"\n\n…ועוד {len(fs[i]['ex']) - 15:,} – בקובץ התיקונים"
        return send(chat, d, [[(f"fb:{c}:{code}:1", "✅ נכון"), (f"fb:{c}:{code}:0", "❌ לא נכון")]])
    if kind == "fb":
        c, code, ok = (rest.split(":") + ["", "", ""])[:3]
        with _lock: STATE["feedback"].append({"t": int(time.time()), "chat": chat, "chain": c, "code": code, "ok": ok == "1"})
        save_state()
        return send(chat, "תודה! ככה הבוט לומד מה באמת תקלה אצלכם." if ok == "1" else
                    "תודה – רשמתי. אם תכתבו במשפט למה זה לא נכון, זה יעזור לדייק את הבדיקה.")
    if DAILY and kind in ("report", "det"): return daily_button(chat, kind, rest)


def accuracy_text():
    fb = STATE["feedback"]
    if not fb: return "עדיין אין משוב."
    by = {}
    for x in fb: by.setdefault(x["code"], []).append(x["ok"])
    L = [f"🎯 <b>דיוק לפי משוב</b> ({len(fb)} תשובות)"]
    for code, v in sorted(by.items(), key=lambda kv: -len(kv[1])):
        L.append(f"• {code}: {sum(v)}/{len(v)} נכונים ({100 * sum(v) // len(v)}%)")
    n = len(STATE["approvals"]); f = sum(1 for a in STATE["approvals"] if a.get("forced"))
    L.append(f"\n📒 {n} אישורי העלאה, מתוכם {f} למרות תקלה קריטית")
    return "\n".join(L)


# ---------- דוח בוקר על מה שכבר פורסם (כבוי כברירת מחדל) ----------
def daily_button(chat, kind, rest):
    c = STATE["chain_of"].get(chat)
    if not c or c == "OTHER": return send(chat, "קודם בחרו רשת:", chain_buttons())
    rep = get_report(c)
    if not rep: return send(chat, "עדיין אין דוח לרשת הזו.")
    if kind == "report":
        return send(chat, report.digest(rep), [[(f"det:{f['code']}", f"{report.ICON[f['sev']]} פרטים {i + 1}")
                                                 for i, f in enumerate(rep.get("findings", [])[:4])]] or None)
    idx = next((k for k, f in enumerate(rep.get("findings") or []) if f["code"] == rest), None)
    if idx is None: return send(chat, "הממצא הזה כבר לא מופיע בדוח העדכני – כנראה תוקן. 👍")
    send(chat, report.details(rep, idx))


def alert_key(chain, f):
    return f"{chain}|{f['code']}|{','.join(sorted(f['stores'])[:20])}"


def tick(now=None):
    if not DAILY: return
    now = now or il_now()
    chains = sorted({c for c in STATE["chain_of"].values() if c != "OTHER"})
    if not chains: return
    reps = {c: get_report(c) for c in chains}
    day = now.strftime("%Y-%m-%d")
    if (now.hour, now.minute) >= DIGEST_AT and STATE.get("digest_day") != day and now.hour < 12:
        STATE["digest_day"] = day
        for chat, c in STATE["chain_of"].items():
            if reps.get(c): send(chat, report.digest(reps[c]))
        for c, rep in reps.items():
            for f in (rep or {}).get("findings", []):
                if f["sev"] == "critical": STATE["alerted"][alert_key(c, f)] = time.time()
        save_state(); return
    if not (ALERT_HOURS[0] <= now.hour < ALERT_HOURS[1]): return
    for c, rep in reps.items():
        if not rep or report_age_h(rep) > 6: continue
        new = [f for f in rep.get("findings", []) if f["sev"] == "critical" and time.time() - STATE["alerted"].get(alert_key(c, f), 0) > 20 * 3600]
        if not new: continue
        for chat, cc in STATE["chain_of"].items():
            if cc == c: send(chat, report.critical_alert(rep, new))
        for f in new: STATE["alerted"][alert_key(c, f)] = time.time()
        save_state()


def _loop():
    while True:
        try: tick()
        except Exception: traceback.print_exc()
        time.sleep(300)


# ---------- שרת ----------
class H(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200); self.end_headers(); self.wfile.write("שומר שקיפות – פעיל".encode())

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        self.send_response(200); self.end_headers()
        try: upd = json.loads(body)
        except Exception: return
        threading.Thread(target=_safe, args=(upd,), daemon=True).start()

    def log_message(self, *a): pass


def _safe(upd):
    try: handle(upd)
    except Exception:
        traceback.print_exc()
        try:
            chat = (upd.get("message") or upd.get("callback_query", {}).get("message") or {}).get("chat", {}).get("id")
            if chat: send(chat, "משהו השתבש אצלי. נסו שוב בעוד רגע.")
        except Exception: pass


def main():
    if not TOKEN: sys.exit("חסר SHKIFUT_TOKEN")
    load_state()
    if PUBLIC_URL: print("webhook", tg("setWebhook", {"url": PUBLIC_URL.rstrip("/") + "/tg", "allowed_updates": ["message", "callback_query"]}))
    if DAILY: threading.Thread(target=_loop, daemon=True).start()
    port = int(os.environ.get("PORT", "10000"))
    print("שומר שקיפות מאזין על", port)
    ThreadingHTTPServer(("", port), H).serve_forever()


if __name__ == "__main__":
    main()
