"""What background.pyw needs from a Mac. winbits.py does the same on Windows."""
import fcntl, os, pathlib, signal, subprocess, time

HIDDEN = {"start_new_session": True}      # the helper and what it starts are one group
AGENT = "com.oteam.studio.helper"         # its LaunchAgent, made by setup-mac.sh; launchd starts it again when it ends
_file = None


def _at(port, what): return pathlib.Path.home() / "Library" / "Caches" / f"coconut-studio-{port}.{what}"


def premiere(name):
    """Is Premiere open?"""
    r = subprocess.run(["/bin/ps", "-axo", "comm="], capture_output=True, text=True, errors="replace")
    return any(line.rsplit("/", 1)[-1].strip().lower().startswith(name) for line in r.stdout.splitlines())


def lock(port):
    """True for the only copy that runs."""
    global _file
    p = _at(port, "lock"); p.parent.mkdir(parents=True, exist_ok=True)
    _file = open(p, "w")
    try: fcntl.flock(_file, fcntl.LOCK_EX | fcntl.LOCK_NB); return True
    except OSError: unlock(); return False


def unlock():
    global _file
    if _file: _file.close()
    _file = None


def ask(port): _at(port, "wanted").touch()


def asked(port, seconds):
    """Waits; True at once when the desktop app asks for the helper."""
    p, end = _at(port, "wanted"), time.time() + seconds
    while True:
        if p.exists(): p.unlink(missing_ok=True); return True
        if time.time() >= end: return False
        time.sleep(0.5)


def launch(script): subprocess.run(["/bin/launchctl", "kickstart", f"gui/{os.getuid()}/{AGENT}"], capture_output=True)


def again(script): pass      # launchd does it


def gone(helper):
    """The helper ended: so does what it had started."""
    try: os.killpg(helper.pid, signal.SIGKILL)
    except OSError: pass
