#!/usr/bin/env python3
"""בדיקות לשומר שקיפות (shkifut/) – קבצים סינתטיים במבנה של התקנות, בלי רשת ובלי טוקנים.

הרצה: python3 tests/test_shkifut.py
"""
import os, sys, gzip, json, tempfile, traceback
from datetime import datetime, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.update(DRY_RUN="1", SHKIFUT_TOKEN="test", SHKIFUT_ADMINS="900")
for k in ("USERS_REPO", "USERS_TOKEN"): os.environ.pop(k, None)
from shkifut import checks, report, bot   # noqa: E402

NOW = datetime(2026, 12, 16, 9, 0)
CH = "7290000000001"
RESULTS = []


def test(name):
    def deco(fn):
        try: fn(); RESULTS.append((True, name, ""))
        except Exception as ex: RESULTS.append((False, name, f"{type(ex).__name__}: {ex}\n" + traceback.format_exc(limit=3)))
        return fn
    return deco


def item(code, name, price, qty="500", uq="גרם", uom="100 גרם", uprice=None, w="0", extra="", drop=()):
    up = uprice if uprice is not None else round(float(price) / float(qty) * 100, 2)
    f = {"PriceUpdateDate": "2026-12-16 06:00:00", "ItemCode": code, "ItemType": "1", "ItemName": name,
         "ManufacturerName": "יצרן", "ManufactureCountry": "ישראל", "ManufacturerItemDescription": name, "UnitQty": uq,
         "Quantity": qty, "UnitOfMeasure": uom, "bIsWeighted": w, "QtyInPackage": "1", "ItemPrice": str(price),
         "UnitOfMeasurePrice": str(up), "AllowDiscount": "1", "ItemStatus": "1"}
    return "<Item>" + "".join(f"<{k}>{v}</{k}>" for k, v in f.items() if k not in drop) + extra + "</Item>"


BASE = [("7290000000011", "חלב 3% קרטון", 6.9, "1000", "מ\"ל", "100 מ\"ל"), ("7290000000028", "במבה 80 גרם", 5.0, "80", "גרם", "100 גרם"),
        ("7290000000035", "פסטה ספגטי 500 גרם", 7.9, "500", "גרם", "100 גרם"), ("7290000000042", "אורז פרסי 1 ק\"ג", 11.9, "1000", "גרם", "100 גרם")]
BASE += [(f"72900001{i:05d}", f"מוצר בדיקה {i}", 10 + i % 7, "250", "גרם", "100 גרם") for i in range(250)]


def price_xml(store, items=None, extra_items=""):
    its = items if items is not None else [item(c, n, p, q, uq, u) for c, n, p, q, uq, u in BASE]
    return (f"<?xml version='1.0' encoding='utf-8'?><root><ChainId>{CH}</ChainId><SubChainId>001</SubChainId>"
            f"<StoreId>{store}</StoreId><BikoretNo>7</BikoretNo><Items>{''.join(its)}{extra_items}</Items></root>").encode()


def promo_xml(store, promos):
    return (f"<?xml version='1.0' encoding='utf-8'?><root><ChainId>{CH}</ChainId><SubChainId>001</SubChainId><StoreId>{store}</StoreId>"
            f"<Promotions>{''.join(promos)}</Promotions></root>").encode()


def promo(pid, desc, codes, dp, start="2026-12-10", end="2026-12-31", club="0", minqty="1"):
    its = "".join(f"<Item><ItemCode>{c}</ItemCode><IsGiftItem>0</IsGiftItem></Item>" for c in codes)
    return (f"<Promotion><PromotionId>{pid}</PromotionId><PromotionDescription>{desc}</PromotionDescription>"
            f"<PromotionStartDate>{start}</PromotionStartDate><PromotionStartHour>00:00:00</PromotionStartHour>"
            f"<PromotionEndDate>{end}</PromotionEndDate><PromotionEndHour>23:59:00</PromotionEndHour><MinQty>{minqty}</MinQty>"
            f"<DiscountedPrice>{dp}</DiscountedPrice><DiscountType>1</DiscountType><Clubs><ClubId>{club}</ClubId></Clubs>"
            f"<PromotionItems>{its}</PromotionItems></Promotion>")


