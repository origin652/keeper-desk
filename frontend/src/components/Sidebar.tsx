import { useState } from 'react'
import {
  Plus,
  FileSpreadsheet,
  ChevronRight,
  ChevronDown,
  RefreshCw,
  Archive,
  ArchiveRestore,
} from 'lucide-react'
import type { CampaignSummary, InvestigatorSheet, RulesetManifest } from '../types/trpg'
import type { AcpQuotaResponse } from '../services/api'
import { formatBucketTooltip, quotaTone, selectQuotaGroup } from '../utils/quotaFormat'
import { evalRulesetWhen } from '../utils/rulesetEval'

interface SidebarProps {
  collapsed: boolean
  campaigns: CampaignSummary[]
  activeCampaignId: string
  investigator: InvestigatorSheet
  rulesetManifest?: RulesetManifest | null
  acpConnected: boolean | null
  subscriptionTier?: string | null
  currentModelId?: string
  quota?: AcpQuotaResponse | null
  quotaRefreshing?: boolean
  onSelectCampaign: (id: string) => void
  onToggleShelve?: (id: string, shelved: boolean) => void
  onOpenNewCampaign: () => void
  onOpenSheet: () => void
  onOpenAcpAuth: () => void
  onRefreshQuota?: () => void
}

export function Sidebar({
  collapsed,
  campaigns,
  activeCampaignId,
  investigator,
  rulesetManifest,
  acpConnected,
  subscriptionTier,
  currentModelId,
  quota,
  quotaRefreshing,
  onSelectCampaign,
  onToggleShelve,
  onOpenNewCampaign,
  onOpenSheet,
  onOpenAcpAuth,
  onRefreshQuota,
}: SidebarProps) {
  const [shelvedOpen, setShelvedOpen] = useState(false)
  const { vitals } = investigator
  const hpLow = vitals.hp <= Math.floor(vitals.hpMax / 2)
  const sanLow = vitals.san <= Math.floor(vitals.sanStartOfDay * 0.8)

  const activeCampaigns = campaigns.filter((c) => !c.shelved)
  const shelvedCampaigns = campaigns.filter((c) => Boolean(c.shelved))

  const activeCampaign = campaigns.find((c) => c.id === activeCampaignId)
  const brandSub =
    rulesetManifest?.shortName ||
    activeCampaign?.rulesetShortName ||
    'CoC 7e'
  const term = rulesetManifest?.terminology ?? {}
  const identityKeys = rulesetManifest?.ui?.sidebarIdentityKeys ?? []
  const identityParts = identityKeys
    .map((k) => String(investigator.rulesetData?.identity?.[k] ?? '').trim())
    .filter(Boolean)

  const sidebarBadgePills: string[] = []
  for (const b of rulesetManifest?.ui?.sidebarBadges ?? []) {
    if (sidebarBadgePills.length >= 3) break
    if (b.when && !evalRulesetWhen(b.when, investigator)) continue
    if (b.type === 'resource' && b.key) {
      const val = investigator.rulesetData?.extraResources?.[b.key]
      if (val !== undefined && val !== '' && val !== 0) {
        sidebarBadgePills.push(`${b.label || b.key} ${val}`)
      }
    } else if (b.type === 'status_mode' && b.sectionId) {
      const curMode = String(investigator.rulesetData?.sections?.[b.sectionId] ?? '')
      const sec = rulesetManifest?.sheet?.customSections?.find((s) => s.id === b.sectionId)
      const modeObj = sec?.modes?.find((m) => m.id === curMode)
      if (modeObj?.label) sidebarBadgePills.push(modeObj.label)
    } else if ((b.type === 'trait_count' || b.type === 'ability_count') && b.sectionId) {
      const arr = investigator.rulesetData?.sections?.[b.sectionId]
      if (Array.isArray(arr) && arr.length > 0) {
        sidebarBadgePills.push(`${b.label || b.sectionId} ${arr.length}`)
      }
    }
  }

  return (
    <aside className={`sidebar ${collapsed ? 'collapsed' : ''}`}>
      <div className="sidebar-top">
        <div className="brand-mark">
          <svg
            className="brand-icon"
            viewBox="0 0 256 256"
            width={22}
            height={22}
            aria-hidden="true"
          >
            <defs>
              <linearGradient id="sidebar-brand-bg" x1="0" y1="0" x2="0" y2="1">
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
              fill="url(#sidebar-brand-bg)"
              style={{ stroke: 'var(--brand-icon-border)' }}
              strokeWidth="8"
            />
            <path
              d="M72 58 H96 V121 L156 58 H186 L122 125 L190 198 H158 L96 131 V198 H72 Z"
              style={{ fill: 'var(--brand-icon-mark)' }}
            />
          </svg>
          <span className="brand-name">Keeper Desk</span>
          <span className="brand-sub">{brandSub}</span>
        </div>
      </div>

      <button className="btn-new-campaign" onClick={onOpenNewCampaign}>
        <Plus size={14} />
        <span>新开一局</span>
      </button>

      <div className="rail-section-label">历史与当前存档</div>
      <div className="campaign-list">
        {activeCampaigns.length === 0 ? (
          <div
            style={{
              padding: '10px 8px',
              fontSize: 12,
              lineHeight: 1.5,
              color: 'var(--text-muted)',
            }}
          >
            {shelvedCampaigns.length > 0
              ? '主列表暂无活跃存档；已收纳的存档在下方「封存归档」中，也可点击上方「新开一局」。'
              : '暂无本地存档，点击上方「新开一局」或顶栏「云同步」拉取进度。'}
          </div>
        ) : (
          activeCampaigns.map((camp) => {
            const isActive = camp.id === activeCampaignId
            const canShelve = Boolean(onToggleShelve) && !camp.id.startsWith('demo-')
            return (
              <div key={camp.id} className={`campaign-item-row ${isActive ? 'active' : ''}`}>
                <button
                  className={`campaign-item ${isActive ? 'active' : ''}`}
                  onClick={() => onSelectCampaign(camp.id)}
                >
                  <span className="campaign-item-title">
                    {camp.tutorialMode && <span className="campaign-mini-tag tutorial">教学</span>}
                    {camp.rulesetId && camp.rulesetId !== 'coc7e' && (
                      <span className="campaign-mini-tag">
                        {camp.rulesetShortName || camp.rulesetId}
                      </span>
                    )}
                    {camp.title}
                  </span>
                  <span className="campaign-item-meta">
                    {camp.era} · {camp.investigatorName}
                  </span>
                </button>
                {canShelve && (
                  <button
                    type="button"
                    className="campaign-shelve-btn"
                    title="归档收纳（移出主列表与开团去重检索，不删除，可在下方封存盒中随时恢复）"
                    onClick={(e) => {
                      e.stopPropagation()
                      onToggleShelve?.(camp.id, true)
                    }}
                  >
                    <Archive size={12} />
                  </button>
                )}
              </div>
            )
          })
        )}

        {shelvedCampaigns.length > 0 && (
          <div className="shelved-section">
            <button
              type="button"
              className="shelved-toggle"
              onClick={() => setShelvedOpen((v) => !v)}
              title="已归档收纳的存档（不参与新局去重检索，点击可展开查看或恢复）"
            >
              <Archive size={11} />
              <span>封存归档 ({shelvedCampaigns.length})</span>
              {shelvedOpen ? <ChevronDown size={11} /> : <ChevronRight size={11} />}
            </button>
            {shelvedOpen && (
              <div className="shelved-list">
                {shelvedCampaigns.map((camp) => {
                  const isActive = camp.id === activeCampaignId
                  return (
                    <div
                      key={camp.id}
                      className={`campaign-item-row shelved-item-row ${isActive ? 'active' : ''}`}
                    >
                      <button
                        className={`campaign-item ${isActive ? 'active' : ''}`}
                        onClick={() => onSelectCampaign(camp.id)}
                      >
                        <span className="campaign-item-title">{camp.title}</span>
                        <span className="campaign-item-meta">
                          {camp.era} · {camp.investigatorName}
                        </span>
                      </button>
                      {onToggleShelve && (
                        <button
                          type="button"
                          className="campaign-shelve-btn restore"
                          title="恢复到主列表并重新计入去重检索"
                          onClick={(e) => {
                            e.stopPropagation()
                            onToggleShelve(camp.id, false)
                          }}
                        >
                          <ArchiveRestore size={12} />
                        </button>
                      )}
                    </div>
                  )
                })}
              </div>
            )}
          </div>
        )}
      </div>

      <div
        className="vitals-panel"
        onClick={onOpenSheet}
        role="button"
        tabIndex={0}
        onKeyDown={(e) => e.key === 'Enter' && onOpenSheet()}
        title="点击查看完整角色卡 (.xlsx)"
      >
        <div className="vitals-header">
          <div className="vitals-name">
            <strong>{investigator.name}</strong>
            <span>
              {identityParts.length > 0 ? `${identityParts.join(' · ')} · ` : ''}
              {investigator.age}岁
            </span>
          </div>
          <span
            className={`madness-dot ${
              investigator.madnessState === '清醒' ? '' : 'insane'
            }`}
          >
            {investigator.madnessState}
          </span>
        </div>

        <div className="vitals-metrics">
          <div className="vital-stat">
            <span>{term.hp || '体力'}</span>
            <strong className={`tabular ${hpLow ? 'low' : ''}`}>
              {vitals.hp}/{vitals.hpMax}
            </strong>
          </div>
          <div className="vital-stat">
            <span>{term.sanity || '理智'}</span>
            <strong className={`tabular ${sanLow ? 'low' : ''}`}>
              {vitals.san}/{vitals.sanMax}
            </strong>
          </div>
          <div className="vital-stat">
            <span>{term.luck || '幸运'}</span>
            <strong className="tabular">{vitals.luck}</strong>
          </div>
          <div className="vital-stat">
            <span>{term.magicPoints || '魔法'}</span>
            <strong className="tabular">
              {vitals.mp}/{vitals.mpMax}
            </strong>
          </div>
        </div>

        {sidebarBadgePills.length > 0 && (
          <div className="vitals-ruleset-badges">
            {sidebarBadgePills.map((pill, idx) => (
              <span key={idx} className="vitals-ruleset-pill">
                {pill}
              </span>
            ))}
          </div>
        )}

        <div className="vitals-sheet-link">
          <span style={{ display: 'inline-flex', alignItems: 'center', gap: 5 }}>
            <FileSpreadsheet size={12} />
            {investigator.excelFileName}
          </span>
          <ChevronRight size={13} />
        </div>
      </div>

      <div className="sidebar-footer">
        {(() => {
          const activeQuotaGroup = acpConnected
            ? selectQuotaGroup(quota, currentModelId)
            : null
          const hasQuota = Boolean(activeQuotaGroup && activeQuotaGroup.buckets.length > 0)

          if (!hasQuota || !activeQuotaGroup) {
            return (
              <button className="acp-pill" onClick={onOpenAcpAuth}>
                <span
                  className={`status-dot ${
                    acpConnected === false ? 'disconnected' : ''
                  }`}
                  style={acpConnected === null ? { opacity: 0.45 } : undefined}
                />
                <span
                  style={{
                    flex: 1,
                    textAlign: 'left',
                    overflow: 'hidden',
                    textOverflow: 'ellipsis',
                    whiteSpace: 'nowrap',
                  }}
                  title={subscriptionTier ? `agy acp · ${subscriptionTier}` : undefined}
                >
                  {acpConnected === null
                    ? 'agy acp · 检测中…'
                    : acpConnected
                      ? subscriptionTier || 'agy acp · 已连接'
                      : 'agy acp · 未登录'}
                </span>
              </button>
            )
          }

          return (
            <div className="acp-quota-card">
              <div className="acp-quota-head">
                <button
                  type="button"
                  className="acp-quota-head-btn"
                  onClick={onOpenAcpAuth}
                  title="打开 Antigravity ACP 设置与完整额度明细"
                >
                  <span className="status-dot" />
                  <span className="acp-quota-tier">
                    {subscriptionTier || 'agy acp · 已连接'}
                  </span>
                </button>
                {onRefreshQuota && (
                  <button
                    type="button"
                    className="acp-quota-refresh"
                    disabled={quotaRefreshing}
                    onClick={onRefreshQuota}
                    title="刷新账号额度"
                  >
                    <RefreshCw size={11} className={quotaRefreshing ? 'spin' : ''} />
                  </button>
                )}
              </div>

              <button
                type="button"
                className="acp-quota-bars"
                onClick={onOpenAcpAuth}
                title="点击查看完整模型额度与重置倒计时"
              >
                {activeQuotaGroup.buckets.slice(0, 2).map((b) => {
                  const tone = quotaTone(b.remainingPercent)
                  return (
                    <div
                      key={b.id}
                      className="acp-quota-row"
                      title={formatBucketTooltip(activeQuotaGroup.name, b)}
                    >
                      <span className="acp-quota-label">{b.label}</span>
                      <div className="acp-quota-track">
                        <div
                          className={`acp-quota-fill ${tone}`}
                          style={{ width: `${Math.max(2, b.remainingPercent)}%` }}
                        />
                      </div>
                      <span className={`acp-quota-pct tabular ${tone}`}>
                        {b.remainingPercent}%
                      </span>
                    </div>
                  )
                })}
              </button>
            </div>
          )
        })()}
      </div>
    </aside>
  )
}
