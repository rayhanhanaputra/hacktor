# Deploying hacktor on a VPS (Ubuntu 24.04)

hacktor runs Claude Code, Codex and Docker on the server, so give it its own Linux user and
keep the app itself bound to localhost behind Caddy (HTTPS).

**Sizing:** 4+ vCPU, 8+ GB RAM and 60+ GB disk for userspace audits. For Linux-kernel
audits: 8 vCPU, 16 GB RAM and 150+ GB disk (each cached KASAN build is several GB). An
x86_64 VPS with nested virtualisation (`/dev/kvm`) makes kernel PoCs much faster.

## 1. System packages

```bash
sudo apt update && sudo apt install -y git python3-venv python3-pip curl ca-certificates debian-keyring debian-archive-keyring apt-transport-https sqlite3
# Docker
curl -fsSL https://get.docker.com | sudo sh
# Node.js 22 LTS
curl -fsSL https://deb.nodesource.com/setup_22.x | sudo -E bash - && sudo apt install -y nodejs
# Caddy (automatic HTTPS)
curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/gpg.key' | sudo gpg --dearmor -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt' | sudo tee /etc/apt/sources.list.d/caddy-stable.list
sudo apt update && sudo apt install -y caddy
```

## 2. Service user and code

```bash
sudo useradd -m -s /bin/bash hacktor
sudo usermod -aG docker hacktor
[ -e /dev/kvm ] && sudo usermod -aG kvm hacktor          # kernel PoCs use KVM when available
sudo mkdir -p /opt/hacktor && sudo chown hacktor:hacktor /opt/hacktor
sudo -iu hacktor git clone https://github.com/rayhanhanaputra/hacktor.git /opt/hacktor
```
(For a private fork, use a deploy key or `gh auth login`.)

## 3. Engines: log in as the `hacktor` user

Easiest: skip the shell steps below and sign both engines in from the dashboard, under
**Settings → Engines** (Claude: subscription sign-in, or a pasted token; Codex: device code). The
CLIs still have to be installed for the `hacktor` user.

```bash
sudo -iu hacktor
npm config set prefix ~/.npm-global
# install Claude Code and Codex per their docs, then:
claude            # complete /login once, then exit
codex login       # use device auth on a headless server; Daybreak needs your hardware key
exit
```

## 4. Configure, create the account, start

```bash
sudo cp /opt/hacktor/deploy/hacktor.env.example /etc/hacktor.env
sudo nano /etc/hacktor.env                      # set HACKTOR_PUBLIC_URL=https://your-domain
sudo chmod 600 /etc/hacktor.env

sudo -iu hacktor /opt/hacktor/scripts/create-user.sh admin   # prompts for the password

sudo cp /opt/hacktor/deploy/hacktor.service /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now hacktor
journalctl -u hacktor -f                        # wait for "hacktor running"
```

## 5. HTTPS

Point your domain's DNS A record at the VPS, then:

```bash
sudo cp /opt/hacktor/deploy/Caddyfile /etc/caddy/Caddyfile
sudo sed -i 's/hacktor.example.com/your-domain/' /etc/caddy/Caddyfile
sudo systemctl reload caddy
sudo ufw allow 22,80,443/tcp && sudo ufw enable  # only SSH + HTTPS exposed
```

Open `https://your-domain`, log in, and use the Dashboard checklist to **Build sandbox
image** (and **Build kernel image** for kernel audits).

## 6. Backups

```bash
sudo -iu hacktor crontab -e
# add:
15 3 * * * /opt/hacktor/deploy/backup.sh >> /opt/hacktor/backend/data/backup.log 2>&1
```
Copy `backend/data/backups/` off the server regularly (it contains findings and password hashes).

## Updating

```bash
sudo -iu hacktor git -C /opt/hacktor pull
sudo systemctl restart hacktor                  # start.sh reinstalls deps if needed and rebuilds the dashboard
```
Audits that are running during a restart are marked as interrupted; use **Re-run on latest**.

## Tests

```bash
cd /opt/hacktor/backend && .venv/bin/pip install -r requirements-dev.txt && .venv/bin/python tests/run_all.py
```
On the server, run them as the `hacktor` user after building the sandbox image: the Docker test then
checks that PoCs can build inside the sandbox under that user's uid. CI (`.github/workflows/ci.yml`)
runs the same tests (on Python 3.12 and 3.14), plus the dashboard type-check, lint and build, on every
pull request, or by hand from the Actions tab.

## Notifications and disk

Settings → **Notifications**: a Slack/Discord webhook or a Telegram bot, for finished audits and
reproduced vulnerabilities. Set `HACKTOR_PUBLIC_URL` so the messages link to the dashboard.
Settings → **Storage** shows disk use and deletes old clones and kernel build caches.
