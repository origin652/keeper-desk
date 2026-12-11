/**
 * Zero-Knowledge E2EE Remote Relay Transport for Mobile PWA & Android WebView App.
 *
 * Multiplexes all `/api/*` HTTP calls AND live `/ws/{campaignId}` subscriptions over a
 * single persistent AES-256-GCM encrypted WebSocket to the user's Cloudflare Worker
 * (`RelayHub` Durable Object), which forwards opaque ciphertexts to the user's PC.
 */

import {
  base64ToBytes,
  bytesToBase64,
  decodePairingCode,
  decryptRelayJson,
  deriveSyncKeys,
  encryptRelayJson,
  type DerivedWebSyncKeys,
} from './syncCrypto'

const REMOTE_CONFIG_STORAGE_KEY = 'keeper-desk-remote-relay-v1'
const DESKTOP_REMOTE_OVERRIDE_KEY = 'keeper-desk-desktop-remote-mode-v1'
const MAX_CHUNK_CHARS = 480_000

export interface RemoteRelayConfig {
  workerUrl: string
  syncKey: string
}

export interface RemoteRelayStatus {
  remoteMode: boolean
  configured: boolean
  workerUrl: string
  wsConnected: boolean
  hostOnline: boolean
  hostDeviceName: string
  reconnecting: boolean
  error: string
}

export interface CampaignWsHandle {
  close: () => void
  onopen?: ((...args: any[]) => unknown) | null
  onclose?: ((...args: any[]) => unknown) | null
}

type StatusListener = (status: RemoteRelayStatus) => void
type WsEventHandler = (type: string, payload: Record<string, unknown>) => void

interface PendingHttpCall {
  resolve: (res: Response) => void
  reject: (err: Error) => void
  timer: number
}

export function isNativeMobileShell(): boolean {
  const win = window as unknown as {
    Capacitor?: { isNativePlatform?: () => boolean }
  }
  return Boolean(win.Capacitor?.isNativePlatform?.())
}

export function isDesktopCapableRuntime(): boolean {
  if (typeof window === 'undefined') return false
  if (isNativeMobileShell()) return false
  const win = window as unknown as { __KEEPER_API_BASE__?: string; __TAURI__?: unknown }
  if (win.__KEEPER_API_BASE__ || win.__TAURI__) return true
  const { protocol, hostname } = window.location
  if (protocol === 'tauri:' || protocol === 'file:') return true
  if (hostname === 'tauri.localhost') return true
  if (hostname === 'localhost' || hostname === '127.0.0.1' || hostname === '::1') return true
  return false
}

export function isDesktopRemoteOverrideEnabled(): boolean {
  if (!isDesktopCapableRuntime()) return false
  try {
    return window.localStorage.getItem(DESKTOP_REMOTE_OVERRIDE_KEY) === '1'
  } catch {
    return false
  }
}

export function setDesktopRemoteOverride(enabled: boolean): void {
  try {
    if (enabled) {
      window.localStorage.setItem(DESKTOP_REMOTE_OVERRIDE_KEY, '1')
    } else {
      window.localStorage.removeItem(DESKTOP_REMOTE_OVERRIDE_KEY)
    }
  } catch {
    // ignore storage errors
  }
}

export function isLocalDesktopRuntime(): boolean {
  if (!isDesktopCapableRuntime()) return false
  return !isDesktopRemoteOverrideEnabled()
}

class RemoteRelayTransport {
  private config: RemoteRelayConfig | null = null
  private keys: DerivedWebSyncKeys | null = null
  private ws: WebSocket | null = null
  private wsConnected = false
  private hostOnline = false
  private hostDeviceName = ''
  private reconnecting = false
  private lastError = ''
  private reconnectTimer: number | null = null
  private pingTimer: number | null = null
  private backoffMs = 1500
  private readyPromise: Promise<void> | null = null
  private readyResolve: (() => void) | null = null

  private statusListeners = new Set<StatusListener>()
  private pendingHttp = new Map<string, PendingHttpCall>()
  private campaignSubs = new Map<string, Set<{ onEvent: WsEventHandler; handle: CampaignWsHandle }>>()
  private incomingChunks = new Map<string, { total: number; parts: Map<number, string> }>()
  private lifecycleBound = false

  constructor() {
    this.loadStoredConfig()
  }

  private loadStoredConfig(): void {
    try {
      const raw = window.localStorage.getItem(REMOTE_CONFIG_STORAGE_KEY)
      if (!raw) return
      const parsed = JSON.parse(raw) as Partial<RemoteRelayConfig>
      if (parsed.workerUrl && parsed.syncKey) {
        this.config = {
          workerUrl: String(parsed.workerUrl).trim().replace(/\/+$/, ''),
          syncKey: String(parsed.syncKey).trim(),
        }
      }
    } catch {
      this.config = null
    }
  }

