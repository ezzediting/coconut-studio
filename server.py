"""Coconut Studio helper: a small local server (http://127.0.0.1:47811) for the Premiere panel
and its own web page. Subtitles, rough cuts and downloads - all on this PC, free.

Only this PC can reach it (127.0.0.1). Websites can't call it either: every API call needs the
X-Coconut header, and browsers only send that header from the helper's own page."""
import hashlib, json, os, pathlib, queue, subprocess, sys, threading, time, traceback, uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from paths import MAC, HERE, CACHE, load_config, save_config  # noqa: E402
import updater  # noqa: E402

VERSION = "1.15.2"
PORT = int(os.environ.get("COCONUT_STUDIO_PORT", "47811"))
ALLOWED_ORIGINS = {f"http://127.0.0.1:{PORT}", f"http://localhost:{PORT}"} | ({os.environ["COCONUT_DEV_ORIGIN"]} if os.environ.get("COCONUT_DEV_ORIGIN") else set())
WEB = HERE / "web"

cfg = load_config()
cfg.setdefault("downloadDir", str(pathlib.Path.home() / "Downloads" / "Coconut"))
cfg.setdefault("threads", 8)
cfg.setdefault("ytBrowser", "firefox")

def CFG_PUBLIC():
    return {"downloadDir": cfg["downloadDir"], "threads": cfg["threads"], "ytBrowser": cfg["ytBrowser"]}


# ── jobs ──
JOBS = {}
QUEUES = {"heavy": queue.Queue(), "dl": queue.Queue(), "sound": queue.Queue()}


def new_job(kind, title, fn, lane):
    j = {"id": uuid.uuid4().hex[:10], "kind": kind, "title": title, "status": "queued", "progress": 0.0,
         "msg": "Waiting", "result": None, "error": None, "created": time.time(), "cancel": False}
    JOBS[j["id"]] = j
    QUEUES[lane].put((j, fn))
    return j


def public(j, full=False):
    d = {k: v for k, v in j.items() if k not in ("cancel", "result")}
    if full or j["kind"] != "transcribe":
        d["result"] = j["result"]
    else:
        d["hasResult"] = j["result"] is not None
    return d


def worker(lane):
    while True:
        j, fn = QUEUES[lane].get()
        if j["cancel"]:
            j.update(status="cancelled", msg="Cancelled"); continue
        j.update(status="running", msg="Starting")
        try:
            def progress(p, msg):
                j["progress"], j["msg"] = round(float(p), 3), msg
            j["result"] = fn(progress, lambda: j["cancel"])
            j.update(status="done", progress=1.0, msg="Done", ended=time.time())
        except Exception as e:  # noqa: BLE001
            j.update(status="cancelled" if j["cancel"] else "error", error=str(e) or e.__class__.__name__, ended=time.time(),
                     msg="Cancelled" if j["cancel"] else "Failed")
            traceback.print_exc()


def busy():
    return any(j["status"] in ("queued", "running") for j in JOBS.values())


def idle_sweeper():
    from engine import free_if_idle
    while True:
        time.sleep(60)
        try:
            free_if_idle(10)
            # in the background all day: once it has worked, start afresh so nothing stays behind in memory or on the card
            quiet = not busy() and time.time() - max([j.get("ended", 0) for j in JOBS.values()], default=time.time()) > 1200
            if os.environ.get("COCONUT_BACKGROUND") and "torch" in sys.modules and quiet: os._exit(0)
        except Exception:  # noqa: BLE001
            pass


