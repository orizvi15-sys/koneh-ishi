"""
שומר שקיפות – בדיקות תקינות לקבצי שקיפות המחירים של רשת (חוק המזון, פרק ג', ותקנות שקיפות מחירים 2014).

המטרה: לעזור לרשת לפרסם כל יום קבצים תקינים ושלמים – ולתפוס תקלה לפני שהרשות להגנת הצרכן תופסת אותה.

שני מצבים:
  1. scan_chain(files, ...)  – כל קבצי הרשת שפורסמו (רץ בתוך האיסוף של קונה אישי, בלי הורדה נוספת).
  2. check_upload(blobs, ...) – קובץ שהרשת שולחת לבוט *לפני* שהוא עולה לאתר.

כל ממצא: {"sev": critical|high|low, "code", "title", "law", "n", "stores": [...], "ex": [...]}
  critical = סוג התקלה שעליו כבר הוטלו עיצומים (סניף/קובץ שלם חסר, רשימת סניפים חסרה, מוצרים שנעלמו מכל הרשת)
  high     = טעות שפוגעת בנכונות הפרסום (כפילות במחיר שונה, מחיר לא תקין, מבצע שגוי, שדות חסרים)
  low      = לשיפור (מחיר ליחידת מידה לא תואם, קפיצת מחיר, שם קובץ לא תקני)

חשוב: זה *חשד* לתקלה – לא קביעה משפטית. רק הרשת יודעת אם מוצר באמת יצא מהמכירה.
"""
import os, re, sys, json, gzip, collections
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))
from collect import read_any, parse_xml, kid, deep, num, norm_id, file_ts   # noqa: E402

try:
    from zoneinfo import ZoneInfo
    IL = ZoneInfo("Asia/Jerusalem")
except Exception:  # pragma: no cover
    IL = timezone(timedelta(hours=2))

MAX_EX = 12                       # דוגמאות לכל ממצא
SEV_ORDER = {"critical": 0, "high": 1, "low": 2}

# השדות שהתקנות מחייבות בקובץ מצרכים ומחירים (תוספת שנייה) – "את כל השדות ואותם בלבד"
PRICE_FIELDS = ["priceupdatedate", "itemcode", "itemtype", "itemname", "manufacturername", "manufacturecountry",
                "manufactureritemdescription", "unitqty", "quantity", "unitofmeasure", "bisweighted", "qtyinpackage",
                "itemprice", "unitofmeasureprice", "allowdiscount", "itemstatus"]
ALIASES = {"priceupdatedate": ("priceupdatedate", "priceupdatetime", "updatedate"), "bisweighted": ("bisweighted", "isweighted", "weighted"), "itemname": ("itemname", "itemnm"),
           "unitofmeasureprice": ("unitofmeasureprice",), "manufacturecountry": ("manufacturecountry", "manufacturercountry")}

LAW = {
    "full_daily": "תקנה 3(1) – קובץ מחירים ומבצעים מלא בכל יום, עד פתיחת החנות",
    "stores_file": "תקנה 2(1), 3(3) – קובץ חנויות הרשת, מתעדכן תוך יום משינוי",
    "every_item": "סעיף 30(א) לחוק – המחיר העדכני של כל מצרך שנמכר בחנות",
    "structure": "תקנה 2(3)–(5) – מבנה אחיד עם כל השדות שבתוספות",
    "file_name": "תקנה 2(2) – שם קובץ: קוד רשת, תת-רשת, חנות וחותמת זמן",
    "unit_price": "תוספת שנייה – מחיר ליחידת מידה, לפי תקנות מחיר ליחידת מידה",
    "promo": "תקנה 2(6)–(7), תוספת שלישית – כל מבצע ברשומה נפרדת, תנאים ומועדים",
    "hour": "סעיף 30(א) לחוק – עדכון עד שעה מהעדכון בקופות",
}


def F(sev, code, title, law, n=0, stores=(), ex=()):
    return {"sev": sev, "code": code, "title": title, "law": LAW.get(law, law), "n": n,
            "stores": list(stores)[:200], "ex": list(ex)[:MAX_EX]}


# ---------- זיהוי קבצים ----------
NAME_RX = re.compile(r"^(pricefull|promofull|storesfull|stores|price|promo)", re.I)

def file_kind(name, root=None):
    b = os.path.basename(name).lower()
    m = NAME_RX.match(b)
    if m: return {"pricefull": "pricefull", "price": "price", "promofull": "promofull", "promo": "promo",
                  "stores": "stores", "storesfull": "stores"}[m.group(1)]
    if "pricefull" in b or "price_full" in b: return "pricefull"
    if "promofull" in b or "promo_full" in b: return "promofull"
    if "store" in b: return "stores"
    if "promo" in b: return "promo"
    if "price" in b: return "price"
    if root is not None:                                  # קובץ ששמו לא אומר כלום – לפי התוכן
        tags = {el.tag for el in root.iter()}
        if tags & {"promotion", "sale"}: return "promofull"
        if tags & {"item", "product", "line"}: return "pricefull"
        if tags & {"store", "branch"}: return "stores"
    return ""


