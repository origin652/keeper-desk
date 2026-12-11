import { useState } from 'react'
import {
  Dices,
  Shield,
  Swords,
  Sparkles,
  RotateCcw,
  AlertTriangle,
  Check,
  Forward,
} from 'lucide-react'
import type {
  DiceRollRecord,
  InvestigatorSheet,
  PendingDiceRequest,
  RollOutcome,
  RulesetManifest,
  VirtualTeammate,
} from '../types/trpg'
import { isRollModifierAvailable } from '../utils/rulesetEval'
import {
  calculateLuckNeeded,
  difficultyLabel,
  evaluateCoC7Roll,
  formatRollNum,
  getRollCandidates,
  getThreshold,
  isSuccessOutcome,
  outcomeLabel,
  rawSuccessLevel,
  rollD100,
  rollFormula,
  upgradeSuccessOutcome,
} from '../utils/coc7Dice'
import { api } from '../services/api'

interface InitialRollPreview {
  rolled: number
  tens_candidates?: number[]
  outcome: RollOutcome
  luckCost: number | null
  sanFormula: string | null
  sanLossFixed: number | null
  combatChoice: 'dodge' | 'fight_back' | null
  teammateId?: string
  actorName?: string
  assistMode?: 'none' | 'substitute' | 'assist'
  currentLuck?: number
}

function lookupLocalTeammateSkill(tm: VirtualTeammate, skillName: string): number {
  const target = (skillName || '').trim()
  if (!target) return 25
  if (target === '幸运' || target.toLowerCase() === 'luck') return tm.vitals.luck
  if (target === '理智' || target.toLowerCase() === 'san') return tm.vitals.san
  const charMap: Record<string, keyof VirtualTeammate['characteristics']> = {
    力量: 'STR',
    体质: 'CON',
    体型: 'SIZ',
    敏捷: 'DEX',
    外貌: 'APP',
    智力: 'INT',
    灵感: 'INT',
    意志: 'POW',
    教育: 'EDU',
  }
  if (charMap[target]) return tm.characteristics[charMap[target]] ?? 50
  const exact = tm.skills.find((s) => s.name === target)
  if (exact) return exact.value
  const fuzzy = tm.skills.find((s) => target.startsWith(s.name) || s.name.startsWith(target))
  if (fuzzy) return fuzzy.value
  return 15
}

interface InlineDiceCardProps {
  campaignId: string
  liveMode: boolean
  request: PendingDiceRequest
  status: 'pending' | 'resolved' | 'skipped'
  initialPreview?: InitialRollPreview
  resolvedRecord?: DiceRollRecord
  skipNote?: string
  currentLuck: number
  currentInt: number
  dodgeValue: number
  brawlValue: number
  investigator?: InvestigatorSheet
  teammates?: VirtualTeammate[]
  rulesetManifest?: RulesetManifest | null
  onComplete: (requestId: string, record: DiceRollRecord) => void
  onRequestPush: (request: PendingDiceRequest, failedRoll: number) => void
}

