"""
שומר שקיפות – בוט טלגרם לרשתות השיווק.

מה הוא עושה:
  1. דוח בוקר (08:30): הודעה אחת לכל רשת – מה תקין ומה לא בקבצים שפורסמו היום, לפי חומרה.
  2. התראה מיידית רק על תקלה קריטית (סניף/קובץ שלם חסר, מוצרים שנעלמו מכל הרשת) – לא יותר מפעם ב-20 שעות לאותה תקלה.
  3. בדיקה לפני העלאה: שולחים לבוט את קובץ המחירים/המבצעים/החנויות – ומקבלים תוך דקה "תקין" או מה לתקן.
  4. משוב: ✅/❌ על כל ממצא – כדי למדוד כמה מהממצאים נכונים באמת.

הדוחות נבנים בתהליך האיסוף היומי של קונה אישי (tools/collect.py → shkifut-<CHAIN>.json ב-release data-latest).

משתני סביבה: SHKIFUT_TOKEN (חובה), PUBLIC_URL / RENDER_EXTERNAL_URL, SHKIFUT_ADMINS (מספרי צ'אט, מופרדים בפסיק),
USERS_REPO + USERS_TOKEN (שמירת מנויים ומשוב ב-repo הפרטי, קובץ shkifut.json), DATA_REPO, DRY_RUN=1 לבדיקות.
"""
import os, sys, json, time, gzip, base64, threading, urllib.request, urllib.error, traceback
from datetime import datetime, timedelta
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
DIGEST_AT = (8, 30)              # דוח בוקר – אחרי הסריקה של 07:00 (שעון ישראל)
ALERT_HOURS = (6, 22)            # התראות קריטיות רק בשעות האלה
REPORT_MAX_AGE_H = 30            # דוח ישן מזה – לא שולחים התראות לפיו
# הרשתות שנאספות ב-GitHub (אלה שבשרת הישראלי עוד לא נסרקות)
CHAINS = {"SHUFERSAL": "שופרסל", "RAMI_LEVY": "רמי לוי", "YOHANANOF": "יוחננוף", "OSHER_AD": "אושר עד", "TIV_TAAM": "טיב טעם",
          "YAYNO_BITAN_AND_CARREFOUR": "קרפור", "KESHET": "קשת טעמים", "BAREKET": "ברקת", "CITY_MARKET_SHOPS": "סיטי מרקט",
          "KING_STORE": "קינג סטור", "POLIZER": "פוליצר", "SALACH_DABACH": "סאלח דבאח", "SHEFA_BARCART_ASHEM": "שפע ברכת השם",
          "SHUK_AHIR": "שוק העיר", "STOP_MARKET": "סטופ מרקט", "SUPER_YUDA": "סופר יודה", "SUPER_SAPIR": "סופר ספיר",
          "FRESH_MARKET_AND_SUPER_DOSH": "פרש מרקט", "ZOL_VEBEGADOL": "זול ובגדול", "WOLT": "וולט מרקט", "DOR_ALON": "דור אלון",
          "YELLOW": "יילו", "CITY_MARKET_KIRYATGAT": "סיטי מרקט קריית גת"}

STATE = {"subs": {}, "alerted": {}, "feedback": [], "digest_day": "", "pending": {}}
OUT = []                         # DRY_RUN: הודעות שנשלחו
_lock = threading.RLock()
_cache = {}                      # url → (זמן, תוכן)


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
        body = {k: v for k, v in STATE.items() if not k.startswith("_") and k != "pending"}
        try:
            r = _gh("PUT", {"message": "שומר שקיפות – עדכון מנויים/משוב", "sha": STATE.get("_sha"),
                            "content": base64.b64encode(json.dumps(body, ensure_ascii=False).encode()).decode()})
            STATE["_sha"] = r["content"]["sha"]
        except Exception as ex: print("save_state", ex)


