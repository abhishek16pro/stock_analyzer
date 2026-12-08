# Deploying to a Linux server

The steps assume a fresh **Ubuntu 24.04** server with a user that can `sudo`.
Every block is copy-paste. Commands marked **(laptop)** run in PowerShell on your Windows machine.
Everything else runs on the server over SSH.

## What you need

| | Minimum | Better |
|---|---|---|
| Server | 4 vCPU, 8 GB RAM, 40 GB SSD | 8 vCPU, 16 GB RAM (sweeps run one process per core, up to 10) |
| OS | Ubuntu 24.04 LTS (ships Python 3.12) | India region (e.g. Mumbai) for low latency to Fyers |
| Software | Docker + Compose, Python 3.12, Node.js 22, nginx (only for step 9B) | |
| Accounts | Fyers API app + TOTP secret (already in your `.env`) | A domain name (only for step 9B) |

The app itself has **no login screen**, and the Settings page can change your Fyers credentials.
So the UI must never be open to the internet without a password. Step 9 gives you two safe options.

---

## 1. Prepare the server

```bash
sudo apt update && sudo apt -y upgrade
sudo timedatectl set-ntp true                 # TOTP login fails if the clock drifts
sudo timedatectl set-timezone Asia/Kolkata    # optional: log times in IST
sudo ufw allow OpenSSH && sudo ufw --force enable
```

## 2. Install the software

```bash
# Docker (runs Postgres/TimescaleDB + Redis)
curl -fsSL https://get.docker.com | sudo sh

# Python 3.12 + venv, and tools
sudo apt -y install python3.12 python3.12-venv git curl nano

# Node.js 22 LTS (for the Next.js UI)
curl -fsSL https://deb.nodesource.com/setup_22.x | sudo -E bash -
sudo apt -y install nodejs

# check
docker --version && docker compose version && python3.12 --version && node --version
```

## 3. Copy the project to the server

**(laptop)** In PowerShell, from the project folder:

```powershell
cd "C:\Users\abhik\Desktop\My Work\gng\engine"
tar -czf ..\engine.tgz --exclude=node_modules --exclude=.next --exclude=__pycache__ --exclude=*.tsbuildinfo marketdata ui config deploy pyproject.toml docker-compose.yml README.md DEPLOY.md .env.example
scp ..\engine.tgz .env  USER@SERVER_IP:/tmp/
```

Replace `USER@SERVER_IP` with your SSH login. The archive is about 100 KB; the venv, `node_modules`, logs and data are rebuilt on the server.

## 4. Unpack into /opt/engine under its own user

```bash
sudo useradd --system --create-home --home-dir /opt/engine --shell /bin/bash engine
sudo tar -xzf /tmp/engine.tgz -C /opt/engine
sudo mv /tmp/.env /opt/engine/.env
sudo chown -R engine:engine /opt/engine
sudo chmod 600 /opt/engine/.env
rm /tmp/engine.tgz
```

## 5. Set a database password and start Postgres + Redis

Generate a password:

```bash
openssl rand -hex 16
```

Then edit `.env`:

```bash
sudo -u engine nano /opt/engine/.env
```

Add or change these two lines, using the generated password in both places:

```ini
PG_PASSWORD=<the password>
POSTGRES_DSN=postgresql://engine:<the password>@localhost:5434/market
```

Leave `REDIS_URL` and the `FYERS_*` lines as they are. Then start the containers:

```bash
cd /opt/engine
sudo docker compose up -d --wait
```

Postgres and Redis listen on 127.0.0.1 only, and restart automatically after a reboot.

## 6. Install the backend and the UI

```bash
sudo -iu engine          # become the app user (home = /opt/engine)

python3.12 -m venv .venv
.venv/bin/pip install -U pip
.venv/bin/pip install -e ".[binary]"

.venv/bin/python -m marketdata init-db         # create tables
.venv/bin/python -m marketdata login           # must print a successful Fyers login
.venv/bin/python -m marketdata sync-symbols    # stock list for the picker

cd ui
npm ci
npm run build
exit                     # back to your own user
```

## 7. Run both as services (start on boot, restart on crash)

```bash
sudo cp /opt/engine/deploy/marketdata-api.service /opt/engine/deploy/marketdata-ui.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now marketdata-api marketdata-ui
systemctl status marketdata-api marketdata-ui --no-pager
```

Both should show `active (running)`. To check that they answer:

```bash
curl -s http://127.0.0.1:8000/api/backtest/meta | head -c 200; echo
curl -sI http://127.0.0.1:3000 | head -1
```

## 8. Load your stocks

Open the UI (step 9). In **Select stocks**, tick the NIFTY 50 and NIFTY NEXT 50 stocks and save.
Downloading a year of 1-minute data starts straight away. The Fyers rate limit means it takes a few minutes for 100 stocks; watch it on **Logs**.

