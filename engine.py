"""Coconut Studio helper - speech engine.

Whisper large-v3-turbo (faster-whisper) listens to everything: word times, language,
English and every other language. Arabic parts are written again by the Jordanian model
(Rlamas/Cohere-Jordanian-Dialect), and Whisper fills any word it skipped.
Tested 21 Dec 2026 on Jordanian speech: Whisper 31 wrong words per 100, Jordanian + fill 18.
Both run on an NVIDIA card when ENGINES/gpu holds a CUDA build of torch, and on the processor otherwise.
"""
import ctypes, difflib, gc, os, re, subprocess, sys, threading, time
import onnxruntime  # noqa: F401  load before ctranslate2 (DLL clash on Windows)
import numpy as np

from paths import CACHE, MAC, NO_WINDOW, ENGINES, FFMPEG, FFPROBE

SR = 16000
BATCH = 16       # lines the Jordanian model writes at once on the graphics card
_lock = threading.Lock()
_models = {"whisper": None, "jordanian": None, "used": 0.0}
_big = False      # which Whisper is loaded: large-v2 (the editor's choice) or turbo


# ── text helpers ──
AR_DIAC = re.compile(r"[\u0617-\u061A\u064B-\u0652\u0670\u0640]")


def norm(x):
    x = (x or "").lower()
    x = AR_DIAC.sub("", x)
    x = re.sub(r"[أإآٱ]", "ا", x).replace("ى", "ي").replace("ة", "ه").replace("ؤ", "و").replace("ئ", "ي")
    x = re.sub(r"[^\w\s]", " ", x)
    x = re.sub(r"\s+", " ", x).strip()
    return re.sub(r"(^|\s)و\s+(?=\S)", r"\1و", x)


def is_arabic(text):
    ar = sum(1 for ch in text if "\u0600" <= ch <= "\u06FF")
    other = sum(1 for ch in text if ch.isalpha() and not ("\u0600" <= ch <= "\u06FF"))
    return ar > 0 and ar >= other


def sim(a, b):
    return difflib.SequenceMatcher(None, norm(a), norm(b)).ratio()


def align(J, W, gap=0.62):
    """Fuzzy word alignment. Returns ops: ("m", j, w) match, ("j", j, None), ("w", None, w)."""
    n, m = len(J), len(W)
    D = [[0.0] * (m + 1) for _ in range(n + 1)]
    B = [[None] * (m + 1) for _ in range(n + 1)]
    for i in range(1, n + 1): D[i][0], B[i][0] = i * gap, "j"
    for j in range(1, m + 1): D[0][j], B[0][j] = j * gap, "w"
    for i in range(1, n + 1):
        for j in range(1, m + 1):
            D[i][j], B[i][j] = min((D[i - 1][j - 1] + (1 - sim(J[i - 1], W[j - 1])), "m"),
                                   (D[i - 1][j] + gap, "j"), (D[i][j - 1] + gap, "w"))
    i, j, out = n, m, []
    while i or j:
        b = B[i][j]
        if b == "m": out.append(("m", i - 1, j - 1)); i, j = i - 1, j - 1
        elif b == "j": out.append(("j", i - 1, None)); i -= 1
        else: out.append(("w", None, j - 1)); j -= 1
    return out[::-1]


