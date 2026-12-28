"""Rough-cut finder: silences, fillers, retakes / false starts - from timed words.
Times are sequence seconds. Every cut is a suggestion: the editor ticks what to keep."""
import difflib, re, html, pathlib, urllib.parse
from engine import norm

FILLERS_AR = ["اه", "اا", "ام", "امم", "مم", "ممم", "اهه", "ايي", "ايه"]
FILLERS_EN = ["um", "uh", "uhm", "umm", "erm", "er", "ah", "hmm", "mm"]
# real words that are often fillers: off by default, the editor can switch them on
SOFT_AR = ["يعني", "هيك", "طيب", "يلا", "شو اسمو", "اشي"]
SOFT_EN = ["like", "you know", "so", "basically", "actually"]


def _squash(w):
    """اااا → اا, ummmm → umm: stretched sounds count as one filler."""
    return re.sub(r"(.)\1{2,}", r"\1\1", norm(w))


def find(segments, min_silence=0.7, pad_before=0.12, pad_after=0.15, fillers=True, soft=(), retakes=True,
         retake_window=90.0, retake_sim=0.72, total=None):
    cuts = []
    # speech nobody could make out counts as talking: it is never a pause
    words = [w for s in segments for w in (s.get("words") or ([{"w": "", "start": s["start"], "end": s["end"]}] if s.get("unclear") else []))
             if w.get("start") is not None]
    # 1. silences between words (and before the first word)
    prev_end = 0.0
    for w in words:
        a, b = prev_end + (pad_after if prev_end else 0), w["start"] - pad_before
        if b - a >= min_silence - pad_before - pad_after and w["start"] - prev_end >= min_silence:
            cuts.append({"type": "silence", "start": round(a, 2), "end": round(b, 2), "text": f"{w['start'] - prev_end:.1f} s pause"})
        prev_end = max(prev_end, w["end"])
    if total and words and total - prev_end >= min_silence:
        cuts.append({"type": "silence", "start": round(prev_end + pad_after, 2), "end": round(total, 2), "text": f"{total - prev_end:.1f} s at the end"})
    # 2. fillers
    if fillers:
        hard = {_squash(x) for x in FILLERS_AR + FILLERS_EN}
        softs = {_squash(x) for x in soft}
        for w in words:
            k = _squash(w["w"])
            if k in hard or k in softs:
                cuts.append({"type": "filler", "start": w["start"], "end": w["end"], "text": w["w"]})
    # 3. retakes: a sentence said again soon after (keep the last take), and false starts
    if retakes:
        segs = [s for s in segments if s.get("text") and s.get("words")]
        for i, s in enumerate(segs):
            a = norm(s["text"])
            if len(a) < 6: continue
            for t in segs[i + 1:]:
                if t["start"] - s["end"] > retake_window: break
                b = norm(t["text"])
                prefix = b.startswith(a) and len(a) < len(b)                       # false start: "بدي أحكي" ... "بدي أحكي عن"
                first = a.split()[:3] == b.split()[:3] and len(a.split()) >= 3      # same opening words
                ratio = difflib.SequenceMatcher(None, a, b).ratio()
                if prefix or first or ratio >= retake_sim:
                    cuts.append({"type": "retake", "start": s["start"], "end": s["end"], "text": s["text"],
                                 "keep": {"start": t["start"], "text": t["text"]},
                                 "why": "false start" if prefix else f"said again at {t['start']:.0f}s"})
                    break
    # merge overlapping cuts (retake wins over silence/filler inside it)
    cuts.sort(key=lambda c: (c["start"], -c["end"]))
    out = []
    for c in cuts:
        if c["end"] - c["start"] < 0.08: continue
        if out and c["start"] < out[-1]["end"] - 0.01:
            if c["end"] <= out[-1]["end"]: continue        # inside the previous one
            c = dict(c, start=out[-1]["end"])
        out.append(c)
    for i, c in enumerate(out):
        c["id"] = i
        c["on"] = True
    return out


def keep_ranges(total, cuts):
    """Sequence ranges left after removing the cuts that are on."""
    ks, t = [], 0.0
    for c in sorted((c for c in cuts if c.get("on")), key=lambda c: c["start"]):
        if c["start"] > t: ks.append((t, c["start"]))
        t = max(t, c["end"])
    if total > t: ks.append((t, total))
    return [(round(a, 3), round(b, 3)) for a, b in ks if b - a > 0.04]


def pixel_shape(par):
    """FCP 7's name for a pixel aspect ratio. Said nothing, Premiere guesses, and at 25 fps it guesses D1/DV PAL."""
    m = re.search(r"(\d+(?:\.\d+)?)\s*[:/]\s*(\d+(?:\.\d+)?)", str(par or "")) or re.search(r"(\d+\.\d+)()", str(par or ""))
    r = float(m.group(1)) / float(m.group(2) or 1) if m and float(m.group(2) or 1) else 1.0
    for name, v in (("NTSC-601", 0.9091), ("PAL-601", 1.094), ("HD-(1440x1080)", 1.3333)):
        if abs(r - v) < 0.03: return name
    return "square"


