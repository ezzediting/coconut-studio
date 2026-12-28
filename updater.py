"""Updates from the owner's GitHub releases (channel.json names the repository). background.pyw calls check() now and then:
a newer version is downloaded and kept aside, and apply() puts it in place once Premiere is closed. Only a version signed
with the owner's key is accepted, and one whose helper doesn't start is taken back."""
import base64, hashlib, json, os, pathlib, re, shutil, socket, subprocess, sys, time, urllib.request, zipfile

HERE = pathlib.Path(__file__).resolve().parent
DIR = HERE / "update"
NEW, OLD, STATE = DIR / "new", DIR / "previous", DIR / "state.json"
PANEL_ID = "com.oteam.studio"
WINDOWS = os.name == "nt"
NO_WINDOW = 0x08000000 if WINDOWS else 0
PYTHON = str(pathlib.Path(sys.executable).with_name("python.exe")) if WINDOWS else sys.executable      # without a window, but with its messages


def read(path, default=None):
    try: return json.loads(pathlib.Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError): return default


def version_of(folder):
    return re.search(r'^VERSION = "([\d.]+)"', (pathlib.Path(folder) / "server.py").read_text(encoding="utf-8"), re.M).group(1)


def num(v): return tuple(int(x) for x in str(v).split("."))


def state(): return read(STATE, {}) or {}


def save(**kw):
    DIR.mkdir(exist_ok=True)
    tmp = STATE.with_suffix(".tmp"); tmp.write_text(json.dumps({**state(), **kw}), encoding="utf-8"); tmp.replace(STATE)


def signed(data, sig, key):
    """RSA PKCS#1 v1.5 with SHA-256; key = {"n": hex, "e": int}."""
    n = int(key["n"], 16); size = (n.bit_length() + 7) // 8
    if len(sig) != size: return False
    want = bytes.fromhex("3031300d060960864801650304020105000420") + hashlib.sha256(data).digest()
    return pow(int.from_bytes(sig, "big"), int(key["e"]), n).to_bytes(size, "big") == b"\x00\x01" + b"\xff" * (size - len(want) - 3) + b"\x00" + want


def check():
    """Downloads a newer version if there is one. Returns its number when it's ready to be put in place."""
    ch = read(HERE / "channel.json", {}) or {}
    base = os.environ.get("COCONUT_UPDATE_URL") or (f"https://github.com/{ch['repo']}/releases/latest/download/" if ch.get("repo") else "")
    if not base or not ch.get("key"): return None
    get = lambda name: urllib.request.urlopen(urllib.request.Request(base + name, headers={"User-Agent": "CoconutStudio"}), timeout=60)
    raw = get("update.json").read(100_000)
    if not signed(raw, base64.b64decode(get("update.json.sig").read(10_000)), ch["key"]): raise RuntimeError("the update isn't signed with the owner's key")
    info = json.loads(raw); v = info["version"]
    if num(v) <= num(version_of(HERE)) or v == state().get("bad"): return None
    if state().get("ready") == v and NEW.exists(): return v
    data = get("coconut-studio.zip").read(200_000_000)
    if hashlib.sha256(data).hexdigest() != info["sha256"]: raise RuntimeError("the update didn't arrive whole")
    DIR.mkdir(exist_ok=True); save(ready=None)
    shutil.rmtree(NEW, ignore_errors=True)
    z = DIR / "new.zip"; z.write_bytes(data)
    with zipfile.ZipFile(z) as f: f.extractall(NEW)
    z.unlink()
    if version_of(NEW) != v: raise RuntimeError("the update holds another version than it says")
    save(ready=v)
    return v


def ready():
    v = state().get("ready")
    return v if v and NEW.exists() else None


def panel_dir():
    """Where Premiere has the panel installed (its folder keeps the number of the version that was installed first)."""
    home = pathlib.Path(os.environ["APPDATA"]) if WINDOWS else pathlib.Path.home() / "Library" / "Application Support"
    root = pathlib.Path(os.environ.get("COCONUT_UXP") or home / "Adobe" / "UXP")
    for p in (read(root / "PluginsInfo" / "v1" / "premierepro.json", {}) or {}).get("plugins", []):
        d = pathlib.Path(p.get("path", "").replace("$localPlugins", str(root / "Plugins")).replace("\\", "/"))
        if p.get("pluginId") == PANEL_ID and (d / "manifest.json").exists(): return d
    return next(iter(sorted((root / "Plugins" / "External").glob(PANEL_ID + "_*"), reverse=True)), None)


