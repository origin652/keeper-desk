/**
 * Keeper Desk · Zero-Knowledge Tier-B Delta Sync Worker (Cloudflare Workers + R2)
 *
 * Security model:
 * - Zero-knowledge: this Worker NEVER sees plaintext campaign data or the encryption key.
 * - Client derives `auth_token` and `enc_key` independently from its Sync Key via HKDF-SHA256.
 * - Worker stores only `SHA-256(auth_token)` (in `env.VAULT_AUTH_HASH` or `_vault/lock.json`)
 *   and verifies requests using constant-time comparison.
 * - All campaign snapshots, Tier-B transaction deltas, indexes, and attachment blobs are
 *   opaque AES-256-GCM ciphertexts.
 * - Atomic optimistic concurrency uses R2 conditional writes (`onlyIf.etagMatches`).
 */

export interface Env {
  SYNC_BUCKET: R2Bucket;
  VAULT_AUTH_HASH?: string;
  RELAY_HUB?: DurableObjectNamespace;
  ASSETS?: Fetcher;
}

interface RelayAttachment {
  role: "host" | "client";
  clientId?: string;
  deviceName?: string;
  connectedAt: number;
}

/**
 * Zero-Knowledge E2EE WebSocket Relay Durable Object (WebSocket Hibernation API).
 *
 * - PC `keeper-backend` connects outbound to `/relay/host` (tag: "host").
 * - Mobile browser / Android WebView connects to `/relay/client` (tags: "client", "cid:<id>").
 * - All application payloads (`c2h`, `h2c`, chunked frames) are opaque AES-256-GCM ciphertexts
 *   encrypted with the user's Sync Key; Cloudflare edge only routes ciphertext envelopes.
 * - Uses `setWebSocketAutoResponse("ping", "pong")` so idle keepalives cost 0 compute duration.
 */
export class RelayHub implements DurableObject {
  constructor(private readonly state: DurableObjectState) {
    this.state.setWebSocketAutoResponse(new WebSocketRequestResponsePair("ping", "pong"));
  }

  private getActiveHost(): { ws: WebSocket; meta: RelayAttachment } | null {
    const hosts = this.state.getWebSockets("host");
    if (hosts.length === 0) return null;
    const ws = hosts[hosts.length - 1];
    const meta = (ws.deserializeAttachment() as RelayAttachment | null) ?? {
      role: "host",
      deviceName: "Desktop Host",
      connectedAt: 0,
    };
    return { ws, meta };
  }

  private broadcastToClients(payload: Record<string, unknown>): void {
    const text = JSON.stringify(payload);
    for (const c of this.state.getWebSockets("client")) {
      try {
        c.send(text);
      } catch {
        // ignore broken peer; close handler will clean up
      }
    }
  }

  async fetch(request: Request): Promise<Response> {
    const url = new URL(request.url);
    const subpath = url.pathname.replace(/\/+$/, "") || "/";

    if (request.method === "GET" && subpath === "/status") {
      const host = this.getActiveHost();
      const clients = this.state.getWebSockets("client");
      return jsonResponse({
        ok: true,
        hostOnline: host !== null,
        deviceName: host?.meta.deviceName ?? "",
        connectedAt: host?.meta.connectedAt ?? 0,
        clientCount: clients.length,
      });
    }

    if (request.headers.get("Upgrade")?.toLowerCase() !== "websocket") {
      return jsonResponse({ error: "upgrade_required", message: "WebSocket upgrade required" }, 426);
    }

    const pair = new WebSocketPair();
    const [clientSide, serverSide] = Object.values(pair);

    if (subpath === "/host") {
      // Replace any stale host sockets cleanly
      for (const old of this.state.getWebSockets("host")) {
        try {
          old.close(4001, "Replaced by newer host session");
        } catch {
          // ignore
        }
      }
      const deviceName = (url.searchParams.get("device") ?? "").trim().slice(0, 64) || "Keeper Desk Host";
      const meta: RelayAttachment = { role: "host", deviceName, connectedAt: Date.now() };
      this.state.acceptWebSocket(serverSide, ["host"]);
      serverSide.serializeAttachment(meta);

      this.broadcastToClients({
        type: "relay_host_status",
        online: true,
        deviceName,
        connectedAt: meta.connectedAt,
      });

      return new Response(null, { status: 101, webSocket: clientSide });
    }

    if (subpath === "/client") {
      const clientId = crypto.randomUUID().replace(/-/g, "").slice(0, 12);
      const meta: RelayAttachment = { role: "client", clientId, connectedAt: Date.now() };
      this.state.acceptWebSocket(serverSide, ["client", `cid:${clientId}`]);
      serverSide.serializeAttachment(meta);

      const host = this.getActiveHost();
      try {
        serverSide.send(
          JSON.stringify({
            type: "relay_welcome",
            clientId,
            hostOnline: host !== null,
            deviceName: host?.meta.deviceName ?? "",
            connectedAt: host?.meta.connectedAt ?? 0,
          }),
        );
      } catch {
        // ignore
      }
      if (host) {
        try {
          host.ws.send(JSON.stringify({ type: "client_connected", clientId }));
        } catch {
          // ignore
        }
      }

      return new Response(null, { status: 101, webSocket: clientSide });
    }

    return jsonResponse({ error: "not_found", subpath }, 404);
  }

