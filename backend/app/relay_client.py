"""Outbound Zero-Knowledge E2EE WebSocket Relay Host for Keeper Desk.

Connects the local PC `keeper-backend` outbound to the user's self-hosted
Cloudflare Worker (`RelayHub` Durable Object) so mobile browsers and Android
WebView apps can play remotely without port forwarding or VPN tools.

Security & Multiplexing:
- Authenticates to Worker using `auth_token` derived via HKDF-SHA256 from the
  existing Cloud Sync Key (`sync_crypto.derive_sync_keys`).
- All payloads between Phone <-> PC are AES-256-GCM encrypted (`aad="relay-v1"`,
  uncompressed envelope flag `0x00` for zero-dependency WebCrypto interop).
- Incoming `http_req` envelopes are dispatched in-process against the local
  FastAPI ASGI app (`httpx.ASGITransport`) and restricted strictly to `/api/*`.
- Incoming `ws_sub` envelopes attach lightweight virtual subscribers into
  `ConnectionHub` so live KP streaming & dice events flow seamlessly to phones.
"""

from __future__ import annotations

import asyncio
import base64
import json
import time
import urllib.parse
import uuid
from typing import Any, Callable

import httpx

from app.sync_crypto import decrypt_bytes, derive_sync_keys, encrypt_bytes

RELAY_AAD = "relay-v1"
MAX_CHUNK_CHARS = 480_000
ALLOWED_REMOTE_PREFIXES = ("/api/",)
FORWARDED_RES_HEADERS = ("content-type", "content-disposition", "cache-control")


def encrypt_relay_json(obj: Any, enc_key: bytes) -> str:
    raw = json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    env = encrypt_bytes(raw, enc_key, aad=RELAY_AAD, compress=False)
    return base64.b64encode(env).decode("ascii")


def decrypt_relay_json(cipher_b64: str, enc_key: bytes) -> Any:
    env = base64.b64decode(cipher_b64.encode("ascii"))
    raw = decrypt_bytes(env, enc_key, aad=RELAY_AAD)
    return json.loads(raw.decode("utf-8"))


def build_relay_host_ws_url(worker_url: str, device_name: str = "") -> str:
    base = worker_url.strip().rstrip("/")
    if base.startswith("https://"):
        ws_base = "wss://" + base[len("https://") :]
    elif base.startswith("http://"):
        ws_base = "ws://" + base[len("http://") :]
    elif base.startswith(("wss://", "ws://")):
        ws_base = base
    else:
        ws_base = "wss://" + base
    qs = urllib.parse.urlencode({"device": (device_name or "Keeper Desk PC")[:64]})
    return f"{ws_base}/relay/host?{qs}"


class _VirtualWsClient:
    """Adapter that lets a remote relayed mobile client subscribe to `ConnectionHub`."""

    def __init__(self, relay: "RelayHostClient", client_id: str, campaign_id: str) -> None:
        self.relay = relay
        self.client_id = client_id
        self.campaign_id = campaign_id

    async def send_json(self, msg: dict[str, Any]) -> None:
        await self.relay.push_ws_event(
            self.client_id,
            self.campaign_id,
            str(msg.get("type") or ""),
            msg.get("payload") if isinstance(msg.get("payload"), dict) else {},
        )


