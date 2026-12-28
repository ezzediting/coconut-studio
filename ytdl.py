"""YouTube (and other sites yt-dlp knows) downloads into a chosen folder."""
import pathlib, shutil, subprocess
from paths import EXE, FFMPEG, ENGINES, NO_WINDOW


def _js():
    """yt-dlp needs a JavaScript runtime to read YouTube like a normal player does; without one
    YouTube answers 'sign in to confirm you're not a bot'. Our own deno (setup.ps1) first, else
    deno or node already on the PC."""
    own = next(ENGINES.glob("deno/deno" + EXE), None)
    if own: return {"js_runtimes": {"deno": {"path": str(own)}}}
    for name in ("deno", "node"):
        found = shutil.which(name)
        if found: return {"js_runtimes": {name: {"path": found}}}
    return {}

H264 = "bv*[vcodec^=avc1]{h}+ba[acodec^=mp4a]/b[vcodec^=avc1]{h}/bv*{h}+ba/b{h}/b"
FORMATS = {
    "best": ("MP4 for Premiere (up to 1080p)", {"format": H264.format(h="[height<=1920]"), "merge_output_format": "mp4"}),
    "4k": ("Highest quality, 4K if it has it (slower: converted for Premiere)", {"format": "bv*+ba/b", "merge_output_format": "mkv"}),
    "720": ("Small MP4 (720p)", {"format": H264.format(h="[height<=720]"), "merge_output_format": "mp4"}),
    "mp3": ("Audio only (MP3)", {"format": "ba/b", "postprocessors": [{"key": "FFmpegExtractAudio", "preferredcodec": "mp3", "preferredquality": "0"}]}),
    "wav": ("Audio only (WAV)", {"format": "ba/b", "postprocessors": [{"key": "FFmpegExtractAudio", "preferredcodec": "wav"}]}),
}


def for_premiere(path, progress, cancelled):
    """Premiere wants H.264/HEVC video with AAC/MP3/PCM sound in an MP4/MOV. Anything else (VP9, AV1, Opus) is converted."""
    from engine import media_info
    p = pathlib.Path(path)
    mi = media_info(p)
    codec = {st.get("codec_type"): st.get("codec_name") for st in reversed(mi.get("streams", []))}
    if "video" not in codec: return str(p)
    v_ok = codec["video"] in ("h264", "hevc", "prores")
    a_ok = codec.get("audio") in (None, "aac", "mp3", "pcm_s16le", "pcm_s24le")
    if v_ok and a_ok and p.suffix.lower() in (".mp4", ".mov"): return str(p)
    dur = float(mi.get("format", {}).get("duration") or 0)
    tmp = p.with_name(p.stem + ".converting.mp4")
    cmd = [str(FFMPEG), "-nostdin", "-y", "-loglevel", "error", "-progress", "pipe:1", "-i", str(p), "-map", "0:v:0", "-map", "0:a:0?"]
    cmd += ["-c:v", "copy"] if v_ok else ["-c:v", "libx264", "-preset", "veryfast", "-crf", "17", "-pix_fmt", "yuv420p"]
    cmd += ["-c:a", "copy"] if a_ok else ["-c:a", "aac", "-b:a", "256k"]
    pr = subprocess.Popen(cmd + ["-movflags", "+faststart", str(tmp)], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, creationflags=NO_WINDOW)
    for line in pr.stdout:
        if cancelled():
            pr.kill(); pr.wait(); tmp.unlink(missing_ok=True)
            raise RuntimeError("Cancelled")
        if line.startswith("out_time_us=") and dur and line[12:].strip().isdigit():
            q = min(1.0, int(line[12:]) / 1e6 / dur)
            progress(q, f"Converting for Premiere {int(q * 100)}%")
    if pr.wait() != 0 or not tmp.exists():
        tmp.unlink(missing_ok=True)
        return str(p)  # keep what we have rather than lose the download
    out = p.with_suffix(".mp4")
    p.unlink()
    tmp.replace(out)
    return str(out)


BROWSERS = ["", "chrome", "edge", "firefox", "brave", "opera"]


def _auth(browser):
    """YouTube sometimes asks to 'confirm you're not a bot'. If the person picks their browser in
    Settings, yt-dlp uses that browser's own YouTube sign-in (read on this PC, never sent anywhere else)."""
    return {"cookiesfrombrowser": (browser,)} if browser in BROWSERS[1:] else {}