  isRemoteMode(): boolean {
    if (isDesktopCapableRuntime()) {
      return isDesktopRemoteOverrideEnabled()
    }
    return true
  }

  isConfigured(): boolean {
    return Boolean(this.config?.workerUrl && this.config?.syncKey)
  }

  getDefaultWorkerOrigin(): string {
    if (!isDesktopCapableRuntime() && !isNativeMobileShell()) {
      const { protocol, host } = window.location
      if (protocol === 'https:' || protocol === 'http:') {
        return `${protocol}//${host}`
      }
    }
    return this.config?.workerUrl ?? ''
  }

  getStatus(): RemoteRelayStatus {
    return {
      remoteMode: this.isRemoteMode(),
      configured: this.isConfigured(),
      workerUrl: this.config?.workerUrl ?? '',
      wsConnected: this.wsConnected,
      hostOnline: this.hostOnline,
      hostDeviceName: this.hostDeviceName,
      reconnecting: this.reconnecting,
      error: this.lastError,
    }
  }

  subscribeStatus(listener: StatusListener): () => void {
    this.statusListeners.add(listener)
    listener(this.getStatus())
    return () => {
      this.statusListeners.delete(listener)
    }
  }

  private emitStatus(): void {
    const snap = this.getStatus()
    for (const fn of this.statusListeners) {
      try {
        fn(snap)
      } catch {
        // ignore listener error
      }
    }
  }

  async connectWithPairingCode(code: string): Promise<void> {
    const { workerUrl, syncKey } = decodePairingCode(code)
    await this.connectWithCredentials(workerUrl, syncKey)
  }

  async connectWithCredentials(workerUrl: string, syncKey: string): Promise<void> {
    const cleanUrl = workerUrl.trim().replace(/\/+$/, '')
    const cleanKey = syncKey.trim()
    if (!cleanUrl) throw new Error('请填写 Cloudflare Worker 地址')
    const derived = await deriveSyncKeys(cleanKey)

    // Verify token against Worker /relay/status before persisting
    const probe = await fetch(`${cleanUrl}/relay/status`, {
      headers: { Authorization: `Bearer ${derived.authToken}` },
    })
    if (!probe.ok) {
      let msg = `连接验证失败 (HTTP ${probe.status})`
      try {
        const j = (await probe.json()) as { message?: string; error?: string }
        if (j.error === 'invalid_key') msg = '同步密钥不匹配，请核对电脑端配对码'
        else if (j.error === 'vault_not_initialized') msg = '该 Worker 尚未初始化，请先在电脑端完成云同步测试连接'
        else if (j.error === 'relay_not_configured') msg = '该 Worker 尚未升级部署远程中继（RelayHub）'
        else if (j.message) msg = j.message
      } catch {
        // ignore
      }
      throw new Error(msg)
    }

    this.config = { workerUrl: cleanUrl, syncKey: cleanKey }
    this.keys = derived
    try {
      window.localStorage.setItem(REMOTE_CONFIG_STORAGE_KEY, JSON.stringify(this.config))
    } catch {
      // ignore storage quota errors
    }
    this.lastError = ''
    this.ensureConnected()
    this.emitStatus()
  }

  disconnectAndClear(): void {
    this.config = null
    this.keys = null
    this.lastError = ''
    try {
      window.localStorage.removeItem(REMOTE_CONFIG_STORAGE_KEY)
    } catch {
      // ignore
    }
    this.closeSocket()
    this.failAllPending('已断开远程连接')
    this.emitStatus()
  }

  async enterDesktopRemoteMode(options?: {
    pairingCode?: string
    clearExisting?: boolean
  }): Promise<void> {
    if (options?.pairingCode) {
      await this.connectWithPairingCode(options.pairingCode)
    } else if (options?.clearExisting) {
      this.disconnectAndClear()
    }
    setDesktopRemoteOverride(true)
    window.location.reload()
  }

  exitDesktopRemoteMode(): void {
    this.closeSocket()
    this.failAllPending('已切回本机桌面模式')
    setDesktopRemoteOverride(false)
    window.location.reload()
  }

  private bindMobileLifecycle(): void {
    if (this.lifecycleBound || typeof window === 'undefined') return
    this.lifecycleBound = true
    document.addEventListener('visibilitychange', () => {
      if (document.visibilityState === 'visible' && this.isConfigured() && !this.wsConnected) {
        this.backoffMs = 1000
        this.ensureConnected()
      }
    })
    window.addEventListener('online', () => {
      if (this.isConfigured() && !this.wsConnected) {
        this.backoffMs = 1000
        this.ensureConnected()
      }
    })
  }

