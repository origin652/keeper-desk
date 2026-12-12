import { useEffect, useMemo, useRef, useState, type PointerEvent as ReactPointerEvent } from 'react'
import {
  Check,
  ChevronDown,
  ChevronUp,
  FileText,
  GripHorizontal,
  Loader2,
  MessageSquare,
  Play,
  Send,
  ShieldAlert,
  Sparkles,
  Users,
  X,
} from 'lucide-react'
import type { HandoutItem, TeammateOocMessage, VirtualTeammate } from '../types/trpg'
import { MarkdownContent } from './MarkdownContent'

interface TeammateOocPanelProps {
  open: boolean
  teammates: VirtualTeammate[]
  messages: TeammateOocMessage[]
  handouts: HandoutItem[]
  campaignBusy: boolean
  availableModels?: Array<{ modelId: string; name: string }>
  currentKpModelId?: string
  selectedModelId?: string
  modelTier?: 'flash_lite' | 'flash' | 'inherit'
  onChangeModel?: (payload: { modelId?: string; modelTier?: 'flash_lite' | 'flash' | 'inherit' }) => Promise<void> | void
  onClose: () => void
  onDiscuss: (payload: {
    message: string
    targetTeammateId: string
    attachedHandoutIds: string[]
  }) => Promise<void>
  onDirective: (payload: {
    teammateId: string
    instruction: string
    immediate: boolean
    oocMessageId?: string
    attachedHandoutIds?: string[]
  }) => Promise<void>
}

const TONE_ACCENT: Record<string, string> = {
  teal: '#14b8a6',
  amber: '#f59e0b',
  rose: '#f43f5e',
  slate: '#94a3b8',
}

function statusPill(status: VirtualTeammate['status']): { label: string; color: string } {
  if (status === 'unmet') return { label: '尚未会合 · 桌下PL', color: '#a78bfa' }
  if (status === 'dispatched') return { label: '分头外派中', color: '#f59e0b' }
  if (status === 'incapacitated') return { label: '重伤/失能', color: '#ef4444' }
  return { label: '同行中', color: '#10b981' }
}

