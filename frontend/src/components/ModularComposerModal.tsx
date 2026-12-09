import { useMemo, useState } from 'react'
import { X, Sparkles, Check, Lock, Unlock } from 'lucide-react'
import type { RulesetComposerOption, RulesetModularComposer } from '../types/trpg'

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
  knownComponents?: string[] | null
  onClose: () => void
  onSaveItem: (item: ComposedAbilityPayload) => Promise<void> | void
}

function getOptionTier(opt: RulesetComposerOption): 'basic' | 'advanced' | 'ultimate' {
  const tierStr = (opt.tier || opt.rarity || '').toLowerCase()
  const sumStr = opt.summary || ''
  if (tierStr === 'ultimate' || sumStr.includes('终极')) return 'ultimate'
  if (tierStr === 'advanced' || sumStr.includes('进阶')) return 'advanced'
  return 'basic'
}

function normalizeComponentToken(raw: string): string {
  let s = String(raw || '')
    .toLowerCase()
    .replace(/（[^）]*）/g, '')
    .replace(/\([^)]*\)/g, '')
    .replace(/^制约[:：\s]*/g, '')
    .replace(/触发条件/g, '触发')
    .replace(/目标限定/g, '限制对象')
    .replace(/无光无声|无声无光/g, '无声')
    .replace(/无视野/g, '无需视野')
    .replace(/公里|千米/g, 'km')
    .replace(/米/g, 'm')
    .replace(/分钟/g, 'min')
    .replace(/小时/g, 'h')
    .replace(/回合/g, 'round')
    .replace(/\s+/g, '')
    .replace(/[:：、,，·•\-_]/g, '')
  // Strip trailing Roman numeral tier suffixes (I, II, III, IV)
  s = s.replace(/(?:iv|iii|ii|i)$/i, '')
  return s.trim()
}

function isOptionUnlocked(
  opt: RulesetComposerOption,
  knownSet: Set<string> | null,
  overrideAll: boolean
): boolean {
  if (overrideAll || !knownSet) return true
  if (getOptionTier(opt) === 'basic') return true
  const idNorm = normalizeComponentToken(opt.id)
  const labelNorm = normalizeComponentToken(opt.label)
  const rawId = opt.id.toLowerCase().trim()
  const rawLabel = opt.label.toLowerCase().trim()
  if (knownSet.has(rawId) || knownSet.has(rawLabel)) return true
  if (idNorm && knownSet.has(idNorm)) return true
  if (labelNorm && knownSet.has(labelNorm)) return true
  // Safe prefix match for non-numeric shorthand tokens (e.g. "触发" <-> "触发条件", "无声" <-> "无声无光")
  // while keeping numeric distance/scale tokens ("100m" vs "100m范围") strictly distinct.
  if (labelNorm && labelNorm.length >= 2 && !/^\d/.test(labelNorm)) {
    for (const k of knownSet) {
      if (k.length >= 2 && !/^\d/.test(k)) {
        if (labelNorm.startsWith(k) || k.startsWith(labelNorm)) return true
      }
    }
  }
  return false
}