def stores_xml(ids):
    s = "".join(f"<Store><StoreId>{i}</StoreId><StoreName>סניף {i}</StoreName><City>תל אביב</City><StoreType>1</StoreType></Store>" for i in ids)
    return f"<?xml version='1.0' encoding='utf-8'?><root><ChainId>{CH}</ChainId><SubChains><SubChain><Stores>{s}</Stores></SubChain></SubChains></root>".encode()


def write(d, name, data):
    p = os.path.join(d, name); open(p, "wb").write(gzip.compress(data)); return p


def codes(rep, sev=None):
    return {f["code"] for f in rep["findings"] if sev is None or f["sev"] == sev}


GOOD_PROMOS = [promo("101", "במבה 2 ב-8", ["7290000000028"], 8, minqty="2"), promo("102", "פסטה במבצע", ["7290000000035"], 5.9)]


def chain_dir(stores=("001", "002", "003"), listed=None, price=None, promos=None, ts="202612160600"):
    d = tempfile.mkdtemp(); files = []
    files.append(write(d, f"Stores{CH}-000-{ts}.xml", stores_xml(listed if listed is not None else stores)))
    for s in stores:
        files.append(write(d, f"PriceFull{CH}-001-{s}-{ts}.gz", (price or {}).get(s) or price_xml(s)))
        files.append(write(d, f"PromoFull{CH}-001-{s}-{ts}.gz", (promos or {}).get(s) or promo_xml(s, GOOD_PROMOS)))
    return files


def baseline_from(stores=("001", "002", "003"), drop=None):
    pr = {}
    for s in stores:
        pr[f"{CH}-{int(s)}"] = {c: p for c, n, p, *_ in BASE if c not in (drop or {}).get(s, ())}
    return {"prices": pr, "names": {c: n for c, n, *_ in BASE}, "stores": {f"{CH}-{int(s)}": {"name": f"סניף {s}"} for s in stores}}


# ================= הבדיקות =================
@test("רשת תקינה – אפס ממצאים (בלי אזעקות שווא)")
def _():
    rep = checks.scan_chain(chain_dir(), "TEST", "בדיקה", baseline_from(), NOW)
    assert rep["findings"] == [], [(f["code"], f["ex"][:2]) for f in rep["findings"]]
    assert rep["stats"]["price_files"] == 3 and rep["stats"]["fresh_today"] == 3, rep["stats"]

@test("סניף ברשימה בלי קובץ מחירים / בלי קובץ מבצעים / סניף שחסר ברשימה → קריטי")
def _():
    fs = chain_dir(stores=("001", "002"), listed=("001", "003"))
    fs = [f for f in fs if not ("PromoFull" in f and "-001-001-" in f)]
    rep = checks.scan_chain(fs, now=NOW)
    c = codes(rep, "critical")
    assert {"no_price_file", "no_promo_file", "unlisted_store"} <= c, c
    c = codes(checks.scan_chain(fs, now=NOW.replace(hour=3)), "critical")       # בלילה – עוד מותר לא לפרסם
    assert "no_price_file" not in c and "no_promo_file" not in c, c
    c = codes(checks.scan_chain(fs, now=NOW), "critical")
    fs2 = chain_dir(stores=("001",), listed=("001", "002", "003", "004"))        # רוב הסניפים חסרים = כנראה הורדה שנכשלה אצלנו
    assert "no_price_file" not in codes(checks.scan_chain(fs2, now=NOW)), "האשמה על תקלה אצלנו"

@test("קובץ מלא מאתמול כשרוב הסניפים כבר פרסמו היום → 'לא פורסם היום'; לפני 08:00 – לא")
def _():
    fs = chain_dir(stores=("001", "002", "003"), listed=("001", "002", "003", "004"))
    fs += [write(os.path.dirname(fs[0]), f"PriceFull{CH}-001-004-202612150600.gz", price_xml("004")),
           write(os.path.dirname(fs[0]), f"PromoFull{CH}-001-004-202612150600.gz", promo_xml("004", GOOD_PROMOS))]
    rep = checks.scan_chain(fs, now=NOW)
    f = next(f for f in rep["findings"] if f["code"] == "stale_price")
    assert f["stores"] == [f"{CH}-4"], f
    rep = checks.scan_chain(fs, now=NOW.replace(hour=6))
    assert "stale_price" not in codes(rep)