def python(*args, timeout=None, env=None):
    return subprocess.run([PYTHON, "-I", *map(str, args)], timeout=timeout, env=env, creationflags=NO_WINDOW, stdin=subprocess.DEVNULL,
                          capture_output=True, text=True, encoding="utf-8", errors="replace")


def must(r, what):
    if r.returncode: raise RuntimeError(f"{what}: {(r.stderr or r.stdout)[-600:]}")


def starts(v):
    """Does the helper of version v start? Tried on a port of its own."""
    with socket.socket() as s: s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]
    p = subprocess.Popen([PYTHON, "-I", str(HERE / "server.py")], cwd=str(HERE), env=dict(os.environ, COCONUT_STUDIO_PORT=str(port)),
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=NO_WINDOW)
    try:
        for _ in range(120):
            if p.poll() is not None: return False
            try:
                r = urllib.request.Request(f"http://127.0.0.1:{port}/api/health", headers={"X-Coconut": "studio"})
                return json.loads(urllib.request.urlopen(r, timeout=20).read())["version"] == v
            except (OSError, ValueError, KeyError): time.sleep(0.5)
        return False
    finally:
        if WINDOWS: subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)], capture_output=True, creationflags=NO_WINDOW)
        elif p.poll() is None: p.kill()
        p.wait(10)


def apply():
    """Puts the downloaded version in place. True: done, background.pyw should start itself again."""
    v = ready()
    if not v: return False
    if num(v) <= num(version_of(HERE)): save(ready=None); return False
    from paths import ENGINES
    reqs, was = (NEW / "requirements.txt").read_bytes(), (HERE / "requirements.txt").read_bytes()
    pairs, panel = [], panel_dir()
    for f in sorted(p for p in NEW.rglob("*") if p.is_file()):
        rel = f.relative_to(NEW)
        if rel.parts[0] != "panel": pairs.append((f, HERE / rel, OLD / "helper" / rel))
        elif panel and rel.name == "manifest.json":      # Premiere's own list keeps the number it was installed with
            m, have = read(f), read(panel / "manifest.json", {}); m["version"] = have.get("version", m["version"])
            if m != have: f.write_text(json.dumps(m, indent=2), encoding="utf-8"); pairs.append((f, panel / rel.name, OLD / rel))
        elif panel: pairs.append((f, panel / rel.relative_to("panel"), OLD / rel))
    for f, _, _ in pairs:
        if f.suffix in (".py", ".pyw"): compile(f.read_text(encoding="utf-8"), f.name, "exec")
    # what the new version needs beyond its code: nothing happens here when it's all there
    must(python(NEW / "parts.py", env=dict(os.environ, COCONUT_ENGINES=str(ENGINES))), "a part it needs didn't download")
    shutil.rmtree(OLD, ignore_errors=True)
    done = []
    try:
        if reqs != was: must(python("-m", "pip", "install", "--quiet", "-r", NEW / "requirements.txt"), "its packages didn't install")
        for f, to, keep in pairs:
            keep.parent.mkdir(parents=True, exist_ok=True); to.parent.mkdir(parents=True, exist_ok=True)
            if to.exists(): shutil.copy2(to, keep)
            done.append((to, keep)); shutil.copyfile(f, to)
        if not starts(v): raise RuntimeError(f"the helper of {v} doesn't start")
    except Exception:
        for to, keep in done: shutil.copyfile(keep, to) if keep.exists() else to.unlink(missing_ok=True)
        if reqs != was: python("-m", "pip", "install", "--quiet", "-r", HERE / "requirements.txt")
        save(ready=None, bad=v)      # not tried again; the next version is
        raise
    save(ready=None, bad=None, updated=time.strftime("%Y-%m-%d %H:%M"))
    shutil.rmtree(NEW, ignore_errors=True)
    return True