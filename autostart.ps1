# Makes the Coconut Studio helper start by itself, without a window, whenever Premiere opens (background.pyw looks for it).
# To stop that: delete "Coconut Studio Helper" from the folder that opens with Win+R, shell:startup
param([string]$helper = "D:\Coconut Studio")
$ErrorActionPreference = "Stop"
$eng = Join-Path $helper "engines"
$cfg = Join-Path $helper "config.json"
if (Test-Path $cfg) { $e = (Get-Content $cfg -Raw | ConvertFrom-Json).engines; if ($e) { $eng = $e } }
$pyw = Join-Path $eng "pyenv\Scripts\pythonw.exe"
$run = Join-Path $helper "background.pyw"
foreach ($f in $pyw, $run) { if (-not (Test-Path $f)) { throw "Not found: $f" } }
$ws = New-Object -ComObject WScript.Shell
foreach ($place in @(@("Startup", ""), @("Desktop", " --open"))) {
  $lnk = $ws.CreateShortcut((Join-Path ([Environment]::GetFolderPath($place[0])) "Coconut Studio Helper.lnk"))
  $lnk.TargetPath = $pyw
  $lnk.Arguments = "`"$run`"" + $place[1]
  $lnk.WorkingDirectory = $helper
  $lnk.WindowStyle = 1
  $ico = Join-Path $helper "web\logo.ico"
  if (Test-Path $ico) { $lnk.IconLocation = "$ico,0" }
  $lnk.Description = "Coconut Studio helper (subtitles, cuts, downloads)"
  $lnk.Save()
}
# start looking now: a helper that is already open is left alone until it is closed
explorer.exe (Join-Path ([Environment]::GetFolderPath("Startup")) "Coconut Studio Helper.lnk")
Write-Host "AUTOSTART OK - the helper now starts when Premiere opens" -ForegroundColor Green
