/**
 * Browser WebCrypto mirror of `backend/app/sync_crypto.py` (byte-for-byte compatible).
 *
 * - Decodes `KDSYNC1:` pairing codes into `{ workerUrl, syncKey }`.
 * - Derives independent `authToken` (URL-safe Base64) and `encKey` (AES-256-GCM CryptoKey)
 *   via HKDF-SHA256 from `KD1-XXXX-...` (Base32) or custom >=12-char passphrase (PBKDF2).
 * - Encrypts/decrypts relay envelopes using `[0x01][0x00][12B IV][AES-GCM ciphertext+tag]`
 *   with AAD = `"relay-v1"`.
 */

const SYNC_KEY_PREFIX = 'KD1'
const PAIRING_PREFIX = 'KDSYNC1:'
const ENVELOPE_VERSION = 0x01
const FLAG_RAW = 0x00
const RELAY_AAD = new TextEncoder().encode('relay-v1')
const HKDF_SALT = new TextEncoder().encode('keeper-desk-sync-hkdf-v1')
const HKDF_INFO_AUTH = new TextEncoder().encode('worker-auth-token-v1')
const HKDF_INFO_ENC = new TextEncoder().encode('aes-256-gcm-payload-v1')
const PBKDF2_SALT = new TextEncoder().encode('keeper-desk-passphrase-salt-v1')

const BASE32_ALPHABET = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ234567'

export interface DerivedWebSyncKeys {
  authToken: string
  encKey: CryptoKey
}

export function bytesToBase64(bytes: Uint8Array): string {
  let binary = ''
  const chunk = 0x8000
  for (let i = 0; i < bytes.length; i += chunk) {
    const slice = bytes.subarray(i, Math.min(i + chunk, bytes.length))
    binary += String.fromCharCode(...slice)
  }
  return btoa(binary)
}

export function base64ToBytes(b64: string): Uint8Array {
  const binary = atob(b64)
  const out = new Uint8Array(binary.length)
  for (let i = 0; i < binary.length; i++) {
    out[i] = binary.charCodeAt(i)
  }
  return out
}

function bytesToBase64Url(bytes: Uint8Array): string {
  return bytesToBase64(bytes).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/g, '')
}

function base64UrlToBytes(input: string): Uint8Array {
  const std = input.replace(/-/g, '+').replace(/_/g, '/')
  const pad = '='.repeat((4 - (std.length % 4)) % 4)
  return base64ToBytes(std + pad)
}

function decodeBase32(input: string): Uint8Array {
  const clean = input.toUpperCase().replace(/[^A-Z2-7]/g, '')
  let bits = 0
  let value = 0
  const out: number[] = []
  for (let i = 0; i < clean.length; i++) {
    const idx = BASE32_ALPHABET.indexOf(clean[i])
    if (idx < 0) {
      throw new Error('同步密钥包含无效字符')
    }
    value = (value << 5) | idx
    bits += 5
    if (bits >= 8) {
      bits -= 8
      out.push((value >>> bits) & 0xff)
    }
  }
  return new Uint8Array(out)
}

export function decodePairingCode(code: string): { workerUrl: string; syncKey: string } {
  const text = code.trim()
  if (!text.startsWith(PAIRING_PREFIX)) {
    throw new Error('无效的配对凭证，应以 KDSYNC1: 开头')
  }
  const b64 = text.slice(PAIRING_PREFIX.length)
  let parsed: { url?: unknown; key?: unknown }
  try {
    const jsonBytes = base64UrlToBytes(b64)
    parsed = JSON.parse(new TextDecoder().decode(jsonBytes)) as { url?: unknown; key?: unknown }
  } catch {
    throw new Error('配对凭证解析失败，请确认完整复制')
  }
  const workerUrl = String(parsed.url ?? '').trim().replace(/\/+$/, '')
  const syncKey = String(parsed.key ?? '').trim()
  if (!workerUrl || !syncKey) {
    throw new Error('配对凭证缺少服务端地址或密钥')
  }
  return { workerUrl, syncKey }
}