@test("כל הרשת מאתמול (כנראה תקלה אצלנו בהורדה) → לא מאשימים ב'לא פורסם היום'")
def _():
    rep = checks.scan_chain(chain_dir(ts="202612150600"), now=NOW)
    assert "stale_price" not in codes(rep), codes(rep)

@test("כפילות ברקוד במחיר שונה → high; באותו מחיר → low")
def _():
    p = price_xml("001", extra_items=item("7290000000011", "חלב 3% קרטון", 7.9, "1000", "מ\"ל", "100 מ\"ל") +
                  item("7290000000028", "במבה 80 גרם", 5.0, "80", "גרם", "100 גרם"))
    rep = checks.scan_chain(chain_dir(price={"001": p}), now=NOW)
    f = next(f for f in rep["findings"] if f["code"] == "dup_diff")
    assert f["sev"] == "high" and f["n"] == 1 and "6.9" in f["ex"][0] and "7.9" in f["ex"][0], f
    assert "dup_same" in codes(rep, "low")

@test("מחיר אפס/חסר, מוצר בלי שם, שדה חסר במבנה → low")
def _():
    its = [item(c, n, p, q, uq, u) for c, n, p, q, uq, u in BASE[1:]]
    its += [item("7290000000011", "חלב 3% קרטון", 0, "1000", "מ\"ל", "100 מ\"ל"), item("7290000000059", "", 4.5, "100", "גרם", "100 גרם")]
    its += [item("7290000000066", "קפה", 19.9, "200", "גרם", "100 גרם", drop=("ManufactureCountry",))]
    rep = checks.scan_chain(chain_dir(price={"001": price_xml("001", its)}), now=NOW)
    assert {"bad_price", "no_name"} <= codes(rep, "high") and "missing_field" in codes(rep, "low"), codes(rep)
    mf = next(f for f in rep["findings"] if f["code"] == "missing_field")
    assert "manufacturecountry" in mf["ex"][0], mf

@test("מחיר ליחידת מידה לא תואם (פי 3) → low; תואם ל-100 גרם / ק\"ג / ליטר → תקין")
def _():
    d = lambda p, q, u, w="0": {"price": p, "quantity": q, "unitofmeasureprice": u, "w": w == "1"}
    assert checks.unit_price_ok(d(5.0, "80", "6.25")) is True             # ל-100 גרם
    assert checks.unit_price_ok(d(6.9, "1000", "6.9")) is True            # לליטר (1000 מ"ל)
    assert checks.unit_price_ok(d(6.9, "1", "6.9")) is True               # יחידה
    assert checks.unit_price_ok(d(5.0, "80", "18.75")) is False           # פי 3
    assert checks.unit_price_ok(d(30, "1", "30", "1")) is None            # שקיל – לא נבדק
    its = [item(c, n, p, q, uq, u) for c, n, p, q, uq, u in BASE[1:]] + [item("7290000000011", "חלב", 6.9, "1000", "מ\"ל", "100 מ\"ל", uprice=2.07)]
    rep = checks.scan_chain(chain_dir(price={"001": price_xml("001", its)}), now=NOW)
    assert "unit_price" in codes(rep, "low"), codes(rep)

