import { useEffect, useState } from 'react'
import { X, ShieldCheck, Terminal, CheckCircle2, AlertTriangle, RefreshCw, KeyRound, Eye, EyeOff, Wifi, Monitor } from 'lucide-react'
import { api, type AcpAuthStatus, type AcpQuotaResponse, type RuntimeConfigPayload } from '../services/api'
import { isDesktopCapableRuntime, relayTransport } from '../services/relayTransport'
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
  onSaveRuntime: (cfg: RuntimeConfigPayload) => Promise<void>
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
  const [engineMode, setEngineMode] = useState<'acp' | 'openai_api' | 'remote_host'>('acp')
  const [acpTarget, setAcpTarget] = useState<'windows' | 'wsl' | 'native'>('windows')
  const [wslDistro, setWslDistro] = useState('Ubuntu-24.04')
  const [proxyUrl, setProxyUrl] = useState('http://127.0.0.1:7897')

  // Desktop remote host quick-connect state
  const [remotePairingInput, setRemotePairingInput] = useState('')
  const [remoteConnecting, setRemoteConnecting] = useState(false)
  const [remoteErr, setRemoteErr] = useState('')
  const [localSyncReady, setLocalSyncReady] = useState(false)
  const isDesktopCapable = isDesktopCapableRuntime()
  const isRemoteClient = relayTransport.isRemoteMode()
  const remoteHostInfo = relayTransport.getStatus()

  // Minimal 5 fields for OpenAI-compatible API key mode
  const [apiBaseUrl, setApiBaseUrl] = useState('')
  const [apiKey, setApiKey] = useState('')
  const [showApiKey, setShowApiKey] = useState(false)
  const [apiModel, setApiModel] = useState('')
  const [apiMaxContext, setApiMaxContext] = useState('128000')
  const [apiMaxOutput, setApiMaxOutput] = useState('8192')

  const [probingModels, setProbingModels] = useState(false)
  const [probedModels, setProbedModels] = useState<string[]>([])
  const [probeMsg, setProbeMsg] = useState<{ tone: 'ok' | 'warn' | 'err'; text: string } | null>(null)
  const [applyingRuntime, setApplyingRuntime] = useState(false)

  useEffect(() => {
    if (open && status) {
      setEngineMode(status.engineMode === 'openai_api' ? 'openai_api' : 'acp')
      if (status.acpTarget) setAcpTarget(status.acpTarget)
      if (status.wslDistro) setWslDistro(status.wslDistro)
      if (status.proxyUrl !== undefined) setProxyUrl(status.proxyUrl)
      if (status.apiBaseUrl !== undefined) setApiBaseUrl(status.apiBaseUrl)
      if (status.apiModel !== undefined) setApiModel(status.apiModel)
      if (status.apiMaxContext) setApiMaxContext(String(status.apiMaxContext))
      if (status.apiMaxOutput) setApiMaxOutput(String(status.apiMaxOutput))
      setApiKey('')
      setProbeMsg(null)
      setRemoteErr('')
      if (status.engineMode === 'openai_api' && status.availableModels?.length) {
        setProbedModels(status.availableModels.map((m) => m.modelId))
      }
    }
    if (open && isDesktopCapable && !isRemoteClient) {
      void api
        .getSyncStatus()
        .then((s) => setLocalSyncReady(Boolean(s?.config?.configured)))
        .catch(() => setLocalSyncReady(false))
    }
  }, [open, status, isDesktopCapable, isRemoteClient])

  const handleDesktopRemoteConnect = async (useLocalPairing: boolean) => {
    setRemoteErr('')
    setRemoteConnecting(true)
    try {
      // Turn off local host relay if enabled so this PC never competes with the remote host
      try {
        const rs = await api.getRelayStatus()
        if (rs?.enabled) {
          await api.setRelayEnabled(false)
        }
      } catch {
        // best effort
      }
      if (useLocalPairing) {
        const res = await api.getSyncPairingCode()
        await relayTransport.enterDesktopRemoteMode({ pairingCode: res.pairingCode })
      } else {
        const code = remotePairingInput.trim()
        if (!code) {
          throw new Error('请先粘贴远端主机的 KDSYNC1:... 配对凭证')
        }
        await relayTransport.enterDesktopRemoteMode({ pairingCode: code })
      }
    } catch (err) {
      setRemoteErr(err instanceof Error ? err.message : String(err))
      setRemoteConnecting(false)
    }
  }

  if (!open) return null

  const connected = Boolean(status?.connected)
  const activeEngine = status?.engineMode === 'openai_api' ? 'openai_api' : 'acp'
  const isNativeHost = status?.acpTarget === 'native'
  const remoteHostLabel = remoteHostInfo.hostDeviceName || '远端主机'
  const modelOptions = status?.modelOptions ?? []
  const thoughtOptions = status?.thoughtOptions ?? [
    { value: 'low', name: 'Low' },
    { value: 'medium', name: 'Medium' },
    { value: 'high', name: 'High' },
    { value: 'xhigh', name: 'Extra' },
  ]

  const acpDirty =
    engineMode !== activeEngine ||
    acpTarget !== (status?.acpTarget ?? 'windows') ||
    wslDistro !== (status?.wslDistro ?? 'Ubuntu-24.04') ||
    proxyUrl !== (status?.proxyUrl ?? '')

  const parsedMaxCtx = Math.max(4096, Number.parseInt(apiMaxContext, 10) || 128000)
  const parsedMaxOut = Math.max(256, Number.parseInt(apiMaxOutput, 10) || 8192)
  const apiDirty =
    engineMode !== activeEngine ||
    apiBaseUrl.trim() !== (status?.apiBaseUrl ?? '') ||
    apiKey.trim().length > 0 ||
    apiModel.trim() !== (status?.apiModel ?? '') ||
    parsedMaxCtx !== (status?.apiMaxContext ?? 128000) ||
    parsedMaxOut !== (status?.apiMaxOutput ?? 8192) ||
    proxyUrl !== (status?.proxyUrl ?? '')

  const handleApplyRuntime = async () => {
    if (engineMode === 'remote_host') return
    setApplyingRuntime(true)
    setProbeMsg(null)
    try {
      await onSaveRuntime({
        engineMode,
        acpTarget,
        wslDistro,
        proxyUrl,
        apiBaseUrl: apiBaseUrl.trim(),
        apiKey: apiKey.trim() || undefined,
        apiModel: apiModel.trim(),
        apiMaxContext: parsedMaxCtx,
        apiMaxOutput: parsedMaxOut,
      })
      setApiKey('')
    } finally {
      setApplyingRuntime(false)
    }
  }

  const handleProbeModels = async () => {
    if (!apiBaseUrl.trim()) {
      setProbeMsg({ tone: 'err', text: '请先填写 API 地址（例如 https://api.openai.com/v1）' })
      return
    }
    if (!apiKey.trim() && !status?.apiHasKey) {
      setProbeMsg({ tone: 'err', text: '请先填写 API 密钥' })
      return
    }
    setProbingModels(true)
    setProbeMsg(null)
    try {
      const res = await api.probeApiModels({
        apiBaseUrl: apiBaseUrl.trim(),
        apiKey: apiKey.trim() || undefined,
        proxyUrl,
      })
      if (!res.ok) {
        setProbeMsg({
          tone: 'warn',
          text:
            res.warning ||
            '未能获取模型列表——不影响切换使用，请直接手动填写模型名并点击下方按钮保存切换。',
        })
        return
      }
      const ids = (res.models || []).map((m) => m.modelId).filter(Boolean)
      setProbedModels(ids)
      if (ids.length > 0 && !apiModel.trim()) {
        setApiModel(ids[0])
      }
      setProbeMsg({
        tone: 'ok',
        text: ids.length > 0 ? `连接成功，发现 ${ids.length} 个可用模型` : '连接成功（服务端未返回模型列表，可手动填写模型名）',
      })
    } catch (err) {
      setProbeMsg({
        tone: 'warn',
        text: `未能获取模型列表（${String(err)}）——不影响切换使用，请手动填写模型名并直接保存切换。`,
      })
    } finally {
      setProbingModels(false)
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
            <div className="modal-kicker">MODEL ENGINE · 守秘人驱动引擎</div>
            <h2 className="modal-title">模型引擎与运行环境</h2>
          </div>
          <button className="icon-btn" onClick={onClose}>
            <X size={16} />
          </button>
        </div>

        <div className="modal-body">
          {/* Engine Mode Segmented Switcher */}
          <div
            style={{
              display: 'grid',
              gridTemplateColumns: isDesktopCapable ? '1fr 1fr 1fr' : '1fr 1fr',
              gap: 6,
              padding: 4,
              borderRadius: 'var(--radius-sm)',
              background: 'var(--bg-canvas)',
              border: '1px solid var(--border-subtle)',
            }}
          >
            <button
              type="button"
              onClick={() => setEngineMode('acp')}
              style={{
                padding: '7px 10px',
                borderRadius: 'calc(var(--radius-sm) - 2px)',
                border: 'none',
                cursor: 'pointer',
                fontSize: 12.5,
                fontWeight: engineMode === 'acp' ? 600 : 500,
                background: engineMode === 'acp' ? 'var(--bg-surface)' : 'transparent',
                color: engineMode === 'acp' ? 'var(--text-primary)' : 'var(--text-muted)',
                boxShadow: engineMode === 'acp' ? 'var(--shadow-sm)' : 'none',
                display: 'inline-flex',
                alignItems: 'center',
                justifyContent: 'center',
                gap: 6,
              }}
            >
              <Terminal size={13} />
              官方 ACP
            </button>
            <button
              type="button"
              onClick={() => setEngineMode('openai_api')}
              style={{
                padding: '7px 10px',
                borderRadius: 'calc(var(--radius-sm) - 2px)',
                border: 'none',
                cursor: 'pointer',
                fontSize: 12.5,
                fontWeight: engineMode === 'openai_api' ? 600 : 500,
                background: engineMode === 'openai_api' ? 'var(--bg-surface)' : 'transparent',
                color: engineMode === 'openai_api' ? 'var(--text-primary)' : 'var(--text-muted)',
                boxShadow: engineMode === 'openai_api' ? 'var(--shadow-sm)' : 'none',
                display: 'inline-flex',
                alignItems: 'center',
                justifyContent: 'center',
                gap: 6,
              }}
            >
              <KeyRound size={13} />
              自定义 API
            </button>
            {isDesktopCapable && (
              <button
                type="button"
                onClick={() => setEngineMode('remote_host')}
                style={{
                  padding: '7px 10px',
                  borderRadius: 'calc(var(--radius-sm) - 2px)',
                  border: 'none',
                  cursor: 'pointer',
                  fontSize: 12.5,
                  fontWeight: engineMode === 'remote_host' ? 600 : 500,
                  background: engineMode === 'remote_host' ? 'var(--bg-surface)' : 'transparent',
                  color:
                    engineMode === 'remote_host'
                      ? 'var(--text-primary)'
                      : isRemoteClient
                        ? 'var(--ok)'
                        : 'var(--text-muted)',
                  boxShadow: engineMode === 'remote_host' ? 'var(--shadow-sm)' : 'none',
                  display: 'inline-flex',
                  alignItems: 'center',
                  justifyContent: 'center',
                  gap: 6,
                }}
              >
                <Wifi size={13} />
                {isRemoteClient ? '远端主机 · 已连' : '远端主机'}
              </button>
            )}
          </div>

          {engineMode === 'remote_host' && isDesktopCapable && (
            <div
              style={{
                display: 'flex',
                flexDirection: 'column',
                gap: 10,
                padding: '12px 14px',
                borderRadius: 'var(--radius-sm)',
                background: 'var(--bg-canvas)',
                border: '1px solid var(--border-subtle)',
              }}
            >
              {isRemoteClient ? (
                <>
                  <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
                    <strong style={{ fontSize: 13 }}>当前正处于桌面端远程客户端模式</strong>
                    <span style={{ fontSize: 12, color: remoteHostInfo.hostOnline ? 'var(--ok)' : 'var(--warn)', fontWeight: 600 }}>
                      {remoteHostInfo.hostOnline
                        ? `● 在线 · ${remoteHostInfo.hostDeviceName || '远端主机'}`
                        : '● 远端离线'}
                    </span>
                  </div>
                  <p style={{ margin: 0, fontSize: 12, color: 'var(--text-secondary)', lineHeight: 1.6 }}>
                    本窗口与手机 App 共享同一个远端内核、活跃会话与订阅额度；上方「官方 ACP」和「自定义 API」页签可直接管理远端主机的引擎设置。
                  </p>
                  <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
                    <button
                      type="button"
                      className="btn-primary btn-sm"
                      onClick={() => relayTransport.exitDesktopRemoteMode()}
                    >
                      <Monitor size={13} />
                      切回本机桌面模式
                    </button>
                    <button
                      type="button"
                      className="btn-ghost btn-sm"
                      onClick={() => {
                        if (window.confirm('要断开当前远端主机并重新输入配对码吗？')) {
                          relayTransport.disconnectAndClear()
                          onClose()
                        }
                      }}
                    >
                      更换远端主机
                    </button>
                  </div>
                </>
              ) : (
                <>
                  <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
                    <strong style={{ fontSize: 13 }}>直连云端 Linux / 远端主机</strong>
                    <span style={{ fontSize: 11.5, color: 'var(--text-muted)' }}>无需本机安装 agy</span>
                  </div>
                  <p style={{ margin: 0, fontSize: 12, color: 'var(--text-secondary)', lineHeight: 1.6 }}>
                    通过 Cloudflare 端到端加密中继直连已在云主机 / NAS 运行的 Linux 无头内核，与手机共享同一个热会话、订阅额度与存档，随时可一键切回本机。
                  </p>
                  {localSyncReady && (
                    <button
                      type="button"
                      className="btn-primary btn-sm"
                      disabled={remoteConnecting}
                      onClick={() => void handleDesktopRemoteConnect(true)}
                      style={{ alignSelf: 'flex-start' }}
                    >
                      <Wifi size={13} />
                      {remoteConnecting ? '正在验证并切换…' : '使用本机云同步配对凭证一键直连'}
                    </button>
                  )}
                  <div className="form-field" style={{ margin: 0 }}>
                    <label style={{ fontSize: 11.5 }}>
                      {localSyncReady ? '或粘贴其他主机的配对凭证（KDSYNC1:...）' : '粘贴远端主机配对凭证（KDSYNC1:...）'}
                    </label>
                    <textarea
                      className="field-input"
                      rows={2}
                      placeholder="粘贴 KDSYNC1:... 开头的配对码（在 Linux 端运行 keeper-server --init-pairing 获取）"
                      value={remotePairingInput}
                      onChange={(e) => setRemotePairingInput(e.target.value)}
                      style={{ fontFamily: 'var(--font-mono)', fontSize: 12, resize: 'vertical' }}
                    />
                  </div>
                  {remoteErr && (
                    <div style={{ fontSize: 12, color: 'var(--danger)' }}>{remoteErr}</div>
                  )}
                  <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
                    <button
                      type="button"
                      className={localSyncReady ? 'btn-ghost btn-sm' : 'btn-primary btn-sm'}
                      disabled={remoteConnecting || !remotePairingInput.trim()}
                      onClick={() => void handleDesktopRemoteConnect(false)}
                    >
                      <Wifi size={13} />
                      {remoteConnecting ? '正在验证连接…' : '使用配对码连接远端主机'}
                    </button>
                  </div>
                </>
              )}
            </div>
          )}

          {/* Live Status Card */}
          {engineMode !== 'remote_host' && (
          <>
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
                {backendOnline
                  ? isRemoteClient
                    ? `远端在线 · ${remoteHostLabel}`
                    : '在线'
                  : '未连接'}
              </span>
            </div>
            <div style={{ display: 'flex', justifyContent: 'space-between' }}>
              <span style={{ color: 'var(--text-muted)' }}>当前生效引擎</span>
              <span className="tabular">
                {activeEngine === 'openai_api'
                  ? `${isRemoteClient ? '远端 ' : ''}自定义 API · ${status?.apiModel || '未填模型'}`
                  : status?.version
                    ? `${
                        status.acpTarget === 'native'
                          ? isRemoteClient
                            ? '远端原生 ACP'
                            : '原生 ACP'
                          : status.acpTarget === 'wsl'
                            ? `${isRemoteClient ? '远端 ' : ''}WSL (${status.wslDistro})`
                            : isRemoteClient
                              ? '远端 Windows ACP'
                              : '本机 ACP'
                      } · v${status.version}`
                    : '未检测到 agy'}
              </span>
            </div>
            <div style={{ display: 'flex', justifyContent: 'space-between' }}>
              <span style={{ color: 'var(--text-muted)' }}>连接状态</span>
              <span
                style={{
                  color: connected
                    ? status?.warning
                      ? 'var(--warn, #d97706)'
                      : 'var(--ok)'
                    : 'var(--danger)',
                  fontWeight: 600,
                  display: 'inline-flex',
                  alignItems: 'center',
                  gap: 5,
                }}
              >
                {connected && status?.warning ? <AlertTriangle size={13} /> : <CheckCircle2 size={13} />}
                {connected
                  ? activeEngine === 'openai_api'
                    ? status?.warning
                      ? 'API 已启用（模型列表未拉通）'
                      : 'API 就绪'
                    : 'ACP 握手就绪'
                  : status?.error || '未就绪'}
              </span>
            </div>
            {connected && activeEngine === 'openai_api' && status?.warning && (
              <div
                style={{
                  marginTop: 4,
                  padding: '6px 9px',
                  borderRadius: 6,
                  fontSize: 11.5,
                  lineHeight: 1.5,
                  background: 'rgba(217, 119, 6, 0.1)',
                  border: '1px solid rgba(217, 119, 6, 0.28)',
                  color: 'var(--warn, #b45309)',
                }}
              >
                {status.warning}
              </div>
            )}
            {connected && activeEngine === 'acp' && status?.subscriptionTier && (
              <div style={{ display: 'flex', justifyContent: 'space-between' }}>
                <span style={{ color: 'var(--text-muted)' }}>当前订阅</span>
                <span style={{ fontWeight: 500, color: 'var(--text-primary)' }}>
                  {status.subscriptionTier}
                </span>
              </div>
            )}
          </div>

          {engineMode === 'openai_api' ? (
            <>
              <div className="field-group">
                <label className="field-label">API 地址（OpenAI 兼容 Base URL）</label>
                <input
                  className="field-input tabular"
                  placeholder="https://api.openai.com/v1"
                  value={apiBaseUrl}
                  onChange={(e) => setApiBaseUrl(e.target.value)}
                />
              </div>

              <div className="field-group">
                <label className="field-label">
                  API 密钥（仅保存在{isRemoteClient ? '远端主机' : '本机'}）
                </label>
                <div style={{ display: 'flex', gap: 6 }}>
                  <input
                    className="field-input tabular"
                    type={showApiKey ? 'text' : 'password'}
                    placeholder={
                      status?.apiHasKey
                        ? `已保存 (${status.apiKeyPreview || '****'})，留空保持不变`
                        : 'sk-... 或服务商提供的 Bearer Key'
                    }
                    value={apiKey}
                    onChange={(e) => setApiKey(e.target.value)}
                    style={{ flex: 1 }}
                  />
                  <button
                    type="button"
                    className="icon-btn"
                    title={showApiKey ? '隐藏密钥' : '显示密钥'}
                    onClick={() => setShowApiKey((v) => !v)}
                  >
                    {showApiKey ? <EyeOff size={15} /> : <Eye size={15} />}
                  </button>
                </div>
              </div>

              <div className="field-group">
                <label className="field-label">模型名称</label>
                <div style={{ display: 'flex', gap: 6 }}>
                  <input
                    className="field-input tabular"
                    placeholder="例如 gpt-4o / deepseek-chat / step-5"
                    value={apiModel}
                    onChange={(e) => setApiModel(e.target.value)}
                    style={{ flex: 1 }}
                  />
                  <button
                    type="button"
                    className="btn-ghost"
                    disabled={!backendOnline || probingModels}
                    onClick={() => void handleProbeModels()}
                    style={{ whiteSpace: 'nowrap' }}
                  >
                    <RefreshCw size={12} className={probingModels ? 'spin' : ''} />
                    {probingModels ? '探测中…' : '拉取模型'}
                  </button>
                </div>
                {probedModels.length > 0 && (
                  <div style={{ display: 'flex', flexWrap: 'wrap', gap: 5, marginTop: 6 }}>
                    {probedModels.slice(0, 12).map((mid) => (
                      <button
                        key={mid}
                        type="button"
                        onClick={() => setApiModel(mid)}
                        style={{
                          padding: '3px 8px',
                          borderRadius: 999,
                          fontSize: 11.5,
                          cursor: 'pointer',
                          border:
                            apiModel.trim() === mid
                              ? '1px solid var(--accent)'
                              : '1px solid var(--border-subtle)',
                          background:
                            apiModel.trim() === mid ? 'var(--accent-soft)' : 'var(--bg-canvas)',
                          color:
                            apiModel.trim() === mid ? 'var(--accent)' : 'var(--text-secondary)',
                        }}
                      >
                        {mid}
                      </button>
                    ))}
                  </div>
                )}
                {probeMsg && (
                  <div
                    style={{
                      marginTop: 5,
                      fontSize: 11.5,
                      color:
                        probeMsg.tone === 'ok'
                          ? 'var(--ok)'
                          : probeMsg.tone === 'warn'
                            ? 'var(--warn, #d97706)'
                            : 'var(--danger)',
                    }}
                  >
                    {probeMsg.text}
                  </div>
                )}
              </div>

              <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 8 }}>
                <div className="field-group">
                  <label className="field-label">最大上下文（Tokens）</label>
                  <input
                    className="field-input tabular"
                    type="number"
                    min={4096}
                    step={1024}
                    value={apiMaxContext}
                    onChange={(e) => setApiMaxContext(e.target.value)}
                  />
                </div>

                <div className="field-group">
                  <label className="field-label">最大输出上下文（Tokens）</label>
                  <input
                    className="field-input tabular"
                    type="number"
                    min={256}
                    step={256}
                    value={apiMaxOutput}
                    onChange={(e) => setApiMaxOutput(e.target.value)}
                  />
                </div>
              </div>

              <div className="field-group">
                <label className="field-label">出网代理（可选，直连请留空）</label>
                <input
                  className="field-input tabular"
                  placeholder="留空则直连；需要代理时填 http://127.0.0.1:7897"
                  value={proxyUrl}
                  onChange={(e) => setProxyUrl(e.target.value)}
                />
              </div>

              <button
                className="btn-primary"
                disabled={
                  !backendOnline ||
                  applyingRuntime ||
                  !apiBaseUrl.trim() ||
                  !apiModel.trim() ||
                  (!apiKey.trim() && !status?.apiHasKey)
                }
                onClick={() => void handleApplyRuntime()}
                style={{ width: '100%' }}
              >
                {applyingRuntime
                  ? '正在保存并切换 API 配置…'
                  : activeEngine === 'openai_api'
                    ? apiDirty
                      ? '保存 API 配置'
                      : '重新检测模型列表'
                    : '保存并切换到自定义 API 模式'}
              </button>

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
                  API 密钥仅加密或受限权限保存在{isRemoteClient ? '远端主机' : '本机'}配置中，不会随云同步上传；KP 暗仓工具与独立核心 NPC 隔离会话均在进程内原生运行。
                </span>
              </div>
            </>
          ) : (
            <>
              {connected && activeEngine === 'acp' && quota?.supported && quota.groups.length > 0 && (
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
                  <label className="field-label">
                    {isNativeHost ? '运行环境' : '运行环境（账号隔离）'}
                  </label>
                  {isNativeHost ? (
                    <div
                      className="field-input"
                      style={{
                        display: 'flex',
                        alignItems: 'center',
                        color: 'var(--text-secondary)',
                        background: 'var(--bg-canvas)',
                        cursor: 'default',
                      }}
                    >
                      {isRemoteClient
                        ? `远端原生环境（${remoteHostLabel}）`
                        : '本机原生环境（Linux / macOS）'}
                    </div>
                  ) : (
                    <select
                      className="field-input"
                      value={acpTarget}
                      onChange={(e) => setAcpTarget(e.target.value as 'windows' | 'wsl')}
                    >
                      <option value="windows">本机 Windows（共主号）</option>
                      <option value="wsl">WSL2 隔离环境（独立登录）</option>
                    </select>
                  )}
                </div>

                <div className="field-group">
                  <label className="field-label">
                    {isNativeHost || isRemoteClient
                      ? '出网代理 (HTTP/HTTPS)'
                      : '本机代理 (HTTP/HTTPS)'}
                  </label>
                  <input
                    className="field-input tabular"
                    placeholder={
                      isNativeHost || isRemoteClient
                        ? '留空直连；需要时填 http://127.0.0.1:7897'
                        : 'http://127.0.0.1:7897'
                    }
                    value={proxyUrl}
                    onChange={(e) => setProxyUrl(e.target.value)}
                  />
                </div>
              </div>

              {!isNativeHost && acpTarget === 'wsl' && (
                <div className="field-group">
                  <label className="field-label">WSL 发行版名称</label>
                  <input
                    className="field-input tabular"
                    value={wslDistro}
                    onChange={(e) => setWslDistro(e.target.value)}
                  />
                </div>
              )}

              {acpDirty && (
                <button
                  className="btn-primary"
                  disabled={!backendOnline || applyingRuntime}
                  onClick={() => void handleApplyRuntime()}
                  style={{ width: '100%' }}
                >
                  {applyingRuntime
                    ? '正在切换并检测环境…'
                    : activeEngine !== 'acp'
                      ? '切换回官方 ACP 模式'
                      : '应用运行环境与代理配置'}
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
                  {isNativeHost
                    ? isRemoteClient
                      ? `当前连接的是远端原生主机（${remoteHostLabel}），模型调用与 ACP 会话均在远端直接运行，不依赖本机 Windows / WSL2 环境。`
                      : '当前使用本机原生 agy 环境运行，可通过下方「ACP 登录」完成或刷新账号授权。'
                    : '切到 WSL2 后请点击下方「ACP 登录」在新终端中登录第二个 Google 号，不会影响 Windows 反重力主号。'}
                </span>
              </div>
            </>
          )}
          </>
          )}

          {engineMode !== 'remote_host' && (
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
          )}

          <div className="modal-actions-row">
            {engineMode === 'acp' && (
              <button className="btn-ghost" onClick={onTriggerLogin} disabled={!backendOnline}>
                <Terminal size={14} />
                ACP 登录
              </button>
            )}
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
