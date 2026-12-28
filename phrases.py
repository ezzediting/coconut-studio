"""Where the sentences and phrases of a transcript end, so a subtitle never holds words that belong to the next one.
Gemma 4 reads the text on this PC (llama.cpp); nothing is sent anywhere. It only tells where to break: the words stay as
they were heard. Without its files in engines/gemma the lines are split by pauses and small words alone (subs.py)."""
import concurrent.futures, difflib, hashlib, json, os, re, secrets, socket, subprocess, time, urllib.error, urllib.request

from paths import CACHE, ENGINES, MAC, mac_memory

DIR = ENGINES / "gemma"
MODEL = DIR / "gemma-4-12b-it-qat-q4_0.gguf"
EXE = next((p for p in DIR.glob("llama/**/llama-server") if p.is_file()), DIR / "llama" / "llama-server") if MAC else DIR / "llama" / "llama-server.exe"
PART, SLOTS, LAYERS, AFTER = 45, 14, 49, 8     # words read at once, parts read side by side, layers of the model, words shown after a part so its end is judged too

ASK = """This is part of the transcript of a Jordanian Arabic video, without punctuation. Prepare it for subtitles: write the same words again, one phrase per line.
- A phrase is 2 to 5 words that belong together in meaning and sound right read alone.
- Never separate: a number and what it counts, a date, a first and last name, a noun and its adjective, "ال" or "في/من/على" and the next word, "اللي/انه" and what follows, a verb and its short object.
- Put "." at the end of the line where a sentence or idea ends. Words of the next sentence never stay on the line of the one before.
Write only the lines.
Example: هلا بيوم 5 أيار طلع محمد صلاح وحكى انه رح يعتزل كرة القدم الناس انصدمت
هلا بيوم 5 أيار
طلع محمد صلاح
وحكى انه رح يعتزل
كرة القدم.
الناس انصدمت.

Transcript:
"""


def _with_us(p):
    """Windows closes Gemma together with the helper, however the helper ends."""
    if os.name != "nt": return None
    import ctypes
    from ctypes import wintypes as w
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateJobObjectW.restype = w.HANDLE; k.CreateJobObjectW.argtypes = [w.LPVOID, w.LPCWSTR]
    k.SetInformationJobObject.argtypes = [w.HANDLE, ctypes.c_int, w.LPVOID, w.DWORD]
    k.AssignProcessToJobObject.argtypes = [w.HANDLE, w.HANDLE]; k.CloseHandle.argtypes = [w.HANDLE]
    info = (ctypes.c_ubyte * (144 if ctypes.sizeof(ctypes.c_void_p) == 8 else 112))()
    ctypes.c_uint32.from_buffer(info, 16).value = 0x2000     # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    job = k.CreateJobObjectW(None, None)
    if job and k.SetInformationJobObject(job, 9, info, len(info)) and k.AssignProcessToJobObject(job, int(p._handle)): return lambda: k.CloseHandle(job)
    if job: k.CloseHandle(job)
    return None


def ready():
    return MODEL.exists() and EXE.exists()


