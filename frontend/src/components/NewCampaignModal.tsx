import { useEffect, useState } from 'react'
import { X, Compass, Globe } from 'lucide-react'
import type { AcpAuthStatus } from '../services/api'

export interface NewCampaignOptions {
  preference: string
  useRealEventSearch: boolean
  kpModel: string
  kpThoughtLevel: string
  npcModelTier: string
}

interface NewCampaignModalProps {
  open: boolean
  acpStatus: AcpAuthStatus | null
  onClose: () => void
  onStart: (options: NewCampaignOptions) => void
}

const DEFAULT_THOUGHT_OPTS = [
  { value: 'low', name: 'Low（轻量）' },
  { value: 'medium', name: 'Medium（均衡）' },
  { value: 'high', name: 'High（深入）' },
  { value: 'xhigh', name: 'Extra（极深）' },
]

const NPC_TIER_OPTS = [
  { value: 'inherit', name: '跟随 KP（同步 KP 模型与思考等级）' },
  { value: 'pro', name: 'Pro（复杂博弈角色）' },
  { value: 'flash', name: 'Flash（对话响应更快）' },
  { value: 'flash_lite', name: 'Flash Lite（极速轻量）' },
]

export function NewCampaignModal({
  open,
  acpStatus,
  onClose,
  onStart,
}: NewCampaignModalProps) {
  const [preference, setPreference] = useState('')
  const [useRealEventSearch, setUseRealEventSearch] = useState(true)
  const [kpModel, setKpModel] = useState('')
  const [kpThoughtLevel, setKpThoughtLevel] = useState('high')
  const [npcModelTier, setNpcModelTier] = useState('inherit')

  const modelOptions = acpStatus?.modelOptions ?? []
  const thoughtOptions =
    acpStatus?.thoughtOptions && acpStatus.thoughtOptions.length > 0
      ? acpStatus.thoughtOptions
      : DEFAULT_THOUGHT_OPTS

  useEffect(() => {
    if (open && acpStatus) {
      if (acpStatus.currentModel) setKpModel(acpStatus.currentModel)
      else if (modelOptions.length > 0 && !kpModel) setKpModel(modelOptions[0].value)
      if (acpStatus.currentThoughtLevel) setKpThoughtLevel(acpStatus.currentThoughtLevel)
    }
  }, [open, acpStatus, modelOptions, kpModel])

  if (!open) return null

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
            <div className="modal-kicker">NEW CAMPAIGN · 开局创世</div>
            <h2 className="modal-title">新开一局 CoC 7e 调查团</h2>
          </div>
          <button className="icon-btn" onClick={onClose}>
            <X size={16} />
          </button>
        </div>

        <div className="modal-body">
          <div className="field-group">
            <label className="field-label">题材 / 时代偏好（可选，留空完全自由构思）</label>
            <input
              className="field-input"
              placeholder="例如：1980年代川渝三线旧厂、现代远洋科考船、或留空"
              value={preference}
              onChange={(e) => setPreference(e.target.value)}
            />
          </div>

          <div
            className="toggle-row"
            onClick={() => setUseRealEventSearch((v) => !v)}
            role="switch"
            aria-checked={useRealEventSearch}
            tabIndex={0}
          >
            <div>
              <strong style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
                <Globe size={14} style={{ color: 'var(--accent)' }} />
                基于真实历史 / 地方事件联网检索起步
              </strong>
              <span>
                KP 调用原生搜索挖掘冷门真实时代切片，再嫁接原创异变与角色演化
              </span>
            </div>
            <div className={`switch-pill ${useRealEventSearch ? 'on' : ''}`} />
          </div>

          <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 8 }}>
            <div className="field-group">
              <label className="field-label">KP 模型</label>
              <select
                className="field-input"
                value={kpModel}
                onChange={(e) => setKpModel(e.target.value)}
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
                value={kpThoughtLevel}
                onChange={(e) => setKpThoughtLevel(e.target.value)}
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
              onChange={(e) => setNpcModelTier(e.target.value)}
            >
              {NPC_TIER_OPTS.map((opt) => (
                <option key={opt.value} value={opt.value}>
                  {opt.name}
                </option>
              ))}
            </select>
            <span style={{ fontSize: 11, color: 'var(--text-muted)' }}>
              选「跟随 KP」时角色继承 KP 当前的精确模型与思考等级；也可按官方 Subagent 档位独立指定快慢。
            </span>
          </div>

          <div className="modal-actions-row">
            <button className="btn-ghost" onClick={onClose}>
              取消
            </button>
            <button
              className="btn-primary"
              onClick={() =>
                onStart({
                  preference,
                  useRealEventSearch,
                  kpModel,
                  kpThoughtLevel,
                  npcModelTier,
                })
              }
            >
              <Compass size={15} />
              开始世界演化
            </button>
          </div>
        </div>
      </div>
    </div>
  )
}
