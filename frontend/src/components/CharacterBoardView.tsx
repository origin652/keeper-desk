import { useMemo, useState } from 'react'
import { Users, Maximize2, X, RefreshCw } from 'lucide-react'
import type { CharacterBoard, KnownCharacter } from '../types/trpg'

interface CharacterBoardViewProps {
  investigatorName: string
  board: CharacterBoard
  liveMode?: boolean
  refreshing?: boolean
  onRefresh?: () => void
  onUpdatePlayerNote: (charId: string, note: string) => void
}

const TONE_STROKE: Record<string, string> = {
  ally: 'var(--ok)',
  tension: 'var(--danger)',
  neutral: 'var(--border-strong)',
}

const NODE_FILL: Record<string, string> = {
  amber: 'rgba(198, 146, 68, 0.18)',
  teal: 'rgba(72, 158, 150, 0.18)',
  rose: 'rgba(196, 98, 114, 0.18)',
  slate: 'rgba(130, 145, 165, 0.18)',
}

const NODE_STROKE: Record<string, string> = {
  amber: '#c69244',
  teal: '#489e96',
  rose: '#c46272',
  slate: '#8291a5',
}

function RelationshipGraphSvg({
  investigatorName,
  board,
  selectedId,
  onSelect,
  large = false,
}: {
  investigatorName: string
  board: CharacterBoard
  selectedId: string | null
  onSelect: (id: string) => void
  large?: boolean
}) {
  const W = 540
  const H = 370
  const cx = W / 2
  const cy = H / 2

  const positions = useMemo(() => {
    const map: Record<string, { x: number; y: number; name: string; tone: string }> = {
      investigator: {
        x: cx,
        y: cy,
        name: investigatorName || '调查员',
        tone: 'accent',
      },
    }
    const chars = board.characters
    const n = chars.length
    const rx = n <= 3 ? 155 : 182
    const ry = n <= 3 ? 115 : 132
    chars.forEach((c, idx) => {
      const angle = -Math.PI / 2 + (2 * Math.PI * idx) / Math.max(1, n)
      map[c.id] = {
        x: cx + rx * Math.cos(angle),
        y: cy + ry * Math.sin(angle),
        name: c.name,
        tone: c.avatarTone || 'slate',
      }
    })
    return map
  }, [board.characters, cx, cy, investigatorName])

  const validEdges = useMemo(
    () => board.relations.filter((r) => positions[r.fromId] && positions[r.toId]),
    [board.relations, positions]
  )

  return (
    <svg
      viewBox={`0 0 ${W} ${H}`}
      className={large ? 'char-graph-svg large' : 'char-graph-svg'}
      role="img"
      aria-label="已知重要人物关系图"
    >
      {/* Subtle radial guides */}
      <ellipse
        cx={cx}
        cy={cy}
        rx={182}
        ry={132}
        fill="none"
        stroke="var(--border-subtle)"
        strokeDasharray="3 4"
        strokeWidth="1"
      />

      {/* Relation edges */}
      {validEdges.map((rel, i) => {
        const a = positions[rel.fromId]
        const b = positions[rel.toId]
        const mx = (a.x + b.x) / 2
        const my = (a.y + b.y) / 2
        // Gently curve NPC-to-NPC edges outward so they don't collide with the center node
        const isNpcToNpc = rel.fromId !== 'investigator' && rel.toId !== 'investigator'
        let qx = mx
        let qy = my
        if (isNpcToNpc) {
          const dx = mx - cx
          const dy = my - cy
          const dist = Math.hypot(dx, dy) || 1
          qx = mx + (dx / dist) * 28
          qy = my + (dy / dist) * 28
        } else {
          // Slight offset if multiple edges exist
          qx = mx + ((i % 2 === 0 ? 1 : -1) * 4)
          qy = my
        }
        const lx = 0.25 * a.x + 0.5 * qx + 0.25 * b.x
        const ly = 0.25 * a.y + 0.5 * qy + 0.25 * b.y
        const isHighlighted =
          selectedId && (rel.fromId === selectedId || rel.toId === selectedId)
        const stroke = TONE_STROKE[rel.tone || 'neutral'] || TONE_STROKE.neutral
        const labelW = Math.min(116, Math.max(46, rel.label.length * 10 + 12))

        return (
          <g key={rel.id} opacity={selectedId && !isHighlighted ? 0.35 : 0.95}>
            <path
              d={`M ${a.x} ${a.y} Q ${qx} ${qy} ${b.x} ${b.y}`}
              fill="none"
              stroke={stroke}
              strokeWidth={isHighlighted ? 2 : 1.3}
              strokeDasharray={rel.tone === 'tension' ? '4 3' : undefined}
            />
            <rect
              x={lx - labelW / 2}
              y={ly - 9}
              width={labelW}
              height={18}
              rx={4}
              fill="var(--bg-canvas)"
              stroke="var(--border-subtle)"
              strokeWidth="0.9"
            />
            <text
              x={lx}
              y={ly + 3.5}
              textAnchor="middle"
              fontSize="10"
              fill={rel.tone === 'tension' ? 'var(--danger)' : 'var(--text-secondary)'}
            >
              {rel.label.length > 10 ? `${rel.label.slice(0, 10)}…` : rel.label}
            </text>
          </g>
        )
      })}

      {/* Center Investigator Node */}
      <g>
        <circle
          cx={cx}
          cy={cy}
          r={24}
          fill="var(--accent-soft)"
          stroke="var(--accent)"
          strokeWidth="1.8"
        />
        <text
          x={cx}
          y={cy + 4}
          textAnchor="middle"
          fontSize="12"
          fontWeight="600"
          fill="var(--text-primary)"
        >
          {(investigatorName || '你').slice(0, 4)}
        </text>
        <text
          x={cx}
          y={cy + 37}
          textAnchor="middle"
          fontSize="10"
          fill="var(--text-muted)"
        >
          调查员
        </text>
      </g>

      {/* Known Important Character Nodes */}
      {board.characters.map((c) => {
        const pos = positions[c.id]
        if (!pos) return null
        const isSel = selectedId === c.id
        const fill = NODE_FILL[c.avatarTone] || NODE_FILL.slate
        const stroke = NODE_STROKE[c.avatarTone] || NODE_STROKE.slate
        return (
          <g
            key={c.id}
            style={{ cursor: 'pointer' }}
            onClick={() => onSelect(c.id)}
          >
            <circle
              cx={pos.x}
              cy={pos.y}
              r={isSel ? 23 : 20}
              fill={fill}
              stroke={isSel ? 'var(--text-primary)' : stroke}
              strokeWidth={isSel ? 2.2 : 1.5}
            />
            <text
              x={pos.x}
              y={pos.y + 4.5}
              textAnchor="middle"
              fontSize="12.5"
              fontWeight="600"
              fill="var(--text-primary)"
            >
              {c.avatarInitials || c.name[0]}
            </text>
            <text
              x={pos.x}
              y={pos.y + 34}
              textAnchor="middle"
              fontSize="11"
              fontWeight={isSel ? '600' : '500'}
              fill="var(--text-primary)"
            >
              {c.name}
            </text>
          </g>
        )
      })}
    </svg>
  )
}

