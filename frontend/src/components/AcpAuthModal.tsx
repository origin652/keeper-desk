import { useEffect, useState } from 'react'
import { X, ShieldCheck, Terminal, CheckCircle2, RefreshCw } from 'lucide-react'
import type { AcpAuthStatus, AcpQuotaResponse } from '../services/api'
import { formatResetCountdown, quotaTone } from '../utils/quotaFormat'

interface AcpAuthModalProps {
  open: boolean
  status: AcpAuthStatus | null
  quota?: AcpQuotaResponse | null
  quotaRefreshing?: boolean
  backendOnline: boolean
  npcModelTier: string
  showDemoCampaigns: boolean
  onClose: () => void
  onTriggerLogin: () => void
  onRefresh: () => void
  onRefreshQuota?: () => void
  onToggleShowDemo: (next: boolean) => void
  onUpdateConfig: (cfg: {
    kpModel?: string
    kpThoughtLevel?: string
    npcModelTier?: string
  }) => void
  onSaveRuntime: (cfg: {
    acpTarget: 'windows' | 'wsl'
    wslDistro: string
    proxyUrl: string
  }) => Promise<void>
}

const NPC_TIER_OPTS = [
  { value: 'inherit', name: '跟随 KP（同步模型与思考等级）' },
  { value: 'pro', name: 'Pro（高智能复杂角色）' },
  { value: 'flash', name: 'Flash（快速对话响应）' },
  { value: 'flash_lite', name: 'Flash Lite（极速轻量）' },
]

