"""Where things live. The helper's code sits next to this file; the heavy parts (Python packages,
models, ffmpeg) sit in the ENGINES folder, set by setup.ps1 in config.json (default: <helper>\\engines)."""
import json, os, pathlib, sys

HERE = pathlib.Path(__file__).resolve().parent
CONFIG_FILE = pathlib.Path(os.environ.get("COCONUT_STUDIO_CONFIG", HERE / "config.json"))


def load_config():
    try:
        return json.loads(CONFIG_FILE.read_text(encoding="utf-8-sig"))  # setup.ps1 may write a BOM
    except Exception:
        return {}


def save_config(cfg):
    CONFIG_FILE.write_text(json.dumps(cfg, ensure_ascii=False, indent=1), encoding="utf-8")


_cfg = load_config()
ENGINES = pathlib.Path(os.environ.get("COCONUT_ENGINES") or _cfg.get("engines") or HERE / "engines")
MAC = sys.platform == "darwin"
EXE = "" if MAC else ".exe"
NO_WINDOW = 0 if MAC else 0x08000000        # programs the helper runs don't open a black window on Windows
FFMPEG = next(ENGINES.glob("ffmpeg/**/bin/ffmpeg" + EXE), None)
FFPROBE = next(ENGINES.glob("ffmpeg/**/bin/ffprobe" + EXE), None)
if MAC:
    try:
        import certifi
        os.environ.setdefault("SSL_CERT_FILE", certifi.where())      # our own Python doesn't look in the Mac's list
    except ImportError: pass


def mac_memory():
    """GB of memory (a Mac's processor and graphics share it)."""
    try: return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 1024 ** 3
    except (AttributeError, ValueError, OSError): return 0
CACHE = ENGINES / "cache"
CACHE.mkdir(parents=True, exist_ok=True)