# ---------- נתונים ----------
def fetch(url, ttl=600):
    hit = _cache.get(url)
    if hit and time.time() - hit[0] < ttl: return hit[1]
    data = urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "shkifut-bot"}), timeout=90).read()
    _cache[url] = (time.time(), data)
    for k in [k for k, v in _cache.items() if time.time() - v[0] > 3 * ttl]: _cache.pop(k, None)
    return data


def get_report(chain):
    try: return json.loads(fetch(REL_URL + f"shkifut-{chain}.json"))
    except Exception as ex:
        print("report", chain, ex); return None


def get_baseline(chain):
    try: return json.loads(gzip.decompress(fetch(REL_URL + f"chain-{chain}.json.gz", ttl=3600)))
    except Exception as ex:
        print("baseline", chain, ex); return None


def report_age_h(rep):
    try: return (il_now() - datetime.strptime(rep["ts"], "%Y-%m-%d %H:%M")).total_seconds() / 3600
    except Exception: return 999


# ---------- הודעות ----------
WELCOME = ("🛡️ <b>שומר שקיפות</b>\n"
           "עוזר לרשת לפרסם כל יום קבצי שקיפות מחירים תקינים – ולתפוס תקלה לפני שהרשות להגנת הצרכן תופסת אותה.\n\n"
           "• <b>דוח בוקר</b> ב-08:30 – הודעה אחת: מה תקין ומה לא בקבצים של היום.\n"
           "• <b>התראה מיידית</b> רק על תקלה קריטית (סניף או קובץ שלם חסר, מוצרים שנעלמו מכל הרשת).\n"
           "• <b>בדיקה לפני העלאה</b> – שלחו לי קובץ PriceFull / PromoFull / Stores ואגיד אם הוא תקין.\n\n"
           "בחרו את הרשת שלכם:")


def chain_buttons(chat):
    mine = set(STATE["subs"].get(str(chat), []))
    items = [(f"sub:{c}", ("✅ " if c in mine else "") + he) for c, he in sorted(CHAINS.items(), key=lambda kv: kv[1])]
    return [items[i:i + 3] for i in range(0, len(items), 3)] + [[("report", "📊 דוח עכשיו")]]


def send_digest(chat, chain, rep=None):
    rep = rep or get_report(chain)
    if not rep:
        send(chat, f"עדיין אין דוח ל{CHAINS.get(chain, chain)} – הוא נבנה בסריקה הקרובה (כל 4 שעות)."); return
    txt = report.digest(rep)
    age = report_age_h(rep)
    if age > REPORT_MAX_AGE_H: txt += f"\n\n⚠️ הדוח מלפני {age:.0f} שעות – הסריקה האחרונה של הרשת לא הצליחה."
    elif rep.get("ts", "")[:10] != il_now().strftime("%Y-%m-%d"):
        txt += "\n\nℹ️ הדוח מהסריקה של אתמול – הסריקה של היום עוד לא הסתיימה."
    fs = rep.get("findings") or []
    btn = [[(f"det:{chain}:{fs[i]['code']}", f"{report.ICON[fs[i]['sev']]} פרטים {i + 1}") for i in range(j, min(j + 4, len(fs), 8))]
           for j in range(0, min(len(fs), 8), 4)]
    send(chat, txt, btn or None)


def send_upload_result(chat, rep):
    STATE["pending"][str(chat)] = rep                                  # לכפתורי "פרטים"
    while len(STATE["pending"]) > 200: STATE["pending"].pop(next(iter(STATE["pending"])))
    fs = rep["findings"]
    btn = [[(f"udet:{i}", f"{report.ICON[fs[i]['sev']]} פרטים {i + 1}") for i in range(j, min(j + 4, len(fs), 8))]
           for j in range(0, min(len(fs), 8), 4)]
    send(chat, report.digest(rep, upload=True), btn or None)