def file_dt(name):
    """תאריך ושעה מחותמת הזמן בשם הקובץ (YYYYMMDDHHMM) – None אם אין"""
    ts = file_ts(name)
    try: return datetime.strptime(ts[:12], "%Y%m%d%H%M")
    except Exception: return None


_ID_RX = re.compile(rb"<\s*(chainid|storeid)\s*>\s*(\d+)\s*<", re.I)

def file_store(path):
    """(רשת, סניף) של קובץ מחירים/מבצעים: קודם מתוך הקובץ (ChainId/StoreId), אחרת מהשם – בלי חותמת הזמן.
    16/12 על קבצים אמיתיים: 'PriceFull7290058177776-202612120010' (בלי סניף בשם) ו-'...-015-202612160055' (בלי תת-רשת)
    נקראו קודם עם חותמת הזמן כמספר סניף."""
    cid = sid = ""
    try:
        head = read_any(path)[:6000]
        for tag, val in _ID_RX.findall(head):
            if tag.lower() == b"chainid" and not cid: cid = val.decode()
            if tag.lower() == b"storeid" and not sid: sid = norm_id(val.decode())
    except Exception: pass
    m = re.search(r"(\d{13})((?:-\d+)*)", os.path.basename(path))
    if m:
        segs = [x for x in m.group(2).split("-") if x and not (len(x) >= 10 and x.startswith("20"))]
        cid = cid or m.group(1)
        if not sid and segs: sid = norm_id(segs[-1])
    return cid, sid


def name_problem(name):
    b = os.path.basename(name).split(".")[0]
    if not re.search(r"\d{13}", b): return "אין קוד רשת (13 ספרות)"
    if not re.search(r"20\d{6}-?\d{4}", b): return "אין חותמת זמן (תאריך ושעה)"
    return ""


# ---------- קריאת קובץ ----------
def _pdate(d, h=""):
    d = (d or "").replace("T", " ").strip()[:19]
    if h and len(d) <= 10: d = d[:10] + " " + h.strip()[:8]
    for f in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d", "%Y/%m/%d %H:%M:%S", "%Y/%m/%d", "%d/%m/%Y %H:%M:%S",
              "%d/%m/%Y", "%Y%m%d %H:%M:%S", "%Y%m%d"):
        try: return datetime.strptime(d, f)
        except Exception: pass
    return None


def _field(el, name):
    for n in ALIASES.get(name, (name,)):
        x = el.find(n)
        if x is not None: return (x.text or "").strip(), True
    return "", False


def read_price(root):
    """→ (chain, store, [item dicts], set של שדות חובה שחסרים לגמרי במבנה)"""
    cid, sid = deep(root, "chainid"), norm_id(deep(root, "storeid"))
    items, missing_tag = [], collections.Counter()
    hdr_date = deep(root, "priceupdatedate")
    for it in root.iter():
        if it.tag not in ("item", "product", "line"): continue
        if it.find("itemcode") is None: continue
        d = {}
        for f in PRICE_FIELDS:
            v, present = _field(it, f)
            if not present and not (f == "priceupdatedate" and hdr_date): missing_tag[f] += 1
            d[f] = v
        d["code"] = norm_id(d["itemcode"])
        d["price"] = num(d["itemprice"])
        d["w"] = d["bisweighted"] == "1"
        items.append(d)
    return cid, sid, items, missing_tag


def read_promos(root):
    cid, sid = deep(root, "chainid"), norm_id(deep(root, "storeid"))
    out = []
    for pr in root.iter():
        if pr.tag not in ("promotion", "sale"): continue
        s = _pdate(deep(pr, "promotionstartdatetime", "promotionstartdate"), deep(pr, "promotionstarthour"))
        e = _pdate(deep(pr, "promotionenddatetime", "promotionenddate"), deep(pr, "promotionendhour"))
        if e and e.hour == 0 and e.minute == 0: e = e.replace(hour=23, minute=59)
        pis = [x for x in pr.iter() if x is not pr and x.find("itemcode") is not None]
        if not pis and pr.find("itemcode") is not None: pis = [pr]
        codes = [norm_id(kid(x, "itemcode")) for x in pis]
        dps = [num(kid(x, "discountedprice")) for x in pis] or [None]
        dp = next((x for x in dps if x), None) or num(deep(pr, "discountedprice"))
        out.append({"id": deep(pr, "promotionid"), "desc": re.sub(r"\s+", " ", deep(pr, "promotiondescription")),
                    "start": s, "end": e, "codes": [c for c in codes if c], "dp": dp,
                    "minqty": num(deep(pr, "minqty")) or 1, "club": deep(pr, "clubid"),
                    "is_total": deep(pr, "additionalistotal", "istotal") == "1",
                    "coupon": deep(pr, "additionaliscoupon", "iscoupon") == "1" or "קופון" in deep(pr, "promotiondescription"),
                    "pct": deep(pr, "discounttype") == "0" or bool(num(deep(pr, "discountrate")) and not dp)})
    return cid, sid, out


