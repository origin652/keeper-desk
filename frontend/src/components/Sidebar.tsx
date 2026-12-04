import { Plus, FileSpreadsheet, ChevronRight } from 'lucide-react'
import type { CampaignSummary, InvestigatorSheet } from '../types/trpg'

interface SidebarProps {
  collapsed: boolean
  campaigns: CampaignSummary[]
  activeCampaignId: string
  investigator: InvestigatorSheet
  acpConnected: boolean | null
  subscriptionTier?: string | null
  onSelectCampaign: (id: string) => void
  onOpenNewCampaign: () => void
  onOpenSheet: () => void
  onOpenAcpAuth: () => void
}

export function Sidebar({
  collapsed,
  campaigns,
  activeCampaignId,
  investigator,
  acpConnected,
  subscriptionTier,
  onSelectCampaign,
  onOpenNewCampaign,
  onOpenSheet,
  onOpenAcpAuth,
}: SidebarProps) {
  const { vitals } = investigator
  const hpLow = vitals.hp <= Math.floor(vitals.hpMax / 2)
  const sanLow = vitals.san <= Math.floor(vitals.sanStartOfDay * 0.8)

  return (
    <aside className={`sidebar ${collapsed ? 'collapsed' : ''}`}>
      <div className="sidebar-top">
        <div className="brand-mark">
          <span className="brand-name">Keeper Desk</span>
          <span className="brand-sub">CoC 7e</span>
        </div>
      </div>

      <button className="btn-new-campaign" onClick={onOpenNewCampaign}>
        <Plus size={14} />
        <span>新开一局</span>
      </button>

      <div className="rail-section-label">历史与当前存档</div>
      <div className="campaign-list">
        {campaigns.length === 0 ? (
          <div
            style={{
              padding: '10px 8px',
              fontSize: 12,
              lineHeight: 1.5,
              color: 'var(--text-muted)',
            }}
          >
            暂无本地存档，点击上方「新开一局」或顶栏「云同步」拉取进度。
          </div>
        ) : (
          campaigns.map((camp) => {
            const isActive = camp.id === activeCampaignId
            return (
              <button
                key={camp.id}
                className={`campaign-item ${isActive ? 'active' : ''}`}
                onClick={() => onSelectCampaign(camp.id)}
              >
                <span className="campaign-item-title">{camp.title}</span>
                <span className="campaign-item-meta">
                  {camp.era} · {camp.investigatorName}
                </span>
              </button>
            )
          })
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
            <span>{investigator.age}岁</span>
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
            <span>体力</span>
            <strong className={`tabular ${hpLow ? 'low' : ''}`}>
              {vitals.hp}/{vitals.hpMax}
            </strong>
          </div>
          <div className="vital-stat">
            <span>理智</span>
            <strong className={`tabular ${sanLow ? 'low' : ''}`}>
              {vitals.san}/{vitals.sanMax}
            </strong>
          </div>
          <div className="vital-stat">
            <span>幸运</span>
            <strong className="tabular">{vitals.luck}</strong>
          </div>
          <div className="vital-stat">
            <span>魔法</span>
            <strong className="tabular">
              {vitals.mp}/{vitals.mpMax}
            </strong>
          </div>
        </div>

        <div className="vitals-sheet-link">
          <span style={{ display: 'inline-flex', alignItems: 'center', gap: 5 }}>
            <FileSpreadsheet size={12} />
            {investigator.excelFileName}
          </span>
          <ChevronRight size={13} />
        </div>
      </div>

      <div className="sidebar-footer">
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
      </div>
    </aside>
  )
}
