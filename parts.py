"""The big parts the helper needs, downloaded once into the engines folder from where their makers publish them:
speech models, the model that reads sentence ends, and the program that runs it. Whatever is there is left alone, and
a download that stopped goes on where it was. Used by setup.ps1, and by updater.py for a version that needs more."""
import hashlib, os, pathlib, shutil, sys, tarfile, time, urllib.error, urllib.request, zipfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from paths import ENGINES, MAC, mac_memory  # noqa: E402

GEMMA = ENGINES / "gemma"
HF = "https://huggingface.co/"
MODELS = [      # name, GB, repository, revision, folder (None: huggingface's own cache), file that shows it's there
    ("Whisper turbo", 1.6, "mobiuslabsgmbh/faster-whisper-large-v3-turbo", "0a363e9161cbc7ed1431c9597a8ceaf0c4f78fcf", None, "hf/models--mobiuslabsgmbh--faster-whisper-large-v3-turbo/snapshots/*/model.bin"),
    ("Jordanian model", 4.1, "Rlamas/Cohere-Jordanian-Dialect", "67ff80b50efa17b6b0e36f8e156bbb1980a5880f", "cohere-jordanian", "cohere-jordanian/model.safetensors"),
    ("Whale (Whisper large-v2)", 3.1, "Systran/faster-whisper-large-v2", "f0fe81560cb8b68660e564f55dd99207059c092e", None, "hf/models--Systran--faster-whisper-large-v2/snapshots/*/model.bin"),
]
FILES = [       # name, address, file, sha256
    ("Sentence reader (7 GB)", HF + "google/gemma-4-12B-it-qat-q4_0-gguf/resolve/main/gemma-4-12b-it-qat-q4_0.gguf", GEMMA / "gemma-4-12b-it-qat-q4_0.gguf",
     "93567E57A8FE10B23569B9D9EC38CD005DEEDF71E29477C421A4B83F418A538B"),
    ("Its program (17 MB)", "https://github.com/ggml-org/llama.cpp/releases/download/b13729/llama-b13729-bin-macos-arm64.tar.gz", GEMMA / "llama.zip",
     "3B8458CFC42F940FD9D13C442674900F20F5C143701E153AB706698689225BBF") if MAC else
    ("Its program (31 MB)", "https://github.com/ggml-org/llama.cpp/releases/download/b13729/llama-b13729-bin-win-vulkan-x64.zip", GEMMA / "llama.zip",
     "7D44FB73F38344CDCF69D92E1617586D34074E32AC7EC53C9C27D924F772EDB2"),
]


def program(): return next((p for p in GEMMA.glob("llama/**/llama-server*") if p.name in ("llama-server", "llama-server.exe")), None)


def fetch(name, url, to, sha):
    part = to.with_name(to.name + ".part"); to.parent.mkdir(parents=True, exist_ok=True)
    for attempt in range(8):
        have = part.stat().st_size if part.exists() else 0
        try:
            r = urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "CoconutStudio", **({"Range": f"bytes={have}-"} if have else {})}), timeout=60)
            if have and r.status != 206: have = 0
            total, shown = have + int(r.headers.get("Content-Length") or 0), -1
            with open(part, "ab" if have else "wb") as f:
                while chunk := r.read(1 << 20):
                    f.write(chunk); have += len(chunk); pct = 100 * have // max(1, total)
                    if pct != shown: shown = pct; print(f"\r  {name}: {pct}%   ", end="", flush=True)
            if have >= total: break
        except urllib.error.HTTPError as e:
            if e.code == 416: break      # it was all there already
            print(f"\n  {name}: {e}, trying again"); time.sleep(5)
        except OSError as e: print(f"\n  {name}: {e}, going on in a moment"); time.sleep(5)
    h = hashlib.sha256()
    with open(part, "rb") as f:
        while chunk := f.read(1 << 22): h.update(chunk)
    if h.hexdigest().upper() != sha: part.unlink(); raise SystemExit(f"{name} didn't arrive whole: run setup again")
    part.replace(to); print(f"\r  {name}: ready   ")


def missing():
    m = [x for x in MODELS if not any(ENGINES.glob(x[5]))]
    # the sentence reader needs the graphics card; on a Mac, room beside Premiere (phrases.py asks the same)
    if (mac_memory() < 23) if MAC else not shutil.which("nvidia-smi"): return m, []
    f = [x for x in FILES if not x[2].exists() and not (x[2].suffix == ".zip" and program())]
    return m, f


def main():
    models, files = missing()
    if "--list" in sys.argv: print([x[0] for x in models + files]); return
    if models:
        os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
        from huggingface_hub import snapshot_download
        for name, gb, repo, rev, folder, _ in models:
            print(f"  {name} ({gb} GB)...", flush=True)
            snapshot_download(repo, revision=rev, **({"local_dir": str(ENGINES / folder)} if folder else {"cache_dir": str(ENGINES / "hf")}))
    for f in files: fetch(*f)
    z = GEMMA / "llama.zip"
    if z.exists() and not program():
        with (tarfile.open(z) if MAC else zipfile.ZipFile(z)) as f: f.extractall(GEMMA / "llama")
        z.unlink()
    left = [x[0] for part in missing() for x in part]
    if left: raise SystemExit("Still missing: " + ", ".join(left))


if __name__ == "__main__": main()