def merge_words(jtext, wwords, max_fill=6):
    """Jordanian words, with Whisper's words filling gaps it skipped. Each word gets a time:
    Whisper's time where the words match, spread evenly in between."""
    J = (jtext or "").split()
    W = [w["w"] for w in wwords]
    if not J:
        return wwords
    out, run = [], []

    def flush():
        if run and len(run) <= max_fill:
            out.extend(dict(wwords[k]) for k in run)
        run.clear()

    for op, j, w in align(J, W):
        if op == "w":
            run.append(w); continue
        flush()
        if op == "m":
            out.append({"w": J[j], "start": wwords[w]["start"], "end": wwords[w]["end"]})
        else:
            out.append({"w": J[j], "start": None, "end": None})
    flush()
    # fill missing times between known neighbours
    s0 = wwords[0]["start"] if wwords else 0.0
    s1 = wwords[-1]["end"] if wwords else 0.0
    i = 0
    while i < len(out):
        if out[i]["start"] is not None:
            i += 1; continue
        k = i
        while k < len(out) and out[k]["start"] is None: k += 1
        a = out[i - 1]["end"] if i > 0 else s0
        b = out[k]["start"] if k < len(out) else s1
        if b < a: b = a
        step = (b - a) / (k - i)
        for x in range(i, k):
            out[x]["start"] = round(a + step * (x - i), 2)
            out[x]["end"] = round(a + step * (x - i + 1), 2)
        i = k
    return out


_SOUND = {**dict.fromkeys("بp", "B"), "b": "B", **dict.fromkeys("تطt", "T"), "ث": "Z", **dict.fromkeys("جغgj", "G"), "ش": "C",
          **dict.fromkeys("سصزszظذ", "S"), **dict.fromkeys("دضd", "D"), **dict.fromkeys("رr", "R"), **dict.fromkeys("فfv", "F"),
          **dict.fromkeys("كقckq", "K"), **dict.fromkeys("لl", "L"), **dict.fromkeys("مm", "M"), **dict.fromkeys("نn", "N"), "x": "KS"}


def sound_key(text):
    """The consonants of a word as they sound, the same for أنثروبيك and Anthropic."""
    t = re.sub(r"(.)\1", r"\1", text.lower())
    for a, b in (("تش", "ش"), ("ch", "ش"), ("sh", "ش"), ("th", "ث"), ("ph", "f"), ("ck", "k")): t = t.replace(a, b)
    return "".join(_SOUND.get(c, "") for c in t)


def fix_names(words, hint):
    """The names the editor typed ("Sam Haddad, جوز الهند, OpenAI = أوبن AI") replace near-misses. The Jordanian model
    can't be given names beforehand and writes foreign ones in Arabic letters, so they are corrected afterwards."""
    def swap(i, k, name):
        last = words[i + k - 1]["w"]
        tail = re.search(r"[.,!?؟،…]*$", last).group(0)
        words[i:i + k] = [dict(words[i], w=name + tail, end=words[i + k - 1]["end"])]

    for entry in re.split(r"[,،\n]", hint or ""):
        name, _, heard = (x.strip() for x in entry.partition("="))
        if name and heard:          # said this way, written that way
            k = len(heard.split()); i = 0
            while i + k <= len(words):
                said = norm(" ".join(w["w"] for w in words[i:i + k]))
                lead = next((p for p in ("", "و", "ب", "ل", "ف") if said == norm(p + heard)), None)
                if lead is not None: swap(i, k, (lead + "ـ " if lead else "") + name)
                i += 1
            continue
        parts = name.split()
        n = len(parts)
        if not n or len(norm(name)) < 4: continue
        for i in range(len(words) - n + 1):
            said = " ".join(w["w"] for w in words[i:i + n])
            if norm(said) != norm(name) and sim(said, name) < 0.8: continue
            for w, p in zip(words[i:i + n], parts):
                tail = re.search(r"[.,!?؟،…]*$", w["w"]).group(0)
                w["w"] = p + tail
        key = sound_key(name)
        if not name.isascii() or len(key) < 4: continue
        i = 0
        while i < len(words):       # an English name written in Arabic letters, maybe as several words (تشات جي بي تي)
            for k in range(1, 5 if len(key) > 4 else 2):
                said = [w["w"] for w in words[i:i + k]]
                if len(said) < k or not is_arabic(said[0]) or not sound_key(said[-1]): continue
                lead = next((p for p in ("", "و", "ب", "ل", "ف") if said[0].startswith(p) and len(said[0]) > len(p) + 1
                             and sound_key(" ".join([said[0][len(p):]] + said[1:])) == key), None)
                if lead is not None: swap(i, k, (lead + "ـ " if lead else "") + name); break
            i += 1
    return words