def read_stores(root):
    cid = deep(root, "chainid")
    out = {}
    for st in root.iter():
        if st.tag not in ("store", "branch"): continue
        sid = norm_id(kid(st, "storeid", "storeidnumber"))
        if not sid: continue
        name = re.sub(r"\s+", " ", kid(st, "storename"))
        out[f"{kid(st, 'chainid') or cid}-{sid}"] = {"name": name, "city": kid(st, "city", "cityname"),
                                                     "type": kid(st, "storetype")}
    return out


# ---------- בדיקות על קובץ מחירים אחד ----------
_UNIT_BASES = (1, 10, 100, 1000)

def unit_price_ok(d):
    """מחיר ליחידת מידה תואם למחיר ולכמות? (מחזיר None כשאין מספיק נתונים)"""
    if d["w"]: return None
    p, q, u = d["price"], num(d["quantity"]), num(d["unitofmeasureprice"])
    if not p or not q or not u or q <= 0 or u <= 0: return None
    return any(abs(u - p / q * b) <= max(0.06 * p / q * b, 0.0051) for b in _UNIT_BASES)   # כולל עיגול לאגורה


def price_file_issues(items, missing_tag, now=None):
    """בעיות בתוך קובץ מחירים אחד → {code: [(דוגמה), ...]}"""
    now = now or datetime.now(IL).replace(tzinfo=None)
    out = collections.defaultdict(list)
    seen = {}
    for d in items:
        c, p, name = d["code"], d["price"], d["itemname"] or "(בלי שם)"
        if not c: out["no_code"].append(name); continue
        if c in seen:
            p0 = seen[c]
            out["dup_diff" if p0 is not None and p is not None and abs(p0 - p) > 0.009 else "dup_same"].append(
                f"{c} {name[:40]} – ₪{p0} וגם ₪{p}" if p0 != p else f"{c} {name[:40]}")
        seen[c] = p
        if p is None or p <= 0: out["bad_price"].append(f"{c} {name[:40]} – מחיר '{d['itemprice']}'")
        elif p > 5000: out["huge_price"].append(f"{c} {name[:40]} – ₪{p:,.2f}")
        if not d["itemname"]: out["no_name"].append(c)
        ok = unit_price_ok(d)
        if ok is False: out["unit_price"].append(f"{c} {name[:35]} – ₪{p} ל-{d['quantity']} {d['unitqty']}, ליחידת מידה ₪{d['unitofmeasureprice']}")
        t = _pdate(d["priceupdatedate"])
        if t and t > now + timedelta(hours=2): out["future_date"].append(f"{c} {name[:30]} – {d['priceupdatedate']}")
    for f, n in missing_tag.items():
        if n: out["missing_field"].append(f"{f} (חסר ב-{n:,} מוצרים)")
    return out


def promo_file_issues(promos, prices, full=True, now=None):
    """prices: {code: מחיר רגיל} של אותו סניף (אם ידוע)"""
    now = now or datetime.now(IL).replace(tzinfo=None)
    out = collections.defaultdict(list); ids = collections.Counter()
    for pr in promos:
        tag = f"{pr['id'] or '?'} {pr['desc'][:35]}"
        if pr["id"]: ids[pr["id"]] += 1
        if not pr["start"] or not pr["end"]: out["promo_no_dates"].append(tag); continue
        if pr["end"] < pr["start"]: out["promo_end_before_start"].append(f"{tag} – {pr['start']:%d/%m} עד {pr['end']:%d/%m}")
        elif full and pr["end"] < now - timedelta(days=1): out["promo_expired"].append(f"{tag} – הסתיים {pr['end']:%d/%m/%Y}")
        if not pr["codes"] and not pr["is_total"] and not pr["coupon"]: out["promo_no_items"].append(tag)   # קופון בלי מוצרים – רגיל (יילו 16/12)
        if prices:
            miss = [c for c in pr["codes"] if c not in prices]
            if pr["codes"] and len(miss) == len(pr["codes"]):
                out["promo_item_unknown"].append(f"{tag} – {len(miss)} מוצרים שלא בקובץ המחירים")
            dp, q = pr["dp"], pr["minqty"] or 1
            # 16/12: "פילה מושט 4 ב 55", "שניצל 2 ק"ג ב110" – המחיר הוא לכמה יחידות/ק"ג. מחלקים בכמות שבתיאור
            mq = re.search(r'(\d+(?:\.\d+)?)\s*(?:ק"?ג|קילו|יח\'?|יחידות)?\s*ב\s*-?\s*₪?\s*\d', pr["desc"])
            if dp and mq and float(mq.group(1)) >= 2: dp, q = dp / float(mq.group(1)), 1
            if dp and not pr["pct"] and len(pr["codes"]) == 1 and pr["codes"][0] in prices and q <= 1:
                reg = prices[pr["codes"][0]]
                # 16/12: הפרשי אגורות (₪11.78 מול ₪11.70 בשופרסל) הם עיגול של מבצע כמות – רק 2%+ ולפחות 50 אגורות
                if reg and dp > reg + max(0.5, 0.02 * reg) and pr["end"] and pr["end"] >= now:
                    out["promo_not_cheaper"].append(f"{tag} – מבצע ₪{dp} / מחיר רגיל ₪{reg}")
    for i, n in ids.items():
        if n > 1: out["promo_dup_id"].append(f"מבצע {i} מופיע {n} פעמים")
    return out


