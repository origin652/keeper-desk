import { useEffect, useState } from 'react'
import {
  X,
  Cloud,
  KeyRound,
  Copy,
  Check,
  RefreshCw,
  ShieldCheck,
  AlertTriangle,
  History,
  Download,
  FolderInput,
  Monitor,
  Smartphone,
  Wifi,
} from 'lucide-react'
import {
  api,
  type CloudCampaignInfo,
  type RelayHostStatus,
  type SyncConflictInfo,
  type SyncStatusResponse,
} from '../services/api'
import { isDesktopCapableRuntime, relayTransport } from '../services/relayTransport'

interface SyncModalProps {
  open: boolean
  activeCampaignId: string
  syncStatus: SyncStatusResponse | null
  onClose: () => void
  onStatusChange: (status: SyncStatusResponse) => void
  onCampaignsChanged: () => Promise<void>
  onToast: (msg: string) => void
}

const DEFAULT_WORKER_URL =
  (import.meta.env.VITE_SYNC_WORKER_URL as string | undefined) || ''

export function SyncModal({
  open,
  activeCampaignId,
  syncStatus,
  onClose,
  onStatusChange,
  onCampaignsChanged,
  onToast,
}: SyncModalProps) {
  const [tab, setTab] = useState<'config' | 'cloud' | 'conflicts'>('config')
  const [workerUrl, setWorkerUrl] = useState(DEFAULT_WORKER_URL)
  const [syncKey, setSyncKey] = useState('')
  const [deviceName, setDeviceName] = useState('')
  const [autoSync, setAutoSync] = useState(true)
  const [pairingInput, setPairingInput] = useState('')
  const [copiedPairing, setCopiedPairing] = useState(false)
  const [busy, setBusy] = useState(false)
  const [cloudCampaigns, setCloudCampaigns] = useState<CloudCampaignInfo[]>([])
  const [snapshots, setSnapshots] = useState<number[]>([])
  const [importPath, setImportPath] = useState('')
  const [relayStatus, setRelayStatus] = useState<RelayHostStatus | null>(null)
  const [relayBusy, setRelayBusy] = useState(false)
  const [desktopRemoteBusy, setDesktopRemoteBusy] = useState(false)
  const isRemoteClient = relayTransport.isRemoteMode()
  const isDesktopCapable = isDesktopCapableRuntime()

  const handleEnterDesktopRemote = async (useCurrentPairing: boolean) => {
    setDesktopRemoteBusy(true)
    try {
      // Automatically turn off local host relay so this PC doesn't compete with the remote host
      if (relayStatus?.enabled) {
        try {
          await api.setRelayEnabled(false)
        } catch {
          // ignore best-effort cleanup
        }
      }
      if (useCurrentPairing && syncStatus?.config.configured) {
        const res = await api.getSyncPairingCode()
        await relayTransport.enterDesktopRemoteMode({ pairingCode: res.pairingCode })
      } else {
        await relayTransport.enterDesktopRemoteMode({ clearExisting: true })
      }
    } catch (err) {
      onToast(`切换远程客户端模式失败：${String(err)}`)
      setDesktopRemoteBusy(false)
    }
  }

  useEffect(() => {
    if (!open) return
    if (syncStatus?.config) {
      setWorkerUrl(syncStatus.config.workerUrl || DEFAULT_WORKER_URL)
      setDeviceName(syncStatus.config.deviceName || '')
      setAutoSync(syncStatus.config.autoSync)
    }
    if (syncStatus?.conflicts && syncStatus.conflicts.length > 0) {
      setTab('conflicts')
    }
    if (!isRemoteClient) {
      void api
        .getRelayStatus()
        .then(setRelayStatus)
        .catch(() => setRelayStatus(null))
    }
  }, [open, isRemoteClient])

  useEffect(() => {
    if (tab === 'conflicts' && (syncStatus?.conflicts?.length ?? 0) === 0) {
      setTab('config')
    }
  }, [tab, syncStatus?.conflicts?.length])

  useEffect(() => {
    if (!open || tab !== 'cloud' || !syncStatus?.config.configured) return
    void refreshCloudTab()
  }, [open, tab, activeCampaignId, syncStatus?.config.configured])

  const refreshCloudTab = async () => {
    try {
      const [listRes, snapRes] = await Promise.all([
        api.listCloudCampaigns(),
        activeCampaignId
          ? api.listCampaignSnapshots(activeCampaignId).catch(() => ({ historyRevs: [] }))
          : Promise.resolve({ historyRevs: [] }),
      ])
      setCloudCampaigns(listRes.campaigns ?? [])
      setSnapshots([...(snapRes.historyRevs ?? [])].reverse())
    } catch (err) {
      onToast(`读取云端目录失败：${String(err)}`)
    }
  }

  if (!open) return null

  const conflicts: SyncConflictInfo[] = syncStatus?.conflicts ?? []

  const handleGenerateKey = async () => {
    try {
      const res = await api.generateSyncKey()
      setSyncKey(res.syncKey)
      onToast('已生成 256 位高熵随机同步密钥，请点击保存并妥善留存配对凭证')
    } catch (err) {
      onToast(`生成密钥失败：${String(err)}`)
    }
  }

  const handleSaveAndTest = async () => {
    if (!workerUrl.trim()) {
      onToast('请填写 Cloudflare Worker 服务端地址')
      return
    }
    if (!syncKey.trim() && !syncStatus?.config.hasKey) {
      onToast('请先点击「生成随机密钥」或粘贴已有密钥')
      return
    }
    setBusy(true)
    try {
      const updated = await api.updateSyncConfig({
        workerUrl: workerUrl.trim(),
        syncKey: syncKey.trim() || undefined,
        enabled: true,
        autoSync,
        deviceName: deviceName.trim() || undefined,
      })
      onStatusChange(updated)
      const test = await api.testSyncConnection()
      setSyncKey('')
      onToast(`端到端加密连接成功（云端现有 ${test.remoteCampaignCount} 份存档）`)
      const refreshed = await api.getSyncStatus()
      onStatusChange(refreshed)
    } catch (err) {
      onToast(`连接测试失败：${String(err)}`)
    } finally {
      setBusy(false)
    }
  }

  const handleCopyPairing = async () => {
    try {
      const res = await api.getSyncPairingCode()
      await navigator.clipboard.writeText(res.pairingCode)
      setCopiedPairing(true)
      onToast('已复制一键配对凭证（包含服务端 URL 与同步密钥），到另一台电脑直接粘贴即可')
      window.setTimeout(() => setCopiedPairing(false), 2000)
    } catch (err) {
      onToast(`获取配对凭证失败：${String(err)}`)
    }
  }

  const handleImportPairing = async () => {
    if (!pairingInput.trim()) return
    setBusy(true)
    try {
      const res = await api.importSyncPairing(pairingInput.trim(), deviceName.trim() || undefined)
      onStatusChange(res.status)
      setPairingInput('')
      onToast('配对成功！正在同步云端存档…')
      const synced = await api.syncAllNow()
      onStatusChange(synced.status)
      await onCampaignsChanged()
      onToast('已从 Cloudflare R2 同步全部加密存档')
    } catch (err) {
      onToast(`导入配对凭证失败：${String(err)}`)
    } finally {
      setBusy(false)
    }
  }

  const handleSyncAll = async () => {
    setBusy(true)
    try {
      const res = await api.syncAllNow()
      onStatusChange(res.status)
      await onCampaignsChanged()
      if (tab === 'cloud') await refreshCloudTab()
      onToast('已完成档位 B 增量同步')
    } catch (err) {
      onToast(`同步失败：${String(err)}`)
    } finally {
      setBusy(false)
    }
  }

  const handlePullSingle = async (cid: string) => {
    setBusy(true)
    try {
      const res = await api.syncSingleCampaign(cid)
      onStatusChange(res.status)
      await onCampaignsChanged()
      await refreshCloudTab()
      onToast(
        res.ok
          ? `已同步 ${cid}（rev ${res.rev ?? 0}${res.mode === 'deltas_only' ? ' · 纯增量' : ''}）`
          : `同步遇到问题：${res.error || res.action}`
      )
    } catch (err) {
      onToast(`同步失败：${String(err)}`)
    } finally {
      setBusy(false)
    }
  }

  const handleRestoreSnapshot = async (rev: number) => {
    if (!activeCampaignId) return
    setBusy(true)
    try {
      const res = await api.restoreCampaignSnapshot(activeCampaignId, rev)
      onStatusChange(res.status)
      await onCampaignsChanged()
      await refreshCloudTab()
      onToast(`已从 R2 历史快照 rev #${rev} 恢复当前存档`)
    } catch (err) {
      onToast(`恢复快照失败：${String(err)}`)
    } finally {
      setBusy(false)
    }
  }

  const handleResolveConflict = async (
    cid: string,
    strategy: 'use_remote' | 'use_local' | 'fork_remote'
  ) => {
    setBusy(true)
    try {
      const res = await api.resolveSyncConflict(cid, strategy)
      onStatusChange(res.status)
      if ((res.status?.conflicts?.length ?? 0) === 0) {
        setTab('config')
      }
      await onCampaignsChanged()
      const label =
        strategy === 'use_remote'
          ? '已采用云端进度（原本地数据库已自动备份）'
          : strategy === 'use_local'
            ? '已以本机进度覆盖云端'
            : `已将云端另存为新副本 ${res.forkedCampaignId ?? ''}，本机进度已推送`
      onToast(label)
    } catch (err) {
      onToast(`处理冲突失败：${String(err)}`)
    } finally {
      setBusy(false)
    }
  }

  const handleImportLocal = async () => {
    if (!importPath.trim()) return
    setBusy(true)
    try {
      const res = await api.importLocalCampaign(importPath.trim())
      setImportPath('')
      await onCampaignsChanged()
      onToast(`已导入本地存档《${res.campaign.title}》并加入同步队列`)
    } catch (err) {
      onToast(`导入失败：${String(err)}`)
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal-card sync-modal" onClick={(e) => e.stopPropagation()}>
        <div className="modal-header sync-modal-header">
          <div className="sync-modal-title">
            <Cloud size={16} />
            <span>云端端到端加密同步 · Cloudflare R2</span>
          </div>
          <button className="icon-btn" onClick={onClose}>
            <X size={16} />
          </button>
        </div>

        <div className="sync-tabs">
          <button
            className={`sync-tab ${tab === 'config' ? 'active' : ''}`}
            onClick={() => setTab('config')}
          >
            <KeyRound size={13} />
            配置与配对
          </button>
          <button
            className={`sync-tab ${tab === 'cloud' ? 'active' : ''}`}
            onClick={() => setTab('cloud')}
          >
            <History size={13} />
            云端存档与快照
          </button>
          {conflicts.length > 0 && (
            <button
              className={`sync-tab conflict ${tab === 'conflicts' ? 'active' : ''}`}
              onClick={() => setTab('conflicts')}
            >
              <AlertTriangle size={13} />
              冲突处理 ({conflicts.length})
            </button>
          )}
        </div>

        <div className="modal-body sync-modal-body">
          {tab === 'config' && (
            <>
              {isRemoteClient && isDesktopCapable && (
                <div className="sync-relay-box" style={{ marginBottom: 12 }}>
                  <div className="sync-relay-head">
                    <div className="sync-relay-title">
                      <Monitor size={15} />
                      <strong>桌面端远程客户端模式</strong>
                    </div>
                    <span className="sync-relay-badge online">
                      <Wifi size={12} />
                      {relayTransport.getStatus().hostDeviceName
                        ? `已直连 · ${relayTransport.getStatus().hostDeviceName}`
                        : '远程连接中'}
                    </span>
                  </div>
                  <p className="sync-relay-desc">
                    当前桌面端正通过 Cloudflare 端到端加密中继直连远端主机，与手机端共享同一个活跃会话、订阅额度及引擎模式（ACP / 自定义 API 均在远端主机生效）。
                  </p>
                  <div className="sync-actions-row">
                    <button
                      type="button"
                      className="sync-primary-btn"
                      onClick={() => relayTransport.exitDesktopRemoteMode()}
                    >
                      <Monitor size={13} />
                      切回本机桌面模式
                    </button>
                    <button
                      type="button"
                      className="sync-secondary-btn"
                      onClick={() => {
                        if (window.confirm('要断开当前远程主机并重新输入配对码吗？')) {
                          relayTransport.disconnectAndClear()
                          onClose()
                        }
                      }}
                    >
                      更换远程主机
                    </button>
                  </div>
                </div>
              )}

              <div className="sync-e2ee-banner">
                <ShieldCheck size={15} />
                <div>
                  <strong>零知识 AES-256-GCM 加密 · 档位 B 增量同步</strong>
                  <p>
                    所有剧情、手记、线索与 NPC 记忆均在本机加密后再上传 Cloudflare R2；服务端只存乱码和版本号，换机后 KP 与核心角色记忆自动无缝接续。
                  </p>
                </div>
              </div>

              <div className="sync-field">
                <label>Cloudflare Worker 服务端地址</label>
                <input
                  type="text"
                  value={workerUrl}
                  onChange={(e) => setWorkerUrl(e.target.value)}
                  placeholder="https://keeper-desk-sync.xxx.workers.dev"
                />
              </div>

              <div className="sync-field">
                <label>本机设备名称（用于区分 Windows / macOS）</label>
                <input
                  type="text"
                  value={deviceName}
                  onChange={(e) => setDeviceName(e.target.value)}
                  placeholder="例如：家里 Windows / 随身 MacBook"
                />
              </div>

              <div className="sync-field">
                <label>
                  同步密钥{' '}
                  {syncStatus?.config.hasKey && !syncKey && (
                    <span className="sync-key-saved">
                      （已保存：{syncStatus.config.keyPreview}）
                    </span>
                  )}
                </label>
                <div className="sync-key-row">
                  <input
                    type="text"
                    value={syncKey}
                    onChange={(e) => setSyncKey(e.target.value)}
                    placeholder={
                      syncStatus?.config.hasKey
                        ? '留空保留当前密钥，或输入新密钥'
                        : '点击右侧生成随机密钥，或粘贴另一台电脑的密钥'
                    }
                  />
                  <button
                    type="button"
                    className="sync-secondary-btn"
                    onClick={() => void handleGenerateKey()}
                  >
                    生成随机密钥
                  </button>
                </div>
              </div>

              <label className="sync-toggle-row">
                <input
                  type="checkbox"
                  checked={autoSync}
                  onChange={(e) => setAutoSync(e.target.checked)}
                />
                <span>开启自动增量同步（回合结束即时推送 · 手记/备注防抖推送 · 启动自动拉取）</span>
              </label>

              <div className="sync-actions-row">
                <button
                  className="sync-primary-btn"
                  disabled={busy}
                  onClick={() => void handleSaveAndTest()}
                >
                  {busy ? '连接中…' : '保存并验证连接'}
                </button>
                {syncStatus?.config.configured && (
                  <>
                    <button
                      className="sync-secondary-btn"
                      disabled={busy}
                      onClick={() => void handleSyncAll()}
                    >
                      <RefreshCw size={13} />
                      立即同步全部
                    </button>
                    <button
                      className="sync-secondary-btn"
                      disabled={busy}
                      onClick={() => void handleCopyPairing()}
                    >
                      {copiedPairing ? <Check size={13} /> : <Copy size={13} />}
                      {copiedPairing ? '已复制配对凭证' : '复制一键配对凭证'}
                    </button>
                  </>
                )}
              </div>

              <div className="sync-divider" />

              {!isRemoteClient && (
                <>
                  <div className="sync-relay-box">
                    <div className="sync-relay-head">
                      <div className="sync-relay-title">
                        <Smartphone size={15} />
                        <strong>手机远程游玩（Cloudflare 加密中继）</strong>
                      </div>
                      <span
                        className={`sync-relay-badge ${
                          relayStatus?.connected
                            ? 'online'
                            : relayStatus?.enabled
                              ? 'connecting'
                              : 'offline'
                        }`}
                      >
                        <Wifi size={12} />
                        {relayStatus?.connected
                          ? relayStatus.connectedClients > 0
                            ? `已在线 · ${relayStatus.connectedClients} 台手机已连入`
                            : '已在线 · 等待手机连入'
                          : relayStatus?.connecting
                            ? '正在连接中继…'
                            : relayStatus?.enabled
                              ? '重连中'
                              : '未开启'}
                      </span>
                    </div>
                    <p className="sync-relay-desc">
                      开启后，本机将通过你已部署的 Cloudflare Worker 建立端到端加密反向隧道（免内网穿透）。手机安装 Android App 或直接浏览器打开上方 Worker 地址，粘贴「一键配对凭证」即可直接操控本机跑团。
                    </p>
                    {relayStatus?.lastError && (
                      <div className="sync-relay-err">{relayStatus.lastError}</div>
                    )}
                    <div className="sync-actions-row">
                      <button
                        type="button"
                        className={relayStatus?.enabled ? 'sync-secondary-btn' : 'sync-primary-btn'}
                        disabled={relayBusy || !syncStatus?.config.configured}
                        onClick={async () => {
                          setRelayBusy(true)
                          try {
                            const next = await api.setRelayEnabled(!relayStatus?.enabled)
                            setRelayStatus(next)
                            onToast(
                              next.enabled
                                ? '已开启手机远程连接，正在建立 Cloudflare 加密中继隧道'
                                : '已关闭手机远程连接'
                            )
                          } catch (err) {
                            onToast(`切换远程连接失败：${String(err)}`)
                          } finally {
                            setRelayBusy(false)
                          }
                        }}
                      >
                        {relayBusy
                          ? '处理中…'
                          : relayStatus?.enabled
                            ? '关闭手机远程连接'
                            : '开启手机远程连接'}
                      </button>
                      {syncStatus?.config.configured && workerUrl.trim() && (
                        <button
                          type="button"
                          className="sync-secondary-btn"
                          onClick={async () => {
                            try {
                              await navigator.clipboard.writeText(workerUrl.trim())
                              onToast('已复制手机端访问地址')
                            } catch {
                              onToast(workerUrl.trim())
                            }
                          }}
                        >
                          <Copy size={13} />
                          复制手机访问地址
                        </button>
                      )}
                    </div>
                  </div>

                  {isDesktopCapable && (
                    <div className="sync-relay-box" style={{ marginTop: 10 }}>
                      <div className="sync-relay-head">
                        <div className="sync-relay-title">
                          <Monitor size={15} />
                          <strong>连接远程主机（桌面端远程客户端模式）</strong>
                        </div>
                        <span className="sync-relay-badge offline">本机模式</span>
                      </div>
                      <p className="sync-relay-desc">
                        如果你已在云主机 / NAS 上部署了 Linux 无头内核，可将本桌面端一键切换为远程客户端直连远端主机——与手机共享同一个热会话、账号额度与引擎设置，随时可一键切回本机。
                      </p>
                      <div className="sync-actions-row">
                        {syncStatus?.config.configured ? (
                          <>
                            <button
                              type="button"
                              className="sync-primary-btn"
                              disabled={desktopRemoteBusy}
                              onClick={() => void handleEnterDesktopRemote(true)}
                            >
                              <Wifi size={13} />
                              {desktopRemoteBusy ? '正在验证并切换…' : '使用当前配对凭证直连远程主机'}
                            </button>
                            <button
                              type="button"
                              className="sync-secondary-btn"
                              disabled={desktopRemoteBusy}
                              onClick={() => void handleEnterDesktopRemote(false)}
                            >
                              输入其他主机配对码
                            </button>
                          </>
                        ) : (
                          <button
                            type="button"
                            className="sync-primary-btn"
                            disabled={desktopRemoteBusy}
                            onClick={() => void handleEnterDesktopRemote(false)}
                          >
                            <Wifi size={13} />
                            {desktopRemoteBusy ? '切换中…' : '切换为远程客户端（输入配对码）'}
                          </button>
                        )}
                      </div>
                    </div>
                  )}

                  <div className="sync-divider" />
                </>
              )}

              <div className="sync-field">
                <label>新电脑快捷接入：粘贴另一台电脑的「一键配对凭证」</label>
                <div className="sync-key-row">
                  <input
                    type="text"
                    value={pairingInput}
                    onChange={(e) => setPairingInput(e.target.value)}
                    placeholder="粘贴以 KDSYNC1: 开头的配对凭证…"
                  />
                  <button
                    type="button"
                    className="sync-secondary-btn"
                    disabled={busy || !pairingInput.trim()}
                    onClick={() => void handleImportPairing()}
                  >
                    一键接入并拉取
                  </button>
                </div>
              </div>
            </>
          )}

          {tab === 'cloud' && (
            <>
              <div className="sync-section-head">
                <strong>云端存档列表（Cloudflare R2）</strong>
                <button
                  className="sync-secondary-btn"
                  disabled={busy}
                  onClick={() => void refreshCloudTab()}
                >
                  <RefreshCw size={12} />
                  刷新
                </button>
              </div>

              {!syncStatus?.config.configured ? (
                <div className="sync-empty">请先在「配置与配对」中连接你的 Cloudflare 同步服务。</div>
              ) : cloudCampaigns.length === 0 ? (
                <div className="sync-empty">云端暂无存档，点击「立即同步全部」上传当前进度。</div>
              ) : (
                <div className="sync-cloud-list">
                  {cloudCampaigns.map((c) => (
                    <div key={c.campaignId} className="sync-cloud-item">
                      <div className="sync-cloud-meta">
                        <div className="sync-cloud-title">
                          <strong>{c.title}</strong>
                          <span className="sync-rev-pill tabular">
                            云端 rev #{c.remoteRev} · 本机 rev #{c.localRev}
                          </span>
                        </div>
                        <div className="sync-cloud-sub">
                          {c.era && <span>{c.era}</span>}
                          {c.inGameTime && <span>{c.inGameTime}</span>}
                          {c.deviceName && <span>最近更新：{c.deviceName}</span>}
                        </div>
                      </div>
                      <button
                        className="sync-secondary-btn"
                        disabled={busy}
                        onClick={() => void handlePullSingle(c.campaignId)}
                      >
                        <Download size={12} />
                        {!c.hasLocal ? '下载到本机' : c.needsPull ? '拉取增量' : '同步'}
                      </button>
                    </div>
                  ))}
                </div>
              )}

              <div className="sync-divider" />

              <div className="sync-section-head">
                <strong>当前存档的 R2 加密历史快照（随时回滚）</strong>
              </div>
              {snapshots.length === 0 ? (
                <div className="sync-empty">当前存档尚未生成云端快照。</div>
              ) : (
                <div className="sync-snapshot-chips">
                  {snapshots.map((rev) => (
                    <button
                      key={rev}
                      className="sync-snap-chip"
                      disabled={busy}
                      onClick={() => void handleRestoreSnapshot(rev)}
                      title={`恢复到 rev #${rev} 快照（本地旧库会自动留备份）`}
                    >
                      <History size={12} />
                      <span>快照 rev #{rev}</span>
                    </button>
                  ))}
                </div>
              )}

              <div className="sync-divider" />

              {!isRemoteClient && (
                <>
                  <div className="sync-relay-box">
                    <div className="sync-relay-head">
                      <div className="sync-relay-title">
                        <Smartphone size={15} />
                        <strong>手机远程游玩（Cloudflare 加密中继）</strong>
                      </div>
                      <span
                        className={`sync-relay-badge ${
                          relayStatus?.connected
                            ? 'online'
                            : relayStatus?.enabled
                              ? 'connecting'
                              : 'offline'
                        }`}
                      >
                        <Wifi size={12} />
                        {relayStatus?.connected
                          ? relayStatus.connectedClients > 0
                            ? `已在线 · ${relayStatus.connectedClients} 台手机已连入`
                            : '已在线 · 等待手机连入'
                          : relayStatus?.connecting
                            ? '正在连接中继…'
                            : relayStatus?.enabled
                              ? '重连中'
                              : '未开启'}
                      </span>
                    </div>
                    <p className="sync-relay-desc">
                      开启后，本机将通过你已部署的 Cloudflare Worker 建立端到端加密反向隧道（免内网穿透）。手机安装 Android App 或直接浏览器打开上方 Worker 地址，粘贴「一键配对凭证」即可直接操控本机跑团。
                    </p>
                    {relayStatus?.lastError && (
                      <div className="sync-relay-err">{relayStatus.lastError}</div>
                    )}
                    <div className="sync-actions-row">
                      <button
                        type="button"
                        className={relayStatus?.enabled ? 'sync-secondary-btn' : 'sync-primary-btn'}
                        disabled={relayBusy || !syncStatus?.config.configured}
                        onClick={async () => {
                          setRelayBusy(true)
                          try {
                            const next = await api.setRelayEnabled(!relayStatus?.enabled)
                            setRelayStatus(next)
                            onToast(
                              next.enabled
                                ? '已开启手机远程连接，正在建立 Cloudflare 加密中继隧道'
                                : '已关闭手机远程连接'
                            )
                          } catch (err) {
                            onToast(`切换远程连接失败：${String(err)}`)
                          } finally {
                            setRelayBusy(false)
                          }
                        }}
                      >
                        {relayBusy
                          ? '处理中…'
                          : relayStatus?.enabled
                            ? '关闭手机远程连接'
                            : '开启手机远程连接'}
                      </button>
                      {syncStatus?.config.configured && workerUrl.trim() && (
                        <button
                          type="button"
                          className="sync-secondary-btn"
                          onClick={async () => {
                            try {
                              await navigator.clipboard.writeText(workerUrl.trim())
                              onToast('已复制手机端访问地址')
                            } catch {
                              onToast(workerUrl.trim())
                            }
                          }}
                        >
                          <Copy size={13} />
                          复制手机访问地址
                        </button>
                      )}
                    </div>
                  </div>

                  {isDesktopCapable && (
                    <div className="sync-relay-box" style={{ marginTop: 10 }}>
                      <div className="sync-relay-head">
                        <div className="sync-relay-title">
                          <Monitor size={15} />
                          <strong>连接远程主机（桌面端远程客户端模式）</strong>
                        </div>
                        <span className="sync-relay-badge offline">本机模式</span>
                      </div>
                      <p className="sync-relay-desc">
                        将本桌面端一键切为远程客户端，直连云主机 / NAS 上的 Linux 无头内核，与手机共享同一热会话与额度，随时可一键切回本机。
                      </p>
                      <div className="sync-actions-row">
                        {syncStatus?.config.configured ? (
                          <>
                            <button
                              type="button"
                              className="sync-primary-btn"
                              disabled={desktopRemoteBusy}
                              onClick={() => void handleEnterDesktopRemote(true)}
                            >
                              <Wifi size={13} />
                              {desktopRemoteBusy ? '正在验证并切换…' : '使用当前配对凭证直连远程主机'}
                            </button>
                            <button
                              type="button"
                              className="sync-secondary-btn"
                              disabled={desktopRemoteBusy}
                              onClick={() => void handleEnterDesktopRemote(false)}
                            >
                              输入其他主机配对码
                            </button>
                          </>
                        ) : (
                          <button
                            type="button"
                            className="sync-primary-btn"
                            disabled={desktopRemoteBusy}
                            onClick={() => void handleEnterDesktopRemote(false)}
                          >
                            <Wifi size={13} />
                            {desktopRemoteBusy ? '切换中…' : '切换为远程客户端（输入配对码）'}
                          </button>
                        )}
                      </div>
                    </div>
                  )}

                  <div className="sync-divider" />
                </>
              )}

              <div className="sync-field">
                <label>从本机旧目录导入存档（桌面版迁移用）</label>
                <div className="sync-key-row">
                  <input
                    type="text"
                    value={importPath}
                    onChange={(e) => setImportPath(e.target.value)}
                    placeholder="填入包含 .internal/state.db 的旧存档目录路径…"
                  />
                  <button
                    className="sync-secondary-btn"
                    disabled={busy || !importPath.trim()}
                    onClick={() => void handleImportLocal()}
                  >
                    <FolderInput size={13} />
                    导入
                  </button>
                </div>
              </div>
            </>
          )}

          {tab === 'conflicts' && (
            <div className="sync-conflict-list">
              {conflicts.length === 0 ? (
                <div className="sync-empty">当前没有同步冲突。</div>
              ) : (
                conflicts.map((cf) => (
                  <div key={cf.campaignId} className="sync-conflict-card">
                    <div className="sync-conflict-head">
                      <AlertTriangle size={15} />
                      <strong>存档 {cf.campaignId} 存在双端并发修改</strong>
                    </div>
                    <div className="sync-conflict-compare">
                      <div>
                        <span className="sync-conflict-label">本机（基于 rev #{cf.localRev}）</span>
                        <p>{cf.localSummary}</p>
                      </div>
                      <div>
                        <span className="sync-conflict-label">
                          云端 rev #{cf.remoteRev} · {cf.remoteDevice}
                        </span>
                        <p>{cf.remoteSummary}</p>
                      </div>
                    </div>
                    <div className="sync-conflict-reasons">
                      冲突项：{cf.reasons.join('、')}
                    </div>
                    <div className="sync-actions-row">
                      <button
                        className="sync-primary-btn"
                        disabled={busy}
                        onClick={() => void handleResolveConflict(cf.campaignId, 'use_remote')}
                      >
                        采用云端进度
                      </button>
                      <button
                        className="sync-secondary-btn"
                        disabled={busy}
                        onClick={() => void handleResolveConflict(cf.campaignId, 'use_local')}
                      >
                        以本机覆盖云端
                      </button>
                      <button
                        className="sync-secondary-btn"
                        disabled={busy}
                        onClick={() => void handleResolveConflict(cf.campaignId, 'fork_remote')}
                      >
                        将云端另存为新副本
                      </button>
                    </div>
                  </div>
                ))
              )}
            </div>
          )}
        </div>
      </div>
    </div>
  )
}
