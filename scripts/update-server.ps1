param(
  [Parameter(Mandatory = $false)]
  [Alias("Host")]
  [string]$ServerHost = "YOUR_SERVER_IP",

  [Parameter(Mandatory = $false)]
  [string]$User = "YOUR_SSH_USER",

  [Parameter(Mandatory = $false)]
  [int]$Port = 22,

  # Optional path to an SSH private key. If omitted, ssh-agent / default keys are used.
  [Parameter(Mandatory = $false)]
  [string]$KeyPath = "",

  # Remote install paths (matches DEPLOY_LINUX.md defaults).
  [Parameter(Mandatory = $false)]
  [string]$RemoteAppDir = "/opt/imapsyc-ui",

  [Parameter(Mandatory = $false)]
  [string]$RemoteWebDir = "/var/www/imapsyc-ui",

  # Service name to restart after updating backend files.
  [Parameter(Mandatory = $false)]
  [string]$ServiceName = "imapsyc-ui",

  # If set, skips `sudo systemctl restart ...` and UI copy to $RemoteWebDir.
  [Parameter(Mandatory = $false)]
  [switch]$NoSudo
)

$ErrorActionPreference = "Stop"

function Require-Command([string]$Name) {
  if (-not (Get-Command $Name -ErrorAction SilentlyContinue)) {
    throw "Missing required command '$Name'. Install OpenSSH client (ssh/scp) and ensure it's on PATH."
  }
}

Require-Command "ssh"
Require-Command "scp"

$root = Resolve-Path (Join-Path $PSScriptRoot "..")

$sshArgs = @("-p", "$Port")
$scpArgs = @("-P", "$Port", "-r")
if ($KeyPath -and $KeyPath.Trim()) {
  $sshArgs += @("-i", $KeyPath)
  $scpArgs += @("-i", $KeyPath)
}

$target = "$User@$ServerHost"

Write-Host "Updating $target ..."
Write-Host " - App dir: $RemoteAppDir (sync-mail-ui)"
Write-Host " - Web dir: $RemoteWebDir (sync-mail-ui)"

# Stage files under /tmp on the server, then install with sudo.
$stage = (& ssh @sshArgs $target "mktemp -d /tmp/sync-mail-ui-upload.XXXXXX").Trim()
if (-not $stage.StartsWith("/tmp/")) {
  throw "Unexpected staging directory from remote: '$stage'"
}
$remoteStageDest = "$($target):$stage/"

# Upload backend (avoid uploading __pycache__/ and *.pyc) + UI assets to staging.
& ssh @sshArgs $target "mkdir -p '$stage/server'" | Out-Null
& scp @scpArgs (Join-Path $root "server\\app.py") "$($target):$stage/server/"
& scp @scpArgs (Join-Path $root "server\\config.py") "$($target):$stage/server/"
& scp @scpArgs (Join-Path $root "server\\imapsync_runner.py") "$($target):$stage/server/"
& scp @scpArgs (Join-Path $root "server\\storage.py") "$($target):$stage/server/"
& scp @scpArgs (Join-Path $root "server\\__init__.py") "$($target):$stage/server/"
& scp @scpArgs (Join-Path $root "server\\requirements.txt") "$($target):$stage/server/"
& scp @scpArgs (Join-Path $root "sync-mail.html") $remoteStageDest
& scp @scpArgs (Join-Path $root "10507049.png") $remoteStageDest
& scp @scpArgs (Join-Path $root "scripts\\ms-token.html") $remoteStageDest
& scp @scpArgs (Join-Path $root "scripts\\msal-browser.min.js") $remoteStageDest
& ssh @sshArgs $target "mkdir -p '$stage/ms' '$stage/gl'" | Out-Null
& scp @scpArgs (Join-Path $root "ms\\index.html") "$($target):$stage/ms/"
& scp @scpArgs (Join-Path $root "scripts\\google-token.html") $remoteStageDest
& scp @scpArgs (Join-Path $root "gl\\index.html") "$($target):$stage/gl/"