# ── actions ──
def transcript_job(body):
    """(name, run) for a transcription: with its saved results."""
    from engine import load_item, models_ready, transcribe
    items = body.get("items") or [{"path": body["file"], "srcIn": 0, "srcOut": None, "seqStart": 0}]
    lang, hint = body.get("lang") or "auto", body.get("hint") or ""
    model = "large-v2" if body.get("model") == "large-v2" else "jordanian"
    for it in items:
        if not pathlib.Path(it["path"]).exists():
            raise FileNotFoundError(f"Can't find {it['path']}")

    tracks = {it.get("track", 0) for it in items}
    end_of = lambda it: float(it["seqEnd"]) if it.get("seqEnd") is not None else float(it.get("seqStart") or 0) + (it["srcOut"] - it["srcIn"])
    ver = f"{lang}|{hint}|v6|{models_ready()['jordanian']}"  # a transcript made without the Arabic model isn't reused once it's there
    if model != "jordanian": ver += "|" + model

    def run_mix(progress, cancelled):
        """Several clips or audio tracks: put them on the sequence timeline and listen once. Two mics recording
        the same person don't give every line twice, and a sequence of many short clips is as quick as one long clip."""
        import numpy as np
        from engine import SR
        t0 = min(float(it.get("seqStart") or 0) for it in items)
        t1 = max(end_of(it) for it in items)
        sig = "|".join(f"{it['path']}:{pathlib.Path(it['path']).stat().st_mtime}:{it['srcIn']}:{it['srcOut']}:{it.get('seqStart')}:{it.get('seqEnd')}" for it in items)
        cf = CACHE / ("m-" + hashlib.sha1(f"{sig}|{ver}".encode()).hexdigest() + ".json")
        if cf.exists():
            part = json.loads(cf.read_text(encoding="utf-8"))
        else:
            mix = np.zeros(int((t1 - t0) * SR) + SR, dtype=np.float32)
            cover = np.zeros(len(mix), dtype=np.float32)
            for n, it in enumerate(items):
                if cancelled(): raise RuntimeError("Cancelled")
                progress(0.05 * n / len(items), f"Reading sound {n + 1}/{len(items)}")
                a = load_item(it)
                at = int((float(it.get("seqStart") or 0) - t0) * SR)
                a = a[: len(mix) - at]
                mix[at:at + len(a)] += a
                cover[at:at + len(a)] += 1
            # average where tracks overlap: same loudness as one track, never doubled or halved
            mix /= np.maximum(cover, 1)
            peak = float(np.abs(mix).max() or 1)
            if peak > 1: mix /= peak
            part = transcribe(mix, lang, cfg["threads"], progress=lambda q, m: progress(0.05 + 0.95 * q, m),
                              cancelled=cancelled, words_hint=hint, model=model)
            cf.write_text(json.dumps(part, ensure_ascii=False), encoding="utf-8")
        segs = [dict(s, start=round(s["start"] + t0, 2), end=round(s["end"] + t0, 2),
                     words=[dict(w, start=round(w["start"] + t0, 2), end=round(w["end"] + t0, 2)) for w in s["words"]]) for s in part]
        return {"segments": segs, "items": items, "lang": lang, "model": model}

    def saved(it):
        p, a, b = pathlib.Path(it["path"]), float(it.get("srcIn") or 0), it.get("srcOut")
        key = hashlib.sha1(f"{p}|{p.stat().st_mtime}|{a}|{b}|{round(end_of(it) - float(it.get('seqStart') or 0), 2) if b is not None else ''}|{ver}".encode()).hexdigest()
        return CACHE / f"t-{key}.json"

    def run(progress, cancelled):
        if len(tracks) > 1 or len(items) > 1 and not all(saved(it).exists() for it in items): return run_mix(progress, cancelled)
        segs, total = [], sum(max(0.1, (it.get("srcOut") or 0) - (it.get("srcIn") or 0)) for it in items) or 1
        done = 0.0
        for n, it in enumerate(items):
            p = pathlib.Path(it["path"])
            a, b = float(it.get("srcIn") or 0), it.get("srcOut")
            cf = saved(it)
            span = max(0.1, (b or 0) - a)
            if cf.exists():
                part = json.loads(cf.read_text(encoding="utf-8"))
            else:
                progress(done / total, f"Reading sound {n + 1}/{len(items)}")
                audio = load_item(it)
                part = transcribe(audio, lang, cfg["threads"],
                                  progress=lambda q, m: progress((done + q * span) / total, f"{m} (clip {n + 1}/{len(items)})" if len(items) > 1 else m),
                                  cancelled=cancelled, words_hint=hint, model=model)
                cf.write_text(json.dumps(part, ensure_ascii=False), encoding="utf-8")
            off = float(it.get("seqStart") or 0)
            for s in part:
                s2 = dict(s, start=round(s["start"] + off, 2), end=round(s["end"] + off, 2), clip=n,
                          words=[dict(w, start=round(w["start"] + off, 2), end=round(w["end"] + off, 2)) for w in s["words"]])
                segs.append(s2)
            done += span
        segs.sort(key=lambda s: s["start"])
        return {"segments": segs, "items": items, "lang": lang, "model": model}

    name = (f"{len(tracks)} audio tracks" if len(tracks) > 1 else pathlib.Path(items[0]["path"]).name + (f" +{len(items) - 1}" if len(items) > 1 else ""))
    return name, run


