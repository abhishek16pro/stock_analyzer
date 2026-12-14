# Deploying to a server (venv + npm + PM2)

| Part | Runs as | Address |
|---|---|---|
| Backend (Python) | `python -m marketdata serve` from `.venv` | 127.0.0.1:8000, internal only |
| Frontend (Next.js) | `next start` | 0.0.0.0:9000, open this in the browser |
| Postgres + Redis | Docker (`docker-compose.yml`) | 127.0.0.1:5434 / 127.0.0.1:6380 |

The frontend forwards `/api` calls to the backend, so **port 9000 is the only one to open**.
The app has no login screen, and its Settings page can change your Fyers keys, so open port 9000 only to your own IP.

Commands are for Ubuntu. For a Windows server, see the last section.

---

## 1. Install the requirements (one time only)

```bash
sudo apt update
sudo apt -y install python3.12 python3.12-venv
curl -fsSL https://get.docker.com | sudo sh
curl -fsSL https://deb.nodesource.com/setup_22.x | sudo -E bash -
sudo apt -y install nodejs
sudo npm install -g pm2
```

## 2. Copy the project to the server

Copy the project folder and your `.env` (database and Redis addresses only) to the server. Leave out `.venv`, `ui/node_modules`, `ui/.next`, `data` and `logs`, because they are rebuilt on the server.

## 3. Start Postgres + Redis

```bash
cd /path/to/engine
sudo docker compose up -d --wait
```

The containers restart on their own after a reboot.

## 4. Backend setup (one time only)

```bash
cd /path/to/engine
python3.12 -m venv .venv
source .venv/bin/activate
pip install -e ".[binary]"
python -m marketdata init-db
deactivate
```

## 5. Frontend setup (one time only)

```bash
cd /path/to/engine/ui
npm ci
npm run build
```

## 6. Start both with PM2

Start the backend from the project folder, because it reads `.env` and `config/` from there:

```bash
cd /path/to/engine
pm2 start .venv/bin/python --name engine-api --interpreter none -- -m marketdata serve
```

Then start the frontend on port 9000:

```bash
cd /path/to/engine/ui
pm2 start node_modules/next/dist/bin/next --name engine-ui -- start -H 0.0.0.0 -p 9000
```

Open `http://SERVER_IP:9000`, go to **Settings**, enter the Fyers keys and click **Save & test login**.
The keys are saved in Postgres (table `app_settings`), not in `.env`.

## 7. Start on reboot (one time only)

```bash
pm2 save
pm2 startup
```

`pm2 startup` prints a `sudo env PATH=...` command. Copy that command and run it.

## 8. Open port 9000 to your own IP only

```bash
sudo ufw allow OpenSSH
sudo ufw allow from YOUR_IP to any port 9000
sudo ufw --force enable
```

---

## Behind nginx with two subdomains

Replace `frontend.yourdomain.com` and `backend.yourdomain.com` below with your real subdomains.
Both DNS A records must point at this server.

| Subdomain | Goes to |
|---|---|
| `frontend.yourdomain.com` | Next.js UI, 127.0.0.1:9000. Its `/api` calls reach the backend internally. |
| `backend.yourdomain.com` | Python API, 127.0.0.1:8000, for direct API access |

If you use this setup, skip step 8; nginx replaces it.

**1. Run the frontend on 127.0.0.1**, so nginx is the only way in:

```bash
pm2 delete engine-ui
cd /path/to/engine/ui
pm2 start node_modules/next/dist/bin/next --name engine-ui -- start -H 127.0.0.1 -p 9000
pm2 save
```

**2. Frontend site.** Create the file:

```bash
sudo tee /etc/nginx/sites-available/engine-frontend.conf > /dev/null <<'CONF'
server {
    listen 80;
    listen [::]:80;
    server_name frontend.yourdomain.com;

    location / {
        proxy_pass http://127.0.0.1:9000;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection "upgrade";
        proxy_read_timeout 300s;
    }
}
CONF
```