@test("מבצעים: נגמר ועדיין מפורסם, סוף לפני התחלה, לא זול מהרגיל, מוצר שלא בקובץ, בלי תאריכים")
def _():
    bad = GOOD_PROMOS + [promo("201", "ישן", ["7290000000011"], 5.0, start="2026-10-01", end="2026-11-01"),
                         promo("202", "הפוך", ["7290000000011"], 5.0, start="2026-12-20", end="2026-12-10"),
                         promo("203", "יקר", ["7290000000042"], 13.9),
                         promo("204", "לא קיים", ["7290009999999"], 3.0),
                         promo("205", "בלי תאריך", ["7290000000011"], 5.0, start="", end="")]
    rep = checks.scan_chain(chain_dir(promos={"001": promo_xml("001", bad)}), now=NOW)
    want = {"promo_expired", "promo_end_before_start", "promo_not_cheaper", "promo_no_dates"}
    assert want <= codes(rep, "high") and "promo_item_unknown" in codes(rep, "low"), want - codes(rep)
    assert "promo_not_cheaper" not in {f["code"] for f in checks.scan_chain(chain_dir(), now=NOW)["findings"]}

@test("מבצע כמות ('2 ב-8') ומבצע אחוזים לא נחשבים 'לא זול מהרגיל'")
def _():
    ps = [promo("301", "במבה 2 ב-9", ["7290000000028"], 9, minqty="2")]
    rep = checks.scan_chain(chain_dir(promos={"001": promo_xml("001", ps)}), now=NOW)
    assert "promo_not_cheaper" not in codes(rep), codes(rep)

@test("מוצרים שנעלמו מכל הרשת: 10+ (החשד נגד רמי לוי) → קריטי, 2 (יציאה רגילה מהמכירה) → low; מסניף אחד → low")
def _():
    gone = {c for c, *_ in BASE[:12]}
    its = [item(c, n, p, q, uq, u) for c, n, p, q, uq, u in BASE if c not in gone]
    pr = {s: price_xml(s, its) for s in ("001", "002", "003")}
    rep = checks.scan_chain(chain_dir(price=pr), now=NOW, prev=baseline_from())
    f = next(f for f in rep["findings"] if f["code"] == "gone_chain")
    assert f["sev"] == "critical" and f["n"] == 12 and any("חלב" in x for x in f["ex"]), f
    its = [item(c, n, p, q, uq, u) for c, n, p, q, uq, u in BASE if c not in {"7290000000011", "7290000000028"}]
    rep = checks.scan_chain(chain_dir(price={s: price_xml(s, its) for s in ("001", "002", "003")}), now=NOW, prev=baseline_from())
    assert next(f for f in rep["findings"] if f["code"] == "gone_chain")["sev"] == "low"
    its2 = [item(c, n, p, q, uq, u) for c, n, p, q, uq, u in BASE if c != "7290000000035"]
    rep = checks.scan_chain(chain_dir(price={"002": price_xml("002", its2)}), now=NOW, prev=baseline_from())
    f = next(f for f in rep["findings"] if f["code"] == "gone_store")
    assert f["stores"] == [f"{CH}-2"] and f["n"] == 1 and "פסטה" in f["ex"][0], f
    assert "gone_chain" not in codes(rep)

@test("מוצר שיצא מהמכירה רק בסניף שהוא היה בו לבד – לא מתריעים (לא נמכר ברוב הסניפים)")
def _():
    prev = baseline_from(); prev["prices"][f"{CH}-1"]["7290000099999"] = 9.9
    rep = checks.scan_chain(chain_dir(), now=NOW, prev=prev)
    assert "gone_store" not in codes(rep) and "gone_chain" not in codes(rep), codes(rep)

@test("קובץ שהתכווץ ב-30%+ → קריטי; קפיצת מחיר פי 3 → low")
def _():
    its = [item(c, n, p, q, uq, u) for c, n, p, q, uq, u in BASE[:100]]
    rep = checks.scan_chain(chain_dir(price={"003": price_xml("003", its)}), now=NOW, prev=baseline_from())
    assert "shrunk" in codes(rep, "critical"), codes(rep)
    its = [item(c, n, (p * 10 if c == "7290000000042" else p), q, uq, u) for c, n, p, q, uq, u in BASE]
    rep = checks.scan_chain(chain_dir(price={"001": price_xml("001", its)}), now=NOW, prev=baseline_from())
    f = next(f for f in rep["findings"] if f["code"] == "price_jump")
    assert "11.9" in f["ex"][0] and "119" in f["ex"][0], f