def do_transcribe(body):
    name, listen = transcript_job(body)

    def run(progress, cancelled):
        """Listening, then numbers as digits, then where the sentences end."""
        import phrases
        from digits import to_digits
        from engine import make_room
        smart = phrases.ready() and (body.get("lang") or "auto") in ("auto", "ar")
        share = 0.6 if smart else 1.0
        r = listen(lambda p, m: progress(p * share, m), cancelled)
        to_digits(r["segments"])
        if smart and any(s.get("lang") == "ar" for s in r["segments"]):
            try:
                make_room()
                phrases.mark(r["segments"], lambda p, m: progress(share + (1 - share) * p, m), cancelled)
            except Exception as e:      # the subtitles still come out, split by pauses
                if cancelled(): raise
                print("Sentences not read:", e, flush=True)
        return r

    return new_job("transcribe", name, run, "heavy")


def out_path(folder, name, ext):
    folder = pathlib.Path(folder or cfg["downloadDir"])
    folder.mkdir(parents=True, exist_ok=True)
    safe = "".join(c for c in (name or "subtitles") if c not in '<>:"/\\|?*').strip() or "subtitles"
    return folder / f"{safe}.{ext}"


def do_subs(body):
    import subs
    segs = body["segments"]
    cues = subs.build_cues(segs, max_chars=int(body.get("maxChars") or 42), max_words=max(0, int(body.get("maxWords") or 0)), one_word=bool(body.get("oneWord")),
                           offset=float(body.get("offset") or 0))
    fmt = body.get("format") or "srt"
    text = subs.srt(cues) if fmt == "srt" else subs.vtt(cues) if fmt == "vtt" else subs.plain(segs)
    if body.get("preview"):
        return {"text": text, "cues": len(cues)}
    p = first = out_path(body.get("outDir"), body.get("name"), "txt" if fmt == "txt" else fmt)
    n = 1
    while p.exists():       # never the same name twice: Premiere remembers a file by its path and would show the older one
        n += 1; p = first.with_name(f"{first.stem} {n}{first.suffix}")
    p.write_text(text, encoding="utf-8-sig")
    return {"path": str(p), "cues": len(cues)}


def do_cuts(body):
    import cuts
    o = body.get("options") or {}
    found = cuts.find(body["segments"], min_silence=float(o.get("minSilence", 0.7)), pad_before=float(o.get("padBefore", 0.12)),
                      pad_after=float(o.get("padAfter", 0.15)), fillers=o.get("fillers", True), soft=o.get("soft") or [],
                      retakes=o.get("retakes", True), total=body.get("total"))
    return {"cuts": found}


def do_silences(body):
    """Jump cuts from the sound level of the chosen tracks. Its own lane: never waits for a transcription."""
    import silence
    items = body.get("items") or []
    if not items: raise ValueError("No clips to listen to")
    opts = body.get("options") or {}
    return new_job("silences", "Silences", lambda p, c: silence.run(items, opts, p, c), "sound")