  private closeSocket(): void {
    if (this.reconnectTimer !== null) {
      window.clearTimeout(this.reconnectTimer)
      this.reconnectTimer = null
    }
    if (this.pingTimer !== null) {
      window.clearInterval(this.pingTimer)
      this.pingTimer = null
    }
    if (this.ws) {
      try {
        this.ws.onopen = null
        this.ws.onmessage = null
        this.ws.onclose = null
        this.ws.onerror = null
        this.ws.close()
      } catch {
        // ignore
      }
      this.ws = null
    }
    this.wsConnected = false
    this.hostOnline = false
    this.reconnecting = false
  }

  private failAllPending(reason: string): void {
    for (const [id, pending] of this.pendingHttp.entries()) {
      window.clearTimeout(pending.timer)
      pending.reject(new Error(reason))
      this.pendingHttp.delete(id)
    }
  }

  ensureConnected(): void {
    if (!this.config) return
    this.bindMobileLifecycle()
    if (this.ws && (this.ws.readyState === WebSocket.OPEN || this.ws.readyState === WebSocket.CONNECTING)) {
      return
    }
    void this.openSocket()
  }

  private async openSocket(): Promise<void> {
    if (!this.config) return
    try {
      if (!this.keys) {
        this.keys = await deriveSyncKeys(this.config.syncKey)
      }
    } catch (err) {
      this.lastError = String(err)
      this.emitStatus()
      return
    }

    const base = this.config.workerUrl
    const wsBase = base.startsWith('https://')
      ? `wss://${base.slice(8)}`
      : base.startsWith('http://')
        ? `ws://${base.slice(7)}`
        : base
    const url = `${wsBase}/relay/client?token=${encodeURIComponent(this.keys.authToken)}`

    this.reconnecting = true
    this.emitStatus()

    if (!this.readyPromise) {
      this.readyPromise = new Promise<void>((resolve) => {
        this.readyResolve = resolve
      })
    }

    const ws = new WebSocket(url)
    this.ws = ws

    ws.onopen = () => {
      this.wsConnected = true
      this.reconnecting = false
      this.lastError = ''
      this.backoffMs = 1500
      if (this.pingTimer !== null) window.clearInterval(this.pingTimer)
      this.pingTimer = window.setInterval(() => {
        if (this.ws && this.ws.readyState === WebSocket.OPEN) {
          try {
            this.ws.send('ping')
          } catch {
            // ignore
          }
        }
      }, 25_000)
      this.emitStatus()
    }

    ws.onmessage = (ev) => {
      if (typeof ev.data !== 'string' || ev.data === 'pong') return
      void this.handleWireMessage(ev.data)
    }

    ws.onerror = () => {
      this.lastError = '与中继服务器的连接出现波动'
      this.emitStatus()
    }

    ws.onclose = () => {
      if (this.pingTimer !== null) {
        window.clearInterval(this.pingTimer)
        this.pingTimer = null
      }
      this.ws = null
      this.wsConnected = false
      this.hostOnline = false
      this.readyPromise = null
      this.readyResolve = null
      this.failAllPending('中继隧道已断开，正在重连…')
      this.emitStatus()

      if (this.config) {
        this.reconnecting = true
        this.emitStatus()
        const delay = this.backoffMs
        this.backoffMs = Math.min(15_000, Math.round(this.backoffMs * 1.6))
        this.reconnectTimer = window.setTimeout(() => {
          this.reconnectTimer = null
          this.ensureConnected()
        }, delay)
      }
    }
  }

  private async resubscribeAllCampaigns(): Promise<void> {
    for (const [cid, entries] of this.campaignSubs.entries()) {
      await this.sendEncrypted({ kind: 'ws_sub', campaignId: cid }).catch(() => {})
      for (const entry of entries) {
        try {
          entry.handle.onopen?.()
        } catch {
          // ignore
        }
      }
    }
  }

