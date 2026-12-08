import { useMemo, useState } from 'react'
import { X, Sparkles, Check } from 'lucide-react'
import type { RulesetModularComposer } from '../types/trpg'

export interface ComposedAbilityPayload {
  name: string
  components: string
  cost: number
  effect: string
  sectionId: string
  checkSkill?: string
  difficulty: 'regular' | 'hard' | 'extreme'
  difficultyLabel: string
}

interface ModularComposerModalProps {
  open: boolean
  composer: RulesetModularComposer | null
  mode?: 'direct' | 'check'
  onClose: () => void
  onSaveItem: (item: ComposedAbilityPayload) => Promise<void> | void
}

export function ModularComposerModal({
  open,
  composer,
  mode = 'direct',
  onClose,
  onSaveItem,
}: ModularComposerModalProps) {
  const [name, setName] = useState('')
  const [effectNote, setEffectNote] = useState('')
  const [selected, setSelected] = useState<Record<string, string[]>>({})
  const [saving, setSaving] = useState(false)

  const calc = useMemo(() => {
    if (!composer)
      return {
        totalCost: 0,
        basePositive: 0,
        reduction: 0,
        labels: [] as string[],
        missing: [] as string[],
        difficulty: 'regular' as 'regular' | 'hard' | 'extreme',
        difficultyLabel: '常规',
        valid: false,
      }
    let basePositive = 0
    let rawReduction = 0
    let maxTierRank = 0 // 0=basic, 1=advanced, 2=ultimate
    const labels: string[] = []
    const missing: string[] = []

    if (!name.trim()) {
      missing.push('名称')
    }

    for (const dim of composer.dimensions) {
      const picks = selected[dim.id] ?? []
      if (dim.required && picks.length === 0) {
        missing.push(dim.label.replace(/（.*?）/g, '').trim())
      }
      for (const oid of picks) {
        const opt = dim.options.find((o) => o.id === oid)
        if (!opt) continue
        labels.push(`${dim.label}:${opt.label}`)
        const tierStr = opt.tier || opt.rarity || ''
        const sumStr = opt.summary || ''
        if (tierStr === 'ultimate' || sumStr.includes('终极')) {
          maxTierRank = Math.max(maxTierRank, 2)
        } else if (tierStr === 'advanced' || sumStr.includes('进阶')) {
          maxTierRank = Math.max(maxTierRank, 1)
        }
        if (opt.cost < 0 || opt.isReduction) {
          rawReduction += Math.abs(opt.cost)
        } else {
          basePositive += opt.cost
        }
      }
    }

    const maxRed = composer.maxReduction ?? 3
    const appliedReduction = Math.min(rawReduction, maxRed)
    const minCost = composer.minCost ?? 1
    const totalCost = Math.max(minCost, basePositive - appliedReduction)
    const difficulty: 'regular' | 'hard' | 'extreme' =
      maxTierRank >= 2 ? 'extreme' : maxTierRank === 1 ? 'hard' : 'regular'
    const difficultyLabel =
      difficulty === 'extreme' ? '极难' : difficulty === 'hard' ? '困难' : '常规'
    return {
      totalCost,
      basePositive,
      reduction: appliedReduction,
      labels,
      missing,
      difficulty,
      difficultyLabel,
      valid: missing.length === 0,
    }
  }, [composer, selected, name])

  if (!open || !composer) return null

  const toggleOption = (dimId: string, optId: string, multi: boolean) => {
    const dim = composer.dimensions.find((d) => d.id === dimId)
    const targetOpt = dim?.options.find((o) => o.id === optId)
    setSelected((prev) => {
      const cur = prev[dimId] ?? []
      if (!multi) {
        return { ...prev, [dimId]: cur.includes(optId) ? [] : [optId] }
      }
      if (cur.includes(optId)) {
        return { ...prev, [dimId]: cur.filter((x) => x !== optId) }
      }
      // Exclusive option clears all others in this dimension; picking any non-exclusive clears exclusive options
      if (targetOpt?.exclusive) {
        return { ...prev, [dimId]: [optId] }
      }
      let next = cur.filter((x) => {
        const existing = dim?.options.find((o) => o.id === x)
        if (!existing) return false
        if (existing.exclusive) return false
        if (targetOpt?.group && existing.group === targetOpt.group) return false
        return true
      })
      next = [...next, optId]
      return { ...prev, [dimId]: next }
    })
  }

  const handleSubmit = async () => {
    if (!calc.valid || saving) return
    setSaving(true)
    try {
      await onSaveItem({
        name: name.trim(),
        components: calc.labels.join(' + '),
        cost: calc.totalCost,
        effect: effectNote.trim() || calc.labels.join('，'),
        sectionId: composer.targetSectionId,
        checkSkill: composer.checkSkill,
        difficulty: calc.difficulty,
        difficultyLabel: calc.difficultyLabel,
      })
      setName('')
      setEffectNote('')
      setSelected({})
      onClose()
    } finally {
      setSaving(false)
    }
  }

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal-card composer-modal" onClick={(e) => e.stopPropagation()}>
        <div className="modal-header">
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <Sparkles size={16} />
            <strong>{composer.title}</strong>
          </div>
          <button className="icon-btn" onClick={onClose}>
            <X size={16} />
          </button>
        </div>

        <div className="modal-body composer-modal-body">
          {composer.guide && <div className="composer-guide-box">{composer.guide}</div>}

          {composer.presets && composer.presets.length > 0 && (
            <div className="composer-preset-bar">
              <span className="composer-preset-label">经典范例一键载入：</span>
              <div className="composer-preset-chips">
                {composer.presets.map((pr) => (
                  <button
                    key={pr.id}
                    type="button"
                    className="composer-preset-chip"
                    title={pr.summary || pr.effect || pr.name}
                    onClick={() => {
                      setName(pr.name)
                      setEffectNote(pr.effect || pr.summary || '')
                      setSelected({ ...pr.selections })
                    }}
                  >
                    <Sparkles size={11} />
                    <span>{pr.name}</span>
                  </button>
                ))}
              </div>
            </div>
          )}

          <div className="composer-top-inputs">
            <label className="composer-field">
              <span>
                名称（必填）
                {!name.trim() && <em className="composer-req-tag">待填</em>}
              </span>
              <input
                type="text"
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder="例如：念力推击、荧光护盾、短距瞬移…"
              />
            </label>
            <label className="composer-field">
              <span>效果备注（选填）</span>
              <input
                type="text"
                value={effectNote}
                onChange={(e) => setEffectNote(e.target.value)}
                placeholder="简述具体用途、形态或限制…"
              />
            </label>
          </div>

          <div className="composer-dims">
            {composer.dimensions.map((dim) => {
              const picks = selected[dim.id] ?? []
              return (
                <div key={dim.id} className="composer-dim-block">
                  <div className="composer-dim-head">
                    <strong>{dim.label}</strong>
                    <span
                      className={`composer-dim-hint ${
                        dim.required ? (picks.length === 0 ? 'missing' : 'done') : ''
                      }`}
                    >
                      {dim.required
                        ? picks.length === 0
                          ? '待选（必选）'
                          : `✓ 已选 ${picks.length} 项`
                        : '可选'}{' '}
                      · {dim.multi ? '同类互斥 · 可组合多选' : '单选'}
                    </span>
                  </div>
                  <div className="composer-opt-grid">
                    {dim.options.map((opt) => {
                      const active = picks.includes(opt.id)
                      const costText =
                        opt.cost > 0 ? `+${opt.cost}` : opt.cost < 0 ? `${opt.cost}` : '0'
                      return (
                        <button
                          key={opt.id}
                          type="button"
                          className={`composer-opt-btn ${active ? 'active' : ''} ${
                            opt.cost < 0 ? 'reduction' : ''
                          }`}
                          onClick={() => toggleOption(dim.id, opt.id, Boolean(dim.multi))}
                          title={opt.summary || opt.label}
                        >
                          <div className="composer-opt-row">
                            <span className="composer-opt-label">
                              {active && <Check size={11} />}
                              {opt.label}
                            </span>
                            <span className="composer-opt-cost tabular">{costText}</span>
                          </div>
                          {opt.summary && <div className="composer-opt-sub">{opt.summary}</div>}
                        </button>
                      )
                    })}
                  </div>
                </div>
              )
            })}
          </div>
        </div>

        <div className="modal-footer composer-modal-footer">
          <div className="composer-summary">
            <span>
              总复杂度 / 消耗：<strong className="tabular">{calc.totalCost}</strong>
            </span>
            {mode === 'check' && composer.checkSkill && (
              <span className="composer-summary-sub">
                · 构筑检定：{composer.checkSkill}（<strong>{calc.difficultyLabel}</strong>）
              </span>
            )}
            {calc.reduction > 0 && (
              <span className="composer-summary-sub">
                （基础 {calc.basePositive} − 制约减免 {calc.reduction}，上限 {composer.maxReduction ?? 3}）
              </span>
            )}
            {calc.missing.length > 0 && (
              <div className="composer-missing-hint">
                还差必填项：{calc.missing.join('、')}
              </div>
            )}
          </div>
          <div style={{ display: 'flex', gap: 8 }}>
            <button type="button" className="btn-secondary" onClick={onClose}>
              取消
            </button>
            <button
              type="button"
              className="btn-primary"
              disabled={!calc.valid || saving}
              onClick={() => void handleSubmit()}
            >
              {saving
                ? '提交中…'
                : mode === 'check'
                  ? '挂载构筑申请（待检定）'
                  : '保存并加入角色卡'}
            </button>
          </div>
        </div>
      </div>
    </div>
  )
}