FILE_CHECKS = {   # code: (חומרה, כותרת, סעיף)
    "dup_diff": ("high", "אותו ברקוד פעמיים באותו קובץ – במחירים שונים", "every_item"),
    "dup_same": ("low", "אותו ברקוד פעמיים באותו קובץ (אותו מחיר)", "structure"),
    "bad_price": ("high", "מחיר חסר, אפס או לא מספר", "every_item"),
    "huge_price": ("low", "מחיר מעל ₪5,000 – לבדוק שאין נקודה עשרונית במקום הלא נכון", "every_item"),
    "no_code": ("high", "מוצר בלי ברקוד", "structure"),
    "no_name": ("high", "מוצר בלי שם", "structure"),
    "missing_field": ("low", "שדה מהתקנות חסר במבנה הקובץ (או בשם אחר)", "structure"),
    "unit_price": ("low", "מחיר ליחידת מידה לא תואם למחיר ולכמות", "unit_price"),
    "future_date": ("low", "תאריך עדכון מחיר בעתיד", "structure"),
    "promo_no_dates": ("high", "מבצע בלי תאריך התחלה/סיום", "promo"),
    "promo_end_before_start": ("high", "מבצע שמסתיים לפני שהוא מתחיל", "promo"),
    "promo_expired": ("high", "מבצע שהסתיים ועדיין מפורסם בקובץ המבצעים", "promo"),
    "promo_no_items": ("high", "מבצע בלי מוצרים", "promo"),
    "promo_item_unknown": ("low", "מבצע על מוצרים שלא מופיעים בקובץ המחירים של הסניף", "promo"),
    "promo_not_cheaper": ("high", "מחיר המבצע לא זול מהמחיר הרגיל", "promo"),
    "promo_dup_id": ("low", "אותו מספר מבצע מופיע כמה פעמים", "promo"),
    "bad_name": ("low", "שם הקובץ לא לפי התקנות", "file_name"),
    "id_mismatch": ("low", "קוד הרשת/סניף בתוך הקובץ שונה מהשם שלו", "file_name"),
    "unreadable": ("critical", "קובץ שלא ניתן לקרוא (פגום / לא XML)", "structure"),
}


def _merge_file_issues(acc, store, issues):
    for code, ex in issues.items():
        a = acc.setdefault(code, {"n": 0, "stores": set(), "ex": []})
        a["n"] += len(ex); a["stores"].add(store)
        if len(a["ex"]) < MAX_EX: a["ex"] += [f"{store}: {e}" if store else e for e in ex[:MAX_EX - len(a["ex"])]]


def _file_findings(acc):
    out = []
    for code, a in acc.items():
        sev, title, law = FILE_CHECKS[code]
        out.append(F(sev, code, title, law, a["n"], sorted(s for s in a["stores"] if s), a["ex"]))
    return out