export function TeammateOocPanel({
  open,
  teammates,
  messages,
  handouts,
  campaignBusy,
  availableModels = [],
  currentKpModelId = '',
  selectedModelId = '',
  modelTier = 'flash_lite',
  onChangeModel,
  onClose,
  onDiscuss,
  onDirective,
}: TeammateOocPanelProps) {
  const [targetId, setTargetId] = useState<string>('all')
  const [input, setInput] = useState('')
  const [attachedHandoutIds, setAttachedHandoutIds] = useState<string[]>([])
  const [handoutPickerOpen, setHandoutPickerOpen] = useState(false)
  const [directiveImmediate, setDirectiveImmediate] = useState(false)
  const [submitting, setSubmitting] = useState<'discuss' | 'directive' | string | null>(null)
  const [errorMsg, setErrorMsg] = useState<string | null>(null)
  const listRef = useRef<HTMLDivElement | null>(null)
  const panelRef = useRef<HTMLElement | null>(null)

  const [panelSize, setPanelSize] = useState<{ w: number; h: number }>(() => {
    try {
      const raw = localStorage.getItem('keeper-desk-ooc-panel-size')
      if (raw) {
        const parsed = JSON.parse(raw) as { w?: number; h?: number }
        if (parsed.w && parsed.h) {
          return {
            w: Math.max(310, Math.min(760, Number(parsed.w))),
            h: Math.max(300, Math.min(820, Number(parsed.h))),
          }
        }
      }
    } catch {
      // ignore
    }
    return { w: 410, h: 520 }
  })
  const [panelPos, setPanelPos] = useState<{ right: number; bottom: number }>({
    right: 16,
    bottom: 164,
  })
  const [isDragging, setIsDragging] = useState(false)

  const beginDrag = (e: ReactPointerEvent<HTMLDivElement>) => {
    if (window.innerWidth <= 900) return
    if ((e.target as HTMLElement).closest('button')) return
    e.preventDefault()
    const startX = e.clientX
    const startY = e.clientY
    const origRight = panelPos.right
    const origBottom = panelPos.bottom
    const parentRect = panelRef.current?.parentElement?.getBoundingClientRect()
    const curW = panelRef.current?.offsetWidth ?? panelSize.w
    const curH = panelRef.current?.offsetHeight ?? panelSize.h
    setIsDragging(true)

    const onMove = (ev: PointerEvent) => {
      const dx = ev.clientX - startX
      const dy = ev.clientY - startY
      const maxRight = parentRect ? Math.max(12, parentRect.width - curW - 12) : 800
      const maxBottom = parentRect ? Math.max(12, parentRect.height - curH - 56) : 600
      setPanelPos({
        right: Math.max(8, Math.min(maxRight, Math.round(origRight - dx))),
        bottom: Math.max(12, Math.min(maxBottom, Math.round(origBottom - dy))),
      })
    }
    const onUp = () => {
      setIsDragging(false)
      window.removeEventListener('pointermove', onMove)
      window.removeEventListener('pointerup', onUp)
    }
    window.addEventListener('pointermove', onMove)
    window.addEventListener('pointerup', onUp)
  }

  const beginResize = (edge: 'left' | 'top' | 'top-left' | 'bottom-right') => (
    e: ReactPointerEvent<HTMLDivElement>
  ) => {
    if (window.innerWidth <= 900) return
    e.preventDefault()
    e.stopPropagation()
    const startX = e.clientX
    const startY = e.clientY
    const origW = panelRef.current?.offsetWidth ?? panelSize.w
    const origH = panelRef.current?.offsetHeight ?? panelSize.h
    const origRight = panelPos.right
    const origBottom = panelPos.bottom
    const parentRect = panelRef.current?.parentElement?.getBoundingClientRect()
    const maxW = parentRect ? Math.max(320, Math.floor(parentRect.width - 24)) : 760
    const maxH = parentRect ? Math.max(300, Math.floor(parentRect.height - 84)) : 820
    let latestW = origW
    let latestH = origH

    const onMove = (ev: PointerEvent) => {
      const dx = ev.clientX - startX
      const dy = ev.clientY - startY
      let nextW = origW
      let nextH = origH
      let nextRight = origRight
      let nextBottom = origBottom

      if (edge === 'left' || edge === 'top-left') {
        nextW = Math.max(310, Math.min(maxW, Math.round(origW - dx)))
      }
      if (edge === 'top' || edge === 'top-left') {
        nextH = Math.max(280, Math.min(maxH, Math.round(origH - dy)))
      }
      if (edge === 'bottom-right') {
        const dw = Math.round(dx)
        const dh = Math.round(dy)
        nextW = Math.max(310, Math.min(maxW, origW + dw))
        nextH = Math.max(280, Math.min(maxH, origH + dh))
        nextRight = Math.max(8, origRight - (nextW - origW))
        nextBottom = Math.max(12, origBottom - (nextH - origH))
      }
      latestW = nextW
      latestH = nextH
      setPanelSize({ w: nextW, h: nextH })
      if (edge === 'bottom-right') {
        setPanelPos({ right: nextRight, bottom: nextBottom })
      }
    }
    const onUp = () => {
      window.removeEventListener('pointermove', onMove)
      window.removeEventListener('pointerup', onUp)
      try {
        localStorage.setItem(
          'keeper-desk-ooc-panel-size',
          JSON.stringify({ w: latestW, h: latestH })
        )
      } catch {
        // ignore
      }
    }
    window.addEventListener('pointermove', onMove)
    window.addEventListener('pointerup', onUp)
  }

  const activeTeammates = useMemo(() => teammates ?? [], [teammates])

  useEffect(() => {
    if (activeTeammates.length === 1 && targetId === 'all') {
      setTargetId(activeTeammates[0].id)
    } else if (
      targetId !== 'all' &&
      !activeTeammates.some((t) => t.id === targetId)
    ) {
      setTargetId(activeTeammates.length === 1 ? activeTeammates[0].id : 'all')
    }
  }, [activeTeammates, targetId])

  useEffect(() => {
    if (open && listRef.current) {
      listRef.current.scrollTop = listRef.current.scrollHeight
    }
  }, [open, messages.length])

  // Strictly never render when there are no teammates
  if (!open || activeTeammates.length === 0) return null

  const handoutById = new Map(handouts.map((h) => [h.id, h]))
  const selectedSingleTm =
    targetId === 'all'
      ? activeTeammates.find((t) => t.status === 'following') ?? activeTeammates[0]
      : activeTeammates.find((t) => t.id === targetId) ?? activeTeammates[0]

  const toggleHandout = (hid: string) => {
    setAttachedHandoutIds((prev) =>
      prev.includes(hid) ? prev.filter((x) => x !== hid) : [...prev, hid]
    )
  }

  const handleDiscuss = async () => {
    if (submitting) return
    setErrorMsg(null)
    setSubmitting('discuss')
    try {
      await onDiscuss({
        message: input.trim(),
        targetTeammateId: targetId,
        attachedHandoutIds,
      })
      setInput('')
      setAttachedHandoutIds([])
      setHandoutPickerOpen(false)
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : '队友回应失败')
    } finally {
      setSubmitting(null)
    }
  }

  const handleDirective = async () => {
    if (submitting) return
    const text = input.trim()
    if (!text) {
      setErrorMsg('请先输入给队友的指挥或分工内容')
      return
    }
    if (directiveImmediate && campaignBusy) {
      setErrorMsg('当前主剧情回合尚未结束，请稍后再立刻交由队友出面（或先选「下回合带入」）')
      return
    }
    setErrorMsg(null)
    setSubmitting('directive')
    try {
      await onDirective({
        teammateId: selectedSingleTm.id,
        instruction: text,
        immediate: directiveImmediate,
        attachedHandoutIds,
      })
      setInput('')
      setAttachedHandoutIds([])
      setHandoutPickerOpen(false)
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : '下达指挥失败')
    } finally {
      setSubmitting(null)
    }
  }

  const handleExecuteProposal = async (msg: TeammateOocMessage) => {
    if (submitting || msg.executed) return
    if (campaignBusy) {
      setErrorMsg('当前主剧情回合尚未结束，请稍候片刻再拍板执行')
      return
    }
    const proposal = (msg.actionProposal || msg.content || '').trim()
    if (!proposal) return
    setErrorMsg(null)
    setSubmitting(msg.id)
    try {
      await onDirective({
        teammateId: msg.senderId || selectedSingleTm.id,
        instruction: proposal,
        immediate: true,
        oocMessageId: msg.id,
        attachedHandoutIds: msg.attachedHandoutIds ?? [],
      })
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : '交由 KP 执行失败')
    } finally {
      setSubmitting(null)
    }
  }

  const isMobileViewport = typeof window !== 'undefined' && window.innerWidth <= 900

  return (
    <aside
      ref={panelRef}
      className="teammate-ooc-panel animate-entry"
      aria-label="同行队友 OOC 讨论栏"
      style={
        isMobileViewport
          ? undefined
          : {
              width: panelSize.w,
              height: panelSize.h,
              right: panelPos.right,
              bottom: panelPos.bottom,
              top: 'auto',
              maxHeight: 'calc(100% - 76px)',
              maxWidth: 'calc(100% - 24px)',
            }
      }
    >
      {/* Desktop resize handles (left, top, top-left corner, bottom-right corner) */}
      {!isMobileViewport && (
        <>
          <div
            className="ooc-resize-handle ooc-resize-left"
            onPointerDown={beginResize('left')}
            title="左右拖动调整宽度"
          />
          <div
            className="ooc-resize-handle ooc-resize-top"
            onPointerDown={beginResize('top')}
            title="上下拖动调整高度"
          />
          <div
            className="ooc-resize-handle ooc-resize-tl"
            onPointerDown={beginResize('top-left')}
            title="斜向拖动调整大小"
          />
          <div
            className="ooc-resize-handle ooc-resize-br"
            onPointerDown={beginResize('bottom-right')}
            title="斜向拖动调整大小"
          />
        </>
      )}

      {/* Draggable Header */}
      <div
        onPointerDown={beginDrag}
        style={{
          padding: '10px 14px 9px',
          borderBottom: '1px solid var(--border-subtle, rgba(255,255,255,0.08))',
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          gap: 8,
          background: 'var(--bg-elevated, rgba(255,255,255,0.03))',
          cursor: isMobileViewport ? 'default' : isDragging ? 'grabbing' : 'grab',
          userSelect: 'none',
        }}
        title={isMobileViewport ? undefined : '按住标题栏可拖动窗口，拖动边框或四角可缩放大小'}
      >
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, minWidth: 0 }}>
          {!isMobileViewport && (
            <GripHorizontal size={14} style={{ color: 'var(--text-muted)', flexShrink: 0 }} />
          )}
          <Users size={16} style={{ color: 'var(--accent, #d97706)', flexShrink: 0 }} />
          <div style={{ minWidth: 0 }}>
            <div style={{ fontSize: 13.5, fontWeight: 700, color: 'var(--text-primary)' }}>
              队友 OOC 桌下频道
            </div>
            <div style={{ fontSize: 11, color: 'var(--text-muted)' }}>
              盲态记忆（卷宗+笔记+本地召回）· 可拖动/缩放
            </div>
          </div>
        </div>
        <button
          type="button"
          className="icon-btn"
          onClick={onClose}
          title="收起 OOC 栏"
          aria-label="收起 OOC 栏"
        >
          <X size={16} />
        </button>
      </div>

      {/* Party target chips */}
      <div
        style={{
          padding: '8px 12px',
          borderBottom: '1px solid var(--border-subtle, rgba(255,255,255,0.06))',
          display: 'flex',
          flexWrap: 'wrap',
          gap: 6,
          alignItems: 'center',
        }}
      >
        {activeTeammates.length > 1 && (
          <button
            type="button"
            onClick={() => setTargetId('all')}
            style={{
              padding: '4px 9px',
              borderRadius: 999,
              fontSize: 11.5,
              fontWeight: 600,
              cursor: 'pointer',
              border:
                targetId === 'all'
                  ? '1px solid var(--accent, #d97706)'
                  : '1px solid var(--border-subtle, rgba(255,255,255,0.12))',
              background:
                targetId === 'all'
                  ? 'rgba(217, 119, 6, 0.16)'
                  : 'transparent',
              color: 'var(--text-primary)',
            }}
          >
            全体队友 ({activeTeammates.length})
          </button>
        )}
        {activeTeammates.map((tm) => {
          const pill = statusPill(tm.status)
          const active = targetId === tm.id
          const dotColor = TONE_ACCENT[tm.avatarTone] || '#14b8a6'
          return (
            <button
              key={tm.id}
              type="button"
              onClick={() => setTargetId(tm.id)}
              style={{
                padding: '4px 9px',
                borderRadius: 999,
                fontSize: 11.5,
                cursor: 'pointer',
                display: 'inline-flex',
                alignItems: 'center',
                gap: 5,
                border: active
                  ? `1px solid ${dotColor}`
                  : '1px solid var(--border-subtle, rgba(255,255,255,0.12))',
                background: active ? `${dotColor}22` : 'transparent',
                color: 'var(--text-primary)',
              }}
              title={`${tm.occupation} · ${tm.specialty}`}
            >
              <span
                style={{
                  width: 7,
                  height: 7,
                  borderRadius: '50%',
                  background: dotColor,
                  display: 'inline-block',
                }}
              />
              <span style={{ fontWeight: 600 }}>{tm.name}</span>
              <span style={{ fontSize: 10, color: pill.color }}>{pill.label}</span>
            </button>
          )
        })}
        {onChangeModel && (() => {
          const hasAcpList = availableModels.length > 0
          const kpEntry = availableModels.find((m) => m.modelId === currentKpModelId)
          const kpShortLabel = kpEntry?.name || currentKpModelId
          const effectiveAcpVal =
            selectedModelId === 'inherit' || (!selectedModelId && modelTier === 'inherit')
              ? 'inherit'
              : selectedModelId
          const hasMissingSaved =
            Boolean(effectiveAcpVal) &&
            effectiveAcpVal !== 'inherit' &&
            !availableModels.some((m) => m.modelId === effectiveAcpVal)

          return (
            <label
              style={{
                marginLeft: 'auto',
                display: 'inline-flex',
                alignItems: 'center',
                gap: 4,
                fontSize: 11,
                color: 'var(--text-muted)',
                minWidth: 0,
              }}
              title="选择虚拟搭档在 OOC 商量与 KP 现场唤醒时使用的模型（与 KP 主会话隔离，不会影响 KP 模型）"
            >
              <span style={{ flexShrink: 0 }}>模型</span>
              {hasAcpList ? (
                <select
                  value={effectiveAcpVal}
                  onChange={(e) => {
                    const val = e.target.value
                    void onChangeModel({ modelId: val })
                  }}
                  style={{
                    fontSize: 11,
                    padding: '2px 6px',
                    borderRadius: 6,
                    border: '1px solid var(--border-subtle, rgba(255,255,255,0.14))',
                    background: 'var(--bg-canvas)',
                    color: 'var(--text-primary)',
                    cursor: 'pointer',
                    maxWidth: 196,
                    textOverflow: 'ellipsis',
                  }}
                >
                  <option value="">自动轻量（默认）</option>
                  <option value="inherit">
                    跟随 KP{kpShortLabel ? `（${kpShortLabel}）` : ''}
                  </option>
                  {hasMissingSaved && (
                    <option value={effectiveAcpVal}>{effectiveAcpVal}</option>
                  )}
                  {availableModels.map((m) => (
                    <option key={m.modelId} value={m.modelId}>
                      {m.name || m.modelId}
                    </option>
                  ))}
                </select>
              ) : (
                <select
                  value={modelTier}
                  onChange={(e) =>
                    void onChangeModel({
                      modelTier: e.target.value as 'flash_lite' | 'flash' | 'inherit',
                    })
                  }
                  style={{
                    fontSize: 11,
                    padding: '2px 6px',
                    borderRadius: 6,
                    border: '1px solid var(--border-subtle, rgba(255,255,255,0.14))',
                    background: 'var(--bg-canvas)',
                    color: 'var(--text-primary)',
                    cursor: 'pointer',
                  }}
                >
                  <option value="flash_lite">低思考（省流）</option>
                  <option value="flash">中思考（均衡）</option>
                  <option value="inherit">跟随 KP</option>
                </select>
              )}
            </label>
          )
        })()}
      </div>

      {/* Pending directives banner if any */}
      {activeTeammates.some((t) => t.pendingDirective) && (
        <div
          style={{
            padding: '7px 12px',
            fontSize: 11.5,
            background: 'rgba(245, 158, 11, 0.1)',
            borderBottom: '1px solid rgba(245, 158, 11, 0.22)',
            color: 'var(--text-primary)',
          }}
        >
          {activeTeammates
            .filter((t) => t.pendingDirective)
            .map((t) => (
              <div key={t.id} style={{ lineHeight: 1.45 }}>
                <strong>待带入下一回合（{t.name}）：</strong>
                {t.pendingDirective}
              </div>
            ))}
        </div>
      )}

      {/* OOC Message Stream */}
      <div
        ref={listRef}
        style={{
          flex: 1,
          overflowY: 'auto',
          padding: '12px 12px 8px',
          display: 'flex',
          flexDirection: 'column',
          gap: 10,
        }}
      >
        {messages.length === 0 ? (
          <div
            style={{
              margin: 'auto 8px',
              padding: 16,
              borderRadius: 10,
              border: '1px dashed var(--border-subtle, rgba(255,255,255,0.14))',
              color: 'var(--text-secondary)',
              fontSize: 12.5,
              lineHeight: 1.65,
            }}
          >
            <div style={{ fontWeight: 700, marginBottom: 6, color: 'var(--text-primary)' }}>
              桌下商量 & 交涉指挥频道
            </div>
            <div>• 问问队友看法、复盘卷宗和你的笔记，<strong>绝不打扰主剧情也不透底</strong>；</div>
            <div>• 想让队友当面替你交涉时，先点「商量/问意见」听 TA 的切入话术，满意后点 <strong>「就按这个上 →」</strong> 直接交由 KP 演出并弹队友技能检定卡；</div>
            <div>• 也可以直接「下达指挥」（0 Token 附带到你的下一回合主行动里）。</div>
          </div>
        ) : (
          messages.map((msg) => {
            const isUser = msg.role === 'user'
            const tmObj = activeTeammates.find((t) => t.id === msg.senderId)
            const toneColor = TONE_ACCENT[msg.avatarTone || tmObj?.avatarTone || 'teal'] || '#14b8a6'
            const canExecute =
              !isUser &&
              Boolean(msg.actionProposal) &&
              tmObj?.status === 'following'
            return (
              <div
                key={msg.id}
                style={{
                  alignSelf: isUser ? 'flex-end' : 'flex-start',
                  maxWidth: '92%',
                  padding: '9px 11px',
                  borderRadius: 10,
                  background: isUser
                    ? 'rgba(217, 119, 6, 0.14)'
                    : 'var(--bg-elevated, rgba(255,255,255,0.04))',
                  border: isUser
                    ? '1px solid rgba(217, 119, 6, 0.32)'
                    : `1px solid ${toneColor}44`,
                }}
              >
                <div
                  style={{
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'space-between',
                    gap: 8,
                    marginBottom: 4,
                    fontSize: 11,
                    color: 'var(--text-muted)',
                  }}
                >
                  <span
                    style={{
                      fontWeight: 700,
                      color: isUser ? 'var(--accent, #f59e0b)' : toneColor,
                    }}
                  >
                    {msg.senderName || (isUser ? '你 (OOC)' : '队友')}
                    {msg.actionKind === 'directive' ? ' · 指挥' : ''}
                  </span>
                  <span>{msg.timestamp}</span>
                </div>

                {msg.attachedHandoutIds && msg.attachedHandoutIds.length > 0 && (
                  <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4, marginBottom: 5 }}>
                    {msg.attachedHandoutIds.map((hid) => (
                      <span
                        key={hid}
                        style={{
                          fontSize: 10.5,
                          padding: '1px 6px',
                          borderRadius: 999,
                          background: 'rgba(255,255,255,0.06)',
                          color: 'var(--text-secondary)',
                        }}
                      >
                        📄 {handoutById.get(hid)?.title || hid}
                      </span>
                    ))}
                  </div>
                )}

                <div className="ooc-md-content">
                  <MarkdownContent content={msg.content} />
                </div>

                {/* Action proposal card -> One-click "就按这个上 →" */}
                {!isUser && msg.actionProposal && (
                  <div
                    style={{
                      marginTop: 8,
                      padding: '7px 9px',
                      borderRadius: 8,
                      background: 'rgba(20, 184, 166, 0.08)',
                      border: '1px solid rgba(20, 184, 166, 0.26)',
                      display: 'flex',
                      flexDirection: 'column',
                      gap: 6,
                    }}
                  >
                    <div style={{ fontSize: 11.5, color: 'var(--text-secondary)', lineHeight: 1.5 }}>
                      <strong style={{ color: toneColor }}>拟定出面方案：</strong>
                      {msg.actionProposal}
                    </div>
                    <div style={{ display: 'flex', justifyContent: 'flex-end' }}>
                      {msg.executed ? (
                        <span
                          style={{
                            display: 'inline-flex',
                            alignItems: 'center',
                            gap: 4,
                            fontSize: 11.5,
                            color: '#10b981',
                            fontWeight: 600,
                          }}
                        >
                          <Check size={13} /> 已交由 KP 执行
                        </span>
                      ) : canExecute ? (
                        <button
                          type="button"
                          disabled={Boolean(submitting) || campaignBusy}
                          onClick={() => handleExecuteProposal(msg)}
                          style={{
                            display: 'inline-flex',
                            alignItems: 'center',
                            gap: 5,
                            padding: '4px 10px',
                            borderRadius: 7,
                            border: 'none',
                            cursor: submitting || campaignBusy ? 'not-allowed' : 'pointer',
                            background: 'var(--accent, #d97706)',
                            color: '#fff',
                            fontSize: 11.5,
                            fontWeight: 600,
                            opacity: submitting || campaignBusy ? 0.6 : 1,
                          }}
                        >
                          {submitting === msg.id ? (
                            <Loader2 size={12} className="spin" />
                          ) : (
                            <Play size={12} />
                          )}
                          就按这个上 →
                        </button>
                      ) : (
                        <span style={{ fontSize: 11, color: 'var(--text-muted)' }}>
                          队友当前不在现场同行，暂不可直接出面
                        </span>
                      )}
                    </div>
                  </div>
                )}
              </div>
            )
          })
        )}
      </div>

      {/* Optional handout attachment bar */}
      {handouts.length > 0 && (
        <div
          style={{
            padding: '6px 12px',
            borderTop: '1px solid var(--border-subtle, rgba(255,255,255,0.06))',
            background: 'var(--bg-elevated, rgba(255,255,255,0.02))',
          }}
        >
          <button
            type="button"
            onClick={() => setHandoutPickerOpen((v) => !v)}
            style={{
              background: 'none',
              border: 'none',
              padding: 0,
              cursor: 'pointer',
              display: 'inline-flex',
              alignItems: 'center',
              gap: 5,
              fontSize: 11.5,
              color: attachedHandoutIds.length > 0 ? 'var(--accent, #f59e0b)' : 'var(--text-secondary)',
            }}
          >
            <FileText size={13} />
            附带特定卷宗（可选，系统平时也会自动召回相关旧线索）
            {attachedHandoutIds.length > 0 ? ` · 已选 ${attachedHandoutIds.length}` : ''}
            {handoutPickerOpen ? <ChevronDown size={13} /> : <ChevronUp size={13} />}
          </button>
          {handoutPickerOpen && (
            <div style={{ display: 'flex', flexWrap: 'wrap', gap: 5, marginTop: 6, maxHeight: 84, overflowY: 'auto' }}>
              {handouts.map((h) => {
                const picked = attachedHandoutIds.includes(h.id)
                return (
                  <button
                    key={h.id}
                    type="button"
                    onClick={() => toggleHandout(h.id)}
                    style={{
                      fontSize: 11,
                      padding: '2px 7px',
                      borderRadius: 999,
                      cursor: 'pointer',
                      border: picked
                        ? '1px solid var(--accent, #d97706)'
                        : '1px solid var(--border-subtle, rgba(255,255,255,0.14))',
                      background: picked ? 'rgba(217, 119, 6, 0.18)' : 'transparent',
                      color: 'var(--text-primary)',
                    }}
                  >
                    {picked ? '✓ ' : ''}
                    {h.title}
                  </button>
                )
              })}
            </div>
          )}
        </div>
      )}

      {/* Composer footer */}
      <div
        style={{
          padding: '10px 12px 12px',
          borderTop: '1px solid var(--border-subtle, rgba(255,255,255,0.08))',
          display: 'flex',
          flexDirection: 'column',
          gap: 8,
        }}
      >
        {errorMsg && (
          <div
            style={{
              fontSize: 11.5,
              color: '#f87171',
              display: 'flex',
              alignItems: 'center',
              gap: 5,
            }}
          >
            <ShieldAlert size={13} />
            <span>{errorMsg}</span>
          </div>
        )}

        <textarea
          className="field-input"
          rows={2}
          value={input}
          onChange={(e) => setInput(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) {
              e.preventDefault()
              handleDiscuss()
            }
          }}
          placeholder="例如：我口才不行，你去套套前台昨晚值班的话，你打算怎么开口？（Ctrl+Enter 商量）"
          style={{
            width: '100%',
            resize: 'none',
            fontSize: 12.5,
            lineHeight: 1.5,
          }}
        />

        <div
          style={{
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            gap: 6,
            flexWrap: 'wrap',
          }}
        >
          <label
            style={{
              display: 'inline-flex',
              alignItems: 'center',
              gap: 5,
              fontSize: 11,
              color: 'var(--text-secondary)',
              cursor: 'pointer',
              userSelect: 'none',
            }}
            title="勾选后点「下达指挥」将直接触发 KP 主回合由队友当面执行；不勾选则 0 Token 暂存并在你的下一回合自动带入"
          >
            <input
              type="checkbox"
              checked={directiveImmediate}
              onChange={(e) => setDirectiveImmediate(e.target.checked)}
            />
            指挥时立刻由 {selectedSingleTm?.name} 出面
          </label>

          <div style={{ display: 'flex', gap: 6 }}>
            <button
              type="button"
              disabled={Boolean(submitting)}
              onClick={handleDiscuss}
              style={{
                display: 'inline-flex',
                alignItems: 'center',
                gap: 5,
                padding: '6px 10px',
                borderRadius: 8,
                fontSize: 12,
                fontWeight: 600,
                cursor: submitting ? 'wait' : 'pointer',
                border: '1px solid var(--border-subtle, rgba(255,255,255,0.16))',
                background: 'var(--bg-elevated, rgba(255,255,255,0.06))',
                color: 'var(--text-primary)',
              }}
            >
              {submitting === 'discuss' ? (
                <Loader2 size={13} className="spin" />
              ) : (
                <Sparkles size={13} />
              )}
              商量 / 问意见
            </button>
            <button
              type="button"
              disabled={Boolean(submitting) || !input.trim()}
              onClick={handleDirective}
              style={{
                display: 'inline-flex',
                alignItems: 'center',
                gap: 5,
                padding: '6px 10px',
                borderRadius: 8,
                fontSize: 12,
                fontWeight: 600,
                cursor: submitting || !input.trim() ? 'not-allowed' : 'pointer',
                border: 'none',
                background: 'var(--accent, #d97706)',
                color: '#fff',
                opacity: submitting || !input.trim() ? 0.55 : 1,
              }}
            >
              {submitting === 'directive' ? (
                <Loader2 size={13} className="spin" />
              ) : directiveImmediate ? (
                <Send size={13} />
              ) : (
                <MessageSquare size={13} />
              )}
              {directiveImmediate ? '立刻出面' : '下达指挥'}
            </button>
          </div>
        </div>
      </div>
    </aside>
  )
}