def _bot_check(e):
    m = str(e)
    return "not a bot" in m or "Sign in to confirm" in m


def _cookie_problem(e):
    """That browser's sign-in can't be read. (YouTube's own refusal also mentions cookies: that one
    must not be tried again, every extra try keeps the block going.)"""
    m = str(e).lower()
    return not _bot_check(e) and any(k in m for k in ("cookie", "decrypt", "dpapi"))


def friendly(e):
    m = str(e)
    if "cookie database" in m or "decrypt" in m.lower() or "DPAPI" in m:
        return ("This browser won't share its YouTube sign-in (Chrome and Edge lock it on Windows). "
                "Sign in to YouTube in Firefox, close Firefox, then pick Firefox in Settings.")
    if _bot_check(e):
        if not _js():
            return "The helper is missing its YouTube player part (deno). Run setup.ps1 again, then try again."
        return "YouTube is blocking this PC for now (too many downloads, or a VPN). Wait a while or turn off the VPN. Last resort: Settings > YouTube sign-in."
    return m.replace("ERROR: ", "")


def info(url, browser=""):
    import yt_dlp
    o = {"quiet": True, "skip_download": True, "extract_flat": "in_playlist", "noplaylist": False, **_js()}
    try:
        with yt_dlp.YoutubeDL({**o, **_auth(browser)}) as y:
            i = y.extract_info(url, download=False)
    except Exception as e:  # noqa: BLE001
        if not (browser and _cookie_problem(e)): raise
        with yt_dlp.YoutubeDL(o) as y:
            i = y.extract_info(url, download=False)
    entries = i.get("entries")
    return {"title": i.get("title"), "duration": i.get("duration"), "uploader": i.get("uploader"),
            "thumbnail": i.get("thumbnail"), "count": len(list(entries)) if entries is not None else 1}


def download(url, folder, fmt="best", playlist=False, subs=False, progress=lambda p, msg: None, cancelled=lambda: False, browser=""):
    try:
        return _download(url, folder, fmt, playlist, subs, progress, cancelled, browser)
    except Exception as e:  # noqa: BLE001
        raise RuntimeError(friendly(e)) from None


def _download(url, folder, fmt, playlist, subs, progress, cancelled, browser):
    import yt_dlp
    folder = pathlib.Path(folder)
    folder.mkdir(parents=True, exist_ok=True)

    def hook(d):
        if cancelled():
            raise yt_dlp.utils.DownloadCancelled("Cancelled")
        if d["status"] == "downloading":
            tot = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            p = (d.get("downloaded_bytes", 0) / tot) if tot else 0
            sp = d.get("speed") or 0
            name = pathlib.Path(d.get("filename", "")).name
            progress(min(0.97, p), f"{int(p * 100)}%  {sp / 1e6:.1f} MB/s  {name}")
        elif d["status"] == "finished":
            progress(0.98, "Joining video + sound")

    opts = dict(FORMATS.get(fmt, FORMATS["best"])[1])
    opts.update({
        "outtmpl": str(folder / "%(title).150B [%(id)s].%(ext)s"),
        "ffmpeg_location": str(FFMPEG.parent) if FFMPEG else None,
        "noplaylist": not playlist,
        "progress_hooks": [hook],
        "quiet": True, "no_warnings": True, "windowsfilenames": True,
        "writesubtitles": subs, "subtitleslangs": ["ar", "en"] if subs else [],
        **_js(), **_auth(browser),
    })
    try:
        with yt_dlp.YoutubeDL(opts) as y:
            i = y.extract_info(url, download=True)
    except Exception as e:  # noqa: BLE001
        if not (browser and _cookie_problem(e)): raise
        opts.pop("cookiesfrombrowser", None)  # that browser isn't usable here: try without a sign-in
        with yt_dlp.YoutubeDL(opts) as y:
            i = y.extract_info(url, download=True)
    entries = [e for e in (i.get("entries") or [i]) if e]
    files = [r["filepath"] for e in entries for r in (e.get("requested_downloads") or []) if r.get("filepath") and pathlib.Path(r["filepath"]).exists()]
    if not files: raise RuntimeError("Nothing was downloaded from that link")
    if fmt not in ("mp3", "wav"):
        files = [for_premiere(f, progress, cancelled) for f in files]
    return {"files": files, "folder": str(folder)}