class RelayHostClient:
    """Manages a persistent, auto-reconnecting outbound E2EE tunnel to Cloudflare RelayHub."""

    def __init__(
        self,
        *,
        app_getter: Callable[[], Any],
        hub: Any,
        sync_config_getter: Callable[[], tuple[str, str, str]],
        proxy_getter: Callable[[], str] | None = None,
    ) -> None:
        self._app_getter = app_getter
        self._hub = hub
        self._sync_config_getter = sync_config_getter
        self._proxy_getter = proxy_getter

        self.enabled: bool = False
        self.connected: bool = False
        self.connecting: bool = False
        self.last_error: str = ""
        self.connected_at: float = 0.0

        self._ws: Any = None
        self._enc_key: bytes | None = None
        self._send_lock = asyncio.Lock()
        self._runner_task: asyncio.Task[Any] | None = None
        self._inflight_tasks: set[asyncio.Task[Any]] = set()
        self._connected_clients: set[str] = set()
        # (client_id, campaign_id) -> _VirtualWsClient
        self._virtual_subs: dict[tuple[str, str], _VirtualWsClient] = {}
        # (client_id, msg_id) -> {"total": int, "parts": dict[int, str], "ts": float}
        self._incoming_chunks: dict[tuple[str, str], dict[str, Any]] = {}

    def get_status(self) -> dict[str, Any]:
        worker_url, sync_key, device_name = self._sync_config_getter()
        return {
            "enabled": self.enabled,
            "connected": self.connected,
            "connecting": self.connecting,
            "workerUrl": worker_url,
            "deviceName": device_name,
            "connectedClients": len(self._connected_clients),
            "lastError": self.last_error,
            "connectedAt": self.connected_at,
            "syncConfigured": bool(worker_url and sync_key),
        }

    async def start(self) -> None:
        self.enabled = True
        self.last_error = ""
        if self._runner_task and not self._runner_task.done():
            return
        self._runner_task = asyncio.create_task(self._run_loop())

    async def stop(self) -> None:
        self.enabled = False
        self.connecting = False
        self.connected = False
        self._cleanup_all_subscriptions()
        if self._ws is not None:
            try:
                await self._ws.close()
            except Exception:
                pass
            self._ws = None
        if self._runner_task and not self._runner_task.done():
            self._runner_task.cancel()
            try:
                await self._runner_task
            except (asyncio.CancelledError, Exception):
                pass
        self._runner_task = None
        for t in list(self._inflight_tasks):
            t.cancel()
        self._inflight_tasks.clear()

    async def restart(self) -> None:
        was_enabled = self.enabled
        await self.stop()
        if was_enabled:
            await self.start()

    def _cleanup_client_subscriptions(self, client_id: str) -> None:
        self._connected_clients.discard(client_id)
        for key in [k for k in self._virtual_subs if k[0] == client_id]:
            sub = self._virtual_subs.pop(key, None)
            if sub is not None:
                self._hub.disconnect(key[1], sub)
        for key in [k for k in self._incoming_chunks if k[0] == client_id]:
            self._incoming_chunks.pop(key, None)

    def _cleanup_all_subscriptions(self) -> None:
        for (_, cid), sub in list(self._virtual_subs.items()):
            self._hub.disconnect(cid, sub)
        self._virtual_subs.clear()
        self._connected_clients.clear()
        self._incoming_chunks.clear()

    async def _send_raw_json(self, payload: dict[str, Any]) -> None:
        ws = self._ws
        if ws is None:
            return
        text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        async with self._send_lock:
            if self._ws is None:
                return
            await self._ws.send(text)

    async def _send_encrypted_to_client(self, client_id: str, obj: dict[str, Any]) -> None:
        if not self._enc_key or self._ws is None:
            return
        cipher = encrypt_relay_json(obj, self._enc_key)
        if len(cipher) <= MAX_CHUNK_CHARS:
            await self._send_raw_json({"type": "h2c", "clientId": client_id, "cipher": cipher})
            return
        msg_id = uuid.uuid4().hex[:12]
        total = (len(cipher) + MAX_CHUNK_CHARS - 1) // MAX_CHUNK_CHARS
        for idx in range(total):
            part = cipher[idx * MAX_CHUNK_CHARS : (idx + 1) * MAX_CHUNK_CHARS]
            await self._send_raw_json(
                {
                    "type": "h2c_chunk",
                    "clientId": client_id,
                    "msgId": msg_id,
                    "idx": idx,
                    "total": total,
                    "data": part,
                }
            )

    async def push_ws_event(
        self,
        client_id: str,
        campaign_id: str,
        event_type: str,
        payload: dict[str, Any],
    ) -> None:
        if not self.connected or not self._enc_key:
            return
        try:
            await self._send_encrypted_to_client(
                client_id,
                {
                    "kind": "ws_event",
                    "campaignId": campaign_id,
                    "eventType": event_type,
                    "payload": payload,
                },
            )
        except Exception:
            pass

    async def _dispatch_http_request(self, client_id: str, req: dict[str, Any]) -> None:
        req_id = str(req.get("id") or "")
        method = str(req.get("method") or "GET").upper()
        path = str(req.get("path") or "")
        if not path.startswith(ALLOWED_REMOTE_PREFIXES):
            await self._send_encrypted_to_client(
                client_id,
                {
                    "kind": "http_res",
                    "id": req_id,
                    "status": 403,
                    "headers": {"content-type": "application/json"},
                    "bodyBase64": base64.b64encode(
                        json.dumps({"detail": "仅允许远程访问 /api/* 接口"}).encode("utf-8")
                    ).decode("ascii"),
                },
            )
            return

        req_headers: dict[str, str] = {}
        raw_headers = req.get("headers")
        if isinstance(raw_headers, dict):
            for k, v in raw_headers.items():
                lk = str(k).lower()
                if lk in ("content-type", "accept"):
                    req_headers[str(k)] = str(v)

        body_bytes = b""
        b64 = req.get("bodyBase64")
        if isinstance(b64, str) and b64:
            try:
                body_bytes = base64.b64decode(b64.encode("ascii"))
            except Exception:
                body_bytes = b""

        try:
            app = self._app_getter()
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport,
                base_url="http://127.0.0.1",
                timeout=600.0,
            ) as client:
                resp = await client.request(
                    method=method,
                    url=path,
                    headers=req_headers,
                    content=body_bytes if body_bytes else None,
                )
            res_headers = {
                k.lower(): v
                for k, v in resp.headers.items()
                if k.lower() in FORWARDED_RES_HEADERS
            }
            await self._send_encrypted_to_client(
                client_id,
                {
                    "kind": "http_res",
                    "id": req_id,
                    "status": resp.status_code,
                    "headers": res_headers,
                    "bodyBase64": base64.b64encode(resp.content).decode("ascii"),
                },
            )
        except Exception as exc:
            err_body = json.dumps({"detail": f"远程中继请求执行失败：{exc}"}, ensure_ascii=False).encode("utf-8")
            await self._send_encrypted_to_client(
                client_id,
                {
                    "kind": "http_res",
                    "id": req_id,
                    "status": 502,
                    "headers": {"content-type": "application/json; charset=utf-8"},
                    "bodyBase64": base64.b64encode(err_body).decode("ascii"),
                },
            )

    async def handle_decrypted_client_message(self, client_id: str, msg: dict[str, Any]) -> None:
        self._connected_clients.add(client_id)
        kind = str(msg.get("kind") or "")
        if kind == "http_req":
            task = asyncio.create_task(self._dispatch_http_request(client_id, msg))
            self._inflight_tasks.add(task)
            task.add_done_callback(self._inflight_tasks.discard)
        elif kind == "ws_sub":
            cid = str(msg.get("campaignId") or "").strip()
            if not cid:
                return
            key = (client_id, cid)
            if key not in self._virtual_subs:
                sub = _VirtualWsClient(self, client_id, cid)
                self._virtual_subs[key] = sub
                self._hub.attach_virtual(cid, sub)
        elif kind == "ws_unsub":
            cid = str(msg.get("campaignId") or "").strip()
            if not cid:
                return
            sub = self._virtual_subs.pop((client_id, cid), None)
            if sub is not None:
                self._hub.disconnect(cid, sub)

    async def _handle_wire_frame(self, raw_text: str) -> None:
        if raw_text == "pong":
            return
        try:
            frame = json.loads(raw_text)
        except Exception:
            return
        if not isinstance(frame, dict):
            return

        ftype = str(frame.get("type") or "")
        client_id = str(frame.get("clientId") or "")

        if ftype == "client_connected" and client_id:
            self._connected_clients.add(client_id)
            return

        if ftype == "client_disconnected" and client_id:
            self._cleanup_client_subscriptions(client_id)
            return

        if not client_id or not self._enc_key:
            return

        cipher_full: str | None = None
        if ftype == "c2h" and isinstance(frame.get("cipher"), str):
            cipher_full = frame["cipher"]
        elif ftype == "c2h_chunk":
            msg_id = str(frame.get("msgId") or "")
            idx = int(frame.get("idx", -1))
            total = int(frame.get("total", 0))
            data = frame.get("data")
            if not msg_id or idx < 0 or total <= 0 or total > 512 or not isinstance(data, str):
                logger.warning(
                    "Relay dropped invalid/oversized c2h_chunk (msgId=%s idx=%s total=%s)",
                    msg_id,
                    idx,
                    total,
                )
                return
            now = time.time()
            # Prune stale incomplete chunk buckets older than 180s
            stale_keys = [k for k, v in self._incoming_chunks.items() if now - float(v.get("ts", 0)) > 180.0]
            for sk in stale_keys:
                self._incoming_chunks.pop(sk, None)
            ckey = (client_id, msg_id)
            bucket = self._incoming_chunks.setdefault(
                ckey, {"total": total, "parts": {}, "ts": now}
            )
            bucket["ts"] = now
            bucket["parts"][idx] = data
            if len(bucket["parts"]) >= total:
                self._incoming_chunks.pop(ckey, None)
                cipher_full = "".join(bucket["parts"].get(i, "") for i in range(total))

        if not cipher_full:
            return

        try:
            decrypted = decrypt_relay_json(cipher_full, self._enc_key)
        except Exception:
            return
        if isinstance(decrypted, dict):
            await self.handle_decrypted_client_message(client_id, decrypted)

    async def _run_loop(self) -> None:
        import websockets

        backoff = 1.5
        while self.enabled:
            worker_url, sync_key, device_name = self._sync_config_getter()
            if not worker_url or not sync_key:
                self.connected = False
                self.connecting = False
                self.last_error = "请先在「云同步」中配置 Cloudflare Worker 地址与同步密钥。"
                await asyncio.sleep(5.0)
                continue

            try:
                keys = derive_sync_keys(sync_key)
                self._enc_key = keys.enc_key
                ws_url = build_relay_host_ws_url(worker_url, device_name)
                self.connecting = True
                self.last_error = ""

                proxy_val = self._proxy_getter().strip() if self._proxy_getter else ""
                connect_kwargs: dict[str, Any] = {
                    "additional_headers": {"Authorization": f"Bearer {keys.auth_token}"},
                    "max_size": 4 * 1024 * 1024,
                    "ping_interval": 25,
                    "ping_timeout": 20,
                    "open_timeout": 15,
                }
                if proxy_val:
                    connect_kwargs["proxy"] = proxy_val

                async with websockets.connect(ws_url, **connect_kwargs) as ws:
                    self._ws = ws
                    self.connecting = False
                    self.connected = True
                    self.connected_at = time.time()
                    self.last_error = ""
                    backoff = 1.5

                    async for raw in ws:
                        if isinstance(raw, str):
                            await self._handle_wire_frame(raw)
            except asyncio.CancelledError:
                break
            except Exception as exc:
                self.last_error = f"中继连接中断：{type(exc).__name__}: {exc}"
            finally:
                self._ws = None
                self.connected = False
                self.connecting = False
                self._cleanup_all_subscriptions()

            if not self.enabled:
                break
            await asyncio.sleep(backoff)
            backoff = min(20.0, backoff * 1.6)
