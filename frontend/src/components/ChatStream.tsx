import { useEffect, useRef } from 'react'
import {
  Dices,
  FileText,
  Newspaper,
  Table2,
  Map as MapIcon,
  ChevronRight,
  Undo2,
  Lock,
  GraduationCap,
} from 'lucide-react'
import type {
  DiceRollRecord,
  HandoutCategory,
  InvestigatorSheet,
  PendingDiceRequest,
  RulesetManifest,
  StreamEntry,
  UndoStatus,
  VirtualTeammate,
} from '../types/trpg'
import { formatRollNum, getRollCandidates, getThreshold, outcomeLabel } from '../utils/coc7Dice'
import { InlineDiceCard } from './InlineDiceCard'
import { MarkdownContent } from './MarkdownContent'

interface ChatStreamProps {
  campaignId: string
  liveMode: boolean
  entries: StreamEntry[]
  streamingKp: { id: string; timestamp: string; text: string } | null
  currentLuck: number
  currentInt: number
  dodgeValue: number
  brawlValue: number
  investigator?: InvestigatorSheet
  teammates?: VirtualTeammate[]
  rulesetManifest?: RulesetManifest | null
  undoStatus?: UndoStatus | null
  undoing?: boolean
  kpBusy?: boolean
  jumpToEntry?: { id: string; nonce: number } | null
  onOpenHandout: (handoutId: string) => void
  onDiceComplete: (requestId: string, record: DiceRollRecord) => void
  onRequestPush: (request: PendingDiceRequest, failedRoll: number) => void
  onUndoLastTurn?: () => void
}

function HandoutIcon({ category }: { category: HandoutCategory }) {
  switch (category) {
    case 'newspaper':
      return <Newspaper size={15} className="muted-icon" />
    case 'ledger':
      return <Table2 size={15} className="muted-icon" />
    case 'sketch':
      return <MapIcon size={15} className="muted-icon" />
    default:
      return <FileText size={15} className="muted-icon" />
  }
}

