====================================================================
  Keeper Desk · Linux Headless Core Server (amd64 / arm64)
====================================================================

Default security model: ZERO EXTERNAL PORTS (relay-only mode).
By default, `keeper-server` binds NO external network interface and
does NOT occupy port 8765 — it only allocates an ephemeral internal
127.0.0.1 loopback socket for local `agy` HTTP MCP callbacks and
connects outbound to your self-hosted Cloudflare E2EE Relay.

Quick Start (3 steps):

1. Install & sign in to the official `agy` CLI on this Linux machine:
     ./keeper-server --check-acp
     ./keeper-server --login-acp
   (If your network requires a proxy, add: --proxy http://127.0.0.1:7890)

2. Pair with your Cloudflare Worker (zero external ports):
     ./keeper-server \
       --data-dir ~/.local/share/KeeperDesk \
       --device-name "My-Linux-Core" \
       --pairing-code "KDSYNC1:..."
   (After the first run, `--pairing-code` is persisted in sync_config.json
    and subsequent runs only need `./keeper-server`!)

   Optional LAN Web UI: if you explicitly want to open a local/LAN web port,
   pass `--host 0.0.0.0 --port 8765` (or `--web` for 127.0.0.1:8765).

3. Connect from any device:
   - Android APK (`KeeperDesk-Android.apk`): paste the same `KDSYNC1:...` code.
   - Any PC / Mobile Browser: open your Cloudflare Worker URL and paste `KDSYNC1:...`.

For 24/7 background operation, edit `keeper-desk.service` and install it under
`/etc/systemd/system/keeper-desk.service`, then run:
  sudo systemctl daemon-reload
  sudo systemctl enable --now keeper-desk
