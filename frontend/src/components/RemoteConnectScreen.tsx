import { useState } from 'react'
import { KeyRound, Monitor, ShieldCheck, Smartphone, Wifi, WifiOff } from 'lucide-react'
import {
  isDesktopCapableRuntime,
  relayTransport,
  type RemoteRelayStatus,
} from '../services/relayTransport'

interface RemoteConnectScreenProps {
  status: RemoteRelayStatus
  onConnected: () => void
}

export function RemoteConnectScreen({ status, onConnected }: RemoteConnectScreenProps) {
  const [mode, setMode] = useState<'pairing' | 'manual'>('pairing')
  const [pairingCode, setPairingCode] = useState('')
  const [workerUrl, setWorkerUrl] = useState(() => relayTransport.getDefaultWorkerOrigin())
  const [syncKey, setSyncKey] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  const handleConnect = async () => {
    setError('')
    setBusy(true)
    try {
      if (mode === 'pairing') {
        if (!pairingCode.trim()) {
          throw new Error('请粘贴电脑端云同步生成的配对凭证（KDSYNC1:...）')
        }
        await relayTransport.connectWithPairingCode(pairingCode)
      } else {
        if (!workerUrl.trim() || !syncKey.trim()) {
          throw new Error('请填写 Worker 地址与同步密钥')
        }
        await relayTransport.connectWithCredentials(workerUrl, syncKey)
      }
      onConnected()
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="remote-connect-shell">
      <div className="remote-connect-card">
        <div className="remote-connect-header">
          <svg
            className="remote-connect-logo"
            viewBox="0 0 256 256"
            width={48}
            height={48}
            aria-hidden="true"
          >
            <defs>
              <linearGradient id="remote-brand-bg" x1="0" y1="0" x2="0" y2="1">
                <stop offset="0%" style={{ stopColor: 'var(--brand-icon-bg-top)' }} />
                <stop offset="100%" style={{ stopColor: 'var(--brand-icon-bg-bottom)' }} />
              </linearGradient>
            </defs>
            <rect
              x="6"
              y="6"
              width="244"
              height="244"
              rx="52"
              ry="52"
              fill="url(#remote-brand-bg)"
              style={{ stroke: 'var(--brand-icon-border)' }}
              strokeWidth="6"
            />
            <path
              d="M72 58 H96 V121 L156 58 H186 L122 125 L190 198 H158 L96 131 V198 H72 Z"
              style={{ fill: 'var(--brand-icon-mark)' }}
            />
          </svg>
          <div>
            <h1 className="remote-connect-title">Keeper Desk · 远程跑团</h1>
            <p className="remote-connect-sub">
              经由你自托管的 Cloudflare Worker 端到端加密直连电脑或 Linux 内核主机，免内网穿透
            </p>
          </div>
        </div>

        <div className="remote-connect-tabs">
          <button
            type="button"
            className={mode === 'pairing' ? 'active' : ''}
            onClick={() => {
              setMode('pairing')
              setError('')
            }}
          >
            <KeyRound size={14} />
            <span>粘贴配对码（推荐）</span>
          </button>
          <button
            type="button"
            className={mode === 'manual' ? 'active' : ''}
            onClick={() => {
              setMode('manual')
              setError('')
            }}
          >
            <Smartphone size={14} />
            <span>手动填写</span>
          </button>
        </div>

        {mode === 'pairing' ? (
          <div className="remote-connect-field">
            <label>电脑端配对凭证（云同步 → 复制配对码）</label>
            <textarea
              rows={3}
              placeholder="粘贴 KDSYNC1:... 开头的配对码"
              value={pairingCode}
              onChange={(e) => setPairingCode(e.target.value)}
            />
          </div>
        ) : (
          <>
            <div className="remote-connect-field">
              <label>Cloudflare Worker 地址</label>
              <input
                type="url"
                placeholder="https://keeper-desk-sync.xxx.workers.dev"
                value={workerUrl}
                onChange={(e) => setWorkerUrl(e.target.value)}
              />
            </div>
            <div className="remote-connect-field">
              <label>同步密钥（KD1-...）</label>
              <input
                type="password"
                placeholder="输入同步密钥或自定义口令"
                value={syncKey}
                onChange={(e) => setSyncKey(e.target.value)}
              />
            </div>
          </>
        )}

        {(error || status.error) && (
          <div className="remote-connect-error">
            <WifiOff size={14} />
            <span>{error || status.error}</span>
          </div>
        )}

        <button
          type="button"
          className="btn-primary remote-connect-submit"
          disabled={busy}
          onClick={() => void handleConnect()}
        >
          <Wifi size={15} />
          <span>{busy ? '正在验证并建立加密隧道…' : '连接远端 Keeper Desk 主机'}</span>
        </button>

        {isDesktopCapableRuntime() && (
          <button
            type="button"
            className="sync-secondary-btn"
            style={{ width: '100%', justifyContent: 'center', marginTop: 8 }}
            disabled={busy}
            onClick={() => relayTransport.exitDesktopRemoteMode()}
          >
            <Monitor size={14} />
            <span>切回本机桌面模式</span>
          </button>
        )}

        <div className="remote-connect-footnote">
          <ShieldCheck size={14} />
          <span>
            密钥仅保存在当前设备本地；剧情、骰子与存档全程使用 AES-256-GCM 端到端加密传输。请确保远端电脑或 Linux 内核主机已开启中继在线。
          </span>
        </div>
      </div>
    </div>
  )
}