  async webSocketMessage(ws: WebSocket, message: string | ArrayBuffer): Promise<void> {
    if (typeof message !== "string") return;
    const att = ws.deserializeAttachment() as RelayAttachment | null;
    if (!att) return;

    let msg: Record<string, unknown>;
    try {
      msg = JSON.parse(message) as Record<string, unknown>;
    } catch {
      return;
    }

    const msgType = typeof msg.type === "string" ? msg.type : "";
    if (!msgType) return;

    if (att.role === "client") {
      const host = this.getActiveHost();
      if (!host) {
        try {
          ws.send(
            JSON.stringify({
              type: "relay_error",
              code: "host_offline",
              reqId: typeof msg.reqId === "string" ? msg.reqId : undefined,
              message: "电脑端 Keeper Desk 当前未在线，请确认电脑已打开并开启手机远程连接。",
            }),
          );
        } catch {
          // ignore
        }
        return;
      }
      if (msgType === "c2h" || msgType === "c2h_chunk") {
        const forwarded = { ...msg, clientId: att.clientId };
        try {
          host.ws.send(JSON.stringify(forwarded));
        } catch {
          // ignore
        }
      }
      return;
    }

    if (att.role === "host") {
      if (msgType === "h2c" || msgType === "h2c_chunk") {
        const targetId = typeof msg.clientId === "string" ? msg.clientId : "";
        if (!targetId) return;
        const targets = this.state.getWebSockets(`cid:${targetId}`);
        if (targets.length === 0) return;
        const { clientId: _drop, ...clean } = msg;
        const text = JSON.stringify(clean);
        for (const t of targets) {
          try {
            t.send(text);
          } catch {
            // ignore
          }
        }
      } else if (msgType === "h2all") {
        const { clientId: _drop, ...clean } = msg;
        this.broadcastToClients(clean);
      }
    }
  }

  async webSocketClose(ws: WebSocket): Promise<void> {
    this.handleDisconnect(ws);
  }

  async webSocketError(ws: WebSocket): Promise<void> {
    this.handleDisconnect(ws);
  }

  private handleDisconnect(ws: WebSocket): void {
    const att = ws.deserializeAttachment() as RelayAttachment | null;
    if (!att) return;

    if (att.role === "host") {
      // Only mark offline if no newer replacement host socket is open
      const remainingHosts = this.state.getWebSockets("host").filter((h) => h !== ws);
      if (remainingHosts.length === 0) {
        this.broadcastToClients({ type: "relay_host_status", online: false, deviceName: "" });
      }
    } else if (att.role === "client" && att.clientId) {
      const host = this.getActiveHost();
      if (host) {
        try {
          host.ws.send(JSON.stringify({ type: "client_disconnected", clientId: att.clientId }));
        } catch {
          // ignore
        }
      }
    }
  }
}

interface VaultLock {
  authHash: string;
  createdAt: number;
}

interface CampaignHead {
  campaignId: string;
  rev: number;
  baseRev: number;
  deltaCount: number;
  updatedAt: number;
  historyRevs: number[];
}

interface PushBody {
  expectedRev: number;
  deltaCipher: string;
  baseCipher?: string | null;
  indexCipher?: string | null;
}