# ── audio ──
def load_audio(path, start=None, end=None):
    cmd = [str(FFMPEG), "-nostdin", "-loglevel", "error"]
    if start: cmd += ["-ss", f"{start:.3f}"]
    cmd += ["-i", str(path)]
    if end is not None: cmd += ["-t", f"{max(0.0, end - (start or 0)):.3f}"]
    cmd += ["-vn", "-ac", "1", "-ar", str(SR), "-f", "f32le", "-"]
    raw = subprocess.run(cmd, capture_output=True, check=True, creationflags=NO_WINDOW).stdout
    return np.frombuffer(raw, dtype=np.float32).copy()


def load_item(it):
    """A timeline clip's sound, as long as the clip is on the timeline (speed changes included)."""
    a = load_audio(it["path"], float(it.get("srcIn") or 0), it.get("srcOut"))
    if it.get("seqEnd") is None or it.get("srcOut") is None: return a
    want = int((float(it["seqEnd"]) - float(it.get("seqStart") or 0)) * SR)
    have = int((float(it["srcOut"]) - float(it.get("srcIn") or 0)) * SR)
    if len(a) > 1 and want > 0 and abs(want - have) > max(SR * 0.1, have * 0.005):
        a = np.interp(np.linspace(0, len(a) - 1, want), np.arange(len(a)), a).astype(np.float32)
    return a