@test("קובץ פגום / שם קובץ בלי חותמת זמן / קוד סניף בקובץ שונה מהשם")
def _():
    fs = chain_dir()
    d = os.path.dirname(fs[0])
    fs.append(write(d, f"PriceFull{CH}-001-009-202612160600.gz", "<root><Items><Item>שבור".encode()))
    rep = checks.scan_chain(fs, now=NOW)
    assert "unreadable" in codes(rep, "critical"), codes(rep)
    assert checks.name_problem("PriceFull7290000000001-001-001.xml") and not checks.name_problem(f"PriceFull{CH}-001-001-202612160600.gz")

@test("קבצים אמיתיים 16/12: שם בלי מספר סניף ('PriceFull<רשת>-<זמן>') / בלי תת-רשת – הסניף נקרא מתוך הקובץ, לא מחותמת הזמן")
def _():
    fs = chain_dir(stores=("001", "002"))
    d = os.path.dirname(fs[0]); fs = [f for f in fs if "-001-002-" not in f]
    fs.append(write(d, f"PriceFull{CH}-202612160610.gz", price_xml("002")))          # יוחננוף/סופר יודה
    fs.append(write(d, f"PromoFull{CH}-002-202612160611.gz", promo_xml("002", GOOD_PROMOS)))   # סיטי מרקט
    rep = checks.scan_chain(fs, now=NOW)
    assert rep["findings"] == [] and rep["stats"]["price_files"] == 2, [(f["code"], f["ex"][:1]) for f in rep["findings"]]
    assert checks.file_store(fs[-1]) == (CH, "2")

@test("קבצים אמיתיים 16/12: קובץ מ-2024 של סניף שנסגר (לא ברשימה) – לא 'סניף חסר'/'לא פורסם היום'")
def _():
    fs = chain_dir(stores=("001", "002"))
    fs.append(write(os.path.dirname(fs[0]), f"PriceFull{CH}-001-799-202405211349.gz", price_xml("799")))
    rep = checks.scan_chain(fs, now=NOW)
    assert rep["findings"] == [], [(f["code"], f["ex"][:1]) for f in rep["findings"]]

@test("קבצים אמיתיים 16/12: מחיר ליחידת מידה מעוגל לאגורה (₪12.9 ל-360 גרם = ₪0.04 לגרם) – תקין")
def _():
    d = lambda p, q, u: {"price": p, "quantity": q, "unitofmeasureprice": u, "w": False}
    assert checks.unit_price_ok(d(12.9, "360", "0.04")) and checks.unit_price_ok(d(34.9, "1980", "0.02"))
    assert checks.unit_price_ok(d(12.9, "360", "0.12")) is False

@test("קבצים אמיתיים 16/12: מבצע יקר באגורות מהרגיל (עיגול) – לא מתריעים; יקר ב-₪2 – כן")
def _():
    rep = checks.scan_chain(chain_dir(promos={"001": promo_xml("001", [promo("7", "x", ["7290000000042"], 12.0)])}), now=NOW)
    assert "promo_not_cheaper" not in codes(rep), codes(rep)
    rep = checks.scan_chain(chain_dir(promos={"001": promo_xml("001", [promo("7", "x", ["7290000000042"], 13.9)])}), now=NOW)
    assert "promo_not_cheaper" in codes(rep), codes(rep)

@test("קבצים אמיתיים 16/12 (2): מבצע '4 ב 55' / '2 ק\"ג ב110' – לפי יחידה; סניף שנסגר אתמול (לא ברשימה) – לא נבדק")
def _():
    ps = [promo("8", "פסטה 4 ב 25", ["7290000000035"], 25), promo("9", "אורז 2 ק\"ג ב20", ["7290000000042"], 20)]
    rep = checks.scan_chain(chain_dir(promos={"001": promo_xml("001", ps)}), now=NOW)
    assert "promo_not_cheaper" not in codes(rep), [f["ex"] for f in rep["findings"]]
    ps = [promo("8", "פסטה 2 ב 30", ["7290000000035"], 30)]                          # ₪15 ליחידה מול ₪7.9 – כן
    assert "promo_not_cheaper" in codes(checks.scan_chain(chain_dir(promos={"001": promo_xml("001", ps)}), now=NOW))
    fs = chain_dir(stores=("001", "002"))
    fs.append(write(os.path.dirname(fs[0]), f"PriceFull{CH}-001-685-202612150300.gz", price_xml("685")))
    assert checks.scan_chain(fs, now=NOW)["findings"] == []