def do_roughcut(body):
    """body.video / body.audio: every track of the sequence. body.items (one track) still works."""
    import cuts
    from engine import media_info
    cl = body["cuts"]
    video, audio = body.get("video"), body.get("audio")
    if video is None and audio is None: video, audio = [body["items"]], [body["items"]]
    clips = [it for t in (video or []) + (audio or []) for it in t]
    if not clips: raise ValueError("No clips to cut")
    info = {}
    for path in {it["path"] for it in clips}:
        i = info[path] = {"video": False, "channels": 0}
        try:
            for st in media_info(path).get("streams", []):
                if st.get("codec_type") == "video" and not (st.get("disposition") or {}).get("attached_pic"):
                    x, y = (st.get("r_frame_rate") or "0/0").split("/")
                    i.update(video=True, width=st.get("width"), height=st.get("height"), fps=float(x) / float(y) if float(y) else None)
                elif st.get("codec_type") == "audio":
                    i["channels"] += int(st.get("channels") or 1)
        except Exception:  # noqa: BLE001 - unreadable by ffprobe: let Premiere decide
            i["video"] = True
    video = [[it for it in t if info[it["path"]]["video"]] for t in video or []]
    main = next((info[it["path"]] for t in video for it in t if info[it["path"]].get("fps")), {})
    fps = float(body.get("fps") or main.get("fps") or 25)
    total = float(body.get("total") or max(it.get("seqEnd") or it["seqStart"] + it["srcOut"] - it["srcIn"] for it in clips))
    keeps = cuts.keep_ranges(total, cl)
    name = body.get("name") or "Rough cut"
    plan = {}
    xml = cuts.fcp_xml(name, video, audio or [], keeps, fps, int(body.get("width") or main.get("width") or 1920),
                       int(body.get("height") or main.get("height") or 1080), info, body.get("par"), plan)
    kept = sum(b - a for a, b in keeps)
    done = {"kept": round(kept, 1), "removed": round(total - kept, 1), "pieces": len(keeps)}
    if body.get("planOnly"):      # the panel makes the sequence itself
        return dict(done, plan=dict(plan, media={p: {"video": i["video"], "channels": i["channels"]} for p, i in info.items()}))
    p = out_path(body.get("outDir") or str(pathlib.Path(clips[0]["path"]).parent), name, "xml")
    p.write_text(xml, encoding="utf-8")
    return dict(done, path=str(p))


def do_panel_log(body):
    """What the panel met inside Premiere, for finding out why something didn't work. Stays on this computer."""
    f = CACHE.parent / "panel-log.txt"
    old = f.read_text(encoding="utf-8")[-200_000:] if f.exists() else ""
    f.write_text(old + time.strftime("%Y-%m-%d %H:%M:%S ") + json.dumps(body, ensure_ascii=False) + "\n", encoding="utf-8")
    return {"ok": True}


def do_state(body):
    """The panel's work on a sequence (transcript with fixes, ticked cuts), so closing Premiere loses nothing."""
    f = CACHE / ("s-" + hashlib.sha1(str(body["key"]).encode()).hexdigest() + ".json")
    if "data" not in body:
        return {"data": json.loads(f.read_text(encoding="utf-8")) if f.exists() else None}
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(body["data"], ensure_ascii=False), encoding="utf-8")
    tmp.replace(f)
    return {"ok": True}


def do_yt(body):
    import ytdl
    url = (body.get("url") or "").strip()
    if not url.startswith(("http://", "https://")):
        raise ValueError("Paste a full link (https://...)")
    folder = body.get("folder") or cfg["downloadDir"]
    fmt = body.get("fmt") or "best"
    return new_job("download", body.get("title") or url, lambda p, c: ytdl.download(url, folder, fmt, bool(body.get("playlist")),
                                                                               bool(body.get("subs")), p, c, cfg["ytBrowser"]), "dl")


