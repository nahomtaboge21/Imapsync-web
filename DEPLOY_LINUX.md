# Deploy on Linux (nginx + FastAPI backend + imapsync)

Target server: `YOUR_SERVER_IP`
This document outlines the deployment process for the `imapsyc-ui` application.
This repo contains:
- `sync-mail.html` (static UI)
- `server/app.py` (backend API that runs `imapsync`)

## 0) Security notes (read first)

- **Do not expose** the backend API to the public internet without HTTPS + firewall.
- Set a strong admin password and keep it private.
- This backend currently passes IMAP passwords on the `imapsync` command line. For best security, migrate to `--passfile1/--passfile2` (recommended) and/or a secrets store.

## 1) Install imapsync on the server

### Option A (recommended): use distro package (if available)

On Ubuntu/Debian:
```bash
sudo apt update
sudo apt install -y imapsync
which imapsync
imapsync --version
```

### Option B: build/run from GitHub

Clone:
```bash
sudo apt update
sudo apt install -y git
git clone https://github.com/imapsync/imapsync.git
cd imapsync
```

`imapsync` is Perl-based and needs dependencies. Follow the upstream instructions for your distro.

## 2) Install backend dependencies (Python)

```bash
sudo apt update
sudo apt install -y python3 python3-venv

sudo mkdir -p /opt/imapsyc-ui
sudo chown -R $USER:$USER /opt/imapsyc-ui

cd /opt/imapsyc-ui
# copy imapsyc-mailsync.html + server/ from your dev machine into here

python3 -m venv .venv
source .venv/bin/activate
pip install -r server/requirements.txt
```

## 3) Configure environment

Create `/etc/imapsyc-ui.env`:
```bash
IMAPSYNC_UI_DATA_DIR=/var/lib/imapsyc-ui
IMAPSYNC_BIN=/usr/bin/imapsync
IMAPSYNC_UI_MAX_WORKERS=2
IMAPSYNC_UI_ADMIN_USER=YOUR_SSH_USER
IMAPSYNC_UI_ADMIN_PASSWORD=CHANGE_ME
IMAPSYNC_UI_SESSION_TTL=43200
```

## 4) systemd service (backend)

Create `/etc/systemd/system/imapsyc-ui.service`:
```ini
[Unit]
Description=imapsyc-ui backend
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=www-data
Group=www-data
WorkingDirectory=/opt/imapsyc-ui
EnvironmentFile=/etc/imapsyc-ui.env
ExecStart=/opt/imapsyc-ui/.venv/bin/uvicorn server.app:app --host 127.0.0.1 --port 8787
Restart=always
RestartSec=2

[Install]
WantedBy=multi-user.target
```

Then:
```bash
sudo mkdir -p /var/lib/imapsyc-ui
sudo chown -R www-data:www-data /var/lib/imapsyc-ui

The backend will create:
- `/var/lib/imapsyc-ui/LOG_imapsync/` (imapsync log files)
- `/var/lib/imapsyc-ui/tmp/` (imapsync temp)

sudo systemctl daemon-reload
sudo systemctl enable --now imapsyc-ui
sudo systemctl status imapsyc-ui --no-pager
```

## 5) nginx (static UI + reverse proxy /api)

```bash
sudo apt install -y nginx
```

Put UI files here:
```bash
sudo mkdir -p /var/www/imapsyc-ui
sudo cp /opt/imapsyc-ui/sync-mail.html /var/www/imapsyc-ui/index.html
sudo cp /opt/imapsyc-ui/10507049.png /var/www/imapsyc-ui/
sudo chown -R www-data:www-data /var/www/imapsyc-ui
```

Create `/etc/nginx/sites-available/imapsyc-ui`:
```nginx
server {
  listen 80;
  server_name YOUR_SERVER_IP;

  root /var/www/imapsyc-ui;
  index index.html;

  location / {
    try_files $uri $uri/ /index.html;
  }

  location /api/ {
    proxy_pass http://127.0.0.1:8787;
    proxy_set_header Host $host;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto $scheme;
  }
}
```

Enable it:
```bash
sudo ln -sf /etc/nginx/sites-available/imapsyc-ui /etc/nginx/sites-enabled/imapsyc-ui
sudo nginx -t
sudo systemctl reload nginx
```

## 6) Configure the UI

Open:
- `http://YOUR_SERVER_IP/`

Login is handled by the backend:
- Admin user is created from `IMAPSYNC_UI_ADMIN_USER` + `IMAPSYNC_UI_ADMIN_PASSWORD`
- Browser keeps a secure HTTP-only session cookie after login (no browser popup)

## 7) Firewall (strongly recommended)

Allow only what you need:
- Allow `80/443` (nginx)
- Keep `8787` closed (backend is localhost anyway)

## 8) Updating the server (from Windows dev machine)

This repo includes a simple PowerShell updater that copies `server/` + UI assets to the target host and restarts the backend service:

```powershell
.\scripts\update-server.ps1 -Host YOUR_SERVER_IP -User YOUR_SSH_USER
```

It also publishes the token helper under nginx static files:
- `/tools/ms-token.html`
- `/tools/msal-browser.min.js`
- `/ms` (short redirect link)
- `/tools/google-token.html`
- `/gl` (short redirect link)

If you use a specific SSH key:
```powershell
.\scripts\update-server.ps1 -Host YOUR_SERVER_IP -User YOUR_SSH_USER -KeyPath C:\path\to\id_rsa
```

To only upload files (no `sudo`/restart):
```powershell
.\scripts\update-server.ps1 -NoSudo
```

If you want the server to update automatically whenever you change files locally:
```powershell
.\scripts\watch-deploy.ps1 -Host YOUR_SERVER_IP -User YOUR_SSH_USER -DeployNow
```
