"""Subtitle files from timed words.
Each cue is one line of at most so many words, ended where the sentence or phrase ends.
Arabic lines are wrapped in right-to-left marks so Premiere doesn't flip punctuation or
English words around (also set the caption track's text engine to "South Asian and Middle Eastern")."""
import re

RLM = "\u200F"
HOLD = 1.5       # seconds of silence a subtitle stays over
SENT_END = re.compile(r"[.!?؟…]$")


def _ts(t, sep=","):
    ms = int(round(max(0.0, t) * 1000))
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d}{sep}{ms % 1000:03d}"


def _wrap(words, max_chars):
    """Split a cue's words into at most 2 balanced lines."""
    text = " ".join(words)
    if len(text) <= max_chars or len(words) < 2:
        return [text]
    best, cut = None, 1
    for i in range(1, len(words)):
        a, b = " ".join(words[:i]), " ".join(words[i:])
        score = max(len(a), len(b))
        if best is None or score < best: best, cut = score, i
    return [" ".join(words[:cut]), " ".join(words[cut:])]


# words that open a new phrase, and words that can't be the last of a line: they belong to what follows
OPENERS = set("""بس لكن لما عشان علشان لأنه لانه لأن لان يعني هلا هلأ طيب شو ليش كيف وين مين اذا إذا لو بعدين فا فجأة وفجأة ولا أو او
but because so if when then and or what why how where who""".split())
HANGING = set("""ال لل في من على عن مع قبل بعد بدون غير الى إلى لـ بـ الـ و يا كل هاي هاد هذا هذه هذي هدول هي هو اللي انه إنه أنه انو إنو لما عشان لأنه لانه بس اذا إذا لو ما مش رح راح عم كان كانت أو او
the a an of to in on at for with and or but my your his her is are was very""".split())

# words that carry the same sentence on: two short phrases may share a line there
GOES_ON = set("في من على عن مع بدون غير لحد زي اللي انه إنه أنه انو إنو of to in on at with that".split())

MONTHS = set("""يناير فبراير مارس ابريل أبريل مايو يونيو يوليو اغسطس أغسطس سبتمبر اكتوبر أكتوبر نوفمبر ديسمبر شباط اذار آذار نيسان ايار أيار حزيران تموز اب آب ايلول أيلول تشرين كانون
january february march april may june july august september october november december""".split())


def sentence_lines(words, most, pause=0.6, longest=6.0):
    """Words -> lines of at most `most` words. A full stop or a real pause always ends a line; otherwise the breaks that
    read best are chosen together: at small pauses, before a word that opens a phrase, never after one that hangs."""
    bare = lambda w: re.sub(r"[^\w]", "", w["w"].lower())
    opens = lambda x: x in OPENERS or (x.startswith("و") and len(x) > 3 and x not in ("واحد", "واحدة", "وحدة", "وقت", "ولد", "وجه", "وضع", "وصل"))
    n = len(words)

    def ends(k):        # how much better or worse it is to break before word k; None: it must break
        if k == n: return 0.0
        a, b = words[k - 1], words[k]
        gap = b["start"] - a["end"]
        if gap > pause or SENT_END.search(a["w"]) or a.get("b") == 2: return None     # what comes next hasn't been said yet
        c = -9.0 * min(max(gap, 0.0), 0.5) + {0: 6.0, 1: -1.0 if bare(b) in GOES_ON else -4.5}.get(a.get("b"), 0.0)     # inside a phrase, or at its end
        if a.get("num"): c += 5.0       # 11 | سبتمبر
        if b.get("num") and k + 1 < n and bare(words[k + 1]) in MONTHS: c += 7.0      # أحداث | 11 سبتمبر
        if a["w"][-1] in ",،؛:": c -= 3.0
        nxt = bare(b)
        if opens(nxt): c -= 3.5
        if bare(a) in HANGING or opens(bare(a)) or a["w"].endswith("ـ"): c += 8.0 if bare(a) in GOES_ON or bare(a) in ("ال", "لل") else 4.0
        return c

    cost = [0.0] + [None] * n; back = [0] * (n + 1)
    at = [0.0] + [ends(k) for k in range(1, n + 1)]
    for j in range(1, n + 1):
        for i in range(j - 1, max(-1, j - most - 1), -1):
            if i < j - 1 and (at[i + 1] is None or words[j - 1]["end"] - words[i]["start"] > longest): break
            size = j - i
            c = cost[i] + 2.2 + (at[j] or 0.0) + (2.5 if size == 1 and most > 2 and not (at[j] is None and (i == 0 or at[i] is None)) else 0.0)
            if cost[j] is None or c < cost[j]: cost[j], back[j] = c, i
    lines, j = [], n
    while j > 0:
        lines.append(words[back[j]:j]); j = back[j]
    return lines[::-1]


