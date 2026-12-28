# Coconut Studio - one-time setup for a team PC (Windows 10/11 with an NVIDIA card, Premiere Pro 25.6 or newer).
# Started by Install-Coconut-Studio.cmd. Downloads about 20 GB, all free, into one folder: D:\Coconut Studio, or
# C:\Coconut Studio when D: isn't there or is full. Nothing needs admin rights. Run again, it goes on where it stopped.
param([string]$dest = "", [switch]$noPanel, [switch]$noShortcuts)
$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"
$src = Split-Path -Parent $MyInvocation.MyCommand.Path
function Step($n, $t) { Write-Host "$n/6  $t" -ForegroundColor Cyan }
function Get-File($url, $to) { & curl.exe -fsSL --retry 5 --retry-delay 3 -o $to $url; if ($LASTEXITCODE -ne 0) { throw "Didn't download: $url" } }

Write-Host "`n  Coconut Studio setup" -ForegroundColor Yellow
Write-Host "  About 20 GB to download, once. You can keep working meanwhile; leave this window open.`n" -ForegroundColor DarkYellow
if (-not $dest) {
  $dest = @("D:", "C:") | Where-Object { Test-Path "$_\Coconut Studio\server.py" } | Select-Object -First 1
  if (-not $dest) {
    $dest = Get-CimInstance Win32_LogicalDisk -Filter "DriveType=3" | Where-Object { $_.DeviceID -in "D:", "C:" -and $_.FreeSpace -gt 32GB } | Sort-Object DeviceID -Descending | Select-Object -First 1 -ExpandProperty DeviceID
    if (-not $dest) { throw "There has to be 32 GB free on D: or C:" }
  }
  $dest = "$dest\Coconut Studio"
}
$eng = Join-Path $dest "engines"
$cfg = Join-Path $dest "config.json"
if (Test-Path $cfg) { $e = (Get-Content $cfg -Raw | ConvertFrom-Json).engines; if ($e) { $eng = $e } }
New-Item -ItemType Directory -Force $dest, $eng | Out-Null

Step 1 "Copying the helper to $dest"
Get-ChildItem $src | Where-Object Name -notin "panel", "__pycache__", "engines", "update" | Copy-Item -Destination $dest -Recurse -Force
if (-not (Test-Path $cfg)) {
  @{ engines = $eng; downloadDir = (Join-Path $env:USERPROFILE "Downloads\Coconut"); threads = 8 } | ConvertTo-Json | Set-Content $cfg -Encoding utf8
}