@test("בדיקה לפני העלאה: קובץ תקין → 'אפשר להעלות'; מוצר שנשמט ונמכר בשאר הסניפים → 'לא להעלות'")
def _():
    rep = checks.check_upload([(f"PriceFull{CH}-001-001-202612160600.xml", price_xml("001"))], baseline_from(), NOW)
    assert rep["findings"] == [] and "1" in rep["files"][0], rep
    assert rep["verdict"] == "ok" and "לא נמצאו תקלות" in report.digest(rep, upload=True)
    its = [item(c, n, p, q, uq, u) for c, n, p, q, uq, u in BASE if c != "7290000000011"]
    rep = checks.check_upload([("PriceFull.xml.gz", gzip.compress(price_xml("001", its)))], baseline_from(), NOW)
    f = next(f for f in rep["findings"] if f["code"] == "upload_missing")
    assert f["sev"] == "critical" and "חלב" in f["ex"][0], f
    assert rep["verdict"] == "block"

@test("בדיקה לפני העלאה: קובץ חנויות בלי סניף שפורסם אתמול; קובץ מבצעים מול המחירים של אתמול")
def _():
    rep = checks.check_upload([("Stores.xml", stores_xml(["001", "002"]))], baseline_from(), NOW)
    assert "stores_dropped" in codes(rep, "critical"), codes(rep)
    rep = checks.check_upload([("PromoFull.xml", promo_xml("001", [promo("9", "יקר", ["7290000000042"], 13.9)]))], baseline_from(), NOW)
    assert "promo_not_cheaper" in codes(rep), codes(rep)
    rep = checks.check_upload([("x.xml", b"not xml at all")], None, NOW)
    assert "unreadable" in codes(rep, "critical")

@test("דוח: עד 4096 תווים גם עם המון ממצאים; פרטים כוללים את הסעיף בחוק")
def _():
    big = [checks.F(s, f"c{i}", "כותרת ארוכה " * 5, "every_item", 10 ** 5, [f"s{j}" for j in range(300)], ["דוגמה " * 30] * 12)
           for i, s in enumerate(["critical", "high", "low"] * 10)]
    rep = {"he": "בדיקה", "ts": "2026-12-16 07:10", "stats": {"price_files": 300, "fresh_today": 290, "stores_listed": 310}, "findings": big}
    assert len(report.digest(rep)) < 4096 and len(report.details(rep, 3)) <= 4000
    assert "סעיף 30" in report.details(rep, 0) and "<script>" not in report.digest({"findings": [checks.F("high", "x", "<script>", "x")]})

# ---------- הבוט ----------
REP = None
bot.get_report = lambda chain: json.loads(json.dumps(REP)) if REP else None
bot.get_baseline = lambda chain: None if chain == "OTHER" else baseline_from()
bot.save_state = lambda: None
def msg(chat, text): bot.handle({"message": {"chat": {"id": chat}, "text": text, "from": {"first_name": "דנה"}}})
def press(chat, data): bot.handle({"callback_query": {"id": "1", "data": data, "message": {"chat": {"id": chat}}, "from": {"first_name": "דנה"}}})
def upload(chat, name, data, size=1000):
    bot.handle({"message": {"chat": {"id": chat}, "from": {"first_name": "דנה", "last_name": "כהן"},
                            "document": {"file_name": name, "file_size": size, "_bytes": data}}})
def last(): return [o for o in bot.OUT if o["method"] == "sendMessage"][-1]
def sent(): return [o for o in bot.OUT if o["method"] == "sendMessage"]
def btns(m=None): return [b["callback_data"] for r in (m or last()).get("reply_markup", {}).get("inline_keyboard", []) for b in r]
MISSING = [item(c, n, p, q, uq, u) for c, n, p, q, uq, u in BASE if c != "7290000000011"]

