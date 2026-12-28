#!/bin/bash
# Coconut Studio - one-time setup for a team Mac (M1 or newer, macOS 14 or newer, Premiere Pro 25.6 or newer).
# Pasted into Terminal: curl -fsSL https://github.com/__REPO__/releases/latest/download/install-mac.sh | bash
# Everything goes into one folder, ~/Coconut Studio. No password needed. Run again, it goes on where it stopped.
set -euo pipefail

main() {
  local repo="__REPO__" dest="${COCONUT_DEST:-$HOME/Coconut Studio}"
  case "$repo" in __*) repo="ezzediting/coconut-studio" ;; esac      # run straight from the repository
  local url="${COCONUT_TEST_URL:-https://github.com/$repo/releases/latest/download/coconut-studio.zip}"
  local eng="$dest/engines" tmp; tmp="$(mktemp -d)"
  trap 'code=$?; rm -rf "'"$tmp"'"; if [ $code -ne 0 ]; then printf "\n  It did not finish. Paste the same line again: it goes on where it stopped.\n"; fi' EXIT
  step() { printf '\033[36m%s/6  %s\033[0m\n' "$1" "$2"; }
  get() { curl -fL --progress-bar --retry 5 --retry-delay 3 -o "$2" "$1"; }
  same() { echo "$2  $1" | shasum -a 256 -c - >/dev/null || { echo "  $1 did not arrive whole"; rm -f "$1"; exit 1; }; }

  printf '\n  Coconut Studio setup\n  You can keep working meanwhile; leave this window open.\n\n'
  [ "$(uname -m)" = arm64 ] || { echo "  This Mac has an Intel processor: Coconut Studio needs an Apple one (M1 or newer)."; exit 1; }
  [ "$(sw_vers -productVersion | cut -d. -f1)" -ge 14 ] || { echo "  Update macOS to 14 or newer first."; exit 1; }
  mkdir -p "$eng"
  if [ ! -d "$eng/hf" ] && [ "$(df -g "$dest" | awk 'NR==2 {print $4}')" -lt "${COCONUT_ROOM:-28}" ]; then echo "  There has to be 28 GB free."; exit 1; fi

  step 1 "Getting the newest Coconut Studio"
  get "$url" "$tmp/p.zip"
  ditto -x -k "$tmp/p.zip" "$tmp/p"
  ditto "$tmp/p" "$dest"
  rm -rf "$dest/panel"; rm -f "$dest"/*.ps1 "$dest"/*.bat
  [ -f "$dest/config.json" ] || printf '{"engines": "%s", "downloadDir": "%s", "threads": 6}\n' "$eng" "$HOME/Downloads/Coconut" > "$dest/config.json"

  step 2 "Python 3.11"
  if [ ! -x "$dest/python/bin/python3.11" ]; then
    get "https://github.com/astral-sh/python-build-standalone/releases/download/20261215/cpython-3.11.18%2B20261215-aarch64-apple-darwin-install_only.tar.gz" "$tmp/py.tgz"
    same "$tmp/py.tgz" d9fcb9ccd4e3bc66bc775bdf595789bc5bd1a12716d2742a0f071e7f8502446f
    tar -xzf "$tmp/py.tgz" -C "$dest"
  fi
  local py="$eng/pyenv/bin/python"
  [ -x "$py" ] || "$dest/python/bin/python3.11" -m venv "$eng/pyenv"

  step 3 "Packages (1 GB)"
  local want; want="$(shasum -a 256 "$dest/requirements.txt" | cut -d' ' -f1)"
  if [ "$(cat "$eng/pyenv/.requirements" 2>/dev/null || true)" != "$want" ]; then
    "$py" -m pip install --no-cache-dir --quiet --disable-pip-version-check -r "$dest/requirements.txt"
    echo "$want" > "$eng/pyenv/.requirements"
  fi

  step 4 "ffmpeg and deno"
  mkdir -p "$eng/ffmpeg/bin" "$eng/deno"
  local ff="https://github.com/eugeneware/ffmpeg-static/releases/download/b6.1.1"
  if [ ! -x "$eng/ffmpeg/bin/ffmpeg" ]; then
    get "$ff/ffmpeg-darwin-arm64" "$tmp/ffmpeg"; same "$tmp/ffmpeg" a90e3db6a3fd35f6074b013f948b1aa45b31c6375489d39e572bea3f18336584
    chmod +x "$tmp/ffmpeg"; mv "$tmp/ffmpeg" "$eng/ffmpeg/bin/ffmpeg"
  fi
  if [ ! -x "$eng/ffmpeg/bin/ffprobe" ]; then
    get "$ff/ffprobe-darwin-arm64" "$tmp/ffprobe"; same "$tmp/ffprobe" bb2db6f5d8cef919da12fbf592119a987202a8c060a886f3cab091f9cab90b64
    chmod +x "$tmp/ffprobe"; mv "$tmp/ffprobe" "$eng/ffmpeg/bin/ffprobe"
  fi
  if [ ! -x "$eng/deno/deno" ]; then
    get "https://github.com/denoland/deno/releases/latest/download/deno-aarch64-apple-darwin.zip" "$tmp/deno.zip"
    ditto -x -k "$tmp/deno.zip" "$eng/deno"; chmod +x "$eng/deno/deno"
  fi

  step 5 "Models (9 GB, or 16 GB on a Mac with 24 GB of memory or more: the long part)"
  if [ -z "${COCONUT_NO_PARTS:-}" ]; then "$py" -I "$dest/parts.py"; fi

  step 6 "Starting by itself with Premiere, and the panel"
  local agent="$HOME/Library/LaunchAgents/com.oteam.studio.helper.plist"
  mkdir -p "$HOME/Library/LaunchAgents"
  cat > "$agent" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>com.oteam.studio.helper</string>
  <key>ProgramArguments</key><array><string>$py</string><string>$dest/background.pyw</string></array>
  <key>WorkingDirectory</key><string>$dest</string>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ProcessType</key><string>Interactive</string>
</dict></plist>
PLIST
  launchctl bootout "gui/$(id -u)/com.oteam.studio.helper" 2>/dev/null || true
  sleep 1
  launchctl bootstrap "gui/$(id -u)" "$agent"
  osacompile -o "$HOME/Desktop/Coconut Studio Helper.app" -e "do shell script quoted form of \"$py\" & \" \" & quoted form of \"$dest/background.pyw\" & \" --open\"" >/dev/null 2>&1 || true

  local ccx="$dest/Coconut-Studio.ccx"; rm -f "$ccx"
  (cd "$tmp/p/panel" && zip -qr -X "$ccx" .)
  if [ -z "${COCONUT_NO_PANEL:-}" ]; then
    local upia="/Library/Application Support/Adobe/Adobe Desktop Common/RemoteComponents/UPI/UnifiedPluginInstallerAgent/UnifiedPluginInstallerAgent.app/Contents/MacOS/UnifiedPluginInstallerAgent"
    # Adobe's installer needs its Creative Cloud app running (error -642 otherwise)
    if ! pgrep -xq "Creative Cloud"; then echo "  Opening Creative Cloud..."; open -a "Creative Cloud" 2>/dev/null || true; sleep 25; fi
    local ok="" said="" try
    if [ -x "$upia" ]; then
      for try in 1 2 3; do
        if said="$("$upia" --install "$ccx" 2>&1)" && ! grep -qi failed <<< "$said"; then ok=1; break; fi
        echo "  Not yet ($(tail -n 1 <<< "$said"))"; if [ "$try" -lt 3 ]; then sleep 20; fi
      done
    fi
    if [ -z "$ok" ]; then
      printf '\n\033[33m  Almost: sign in to Creative Cloud, then open this file and press Install:\n  %s\033[0m\n' "$ccx"
      open "$ccx" || open -R "$ccx"
    fi
  fi
  printf '\n\033[32m  Done. Restart Premiere, then Window > UXP Plugins > Coconut Studio.\n  If the Mac asks whether Python may open your files, press Allow.\033[0m\n\n'
}
main