  private async handleWireMessage(rawText: string): Promise<void> {
    let frame: Record<string, unknown>
    try {
      frame = JSON.parse(rawText) as Record<string, unknown>
    } catch {
      return
    }
    const ftype = String(frame.type ?? '')

    if (ftype === 'relay_welcome') {
      this.hostOnline = Boolean(frame.hostOnline)
      this.hostDeviceName = String(frame.deviceName ?? '')
      this.lastError = this.hostOnline ? '' : '电脑端 Keeper Desk 当前未在线'
      this.readyResolve?.()
      this.readyResolve = null
      this.emitStatus()
      if (this.hostOnline) {
        void this.resubscribeAllCampaigns()
      }
      return
    }

    if (ftype === 'relay_host_status') {
      const wasOnline = this.hostOnline
      this.hostOnline = Boolean(frame.online)
      if (typeof frame.deviceName === 'string') {
        this.hostDeviceName = frame.deviceName
      }
      this.lastError = this.hostOnline ? '' : '电脑端 Keeper Desk 已离线'
      if (!this.hostOnline) {
        this.failAllPending('电脑端 Keeper Desk 已离线')
      } else if (!wasOnline) {
        void this.resubscribeAllCampaigns()
      }
      this.emitStatus()
      return
    }

    if (ftype === 'relay_error') {
      const msg = String(frame.message ?? '电脑端未在线')
      const reqId = typeof frame.reqId === 'string' ? frame.reqId : ''
      if (reqId && this.pendingHttp.has(reqId)) {
        const p = this.pendingHttp.get(reqId)!
        window.clearTimeout(p.timer)
        this.pendingHttp.delete(reqId)
        p.reject(new Error(msg))
      }
      this.lastError = msg
      this.emitStatus()
      return
    }

    if (!this.keys) return
    let cipherFull: string | null = null
    if (ftype === 'h2c' && typeof frame.cipher === 'string') {
      cipherFull = frame.cipher
    } else if (ftype === 'h2c_chunk') {
      const msgId = String(frame.msgId ?? '')
      const idx = Number(frame.idx ?? -1)
      const total = Number(frame.total ?? 0)
      const data = frame.data
      if (!msgId || idx < 0 || total <= 0 || typeof data !== 'string') return
      let bucket = this.incomingChunks.get(msgId)
      if (!bucket) {
        bucket = { total, parts: new Map() }
        this.incomingChunks.set(msgId, bucket)
      }
      bucket.parts.set(idx, data)
      if (bucket.parts.size >= total) {
        this.incomingChunks.delete(msgId)
        let joined = ''
        for (let i = 0; i < total; i++) {
          joined += bucket.parts.get(i) ?? ''
        }
        cipherFull = joined
      }
    }

    if (!cipherFull) return
    let msg: Record<string, unknown>
    try {
      msg = await decryptRelayJson(cipherFull, this.keys.encKey)
    } catch {
      return
    }

    const kind = String(msg.kind ?? '')
    if (kind === 'http_res') {
      const reqId = String(msg.id ?? '')
      const pending = this.pendingHttp.get(reqId)
      if (!pending) return
      window.clearTimeout(pending.timer)
      this.pendingHttp.delete(reqId)

      const status = Number(msg.status ?? 200)
      const headers = new Headers()
      const rawHeaders = msg.headers as Record<string, string> | undefined
      if (rawHeaders) {
        for (const [k, v] of Object.entries(rawHeaders)) {
          headers.set(k, v)
        }
      }
      const b64 = typeof msg.bodyBase64 === 'string' ? msg.bodyBase64 : ''
      const bodyBytes = b64 ? base64ToBytes(b64) : new Uint8Array(0)
      const bodyBuf = bodyBytes.buffer.slice(
        bodyBytes.byteOffset,
        bodyBytes.byteOffset + bodyBytes.byteLength
      ) as ArrayBuffer
      pending.resolve(new Response(bodyBuf, { status, headers }))
      return
    }

    if (kind === 'ws_event') {
      const cid = String(msg.campaignId ?? '')
      const eventType = String(msg.eventType ?? '')
      const payload = (msg.payload as Record<string, unknown>) ?? {}
      const handlers = this.campaignSubs.get(cid)
      if (handlers) {
        for (const entry of handlers) {
          try {
            entry.onEvent(eventType, payload)
          } catch {
            // ignore handler error
          }
        }
      }
    }
  }

  private async sendEncrypted(obj: Record<string, unknown>, reqId?: string): Promise<void> {
    if (!this.ws || this.ws.readyState !== WebSocket.OPEN || !this.keys) {
      throw new Error('尚未连接到远程中继隧道')
    }
    const cipher = await encryptRelayJson(obj, this.keys.encKey)
    if (cipher.length <= MAX_CHUNK_CHARS) {
      this.ws.send(JSON.stringify({ type: 'c2h', reqId, cipher }))
      return
    }
    const msgId = `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 8)}`
    const total = Math.ceil(cipher.length / MAX_CHUNK_CHARS)
    for (let idx = 0; idx < total; idx++) {
      if (!this.ws || this.ws.readyState !== WebSocket.OPEN) {
        throw new Error('上传过程中远程中继连接已断开，请重试')
      }
      // Pace large multi-chunk uploads so Cloudflare Durable Object WebSockets don't drop frames
      while (this.ws.readyState === WebSocket.OPEN && this.ws.bufferedAmount > 1_000_000) {
        await new Promise<void>((r) => window.setTimeout(r, 15))
      }
      const data = cipher.slice(idx * MAX_CHUNK_CHARS, (idx + 1) * MAX_CHUNK_CHARS)
      this.ws.send(JSON.stringify({ type: 'c2h_chunk', reqId, msgId, idx, total, data }))
    }
  }