# ---------- השוואה לפרסום הקודם ----------
def compare_baseline(cur, prev, names, store_names=None, min_share=0.8):
    """cur/prev: {store: {code: price}} (ברקודים בלבד). מחזיר ממצאים על מוצרים שנעלמו וקפיצות מחיר."""
    out = []
    sn = store_names or {}
    common = [s for s in cur if s in prev and prev[s]]
    if not common: return out
    # 1. מוצר שנעלם מכל הרשת (החשד נגד רמי לוי 2026): היה ברוב הסניפים, עכשיו כמעט בשום מקום
    had = collections.Counter(c for s in common for c in prev[s])
    has = collections.Counter(c for s in common for c in cur[s])
    gone_chain = [c for c, n in had.items() if n >= max(2, 0.5 * len(common)) and has[c] <= 0.1 * n]
    if gone_chain and len(common) >= 2:
        # 16/12: בכל רשת יוצאים כל יום כמה מוצרים מהמכירה (4 בוולט, 4 בסאלח דבאח) – קריטי רק כשזה 10+ מוצרים בבת אחת
        out.append(F("critical" if len(gone_chain) >= 10 else "low", "gone_chain", f"{len(gone_chain)} מוצרים נעלמו מהפרסום כמעט בכל הסניפים", "every_item",
                     len(gone_chain), [], [f"{c} {names.get(c, '')[:40]}" for c in sorted(gone_chain, key=lambda c: -had[c])]))
    gone_set = set(gone_chain)
    # 2. מוצר שנעלם מסניף מסוים אבל עדיין מפורסם ב-80%+ מהסניפים האחרים שהיה בהם
    per_store = {}
    for s in common:
        lost = [c for c in prev[s] if c not in cur[s] and c not in gone_set]
        if not lost: continue
        others = len(common) - 1
        keep = [c for c in lost if others and (has[c]) >= min_share * (had[c] - 1) and had[c] - 1 >= max(1, 0.3 * others)]
        if keep: per_store[s] = keep
    if per_store:
        tot = sum(len(v) for v in per_store.values())
        ex = []
        for s, v in sorted(per_store.items(), key=lambda kv: -len(kv[1])):
            ex.append(f"{sn.get(s, s)}: {len(v)} מוצרים, למשל {', '.join(names.get(c, c)[:25] for c in v[:3])}")
        # 16/12: על קבצים אמיתיים ~1% מהמוצרים מתחלפים כל יום (אזל מהמלאי) – למידע בלבד, עד שנאמת עם הרשת
        out.append(F("low", "gone_store", f"מוצרים שנעלמו מסניף – ועדיין מפורסמים ברוב הסניפים האחרים", "every_item",
                     tot, list(per_store), ex))
    # 3. קובץ שהתכווץ: פחות מ-70% מהמוצרים של הפרסום הקודם
    shrunk = [(s, len(prev[s]), len(cur[s])) for s in common if len(prev[s]) >= 200 and len(cur[s]) < 0.7 * len(prev[s])]
    if shrunk:
        out.append(F("critical", "shrunk", "קובץ המחירים של הסניף התכווץ ב-30% ומעלה מהפרסום הקודם", "every_item",
                     len(shrunk), [s for s, _, _ in shrunk], [f"{sn.get(s, s)}: {a:,} → {b:,} מוצרים" for s, a, b in shrunk]))
    # 4. קפיצת מחיר פי 3 (בדרך כלל טעות הקלדה / יחידה)
    jumps = []
    for s in common:
        for c, p in cur[s].items():
            q = prev[s].get(c)
            if q and p and q > 0.5 and (p >= 3 * q or p <= q / 3): jumps.append((s, c, q, p))
    if jumps:
        out.append(F("low", "price_jump", "מחיר שקפץ או צנח פי 3 ומעלה מהפרסום הקודם", "every_item", len(jumps),
                     sorted({s for s, *_ in jumps}), [f"{sn.get(s, s)}: {names.get(c, c)[:30]} ₪{q} → ₪{p}" for s, c, q, p in jumps]))
    return out