# ---------- טיפול בעדכונים ----------
def handle(upd):
    if "callback_query" in upd:
        q = upd["callback_query"]; chat = str(q["message"]["chat"]["id"]); data = q.get("data", "")
        tg("answerCallbackQuery", {"callback_query_id": q["id"]})
        return on_button(chat, data)
    m = upd.get("message") or {}
    if not m: return
    chat = str(m["chat"]["id"])
    if m.get("document"): return on_file(chat, m["document"])
    t = (m.get("text") or "").strip()
    if t in ("/start", "התחל", "היי", "שלום") or t.startswith("/start"):
        return send(chat, WELCOME, chain_buttons(chat))
    if t in ("/report", "דוח", "דוח עכשיו"):
        return on_button(chat, "report")
    if t in ("/chains", "רשתות", "רשת"):
        return send(chat, "בחרו רשת (אפשר כמה):", chain_buttons(chat))
    if t in ("/dyuk", "דיוק") and chat in ADMINS:
        return send(chat, accuracy_text())
    send(chat, "אפשר:\n• לשלוח לי קובץ מחירים/מבצעים/חנויות – אבדוק אותו לפני שהוא עולה\n• לכתוב <b>דוח</b> – דוח עדכני\n"
               "• לכתוב <b>רשתות</b> – לבחור רשת", [[("report", "📊 דוח עכשיו"), ("chains", "🏪 רשתות")]])


def on_button(chat, data):
    subs = STATE["subs"].setdefault(chat, [])
    if data.startswith("sub:"):
        c = data[4:]
        if c not in CHAINS: return
        if c in subs: subs.remove(c); send(chat, f"הסרתי את {CHAINS[c]}.")
        else:
            subs.append(c); send(chat, f"✅ {CHAINS[c]} – תקבלו דוח בוקר ב-08:30, והתראה מיידית רק על תקלה קריטית.",
                                 [[("report", "📊 דוח עכשיו")]])
        save_state(); return
    if data == "chains": return send(chat, "בחרו רשת:", chain_buttons(chat))
    if data == "report":
        if not subs: return send(chat, "קודם בחרו רשת:", chain_buttons(chat))
        for c in subs: send_digest(chat, c)
        return
    if data.startswith("det:") or data.startswith("udet:"):
        if data.startswith("det:"):
            # לפי קוד הממצא ולא לפי מספר – הדוח מתעדכן כל כמה שעות, ומספר 3 של הבוקר הוא ממצא אחר בצהריים (16/12)
            _, c, code = data.split(":")[:3]; rep = get_report(c)
            fs = (rep or {}).get("findings") or []
            if not code.isdigit():
                idx = next((k for k, f in enumerate(fs) if f["code"] == code), None)
                if idx is None: return send(chat, "הממצא הזה כבר לא מופיע בדוח העדכני – כנראה תוקן. 👍")
                code = str(idx)
            i = code
        else:
            c, i = "upload", data.split(":")[1]; rep = STATE["pending"].get(chat)
        if not rep: return send(chat, "הדוח כבר לא זמין – כתבו 'דוח'.")
        i = int(i); fs = rep.get("findings") or []
        code = fs[i]["code"] if i < len(fs) else "?"
        return send(chat, report.details(rep, i), [[(f"fb:{c}:{code}:1", "✅ נכון"), (f"fb:{c}:{code}:0", "❌ לא נכון / לא רלוונטי")]])
    if data.startswith("fb:"):
        _, c, code, ok = data.split(":")
        with _lock: STATE["feedback"].append({"t": int(time.time()), "chat": chat, "chain": c, "code": code, "ok": ok == "1"})
        save_state()
        return send(chat, "תודה! ככה הבוט לומד מה באמת תקלה אצלכם." if ok == "1" else
                    "תודה – רשמתי. אם תכתבו במשפט למה זה לא נכון, זה יעזור לדייק את הבדיקה.")