@test("בוט: /start מסביר את המהות (בדיקה לפני העלאה) ושואל רשת; קובץ תקין → ✅ + 'מאשר העלאה' → נרשם ביומן עם השם וטביעת אצבע")
def _():
    bot.OUT.clear(); msg(1, "/start")
    assert "לפני" in last()["text"] and "chain:RAMI_LEVY" in btns(), last()["text"]
    press(1, "chain:RAMI_LEVY"); assert bot.STATE["chain_of"]["1"] == "RAMI_LEVY"
    upload(1, f"PriceFull{CH}-001-001-202612160600.gz", gzip.compress(price_xml("001")))
    t = last()["text"]; assert "תקין – אפשר להעלות" in t, t
    ok = next(b for b in btns() if b.startswith("ok:")); press(1, ok)
    a = bot.STATE["approvals"][-1]
    assert "נרשם ביומן" in last()["text"] and a["who"] == "דנה כהן" and a["verdict"] == "ok" and len(a["sha"]) == 16 and not a["forced"], a
    press(1, ok); assert "כבר אושר" in last()["text"]
    msg(1, "יומן"); assert "יומן אישורים" in last()["text"] and "דנה כהן" in last()["text"], last()["text"]

@test("בוט: מוצר שנשמט → ⛔ לא להעלות; אישור דורש 'כן, מאשר בכל זאת' ונרשם כ'למרות תקלה קריטית'; קובץ תיקונים CSV עם כל השורות")
def _():
    bot.OUT.clear(); bot.STATE["chain_of"]["2"] = "RAMI_LEVY"
    upload(2, f"PriceFull{CH}-001-001-202612160600.gz", gzip.compress(price_xml("001", MISSING)))
    t = last()["text"]; assert "לא להעלות" in t and "נעלמו" in t, t
    b = btns(); cid = next(x for x in b if x.startswith("ok:"))[3:]
    assert f"csv:{cid}" in b and any(x.startswith(f"udet:{cid}:") for x in b)
    n = len(bot.STATE["approvals"]); press(2, f"ok:{cid}")
    assert "בטוחים" in last()["text"] and len(bot.STATE["approvals"]) == n, "אושר בלי שאלה"
    press(2, f"force:{cid}"); assert bot.STATE["approvals"][-1]["forced"] and "למרות תקלה קריטית" in last()["text"]
    press(2, f"csv:{cid}"); d = [o for o in bot.OUT if o["method"] == "sendDocument"][-1]
    txt = d["bytes"].decode("utf-8-sig"); assert d["name"].endswith(".csv") and "חלב" in txt and "קריטי" in txt, txt[:200]
    press(2, f"udet:{cid}:0"); assert "חלב" in last()["text"] and "📜" in last()["text"], last()["text"]
    press(2, last()["reply_markup"]["inline_keyboard"][0][0]["callback_data"])
    assert bot.STATE["feedback"][-1]["code"] == "upload_missing" and bot.STATE["feedback"][-1]["ok"]

@test("בוט: CSV מכיל את *כל* השורות (לא רק 12 דוגמאות) – 300 מוצרים שנשמטו")
def _():
    big = [(f"72901{i:08d}", f"מוצר {i}", 5.0) for i in range(300)]
    base = baseline_from(); base["prices"] = {f"{CH}-{s}": {c: p for c, n, p in big} for s in (1, 2, 3)}
    base["names"] = {c: n for c, n, p in big}
    rep = checks.check_upload([("PriceFull.xml", price_xml("001", [item(c, n, p, "100", "גרם", "100 גרם") for c, n, p in big[:1]]))], base, NOW)
    f = next(f for f in rep["findings"] if f["code"] == "upload_missing")
    assert f["n"] == 299 and len(f["ex"]) == 299, (f["n"], len(f["ex"]))
    assert checks.findings_csv(rep).decode("utf-8-sig").count("\n") >= 300
    assert len(checks.F("high", "x", "x", "x", ex=range(100))["ex"]) == 12                     # בסריקה היומית – עדיין 12