# ---------- סריקת כל קבצי הרשת ----------
def scan_chain(files, chain="", chain_he="", prev=None, now=None, open_hour=8):
    """files: כל הקבצים שהורדו לרשת. prev: קובץ chain-*.json.gz הקודם (dict) – להשוואה. → דוח (dict)"""
    now = now or datetime.now(IL).replace(tzinfo=None)
    today = now.date()
    by_store = collections.defaultdict(dict)            # store → kind → (dt, path)   – העדכני מכל סוג
    stores_listed, acc = {}, {}
    unread = []
    for f in files:
        k = file_kind(f)
        if not k: continue
        dt = file_dt(f) or datetime.min
        if k == "stores":
            try: stores_listed.update(read_stores(parse_xml(read_any(f))))
            except Exception as ex: unread.append(f"{os.path.basename(f)}: {ex}"[:120])
            continue
        if k not in ("pricefull", "promofull"): continue
        cid, sid = file_store(f)
        if not cid or not sid: continue
        key = f"{cid}-{sid}"
        if dt >= by_store[key].get(k, (datetime.min, ""))[0]: by_store[key][k] = (dt, f)
    # סניף שלא ברשימת הסניפים ובלי קובץ מהיום = סניף שנסגר והקובץ נשאר באתר (שופרסל 685, יוחננוף מ-2024) – לא בודקים
    if stores_listed:
        for key in [k for k, v in by_store.items() if k not in stores_listed and max(dt for dt, _ in v.values()).date() < today]:
            by_store.pop(key)
    cur, names, sizes = {}, {}, {}
    for key, kinds in by_store.items():
        prices = {}
        if "pricefull" in kinds:
            f = kinds["pricefull"][1]
            try:
                root = parse_xml(read_any(f))
                cid, sid, items, miss = read_price(root)
                _merge_file_issues(acc, key, price_file_issues(items, miss, now))
                for d in items:
                    if d["code"] and d["price"] and d["price"] > 0:
                        prices[d["code"]] = d["price"]
                        if d["itemname"] and len(d["itemname"]) > len(names.get(d["code"], "")): names[d["code"]] = d["itemname"]
                p = name_problem(f)
                if p: _merge_file_issues(acc, key, {"bad_name": [f"{os.path.basename(f)} – {p}"]})
                cur[key] = {c: p for c, p in prices.items() if len(c) >= 8}       # ברקודים (לא קודים פנימיים קצרים)
                sizes[key] = len(items)
            except Exception as ex:
                _merge_file_issues(acc, key, {"unreadable": [f"{os.path.basename(f)}: {str(ex)[:80]}"]})
        if "promofull" in kinds:
            f = kinds["promofull"][1]
            try:
                _, _, promos = read_promos(parse_xml(read_any(f)))
                _merge_file_issues(acc, key, promo_file_issues(promos, prices, True, now))
            except Exception as ex:
                _merge_file_issues(acc, key, {"unreadable": [f"{os.path.basename(f)}: {str(ex)[:80]}"]})
    findings = _file_findings(acc)
    def sname(s):   # "סניף 685 קריית גת" – לא "7290027600007-685 7290027600007-685" (דוח אמיתי 16/12)
        n = (stores_listed.get(s) or {}).get("name") or (((prev or {}).get("stores") or {}).get(s) or {}).get("name") or ""
        sid = s.split("-")[-1]
        return f"סניף {sid}" + (f" {n}" if n and n != s else "")
    # --- שלמות: כל סניף ברשימה → קובץ מחירים + קובץ מבצעים, ולהפך ---
    have_price = {s for s, k in by_store.items() if "pricefull" in k}
    have_promo = {s for s, k in by_store.items() if "promofull" in k}
    if stores_listed:
        listed = set(stores_listed)
        def physical(s):
            t = (stores_listed.get(s) or {}).get("name", "") + " " + (stores_listed.get(s) or {}).get("type", "")
            return not re.search(r"אינטרנט|אונליין|online|משלוח|מחסן|לוגיסט|סגור", t, re.I)
        # לפני שעת הפתיחה הרשת עוד רשאית לא לפרסם; וכשרוב הסניפים חסרים – כנראה תקלה בהורדה אצלנו, לא אצלם
        judge = now.hour >= open_hour and len(listed & have_price) >= 0.5 * len(listed)
        no_price = sorted(s for s in listed - have_price if physical(s)) if judge else []
        no_promo = sorted(s for s in (listed & have_price) - have_promo if physical(s)) if judge else []
        # רשת עם כמה קודי רשת (סיטי מרקט): לקוד שאין לו קובץ חנויות בכלל – לא "חסר ברשימה" אלא "אין קובץ חנויות"
        cids = {s.split("-")[0] for s in listed}
        unlisted = sorted(s for s in have_price - listed if s.split("-")[0] in cids)
        orphan = sorted({s.split("-")[0] for s in have_price} - cids)
        if orphan: findings.append(F("high", "no_stores_file", "קוד רשת שמפרסם מחירים בלי קובץ חנויות משלו", "stores_file",
                                     len(orphan), [], [f"קוד רשת {c}" for c in orphan]))
        if no_price: findings.append(F("critical", "no_price_file", "סניף ברשימת הסניפים – בלי קובץ מחירים מלא", "full_daily",
                                       len(no_price), no_price, [sname(s) for s in no_price]))
        if no_promo: findings.append(F("critical", "no_promo_file", "סניף עם קובץ מחירים – בלי קובץ מבצעים מלא", "full_daily",
                                       len(no_promo), no_promo, [sname(s) for s in no_promo]))
        if unlisted: findings.append(F("critical", "unlisted_store", "סניף שמפרסם מחירים אבל חסר בקובץ חנויות הרשת", "stores_file",
                                       len(unlisted), unlisted, [sname(s) for s in unlisted]))
    elif by_store:
        findings.append(F("high", "no_stores_file", "לא נמצא (או לא נקרא) קובץ חנויות הרשת", "stores_file", 1))
    # --- טריות: קובץ מלא מהיום (רק אחרי שעת הפתיחה, ורק כשרוב הסניפים כבר פרסמו היום – כדי לא להאשים על תקלה אצלנו) ---
    if now.hour >= open_hour and by_store:
        for kind, code, title in (("pricefull", "stale_price", "לא פורסם היום קובץ מחירים מלא (האחרון מיום קודם)"),
                                  ("promofull", "stale_promo", "לא פורסם היום קובץ מבצעים מלא (האחרון מיום קודם)")):
            st = {s: k[kind][0] for s, k in by_store.items() if kind in k}
            fresh = [s for s, dt in st.items() if dt.date() >= today]
            stale = sorted(s for s, dt in st.items() if dt.date() < today and dt != datetime.min)
            if stale and len(fresh) >= 0.5 * len(st):
                findings.append(F("critical", code, title, "full_daily", len(stale), stale,
                                  [f"{sname(s)} – אחרון {st[s]:%d/%m %H:%M}" for s in stale]))
    if unread:
        findings.append(F("critical", "unreadable", FILE_CHECKS["unreadable"][1], "structure", len(unread), [], unread))
    # --- השוואה לפרסום הקודם ---
    if prev and prev.get("prices"):
        pv = {s: {c: p for c, p in row.items() if c[:1].isdigit() and len(c) >= 8} for s, row in prev["prices"].items()}
        nm = dict(prev.get("names") or {}); nm.update(names)
        findings += compare_baseline(cur, pv, nm, {s: sname(s) for s in set(cur) | set(pv)})
    findings.sort(key=lambda x: (SEV_ORDER[x["sev"]], -x["n"]))
    return {"chain": chain, "he": chain_he, "ts": now.strftime("%Y-%m-%d %H:%M"), "fmt": 1,
            "stats": {"stores_listed": len(stores_listed), "price_files": len(have_price), "promo_files": len(have_promo),
                      "items": sum(sizes.values()),
                      "fresh_today": sum(1 for k in by_store.values() if "pricefull" in k and k["pricefull"][0].date() >= today)},
            "stores": {s: sname(s) for s in sorted(set(stores_listed) | set(by_store))},
            "findings": findings}