def pick_folder(start):
    """The computer's own 'choose a folder' window, so nobody has to type a path."""
    if MAC:
        ask = ('on run argv\ntell application "System Events"\nactivate\n'
               'return POSIX path of (choose folder with prompt "Where should Coconut Studio save downloads?")\nend tell\nend run')
        return subprocess.run(["/usr/bin/osascript", "-e", ask], capture_output=True).stdout.decode("utf-8", "replace").strip()
    ps = ("Add-Type -AssemblyName System.Windows.Forms; $d = New-Object System.Windows.Forms.FolderBrowserDialog; "
          "$d.Description = 'Where should Coconut Studio save downloads?'; $d.ShowNewFolderButton = $true; "
          f"$d.SelectedPath = '{str(start).replace(chr(39), chr(39) * 2)}'; "
          "$f = New-Object System.Windows.Forms.Form -Property @{TopMost=$true}; "
          "if ($d.ShowDialog($f) -eq 'OK') { [Console]::OutputEncoding = [Text.Encoding]::UTF8; $d.SelectedPath }")
    r = subprocess.run(["powershell", "-NoProfile", "-STA", "-Command", ps], capture_output=True, creationflags=0x08000000)
    return r.stdout.decode("utf-8", "replace").strip()


def open_path(body):
    p = pathlib.Path(body["path"])
    target = p if p.is_dir() else p.parent
    if not target.exists():
        raise FileNotFoundError(str(target))
    if MAC: subprocess.Popen(["/usr/bin/open", "-R", str(p)] if p.is_file() and body.get("select") else ["/usr/bin/open", str(target)])
    elif p.is_file() and body.get("select"):
        subprocess.Popen(["explorer", "/select,", str(p)])
    else:
        os.startfile(str(target))  # noqa: S606 - opens a folder in Explorer
    return {"ok": True}