export function ModularComposerModal({
  open,
  composer,
  mode = 'direct',
  knownComponents,
  onClose,
  onSaveItem,
}: ModularComposerModalProps) {
  const [name, setName] = useState('')
  const [effectNote, setEffectNote] = useState('')
  const [selected, setSelected] = useState<Record<string, string[]>>({})
  const [saving, setSaving] = useState(false)
  const [unlockOverride, setUnlockOverride] = useState(false)

  const knownList = useMemo(() => {
    if (!Array.isArray(knownComponents)) return null
    return knownComponents.map((x) => String(x || '').trim()).filter(Boolean)
  }, [knownComponents])

  const knownSet = useMemo(() => {
    if (knownList === null) return null
    const set = new Set<string>()
    for (const item of knownList) {
      set.add(item.toLowerCase().trim())
      const norm = normalizeComponentToken(item)
      if (norm) set.add(norm)
    }
    return set
  }, [knownList])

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
        const tier = getOptionTier(opt)
        if (tier === 'ultimate') {
          maxTierRank = Math.max(maxTierRank, 2)
        } else if (tier === 'advanced') {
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
    if (targetOpt && !isOptionUnlocked(targetOpt, knownSet, unlockOverride)) {
      return
    }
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
      setUnlockOverride(false)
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

          {knownList !== null && (
            <div className="composer-known-bar">
              <div className="composer-known-text">
                <span className="composer-known-label">已掌握高阶组件：</span>
                {knownList.length > 0 ? (
                  <span>{knownList.join(' · ')}</span>
                ) : (
                  <span className="muted">暂未登记（基础组件已全部可用）</span>
                )}
              </div>
              <button
                type="button"
                className={`composer-unlock-toggle ${unlockOverride ? 'active' : ''}`}
                onClick={() => setUnlockOverride((v) => !v)}
                title="仅在学习新法术或 KP 特批允许使用未习得组件时临时解锁"
              >
                {unlockOverride ? <Unlock size={11} /> : <Lock size={11} />}
                <span>{unlockOverride ? '已临时解锁全部' : '研习 / KP 特批解锁'}</span>
              </button>
            </div>
          )}

          {composer.presets && composer.presets.length > 0 && (
            <div className="composer-preset-bar">
              <span className="composer-preset-label">经典范例一键载入：</span>
              <div className="composer-preset-chips">
                {composer.presets.map((pr) => {
                  const lockedLabels: string[] = []
                  for (const [did, oids] of Object.entries(pr.selections || {})) {
                    const dim = composer.dimensions.find((d) => d.id === did)
                    for (const oid of oids || []) {
                      const opt = dim?.options.find((o) => o.id === oid)
                      if (opt && !isOptionUnlocked(opt, knownSet, unlockOverride)) {
                        lockedLabels.push(opt.label)
                      }
                    }
                  }
                  const presetLocked = lockedLabels.length > 0
                  return (
                    <button
                      key={pr.id}
                      type="button"
                      className={`composer-preset-chip ${presetLocked ? 'locked' : ''}`}
                      disabled={presetLocked}
                      title={
                        presetLocked
                          ? `含未习得组件：${lockedLabels.join('、')}（习得后或开启研习解锁可用）`
                          : pr.summary || pr.effect || pr.name
                      }
                      onClick={() => {
                        if (presetLocked) return
                        setName(pr.name)
                        setEffectNote(pr.effect || pr.summary || '')
                        setSelected({ ...pr.selections })
                      }}
                    >
                      {presetLocked ? <Lock size={11} /> : <Sparkles size={11} />}
                      <span>{pr.name}</span>
                    </button>
                  )
                })}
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
                      const unlocked = isOptionUnlocked(opt, knownSet, unlockOverride)
                      const locked = !unlocked && !active
                      const tier = getOptionTier(opt)
                      const costText =
                        opt.cost > 0 ? `+${opt.cost}` : opt.cost < 0 ? `${opt.cost}` : '0'
                      return (
                        <button
                          key={opt.id}
                          type="button"
                          disabled={locked}
                          className={`composer-opt-btn ${active ? 'active' : ''} ${
                            opt.cost < 0 ? 'reduction' : ''
                          } ${locked ? 'locked' : ''}`}
                          onClick={() => toggleOption(dim.id, opt.id, Boolean(dim.multi))}
                          title={
                            locked
                              ? `尚未习得此${tier === 'ultimate' ? '终极' : '进阶'}组件（可通过研习新法术/古籍或大成功触类旁通掌握）`
                              : opt.summary || opt.label
                          }
                        >
                          <div className="composer-opt-row">
                            <span className="composer-opt-label">
                              {active && <Check size={11} />}
                              {locked && <Lock size={10} />}
                              {opt.label}
                            </span>
                            <span className="composer-opt-cost tabular">{costText}</span>
                          </div>
                          {opt.summary && (
                            <div className="composer-opt-sub">
                              {locked ? `未习得 · ${opt.summary}` : opt.summary}
                            </div>
                          )}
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