# ---------- בדיקת קובץ לפני העלאה ----------
_ex_lock = __import__("threading").Lock()

def check_upload(blobs, baseline=None, now=None, known_prices=None, max_ex=500):
    """blobs: [(שם קובץ, bytes)]. baseline: קובץ chain-*.json.gz של הרשת (dict) – להשוואה לפרסום האחרון.
    known_prices: {סניף: {ברקוד: מחיר}} מקובץ מחירים שנשלח קודם (כדי לבדוק קובץ מבצעים מול המחירים של היום).
    max_ex: כמה שורות לשמור לכל ממצא – בבדיקה לפני העלאה רוצים את *כל* השורות לתיקון (קובץ CSV).
    → דוח: findings, files, verdict (ok/warn/block), prices (מה שנקרא – לקובץ הבא), sha (טביעת אצבע לכל קובץ)"""
    global MAX_EX
    with _ex_lock:
        old, MAX_EX = MAX_EX, max_ex
        try: return _check_upload(blobs, baseline, now, known_prices)
        finally: MAX_EX = old


def _check_upload(blobs, baseline, now, known_prices):
    import hashlib
    now = now or datetime.now(IL).replace(tzinfo=None)
    acc, findings, desc = {}, [], []
    cur, names, stores_up = {}, {}, {}
    prices_by_store = {}
    sha = {name: hashlib.sha256(data).hexdigest()[:16] for name, data in blobs}
    for name, data in blobs:
        try:
            if data[:2] == b"\x1f\x8b": data = gzip.decompress(data)
            elif data[:2] == b"PK":
                import zipfile, io
                z = zipfile.ZipFile(io.BytesIO(data)); data = z.read(z.namelist()[0])
            root = parse_xml(data)
        except Exception as ex:
            _merge_file_issues(acc, "", {"unreadable": [f"{name}: {str(ex)[:80]}"]}); continue
        k = file_kind(name, root)
        p = name_problem(name)
        if p and k: _merge_file_issues(acc, "", {"bad_name": [f"{name} – {p}"]})
        if k in ("pricefull", "price"):
            cid, sid, items, miss = read_price(root)
            key = f"{cid}-{sid}"
            _merge_file_issues(acc, "", price_file_issues(items, miss, now))
            pr = {d["code"]: d["price"] for d in items if d["code"] and d["price"]}
            prices_by_store[key] = pr
            for d in items:
                if d["itemname"]: names[d["code"]] = d["itemname"]
            if k == "pricefull": cur[key] = {c: p for c, p in pr.items() if len(c) >= 8}
            desc.append(f"קובץ מחירים{' מלא' if k == 'pricefull' else ' (עדכון)'} – סניף {sid or '?'}, {len(items):,} מוצרים")
        elif k in ("promofull", "promo"):
            cid, sid, promos = read_promos(root)
            key = f"{cid}-{sid}"
            pr = prices_by_store.get(key) or (known_prices or {}).get(key) or ((baseline or {}).get("prices") or {}).get(key) or {}
            _merge_file_issues(acc, "", promo_file_issues(promos, {c: p for c, p in pr.items() if c[:1].isdigit()}, k == "promofull", now))
            desc.append(f"קובץ מבצעים{' מלא' if k == 'promofull' else ' (עדכון)'} – סניף {sid or '?'}, {len(promos):,} מבצעים")
        elif k == "stores":
            stores_up = read_stores(root)
            desc.append(f"קובץ חנויות – {len(stores_up)} סניפים")
            if baseline and baseline.get("stores"):
                gone = [s for s in baseline["stores"] if s not in stores_up and not re.search(r"אינטרנט|אונליין|online",
                        baseline["stores"][s].get("name", ""), re.I)]
                if gone: findings.append(F("critical", "stores_dropped", "סניפים שפורסמו אתמול – חסרים בקובץ החנויות החדש", "stores_file",
                                           len(gone), gone, [f"{s} {baseline['stores'][s].get('name', '')}" for s in gone]))
        else:
            desc.append(f"{name}: לא זיהיתי סוג קובץ (מחירים/מבצעים/חנויות)")
    findings += _file_findings(acc)
    if baseline and baseline.get("prices") and cur:
        pv = {s: {c: p for c, p in row.items() if c[:1].isdigit() and len(c) >= 8} for s, row in baseline["prices"].items()}
        nm = dict(baseline.get("names") or {}); nm.update(names)
        sn = {s: v.get("name", s) for s, v in (baseline.get("stores") or {}).items()}
        for s in cur:
            if s not in pv: continue
            lost = [c for c in pv[s] if c not in cur[s]]
            # מוצר שנעלם מהסניף ועדיין נמכר ב-80%+ מהסניפים האחרים של הרשת → כנראה נשמט בטעות
            others = [o for o in pv if o != s]
            cnt = collections.Counter(c for o in others for c in pv[o]) if others else collections.Counter()
            keep = [c for c in lost if others and cnt[c] >= 0.8 * len(others)]
            if keep:
                findings.append(F("critical", "upload_missing", f"מוצרים שהיו בפרסום האחרון של הסניף ונעלמו מהקובץ החדש (ונמכרים ב-80%+ מהסניפים)",
                                  "every_item", len(keep), [s], [f"{c} {nm.get(c, '')[:40]}" for c in keep]))
            if len(pv[s]) >= 200 and len(cur[s]) < 0.7 * len(pv[s]):
                findings.append(F("critical", "shrunk", "הקובץ החדש קטן ב-30% ומעלה מהפרסום האחרון", "every_item", 1, [s],
                                  [f"{sn.get(s, s)}: {len(pv[s]):,} → {len(cur[s]):,} מוצרים"]))
            jumps = [(c, pv[s][c], p) for c, p in cur[s].items() if pv[s].get(c, 0) > 0.5 and (p >= 3 * pv[s][c] or p <= pv[s][c] / 3)]
            if jumps:
                findings.append(F("high", "price_jump", "מחיר שקפץ או צנח פי 3 מהפרסום האחרון – לוודא שזו לא טעות הקלדה", "every_item",
                                  len(jumps), [s], [f"{nm.get(c, c)[:35]} ₪{q} → ₪{p}" for c, q, p in jumps]))
    findings.sort(key=lambda x: (SEV_ORDER[x["sev"]], -x["n"]))
    sevs = {f["sev"] for f in findings}
    verdict = "block" if "critical" in sevs else ("warn" if "high" in sevs else "ok")
    return {"ts": now.strftime("%Y-%m-%d %H:%M"), "findings": findings, "files": desc, "verdict": verdict,
            "prices": prices_by_store, "sha": sha}


def findings_csv(rep):
    """כל השורות לתיקון – קובץ CSV (נפתח באקסל בעברית)"""
    import csv, io
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["חומרה", "בעיה", "פירוט", "סעיף"])
    heb = {"critical": "קריטי", "high": "חשוב", "low": "לשיפור"}
    for f in rep.get("findings") or []:
        for x in (f["ex"] or [""]):
            w.writerow([heb[f["sev"]], f["title"], x, f["law"]])
    return ("\ufeff" + out.getvalue()).encode("utf-8")


def save(report, path):
    with open(path, "w", encoding="utf-8") as f: json.dump(report, f, ensure_ascii=False, separators=(",", ":"), default=str)
