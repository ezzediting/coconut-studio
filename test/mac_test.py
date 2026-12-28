"""Installs Coconut Studio on a clean Mac (GitHub's) with setup-mac.sh and uses it. python3 mac_test.py app|speech"""
import base64, functools, hashlib, http.server, json, os, pathlib, re, shutil, subprocess, sys, threading, time, urllib.request, zipfile
SRC = pathlib.Path(__file__).resolve().parent.parent; T = pathlib.Path("/tmp/coconut-test"); WEB = T / "web"; HOME = pathlib.Path.home()
DEST = HOME / "Coconut Studio"; ENG = DEST / "engines"; PY = ENG / "pyenv/bin/python"; UXP = T / "uxp"; T0 = time.time(); fails = []
def say(ok, what): print(f"[{time.time()-T0:4.0f}s]", "ok  " if ok else "FAIL", what, flush=True); None if ok else fails.append(what)
def sh(*c, **k): return subprocess.run([str(x) for x in c], capture_output=True, text=True, errors="replace", **k)
def until(f, n):
    t = time.time()
    while time.time() - t < n:
        try:
            if f(): return True
        except (OSError, ValueError, KeyError): pass
        time.sleep(.5)
    return False
def call(p, b=None):
    r = urllib.request.Request("http://127.0.0.1:47811" + p, data=json.dumps(b).encode() if b is not None else None, headers={"X-Coconut": "studio"})
    return json.loads(urllib.request.urlopen(r, timeout=60).read())
def health():
    try: return call("/api/health")
    except OSError: return {}
def job(path, body, n):
    j = call(path, body); t = time.time()
    while j["status"] in ("queued", "running") and time.time() - t < n: time.sleep(1); j = call("/api/jobs/" + j["id"])
    if j["status"] != "done": print("   job:", j["status"], j.get("msg"), j.get("error")); return None, time.time() - t
    return j["result"], time.time() - t
shutil.rmtree(T, ignore_errors=True); WEB.mkdir(parents=True)
sh("openssl", "genrsa", "-out", T / "k.pem", "3072"); n = sh("openssl", "rsa", "-in", T / "k.pem", "-noout", "-modulus").stdout.strip().split("=")[1].lower()
def build(v, change=None):
    p = T / "src"; shutil.rmtree(p, ignore_errors=True); shutil.copytree(SRC, p, ignore=shutil.ignore_patterns(".git", ".github", "test", "README.md", "publish.ps1", "Publish.cmd", "update.ps1", "install.cmd", "setup-mac.sh"))
    s = (p / "server.py").read_text(encoding="utf-8"); (p / "server.py").write_text(re.sub(r'(?m)^VERSION = ".*"', f'VERSION = "{v}"', s), encoding="utf-8")
    (p / "channel.json").write_text(json.dumps({"repo": "test/test", "key": {"n": n, "e": 65537}}))
    if change: change(p)
    with zipfile.ZipFile(WEB / "coconut-studio.zip", "w", zipfile.ZIP_DEFLATED) as z:
        for f in p.rglob("*"):
            if f.is_file(): z.write(f, f.relative_to(p).as_posix())
    (WEB / "update.json").write_text(json.dumps({"version": v, "sha256": hashlib.sha256((WEB / "coconut-studio.zip").read_bytes()).hexdigest()}))
    sig = subprocess.run(["openssl", "dgst", "-sha256", "-sign", str(T / "k.pem"), str(WEB / "update.json")], capture_output=True).stdout
    (WEB / "update.json.sig").write_text(base64.b64encode(sig).decode())
class Q(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a): pass
srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Q, directory=str(WEB))); threading.Thread(target=srv.serve_forever, daemon=True).start(); URL = f"http://127.0.0.1:{srv.server_port}/"
for k, v in {"COCONUT_UPDATE_URL": URL, "COCONUT_LOOK": "3", "COCONUT_AFTER": "2", "COCONUT_NO_PAGE": "1", "COCONUT_UXP": str(UXP)}.items(): sh("launchctl", "setenv", k, v)
(T / "p.c").write_text("#include <unistd.h>\nint main(){sleep(3000);}"); (T / "Prem.app").mkdir(); PREM = T / "Prem.app" / "Adobe Premiere Pro 2026"; sh("cc", "-o", PREM, T / "p.c")
def premiere(): return subprocess.Popen([str(PREM)])
def log(): return (ENG / "helper.log").read_text(errors="replace") if (ENG / "helper.log").exists() else ""
def install(**kw):
    r = sh("bash", SRC / "setup-mac.sh", env=dict(os.environ, COCONUT_TEST_URL=URL + "coconut-studio.zip", COCONUT_ROOM="2", COCONUT_NO_PANEL="1", COCONUT_NO_PARTS="1", **kw))
    if r.returncode: print(r.stdout[-1500:], r.stderr[-3000:])
    return r.returncode == 0