const MAX_HISTORY_SNAPSHOTS = 15;
const MAX_DELTAS_BEFORE_BASE_PULL = 40;
const MAX_BLOB_BYTES = 50 * 1024 * 1024; // 50 MB per attachment
const MAX_JSON_BYTES = 20 * 1024 * 1024; // 20 MB per delta/base push
const SAFE_ID_RE = /^[a-zA-Z0-9_-]{1,64}$/;
const SHA256_RE = /^[a-f0-9]{64}$/;

const CORS_HEADERS: Record<string, string> = {
  "Access-Control-Allow-Origin": "*",
  "Access-Control-Allow-Methods": "GET, POST, PUT, HEAD, DELETE, OPTIONS",
  "Access-Control-Allow-Headers": "Authorization, Content-Type",
  "Access-Control-Max-Age": "86400",
};

function jsonResponse(data: unknown, status = 200): Response {
  return new Response(JSON.stringify(data), {
    status,
    headers: {
      "Content-Type": "application/json; charset=utf-8",
      "Cache-Control": "no-store",
      ...CORS_HEADERS,
    },
  });
}

function padRev(rev: number): string {
  return String(Math.max(0, Math.floor(rev))).padStart(8, "0");
}

function validateCampaignId(cid: string): string | null {
  return SAFE_ID_RE.test(cid) ? cid : null;
}

async function sha256Hex(input: string): Promise<string> {
  const bytes = new TextEncoder().encode(input);
  const digest = await crypto.subtle.digest("SHA-256", bytes);
  return Array.from(new Uint8Array(digest))
    .map((b) => b.toString(16).padStart(2, "0"))
    .join("");
}

/** Constant-time string comparison using SHA-256 HMAC digest equality. */
async function timingSafeEqualHex(a: string, b: string): Promise<boolean> {
  const enc = new TextEncoder();
  const generated = await crypto.subtle.generateKey(
    { name: "HMAC", hash: "SHA-256" },
    false,
    ["sign"],
  );
  if ("privateKey" in generated) return false;
  const [sigA, sigB] = await Promise.all([
    crypto.subtle.sign("HMAC", generated, enc.encode(a)),
    crypto.subtle.sign("HMAC", generated, enc.encode(b)),
  ]);
  const viewA = new Uint8Array(sigA);
  const viewB = new Uint8Array(sigB);
  if (viewA.length !== viewB.length) return false;
  let diff = 0;
  for (let i = 0; i < viewA.length; i++) {
    diff |= viewA[i] ^ viewB[i];
  }
  return diff === 0;
}

function extractBearerToken(request: Request, allowQueryToken = false): string | null {
  const auth = request.headers.get("Authorization") ?? "";
  if (auth.startsWith("Bearer ")) {
    const token = auth.slice(7).trim();
    if (token.length >= 16) return token;
  }
  if (allowQueryToken) {
    const q = new URL(request.url).searchParams.get("token")?.trim() ?? "";
    if (q.length >= 16) return q;
  }
  return null;
}

// Isolate-level cache of `_vault/lock.json` hash so unauthorized traffic causes 0 R2 reads.
let _cachedVaultAuthHash: string | null = null;

async function getExpectedAuthHash(env: Env): Promise<string | null> {
  const fromEnv = (env.VAULT_AUTH_HASH ?? "").trim().toLowerCase();
  if (SHA256_RE.test(fromEnv)) {
    return fromEnv;
  }
  if (_cachedVaultAuthHash) {
    return _cachedVaultAuthHash;
  }
  const obj = await env.SYNC_BUCKET.get("_vault/lock.json");
  if (!obj) return null;
  try {
    const lock = (await obj.json()) as VaultLock;
    if (SHA256_RE.test(lock.authHash)) {
      _cachedVaultAuthHash = lock.authHash;
      return lock.authHash;
    }
    return null;
  } catch {
    return null;
  }
}

async function verifyAuth(
  request: Request,
  env: Env,
  allowQueryToken = false,
): Promise<{ ok: true; tokenHash: string } | { ok: false; response: Response }> {
  const token = extractBearerToken(request, allowQueryToken);
  if (!token) {
    return {
      ok: false,
      response: jsonResponse({ error: "missing_auth", message: "Authorization Bearer token required" }, 401),
    };
  }
  const tokenHash = await sha256Hex(token);
  const expected = await getExpectedAuthHash(env);
  if (!expected) {
    return {
      ok: false,
      response: jsonResponse(
        { error: "vault_not_initialized", message: "Vault has not been initialized yet. Call POST /v1/init first." },
        403,
      ),
    };
  }
  const matched = await timingSafeEqualHex(tokenHash, expected);
  if (!matched) {
    return {
      ok: false,
      response: jsonResponse({ error: "invalid_key", message: "Sync key does not match this vault." }, 403),
    };
  }
  return { ok: true, tokenHash };
}

