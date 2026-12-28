"""Spoken Arabic numbers -> digits: حداش سبتمبر -> 11 سبتمبر, أربعة وسبعين -> 74, اربع مية مليون -> 400 مليون."""
import re

_SAME = str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ة": "ه", "ى": "ي", "ث": "ت", "ذ": "د", "ط": "ت", "ئ": "ي", "ـ": None})
_same = lambda w: re.sub(r"[\u064B-\u0652]", "", w).translate(_SAME)
_list = lambda text: {w: n for n, ws in text.items() for w in ws.split()}

UNIT = _list({1: "واحد واحده وحده", 2: "اتنين تنين تنتين اتنتين", 3: "تلاته تلات", 4: "اربعه اربع", 5: "خمسه خمس", 6: "سته ست", 7: "سبعه سبع",
              8: "تمانيه تمنيه تماني تمان تمن", 9: "تسعه تسع", 10: "عشره عشر"})
TEEN = {}
for _n, _stems in {11: "حد احد حدا احدا", 12: "اتن تن اتنا تنا ات", 13: "تلت تلات تلتت", 14: "اربعت اربع", 15: "خمست خمس", 16: "ست", 17: "سبعت سبع", 18: "تمنت تمن", 19: "تسعت تسع"}.items():
    for _s in _stems.split():
        for _e in ("عش", "عشر", "اش", "اشر"): TEEN[_s + _e] = _n
TEEN.update({"حداش": 11, "احداش": 11, "اتناش": 12, "تناش": 12, "ستتعش": 16})
TENS = {w + e: n for w, n in {"عشر": 20, "تلات": 30, "اربع": 40, "خمس": 50, "ست": 60, "سبع": 70, "تمان": 80, "تسع": 90}.items() for e in ("ين", "ون")}
HUND = {"ميه": 100, "ميت": 100, "مايه": 100, "ميتين": 200, "ميتان": 200}
for _w, _n in {"تلت": 3, "تلات": 3, "اربع": 4, "خمس": 5, "ست": 6, "سبع": 7, "تمن": 8, "تمان": 8, "تسع": 9}.items():
    for _e in ("ميه", "ميت", "مايه"): HUND[_w + _e] = _n * 100
THOU = {"الف": 1000, "الاف": 1000, "تالاف": 1000, "الفين": 2000}
BIG = {"مليون", "ملايين", "مليار", "مليارات", "بليون", "تريليون"}
BARE = {"ست", "سبع", "تمن"}       # also a lady, a lion, a price: a number only in front of a plural
PARTS = {"ارباع", "اخماس", "اتلات", "اتمان", "اسداس", "اسباع", "اعشار"}


def _small(w):
    for d in (UNIT, TEEN, TENS):
        if w in d: return d[w]
    return None


def _read(ws, i):
    """The number that starts at word i: (value, how many words) or None."""
    def tail(k): return ws[k][1:] if k < len(ws) and ws[k].startswith("و") and len(ws[k]) > 3 else None
    def below100(k, first):
        w = ws[k] if first else tail(k)
        if w is None or k >= len(ws): return None
        n = _small(w)
        if n is None: return None
        if n < 10 and k + 1 < len(ws):
            if ws[k + 1] in ("عشر", "عشره") and n > 2: return n + 10, 2
            t = tail(k + 1)
            if t in TENS: return n + TENS[t], 2
        return n, 1
    def below1000(k, first):
        w = ws[k] if first else tail(k)
        if w is None or k >= len(ws): return None
        n, used = None, 1
        if w in HUND: n = HUND[w]
        elif UNIT.get(w, 0) in range(3, 10) and k + 1 < len(ws) and ws[k + 1] in ("ميه", "ميت", "مايه"): n, used = UNIT[w] * 100, 2
        if n is None: return below100(k, first)
        r = below100(k + used, False)
        return (n + r[0], used + r[1]) if r else (n, used)
    w = ws[i]
    if w in ("الف", "الفين"): n, used = THOU[w], 1
    else:
        r = below1000(i, True)
        if not r: return None
        n, used = r
        if i + used < len(ws) and ws[i + used] in ("الف", "الاف", "تالاف"): n, used = n * 1000, used + 1
    if n >= 1000:
        r = below1000(i + used, False)
        if r: n, used = n + r[0], used + r[1]
    return n, used


def to_digits(segments, gap=0.7):
    """Changes the segments in place: the words of one number become one word that lasts as long as they did."""
    flat = [(s, w) for s in segments for w in s.get("words") or []]
    raw = [w["w"].strip(".,،؛:!?؟") for _, w in flat]
    ws = [_same(x) for x in raw]
    near = lambda a, b: b < len(flat) and flat[b][1]["start"] - flat[a][1]["end"] < gap
    gone, i, made = set(), 0, set()
    while i < len(flat):
        lead, r = "", None
        for p in ("", "و", "ب", "ل", "ف", "وب", "ول"):
            if ws[i].startswith(p) and len(ws[i]) > len(p) + 1:
                r = _read([ws[i][len(p):]] + ws[i + 1:i + 9], 0)
                if r: lead = p; break
        if not r: i += 1; continue
        n, used = r
        while used > 1 and not all(near(k, k + 1) for k in range(i, i + used - 1)): used = 1; r = _read([ws[i][len(lead):]], 0); n = r[0] if r else 0
        nxt = ws[i + used] if near(i + used - 1, i + used) else ""
        first, text = ws[i][len(lead):], str(n)
        if nxt in ("فاصل", "فاصله") and i + used + 1 < len(ws):
            d = _read(ws[i + used + 1:i + used + 5], 0)
            if d and d[0] < 100: text += f".{d[0]}"; used += 1 + d[1]; nxt = ws[i + used] if near(i + used - 1, i + used) else ""
        whole = nxt == "بالميه"
        if whole: text += "%"; used += 1
        elif used == 1 and (n < 3 and nxt not in BIG or nxt in PARTS or first in ("الف", "الفين", "ميه", "ميت") and (not nxt or nxt == first or first in ("الف", "الفين"))
                            or first in BARE and not (nxt in BIG or nxt.endswith("ات") or nxt in THOU or nxt in ("سنين", "ايام", "تيام", "شهور", "دقايق", "مرات", "كتب"))
                            or first in ("تلات", "اربع", "خمس", "تسع", "عشر", "تماني", "تمان") and (not nxt or nxt.startswith("ال"))):
            i += 1; continue
        w = flat[i][1]
        last = flat[i + used - 1][1]
        w["w"] = {"ب": "بـ", "ل": "لـ", "وب": "وبـ", "ول": "ولـ"}.get(lead, lead) + text + re.sub(r"^.*?([.,،؛:!?؟]*)$", r"\1", last["w"])
        w["end"] = last["end"]; w["num"] = True; made.add(i)
        gone.update(range(i + 1, i + used)); i += used
    if made:
        drop = {id(flat[k][1]) for k in gone}
        for s in segments:
            if s.get("words"):
                s["words"] = [w for w in s["words"] if id(w) not in drop]
                s["text"] = " ".join(w["w"] for w in s["words"])
                if s["words"]: s["start"], s["end"] = min(s["start"], s["words"][0]["start"]), max(s["end"], s["words"][-1]["end"])
        segments[:] = [s for s in segments if s.get("words") or s.get("unclear") or not s.get("lang") == "ar"]
    return segments