$venv = Join-Path $eng "pyenv"; $vpy = "$venv\Scripts\python.exe"
if (-not (Test-Path $vpy)) {
  Step 2 "Getting Python 3.11 (25 MB)"
  $py = Join-Path $dest "python\python.exe"
  if (-not (Test-Path $py)) {
    $inst = Join-Path $env:TEMP "python-3.11.9-amd64.exe"
    Get-File "https://www.python.org/ftp/python/3.11.9/python-3.11.9-amd64.exe" $inst
    if ((Get-AuthenticodeSignature $inst).Status -ne "Valid") { throw "Python's installer didn't arrive whole. Run setup again." }
    Start-Process $inst -Wait -ArgumentList "/quiet", "InstallAllUsers=0", "PrependPath=0", "Include_test=0", "Include_launcher=0", "Shortcuts=0", "TargetDir=`"$dest\python`""
    Remove-Item $inst -ErrorAction SilentlyContinue
    if (-not (Test-Path $py)) {
      # this PC already has Python 3.11: its installer then leaves it where it is, so use that one
      $py = foreach ($k in "HKCU:\Software\Python\PythonCore\3.11\InstallPath", "HKLM:\Software\Python\PythonCore\3.11\InstallPath") { if (Test-Path $k) { Join-Path (Get-Item $k).GetValue("") "python.exe" } }
      $py = $py | Where-Object { Test-Path $_ } | Select-Object -First 1
      if (-not $py) { throw "Python 3.11 didn't install. Restart the PC and run setup again." }
    }
  }
  & $py -m venv $venv
  if ($LASTEXITCODE -ne 0) { throw "Python's folder couldn't be made" }
} else { Step 2 "Python is there" }

$stamp = Join-Path $venv ".requirements"; $want = (Get-FileHash (Join-Path $src "requirements.txt")).Hash
if (-not (Test-Path $stamp) -or (Get-Content $stamp) -ne $want) {
  Step 3 "Installing packages (1 GB)"
  & $vpy -m pip install --no-cache-dir --quiet --disable-pip-version-check -r (Join-Path $dest "requirements.txt")
  if ($LASTEXITCODE -ne 0) { throw "The packages didn't install" }
  Set-Content $stamp $want
} else { Step 3 "Packages are there" }
if ((Get-Command nvidia-smi -ErrorAction SilentlyContinue) -and -not (Test-Path "$eng\gpu\torch\lib\cublas64_12.dll")) {
  Step 3 "NVIDIA card found: getting its speed-up (2.7 GB)"
  & $vpy -m pip install --no-cache-dir --quiet --disable-pip-version-check --no-deps --target "$eng\gpu" --index-url https://download.pytorch.org/whl/cu128 "torch==2.11.0+cu128"
  if ($LASTEXITCODE -ne 0) { throw "The graphics card's part didn't download" }
}

if (-not (Get-ChildItem $eng -Filter "ffmpeg*" -Directory | Get-ChildItem -Recurse -Filter ffmpeg.exe)) {
  Step 4 "Getting ffmpeg (120 MB)"
  $zip = Join-Path $eng "ffmpeg.zip"
  Get-File "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip" $zip
  Expand-Archive $zip (Join-Path $eng "ffmpeg") -Force; Remove-Item $zip
} else { Step 4 "ffmpeg is there" }
if (-not (Test-Path "$eng\deno\deno.exe")) {      # yt-dlp needs it for YouTube
  $zip = Join-Path $eng "deno.zip"
  Get-File "https://github.com/denoland/deno/releases/latest/download/deno-x86_64-pc-windows-msvc.zip" $zip
  Expand-Archive $zip (Join-Path $eng "deno") -Force; Remove-Item $zip
}

Step 5 "Models (16 GB, the long part)"
$env:HF_HUB_DISABLE_SYMLINKS_WARNING = "1"; $env:PYTHONWARNINGS = "ignore"
& $vpy -I (Join-Path $dest "parts.py")
if ($LASTEXITCODE -ne 0) { throw "The models didn't finish downloading" }

Step 6 "The panel in Premiere"
if (-not $noShortcuts) { & (Join-Path $src "autostart.ps1") -helper $dest }
Add-Type -AssemblyName System.IO.Compression, System.IO.Compression.FileSystem
$ccx = Join-Path $dest "Coconut-Studio.ccx"; if (Test-Path $ccx) { Remove-Item $ccx }
$root = (Resolve-Path (Join-Path $src "panel")).Path; $z = [IO.Compression.ZipFile]::Open($ccx, "Create")
Get-ChildItem $root -Recurse -File | ForEach-Object { $null = [IO.Compression.ZipFileExtensions]::CreateEntryFromFile($z, $_.FullName, $_.FullName.Substring($root.Length + 1).Replace("\", "/")) }
$z.Dispose()
if (-not $noPanel) {
  $upia = Join-Path $env:CommonProgramFiles "Adobe\Adobe Desktop Common\RemoteComponents\UPI\UnifiedPluginInstallerAgent\UnifiedPluginInstallerAgent.exe"
  # Adobe's installer needs its Creative Cloud app running (error -642 otherwise). Not Start-Process -Wait: that also waits for whatever it starts
  $cc = Join-Path $env:ProgramFiles "Adobe\Adobe Creative Cloud\ACC\Creative Cloud.exe"
  if ((Test-Path $cc) -and -not (Get-Process "Creative Cloud" -ErrorAction SilentlyContinue)) { Write-Host "  Opening Creative Cloud..."; Start-Process $cc; Start-Sleep 25 }
  $ok = $false; $say = Join-Path $env:TEMP "coconut-upia.txt"
  if (Test-Path $upia) {
    foreach ($try in 1..3) {
      $p = Start-Process $upia -ArgumentList "/install", "`"$ccx`"" -PassThru -WindowStyle Hidden -RedirectStandardOutput $say; $null = $p.Handle
      if (-not $p.WaitForExit(180000)) { break }
      $ok = $p.ExitCode -eq 0 -and -not (Select-String $say -Pattern "Failed" -Quiet)
      if ($ok) { break }
      Write-Host "  Not yet ($((Get-Content $say | Select-Object -Last 1)))"; if ($try -lt 3) { Start-Sleep 20 }
    }
  }
  if (-not $ok) { Write-Host "`n  Almost: sign in to Creative Cloud, then open this file and press Install:`n  $ccx" -ForegroundColor Yellow; try { Start-Process $ccx } catch { explorer.exe "/select,$ccx" } }
}
Write-Host "`n  Done. Restart Premiere, then Window > UXP Plugins > Coconut Studio." -ForegroundColor Green
Write-Host "  The helper starts by itself with Premiere, and new versions install by themselves.`n" -ForegroundColor Green