def _layers():
    """How many of the model's layers fit on the card beside Premiere. Asking for more makes everything slower."""
    if MAC: return LAYERS if mac_memory() >= 23 else 0      # one memory for everything: 24 GB or more
    try:
        r = subprocess.run(["nvidia-smi", "--query-gpu=memory.total,memory.used", "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=10,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        total, used = (int(x) for x in r.stdout.splitlines()[0].split(","))
        return max(0, min(LAYERS, (total - used - 2600) // 150))
    except Exception: return 0


class Server:
    def __init__(self, layers, slots): self.layers, self.slots = layers, slots

    def __enter__(self):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0)); self.port = s.getsockname()[1]
        self.key = secrets.token_hex(16)
        self.p = subprocess.Popen([str(EXE), "-m", str(MODEL), "--host", "127.0.0.1", "--port", str(self.port), "-c", str(self.slots * 768), "-np", str(self.slots),
                                   "-ngl", str(self.layers), "--fit", "off", "-t", str(max(2, min(8, (os.cpu_count() or 8) // 2))), "--jinja"],
                                  env=dict(os.environ, LLAMA_API_KEY=self.key), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                  creationflags=getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0))
        self.job = _with_us(self.p)
        return self

    def __exit__(self, *_):
        self.p.kill(); self.p.wait()
        if self.job: self.job()

    def call(self, path, body=None, timeout=300):
        r = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", data=json.dumps(body).encode() if body else None,
                                   headers={"Content-Type": "application/json", "Authorization": "Bearer " + self.key})
        return json.loads(urllib.request.urlopen(r, timeout=timeout).read())

    def wait(self, cancelled):
        t = time.time()
        while True:
            if cancelled(): raise RuntimeError("Cancelled")
            if self.p.poll() is not None: raise RuntimeError("Gemma couldn't start")
            if time.time() - t > 120: raise RuntimeError("Gemma took too long to load")
            try: self.call("/health", timeout=3); return
            except (OSError, urllib.error.URLError): time.sleep(0.3)

    def ask(self, words):
        r = self.call("/v1/chat/completions", {"messages": [{"role": "user", "content": ASK + " ".join(words)}], "temperature": 0,
                                               "max_tokens": 60 + 5 * len(words), "chat_template_kwargs": {"enable_thinking": False}})
        return r["choices"][0]["message"]["content"]


_bare = lambda w: re.sub(r"[^\w%]", "", w).lower()


def _parts(words):
    """Stretches of about PART words, parted at the longest pause near there."""
    out, i = [], 0
    while len(words) - i > PART * 1.4:
        near = range(i + int(PART * 0.7), i + int(PART * 1.3))
        k = max(near, key=lambda k: words[k]["start"] - words[k - 1]["end"])
        out.append((i, k)); i = k
    out.append((i, len(words)))
    return out


def _read(answer, words):
    """The answer laid over the words: for each 0 = goes on, 1 = a phrase ends, 2 = a sentence ends, None = not known."""
    said, ends = [], []
    for line in answer.splitlines():
        ws = [w for w in line.split() if _bare(w)]
        if not ws: continue
        said += [_bare(w) for w in ws]
        ends += [0] * (len(ws) - 1) + [2 if re.search(r"[.!?؟]$", line.strip()) else 1]
    out = [None] * len(words)
    for a, b, n in difflib.SequenceMatcher(None, [_bare(w) for w in words], said, autojunk=False).get_matching_blocks():
        for k in range(n): out[a + k] = ends[b + k]
    out[-1] = None      # the part stops here, the sentence may not
    return out


def _ask_all(srv, words, parts, found, progress, cancelled):
    pool = concurrent.futures.ThreadPoolExecutor(SLOTS)
    try:
        todo, done = {pool.submit(srv.ask, [w["w"] for w in words[a:b + AFTER]]): (a, b) for a, b in parts}, 0
        while todo:
            if cancelled(): raise RuntimeError("Cancelled")
            for q in concurrent.futures.wait(todo, timeout=0.3, return_when=concurrent.futures.FIRST_COMPLETED).done:
                a, b = todo.pop(q); found[a:b] = _read(q.result(), [w["w"] for w in words[a:b + AFTER]])[:b - a]
                done += 1; progress(0.1 + 0.9 * done / len(parts), f"Reading the sentences {done}/{len(parts)}")
    finally: srv.p.kill(); pool.shutdown(wait=True, cancel_futures=True)


def mark(segments, progress=lambda p, m: None, cancelled=lambda: False):
    """Puts "b" on the words of the segments: 0, 1 or 2 as in _read."""
    words = sorted((w for s in segments for w in s.get("words") or [] if w.get("w")), key=lambda w: w["start"])
    if len(words) < 3 or not ready(): return
    f = CACHE / ("p-" + hashlib.sha1(json.dumps(["3", ASK, [[w["w"], w["start"]] for w in words]]).encode()).hexdigest() + ".json")
    if f.exists(): found = json.loads(f.read_text(encoding="utf-8"))
    else:
        parts, found = _parts(words), [None] * len(words)
        progress(0, "Reading the sentences")
        layers = _layers()
        if layers < 8: raise RuntimeError("no room on the graphics card")      # it would take minutes
        for n in (layers, layers * 2 // 3, layers // 3):       # the card filled up meanwhile: ask for less
            srv = Server(n, min(SLOTS, len(parts)))
            with srv:
                try: srv.wait(cancelled)
                except RuntimeError as e:
                    if cancelled() or n == layers // 3: raise
                    print("Gemma again with fewer layers:", e, flush=True); continue
                _ask_all(srv, words, parts, found, progress, cancelled)
            break
        f.write_text(json.dumps(found), encoding="utf-8")
    for w, b in zip(words, found):
        if b is not None: w["b"] = b