export function InlineDiceCard({
  campaignId,
  liveMode,
  request,
  status,
  initialPreview,
  resolvedRecord,
  skipNote,
  currentLuck,
  currentInt,
  dodgeValue,
  brawlValue,
  investigator,
  teammates,
  rulesetManifest,
  onComplete,
  onRequestPush,
}: InlineDiceCardProps) {
  const [combatChoice, setCombatChoice] = useState<'dodge' | 'fight_back'>(
    initialPreview?.combatChoice ?? 'dodge'
  )
  const followingTeammates = (teammates ?? []).filter((t) => t.status === 'following')
  const defaultTm =
    request.kind === 'skill' && request.defaultTeammateId
      ? followingTeammates.find((t) => t.id === request.defaultTeammateId) ?? null
      : null
  const [selectedTeammateId, setSelectedTeammateId] = useState<string>(
    initialPreview?.teammateId ?? defaultTm?.id ?? ''
  )
  const [assistMode, setAssistMode] = useState<'none' | 'substitute' | 'assist'>(
    initialPreview?.assistMode ?? (defaultTm ? 'substitute' : 'none')
  )
  const activeTeammate =
    followingTeammates.find((t) => t.id === selectedTeammateId) ??
    (teammates ?? []).find((t) => t.id === selectedTeammateId) ??
    null
  const [rolling, setRolling] = useState(false)
  const [committing, setCommitting] = useState(false)
  const [displayNumber, setDisplayNumber] = useState<number | null>(
    initialPreview?.rolled ?? null
  )
  const [rollingCandidates, setRollingCandidates] = useState<number[] | null>(null)
  const [rolled, setRolled] = useState<number | null>(initialPreview?.rolled ?? null)
  const [tensCandidates, setTensCandidates] = useState<number[]>(
    initialPreview?.tens_candidates ?? []
  )
  const [outcome, setOutcome] = useState<RollOutcome | null>(
    initialPreview?.outcome ?? null
  )
  const [sanLossRolled, setSanLossRolled] = useState<number | null>(
    initialPreview?.sanLossFixed ?? null
  )
  const [sanFormulaUsed, setSanFormulaUsed] = useState<string | null>(
    initialPreview?.sanFormula ?? null
  )
  const [serverLuckCost, setServerLuckCost] = useState<number | null>(
    initialPreview?.luckCost ?? null
  )
  const [errorMsg, setErrorMsg] = useState<string | null>(null)

  const effectiveSkillName =
    request.kind === 'combat_defense'
      ? combatChoice === 'dodge'
        ? '闪避'
        : '斗殴（反击）'
      : request.skillName

  const effectiveSkillValue =
    request.kind === 'combat_defense'
      ? combatChoice === 'dodge'
        ? dodgeValue
        : brawlValue
      : request.kind === 'skill' && activeTeammate && assistMode === 'substitute'
        ? lookupLocalTeammateSkill(activeTeammate, request.skillName)
        : request.skillValue

  const effectiveBonusPenalty =
    request.kind === 'skill' && activeTeammate && assistMode === 'assist'
      ? Math.min(2, (request.bonusPenalty ?? 0) + 1)
      : request.bonusPenalty ?? 0

  const effectiveActorLuck =
    request.kind === 'skill' && activeTeammate && assistMode === 'substitute'
      ? activeTeammate.vitals.luck
      : currentLuck

  const targetThreshold =
    request.kind === 'sanity'
      ? effectiveSkillValue
      : getThreshold(effectiveSkillValue, request.difficulty)

  if (status === 'resolved' && resolvedRecord) {
    const toneClass =
      resolvedRecord.outcome === 'critical'
        ? 'crit'
        : resolvedRecord.outcome === 'fail' || resolvedRecord.outcome === 'fumble'
          ? 'fail'
          : 'ok'
    const resolvedTarget =
      resolvedRecord.kind === 'sanity'
        ? resolvedRecord.skillValue
        : getThreshold(resolvedRecord.skillValue, resolvedRecord.difficulty)
    const resolvedCandidates = getRollCandidates(
      resolvedRecord.rolled,
      resolvedRecord.tensCandidates
    )
    const discardedVals = resolvedCandidates.filter((c) => !c.chosen).map((c) => c.value)
    const bp = resolvedRecord.bonusPenalty ?? 0

    return (
      <div className="inline-dice-card resolved animate-entry">
        <div className="inline-dice-resolved-row">
          <span className="inline-dice-resolved-left">
            <Dices size={14} className="muted-icon" />
            <strong>{resolvedRecord.skillName}</strong>
            <span className={`dice-outcome-tag ${toneClass}`}>
              {outcomeLabel(resolvedRecord.outcome)}
            </span>
            {bp !== 0 && (
              <span
                className={`dice-bp-tag ${bp > 0 ? 'bonus' : 'penalty'}`}
                title={bp > 0 ? `奖励骰 +${bp}（多掷十位取较低）` : `惩罚骰 ${bp}（多掷十位取较高）`}
              >
                {bp > 0 ? `奖+${bp}` : `罚${bp}`}
              </span>
            )}
            <span className="tabular dice-score">
              {formatRollNum(resolvedRecord.rolled)}
              {discardedVals.length > 0 && (
                <span
                  className="dice-discarded-group"
                  title={
                    bp > 0
                      ? '奖励骰舍弃的候选点数（取较低）'
                      : '惩罚骰舍弃的候选点数（取较高）'
                  }
                >
                  {' ('}
                  {discardedVals.map((v, idx) => (
                    <span key={idx}>
                      {idx > 0 && ' / '}
                      <del className="dice-discarded-num">{formatRollNum(v)}</del>
                    </span>
                  ))}
                  {')'}
                </span>
              )}
              {' / ≤'}
              {resolvedTarget}
            </span>
          </span>
          <span className="inline-dice-resolved-summary">{resolvedRecord.summary}</span>
        </div>
      </div>
    )
  }

  if (status === 'skipped') {
    return (
      <div className="inline-dice-card skipped animate-entry">
        <div className="inline-dice-resolved-row">
          <span className="inline-dice-resolved-left">
            <Forward size={13} className="muted-icon" />
            <span style={{ textDecoration: 'line-through', opacity: 0.72 }}>
              {request.title}
            </span>
            <span className="dice-outcome-tag neutral">未投</span>
          </span>
          <span className="inline-dice-resolved-summary">
            {skipNote ?? '已由新行动接续'}
          </span>
        </div>
      </div>
    )
  }

  const animateToResult = (
    finalVal: number,
    candidateCount: number,
    onDone: () => void
  ) => {
    let frame = 0
    const totalFrames = 10
    const timer = window.setInterval(() => {
      frame += 1
      if (frame < totalFrames) {
        if (candidateCount > 1) {
          const u = Math.floor(Math.random() * 10)
          const vals = Array.from({ length: candidateCount }, () => {
            const t = Math.floor(Math.random() * 10) * 10
            return t === 0 && u === 0 ? 100 : t + u
          })
          setRollingCandidates(vals)
          setDisplayNumber(vals[0])
        } else {
          setDisplayNumber(Math.floor(Math.random() * 100) + 1)
        }
      } else {
        window.clearInterval(timer)
        setRolling(false)
        setRollingCandidates(null)
        setDisplayNumber(finalVal)
        onDone()
      }
    }, 36)
  }

  const noPushSkills = rulesetManifest?.mechanics?.noPushSkills ?? []
  const pushBlockedByRuleset = noPushSkills.includes(effectiveSkillName)

  const computeAvailableUpgradeModifiers = (rolledVal: number | null) => {
    if (
      rolledVal === null ||
      (request.kind !== 'skill' && request.kind !== 'push_confirm')
    ) {
      return []
    }
    const rawOut = rawSuccessLevel(rolledVal, effectiveSkillValue)
    return (rulesetManifest?.mechanics?.rollModifiers ?? [])
      .map((m) => {
        if (
          m.trigger !== 'after_roll' ||
          m.effect !== 'upgrade_success_level' ||
          !isRollModifierAvailable(m, investigator, effectiveSkillName)
        ) {
          return null
        }
        const maxOut = (m.maxOutcome as RollOutcome | undefined) ?? 'extreme'
        const upgraded = upgradeSuccessOutcome(rawOut, maxOut)
        if (!upgraded || !isSuccessOutcome(upgraded, request.difficulty)) {
          return null
        }
        return { mod: m, upgraded }
      })
      .filter(
        (item): item is { mod: NonNullable<typeof item>['mod']; upgraded: RollOutcome } =>
          item !== null
      )
  }

  const triggerRoll = async () => {
    if (rolling) return
    setRolling(true)
    setErrorMsg(null)
    const expectedDiceCount = 1 + Math.abs(effectiveBonusPenalty)

    if (liveMode) {
      try {
        const preview = await api.rollDice(
          campaignId,
          request.id,
          request.kind === 'combat_defense' ? combatChoice : undefined,
          request.kind === 'skill' && activeTeammate && assistMode !== 'none'
            ? { teammateId: activeTeammate.id, assistMode }
            : undefined
        )
        const candCount = Math.max(expectedDiceCount, preview.tens_candidates?.length ?? 1)
        animateToResult(preview.rolled, candCount, () => {
          setRolled(preview.rolled)
          setTensCandidates(preview.tens_candidates ?? [])
          setOutcome(preview.outcome)
          setServerLuckCost(preview.luckCost)
          if (request.kind === 'sanity') {
            setSanFormulaUsed(preview.sanFormula)
            setSanLossRolled(preview.sanLossFixed)
          }

          // Auto-commit cleanly when no secondary decision (Luck / Upgrade Modifier / Push / SAN loss die) is needed
          const luckPool = preview.currentLuck ?? effectiveActorLuck
          const hasLuckChoice =
            preview.luckCost !== null &&
            preview.luckCost > 0 &&
            preview.luckCost <= luckPool
          const hasUpgradeChoice =
            !(activeTeammate && assistMode === 'substitute') &&
            computeAvailableUpgradeModifiers(preview.rolled).length > 0
          const hasPushChoice =
            preview.outcome === 'fail' &&
            request.kind === 'skill' &&
            request.allowPush !== false &&
            !pushBlockedByRuleset
          const needsSanRoll =
            request.kind === 'sanity' &&
            preview.sanFormula !== null &&
            preview.sanLossFixed === null

          if (!hasLuckChoice && !hasUpgradeChoice && !hasPushChoice && !needsSanRoll) {
            const delayMs = (preview.tens_candidates?.length ?? 0) > 1 ? 1100 : 650
            window.setTimeout(() => {
              void commitLive(false)
            }, delayMs)
          }
        })
        return
      } catch (err) {
        setRolling(false)
        setRollingCandidates(null)
        setErrorMsg(`掷骰失败：${String(err)}`)
        return
      }
    }

    // Offline preview fallback
    const finalRoll = rollD100(request.bonusPenalty)
    animateToResult(finalRoll.result, finalRoll.tensCandidates.length, () => {
      setRolled(finalRoll.result)
      setTensCandidates(finalRoll.tensCandidates)
      const evalOut = evaluateCoC7Roll(
        finalRoll.result,
        effectiveSkillValue,
        request.difficulty
      )
      setOutcome(evalOut)
      if (request.kind === 'sanity') {
        const succeeded = isSuccessOutcome(evalOut, 'regular')
        const formula = succeeded
          ? request.sanLossSuccess ?? '0'
          : request.sanLossFail ?? '1d6'
        setSanFormulaUsed(formula)
        if (formula === '0' || /^\d+$/.test(formula)) {
          setSanLossRolled(parseInt(formula, 10))
        }
      }
    })
  }

  const commitLive = async (spendLuck: boolean, modifierId = '') => {
    setCommitting(true)
    setErrorMsg(null)
    try {
      const res = await api.commitDice(campaignId, request.id, spendLuck, modifierId)
      onComplete(request.id, res.record)
    } catch (err) {
      setErrorMsg(`提交检定结果失败：${String(err)}`)
    } finally {
      setCommitting(false)
    }
  }

  const triggerSanLossRoll = async () => {
    if (!sanFormulaUsed) return
    if (liveMode) {
      try {
        const res = await api.rollSanLoss(campaignId, request.id)
        setSanLossRolled(res.sanLost)
        window.setTimeout(() => {
          void commitLive(false)
        }, 700)
      } catch (err) {
        setErrorMsg(`掷理智损失骰失败：${String(err)}`)
      }
      return
    }
    const res = rollFormula(sanFormulaUsed)
    setSanLossRolled(res.total)
  }

  const luckCost = liveMode
    ? serverLuckCost
    : rolled !== null &&
        outcome === 'fail' &&
        request.kind === 'skill' &&
        request.allowLuck !== false
      ? calculateLuckNeeded(rolled, effectiveSkillValue, request.difficulty)
      : null

  const canSpendLuck = luckCost !== null && luckCost > 0 && luckCost <= effectiveActorLuck

  const needSanDiceClick =
    request.kind === 'sanity' &&
    rolled !== null &&
    sanFormulaUsed !== null &&
    sanLossRolled === null

  const availableUpgradeModifiers =
    activeTeammate && assistMode === 'substitute'
      ? []
      : computeAvailableUpgradeModifiers(rolled)

  const handleConfirm = async (spendLuck: boolean, modifierId = '') => {
    if (rolled === null || outcome === null || committing) return
    if (liveMode) {
      await commitLive(spendLuck, modifierId)
      return
    }

    // Offline preview fallback
    if (spendLuck && luckCost) {
      const upgradedOutcome: RollOutcome = request.difficulty
      onComplete(request.id, {
        id: `rec-${Date.now()}`,
        kind: request.kind,
        skillName: effectiveSkillName,
        skillValue: effectiveSkillValue,
        difficulty: request.difficulty,
        rolled,
        bonusPenalty: request.bonusPenalty,
        tensCandidates,
        outcome: upgradedOutcome,
        luckSpent: luckCost,
        summary: `消耗 ${luckCost} 点幸运改为${outcomeLabel(upgradedOutcome)}`,
      })
      return
    }

    if (request.kind === 'sanity') {
      const lost = sanLossRolled ?? 0
      const madness =
        lost >= 5
          ? `单次掉 SAN ${lost}（≥5），需进行智力检定 (${currentInt})`
          : undefined
      onComplete(request.id, {
        id: `rec-${Date.now()}`,
        kind: request.kind,
        skillName: '理智检定',
        skillValue: effectiveSkillValue,
        difficulty: 'regular',
        rolled,
        bonusPenalty: request.bonusPenalty,
        tensCandidates,
        outcome,
        sanLost: lost,
        madnessTriggered: madness,
        summary: `损失 ${lost} 点 SAN`,
      })
      return
    }

    onComplete(request.id, {
      id: `rec-${Date.now()}`,
      kind: request.kind,
      skillName: effectiveSkillName,
      skillValue: effectiveSkillValue,
      difficulty: request.difficulty,
      rolled,
      bonusPenalty: request.bonusPenalty,
      tensCandidates,
      outcome,
      pushed: request.kind === 'push_confirm',
      combatChoice: request.kind === 'combat_defense' ? combatChoice : undefined,
      summary: `${difficultyLabel(request.difficulty)} · 目标 ≤ ${targetThreshold}`,
    })
  }

  const handlePush = async () => {
    if (rolled === null) return
    if (liveMode) {
      await api.requestPush(campaignId, request.id)
      return
    }
    onRequestPush(request, rolled)
  }

  const numClass =
    outcome === 'critical'
      ? 'crit'
      : outcome === 'fail' || outcome === 'fumble'
        ? 'fail'
        : outcome
          ? 'ok'
          : ''

  return (
    <div className="inline-dice-card pending animate-entry">
      <div className="inline-dice-head">
        <div className="inline-dice-title-wrap">
          <Dices size={14} className="accent-icon" />
          <strong>{request.title}</strong>
          <span className="inline-dice-badge">
            {request.kind === 'sanity'
              ? `SAN ≤ ${effectiveSkillValue} · 损失 ${request.sanLossSuccess ?? '0'}/${request.sanLossFail ?? '1d6'}`
              : `${difficultyLabel(request.difficulty)} · 目标 ≤ ${targetThreshold}`}
          </span>
          {effectiveBonusPenalty !== 0 && (
            <span
              className={`inline-dice-badge ${effectiveBonusPenalty > 0 ? 'bonus' : 'penalty'}`}
            >
              {effectiveBonusPenalty > 0
                ? `奖励骰 +${effectiveBonusPenalty}`
                : `惩罚骰 ${effectiveBonusPenalty}`}
            </span>
          )}
        </div>
        <span className="tabular inline-dice-meta">
          {request.kind === 'sanity'
            ? 'SC'
            : activeTeammate && assistMode === 'substitute'
              ? `${activeTeammate.name} ${effectiveSkillValue}`
              : `技能 ${effectiveSkillValue}`}
        </span>
      </div>

      <div className="inline-dice-body">
        {request.reason && <p className="inline-dice-reason">{request.reason}</p>}

        {request.kind === 'skill' && rolled === null && followingTeammates.length > 0 && (
          <div className="inline-choice-row" style={{ flexWrap: 'wrap', gap: 6, marginBottom: 8 }}>
            <button
              type="button"
              className={`inline-choice-btn ${assistMode === 'none' ? 'selected' : ''}`}
              onClick={() => {
                setAssistMode('none')
                setSelectedTeammateId('')
              }}
            >
              主卡自投 ({request.skillValue})
            </button>
            {followingTeammates.map((tm) => {
              const tmVal = lookupLocalTeammateSkill(tm, request.skillName)
              const subActive = assistMode === 'substitute' && selectedTeammateId === tm.id
              const helpActive = assistMode === 'assist' && selectedTeammateId === tm.id
              return (
                <span key={tm.id} style={{ display: 'inline-flex', gap: 5, flexWrap: 'wrap' }}>
                  <button
                    type="button"
                    className={`inline-choice-btn ${subActive ? 'selected' : ''}`}
                    onClick={() => {
                      setAssistMode('substitute')
                      setSelectedTeammateId(tm.id)
                    }}
                    title={`由同行搭档 ${tm.name} 按其真实技能值 (${tmVal}) 代为投掷`}
                  >
                    {tm.name} 代投 ({tmVal})
                  </button>
                  <button
                    type="button"
                    className={`inline-choice-btn ${helpActive ? 'selected' : ''}`}
                    onClick={() => {
                      setAssistMode('assist')
                      setSelectedTeammateId(tm.id)
                    }}
                    title={`由 ${tm.name} 协同协助，为主卡本次检定附加 +1 奖励骰`}
                  >
                    {tm.name} 协助 (+1奖)
                  </button>
                </span>
              )
            })}
          </div>
        )}

        {request.kind === 'push_confirm' && request.pushRiskWarning && (
          <div className="inline-dice-warning">
            <AlertTriangle size={14} />
            <span>
              <strong>再次失败后果：</strong>
              {request.pushRiskWarning}
            </span>
          </div>
        )}

        {request.kind === 'combat_defense' && rolled === null && (
          <div className="inline-choice-row">
            <button
              className={`inline-choice-btn ${combatChoice === 'dodge' ? 'selected' : ''}`}
              onClick={() => setCombatChoice('dodge')}
            >
              <Shield size={13} />
              闪避 ({dodgeValue})
            </button>
            <button
              className={`inline-choice-btn ${combatChoice === 'fight_back' ? 'selected' : ''}`}
              onClick={() => setCombatChoice('fight_back')}
            >
              <Swords size={13} />
              反击 ({brawlValue})
            </button>
          </div>
        )}

        {displayNumber !== null && (
          <div className="inline-roll-readout">
            <span className={`inline-roll-num tabular ${numClass}`}>
              {formatRollNum(displayNumber)}
            </span>
            <div className="inline-roll-detail">
              <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                {outcome && (
                  <span
                    className={`dice-outcome-tag ${
                      outcome === 'critical'
                        ? 'crit'
                        : outcome === 'fail' || outcome === 'fumble'
                          ? 'fail'
                          : 'ok'
                    }`}
                  >
                    {outcomeLabel(outcome)}
                  </span>
                )}
                <span className="tabular" style={{ fontSize: 12, color: 'var(--text-secondary)' }}>
                  常规 {effectiveSkillValue} / 困难 {Math.floor(effectiveSkillValue / 2)} / 极难{' '}
                  {Math.floor(effectiveSkillValue / 5)}
                </span>
              </div>
              {rollingCandidates && rollingCandidates.length > 1 ? (
                <div className="dice-candidate-row">
                  <span className="dice-candidate-label">
                    {request.bonusPenalty > 0 ? '奖励骰' : '惩罚骰'}
                  </span>
                  {rollingCandidates.map((val, idx) => (
                    <span key={idx} className="dice-cand-chip rolling tabular">
                      {formatRollNum(val)}
                    </span>
                  ))}
                </div>
              ) : (
                rolled !== null &&
                tensCandidates.length > 1 && (
                  <div className="dice-candidate-row">
                    <span className="dice-candidate-label">
                      {request.bonusPenalty > 0 ? '奖励骰取低' : '惩罚骰取高'}
                    </span>
                    {getRollCandidates(rolled, tensCandidates).map((cand, idx) => (
                      <span
                        key={idx}
                        className={`dice-cand-chip tabular ${
                          cand.chosen ? 'chosen' : 'discarded'
                        }`}
                      >
                        {cand.chosen ? formatRollNum(cand.value) : <del>{formatRollNum(cand.value)}</del>}
                      </span>
                    ))}
                  </div>
                )
              )}
              {request.kind === 'sanity' && sanLossRolled !== null && (
                <div
                  style={{
                    fontSize: 12,
                    color: sanLossRolled >= 5 ? 'var(--danger)' : 'var(--text-secondary)',
                    fontWeight: sanLossRolled >= 5 ? 600 : 400,
                  }}
                >
                  理智损失 -{sanLossRolled}
                  {sanLossRolled >= 5 ? '（单次 ≥ 5）' : ''}
                </div>
              )}
            </div>
          </div>
        )}
      </div>

      <div className="inline-dice-footer">
        {errorMsg && (
          <div style={{ width: '100%', fontSize: 12, color: 'var(--danger)' }}>
            {errorMsg}
          </div>
        )}
        <div className="inline-dice-actions">
          {rolled === null ? (
            <button
              className="btn-primary btn-sm"
              onClick={triggerRoll}
              disabled={rolling}
            >
              <Dices size={14} />
              {rolling
                ? '掷骰中…'
                : effectiveBonusPenalty > 0
                  ? `投掷 1d100 · ${effectiveBonusPenalty} 奖励骰（${effectiveSkillName}）`
                  : effectiveBonusPenalty < 0
                    ? `投掷 1d100 · ${Math.abs(effectiveBonusPenalty)} 惩罚骰（${effectiveSkillName}）`
                    : `投掷 1d100（${effectiveSkillName}）`}
            </button>
          ) : needSanDiceClick ? (
            <button className="btn-danger btn-sm" onClick={triggerSanLossRoll}>
              <Dices size={14} />
              投掷理智损失（{sanFormulaUsed}）
            </button>
          ) : (
            <>
              {canSpendLuck && (
                <button
                  className="btn-primary btn-sm"
                  disabled={committing}
                  onClick={() => handleConfirm(true)}
                >
                  <Sparkles size={13} />
                  消耗 {luckCost} 点幸运（余 {effectiveActorLuck - luckCost}）
                </button>
              )}

              {availableUpgradeModifiers.map(({ mod, upgraded }) => (
                <button
                  key={mod.id}
                  className="btn-primary btn-sm"
                  disabled={committing}
                  onClick={() => handleConfirm(false, mod.id)}
                  title="发动规则包特长修饰，将本次检定自然成功等级提升一级"
                >
                  <Sparkles size={13} />
                  {mod.label}（→{outcomeLabel(upgraded)}）
                </button>
              ))}

              {outcome === 'fail' &&
                request.kind === 'skill' &&
                request.allowPush !== false &&
                !pushBlockedByRuleset && (
                  <button
                    className="btn-ghost btn-sm"
                    disabled={committing}
                    onClick={handlePush}
                  >
                    <RotateCcw size={13} />
                    孤注一掷
                  </button>
                )}

              <button
                className={
                  canSpendLuck || availableUpgradeModifiers.length > 0
                    ? 'btn-ghost btn-sm'
                    : 'btn-primary btn-sm'
                }
                disabled={committing}
                onClick={() => handleConfirm(false)}
              >
                <Check size={13} />
                {committing ? '提交中…' : '确认'}
              </button>
            </>
          )}
        </div>
      </div>
    </div>
  )
}