export function ChatStream({
  campaignId,
  liveMode,
  entries,
  streamingKp,
  currentLuck,
  currentInt,
  dodgeValue,
  brawlValue,
  investigator,
  teammates,
  rulesetManifest,
  undoStatus,
  undoing,
  kpBusy,
  jumpToEntry,
  onOpenHandout,
  onDiceComplete,
  onRequestPush,
  onUndoLastTurn,
}: ChatStreamProps) {
  const scrollRef = useRef<HTMLDivElement>(null)
  const endRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: 'smooth', block: 'end' })
  }, [entries.length, streamingKp?.text])

  useEffect(() => {
    if (!jumpToEntry?.id || !scrollRef.current) return
    const escaped = jumpToEntry.id.replace(/\\/g, '\\\\').replace(/"/g, '\\"')
    const target = scrollRef.current.querySelector<HTMLElement>(`[data-entry-id="${escaped}"]`)
    if (!target) return
    target.scrollIntoView({ behavior: 'smooth', block: 'start' })
    target.classList.remove('act-jump-flash')
    void target.offsetWidth
    target.classList.add('act-jump-flash')
    const timer = window.setTimeout(() => {
      target.classList.remove('act-jump-flash')
    }, 1600)
    return () => window.clearTimeout(timer)
  }, [jumpToEntry])

  return (
    <div className="chat-scroll" ref={scrollRef}>
      <div className="chat-measure">
        {entries.map((entry) => {
          if (entry.type === 'system_divider') {
            return (
              <div key={entry.id} data-entry-id={entry.id} className="stream-divider animate-entry">
                <span>{entry.label}</span>
              </div>
            )
          }

          if (entry.type === 'tutorial_rule_tip') {
            return (
              <div key={entry.id} data-entry-id={entry.id} className="tutorial-tip-card animate-entry">
                <div className="tutorial-tip-head">
                  <GraduationCap size={14} />
                  <strong>规则教学 · {entry.topic}</strong>
                  {entry.timestamp && <span className="tabular">{entry.timestamp}</span>}
                </div>
                <div className="tutorial-tip-body">
                  <MarkdownContent content={entry.content} />
                </div>
              </div>
            )
          }

          if (entry.type === 'act_divider') {
            const metaBits = [entry.inGameTime, entry.location, entry.weather].filter(
              (v) => v && v.trim() && v !== '—'
            )
            return (
              <div
                key={entry.id}
                data-entry-id={entry.id}
                className={`act-banner animate-entry ${entry.kind === 'epilogue' ? 'is-epilogue' : ''}`}
              >
                <div className="act-banner-rule" aria-hidden="true">
                  <span className="act-banner-diamond" />
                </div>
                <div className="act-banner-kicker">{entry.label}</div>
                <h2 className="act-banner-title">{entry.title}</h2>
                {metaBits.length > 0 && (
                  <div className="act-banner-meta tabular">{metaBits.join(' · ')}</div>
                )}
                <div className="act-banner-rule" aria-hidden="true">
                  <span className="act-banner-diamond" />
                </div>
              </div>
            )
          }

          if (entry.type === 'kp_narration') {
            return (
              <article
                key={entry.id}
                data-entry-id={entry.id}
                className="kp-block animate-entry"
                data-notable-source={
                  entry.sceneTag ? `KP · ${entry.sceneTag}` : `KP 叙述 · ${entry.timestamp}`
                }
              >
                <div className="kp-header">
                  <span className="kp-tag">Keeper</span>
                  {entry.sceneTag && <span>· {entry.sceneTag}</span>}
                  <span className="tabular" style={{ marginLeft: 'auto' }}>
                    {entry.timestamp}
                  </span>
                </div>
                <MarkdownContent content={entry.content} className="kp-prose" />
              </article>
            )
          }

          if (entry.type === 'player_action') {
            const mm = entry.madnessMeta
            return (
              <div key={entry.id} className="player-row animate-entry">
                <div className="player-bubble-col">
                  {mm && (
                    <div
                      className={`player-madness-tag ${mm.slipped ? 'slipped' : ''}`}
                    >
                      {mm.slipped
                        ? `意志滑脱（原欲「${mm.chosenText}」）· 第 ${mm.roundIndex}/${mm.totalRounds} 轮`
                        : `${mm.madnessType || '疯狂冲动'} · ${mm.symptomName}（第 ${mm.roundIndex}/${mm.totalRounds} 轮）`}
                    </div>
                  )}
                  <div
                    className={`player-bubble ${mm ? 'madness-driven' : ''} ${
                      mm?.slipped ? 'madness-slipped' : ''
                    }`}
                  >
                    <MarkdownContent content={entry.content} />
                    {entry.attachedCast && (
                      <div className="player-action-ability-pill cast">
                        <span>
                          ✨ 已施放「{entry.attachedCast.name}」 · 消耗 {entry.attachedCast.cost}{' '}
                          {entry.attachedCast.resourceLabel || (entry.attachedCast.useHpFallback ? 'HP' : 'MP')}
                          {entry.attachedCast.resourceAfter !== undefined
                            ? `（剩余 ${entry.attachedCast.resourceAfter}）`
                            : ''}
                        </span>
                      </div>
                    )}
                    {entry.attachedCompose && (
                      <div className="player-action-ability-pill compose">
                        <span>
                          🧪 构筑申请「{entry.attachedCompose.name}」 · 复杂度 {entry.attachedCompose.cost}
                          {entry.attachedCompose.checkSkill
                            ? ` · 需 ${entry.attachedCompose.checkSkill}（${entry.attachedCompose.difficultyLabel || '常规'}）`
                            : ''}
                        </span>
                      </div>
                    )}
                    {entry.attachedHandouts && entry.attachedHandouts.length > 0 && (
                      <div className="player-attached-notes">
                        <div className="player-attached-head">
                          出示随身档案（{entry.attachedHandouts.length} 份）
                        </div>
                        <div className="player-attached-handouts">
                          {entry.attachedHandouts.map((h) => (
                            <button
                              key={h.id}
                              type="button"
                              className="player-attached-handout-chip"
                              onClick={() => onOpenHandout(h.id)}
                              title="点击在右侧档案栏查看原件"
                            >
                              <FileText size={11} />
                              <span>{h.title}</span>
                            </button>
                          ))}
                        </div>
                      </div>
                    )}
                    {entry.attachedNotes && entry.attachedNotes.length > 0 && (
                      <div className="player-attached-notes">
                        <div className="player-attached-head">
                          出示随身手记（{entry.attachedNotes.length} 条）
                        </div>
                        {entry.attachedNotes.map((n, idx) => (
                          <div key={n.id || idx} className="player-attached-item">
                            <span className="player-attached-meta">
                              {idx + 1}. {n.source}
                              {n.createdAt ? ` · ${n.createdAt}` : ''}
                            </span>
                            {n.quote && (
                              <div className="player-attached-quote">「{n.quote}」</div>
                            )}
                            {n.comment && (
                              <div className="player-attached-comment">{n.comment}</div>
                            )}
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                  {liveMode &&
                    undoStatus &&
                    undoStatus.targetEntryId === entry.id && (
                      <div className="player-undo-bar">
                        {undoStatus.allowed ? (
                          <button
                            type="button"
                            className="player-undo-btn"
                            disabled={undoing}
                            onClick={onUndoLastTurn}
                            title={
                              kpBusy
                                ? '立即中止当前 KP 推演并把本条消息放回输入框（仅限尚未产生掷骰、角色记忆或线索变动时）'
                                : '撤回本轮对话并放回输入框（仅限未产生掷骰、角色记忆或线索变动的回合）'
                            }
                          >
                            <Undo2 size={11} />
                            <span>
                              {undoing ? '撤回中…' : kpBusy ? '中止并撤回' : '撤回本轮'}
                            </span>
                          </button>
                        ) : (
                          <span
                            className="player-undo-locked"
                            title={undoStatus.reason || '本轮已锁定，不可撤回'}
                          >
                            <Lock size={10} />
                            <span>{undoStatus.reason || '已锁定 · 不可撤回'}</span>
                          </span>
                        )}
                      </div>
                    )}
                </div>
              </div>
            )
          }

          if (entry.type === 'npc_speech') {
            return (
              <div key={entry.id} className="npc-entry animate-entry">
                <div className={`npc-avatar ${entry.avatarTone}`}>
                  {entry.avatarInitials}
                </div>
                <div className="npc-body">
                  <div className="npc-header">
                    <strong>{entry.npcName}</strong>
                    <span>{entry.npcRole}</span>
                    <span className="tabular" style={{ marginLeft: 'auto' }}>
                      {entry.timestamp}
                    </span>
                  </div>
                  <div
                    className="npc-speech-card"
                    data-notable-source={`${entry.npcName} · ${entry.timestamp}`}
                  >
                    <MarkdownContent content={entry.dialogue} />
                  </div>
                  {entry.kpCue && (
                    <div
                      className="npc-kp-cue"
                      data-notable-source={`KP 观察 · ${entry.npcName}`}
                    >
                      <MarkdownContent content={entry.kpCue} />
                    </div>
                  )}
                </div>
              </div>
            )
          }

          if (entry.type === 'dice_card') {
            return (
              <div key={entry.id} id={`dice-entry-${entry.id}`}>
                <InlineDiceCard
                  campaignId={campaignId}
                  liveMode={liveMode}
                  request={entry.request}
                  status={entry.status}
                  initialPreview={entry.preview}
                  resolvedRecord={entry.record}
                  skipNote={entry.skipNote}
                  currentLuck={currentLuck}
                  currentInt={currentInt}
                  dodgeValue={dodgeValue}
                  brawlValue={brawlValue}
                  investigator={investigator}
                  teammates={teammates}
                  rulesetManifest={rulesetManifest}
                  onComplete={onDiceComplete}
                  onRequestPush={onRequestPush}
                />
              </div>
            )
          }

          if (entry.type === 'dice_result') {
            const { record } = entry
            const toneClass =
              record.outcome === 'critical'
                ? 'crit'
                : record.outcome === 'fail' || record.outcome === 'fumble'
                  ? 'fail'
                  : 'ok'
            const targetThreshold =
              record.kind === 'sanity'
                ? record.skillValue
                : getThreshold(record.skillValue, record.difficulty)
            const candidates = getRollCandidates(record.rolled, record.tensCandidates)
            const discardedVals = candidates.filter((c) => !c.chosen).map((c) => c.value)
            const bp = record.bonusPenalty ?? 0

            return (
              <div key={entry.id} className="inline-dice-card resolved animate-entry">
                <div className="inline-dice-resolved-row">
                  <span className="inline-dice-resolved-left">
                    <Dices size={14} className="muted-icon" />
                    <strong>{record.skillName}</strong>
                    <span className={`dice-outcome-tag ${toneClass}`}>
                      {outcomeLabel(record.outcome)}
                    </span>
                    {bp !== 0 && (
                      <span
                        className={`dice-bp-tag ${bp > 0 ? 'bonus' : 'penalty'}`}
                        title={
                          bp > 0
                            ? `奖励骰 +${bp}（多掷十位取较低）`
                            : `惩罚骰 ${bp}（多掷十位取较高）`
                        }
                      >
                        {bp > 0 ? `奖+${bp}` : `罚${bp}`}
                      </span>
                    )}
                    <span className="tabular dice-score">
                      {formatRollNum(record.rolled)}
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
                      {targetThreshold}
                    </span>
                  </span>
                  <span className="inline-dice-resolved-summary">{record.summary}</span>
                </div>
              </div>
            )
          }

          if (entry.type === 'teammate_speech') {
            return (
              <div
                key={entry.id}
                className="teammate-entry animate-entry"
                data-entry-id={entry.id}
              >
                <div className={`npc-avatar ${entry.avatarTone || 'teal'}`}>
                  {(entry.teammateName || '搭')[0]}
                </div>
                <div className="teammate-body">
                  <div className="teammate-header">
                    <strong>{entry.teammateName}</strong>
                    <span>{entry.teammateOccupation}</span>
                    <span className="teammate-role-pill">同行搭档</span>
                    <span className="tabular" style={{ marginRight: 'auto' }}>
                      {entry.timestamp}
                    </span>
                  </div>
                  {entry.action && (
                    <div className="teammate-action-line">{entry.action}</div>
                  )}
                  <div
                    className="teammate-speech-card"
                    data-note-source={`${entry.teammateName}（同行搭档）`}
                  >
                    <MarkdownContent content={entry.dialogue} />
                    {entry.intendedSkill && (
                      <div className="teammate-intent-row">
                        <span className="teammate-intent-pill">
                          意图动作 · {entry.intendedSkill}
                          {entry.intendedGoal ? `（${entry.intendedGoal}）` : ''}
                        </span>
                      </div>
                    )}
                  </div>
                </div>
              </div>
            )
          }

          if (entry.type === 'teammate_advice') {
            return (
              <div
                key={entry.id}
                className="teammate-entry animate-entry"
                data-entry-id={entry.id}
              >
                <div className={`npc-avatar ${entry.avatarTone || 'teal'}`}>
                  {(entry.teammateName || '搭')[0]}
                </div>
                <div className="teammate-body">
                  <div className="teammate-header">
                    <strong>{entry.teammateName}</strong>
                    <span>{entry.teammateOccupation}</span>
                    <span className="teammate-role-pill">搭档盲推</span>
                    <span className="tabular" style={{ marginRight: 'auto' }}>
                      {entry.timestamp}
                    </span>
                  </div>
                  {entry.question && (
                    <div className="teammate-action-line">问：{entry.question}</div>
                  )}
                  <div className="teammate-speech-card">
                    <MarkdownContent content={entry.content} />
                  </div>
                </div>
              </div>
            )
          }

          if (entry.type === 'teammate_errand_report') {
            const d = entry.deltas
            const deltaBadges: string[] = []
            if (d?.hp) deltaBadges.push(`HP ${d.hp > 0 ? `+${d.hp}` : d.hp}`)
            if (d?.san) deltaBadges.push(`SAN ${d.san > 0 ? `+${d.san}` : d.san}`)
            if (d?.mp) deltaBadges.push(`MP ${d.mp > 0 ? `+${d.mp}` : d.mp}`)
            if (d?.luck) deltaBadges.push(`幸运 ${d.luck > 0 ? `+${d.luck}` : d.luck}`)
            return (
              <div
                key={entry.id}
                className="inline-dice-card resolved animate-entry"
                data-entry-id={entry.id}
                style={{ padding: '10px 13px' }}
              >
                <div
                  style={{
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'space-between',
                    gap: 8,
                    marginBottom: 7,
                    flexWrap: 'wrap',
                  }}
                >
                  <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6, fontSize: 12.5 }}>
                    <Dices size={14} style={{ color: 'var(--accent)' }} />
                    <strong>
                      搭档外派实骰简报 · {entry.teammateName}（{entry.destination}）
                    </strong>
                  </span>
                  <span className="tabular" style={{ fontSize: 11.5, color: 'var(--text-muted)' }}>
                    {deltaBadges.length > 0 ? `${deltaBadges.join(' · ')} · ` : ''}
                    {entry.timestamp}
                  </span>
                </div>
                <div style={{ display: 'flex', flexDirection: 'column', gap: 5 }}>
                  {(entry.steps ?? []).map((st, idx) => {
                    const tone =
                      st.outcome === 'critical'
                        ? 'crit'
                        : st.outcome === 'fail' || st.outcome === 'fumble'
                          ? 'fail'
                          : 'ok'
                    return (
                      <div
                        key={idx}
                        style={{
                          display: 'flex',
                          alignItems: 'center',
                          justifyContent: 'space-between',
                          gap: 8,
                          fontSize: 12,
                          padding: '4px 8px',
                          borderRadius: 'var(--radius-sm)',
                          background: 'var(--bg-canvas)',
                        }}
                      >
                        <span style={{ color: 'var(--text-primary)' }}>
                          {idx + 1}. {st.step}
                          <span style={{ color: 'var(--text-muted)', marginLeft: 6 }}>
                            [{st.skillName}]
                          </span>
                        </span>
                        <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6, flexShrink: 0 }}>
                          <span className="tabular" style={{ color: 'var(--text-secondary)' }}>
                            {formatRollNum(st.rolled)}/{st.skillValue}
                          </span>
                          <span className={`dice-outcome-tag ${tone}`}>
                            {outcomeLabel(st.outcome)}
                          </span>
                        </span>
                      </div>
                    )
                  })}
                </div>
                {entry.summary && (
                  <p
                    style={{
                      margin: '7px 0 0',
                      fontSize: 12,
                      color: 'var(--text-secondary)',
                      lineHeight: 1.55,
                    }}
                  >
                    {entry.summary}
                  </p>
                )}
              </div>
            )
          }

          if (entry.type === 'handout_delivered') {
            return (
              <button
                key={entry.id}
                className="handout-slip animate-entry"
                onClick={() => onOpenHandout(entry.handoutId)}
              >
                <div className="handout-slip-left">
                  <HandoutIcon category={entry.category} />
                  <div className="handout-slip-text">
                    <span className="handout-slip-title">{entry.title}</span>
                    <span className="handout-slip-summary">
                      handouts/{entry.fileName} · {entry.summary}
                    </span>
                  </div>
                </div>
                <span className="handout-slip-action">
                  翻阅
                  <ChevronRight size={14} />
                </span>
              </button>
            )
          }

          return null
        })}

        {streamingKp && streamingKp.text && (
          <article className="kp-block animate-entry">
            <div className="kp-header">
              <span className="kp-tag">Keeper</span>
              <span className="tabular" style={{ marginLeft: 'auto' }}>
                {streamingKp.timestamp}
              </span>
            </div>
            <MarkdownContent content={streamingKp.text} className="kp-prose" />
          </article>
        )}

        <div ref={endRef} style={{ height: 4 }} />
      </div>
    </div>
  )
}
