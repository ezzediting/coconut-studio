# Publishes the version in this folder to the team (only for the owner: it needs your GitHub sign-in and your key).
# Every PC with Coconut Studio finds it within about 3 hours and installs it once Premiere is closed.
# The key is made the first time, in <your user folder>\Coconut Studio Publish. Keep a copy of key.xml somewhere safe
# and never share it: without it the team's PCs don't accept your updates.
param([string]$folder = (Join-Path $env:USERPROFILE "Coconut Studio Publish"), [switch]$buildOnly, [switch]$noMac)
$ErrorActionPreference = "Stop"
$src = Split-Path -Parent $MyInvocation.MyCommand.Path
$utf8 = New-Object Text.UTF8Encoding($false)
$py = "D:\Coconut Studio\engines\pyenv\Scripts\python.exe"
New-Item -ItemType Directory -Force $folder | Out-Null
$channel = Get-Content "$src\channel.json" -Raw | ConvertFrom-Json
if ($channel.repo -notmatch "^[\w.-]+/[\w.-]+$") { throw "channel.json has no GitHub repository yet" }
$version = [regex]::Match([IO.File]::ReadAllText("$src\server.py"), '(?m)^VERSION = "([\d.]+)"').Groups[1].Value
$gh = @("$folder\gh\bin\gh.exe", (Get-Command gh -ErrorAction SilentlyContinue).Source) | Where-Object { $_ -and (Test-Path $_) } | Select-Object -First 1
if (-not $buildOnly) {
  if (-not $gh) { throw "GitHub's program (gh) isn't here yet" }
  & $gh auth status; if ($LASTEXITCODE -ne 0) { & $gh auth login --hostname github.com --git-protocol https --web; if ($LASTEXITCODE -ne 0) { throw "Not signed in to GitHub" } }
  $out = @(& $gh release list --repo $channel.repo --limit 100 --json tagName --jq ".[].tagName"); if ($LASTEXITCODE -ne 0) { throw "Can't open $($channel.repo) on GitHub" }
  if ($out -contains "v$version") { throw "Version $version is published already: the next one needs a higher number" }
}

# the owner's key
$rsa = New-Object Security.Cryptography.RSACryptoServiceProvider 3072; $rsa.PersistKeyInCsp = $false
$keyFile = Join-Path $folder "key.xml"
if (Test-Path $keyFile) { $rsa.FromXmlString([IO.File]::ReadAllText($keyFile)) }
elseif ($channel.key) { throw "key.xml isn't in $folder. Put your copy back there: the team's PCs only accept updates made with it." }
else { [IO.File]::WriteAllText($keyFile, $rsa.ToXmlString($true), $utf8) }
$p = $rsa.ExportParameters($false)
$n = ([BitConverter]::ToString($p.Modulus)).Replace("-", "").ToLower()
if ($channel.key -and $channel.key.n -ne $n) { throw "key.xml isn't the key the team's PCs know" }
if (-not $channel.key) { [IO.File]::WriteAllText("$src\channel.json", (@{ repo = $channel.repo; key = @{ n = $n; e = 65537 } } | ConvertTo-Json -Compress), $utf8) }

# the package: everything but the owner's own scripts
$dist = Join-Path $folder "v$version"; if (Test-Path $dist) { Remove-Item $dist -Recurse -Force }
New-Item -ItemType Directory -Force $dist | Out-Null
$zip = "$dist\coconut-studio.zip"
Add-Type -AssemblyName System.IO.Compression, System.IO.Compression.FileSystem
$z = [IO.Compression.ZipFile]::Open($zip, "Create")
Get-ChildItem $src -Recurse -File | Where-Object { $_.FullName -notmatch "__pycache__|\\engines\\|\\update\\" -and $_.Name -notin "publish.ps1", "Publish.cmd", "update.ps1", "install.cmd", "setup-mac.sh", "config.json" } |
  ForEach-Object { $null = [IO.Compression.ZipFileExtensions]::CreateEntryFromFile($z, $_.FullName, $_.FullName.Substring($src.Length + 1).Replace("\", "/")) }
$z.Dispose()
$info = @{ version = $version; sha256 = (Get-FileHash $zip).Hash.ToLower() } | ConvertTo-Json -Compress
[IO.File]::WriteAllText("$dist\update.json", $info, $utf8)
$sig = $rsa.SignData($utf8.GetBytes($info), "SHA256")
[IO.File]::WriteAllText("$dist\update.json.sig", [Convert]::ToBase64String($sig), $utf8)
[IO.File]::WriteAllText("$dist\Install-Coconut-Studio.cmd", [IO.File]::ReadAllText("$src\install.cmd").Replace("__REPO__", $channel.repo), $utf8)
[IO.File]::WriteAllText("$dist\install-mac.sh", [IO.File]::ReadAllText("$src\setup-mac.sh").Replace("__REPO__", $channel.repo).Replace("`r`n", "`n"), $utf8)
& $py -I -c "import sys,json,base64; sys.path.insert(0,sys.argv[1]); sys.dont_write_bytecode=True; import updater as u; d=sys.argv[2]; sys.exit(0 if u.signed(open(d+'/update.json','rb').read(),base64.b64decode(open(d+'/update.json.sig').read()),json.load(open(sys.argv[1]+'/channel.json'))['key']) else 1)" $src $dist
if ($LASTEXITCODE -ne 0) { throw "The signature check failed" }
Write-Host "Version $version is packed in $dist" -ForegroundColor Green
if ($buildOnly) { return }

$assets = @("coconut-studio.zip", "update.json", "update.json.sig", "Install-Coconut-Studio.cmd")
if (-not $noMac) { $assets += "install-mac.sh" }
& $gh release create "v$version" ($assets | ForEach-Object { "$dist\$_" }) --repo $channel.repo --title "Coconut Studio $version" --notes "New PC: download Install-Coconut-Studio.cmd below and open it. PCs that have Coconut Studio update by themselves." --latest
if ($LASTEXITCODE -ne 0) { throw "Publishing didn't work" }
Write-Host "`nPUBLISHED $version. Link for the team:" -ForegroundColor Green
Write-Host "https://github.com/$($channel.repo)/releases/latest/download/Install-Coconut-Studio.cmd"
if ($noMac) { return }
Write-Host "Mac (M1 or newer), pasted into Terminal:"
Write-Host "curl -fsSL https://github.com/$($channel.repo)/releases/latest/download/install-mac.sh | bash`n"