if (-not $NoSudo) {
  # Update the served UI and restart backend service.
  $remoteCmd = @"
set -e
stage='$stage'
sudo install -o www-data -g www-data -m 755 -d '$RemoteAppDir' '$RemoteAppDir/server'
sudo install -o www-data -g www-data -m 644 "\$stage/server/app.py" '$RemoteAppDir/server/app.py'
sudo install -o www-data -g www-data -m 644 "\$stage/server/config.py" '$RemoteAppDir/server/config.py'
sudo install -o www-data -g www-data -m 644 "\$stage/server/imapsync_runner.py" '$RemoteAppDir/server/imapsync_runner.py'
sudo install -o www-data -g www-data -m 644 "\$stage/server/storage.py" '$RemoteAppDir/server/storage.py'
sudo install -o www-data -g www-data -m 644 "\$stage/server/__init__.py" '$RemoteAppDir/server/__init__.py'
sudo install -o www-data -g www-data -m 644 "\$stage/server/requirements.txt" '$RemoteAppDir/server/requirements.txt'
sudo install -o www-data -g www-data -m 644 "\$stage/sync-mail.html" '$RemoteAppDir/sync-mail.html'
sudo install -o www-data -g www-data -m 644 "\$stage/10507049.png" '$RemoteAppDir/10507049.png'
sudo install -o www-data -g www-data -m 644 "\$stage/ms-token.html" '$RemoteAppDir/ms-token.html'
sudo install -o www-data -g www-data -m 644 "\$stage/msal-browser.min.js" '$RemoteAppDir/msal-browser.min.js'
sudo install -o www-data -g www-data -m 644 "\$stage/google-token.html" '$RemoteAppDir/google-token.html'
sudo rm -rf '$RemoteAppDir/ms' '$RemoteAppDir/gl' '$RemoteWebDir/ms' '$RemoteWebDir/gl'
sudo install -o www-data -g www-data -m 755 -d '$RemoteAppDir/ms' '$RemoteAppDir/gl'
sudo install -o www-data -g www-data -m 644 "\$stage/ms/index.html" '$RemoteAppDir/ms/index.html'
sudo install -o www-data -g www-data -m 644 "\$stage/gl/index.html" '$RemoteAppDir/gl/index.html'
sudo mkdir -p '$RemoteWebDir' # Ensure the web directory exists
sudo cp '$RemoteAppDir/sync-mail.html' '$RemoteWebDir/index.html'
sudo cp '$RemoteAppDir/10507049.png' '$RemoteWebDir/10507049.png'
sudo mkdir -p '$RemoteWebDir/tools'
sudo cp '$RemoteAppDir/ms-token.html' '$RemoteWebDir/tools/ms-token.html'
sudo cp '$RemoteAppDir/msal-browser.min.js' '$RemoteWebDir/tools/msal-browser.min.js'
sudo cp '$RemoteAppDir/google-token.html' '$RemoteWebDir/tools/google-token.html'
sudo install -o www-data -g www-data -m 755 -d '$RemoteWebDir/ms' '$RemoteWebDir/gl'
sudo cp '$RemoteAppDir/ms/index.html' '$RemoteWebDir/ms/index.html'
sudo cp '$RemoteAppDir/gl/index.html' '$RemoteWebDir/gl/index.html'
sudo systemctl restart '$ServiceName' # Restart the backend service
sudo systemctl --no-pager --full status '$ServiceName' | head -n 40 # Show service status
sudo rm -rf "\$stage"
"@
  # `sudo` usually requires a TTY for password entry.
  & ssh @sshArgs -t $target $remoteCmd
} else {
  Write-Host "Skipped sudo steps (-NoSudo)."
  Write-Host "Files uploaded to $stage on the server."
  Write-Host "To apply them, run on the server:"
  Write-Host "  sudo install -o www-data -g www-data -m 755 -d '$RemoteAppDir' '$RemoteAppDir/server'" # Create app directories
  Write-Host "  sudo cp -r '$stage/server/.' '$RemoteAppDir/server/'"
  Write-Host "  sudo cp '$stage/sync-mail.html' '$RemoteAppDir/sync-mail.html'"
  Write-Host "  sudo cp '$stage/10507049.png' '$RemoteAppDir/10507049.png'"
  Write-Host "  sudo cp '$stage/ms-token.html' '$RemoteAppDir/ms-token.html'"
  Write-Host "  sudo cp '$stage/msal-browser.min.js' '$RemoteAppDir/msal-browser.min.js'"
  Write-Host "  sudo cp '$stage/google-token.html' '$RemoteAppDir/google-token.html'"
  Write-Host "  sudo rm -rf '$RemoteAppDir/ms' '$RemoteAppDir/gl' '$RemoteWebDir/ms' '$RemoteWebDir/gl'"
  Write-Host "  sudo mkdir -p '$RemoteAppDir/ms' '$RemoteAppDir/gl'"
  Write-Host "  sudo cp '$stage/ms/index.html' '$RemoteAppDir/ms/index.html'"
  Write-Host "  sudo cp '$stage/gl/index.html' '$RemoteAppDir/gl/index.html'"
  Write-Host "  sudo cp '$RemoteAppDir/sync-mail.html' '$RemoteWebDir/index.html'"
  Write-Host "  sudo mkdir -p '$RemoteWebDir/tools'"
  Write-Host "  sudo cp '$RemoteAppDir/ms-token.html' '$RemoteWebDir/tools/ms-token.html'"
  Write-Host "  sudo cp '$RemoteAppDir/msal-browser.min.js' '$RemoteWebDir/tools/msal-browser.min.js'"
  Write-Host "  sudo cp '$RemoteAppDir/google-token.html' '$RemoteWebDir/tools/google-token.html'"
  Write-Host "  sudo mkdir -p '$RemoteWebDir/ms' '$RemoteWebDir/gl'"
  Write-Host "  sudo cp '$RemoteAppDir/ms/index.html' '$RemoteWebDir/ms/index.html'"
  Write-Host "  sudo cp '$RemoteAppDir/gl/index.html' '$RemoteWebDir/gl/index.html'"
  Write-Host "  sudo systemctl restart '$ServiceName'" # Restart the backend service
}

Write-Host "Done."