def media_info(path):
    import json
    r = subprocess.run([str(FFPROBE), "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
                       capture_output=True, check=True, creationflags=NO_WINDOW)
    return json.loads(r.stdout or b"{}")


# ── models (loaded on first use, freed when idle) ──
_gpu_ok = None
GB = 1024 ** 3


def gpu():
    """Is there an NVIDIA card to work on? ENGINES/gpu is a CUDA build of torch; its DLLs also serve Whisper."""
    global _gpu_ok
    if _gpu_ok is None:
        _gpu_ok = False
        lib = ENGINES / "gpu" / "torch" / "lib"
        if (lib / "cublas64_12.dll").exists() and os.environ.get("COCONUT_CPU") != "1":
            sys.path.insert(0, str(ENGINES / "gpu"))
            try:
                import torch
                if torch.cuda.is_available():
                    # ctranslate2 looks these up by name: loaded already means found
                    for p in ("cublasLt64_12.dll", "cublas64_12.dll", "cudnn64_9.dll"): ctypes.WinDLL(str(lib / p))
                    torch.backends.cudnn.enabled = False     # it prepares itself again for every new length: 10 s lost, same text
                    _gpu_ok = True
            except Exception as e:
                print("Graphics card not used:", e, flush=True)
    return _gpu_ok


def gpu_free():
    import torch
    return torch.cuda.mem_get_info()[0] / GB


def _drop(*names):
    for n in names: _models[n] = None
    gc.collect()
    if _gpu_ok:
        import torch
        torch.cuda.empty_cache()
    elif MAC and "torch" in sys.modules: sys.modules["torch"].mps.empty_cache()


def _whisper(threads, cpu=False, big=False):
    global _big
    if _models["whisper"] is not None and _big != big: _drop("whisper")
    if _models["whisper"] is None:
        _big = big
        if not cpu and gpu() and gpu_free() < 5: _drop("jordanian")    # left from the job before; a full card is slower than loading again
        on = not cpu and gpu() and gpu_free() > (4.5 if big else 2.2)     # Premiere needs the card too: never squeeze it
        from faster_whisper import WhisperModel
        from huggingface_hub import snapshot_download
        repo = dict(repo_id="Systran/faster-whisper-large-v2" if big else "mobiuslabsgmbh/faster-whisper-large-v3-turbo", cache_dir=str(ENGINES / "hf"))
        try: p = snapshot_download(local_files_only=True, **repo)      # already here: no need to ask the internet
        except Exception:
            if big: raise RuntimeError("Whisper large-v2 isn't on this computer: choose the Jordanian model")
            p = snapshot_download(**repo)
        if on:
            try: _models["whisper"] = WhisperModel(p, device="cuda", compute_type="float16")
            except Exception as e: print("Whisper on the processor:", e, flush=True)
        if _models["whisper"] is None:
            _models["whisper"] = WhisperModel(p, device="cpu", compute_type="int8", cpu_threads=threads)
    return _models["whisper"]


def _jordanian(threads, cpu=False):
    if _models["jordanian"] is None:
        on = not cpu and gpu()
        if on and gpu_free() < 8: _drop("whisper")    # its work is done; it comes back in seconds
        on = on and gpu_free() > 4.8
        import torch
        from transformers import AutoProcessor, CohereAsrForConditionalGeneration
        torch.set_num_threads(threads)
        d = ENGINES / "cohere-jordanian"
        proc, model = AutoProcessor.from_pretrained(d), None
        if on:
            try: model = CohereAsrForConditionalGeneration.from_pretrained(d, torch_dtype=torch.float16, device_map="cuda").eval()
            except torch.cuda.OutOfMemoryError: torch.cuda.empty_cache()
        if model is None and MAC and not cpu: model = _on_mac(proc, d, torch)
        if model is None: model = CohereAsrForConditionalGeneration.from_pretrained(d, torch_dtype=torch.float32).eval()
        _models["jordanian"] = (proc, model, torch)
    return _models["jordanian"]


def _on_mac(proc, d, torch):
    """The Jordanian model on the Mac's graphics (Metal), or None. Metal can give wrong text without an error, so the first
    time both ways write the same sound, a voice of the Mac's own, and Metal is used only if they agree."""
    import json
    from transformers import CohereAsrForConditionalGeneration
    if not torch.backends.mps.is_available() or os.environ.get("COCONUT_CPU") == "1": return None
    note = ENGINES / "metal.json"
    try: known = json.loads(note.read_text()).get(torch.__version__)
    except (OSError, ValueError): known = None
    if known is False: return None
    model = None
    try:
        model = CohereAsrForConditionalGeneration.from_pretrained(d, torch_dtype=torch.float16).to("mps").eval()
        if known: return model
        wav = CACHE / "metal-test.wav"
        subprocess.run(["/usr/bin/say", "-o", str(wav), "--data-format=LEI16@16000", "Good morning, today we are cutting a new video about coffee and milk in the city of Amman"], check=True, timeout=60)
        import soundfile
        x = soundfile.read(str(wav), dtype="float32")[0]
        def said(m):
            inp = proc(x, sampling_rate=SR, return_tensors="pt", language="en").to(m.device, dtype=m.dtype)
            with torch.inference_mode(): ids = m.generate(**inp, max_new_tokens=80)
            o = proc.decode(ids, skip_special_tokens=True); return (o if isinstance(o, str) else o[0]).lower()
        a = said(model); slow = CohereAsrForConditionalGeneration.from_pretrained(d, torch_dtype=torch.float32).eval(); b = said(slow); del slow; gc.collect()
        ok = len(b) > 20 and difflib.SequenceMatcher(None, a, b).ratio() > 0.9
        print("Metal says:", a, "| processor says:", b, flush=True)
    except Exception as e: print("The Mac's graphics not used:", e, flush=True); ok = False
    note.write_text(json.dumps({torch.__version__: ok}))
    return model if ok else None


def _write(chunks, threads):
    """The Jordanian model's text for several stretches of speech at once."""
    proc, model, torch = _jordanian(threads)
    try:
        inp = proc(chunks if len(chunks) > 1 else chunks[0], sampling_rate=SR, return_tensors="pt", language="ar")
        inp = inp.to(model.device, dtype=model.dtype)
        with torch.inference_mode():
            ids = model.generate(**inp, max_new_tokens=256)
        out = proc.decode(ids, skip_special_tokens=True) if len(chunks) == 1 else proc.batch_decode(ids, skip_special_tokens=True)
        return [out if isinstance(out, str) else out[0]] if len(chunks) == 1 else list(out)
    except torch.cuda.OutOfMemoryError:
        torch.cuda.empty_cache()
    except RuntimeError as e:
        if model.device.type != "mps": raise
        print("The Mac's graphics gave up:", e, flush=True)
    if len(chunks) > 1:
        k = len(chunks) // 2
        return _write(chunks[:k], threads) + _write(chunks[k:], threads)
    del model; _drop("jordanian"); _jordanian(threads, cpu=True)      # the card is full: slower, but it gets done
    return _write(chunks, threads)


def make_room():
    """Takes the speech models off the card, for the next one that needs it."""
    with _lock: _drop("whisper", "jordanian")


def free_if_idle(minutes=10):
    with _lock:
        if _gpu_ok: minutes = min(minutes, 2)      # give the card back to Premiere soon
        if _models["used"] and time.time() - _models["used"] > minutes * 60 and (_models["whisper"] or _models["jordanian"]):
            _drop("whisper", "jordanian")


def large_v2_ready():
    return any((ENGINES / "hf").glob("models--Systran--faster-whisper-large-v2/snapshots/*/model.bin"))


def models_ready():
    return {
        "whisper": any((ENGINES / "hf").glob("models--mobiuslabsgmbh--faster-whisper-large-v3-turbo/snapshots/*/model.bin")),
        "jordanian": (ENGINES / "cohere-jordanian" / "model.safetensors").exists(),
        "ffmpeg": FFMPEG is not None and FFMPEG.exists(),
    }


def missed_speech(audio, segs, shortest=0.6):
    """Parts where the voice detector hears someone but the transcript has no words. Whisper sometimes
    jumps over several seconds, mostly where the language changes."""
    from faster_whisper.vad import VadOptions, get_speech_timestamps
    # keen on purpose: better to listen twice than to cut words
    voice = get_speech_timestamps(audio, VadOptions(threshold=0.3, min_silence_duration_ms=300, speech_pad_ms=250))
    said = sorted((w["start"] - 0.25, w["end"] + 0.25) for s in segs for w in s["words"])
    out = []
    for v in voice:
        t, end = v["start"] / SR, v["end"] / SR
        for a, b in said:
            if b <= t: continue
            if a >= end: break
            if a - t >= shortest: out.append((float(t), float(a)))
            t = max(t, b)
        if end - t >= shortest: out.append((float(t), float(end)))
    return out


def tidy_words(words):
    """Whisper's word pieces as whole words: 99 + .9 + % is one, a lone و belongs to the next word, no trailing dots."""
    out, glue = [], False
    for w in words or []:
        t = re.sub(r"\.{2,}$", "", w.word.strip())
        if not t: continue
        if out and (glue or not w.word.startswith(" ")): out[-1]["w"] += t; out[-1]["end"] = float(w.end)
        else: out.append({"w": t, "start": float(w.start), "end": float(w.end)})
        glue = out[-1]["w"] == "و"
    return out


# ── Arabic ──
def stretches(audio, longest=14.0):
    """Speech in pieces of at most `longest` seconds, cut at pauses, or at the quietest moment when there is none."""
    gpu()       # first of all: faster_whisper brings in the torch without the graphics card if this one isn't there yet
    from faster_whisper.vad import VadOptions, get_speech_timestamps
    voice = get_speech_timestamps(audio, VadOptions(threshold=0.3, min_silence_duration_ms=250, speech_pad_ms=200))
    hop = SR // 100
    e = np.abs(audio[: len(audio) // hop * hop]).reshape(-1, hop).max(1) if len(audio) >= hop else np.zeros(1)
    e = np.convolve(e, np.ones(15) / 15, "same")
    out = []
    for v in voice:
        a, b = v["start"] / SR, v["end"] / SR
        if out and b - out[-1][0] <= longest and a - out[-1][1] < 0.8:
            out[-1][1] = b; continue
        while b - a > longest:
            x, y = int((a + longest * 0.45) * 100), int((a + longest) * 100)
            c = (x + int(e[x:y].argmin())) / 100
            out.append([a, c]); a = c
        out.append([a, b])
    return [(a, b) for a, b in out if b - a >= 0.25]


def time_words(wm, tok, audio, text):
    """When each word of a known text is said: Whisper only points at the sound, it writes nothing."""
    from faster_whisper.audio import pad_or_trim
    f = wm.feature_extractor(audio)
    n = min(f.shape[-1] - 1, int(len(audio) / SR * 100))
    enc = wm.encode(pad_or_trim(f))
    words, dur = text.split(), len(audio) / SR
    got = wm.find_alignment(tok, [tok.encode(" " + " ".join(words))], enc, max(n, 10))[0]
    out, i, left = [], 0, len(words[0]) if words else 0
    for g in got:       # its pieces (punctuation apart) back into our words
        size = len(g["word"].strip())
        while size and i < len(words):
            if len(out) <= i: out.append({"w": words[i], "start": float(g["start"]), "end": float(g["end"]), "p": []})
            out[i]["end"] = float(g["end"]); out[i]["p"].append(float(g["probability"]))
            take = min(size, left); size -= take; left -= take
            if left == 0:
                i += 1; left = len(words[i]) if i < len(words) else 0
    for k in range(len(out), len(words)): out.append({"w": words[k], "start": dur, "end": dur, "p": [0.0]})
    t = 0.0
    for w in out:
        w["start"] = max(t, min(w["start"], dur)); w["end"] = max(w["start"], min(w["end"], dur, w["start"] + 1.6)); t = w["start"]
    return out


def write_arabic(audio, threads, progress, cancelled):
    """Arabic (Jordanian) with English words in it. The Jordanian model hears and writes everything; mixing in
    Whisper's words made it worse: Whisper turns the dialect into formal Arabic and gets stuck on repeated lines."""
    from faster_whisper.tokenizer import Tokenizer
    part = [{"a": a, "b": b, "text": ""} for a, b in stretches(audio)]
    if not part: return []
    cut = lambda p: audio[int(p["a"] * SR): int(p["b"] * SR)]
    progress(0.03, "Loading the Jordanian model")
    size = BATCH if _jordanian(threads)[1].device.type == "cuda" else 1

    def write(todo, lo, hi):
        todo, i = sorted(todo, key=lambda p: p["b"] - p["a"]), 0      # like lengths together: little padding
        while i < len(todo):
            if cancelled(): raise RuntimeError("Cancelled")
            some = todo[i:i + size]
            while len(some) > 1 and len(some) * (some[-1]["b"] - some[-1]["a"]) > 60: some.pop()     # long ones need more room
            for p, t in zip(some, _write([cut(p) for p in some], threads)): p["text"] = " ".join(t.split())
            if size > 1 and gpu_free() < 1: _drop()      # hand back what isn't in use: Premiere draws on this card
            i += len(some)
            progress(lo + (hi - lo) * i / len(todo), f"Writing {i}/{len(todo)}")

    write(part, 0.05, 0.6)
    # far too few words for so much speech: it stopped early. Give it the same sound in shorter pieces
    again = []
    for p in list(part):
        if p["b"] - p["a"] > 4 and len(p["text"].split()) < 0.9 * (p["b"] - p["a"]):
            halves = [{"a": p["a"] + x, "b": min(p["b"], p["a"] + y), "text": ""} for x, y in stretches(cut(p), max(3.0, (p["b"] - p["a"]) / 2))]
            if len(halves) > 1: again.append((p, halves))
    if again:
        write([q for _, hs in again for q in hs], 0.6, 0.65)
        for p, hs in again:
            if sum(len(q["text"].split()) for q in hs) > len(p["text"].split()): i = part.index(p); part[i:i + 1] = hs
    progress(0.66, "Timing the words")
    wm = _whisper(threads)
    tok, out = Tokenizer(wm.hf_tokenizer, True, task="transcribe", language="ar"), []
    for n, p in enumerate(part):
        if cancelled(): raise RuntimeError("Cancelled")
        if not p["text"]:
            if p["b"] - p["a"] >= 0.6: out.append({"start": round(p["a"], 2), "end": round(p["b"], 2), "lang": "", "text": "", "words": [], "unclear": True})
            continue
        line = []
        for w in time_words(wm, tok, cut(p), p["text"]):
            w = {"w": w["w"], "start": round(p["a"] + w["start"], 2), "end": round(p["a"] + w["end"], 2)}
            if line and (w["start"] - line[-1]["end"] > 0.45 or line[-1]["w"][-1] in ".?!؟" or w["end"] - line[0]["start"] > 7):
                out.append(line); line = []
            line.append(w)
        if line: out.append(line)
        progress(0.66 + 0.32 * (n + 1) / len(part), f"Timing the words {n + 1}/{len(part)}")
    segs = []
    for x in out:
        if isinstance(x, dict): segs.append(x); continue
        text = " ".join(w["w"] for w in x)
        segs.append({"start": x[0]["start"], "end": x[-1]["end"], "text": text, "words": x, "lang": "ar" if is_arabic(text) else "en"})
    return segs


def sounds_arabic(audio, threads, big=False):
    """Whether most of the speech is Arabic: asked at up to five moments spread over it."""
    talk = stretches(audio, 28.0)
    if not talk: return False
    pick = [talk[i] for i in sorted({round(k * (len(talk) - 1) / 4) for k in range(5)})]
    wm, ar, en = _whisper(threads, big=big), 0.0, 0.0
    for a, b in pick:
        probs = dict(wm.detect_language(audio[int(a * SR): int(b * SR)])[2])
        ar += probs.get("ar", 0) * (b - a); en += (1 - probs.get("ar", 0)) * (b - a)
    return ar >= en


# ── the job ──
def transcribe(audio, lang="auto", threads=8, progress=lambda p, msg: None, cancelled=lambda: False, words_hint="", model="jordanian"):
    """audio: float32 mono 16 kHz. lang: auto | ar | en | any Whisper code.
    model: who writes the Arabic. "jordanian", or "large-v2": that Whisper does everything by itself.
    Returns segments [{start, end, lang, text, words:[{w,start,end}]}] (seconds from the audio's start)."""
    with _lock:
        _models["used"] = time.time()
        dur = max(len(audio) / SR, 0.1)
        big = model == "large-v2"
        progress(0.01, "Loading Whisper large-v2" if big else "Loading Whisper")
        if not big and models_ready()["jordanian"] and (lang == "ar" or lang == "auto" and sounds_arabic(audio, threads)):
            out = write_arabic(audio, threads, progress, cancelled)
            for s in out:
                if words_hint and s["words"]:
                    fix_names(s["words"], words_hint)
                    s["text"] = " ".join(w["w"] for w in s["words"])
            _models["used"] = time.time()
            return out
        wm = _whisper(threads, big=big)
        wl = None if lang in ("auto", "any", "", None) else lang
        if big and lang == "auto" and sounds_arabic(audio, threads, big): wl = "ar"
        opts = dict(language=wl, multilingual=wl is None, word_timestamps=True, condition_on_previous_text=False,
                    # names given beforehand make large-v2 jump over repeated lines: fix_names puts them in afterwards
                    beam_size=5 if big else 1, initial_prompt=None if big else words_hint or None,
                    # a speaker who repeats a line isn't a stuck model: don't listen six times because of it
                    temperature=[0.0, 0.2, 0.4], compression_ratio_threshold=5.0)

        def seg(s, off=0.0):
            words = [dict(w, start=round(w["start"] + off, 2), end=round(w["end"] + off, 2)) for w in tidy_words(s.words)]
            txt = " ".join(w["w"] for w in words) or s.text.strip()
            return {"start": round(s.start + off, 2), "end": round(s.end + off, 2), "text": txt, "words": words,
                    "lang": "ar" if is_arabic(txt) else (wl or ("en" if txt.isascii() else "other"))}

        use_jo = lang in ("auto", "ar") and not big
        share = 0.6 if use_jo else 0.98
        for attempt in (0, 1):
            out = []
            try:
                segs, _info = wm.transcribe(audio, vad_filter=True, **opts)
                for s in segs:
                    if cancelled(): raise RuntimeError("Cancelled")
                    out.append(seg(s))
                    progress(min(share, share * s.end / dur), f"Listening {int(100 * s.end / dur)}%")
                break
            except RuntimeError as e:
                if attempt or wm.model.device != "cuda" or str(e) == "Cancelled": raise
                print("Whisper goes on on the processor:", e, flush=True)
                segs = wm = None; _drop("whisper"); wm = _whisper(threads, cpu=True, big=big)
        _models["used"] = time.time()
        # second listen to speech it jumped over; what stays unclear is marked, so it's never cut as a pause
        stretches = []  # neighbours are heard together: scraps of a second or two make Whisper guess
        for a, b in missed_speech(audio, out):
            if stretches and a - stretches[-1][1] < 2.5 and b - stretches[-1][0] < 28 and not any(
                    stretches[-1][1] <= w["start"] < a for s in out for w in s["words"]):
                stretches[-1][1] = b
            else:
                stretches.append([a, b])
        for a, b in stretches:
            if cancelled(): raise RuntimeError("Cancelled")
            progress(share, f"Listening again at {int(a // 60)}:{int(a % 60):02d}")
            a0 = max(0.0, a - 0.1)
            part, how = audio[int(a0 * SR): int((b + 0.1) * SR)], dict(opts)
            if lang == "auto":  # Arabic + English: whichever of the two it sounds more like
                probs = dict(wm.detect_language(part)[2])
                how.update(language="ar" if probs.get("ar", 0) >= probs.get("en", 0) else "en", multilingual=False)
            again, _info = wm.transcribe(part, vad_filter=False, **how)
            out += [seg(s, a0) for s in again if s.words and s.no_speech_prob < 0.6 and s.avg_logprob > -1.0]
        for a, b in missed_speech(audio, out):
            out.append({"start": round(a, 2), "end": round(b, 2), "lang": "", "text": "", "words": [], "unclear": True})
        out.sort(key=lambda s: s["start"])
        ar = [s for s in out if s["lang"] == "ar"]
        if use_jo and ar and models_ready()["jordanian"]:
            progress(share, "Loading the Jordanian model")
            wm = segs = again = None       # nothing may hold Whisper if the card needs its room
            on_card = _jordanian(threads)[1].device.type == "cuda"
            cut = lambda s: audio[int(s["start"] * SR): int(s["end"] * SR)]
            todo = sorted((s for s in ar if len(cut(s)) >= SR * 0.3), key=lambda s: s["end"] - s["start"])
            size, i = BATCH if on_card else 1, 0       # lines of like length together: little padding
            while i < len(todo):
                if cancelled(): raise RuntimeError("Cancelled")
                some = todo[i:i + size]
                while len(some) > 1 and len(some) * (some[-1]["end"] - some[-1]["start"]) > 60: some.pop()     # long lines need more room
                for s, jt in zip(some, _write([cut(s) for s in some], threads)):
                    jt = jt.strip()
                    if jt and s["words"]:
                        s["whisper_text"] = s["text"]
                        s["words"] = merge_words(jt, s["words"])
                        s["text"] = " ".join(w["w"] for w in s["words"])
                if on_card and gpu_free() < 1: _drop()      # hand back what isn't in use: Premiere draws on this card
                i += len(some)
                progress(share + (0.98 - share) * i / len(todo), f"Writing Arabic {i}/{len(todo)}")
        for s in out:
            if words_hint and s["words"]:
                fix_names(s["words"], words_hint)
                s["text"] = " ".join(w["w"] for w in s["words"])
        _models["used"] = time.time()
        return out