# ── http ──
class H(BaseHTTPRequestHandler):
    server_version = "CoconutStudio/" + VERSION

    def log_message(self, fmt, *args):
        pass

    def _origin_ok(self):
        o = self.headers.get("Origin")
        return not o or o in ALLOWED_ORIGINS or not o.startswith(("http://", "https://"))

    def _send(self, code, data, ctype="application/json"):
        body = data if isinstance(data, bytes) else json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype + ("; charset=utf-8" if "json" in ctype or "html" in ctype else ""))
        self.send_header("Content-Length", str(len(body)))
        o = self.headers.get("Origin")
        if o in ALLOWED_ORIGINS:
            self.send_header("Access-Control-Allow-Origin", o)
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self):
        if self.headers.get("Origin") not in ALLOWED_ORIGINS:
            return self._send(403, {"error": "Not allowed"})
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", self.headers["Origin"])
        self.send_header("Access-Control-Allow-Methods", "GET, POST")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Coconut")
        self.end_headers()

    def _api_ok(self):
        host = (self.headers.get("Host") or "").split(":")[0]  # a website can point its own name at this PC
        if host not in ("127.0.0.1", "localhost") or not self._origin_ok() or self.headers.get("X-Coconut") != "studio":
            self._send(403, {"error": "Not allowed"}); return False
        return True

    def do_GET(self):
        u = urlparse(self.path)
        if not u.path.startswith("/api/"):
            f = (WEB / (u.path.strip("/") or "index.html")).resolve()
            if WEB.resolve() not in f.parents or not f.is_file():
                return self._send(404, {"error": "Not found"})
            ct = {".html": "text/html", ".js": "text/javascript", ".css": "text/css", ".png": "image/png", ".svg": "image/svg+xml"}.get(f.suffix, "application/octet-stream")
            return self._send(200, f.read_bytes(), ct)
        if not self._api_ok(): return
        try:
            if u.path == "/api/health":
                from engine import large_v2_ready, models_ready
                return self._send(200, {"ok": True, "version": VERSION, "models": models_ready(), "largeV2": large_v2_ready(), "update": updater.ready(),
                                        "config": CFG_PUBLIC()})
            if u.path == "/api/jobs":
                js = sorted(JOBS.values(), key=lambda j: -j["created"])[:50]
                return self._send(200, {"jobs": [public(j) for j in js]})
            if u.path.startswith("/api/jobs/"):
                j = JOBS.get(u.path.split("/")[3])
                return self._send(200, public(j, full=True)) if j else self._send(404, {"error": "No such job"})
            if u.path == "/api/yt/formats":
                import ytdl
                return self._send(200, {"formats": [{"id": k, "label": v[0]} for k, v in ytdl.FORMATS.items()]})
            return self._send(404, {"error": "Not found"})
        except Exception as e:  # noqa: BLE001
            return self._send(500, {"error": str(e)})

    def do_POST(self):
        u = urlparse(self.path)
        if not self._api_ok(): return
        try:
            n = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(n) or b"{}") if n else {}
            p = u.path
            if p == "/api/transcribe": return self._send(200, public(do_transcribe(body)))
            if p == "/api/subs": return self._send(200, do_subs(body))
            if p == "/api/cuts": return self._send(200, do_cuts(body))
            if p == "/api/silences": return self._send(200, public(do_silences(body)))
            if p == "/api/roughcut": return self._send(200, do_roughcut(body))
            if p == "/api/state": return self._send(200, do_state(body))
            if p == "/api/restart":      # background.pyw starts it again at once
                if not os.environ.get("COCONUT_BACKGROUND"): raise RuntimeError("Close the helper's window and open it again")
                if busy(): raise RuntimeError("The helper is still working: try again when it's done")
                self._send(200, {"ok": True}); threading.Timer(0.3, lambda: os._exit(0)).start(); return
            if p == "/api/panel-log": return self._send(200, do_panel_log(body))
            if p == "/api/yt/info":
                import ytdl
                try:
                    return self._send(200, ytdl.info(body["url"], cfg["ytBrowser"]))
                except Exception as e:  # noqa: BLE001
                    return self._send(400, {"error": ytdl.friendly(e)})
            if p == "/api/yt/download": return self._send(200, public(do_yt(body)))
            if p == "/api/open": return self._send(200, open_path(body))
            if p == "/api/config":
                if body.get("pick"):
                    picked = pick_folder(cfg["downloadDir"])
                    if not picked: return self._send(200, {"config": CFG_PUBLIC(), "picked": False})
                    body["downloadDir"] = picked
                if body.get("downloadDir"):
                    pathlib.Path(body["downloadDir"]).mkdir(parents=True, exist_ok=True)
                    cfg["downloadDir"] = body["downloadDir"]
                if body.get("threads"): cfg["threads"] = max(1, min(32, int(body["threads"])))
                if "ytBrowser" in body:
                    import ytdl
                    if body["ytBrowser"] in ytdl.BROWSERS: cfg["ytBrowser"] = body["ytBrowser"]
                save_config({**load_config(), **{k: cfg[k] for k in ("downloadDir", "threads", "ytBrowser")}})
                return self._send(200, {"ok": True, "config": CFG_PUBLIC()})
            if p.startswith("/api/jobs/") and p.endswith("/cancel"):
                j = JOBS.get(p.split("/")[3])
                if j: j["cancel"] = True
                return self._send(200, {"ok": bool(j)})
            return self._send(404, {"error": "Not found"})
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            return self._send(400, {"error": str(e)})


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):
        # a browser tab closing mid-reply isn't a problem worth a wall of red text
        if isinstance(sys.exc_info()[1], (ConnectionAbortedError, ConnectionResetError, BrokenPipeError)): return
        super().handle_error(request, client_address)


def main():
    for lane in QUEUES:
        threading.Thread(target=worker, args=(lane,), daemon=True).start()
    threading.Thread(target=idle_sweeper, daemon=True).start()
    srv = Server(("127.0.0.1", PORT), H)
    print(f"Coconut Studio helper {VERSION} on http://127.0.0.1:{PORT}  (close this window to stop)", flush=True)
    if "--open" in sys.argv:
        import webbrowser
        webbrowser.open(f"http://127.0.0.1:{PORT}")
    srv.serve_forever()


if __name__ == "__main__":
    main()