**3. Backend site.** Create the file:

```bash
sudo tee /etc/nginx/sites-available/engine-backend.conf > /dev/null <<'CONF'
server {
    listen 80;
    listen [::]:80;
    server_name backend.yourdomain.com;

    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_http_version 1.1;
        # The API only answers Host 127.0.0.1/localhost. Without this line every call returns 403.
        proxy_set_header Host 127.0.0.1;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_read_timeout 300s;
    }
}
CONF
```

**4. Enable both and reload nginx:**

```bash
sudo ln -s /etc/nginx/sites-available/engine-frontend.conf /etc/nginx/sites-enabled/
sudo ln -s /etc/nginx/sites-available/engine-backend.conf  /etc/nginx/sites-enabled/
sudo rm -f /etc/nginx/sites-enabled/engine.conf      # old port-8080 site, if you created it
sudo nginx -t && sudo systemctl reload nginx
sudo ufw allow 'Nginx Full'
```

**5. Test it:**

```bash
curl -I http://frontend.yourdomain.com
curl http://backend.yourdomain.com/api/backtest/meta | head -c 200; echo
```

Open `http://frontend.yourdomain.com` in the browser.

### Direct backend calls

GET requests work as they are.
POST and DELETE need the header `X-Requested-With: marketdata-ui`, otherwise they return 403:

```bash
curl -X POST http://backend.yourdomain.com/api/...      -H "X-Requested-With: marketdata-ui" -H "Content-Type: application/json" -d '{...}'
```

### HTTPS later (optional)

This works the same way as your other sites:

```bash
sudo certbot --nginx -d frontend.yourdomain.com -d backend.yourdomain.com
```

## Everyday commands

```bash
pm2 ls                              # status
pm2 logs engine-api                 # backend logs (Ctrl+C to exit)
pm2 logs engine-ui                  # frontend logs
pm2 restart engine-api engine-ui
pm2 stop engine-api engine-ui
```

## After updating the code

```bash
# backend
cd /path/to/engine
.venv/bin/pip install -e ".[binary]"
.venv/bin/python -m marketdata init-db
pm2 restart engine-api

# frontend
cd /path/to/engine/ui
npm ci
npm run build
pm2 restart engine-ui
```

## Windows server

Use the same steps with these changes:

- Install Python 3.12, Node.js 22 and Docker Desktop with their installers, then run `npm install -g pm2`.
- Backend setup uses `py -3.12 -m venv .venv`, `.\.venv\Scripts\activate` and `pip install -e .` (without `[binary]`).
- Start the backend with:
  ```powershell
  pm2 start .venv\Scripts\python.exe --name engine-api --interpreter none -- -m marketdata serve
  ```
- `pm2 startup` does not work on Windows. Run `pm2 save` once, and `pm2 resurrect` after each reboot.

## Troubleshooting

| Problem | Fix |
|---|---|
| `login` fails with an OTP error | Server clock is off: run `sudo timedatectl set-ntp true`. Also check the keys on the Settings page. |
| UI shows "Postgres unavailable" | Run `sudo docker compose ps` in the project folder. The containers must be *healthy*. |
| `login` fails with HTTP 429 | Fyers is blocking the server's IP after too many login attempts. Run `pm2 stop engine-api`, wait 30–60 minutes, then try one login. The engine now pauses automatic logins after a failure. |
| Port 5434 or 6380 already in use | Set `PG_PORT` / `REDIS_PORT` in `.env`, and change the port in `POSTGRES_DSN` / `REDIS_URL` to match. |
| API calls return 403 | The backend site needs `proxy_set_header Host 127.0.0.1;`. POST/DELETE calls also need the header `X-Requested-With: marketdata-ui`. |
| NIFTY 50 / NEXT 50 missing from the Universe list | niftyindices.com sometimes blocks cloud IPs. Choose the stocks with the custom picker instead. |