  async waitUntilReady(timeoutMs = 10_000): Promise<void> {
    if (!this.isConfigured()) {
      throw new Error('请先输入配对码连接电脑端 Keeper Desk')
    }
    this.ensureConnected()
    if (this.wsConnected) return
    const p = this.readyPromise
    if (!p) return
    await Promise.race([
      p,
      new Promise<void>((_, reject) =>
        window.setTimeout(() => reject(new Error('连接中继服务器超时，请检查网络')), timeoutMs)
      ),
    ])
  }

  async request(path: string, init?: RequestInit): Promise<Response> {
    await this.waitUntilReady()
    if (!this.hostOnline) {
      throw new Error('电脑端 Keeper Desk 当前未在线，请在电脑上打开软件并开启「手机远程连接」')
    }

    const method = (init?.method ?? 'GET').toUpperCase()
    const headers: Record<string, string> = {}
    if (init?.headers) {
      const h = new Headers(init.headers)
      h.forEach((v, k) => {
        headers[k] = v
      })
    }

    let bodyBase64 = ''
    if (init?.body !== undefined && init?.body !== null) {
      if (typeof init.body === 'string') {
        bodyBase64 = bytesToBase64(new TextEncoder().encode(init.body))
      } else if (init.body instanceof FormData) {
        const tmp = new Response(init.body)
        const ct = tmp.headers.get('content-type')
        if (ct) headers['content-type'] = ct
        const buf = await tmp.arrayBuffer()
        bodyBase64 = bytesToBase64(new Uint8Array(buf))
      } else if (init.body instanceof Uint8Array) {
        bodyBase64 = bytesToBase64(init.body)
      } else if (init.body instanceof ArrayBuffer) {
        bodyBase64 = bytesToBase64(new Uint8Array(init.body))
      } else if (init.body instanceof Blob) {
        if (init.body.type && !headers['content-type']) {
          headers['content-type'] = init.body.type
        }
        bodyBase64 = bytesToBase64(new Uint8Array(await init.body.arrayBuffer()))
      }
    }

    const reqId = `r_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 8)}`
    const responsePromise = new Promise<Response>((resolve, reject) => {
      const timer = window.setTimeout(() => {
        this.pendingHttp.delete(reqId)
        reject(new Error('远程请求超时，请稍后重试'))
      }, 600_000)
      this.pendingHttp.set(reqId, { resolve, reject, timer })
    })

    try {
      await this.sendEncrypted(
        {
          kind: 'http_req',
          id: reqId,
          method,
          path,
          headers,
          bodyBase64,
        },
        reqId
      )
    } catch (err) {
      const pending = this.pendingHttp.get(reqId)
      if (pending) {
        window.clearTimeout(pending.timer)
        this.pendingHttp.delete(reqId)
      }
      throw err
    }

    return responsePromise
  }

  subscribeCampaign(campaignId: string, onEvent: WsEventHandler): CampaignWsHandle {
    let set = this.campaignSubs.get(campaignId)
    const isFirst = !set || set.size === 0
    if (!set) {
      set = new Set()
      this.campaignSubs.set(campaignId, set)
    }
    const handle: CampaignWsHandle = {
      onopen: null,
      onclose: null,
      close: () => {
        const current = this.campaignSubs.get(campaignId)
        if (!current) return
        current.delete(entry)
        if (current.size === 0) {
          this.campaignSubs.delete(campaignId)
          if (this.wsConnected) {
            void this.sendEncrypted({ kind: 'ws_unsub', campaignId }).catch(() => {})
          }
        }
      },
    }
    const entry = { onEvent, handle }
    set.add(entry)
    if (isFirst && this.wsConnected && this.hostOnline) {
      void this.sendEncrypted({ kind: 'ws_sub', campaignId }).catch(() => {})
    }
    if (this.wsConnected && this.hostOnline) {
      window.setTimeout(() => {
        try {
          handle.onopen?.()
        } catch {
          // ignore
        }
      }, 0)
    }
    return handle
  }
}

export const relayTransport = new RemoteRelayTransport()