def fcp_xml(name, video, audio, keeps, fps, width, height, info, par=None, plan=None):
    """FCP 7 XML (Premiere opens it as a new sequence). video / audio: lists of tracks, each a list of
    clips {path, srcIn, srcOut, seqStart, seqEnd}. Every track gets the same cuts, counted in whole
    frames, so picture and separate mics stay in sync. info: path -> {fps, width, height, channels, video}.
    plan: a dict that gets the same pieces, for the panel to lay them out itself."""
    esc = lambda x: html.escape(str(x), quote=True)
    rate_of = lambda f: f"<rate><timebase>{round(f)}</timebase><ntsc>{'TRUE' if abs(f - round(f)) > 0.01 else 'FALSE'}</ntsc></rate>"
    rate = rate_of(fps)
    fr = lambda s: int(round(s * fps))
    kf, at = [], 0
    for a, b in keeps:
        a, b = fr(a), fr(b)
        if b > a: kf.append((a, b, at)); at += b - a

    def pieces(track):
        out = []
        for a, b, t in kf:
            for it in track:
                s0 = fr(it["seqStart"]); s1 = fr(it.get("seqEnd") or it["seqStart"] + it["srcOut"] - it["srcIn"])
                x, y = max(a, s0), min(b, s1)
                if y > x: out.append({"path": it["path"], "start": t + x - a, "end": t + y - a, "in": fr(it["srcIn"]) + x - s0})
        return sorted(out, key=lambda p: p["start"])

    # lay the tracks out first, so clips cut from the same take can be linked together
    if plan is not None: plan.update(video=[pieces(t) for t in video], audio=[pieces(t) for t in audio])
    vts = [("video", n + 1, 1, "", pieces(t)) for n, t in enumerate(video)]
    ats = []
    for t in audio:
        ch = max([info.get(it["path"], {}).get("channels") or 1 for it in t] or [1])
        ch = 2 if ch >= 2 else 1
        ps = pieces(t)
        for c in range(ch):
            attr = f' currentExplodedTrackIndex="{c}" totalExplodedTrackCount="{ch}" premiereTrackType="{"Stereo" if ch == 2 else "Mono"}"'
            ats.append(("audio", len(ats) + 1, c + 1, attr, ps))
    groups = {}
    for kind, idx, _, _, ps in vts + ats:
        for n, p in enumerate(ps):
            groups.setdefault((p["path"], p["start"], p["end"], p["in"]), []).append((f"{kind[0]}{idx}-{n + 1}", kind, idx, n + 1))

    files = {}

    def file_xml(path):
        if path in files: return f'<file id="{files[path]}"/>'
        files[path] = f"file-{len(files) + 1}"
        i = info.get(path, {})
        url = "file://localhost/" + urllib.parse.quote(pathlib.PureWindowsPath(path).as_posix().lstrip("/"), safe="/:")
        v = (f"<video><samplecharacteristics><width>{i.get('width') or width}</width><height>{i.get('height') or height}</height>"
             "</samplecharacteristics></video>") if i.get("video", True) else ""
        a = f"<audio><channelcount>{i['channels']}</channelcount></audio>" if i.get("channels") else ""
        return (f'<file id="{files[path]}"><name>{esc(pathlib.PureWindowsPath(path).name)}</name><pathurl>{esc(url)}</pathurl>'
                f"{rate_of(i.get('fps') or fps)}<media>{v}{a}</media></file>")

    def track_xml(kind, idx, ch, attr, ps):
        x = []
        for n, p in enumerate(ps):
            links = groups[(p["path"], p["start"], p["end"], p["in"])]
            lk = "".join(f"<link><linkclipref>{r}</linkclipref><mediatype>{k}</mediatype><trackindex>{i}</trackindex><clipindex>{c}</clipindex></link>"
                         for r, k, i, c in links) if len(links) > 1 else ""
            src = f"<sourcetrack><mediatype>audio</mediatype><trackindex>{ch}</trackindex></sourcetrack>" if kind == "audio" else ""
            x.append(f'<clipitem id="{kind[0]}{idx}-{n + 1}"><name>{esc(pathlib.PureWindowsPath(p["path"]).name)}</name><enabled>TRUE</enabled>{rate}'
                     f"<start>{p['start']}</start><end>{p['end']}</end><in>{p['in']}</in><out>{p['in'] + p['end'] - p['start']}</out>"
                     f"{file_xml(p['path'])}{src}{lk}</clipitem>")
        return f"<track{attr}>{''.join(x)}</track>"

    v = "".join(track_xml(*t) for t in vts)
    a = "".join(track_xml(*t) for t in ats)
    return ('<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE xmeml>\n<xmeml version="4"><sequence id="seq-1">'
            f"<name>{esc(name)}</name><duration>{at}</duration>{rate}<media>"
            f"<video><format><samplecharacteristics>{rate}<width>{width}</width><height>{height}</height><anamorphic>FALSE</anamorphic><pixelaspectratio>{pixel_shape(par)}</pixelaspectratio><fielddominance>none</fielddominance></samplecharacteristics></format>{v}</video>"
            f"<audio>{a}</audio></media></sequence></xmeml>")
