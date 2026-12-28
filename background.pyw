"""Runs the Coconut Studio helper, without a window, whenever Premiere is open. Windows starts this file at sign-in (see
autostart.ps1); until Premiere opens it only looks for it every few seconds. If the helper stops while it's needed it is
started again, and a few minutes after Premiere closes it is ended, once its work is done. The desktop shortcut (--open)
starts it without Premiere too and opens the helper's page. Messages go to helper.log beside the engines.
New versions are looked for every few hours, and put in place while Premiere is closed (updater.py)."""
import json, os, pathlib, subprocess, sys, threading, time, urllib.request, webbrowser

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from paths import ENGINES  # noqa: E402
import updater  # noqa: E402
if os.name == "nt": import winbits as bits  # noqa: E402
else: import macbits as bits  # noqa: E402

PORT = os.environ.get("COCONUT_STUDIO_PORT", "47811")
URL = f"http://127.0.0.1:{PORT}"
LOG = pathlib.Path(os.environ.get("COCONUT_HELPER_LOG") or ENGINES / "helper.log")
WATCH = os.environ.get("COCONUT_WATCH", "adobe premiere pro").lower()     # also "Adobe Premiere Pro (Beta).exe"
LOOK = float(os.environ.get("COCONUT_LOOK", 3 * 3600))     # seconds between looks for a new version
AFTER = float(os.environ.get("COCONUT_AFTER", "180"))       # seconds it stays after Premiere closed: maybe it's only reopened

def call(path, body=None):
    r = urllib.request.Request(URL + path, data=body, headers={"X-Coconut": "studio"})
    return json.loads(urllib.request.urlopen(r, timeout=5).read())


def alive():
    try: return bool(call("/api/health").get("ok"))
    except Exception: return False


def start(log):
    print(time.strftime("\n%Y-%m-%d %H:%M:%S helper starts"), file=log, flush=True)
    return subprocess.Popen([updater.PYTHON, "-I", str(HERE / "server.py")], cwd=str(HERE),
                            stdin=subprocess.DEVNULL, stdout=log, stderr=log, **bits.HIDDEN,
                            env=dict(os.environ, COCONUT_BACKGROUND="1", PYTHONIOENCODING="utf-8"))


def note(text):
    with open(LOG, "a", encoding="utf-8", errors="replace") as log: print(time.strftime("\n%Y-%m-%d %H:%M:%S"), text, file=log)


def look_for_updates():
    told = None
    while True:
        wait = LOOK
        try:
            v = updater.check()
            if v and v != told: told = v; note(f"version {v} is here, waiting for Premiere to close")
        except Exception as e: note(f"looking for an update: {e}"); wait = min(LOOK, 900)      # no internet yet, for one
        time.sleep(wait)


def update():
    """Puts a waiting version in place and starts the new background.pyw instead of this one."""
    try:
        if not updater.apply(): return
    except Exception as e: note(f"the update wasn't put in place: {e}"); return
    note("updated to " + updater.version_of(HERE))
    bits.again(HERE / "background.pyw")
    os._exit(0)


def watch():
    threading.Thread(target=look_for_updates, daemon=True).start()
    helper, began, fails, not_before, by_hand, last, next_try = None, 0.0, 0, 0.0, False, 0.0, 0.0
    while True:
        if bits.asked(PORT, 2): by_hand, not_before = True, 0.0      # wakes at once for the desktop shortcut
        now, is_open = time.time(), bits.premiere(WATCH)
        if is_open: last, by_hand = now, False
        wanted = is_open or by_hand or now - last < AFTER
        if helper and helper.poll() is not None:
            bits.gone(helper); helper = None
            fails = 0 if now - began > 60 else fails + 1
            not_before = now + min(60, 3 * fails)        # something is wrong: don't try all the time
        if wanted and not helper and now >= not_before and not alive():      # one opened by hand is left alone
            if LOG.exists() and LOG.stat().st_size > 2_000_000: LOG.replace(LOG.with_suffix(".old.log"))
            with open(LOG, "a", encoding="utf-8", errors="replace") as log: helper, began = start(log), now
        elif not helper and not wanted and now >= next_try and updater.ready() and not alive(): next_try = now + 1800; update()
        elif helper and not wanted:
            try: call("/api/restart", b"{}"); helper.wait(10); helper = None      # refused while it works: asked again later
            except Exception: pass


if __name__ == "__main__":
    first = bits.lock(PORT)      # not when another copy already looks after the helper
    for _ in range(40 if "--after" in sys.argv else 0):      # after an update: the copy that made it is just leaving
        if first: break
        time.sleep(0.5); first = bits.lock(PORT)
    if "--open" in sys.argv:
        bits.unlock()
        if first: bits.launch(HERE / "background.pyw"); time.sleep(1.5)
        bits.ask(PORT)
        for _ in range(60):
            if alive(): break
            time.sleep(0.5)
        if not os.environ.get("COCONUT_NO_PAGE"): webbrowser.open(URL)
    elif first: watch()