@test("בוט: קובץ לפני בחירת רשת – נשמר, שואל רשת, ונבדק מיד אחרי הבחירה")
def _():
    bot.OUT.clear(); bot.STATE["chain_of"].pop("3", None)
    upload(3, f"PriceFull{CH}-001-001-202612160600.gz", gzip.compress(price_xml("001")))
    assert "לאיזו רשת" in last()["text"] and "chain:SHUFERSAL" in btns()
    press(3, "chain:SHUFERSAL"); assert "תקין" in last()["text"], last()["text"]

@test("בוט: קובץ מבצעים אחרי קובץ מחירים – נבדק מול המחירים ששלחו עכשיו (לא של אתמול)")
def _():
    bot.OUT.clear(); bot.STATE["chain_of"]["4"] = "RAMI_LEVY"
    its = [item(c, n, (3.0 if c == "7290000000042" else p), q, uq, u) for c, n, p, q, uq, u in BASE]   # אורז ירד ל-₪3 היום
    upload(4, f"PriceFull{CH}-001-001-202612160600.gz", gzip.compress(price_xml("001", its)))
    upload(4, f"PromoFull{CH}-001-001-202612160600.gz", gzip.compress(promo_xml("001", [promo("9", "אורז", ["7290000000042"], 9.9)])))
    assert "לא זול מהמחיר הרגיל" in last()["text"], last()["text"]                     # ₪9.9 מול ₪3 של היום (לא ₪11.9 של אתמול)

@test("בוט: 'רשת אחרת' – בודק בלי השוואה ואומר זאת; צילום מסך / טקסט / קובץ ענק / כפתור ישן – תשובה ברורה, בלי קריסה")
def _():
    bot.OUT.clear(); press(6, "chain:OTHER")
    upload(6, "PriceFull.xml", price_xml("001")); assert "בלי השוואה לפרסום הקודם" in last()["text"], last()["text"]
    bot.handle({"message": {"chat": {"id": 6}, "photo": [{}]}}); assert "צילום מסך" in last()["text"]
    msg(6, "מה זה?"); assert "שלחו לי קובץ" in last()["text"]
    upload(6, "a.xml", b"", size=50 * 1024 * 1024); assert "20MB" in last()["text"]
    upload(6, "x.bin", b"garbage"); assert "לא להעלות" in last()["text"] or "לא הצלחתי" in last()["text"], last()["text"]
    for d in ("ok:nope", "force:nope", "csv:nope", "udet:nope:0", "udet:x", "fb:", "chain:NOPE", "report", "zzz"): press(6, d)
    msg(6, "דיוק"); assert "דיוק לפי משוב" not in last()["text"]                         # רק מנהל
    msg(900, "דיוק"); assert "אישורי העלאה" in last()["text"], last()["text"]
    assert not any("השתבש" in x["text"] for x in sent())

@test("בוט: דוח בוקר/התראות כבויים כברירת מחדל (המהות = בדיקה לפני העלאה); כשמופעלים – פעם ביום")
def _():
    global REP
    bot.OUT.clear(); bot.STATE.update(chain_of={"7": "RAMI_LEVY"}, alerted={}, digest_day="")
    REP = checks.scan_chain(chain_dir(), "RAMI_LEVY", "רמי לוי", baseline_from(), NOW); REP["ts"] = bot.il_now().strftime("%Y-%m-%d %H:%M")
    t0 = bot.il_now().replace(hour=8, minute=35)
    bot.tick(t0); assert not sent()
    bot.DAILY = True
    try:
        bot.tick(t0); bot.tick(t0.replace(minute=50))
        assert len(sent()) == 1 and "דוח פרסום יומי" in sent()[0]["text"]
    finally: bot.DAILY = False

# ---------- סיכום ----------
ok = sum(1 for r in RESULTS if r[0])
for passed, name, err in RESULTS:
    print(("✅ " if passed else "❌ ") + name)
    if not passed: print("   " + err.replace("\n", "\n   "))
print(f"\n{ok}/{len(RESULTS)} בדיקות עברו")
sys.exit(0 if ok == len(RESULTS) else 1)