def build_cues(segments, max_chars=42, max_lines=2, max_dur=6.0, min_dur=0.8, pause=0.6, offset=0.0, one_word=False, max_words=0):
    # max_words: each subtitle is one line of at most that many words; 0 = the older way, by letters on two lines
    if max_words == 1: one_word = True
    if max_words and not one_word:      # the lines come from the sentences, whatever the transcript's own lines are
        flat = []
        for seg in segments:
            flat += [w for w in seg.get("words") or [] if w.get("w")] or ([{"w": w, "start": seg["start"], "end": seg["end"]} for w in seg["text"].split()] if seg.get("text") else [])
        segments = [{"words": line} for line in sentence_lines(sorted(flat, key=lambda w: w["start"]), max_words, pause, max_dur)]
    cues = []
    for seg in segments:
        words = [w for w in seg.get("words") or [] if w.get("w")]
        if not words:
            if seg.get("text"):
                words = [{"w": seg["text"], "start": seg["start"], "end": seg["end"]}]
            else:
                continue
        cur = []

        def push():
            if not cur: return
            cues.append({"start": cur[0]["start"], "end": max(cur[-1]["end"], cur[0]["start"] + min_dur),
                         "words": [w["w"] for w in cur], "lang": seg.get("lang", "")})
            cur.clear()

        for w in words:
            if one_word:
                cur.append(w); push(); continue
            if cur:
                text_len = len(" ".join(x["w"] for x in cur + [w]))
                gap = w["start"] - cur[-1]["end"]
                full = len(cur) >= max_words if max_words else text_len > max_chars * max_lines
                if gap > pause or full or w["end"] - cur[0]["start"] > max_dur:
                    push()
            cur.append(w)
            if not max_words and SENT_END.search(w["w"]) and len(" ".join(x["w"] for x in cur)) > max_chars * 0.5:
                push()
        push()
    # each one stays until the next begins, so the track has no slivers of nothing; only a long silence is left empty
    for a, b in zip(cues, cues[1:]):
        if b["start"] < a["start"] + 0.08: b["start"] = a["start"] + 0.08; b["end"] = max(b["end"], b["start"] + 0.08)     # two words timed alike
        if b["start"] - a["end"] <= HOLD: a["end"] = b["start"]
        else: a["end"] += 0.3
    for c in cues:
        c["start"] += offset; c["end"] += offset
        c["lines"] = _wrap(c["words"], max_chars) if not one_word and not max_words else [" ".join(c["words"])]
        if c["lang"] == "ar" or any("\u0600" <= ch <= "\u06FF" for ch in " ".join(c["lines"])):
            c["lines"] = [RLM + ln + RLM for ln in c["lines"]]
    return cues


def srt(cues):
    return "\n".join(f"{i}\n{_ts(c['start'])} --> {_ts(c['end'])}\n" + "\n".join(c["lines"]) + "\n"
                     for i, c in enumerate(cues, 1))


def vtt(cues):
    return "WEBVTT\n\n" + "\n".join(f"{_ts(c['start'], '.')} --> {_ts(c['end'], '.')}\n" + "\n".join(c["lines"]) + "\n" for c in cues)


def plain(segments):
    return "\n".join(s["text"] for s in segments if s.get("text"))