**Optional: copy your laptop's database instead.** This keeps all backtest runs and sweeps; it is about 1.8 GB.
Do it before step 6's `init-db`, on the empty database.

**(laptop)**
```powershell
docker compose exec -T postgres pg_dump -U engine -Fc -f /tmp/market.dump market
docker compose cp postgres:/tmp/market.dump .\market.dump
scp .\market.dump USER@SERVER_IP:/tmp/
```

**Server**
```bash
cd /opt/engine
sudo docker compose cp /tmp/market.dump postgres:/tmp/market.dump
sudo docker compose exec -T postgres psql -U engine -d market -c "SELECT timescaledb_pre_restore();"
sudo docker compose exec -T postgres pg_restore -U engine -d market --no-owner /tmp/market.dump
sudo docker compose exec -T postgres psql -U engine -d market -c "SELECT timescaledb_post_restore();"
```

If `pg_restore` reports a TimescaleDB version mismatch, skip the copy and download the data fresh as above.

## 9. Open the UI from your laptop

### A. Private, recommended: SSH tunnel

Nothing extra is opened on the server.

**(laptop)**
```powershell
ssh -N -L 3000:127.0.0.1:3000 USER@SERVER_IP
```

Keep that window open and browse to <http://localhost:3000>.

### B. Public through a domain, with a password and HTTPS

First point your domain's DNS A record at the server IP. Then:

```bash
sudo apt -y install nginx apache2-utils certbot python3-certbot-nginx
sudo htpasswd -c /etc/nginx/.htpasswd-engine admin          # choose a strong password
sudo cp /opt/engine/deploy/nginx-engine.conf /etc/nginx/sites-available/engine
sudo sed -i 's/your.domain.com/YOUR_DOMAIN/' /etc/nginx/sites-available/engine
sudo ln -s /etc/nginx/sites-available/engine /etc/nginx/sites-enabled/
sudo nginx -t && sudo systemctl reload nginx
sudo ufw allow 'Nginx Full'
sudo certbot --nginx -d YOUR_DOMAIN                         # free HTTPS certificate, auto-renews
```

Browse to `https://YOUR_DOMAIN` and log in as `admin`.
Never open ports 3000, 8000, 5434 or 6380 in the firewall.

---

## Day-to-day

| Task | Command |
|---|---|
| Status | `systemctl status marketdata-api marketdata-ui` |
| Live logs | `journalctl -u marketdata-api -f` (also `/opt/engine/logs/service.log`) |
| Restart | `sudo systemctl restart marketdata-api marketdata-ui` |
| Stop everything | `sudo systemctl stop marketdata-ui marketdata-api && cd /opt/engine && sudo docker compose stop` |
| Database backup | `cd /opt/engine && sudo docker compose exec -T postgres pg_dump -U engine -Fc -f /tmp/market.dump market && sudo docker compose cp postgres:/tmp/market.dump ~/market-$(date +%F).dump` |

### Updating the code

1. **(laptop)** Repeat step 3, but copy only `..\engine.tgz` this time. That keeps the server's `.env` untouched.
2. On the server:

```bash
sudo tar -xzf /tmp/engine.tgz -C /opt/engine && sudo chown -R engine:engine /opt/engine
sudo -iu engine bash -c 'cd /opt/engine && .venv/bin/pip install -e ".[binary]" -q && .venv/bin/python -m marketdata init-db && cd ui && npm ci && npm run build'
sudo systemctl restart marketdata-api marketdata-ui
```

## Troubleshooting

| Symptom | Fix |
|---|---|
| `login` fails with an OTP or TOTP error | Server clock is off: run `timedatectl`, which should show *System clock synchronized: yes*. Also check the `FYERS_*` values in `.env`. |
| `docker compose up` says the port is in use | Change `PG_PORT` / `REDIS_PORT` in `.env`, and the port in `POSTGRES_DSN` / `REDIS_URL` to match. |
| UI shows "Postgres unavailable" | `sudo docker compose ps` in `/opt/engine`. The password in `POSTGRES_DSN` must equal `PG_PASSWORD` *as it was when the database was first created*. Changing it later needs `ALTER USER engine PASSWORD '...'`. |
| NIFTY 50 / NEXT 50 missing from the Universe list | niftyindices.com sometimes blocks cloud IPs. Use step 8's database copy, or pick the stocks with the custom picker. |
| UI page loads but every API call gives 403 | Browse through the tunnel or nginx, not straight to port 8000. The API only answers requests that come through the UI. |
| A sweep makes the server sluggish | Expected: it uses up to 10 cores. Use a bigger server or run sweeps outside market hours. |
| Placing orders later | Data APIs work from any server. For order APIs, Fyers/SEBI rules need the server's **static IP** registered in the Fyers dashboard. |
