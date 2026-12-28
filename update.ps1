# Updates an installed Coconut Studio 1.1.0 to 1.15 (jump cuts from the sound, subtitles on the graphics card). Then restart the helper and Premiere.
# The previous files are kept in <helper>\backup-before-1.15
$ErrorActionPreference = "Stop"
$src = Split-Path -Parent $MyInvocation.MyCommand.Path
$helper = "D:\Coconut Studio"
$panel = Join-Path $env:APPDATA "Adobe\UXP\Plugins\External\com.oteam.studio_1.1.0"
$bak = Join-Path $helper "backup-before-1.15"
foreach ($d in $helper, $panel) { if (-not (Test-Path $d)) { throw "Not found: $d" } }
New-Item -ItemType Directory -Force "$bak\panel", "$bak\helper" | Out-Null

# manifest.json stays as installed: Premiere's own list says 1.1.0
$jobs = @()
foreach ($f in "main.js", "index.html", "studio.css") { $jobs += , @("$src\panel\$f", "$panel\$f", "$bak\panel\$f") }
New-Item -ItemType Directory -Force "$panel\icons", "$bak\panel\icons" | Out-Null
foreach ($f in "model-jordanian.png", "model-whale.png") { $jobs += , @("$src\panel\icons\$f", "$panel\icons\$f", "$bak\panel\icons\$f") }
foreach ($f in "server.py", "engine.py", "cuts.py", "subs.py", "digits.py", "phrases.py", "updater.py", "parts.py", "paths.py", "ytdl.py", "winbits.py", "macbits.py", "channel.json", "background.pyw", "silence.py", "requirements.txt") { $jobs += , @("$src\$f", "$helper\$f", "$bak\helper\$f") }
New-Item -ItemType Directory -Force "$bak\helper\web" | Out-Null
$jobs += , @("$src\web\logo.ico", "$helper\web\logo.ico", "$bak\helper\web\logo.ico")
$jobs += , @("$src\web\index.html", "$helper\web\index.html", "$bak\helper\web\index.html")
foreach ($j in $jobs) {
  if ((Test-Path $j[1]) -and -not (Test-Path $j[2])) { Copy-Item $j[1] $j[2] }
  Copy-Item $j[0] $j[1] -Force
  if ((Get-FileHash $j[0]).Hash -ne (Get-FileHash $j[1]).Hash) { throw "Copy failed: $($j[1])" }
}
& "$src\autostart.ps1" -helper $helper
try { Invoke-RestMethod "http://127.0.0.1:47811/api/restart" -Method Post -Body "{}" -Headers @{ "X-Coconut" = "studio" } -TimeoutSec 5 | Out-Null; $again = "the helper restarted" }
catch { $again = "close the helper's old window if one is open" }
Write-Host "UPDATED OK - $again, restart Premiere" -ForegroundColor Green
