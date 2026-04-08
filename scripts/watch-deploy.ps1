param(
  [Parameter(Mandatory = $false)]
  [Alias("Host")]
  [string]$ServerHost = "YOUR_SERVER_IP",

  [Parameter(Mandatory = $false)]
  [string]$User = "YOUR_SSH_USER",

  [Parameter(Mandatory = $false)]
  [int]$Port = 22,

  [Parameter(Mandatory = $false)]
  [string]$KeyPath = "",

  [Parameter(Mandatory = $false)]
  [string]$RemoteAppDir = "/opt/imapsyc-ui",

  [Parameter(Mandatory = $false)]
  [string]$RemoteWebDir = "/var/www/imapsyc-ui",

  [Parameter(Mandatory = $false)]
  [string]$ServiceName = "imapsyc-ui",

  [Parameter(Mandatory = $false)]
  [switch]$NoSudo,

  # How often to check for file changes
  [Parameter(Mandatory = $false)]
  [int]$IntervalSeconds = 2,

  # Deploy immediately once, then continue watching
  [Parameter(Mandatory = $false)]
  [switch]$DeployNow
)

$ErrorActionPreference = "Stop"

function Get-Fingerprint([string]$Root) {
  $items = New-Object System.Collections.Generic.List[string]

  $serverDir = Join-Path $Root "server"
  if (Test-Path $serverDir) {
    Get-ChildItem -Path $serverDir -Recurse -File -Force |
      Sort-Object -Property FullName |
      ForEach-Object {
        $items.Add("$($_.FullName)|$($_.Length)|$($_.LastWriteTimeUtc.Ticks)")
      }
  }

  foreach ($p in @("sync-mail.html", "10507049.png", "DEPLOY_LINUX.md")) {
    $fp = Join-Path $Root $p
    if (Test-Path $fp) {
      $fi = Get-Item $fp -Force
      $items.Add("$($fi.FullName)|$($fi.Length)|$($fi.LastWriteTimeUtc.Ticks)")
    }
  }

  $text = ($items.ToArray() -join "`n")
  $bytes = [System.Text.Encoding]::UTF8.GetBytes($text)
  $sha = [System.Security.Cryptography.SHA256]::Create()
  try {
    ($sha.ComputeHash($bytes) | ForEach-Object { $_.ToString("x2") }) -join ""
  } finally {
    $sha.Dispose()
  }
}

$root = Resolve-Path (Join-Path $PSScriptRoot "..")
$updater = Join-Path $PSScriptRoot "update-server.ps1"
if (-not (Test-Path $updater)) {
  throw "Missing updater script: $updater"
}

$forward = @{
  ServerHost = $ServerHost
  User = $User
  Port = $Port
  RemoteAppDir = $RemoteAppDir
  RemoteWebDir = $RemoteWebDir
  ServiceName = $ServiceName
}
if ($KeyPath -and $KeyPath.Trim()) { $forward["KeyPath"] = $KeyPath }
if ($NoSudo) { $forward["NoSudo"] = $true }

Write-Host "Watching for changes in $root ..."
Write-Host "Deploy target: $User@$ServerHost:$Port"
Write-Host "Interval: ${IntervalSeconds}s (Ctrl+C to stop)"

$last = Get-Fingerprint $root
if ($DeployNow) {
  Write-Host ("[{0}] Deploying (manual)..." -f (Get-Date).ToString("HH:mm:ss"))
  & $updater @forward
  $last = Get-Fingerprint $root
}

while ($true) {
  Start-Sleep -Seconds $IntervalSeconds
  $cur = Get-Fingerprint $root
  if ($cur -ne $last) {
    Write-Host ("[{0}] Change detected. Deploying..." -f (Get-Date).ToString("HH:mm:ss"))
    try {
      & $updater @forward
      $last = $cur
      Write-Host ("[{0}] Deploy complete." -f (Get-Date).ToString("HH:mm:ss"))
    } catch {
      Write-Host ("[{0}] Deploy failed: {1}" -f (Get-Date).ToString("HH:mm:ss"), $_.Exception.Message)
      # Keep watching; next change (or manual fix) will retry.
      $last = Get-Fingerprint $root
    }
  }
}
