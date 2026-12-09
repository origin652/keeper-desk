====================================================================
  Keeper Desk · Linux Headless Core Server (amd64 / arm64)
====================================================================

This standalone binary bundles the FastAPI CoC 7e rules engine,
in-process HTTP MCP servers, Cloudflare E2EE remote relay host,
and the complete React Web UI.

Quick Start (3 steps):

1. Install & sign in to the official `agy` CLI on this Linux machine:
     ./keeper-server --check-acp
     ./keeper-server --login-acp
   (If your network requires a proxy, add: --proxy http://127.0.0.1:7890)

2. Pair with your Cloudflare Worker & start the E2EE Relay:
     ./keeper-server \
       --host 0.0.0.0 \
       --port 8765 \
       --data-dir ~/.local/share/KeeperDesk \
       --device-name "My-Linux-Core" \
       --pairing-code "KDSYNC1:..." \
       --relay
   (After the first run, `--pairing-code` is persisted in sync_config.json
    and you only need `--relay` on subsequent runs.)

3. Connect from any device:
   - Android APK (`KeeperDesk-Android.apk`): paste the same `KDSYNC1:...` code.
   - Any PC / Mobile Browser (Remote): open your Cloudflare Worker URL and paste `KDSYNC1:...`.
   - LAN / Reverse Proxy Browser: open `http://<your-linux-ip>:8765` directly.

For 24/7 background operation, edit `keeper-desk.service` and install it under
`/etc/systemd/system/keeper-desk.service`, then run:
  sudo systemctl daemon-reload
  sudo systemctl enable --now keeper-desk