def on_file(chat, doc):
    size = doc.get("file_size") or 0
    if size > 20 * 1024 * 1024: return send(chat, "הקובץ גדול מ-20MB (המגבלה של טלגרם). אפשר לשלוח אותו דחוס (gz/zip).")
    send(chat, "🔎 בודק את הקובץ…")
    try:
        if DRY_RUN: data = doc["_bytes"]
        else:
            fp = tg("getFile", {"file_id": doc["file_id"]})["result"]["file_path"]
            data = urllib.request.urlopen(f"https://api.telegram.org/file/bot{TOKEN}/{fp}", timeout=60).read()
        subs = STATE["subs"].get(chat, [])
        base = get_baseline(subs[0]) if len(subs) == 1 else None
        rep = checks.check_upload([(doc.get("file_name", "file.xml"), data)], base)
        if not base: rep["files"].append("(בלי השוואה לפרסום הקודם – בחרו רשת אחת כדי שאשווה)")
        send_upload_result(chat, rep)
    except Exception as ex:
        traceback.print_exc(); send(chat, f"לא הצלחתי לבדוק את הקובץ ({type(ex).__name__}). נסו שוב או שלחו אותו דחוס.")


def accuracy_text():
    fb = STATE["feedback"]
    if not fb: return "עדיין אין משוב."
    by = {}
    for x in fb: by.setdefault(x["code"], []).append(x["ok"])
    L = [f"🎯 <b>דיוק לפי משוב</b> ({len(fb)} תשובות)"]
    for code, v in sorted(by.items(), key=lambda kv: -len(kv[1])):
        L.append(f"• {code}: {sum(v)}/{len(v)} נכונים ({100 * sum(v) // len(v)}%)")
    return "\n".join(L)


# ---------- תזמון ----------
def alert_key(chain, f):
    return f"{chain}|{f['code']}|{','.join(sorted(f['stores'])[:20])}"


def tick(now=None):
    """נקרא כל כמה דקות: דוח בוקר פעם ביום + התראות קריטיות חדשות"""
    now = now or il_now()
    chains = sorted({c for v in STATE["subs"].values() for c in v})
    if not chains: return
    reps = {c: get_report(c) for c in chains}
    day = now.strftime("%Y-%m-%d")
    if (now.hour, now.minute) >= DIGEST_AT and STATE.get("digest_day") != day and now.hour < 12:
        STATE["digest_day"] = day
        for chat, cs in STATE["subs"].items():
            for c in cs: send_digest(chat, c, reps.get(c))
        for c, rep in reps.items():                                   # מה שהיה בדוח הבוקר – לא שולחים שוב כהתראה
            for f in (rep or {}).get("findings", []):
                if f["sev"] == "critical": STATE["alerted"][alert_key(c, f)] = time.time()
        save_state(); return
    if not (ALERT_HOURS[0] <= now.hour < ALERT_HOURS[1]): return
    sent = False
    for c, rep in reps.items():
        if not rep or report_age_h(rep) > 6: continue
        new = [f for f in rep.get("findings", []) if f["sev"] == "critical"
               and time.time() - STATE["alerted"].get(alert_key(c, f), 0) > 20 * 3600]
        if not new: continue
        for chat, cs in STATE["subs"].items():
            if c in cs: send(chat, report.critical_alert(rep, new), [[(f"det:{c}:{new[0]['code']}", "פרטים")]])
        for f in new: STATE["alerted"][alert_key(c, f)] = time.time()
        sent = True
    for k in [k for k, t in STATE["alerted"].items() if time.time() - t > 7 * 86400]: STATE["alerted"].pop(k)
    if sent: save_state()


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
    threading.Thread(target=_loop, daemon=True).start()
    port = int(os.environ.get("PORT", "10000"))
    print("שומר שקיפות מאזין על", port)
    ThreadingHTTPServer(("", port), H).serve_forever()


if __name__ == "__main__":
    main()