export function CharacterBoardView({
  investigatorName,
  board,
  liveMode = false,
  refreshing = false,
  onRefresh,
  onUpdatePlayerNote,
}: CharacterBoardViewProps) {
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [editingNoteId, setEditingNoteId] = useState<string | null>(null)
  const [noteDraft, setNoteDraft] = useState('')
  const [zoomOpen, setZoomOpen] = useState(false)

  const charById = useMemo(() => {
    const m: Record<string, KnownCharacter> = {}
    for (const c of board.characters) m[c.id] = c
    return m
  }, [board.characters])

  const nameFor = (id: string) =>
    id === 'investigator' ? investigatorName || '调查员' : charById[id]?.name || id

  const handleSelectNode = (id: string) => {
    setSelectedId((prev) => (prev === id ? null : id))
    const el = document.getElementById(`char-card-${id}`)
    if (el) el.scrollIntoView({ behavior: 'smooth', block: 'nearest' })
  }

  if (board.characters.length === 0) {
    return (
      <div className="aux-body">
        <div className="notebook-empty">
          <Users size={20} className="muted-icon" />
          <p>暂无已结识的重要人物</p>
          <span>
            当你在调查中正式认识并知晓姓名的重要人物后，系统会自动整理他们与你的公开已知关系（不收录无名路人，绝不剧透暗线）。
          </span>
          {liveMode && onRefresh && (
            <button
              type="button"
              className="sync-secondary-btn"
              style={{ marginTop: 10 }}
              disabled={refreshing}
              onClick={onRefresh}
              title="静默唤起 KP 按最新剧情补全人物关系（不增加对话轮次）"
            >
              <RefreshCw size={12} className={refreshing ? 'spin' : ''} />
              {refreshing ? '正在静默整理…' : '唤起 KP 刷新人物'}
            </button>
          )}
        </div>
      </div>
    )
  }

  return (
    <div className="aux-body">
      <div className="char-graph-card">
        <div className="char-graph-head">
          <span>已结识重要人物关系图（点击节点定位）</span>
          <div style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
            {liveMode && onRefresh && (
              <button
                type="button"
                className="icon-btn"
                style={{ width: 'auto', padding: '0 7px', fontSize: 11, gap: 4 }}
                disabled={refreshing}
                onClick={onRefresh}
                title="若 KP 漏更新人物关系，点击此按钮在后台静默补全（不增加主对话轮次）"
              >
                <RefreshCw size={11} className={refreshing ? 'spin' : ''} />
                {refreshing ? '整理中…' : '刷新关系'}
              </button>
            )}
            <button
              type="button"
              className="icon-btn"
              style={{ width: 'auto', padding: '0 7px', fontSize: 11, gap: 4 }}
              onClick={() => setZoomOpen(true)}
            >
              <Maximize2 size={11} />
              放大
            </button>
          </div>
        </div>
        <div className="char-graph-body">
          <RelationshipGraphSvg
            investigatorName={investigatorName}
            board={board}
            selectedId={selectedId}
            onSelect={handleSelectNode}
          />
        </div>
      </div>

      <div className="char-dossier-list">
        {board.characters.map((c) => {
          const isSel = selectedId === c.id
          const isEditing = editingNoteId === c.id
          const related = board.relations.filter(
            (r) => r.fromId === c.id || r.toId === c.id
          )
          return (
            <article
              key={c.id}
              id={`char-card-${c.id}`}
              className={`char-dossier-card ${isSel ? 'selected' : ''}`}
              data-notable-source={`人物 · ${c.name}`}
              onClick={() => setSelectedId(c.id)}
            >
              <div className="char-dossier-head">
                <div className={`npc-avatar ${c.avatarTone}`} style={{ width: 28, height: 28, fontSize: 12 }}>
                  {c.avatarInitials || c.name[0]}
                </div>
                <div className="char-dossier-title">
                  <div className="char-dossier-name-row">
                    <strong>{c.name}</strong>
                    <span className="char-stance-pill">{c.stance}</span>
                  </div>
                  <span className="char-dossier-role">
                    {c.role}
                    {c.metAt ? ` · 初见 ${c.metAt}` : ''}
                  </span>
                </div>
              </div>

              {c.summary && <p className="char-dossier-summary">{c.summary}</p>}

              {related.length > 0 && (
                <div className="char-rel-row">
                  {related.map((r) => {
                    const otherId = r.fromId === c.id ? r.toId : r.fromId
                    return (
                      <span
                        key={r.id}
                        className={`char-rel-pill ${r.tone || 'neutral'}`}
                      >
                        ↔ {nameFor(otherId)}：{r.label}
                      </span>
                    )
                  })}
                </div>
              )}

              {isEditing ? (
                <form
                  className="notebook-edit-form"
                  onClick={(e) => e.stopPropagation()}
                  onSubmit={(e) => {
                    e.preventDefault()
                    onUpdatePlayerNote(c.id, noteDraft.trim())
                    setEditingNoteId(null)
                  }}
                >
                  <input
                    className="field-input"
                    autoFocus
                    placeholder="记下你对此人的判断或疑点（回车保存）…"
                    value={noteDraft}
                    onChange={(e) => setNoteDraft(e.target.value)}
                    onBlur={() => {
                      onUpdatePlayerNote(c.id, noteDraft.trim())
                      setEditingNoteId(null)
                    }}
                  />
                </form>
              ) : (
                <div
                  className={`notebook-comment ${c.playerNote ? '' : 'empty'}`}
                  onClick={(e) => {
                    e.stopPropagation()
                    setEditingNoteId(c.id)
                    setNoteDraft(c.playerNote || '')
                  }}
                  title="点击编辑你对此人的私人判断"
                >
                  {c.playerNote ? `我的判断：${c.playerNote}` : '点击记下你对此人的私人判断…'}
                </div>
              )}
            </article>
          )
        })}
      </div>

      {zoomOpen && (
        <div
          className="modal-backdrop"
          style={{ zIndex: 95 }}
          onClick={() => setZoomOpen(false)}
        >
          <div
            className="sketch-lightbox animate-entry"
            style={{ width: 'min(90vw, 820px)' }}
            onClick={(e) => e.stopPropagation()}
          >
            <div className="sketch-lightbox-head">
              <strong>已知重要人物关系图</strong>
              <button
                className="icon-btn"
                onClick={() => setZoomOpen(false)}
                title="关闭"
              >
                <X size={16} />
              </button>
            </div>
            <div style={{ padding: 18, background: 'var(--bg-canvas)' }}>
              <RelationshipGraphSvg
                investigatorName={investigatorName}
                board={board}
                selectedId={selectedId}
                onSelect={(id) => setSelectedId((prev) => (prev === id ? null : id))}
                large
              />
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
