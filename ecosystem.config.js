// PM2 config for the Python backend (collector + API on 127.0.0.1:8000).
// Uses the virtualenv's python directly, so no `source .venv/bin/activate` is needed.
const path = require("path");
const isWin = process.platform === "win32";

module.exports = {
  apps: [
    {
      name: "Stock-Analyzer-API",
      cwd: __dirname,                       // .env and config/ are read from here
      script: path.join(__dirname, isWin ? ".venv/Scripts/python.exe" : ".venv/bin/python"),
      args: "-m marketdata serve",
      interpreter: "none",                  // run python itself, not through node
      env: {
        PYTHONUNBUFFERED: "1"              // logs show up in `pm2 logs` immediately
      },
      kill_signal: "SIGINT",               // lets the service close the websocket and flush data
      kill_timeout: 30000,
      autorestart: true,
      restart_delay: 5000
    }
  ]
};