export function AcpAuthModal({
  open,
  status,
  quota,
  quotaRefreshing,
  backendOnline,
  npcModelTier,
  showDemoCampaigns,
  onClose,
  onTriggerLogin,
  onRefresh,
  onRefreshQuota,
  onToggleShowDemo,
  onUpdateConfig,
  onSaveRuntime,
}: AcpAuthModalProps) {
  const [acpTarget, setAcpTarget] = useState<'windows' | 'wsl'>('windows')
  const [wslDistro, setWslDistro] = useState('Ubuntu-24.04')
  const [proxyUrl, setProxyUrl] = useState('http://127.0.0.1:7897')
  const [applyingRuntime, setApplyingRuntime] = useState(false)

  useEffect(() => {
    if (open && status) {
      if (status.acpTarget) setAcpTarget(status.acpTarget)
      if (status.wslDistro) setWslDistro(status.wslDistro)
      if (status.proxyUrl !== undefined) setProxyUrl(status.proxyUrl)
    }
  }, [open, status])

  if (!open) return null

  const connected = Boolean(status?.connected)
  const modelOptions = status?.modelOptions ?? []
  const thoughtOptions = status?.thoughtOptions ?? [
    { value: 'low', name: 'Low' },
    { value: 'medium', name: 'Medium' },
    { value: 'high', name: 'High' },
    { value: 'xhigh', name: 'Extra' },
  ]

  const runtimeDirty =
    acpTarget !== (status?.acpTarget ?? 'windows') ||
    wslDistro !== (status?.wslDistro ?? 'Ubuntu-24.04') ||
    proxyUrl !== (status?.proxyUrl ?? '')

  const handleApplyRuntime = async () => {
    setApplyingRuntime(true)
    try {
      await onSaveRuntime({ acpTarget, wslDistro, proxyUrl })
    } finally {
      setApplyingRuntime(false)
    }
  }

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div
        className="modal-card animate-entry"
        onClick={(e) => e.stopPropagation()}
        role="dialog"
        aria-modal="true"
      >
        <div className="modal-header">
          <div>
            <div className="modal-kicker">AGENT CLIENT PROTOCOL · 模型与运行环境</div>
            <h2 className="modal-title">Antigravity ACP 设置</h2>
          </div>
          <button className="icon-btn" onClick={onClose}>
            <X size={16} />
          </button>
        </div>

        <div className="modal-body">
          <div
            style={{
              padding: '10px 12px',
              borderRadius: 'var(--radius-sm)',
              background: 'var(--bg-canvas)',
              border: '1px solid var(--border-subtle)',
              display: 'flex',
              flexDirection: 'column',
              gap: 5,
              fontSize: 12.5,
            }}
          >
            <div style={{ display: 'flex', justifyContent: 'space-between' }}>
              <span style={{ color: 'var(--text-muted)' }}>后端桥接</span>
              <span
                className="tabular"
                style={{ color: backendOnline ? 'var(--ok)' : 'var(--danger)' }}
              >
                {backendOnline ? '127.0.0.1:8765 · 在线' : '未连接'}
              </span>
            </div>
            <div style={{ display: 'flex', justifyContent: 'space-between' }}>
              <span style={{ color: 'var(--text-muted)' }}>当前引擎</span>
              <span className="tabular">
                {status?.version
                  ? `${status.acpTarget === 'wsl' ? `WSL (${status.wslDistro})` : 'Windows'} · v${status.version}`
                  : '未检测到 agy'}
              </span>
            </div>
            <div style={{ display: 'flex', justifyContent: 'space-between' }}>
              <span style={{ color: 'var(--text-muted)' }}>鉴权状态</span>
              <span
                style={{
                  color: connected ? 'var(--ok)' : 'var(--danger)',
                  fontWeight: 600,
                  display: 'inline-flex',
                  alignItems: 'center',
                  gap: 5,
                }}
              >
                <CheckCircle2 size={13} />
                {connected ? 'ACP 握手就绪' : status?.error || '待登录'}
              </span>
            </div>
            {connected && status?.subscriptionTier && (
              <div style={{ display: 'flex', justifyContent: 'space-between' }}>
                <span style={{ color: 'var(--text-muted)' }}>当前订阅</span>
                <span style={{ fontWeight: 500, color: 'var(--text-primary)' }}>
                  {status.subscriptionTier}
                </span>
              </div>
            )}
          </div>

          {connected && quota?.supported && quota.groups.length > 0 && (
            <div className="modal-quota-box">
              <div className="modal-quota-head">
                <span>账号额度剩余（agy usage）</span>
                {onRefreshQuota && (
                  <button
                    type="button"
                    className="modal-quota-refresh"
                    disabled={quotaRefreshing}
                    onClick={onRefreshQuota}
                  >
                    <RefreshCw size={11} className={quotaRefreshing ? 'spin' : ''} />
                    {quotaRefreshing ? '刷新中…' : '刷新'}
                  </button>
                )}
              </div>
              {quota.groups.map((grp) => (
                <div key={grp.name} className="modal-quota-group">
                  <div className="modal-quota-group-title">
                    <strong>{grp.name}</strong>
                    {grp.description && (
                      <span className="modal-quota-group-desc">
                        {grp.description.replace(/^Models within this group:\s*/i, '')}
                      </span>
                    )}
                  </div>
                  <div className="modal-quota-buckets">
                    {grp.buckets.map((b) => {
                      const tone = quotaTone(b.remainingPercent)
                      const resetLabel = formatResetCountdown(b.resetTime)
                      return (
                        <div key={b.id} className="modal-quota-bucket">
                          <div className="modal-quota-bucket-row">
                            <span className="modal-quota-bucket-name">
                              {b.window === '5h'
                                ? '5 小时额度'
                                : b.window === 'weekly'
                                  ? '每周额度'
                                  : b.name || b.label}
                            </span>
                            <span className="modal-quota-bucket-meta tabular">
                              {resetLabel && (
                                <span className="modal-quota-reset">{resetLabel}</span>
                              )}
                              <strong className={`acp-quota-pct ${tone}`}>
                                {b.remainingPercent}%
                              </strong>
                            </span>
                          </div>
                          <div className="acp-quota-track modal">
                            <div
                              className={`acp-quota-fill ${tone}`}
                              style={{ width: `${Math.max(2, b.remainingPercent)}%` }}
                            />
                          </div>
                        </div>
                      )
                    })}
                  </div>
                </div>
              ))}
            </div>
          )}

          <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 8 }}>
            <div className="field-group">
              <label className="field-label">运行环境（账号隔离）</label>
              <select
                className="field-input"
                value={acpTarget}
                onChange={(e) => setAcpTarget(e.target.value as 'windows' | 'wsl')}
              >
                <option value="windows">本机 Windows（共主号）</option>
                <option value="wsl">WSL2 隔离环境（独立登录）</option>
              </select>
            </div>

            <div className="field-group">
              <label className="field-label">本机代理 (HTTP/HTTPS)</label>
              <input
                className="field-input tabular"
                placeholder="http://127.0.0.1:7897"
                value={proxyUrl}
                onChange={(e) => setProxyUrl(e.target.value)}
              />
            </div>
          </div>

          {acpTarget === 'wsl' && (
            <div className="field-group">
              <label className="field-label">WSL 发行版名称</label>
              <input
                className="field-input tabular"
                value={wslDistro}
                onChange={(e) => setWslDistro(e.target.value)}
              />
            </div>
          )}

          {runtimeDirty && (
            <button
              className="btn-primary"
              disabled={!backendOnline || applyingRuntime}
              onClick={() => void handleApplyRuntime()}
              style={{ width: '100%' }}
            >
              {applyingRuntime ? '正在切换并检测环境…' : '应用运行环境与代理配置'}
            </button>
          )}

          <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 8 }}>
            <div className="field-group">
              <label className="field-label">KP 模型</label>
              <select
                className="field-input"
                value={status?.currentModel || modelOptions[0]?.value || ''}
                onChange={(e) => onUpdateConfig({ kpModel: e.target.value })}
              >
                {modelOptions.length > 0 ? (
                  modelOptions.map((m) => (
                    <option key={m.value} value={m.value}>
                      {m.name}
                    </option>
                  ))
                ) : (
                  <option value="">Antigravity 默认模型</option>
                )}
              </select>
            </div>

            <div className="field-group">
              <label className="field-label">KP 思考等级</label>
              <select
                className="field-input"
                value={status?.currentThoughtLevel || 'high'}
                onChange={(e) => onUpdateConfig({ kpThoughtLevel: e.target.value })}
              >
                {thoughtOptions.map((t) => (
                  <option key={t.value} value={t.value}>
                    {t.name}
                  </option>
                ))}
              </select>
            </div>
          </div>

          <div className="field-group">
            <label className="field-label">核心角色（Subagent）模型档位</label>
            <select
              className="field-input"
              value={npcModelTier}
              onChange={(e) => onUpdateConfig({ npcModelTier: e.target.value })}
            >
              {NPC_TIER_OPTS.map((opt) => (
                <option key={opt.value} value={opt.value}>
                  {opt.name}
                </option>
              ))}
            </select>
          </div>

          <div
            style={{
              display: 'flex',
              gap: 9,
              alignItems: 'flex-start',
              fontSize: 11.5,
              lineHeight: 1.55,
              color: 'var(--text-muted)',
            }}
          >
            <ShieldCheck
              size={15}
              style={{ color: 'var(--ok)', flexShrink: 0, marginTop: 2 }}
            />
            <span>
              切到 WSL2 后请点击下方「ACP 登录」在新终端中登录第二个 Google 号，不会影响 Windows 反重力主号。
            </span>
          </div>

          <div
            style={{
              borderTop: '1px solid var(--border-subtle)',
              paddingTop: 10,
              display: 'flex',
              flexDirection: 'column',
              gap: 6,
            }}
          >
            <div style={{ fontSize: 11, fontWeight: 600, color: 'var(--text-muted)' }}>
              开发者选项
            </div>
            <label className="sync-toggle-row">
              <input
                type="checkbox"
                checked={showDemoCampaigns}
                onChange={(e) => onToggleShowDemo(e.target.checked)}
              />
              <span>显示内置演示存档与离线界面触发器</span>
            </label>
          </div>

          <div className="modal-actions-row">
            <button className="btn-ghost" onClick={onTriggerLogin} disabled={!backendOnline}>
              <Terminal size={14} />
              ACP 登录
            </button>
            <button className="btn-ghost" onClick={onRefresh} disabled={!backendOnline}>
              <RefreshCw size={13} />
              刷新
            </button>
            <button className="btn-primary" onClick={onClose}>
              完成
            </button>
          </div>
        </div>
      </div>
    </div>
  )
}
