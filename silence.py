"""Jump cuts from the sound itself: everything quieter than a cutoff (dB) for long enough is a cut.
No transcript and no speech model. Times are sequence seconds."""
import hashlib, os, pathlib
import numpy as np

from engine import SR, load_item
from paths import CACHE

HOP = 0.01          # one level every 10 ms
QUIET = -120.0      # nothing there (also gaps between clips)
BRIDGE = 0.12       # dips inside a word aren't silence


def _end(it):
    if it.get("seqEnd") is not None: return float(it["seqEnd"])
    return float(it.get("seqStart") or 0) + float(it["srcOut"]) - float(it.get("srcIn") or 0)


def clip_levels(it):
    """Peak level of a clip in dB, every 10 ms. Kept on disk, so changing the cutoff is instant."""
    p = pathlib.Path(it["path"])
    if not p.exists(): raise FileNotFoundError(f"Can't find {p}")
    key = f"{p}|{p.stat().st_mtime}|{it.get('srcIn')}|{it.get('srcOut')}|{round(_end(it) - float(it.get('seqStart') or 0), 3)}|v1"
    f = CACHE / ("l-" + hashlib.sha1(key.encode()).hexdigest() + ".npy")
    if f.exists(): return np.load(f)
    a = np.abs(load_item(it))
    n = int(SR * HOP)
    a = np.pad(a, (0, -len(a) % n)).reshape(-1, n)
    lv = 20 * np.log10(np.maximum(a.max(axis=1) if len(a) else np.zeros(0), 1e-6))
    lv = lv.astype(np.float32)
    tmp = f.with_name(f.stem + f".{os.getpid()}.tmp.npy")
    np.save(tmp, lv); tmp.replace(f)
    return lv


def timeline_levels(items, progress=lambda p, m: None, cancelled=lambda: False):
    """The loudest of all chosen tracks at every moment: a pause is only a pause when every mic is quiet."""
    total = max(_end(it) for it in items)
    out = np.full(int(np.ceil(total / HOP)) + 1, QUIET, dtype=np.float32)
    for n, it in enumerate(items):
        if cancelled(): raise RuntimeError("Cancelled")
        progress(n / len(items), f"Reading sound {n + 1}/{len(items)}")
        lv = clip_levels(it)
        at = int(round(float(it.get("seqStart") or 0) / HOP))
        lv = lv[: max(0, len(out) - at)]
        out[at:at + len(lv)] = np.maximum(out[at:at + len(lv)], lv)
    return out, total


def suggest(levels):
    """A cutoff between the room noise and the voice."""
    real = levels[levels > -100]
    if not len(real): return -40
    floor, voice = np.percentile(real, 10), np.percentile(real, 90)
    return int(round(min(-15, max(-60, floor + 0.4 * (voice - floor)))))


def _runs(mask):
    """[(start, end)] of the True stretches."""
    d = np.diff(np.concatenate(([0], mask.astype(np.int8), [0])))
    return list(zip(np.flatnonzero(d == 1).tolist(), np.flatnonzero(d == -1).tolist()))


def find(levels, total, cutoff, min_silence=0.5, pad_before=0.1, pad_after=0.15, min_sound=0.1):
    sound = []
    for a, b in _runs(levels >= cutoff):
        if sound and (a - sound[-1][1]) * HOP < BRIDGE: sound[-1][1] = b
        else: sound.append([a, b])
    sound = [(a * HOP, min(total, b * HOP)) for a, b in sound if (b - a) * HOP >= min_sound]   # clicks and bumps
    if not sound: raise ValueError(f"Everything is quieter than {cutoff:g} dB. Lower the cutoff or press Auto.")
    edges = [(0.0, sound[0][0])] + [(x[1], y[0]) for x, y in zip(sound, sound[1:])] + [(sound[-1][1], total)]
    cuts = []
    for a, b in edges:
        if b - a < min_silence: continue
        s = a + pad_after if a > 0 else 0.0
        e = b - pad_before if b < total else total
        if e - s < 0.08: continue
        cuts.append({"id": len(cuts), "type": "silence", "start": round(s, 3), "end": round(e, 3),
                     "text": f"{b - a:.1f} s of silence", "on": True})
    return cuts


def run(items, options, progress, cancelled):
    levels, total = timeline_levels(items, progress, cancelled)
    auto = suggest(levels)
    cutoff = options.get("cutoff")
    cutoff = float(auto if cutoff is None else cutoff)
    num = lambda k, d: max(0.0, float(options.get(k, d)))
    cuts = find(levels, total, cutoff, num("minSilence", 0.5), num("padBefore", 0.1), num("padAfter", 0.15), num("minSound", 0.1))
    return {"cuts": cuts, "cutoff": cutoff, "auto": auto, "total": round(total, 3)}