async function readHead(
  bucket: R2Bucket,
  cid: string,
): Promise<{ head: CampaignHead; etag: string } | null> {
  const obj = await bucket.get(`campaigns/${cid}/head.json`);
  if (!obj) return null;
  const head = (await obj.json()) as CampaignHead;
  return { head, etag: obj.etag };
}

export default {
  async fetch(request: Request, env: Env, ctx: ExecutionContext): Promise<Response> {
    if (request.method === "OPTIONS") {
      return new Response(null, { status: 204, headers: CORS_HEADERS });
    }

    const url = new URL(request.url);
    const path = url.pathname.replace(/\/+$/, "") || "/";

    try {
      // --- Public health endpoint ---
      if (request.method === "GET" && path === "/v1/health") {
        const expected = await getExpectedAuthHash(env);
        return jsonResponse({
          ok: true,
          service: "keeper-desk-sync",
          protocol: "tier-b-delta-v1",
          relay: Boolean(env.RELAY_HUB),
          initialized: expected !== null,
        });
      }

      // --- Optional static PWA frontend hosting (non-API routes) ---
      const isApiRoute = path.startsWith("/v1/") || path === "/v1" || path.startsWith("/relay/") || path === "/relay";
      if (!isApiRoute) {
        if (env.ASSETS) {
          return env.ASSETS.fetch(request);
        }
        if (request.method === "GET" && path === "/") {
          const expected = await getExpectedAuthHash(env);
          return jsonResponse({
            ok: true,
            service: "keeper-desk-sync",
            protocol: "tier-b-delta-v1",
            relay: Boolean(env.RELAY_HUB),
            initialized: expected !== null,
          });
        }
      }

      // --- E2EE WebSocket Relay routes (/relay/status, /relay/host, /relay/client) ---
      if (path === "/relay/status" || path === "/relay/host" || path === "/relay/client") {
        if (!env.RELAY_HUB) {
          return jsonResponse(
            { error: "relay_not_configured", message: "Worker RELAY_HUB Durable Object is not bound." },
            501,
          );
        }
        const allowQuery = path === "/relay/host" || path === "/relay/client";
        const relayAuth = await verifyAuth(request, env, allowQuery);
        if (!relayAuth.ok) return relayAuth.response;

        const stub = env.RELAY_HUB.get(env.RELAY_HUB.idFromName("vault-primary"));
        const doUrl = new URL(request.url);
        doUrl.pathname = path.slice("/relay".length) || "/";
        return stub.fetch(new Request(doUrl.toString(), request));
      }

      // --- First-claim vault binding ---
      if (request.method === "POST" && path === "/v1/init") {
        const token = extractBearerToken(request);
        if (!token) {
          return jsonResponse({ error: "missing_auth", message: "Bearer token required" }, 401);
        }
        const tokenHash = await sha256Hex(token);
        const existing = await getExpectedAuthHash(env);
        if (existing) {
          const same = await timingSafeEqualHex(tokenHash, existing);
          if (same) {
            return jsonResponse({ ok: true, initialized: true, alreadyBound: true });
          }
          return jsonResponse(
            { error: "vault_already_locked", message: "This vault is already bound to a different sync key." },
            403,
          );
        }
        const lock: VaultLock = { authHash: tokenHash, createdAt: Date.now() };
        const putResult = await env.SYNC_BUCKET.put("_vault/lock.json", JSON.stringify(lock), {
          onlyIf: { etagDoesNotMatch: "*" },
          httpMetadata: { contentType: "application/json" },
        });
        if (!putResult) {
          return jsonResponse(
            { error: "vault_already_locked", message: "Vault was initialized concurrently." },
            409,
          );
        }
        _cachedVaultAuthHash = tokenHash;
        return jsonResponse({ ok: true, initialized: true, alreadyBound: false }, 201);
      }

      // --- All routes below require valid Sync Key auth ---
      const auth = await verifyAuth(request, env);
      if (!auth.ok) return auth.response;

      // --- List campaigns & encrypted index ---
      if (request.method === "GET" && path === "/v1/campaigns") {
        const heads: CampaignHead[] = [];
        let cursor: string | undefined;
        do {
          const listed = await env.SYNC_BUCKET.list({ prefix: "campaigns/", cursor });
          const headKeys = listed.objects.filter((o) => o.key.endsWith("/head.json")).map((o) => o.key);
          const fetched = await Promise.all(
            headKeys.map(async (k) => {
              const obj = await env.SYNC_BUCKET.get(k);
              if (!obj) return null;
              try {
                return (await obj.json()) as CampaignHead;
              } catch {
                return null;
              }
            }),
          );
          for (const h of fetched) {
            if (h) heads.push(h);
          }
          cursor = listed.truncated ? listed.cursor : undefined;
        } while (cursor);

        heads.sort((a, b) => b.updatedAt - a.updatedAt);

        const idxObj = await env.SYNC_BUCKET.get("campaigns/_index.enc");
        const indexCipher = idxObj ? await idxObj.text() : null;
        return jsonResponse({ campaigns: heads, indexCipher });
      }

      // --- Update encrypted campaign index ---
      if (request.method === "PUT" && path === "/v1/campaigns/index") {
        const body = (await request.json()) as { indexCipher?: string };
        if (!body.indexCipher || typeof body.indexCipher !== "string") {
          return jsonResponse({ error: "invalid_payload", message: "indexCipher required" }, 400);
        }
        await env.SYNC_BUCKET.put("campaigns/_index.enc", body.indexCipher, {
          httpMetadata: { contentType: "text/plain; charset=utf-8" },
        });
        return jsonResponse({ ok: true });
      }

      // --- Batch check missing content-addressed blobs ---
      if (request.method === "POST" && path === "/v1/blobs/check") {
        const body = (await request.json()) as { hashes?: unknown };
        if (!Array.isArray(body.hashes)) {
          return jsonResponse({ error: "invalid_payload", message: "hashes array required" }, 400);
        }
        const unique = [...new Set(body.hashes.filter((h): h is string => typeof h === "string" && SHA256_RE.test(h)))];
        if (unique.length > 500) {
          return jsonResponse({ error: "too_many_hashes", message: "Max 500 hashes per check" }, 400);
        }
        const results = await Promise.all(
          unique.map(async (h) => ({
            hash: h,
            exists: (await env.SYNC_BUCKET.head(`blobs/${h}.enc`)) !== null,
          })),
        );
        return jsonResponse({
          missing: results.filter((r) => !r.exists).map((r) => r.hash),
          present: results.filter((r) => r.exists).map((r) => r.hash),
        });
      }

      // --- Single blob HEAD / PUT / GET (streaming binary) ---
      const blobMatch = path.match(/^\/v1\/blobs\/([a-f0-9]{64})$/);
      if (blobMatch) {
        const hash = blobMatch[1];
        const key = `blobs/${hash}.enc`;

        if (request.method === "HEAD") {
          const head = await env.SYNC_BUCKET.head(key);
          return new Response(null, { status: head ? 200 : 404, headers: CORS_HEADERS });
        }

        if (request.method === "PUT") {
          const lenHeader = request.headers.get("Content-Length");
          if (lenHeader && Number(lenHeader) > MAX_BLOB_BYTES) {
            return jsonResponse({ error: "blob_too_large", maxBytes: MAX_BLOB_BYTES }, 413);
          }
          if (!request.body) {
            return jsonResponse({ error: "empty_body" }, 400);
          }
          // Deduplicate: skip rewrite if already stored
          const exists = await env.SYNC_BUCKET.head(key);
          if (exists) {
            return jsonResponse({ ok: true, hash, deduplicated: true });
          }
          await env.SYNC_BUCKET.put(key, request.body, {
            httpMetadata: { contentType: "application/octet-stream" },
          });
          return jsonResponse({ ok: true, hash, deduplicated: false }, 201);
        }

        if (request.method === "GET") {
          const obj = await env.SYNC_BUCKET.get(key);
          if (!obj) {
            return jsonResponse({ error: "blob_not_found", hash }, 404);
          }
          return new Response(obj.body, {
            status: 200,
            headers: {
              "Content-Type": "application/octet-stream",
              "Cache-Control": "private, max-age=31536000, immutable",
              ...CORS_HEADERS,
            },
          });
        }
      }

      // --- Campaign-scoped routes ---
      const campMatch = path.match(/^\/v1\/campaigns\/([^/]+)(?:\/(.+))?$/);
      if (campMatch) {
        const cid = validateCampaignId(campMatch[1]);
        const sub = campMatch[2] ?? "";
        if (!cid) {
          return jsonResponse({ error: "invalid_campaign_id" }, 400);
        }

        // GET /v1/campaigns/:cid/head
        if (request.method === "GET" && sub === "head") {
          const current = await readHead(env.SYNC_BUCKET, cid);
          if (!current) {
            return jsonResponse({ error: "not_found", campaignId: cid }, 404);
          }
          return jsonResponse(current.head);
        }

        // GET /v1/campaigns/:cid/snapshots
        if (request.method === "GET" && sub === "snapshots") {
          const current = await readHead(env.SYNC_BUCKET, cid);
          if (!current) {
            return jsonResponse({ error: "not_found", campaignId: cid }, 404);
          }
          return jsonResponse({
            campaignId: cid,
            head: current.head,
            historyRevs: current.head.historyRevs,
          });
        }

        // GET /v1/campaigns/:cid/snapshots/:rev
        const snapMatch = sub.match(/^snapshots\/(\d+)$/);
        if (request.method === "GET" && snapMatch) {
          const rev = Number(snapMatch[1]);
          const obj = await env.SYNC_BUCKET.get(`campaigns/${cid}/bases/${padRev(rev)}.enc`);
          if (!obj) {
            return jsonResponse({ error: "snapshot_not_found", rev }, 404);
          }
          return jsonResponse({ campaignId: cid, rev, baseCipher: await obj.text() });
        }

        // GET /v1/campaigns/:cid/pull?fromRev=<n>
        if (request.method === "GET" && sub === "pull") {
          const current = await readHead(env.SYNC_BUCKET, cid);
          if (!current) {
            return jsonResponse({ error: "not_found", campaignId: cid }, 404);
          }
          const head = current.head;
          const fromRev = Math.max(0, Number(url.searchParams.get("fromRev") ?? "0") || 0);

          if (fromRev === head.rev) {
            return jsonResponse({ mode: "up_to_date", head, deltas: [] });
          }

          const canDeltaOnly =
            fromRev > 0 &&
            fromRev < head.rev &&
            fromRev >= head.baseRev &&
            head.rev - fromRev <= MAX_DELTAS_BEFORE_BASE_PULL;

          if (canDeltaOnly) {
            const revs: number[] = [];
            for (let r = fromRev + 1; r <= head.rev; r++) revs.push(r);
            const deltaObjs = await Promise.all(
              revs.map(async (r) => {
                const obj = await env.SYNC_BUCKET.get(`campaigns/${cid}/deltas/${padRev(r)}.enc`);
                return obj ? { rev: r, cipher: await obj.text() } : null;
              }),
            );
            if (deltaObjs.every((d) => d !== null)) {
              return jsonResponse({
                mode: "deltas_only",
                head,
                deltas: deltaObjs,
              });
            }
          }

          // Fallback or fresh device: send baseline snapshot + trailing deltas
          const baseObj = await env.SYNC_BUCKET.get(`campaigns/${cid}/bases/${padRev(head.baseRev)}.enc`);
          if (!baseObj) {
            return jsonResponse({ error: "missing_baseline", baseRev: head.baseRev }, 500);
          }
          const baseCipher = await baseObj.text();
          const tailRevs: number[] = [];
          for (let r = head.baseRev + 1; r <= head.rev; r++) tailRevs.push(r);
          const tailDeltas = await Promise.all(
            tailRevs.map(async (r) => {
              const obj = await env.SYNC_BUCKET.get(`campaigns/${cid}/deltas/${padRev(r)}.enc`);
              if (!obj) throw new Error(`Missing delta rev ${r}`);
              return { rev: r, cipher: await obj.text() };
            }),
          );
          return jsonResponse({
            mode: "base_plus_deltas",
            head,
            baseRev: head.baseRev,
            baseCipher,
            deltas: tailDeltas,
          });
        }

        // POST /v1/campaigns/:cid/push
        if (request.method === "POST" && sub === "push") {
          const contentLen = Number(request.headers.get("Content-Length") ?? "0");
          if (contentLen > MAX_JSON_BYTES) {
            return jsonResponse({ error: "payload_too_large", maxBytes: MAX_JSON_BYTES }, 413);
          }
          const body = (await request.json()) as PushBody;
          if (
            typeof body.expectedRev !== "number" ||
            !Number.isInteger(body.expectedRev) ||
            body.expectedRev < 0 ||
            typeof body.deltaCipher !== "string" ||
            !body.deltaCipher
          ) {
            return jsonResponse({ error: "invalid_payload", message: "expectedRev and deltaCipher required" }, 400);
          }

          const current = await readHead(env.SYNC_BUCKET, cid);
          const currentRev = current ? current.head.rev : 0;
          if (body.expectedRev !== currentRev) {
            return jsonResponse(
              {
                error: "revision_conflict",
                expectedRev: body.expectedRev,
                serverHead: current?.head ?? null,
              },
              409,
            );
          }

          const newRev = currentRev + 1;
          const hasBase = typeof body.baseCipher === "string" && body.baseCipher.length > 0;
          if (newRev === 1 && !hasBase) {
            return jsonResponse(
              { error: "baseline_required", message: "Initial push (rev 1) must include baseCipher" },
              400,
            );
          }

          // Write immutable revision objects first
          const writes: Promise<unknown>[] = [
            env.SYNC_BUCKET.put(`campaigns/${cid}/deltas/${padRev(newRev)}.enc`, body.deltaCipher, {
              httpMetadata: { contentType: "text/plain; charset=utf-8" },
            }),
          ];
          if (hasBase && body.baseCipher) {
            writes.push(
              env.SYNC_BUCKET.put(`campaigns/${cid}/bases/${padRev(newRev)}.enc`, body.baseCipher, {
                httpMetadata: { contentType: "text/plain; charset=utf-8" },
              }),
            );
          }
          await Promise.all(writes);

          const prevHistory = current?.head.historyRevs ?? [];
          const nextHistory = hasBase ? [...prevHistory, newRev] : prevHistory;
          const prunedRevs: number[] = [];
          while (nextHistory.length > MAX_HISTORY_SNAPSHOTS) {
            const oldest = nextHistory.shift();
            if (oldest !== undefined) prunedRevs.push(oldest);
          }

          const newHead: CampaignHead = {
            campaignId: cid,
            rev: newRev,
            baseRev: hasBase ? newRev : (current?.head.baseRev ?? newRev),
            deltaCount: hasBase ? 0 : (current?.head.deltaCount ?? 0) + 1,
            updatedAt: Date.now(),
            historyRevs: nextHistory,
          };

          // Atomic conditional head update
          const headPut = await env.SYNC_BUCKET.put(
            `campaigns/${cid}/head.json`,
            JSON.stringify(newHead),
            {
              onlyIf: current
                ? { etagMatches: current.etag }
                : { etagDoesNotMatch: "*" },
              httpMetadata: { contentType: "application/json" },
            },
          );
          if (!headPut) {
            const latest = await readHead(env.SYNC_BUCKET, cid);
            return jsonResponse(
              {
                error: "revision_conflict",
                expectedRev: body.expectedRev,
                serverHead: latest?.head ?? null,
              },
              409,
            );
          }

          // Optionally update encrypted index and prune expired snapshots in background
          const bgTasks: Promise<unknown>[] = [];
          if (typeof body.indexCipher === "string" && body.indexCipher.length > 0) {
            bgTasks.push(
              env.SYNC_BUCKET.put("campaigns/_index.enc", body.indexCipher, {
                httpMetadata: { contentType: "text/plain; charset=utf-8" },
              }),
            );
          }
          for (const oldRev of prunedRevs) {
            bgTasks.push(env.SYNC_BUCKET.delete(`campaigns/${cid}/bases/${padRev(oldRev)}.enc`));
          }
          if (bgTasks.length > 0) {
            ctx.waitUntil(Promise.allSettled(bgTasks));
          }

          return jsonResponse({ ok: true, head: newHead });
        }
      }

      return jsonResponse({ error: "not_found", path }, 404);
    } catch (err) {
      console.error(JSON.stringify({ event: "worker_error", path, message: String(err) }));
      return jsonResponse({ error: "internal_error", message: "Unexpected sync server error" }, 500);
    }
  },
} satisfies ExportedHandler<Env>;
