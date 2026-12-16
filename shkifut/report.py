"""ניסוח הדוחות בעברית לטלגרם (HTML)"""
import html

ICON = {"critical": "🔴", "high": "🟠", "low": "🟡"}
HEAD = {"critical": "קריטי – סוג התקלה שעליו מוטלים עיצומים", "high": "לטיפול היום", "low": "לשיפור"}
e = lambda s: html.escape(str(s), quote=False)


def _line(f, short=True):
    n = f"{f['n']:,}" if f["n"] else ""
    where = f" · {len(f['stores'])} סניפים" if len(f["stores"]) > 1 else ""
    s = f"• <b>{e(f['title'])}</b>{' – ' + n if n else ''}{where}"
    if f["ex"]: s += f"\n   <i>{e(f['ex'][0][:110])}</i>"
    return s


def digest(rep, upload=False):
    """הודעה אחת קצרה: מצב כללי + ממצאים לפי חומרה (עד 4 בכל רמה)"""
    fs = rep.get("findings") or []
    if upload:
        L = ["🧾 <b>בדיקת קובץ לפני העלאה</b>"] + [f"📄 {e(x)}" for x in rep.get("files", [])]
    else:
        st = rep.get("stats", {})
        ts = rep.get("ts", "")                      # "2026-12-16 07:10" → "16/12 07:10" (היה "12/16" – 16/12)
        when = f"{ts[8:10]}/{ts[5:7]} {ts[11:16]}" if len(ts) >= 16 else ts
        L = [f"🛡️ <b>דוח פרסום יומי – {e(rep.get('he') or rep.get('chain'))}</b> · {e(when)}"]
        if st.get("price_files"):
            L.append(f"📂 {st.get('fresh_today', 0)}/{st['price_files']} סניפים פרסמו היום קובץ מחירים מלא"
                     + (f" · {st['stores_listed']} ברשימת הסניפים" if st.get("stores_listed") else ""))
    if not fs:
        L.append("\n✅ <b>לא נמצאו תקלות.</b>" + (" אפשר להעלות." if upload else ""))
        return "\n".join(L)
    for sev in ("critical", "high", "low"):
        g = [f for f in fs if f["sev"] == sev]
        if not g: continue
        L.append(f"\n{ICON[sev]} <b>{HEAD[sev]}</b> ({len(g)})")
        L += [_line(f) for f in g[:4]]
        if len(g) > 4: L.append(f"   ועוד {len(g) - 4} סוגי תקלות – ב'פרטים'")
    if upload:
        crit = any(f["sev"] == "critical" for f in fs)
        L.append("\n" + ("⛔ <b>מומלץ לא להעלות</b> לפני שבודקים את הקריטיים." if crit else "⚠️ אפשר להעלות, אבל כדאי לתקן."))
    L.append("\n<i>אלה חשדות לתקלה, לא קביעה משפטית – רק אתם יודעים אם מוצר באמת יצא מהמכירה.</i>")
    return "\n".join(L)


def details(rep, i):
    """ממצא אחד במלואו: מה, כמה, איפה, דוגמאות וסעיף בחוק"""
    fs = rep.get("findings") or []
    if not 0 <= i < len(fs): return "לא מצאתי את הממצא הזה (אולי הדוח התעדכן)."
    f = fs[i]
    L = [f"{ICON[f['sev']]} <b>{e(f['title'])}</b>", f"כמות: {f['n']:,}" if f["n"] else ""]
    if f["stores"]: L.append(f"סניפים ({len(f['stores'])}): " + e(", ".join(f["stores"][:25])) + (" …" if len(f["stores"]) > 25 else ""))
    if f["ex"]: L += ["", "<b>דוגמאות:</b>"] + [f"• {e(x[:140])}" for x in f["ex"]]
    L += ["", f"📜 {e(f['law'])}"]
    return "\n".join(x for x in L if x is not None)[:4000]


def critical_alert(rep, new):
    """התראה מיידית על ממצאים קריטיים חדשים"""
    L = [f"🚨 <b>{e(rep.get('he') or rep.get('chain'))} – תקלה קריטית בפרסום</b>"]
    L += [_line(f) for f in new[:5]]
    L.append("\nזה סוג התקלה שעליו הרשות להגנת הצרכן מטילה עיצומים. כדאי לבדוק עכשיו.")
    return "\n".join(L)