print(sh("sw_vers").stdout, sh("sysctl", "-n", "machdep.cpu.brand_string", "hw.memsize").stdout); build("1.15.0"); say(install(), "setup runs to the end")
prem = None
try:
    if sys.argv[1] == "app":
        t = time.time(); say(install() and time.time() - t < 60, "run again: it goes on where it was, %.0f s" % (time.time() - t))
        say((HOME / "Desktop/Coconut Studio Helper.app").exists() and zipfile.is_zipfile(DEST / "Coconut-Studio.ccx") and "manifest.json" in zipfile.ZipFile(DEST / "Coconut-Studio.ccx").namelist(), "desktop app and panel package made")
        pd = UXP / "Plugins/External/com.oteam.studio_1.1.0"; shutil.copytree(SRC / "panel", pd); m = json.loads((pd / "manifest.json").read_text()); m["version"] = "1.1.0"; (pd / "manifest.json").write_text(json.dumps(m))
        time.sleep(4); say(not health(), "helper off without Premiere")
        prem = premiere(); say(until(health, 40), "helper starts with Premiere"); print("  ", {k: v for k, v in health().items() if k != "config"})
        subprocess.run(["say", "-o", str(T / "a.wav"), "--data-format=LEI16@48000", "Hello there. [[slnc 2500]] This is after a long pause. [[slnc 2000]] The end."]); it = {"path": str(T / "a.wav"), "srcIn": 0, "srcOut": 9, "seqStart": 0, "seqEnd": 9}
        r, s = job("/api/silences", {"items": [it]}, 60); print("  ", json.dumps(r)[:300]); say(r and len(r.get("cuts", [])) >= 2, "silences found in %.1f s" % s)
        pid = sh("pgrep", "-f", "server.py").stdout.split()[0]; sh("kill", "-9", pid); say(until(lambda: health() and sh("pgrep", "-f", "server.py").stdout.split()[0] != pid, 40), "comes back after a crash")
        def change(p): f = p / "panel/main.js"; f.write_text(f.read_text(encoding="utf-8") + "\n// new\n", encoding="utf-8")
        build("1.15.1", change); say(until(lambda: health().get("update") == "1.15.1", 40), "finds an update")
        prem.kill(); prem.wait(); say(until(lambda: "updated to 1.15.1" in log(), 90), "installs it after Premiere closed"); say((pd / "main.js").read_text(encoding="utf-8").endswith("// new\n"), "panel updated")
        prem = premiere(); say(until(lambda: health().get("version") == "1.15.1", 60), "new helper with the next Premiere"); prem.kill(); prem.wait(); say(until(lambda: not health(), 30), "off after Premiere")
        sh("open", HOME / "Desktop/Coconut Studio Helper.app"); say(until(health, 60), "desktop app starts it without Premiere")
        build("1.15.2", lambda p: (p / "server.py").write_text((p / "server.py").read_text(encoding="utf-8").replace("VERSION = ", "raise SystemExit(3)\nVERSION = ", 1), encoding="utf-8")); prem = premiere(); time.sleep(6); prem.kill(); prem.wait()
        say(until(lambda: "wasn't put in place" in log(), 90) and 'VERSION = "1.15.1"' in (DEST / "server.py").read_text(encoding="utf-8"), "a broken version is taken back")
        c = "import sys; sys.path.insert(0, sys.argv[1]); import parts; parts.MODELS.clear(); f = parts.FILES[1]; parts.fetch(*f); parts.missing = lambda: ([], []); parts.main(); print(parts.program())"
        r = sh(PY, "-c", c, DEST); print("  ", r.stdout[-200:], r.stderr[-500:]); exe = r.stdout.strip().splitlines()[-1] if r.returncode == 0 else "none"; r = sh(exe, "--version") if exe != "none" else r; print("  ", (r.stdout + r.stderr)[-300:]); say(r.returncode == 0, "sentence reader's program runs")
    else:
        c = "import sys; sys.path.insert(0, sys.argv[1]); import parts; parts.MODELS[:] = parts.MODELS[:2]; parts.main()"
        r = sh(PY, "-c", c, DEST); print(r.stdout[-500:], r.stderr[-800:]); say(r.returncode == 0, "models download")
        prem = premiere(); say(until(health, 60), "helper starts")
        print(sh("say", "-v", "?").stdout.count("\n"), "voices; Arabic:", [l for l in sh("say", "-v", "?").stdout.splitlines() if "ar_" in l])
        subprocess.run(["say", "-o", str(T / "e.wav"), "--data-format=LEI16@48000", "Welcome back. Today we look at three small cameras. The first one is cheap, but the second one is better."])
        r, s = job("/api/transcribe", {"file": str(T / "e.wav"), "lang": "en"}, 600); x = " ".join(z["text"] for z in r["segments"]) if r else ""; print("  ", x); say("cameras" in x and "cheap" in x, "English written in %.0f s" % s)
        subprocess.run(["say", "-v", "Majed", "-o", str(T / "r.wav"), "--data-format=LEI16@48000", "مرحبا كيف حالكم اليوم. بدنا نحكي عن الحليب والقهوة في مدينة عمان."])
        r, s = job("/api/transcribe", {"file": str(T / "r.wav"), "lang": "ar"}, 1500); x = " ".join(z["text"] for z in r["segments"]) if r else ""; print("  ", x); say("الحليب" in x or "القهوة" in x or "عمان" in x, "Arabic written in %.0f s" % s)
        print("metal:", (ENG / "metal.json").read_text() if (ENG / "metal.json").exists() else "not tried")
finally:
    if prem: prem.kill()
    print("--- helper.log\n" + "\n".join(l for l in log().splitlines() if l.strip() and "Loading weights" not in l)[-3500:]); print("FAILED:", fails); srv.shutdown()
sys.exit(1 if fails else 0)