async function decodeMasterMaterial(syncKey: string): Promise<Uint8Array> {
  const cleaned = syncKey.trim()
  if (!cleaned) {
    throw new Error('同步密钥不能为空')
  }
  const upper = cleaned.toUpperCase()
  if (upper.startsWith(`${SYNC_KEY_PREFIX}-`) || upper.startsWith(`${SYNC_KEY_PREFIX} `)) {
    const body = upper.slice(SYNC_KEY_PREFIX.length + 1).replace(/[-\s]/g, '')
    const raw = decodeBase32(body)
    if (raw.length !== 32) {
      throw new Error('同步密钥长度无效，请检查是否复制完整')
    }
    return raw
  }

  if (cleaned.length < 12) {
    throw new Error('自定义口令至少需要 12 个字符，或使用 KD1 随机密钥')
  }
  const baseKey = await crypto.subtle.importKey(
    'raw',
    new TextEncoder().encode(cleaned),
    'PBKDF2',
    false,
    ['deriveBits']
  )
  const bits = await crypto.subtle.deriveBits(
    {
      name: 'PBKDF2',
      hash: 'SHA-256',
      salt: PBKDF2_SALT,
      iterations: 600_000,
    },
    baseKey,
    256
  )
  return new Uint8Array(bits)
}

export async function deriveSyncKeys(syncKey: string): Promise<DerivedWebSyncKeys> {
  const ikm = await decodeMasterMaterial(syncKey)
  const hkdfKey = await crypto.subtle.importKey('raw', ikm.buffer as ArrayBuffer, 'HKDF', false, [
    'deriveBits',
    'deriveKey',
  ])
  const authBits = await crypto.subtle.deriveBits(
    { name: 'HKDF', hash: 'SHA-256', salt: HKDF_SALT, info: HKDF_INFO_AUTH },
    hkdfKey,
    256
  )
  const encKey = await crypto.subtle.deriveKey(
    { name: 'HKDF', hash: 'SHA-256', salt: HKDF_SALT, info: HKDF_INFO_ENC },
    hkdfKey,
    { name: 'AES-GCM', length: 256 },
    false,
    ['encrypt', 'decrypt']
  )
  return {
    authToken: bytesToBase64Url(new Uint8Array(authBits)),
    encKey,
  }
}

export async function encryptRelayJson(obj: unknown, encKey: CryptoKey): Promise<string> {
  const plain = new TextEncoder().encode(JSON.stringify(obj))
  const iv = crypto.getRandomValues(new Uint8Array(12))
  const ctBuf = await crypto.subtle.encrypt(
    { name: 'AES-GCM', iv, additionalData: RELAY_AAD },
    encKey,
    plain
  )
  const ct = new Uint8Array(ctBuf)
  const env = new Uint8Array(2 + 12 + ct.length)
  env[0] = ENVELOPE_VERSION
  env[1] = FLAG_RAW
  env.set(iv, 2)
  env.set(ct, 14)
  return bytesToBase64(env)
}

export async function decryptRelayJson<T = Record<string, unknown>>(
  cipherB64: string,
  encKey: CryptoKey
): Promise<T> {
  const env = base64ToBytes(cipherB64)
  if (env.length < 2 + 12 + 16) {
    throw new Error('中继加密数据包损坏或长度不足')
  }
  if (env[0] !== ENVELOPE_VERSION) {
    throw new Error(`不支持的加密版本: ${env[0]}`)
  }
  if (env[1] !== FLAG_RAW) {
    throw new Error('不支持的压缩标记')
  }
  const iv = new Uint8Array(env.subarray(2, 14))
  const ct = new Uint8Array(env.subarray(14))
  const plainBuf = await crypto.subtle.decrypt(
    { name: 'AES-GCM', iv, additionalData: RELAY_AAD },
    encKey,
    ct
  )
  return JSON.parse(new TextDecoder().decode(plainBuf)) as T
}
