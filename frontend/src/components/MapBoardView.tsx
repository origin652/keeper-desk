import { useEffect, useMemo, useRef, useState } from 'react'
import {
  Compass,
  Maximize2,
  Minimize2,
  RotateCcw,
  Sparkles,
  Loader2,
  ChevronRight,
  ChevronDown,
  MessageSquare,
  Send,
  Trash2,
  Layers,
  MapPin,
  Lock,
} from 'lucide-react'
import type {
  MapBoard,
  MapDirection,
  MapEdge,
  MapIndoorBuilding,
  MapIndoorFloor,
  MapIndoorRoom,
  MapNode,
  MapVisitStatus,
  MapChatMessage,
} from '../types/trpg'

interface MapBoardViewProps {
  board: MapBoard
  liveMode: boolean
  supplementing: boolean
  mapChat: MapChatMessage[]
  streamingMapMsg: { id: string; text: string } | null
  mapLoading: boolean
  onSaveMapBoard: (nextBoard: MapBoard) => void
  onSupplementMap: (instruction: string) => Promise<void> | void
  onSendMapMessage: (text: string) => void
  onClearMapChat: () => void
}

const DIR_VEC: Record<MapDirection, [number, number]> = {
  N: [0, -1],
  NE: [0.75, -0.75],
  E: [1, 0],
  SE: [0.75, 0.75],
  S: [0, 1],
  SW: [-0.75, 0.75],
  W: [-1, 0],
  NW: [-0.75, -0.75],
}

const DIR_ZH: Record<string, string> = {
  N: '北',
  NE: '东北',
  E: '东',
  SE: '东南',
  S: '南',
  SW: '西南',
  W: '西',
  NW: '西北',
}

function statusMeta(status: MapVisitStatus): { label: string; toneClass: string; colorVar: string } {
  if (status === 'current') return { label: '当前所在', toneClass: 'current', colorVar: 'var(--danger)' }
  if (status === 'visited') return { label: '已到访', toneClass: 'visited', colorVar: 'var(--ok)' }
  if (status === 'locked') return { label: '封锁 / 上锁', toneClass: 'locked', colorVar: 'var(--warn)' }
  return { label: '仅听闻 · 迷雾', toneClass: 'heard', colorVar: 'var(--text-muted)' }
}

function computeDirectionalLayout(
  nodes: MapNode[],
  edges: MapEdge[],
  width = 820,
  height = 520,
  ignoreSavedPos = false
): Record<string, { x: number; y: number }> {
  const pos: Record<string, { x: number; y: number }> = {}
  if (nodes.length === 0) return pos

  const placed = new Set<string>()
  const root = nodes.find((n) => n.kind === 'hub') ?? nodes[0]
  pos[root.id] = { x: width / 2, y: height / 2 }
  placed.add(root.id)

  const stepX = 220
  const stepY = 156
  let changed = true
  let guard = 0
  while (changed && guard < nodes.length * 4) {
    changed = false
    guard += 1
    for (const e of edges) {
      const vec = DIR_VEC[e.direction] ?? [1, 0]
      if (placed.has(e.from) && !placed.has(e.to)) {
        pos[e.to] = { x: pos[e.from].x + vec[0] * stepX, y: pos[e.from].y + vec[1] * stepY }
        placed.add(e.to)
        changed = true
      } else if (placed.has(e.to) && !placed.has(e.from)) {
        pos[e.from] = { x: pos[e.to].x - vec[0] * stepX, y: pos[e.to].y - vec[1] * stepY }
        placed.add(e.from)
        changed = true
      }
    }
  }

  nodes.forEach((n, idx) => {
    if (!pos[n.id]) {
      pos[n.id] = { x: 160 + (idx % 3) * 230, y: 120 + Math.floor(idx / 3) * 165 }
    }
  })

  // Directional spring + generous anti-overlap repulsion on an infinite world canvas
  for (let iter = 0; iter < 85; iter++) {
    const fx: Record<string, number> = {}
    const fy: Record<string, number> = {}
    nodes.forEach((n) => {
      fx[n.id] = 0
      fy[n.id] = 0
    })

    for (const e of edges) {
      const pf = pos[e.from]
      const pt = pos[e.to]
      if (!pf || !pt) continue
      const v = DIR_VEC[e.direction] ?? [1, 0]
      const tx = pf.x + v[0] * stepX
      const ty = pf.y + v[1] * stepY
      const dx = tx - pt.x
      const dy = ty - pt.y
      fx[e.to] += dx * 0.08
      fy[e.to] += dy * 0.08
      fx[e.from] -= dx * 0.04
      fy[e.from] -= dy * 0.04
    }

    for (let i = 0; i < nodes.length; i++) {
      for (let j = i + 1; j < nodes.length; j++) {
        const a = pos[nodes[i].id]
        const b = pos[nodes[j].id]
        const dx = b.x - a.x
        const dy = b.y - a.y
        const dist = Math.hypot(dx, dy) || 1
        const minDist = 186
        if (dist < minDist) {
          const push = (minDist - dist) * 0.25
          const ux = dx / dist
          const uy = dy / dist
          fx[nodes[i].id] -= ux * push
          fy[nodes[i].id] -= uy * push
          fx[nodes[j].id] += ux * push
          fy[nodes[j].id] += uy * push
        }
      }
    }

    nodes.forEach((n) => {
      pos[n.id].x += fx[n.id]
      pos[n.id].y += fy[n.id]
    })
  }

  // Center naturally around canvas origin WITHOUT squishing large graphs together
  const xs = nodes.map((n) => pos[n.id].x)
  const ys = nodes.map((n) => pos[n.id].y)
  const cx = (Math.min(...xs) + Math.max(...xs)) / 2
  const cy = (Math.min(...ys) + Math.max(...ys)) / 2
  nodes.forEach((n) => {
    pos[n.id] = {
      x: Math.round(width / 2 + (pos[n.id].x - cx)),
      y: Math.round(height / 2 + (pos[n.id].y - cy)),
    }
  })

  // Apply player's saved manual coordinates where present
  if (!ignoreSavedPos) {
    nodes.forEach((n) => {
      if (n.pos && typeof n.pos.x === 'number' && typeof n.pos.y === 'number') {
        pos[n.id] = { x: n.pos.x, y: n.pos.y }
      }
    })
  }
  return pos
}

function roughRectPath(x: number, y: number, w: number, h: number, seed: number): string {
  const j = (k: number) => Math.sin(seed * 17.3 + k * 9.1) * 1.4
  const p1 = `M ${(x + j(1)).toFixed(1)} ${(y + j(2)).toFixed(1)} L ${(x + w + j(3)).toFixed(1)} ${(y + j(4)).toFixed(1)} L ${(x + w + j(5)).toFixed(1)} ${(y + h + j(6)).toFixed(1)} L ${(x + j(7)).toFixed(1)} ${(y + h + j(8)).toFixed(1)} Z`
  const p2 = `M ${(x + j(9)).toFixed(1)} ${(y + j(10)).toFixed(1)} L ${(x + w + j(11)).toFixed(1)} ${(y + j(12)).toFixed(1)} L ${(x + w + j(13)).toFixed(1)} ${(y + h + j(14)).toFixed(1)} L ${(x + j(15)).toFixed(1)} ${(y + h + j(16)).toFixed(1)} Z`
  return `${p1} ${p2}`
}

function roughLinePath(x1: number, y1: number, x2: number, y2: number, seed: number): string {
  const mx = (x1 + x2) / 2 + Math.sin(seed * 13.7) * 5.2
  const my = (y1 + y2) / 2 + Math.cos(seed * 11.3) * 5.2
  return `M ${x1.toFixed(1)} ${y1.toFixed(1)} Q ${mx.toFixed(1)} ${my.toFixed(1)} ${x2.toFixed(1)} ${y2.toFixed(1)}`
}

export function MapBoardView({
  board,
  liveMode,
  supplementing,
  mapChat,
  streamingMapMsg,
  mapLoading,
  onSaveMapBoard,
  onSupplementMap,
  onSendMapMessage,
  onClearMapChat,
}: MapBoardViewProps) {
  const [activeBuildingId, setActiveBuildingId] = useState<string | null>(null)
  const [activeFloorKey, setActiveFloorKey] = useState<string>('')
  const [selectedId, setSelectedId] = useState<string>('')
  const [fullscreenOpen, setFullscreenOpen] = useState(false)

  // Pan & Zoom (refs stay synchronously updated for multi-touch pinch transitions)
  const [zoom, setZoom] = useState(1)
  const [pan, setPan] = useState({ x: 0, y: 0 })
  const zoomRef = useRef(1)
  const panRef = useRef({ x: 0, y: 0 })

  const updateViewport = (nextZoom: number, nextPan: { x: number; y: number }) => {
    const clampedZ = Math.max(0.25, Math.min(3.0, Number(nextZoom.toFixed(3))))
    zoomRef.current = clampedZ
    panRef.current = nextPan
    setZoom(clampedZ)
    setPan(nextPan)
  }

  // Local drag positions for smooth 60fps dragging
  const [dragPos, setDragPos] = useState<Record<string, { x: number; y: number }>>({})
  const draggingNodeRef = useRef<{
    id: string
    dx: number
    dy: number
    startClientX: number
    startClientY: number
    moved: boolean
    lastPos?: { x: number; y: number }
  } | null>(null)
  const panningRef = useRef<{
    startX: number
    startY: number
    origX: number
    origY: number
    moved: boolean
    tapRoomId?: string
  } | null>(null)
  const activePointersRef = useRef<Map<number, { x: number; y: number }>>(new Map())
  const pinchRef = useRef<{
    startDist: number
    startZoom: number
    worldMidX: number
    worldMidY: number
  } | null>(null)

  // Targeted supplement input (NO 1-click full generate!)
  const [supplementText, setSupplementText] = useState('')

  // Player personal note editing
  const [editingNote, setEditingNote] = useState(false)
  const [noteDraft, setNoteDraft] = useState('')

  // Collapsible legacy Map Q&A drawer at bottom
  const [qaOpen, setQaOpen] = useState(false)
  const [mapInput, setMapInput] = useState('')
  const qaEndRef = useRef<HTMLDivElement>(null)

  const activeBuilding: MapIndoorBuilding | null = activeBuildingId
    ? board.indoors?.[activeBuildingId] ?? null
    : null

  const activeFloor: MapIndoorFloor | null = useMemo(() => {
    if (!activeBuilding || !activeBuilding.floors.length) return null
    return (
      activeBuilding.floors.find((f) => f.floor === activeFloorKey) ??
      activeBuilding.floors.find((f) => f.rooms.some((r) => r.id === board.currentRoomId)) ??
      activeBuilding.floors[0]
    )
  }, [activeBuilding, activeFloorKey, board.currentRoomId])

  // Sync valid selection when switching views or receiving updates
  useEffect(() => {
    if (activeBuilding && activeFloor) {
      if (!activeFloor.rooms.some((r) => r.id === selectedId)) {
        const cur = activeFloor.rooms.find((r) => r.status === 'current') ?? activeFloor.rooms[0]
        setSelectedId(cur?.id ?? '')
      }
    } else if (board.nodes.length > 0) {
      if (!board.nodes.some((n) => n.id === selectedId)) {
        const cur =
          board.nodes.find((n) => n.id === board.currentLocationId || n.status === 'current') ??
          board.nodes[0]
        setSelectedId(cur?.id ?? '')
      }
    } else {
      setSelectedId('')
    }
  }, [activeBuilding, activeFloor, board.nodes, board.currentLocationId, selectedId])

  // Clear stale pointers if switching modal/building mid-gesture
  useEffect(() => {
    activePointersRef.current.clear()
    pinchRef.current = null
    panningRef.current = null
    draggingNodeRef.current = null
  }, [fullscreenOpen, activeBuildingId])

  // Clear local building drill if that building no longer exists (e.g., campaign switch)
  useEffect(() => {
    if (activeBuildingId && !board.indoors?.[activeBuildingId]) {
      setActiveBuildingId(null)
      setActiveFloorKey('')
    }
  }, [activeBuildingId, board.indoors])

  useEffect(() => {
    if (qaOpen) qaEndRef.current?.scrollIntoView({ behavior: 'smooth' })
  }, [qaOpen, mapChat.length, streamingMapMsg?.text])

  const computedPos = useMemo(
    () => computeDirectionalLayout(board.nodes, board.edges, 820, 520, false),
    [board.nodes, board.edges]
  )

  const effectivePos = useMemo(() => {
    const out: Record<string, { x: number; y: number }> = { ...computedPos }
    for (const [k, v] of Object.entries(dragPos)) {
      out[k] = v
    }
    return out
  }, [computedPos, dragPos])

  const selectedMacroNode: MapNode | null =
    !activeBuilding ? board.nodes.find((n) => n.id === selectedId) ?? null : null
  const selectedRoom: MapIndoorRoom | null =
    activeBuilding && activeFloor
      ? activeFloor.rooms.find((r) => r.id === selectedId) ?? null
      : null

  useEffect(() => {
    setEditingNote(false)
    if (selectedRoom) setNoteDraft(selectedRoom.playerNote || '')
    else if (selectedMacroNode) setNoteDraft(selectedMacroNode.playerNote || '')
    else setNoteDraft('')
  }, [selectedId, activeBuildingId, activeFloorKey, selectedRoom?.playerNote, selectedMacroNode?.playerNote])

  const handleSavePlayerNote = (nextNote: string) => {
    const trimmed = nextNote.trim()
    setEditingNote(false)
    if (activeBuilding && activeFloor && selectedRoom) {
      if ((selectedRoom.playerNote || '') === trimmed) return
      const nextIndoors = {
        ...board.indoors,
        [activeBuilding.buildingId]: {
          ...activeBuilding,
          floors: activeBuilding.floors.map((fl) =>
            fl.floor !== activeFloor.floor
              ? fl
              : {
                  ...fl,
                  rooms: fl.rooms.map((r) =>
                    r.id === selectedRoom.id ? { ...r, playerNote: trimmed } : r
                  ),
                }
          ),
        },
      }
      onSaveMapBoard({ ...board, indoors: nextIndoors })
    } else if (selectedMacroNode) {
      if ((selectedMacroNode.playerNote || '') === trimmed) return
      const nextNodes = board.nodes.map((n) =>
        n.id === selectedMacroNode.id ? { ...n, playerNote: trimmed } : n
      )
      onSaveMapBoard({ ...board, nodes: nextNodes })
    }
  }

  const fitViewportToPositions = (positions: Record<string, { x: number; y: number }>) => {
    const pts = Object.values(positions)
    if (pts.length === 0) {
      updateViewport(1, { x: 0, y: 0 })
      return
    }
    const minX = Math.min(...pts.map((p) => p.x)) - 95
    const maxX = Math.max(...pts.map((p) => p.x)) + 95
    const minY = Math.min(...pts.map((p) => p.y)) - 58
    const maxY = Math.max(...pts.map((p) => p.y)) + 58
    const spanX = Math.max(240, maxX - minX)
    const spanY = Math.max(180, maxY - minY)
    const nextZoom = Math.max(0.32, Math.min(1.05, Math.min(780 / spanX, 480 / spanY)))
    const cx = (minX + maxX) / 2
    const cy = (minY + maxY) / 2
    updateViewport(nextZoom, {
      x: Math.round((410 - cx) * nextZoom),
      y: Math.round((260 - cy) * nextZoom),
    })
  }

  const autoFittedKeyRef = useRef('')
  useEffect(() => {
    if (activeBuilding || board.nodes.length === 0) return
    const key = board.nodes.map((n) => n.id).sort().join('|')
    if (autoFittedKeyRef.current !== key) {
      autoFittedKeyRef.current = key
      fitViewportToPositions(computedPos)
    }
  }, [activeBuilding, board.nodes, computedPos])

  const handleResetLayout = () => {
    setDragPos({})
    const clearedNodes = board.nodes.map((n) => {
      const copy = { ...n }
      delete copy.pos
      return copy
    })
    const freshPos = computeDirectionalLayout(clearedNodes, board.edges, 820, 520, true)
    fitViewportToPositions(freshPos)
    onSaveMapBoard({ ...board, nodes: clearedNodes })
  }

  const enterBuilding = (bid: string) => {
    const b = board.indoors?.[bid]
    if (!b || !b.floors.length) return
    setActiveBuildingId(bid)
    const defFloor =
      b.floors.find((f) => f.rooms.some((r) => r.id === board.currentRoomId || r.status === 'current')) ??
      b.floors[0]
    setActiveFloorKey(defFloor.floor)
    updateViewport(1, { x: 0, y: 0 })
  }

  const handleSupplementSubmit = async () => {
    const text = supplementText.trim()
    if (!text || supplementing) return
    setSupplementText('')
    await onSupplementMap(text)
  }

  const handleSendQa = () => {
    const t = mapInput.trim()
    if (!t || mapLoading) return
    setMapInput('')
    onSendMapMessage(t)
  }

  const renderCanvas = (isModal: boolean) => {
    // Exact client -> SVG viewBox (820x520, preserveAspectRatio="xMidYMid meet") projection
    const clientToViewBox = (el: SVGSVGElement, cx: number, cy: number) => {
      const r = el.getBoundingClientRect()
      const scale = Math.max(0.0001, Math.min(r.width / 820, r.height / 520))
      const offX = (r.width - 820 * scale) / 2
      const offY = (r.height - 520 * scale) / 2
      return {
        x: (cx - r.left - offX) / scale,
        y: (cy - r.top - offY) / scale,
        scale,
      }
    }

    const clientToSvg = (el: SVGSVGElement, cx: number, cy: number) => {
      const vb = clientToViewBox(el, cx, cy)
      const curZ = zoomRef.current
      const curP = panRef.current
      return {
        x: (vb.x - 410 - curP.x) / curZ + 410,
        y: (vb.y - 260 - curP.y) / curZ + 260,
      }
    }

    const beginPinchIfTwoPointers = (svgEl: SVGSVGElement) => {
      if (activePointersRef.current.size < 2) return false
      const pts = Array.from(activePointersRef.current.values())
      const p1 = pts[0]
      const p2 = pts[1]
      const dist = Math.max(8, Math.hypot(p2.x - p1.x, p2.y - p1.y))
      const midVb = clientToViewBox(svgEl, (p1.x + p2.x) / 2, (p1.y + p2.y) / 2)
      const curZ = zoomRef.current
      const curP = panRef.current
      // Cancel any in-flight node drag or single-finger pan cleanly
      draggingNodeRef.current = null
      panningRef.current = null
      pinchRef.current = {
        startDist: dist,
        startZoom: curZ,
        worldMidX: (midVb.x - 410 - curP.x) / curZ + 410,
        worldMidY: (midVb.y - 260 - curP.y) / curZ + 260,
      }
      // Capture all active pointers once a real two-finger pinch begins
      for (const pid of activePointersRef.current.keys()) {
        try {
          svgEl.setPointerCapture(pid)
        } catch {
          // ignore
        }
      }
      return true
    }

    const onWheel = (ev: React.WheelEvent<SVGSVGElement>) => {
      ev.preventDefault()
      const factor = ev.deltaY < 0 ? 1.12 : 0.89
      const curZ = zoomRef.current
      const curP = panRef.current
      const nextZ = Math.max(0.25, Math.min(3.0, Number((curZ * factor).toFixed(3))))
      const vb = clientToViewBox(ev.currentTarget, ev.clientX, ev.clientY)
      const wx = (vb.x - 410 - curP.x) / curZ + 410
      const wy = (vb.y - 260 - curP.y) / curZ + 260
      updateViewport(nextZ, {
        x: vb.x - 410 - (wx - 410) * nextZ,
        y: vb.y - 260 - (wy - 260) * nextZ,
      })
    }

    const onBgPointerDown = (ev: React.PointerEvent<SVGSVGElement>) => {
      activePointersRef.current.set(ev.pointerId, { x: ev.clientX, y: ev.clientY })
      if (beginPinchIfTwoPointers(ev.currentTarget)) return
      const nodeEl = (ev.target as Element).closest?.('[data-map-node]')
      const nodeId = nodeEl?.getAttribute('data-map-node') || ''
      // On macro view, nodes manage their own pointerdown/drag/dblclick
      if (nodeEl && !activeBuilding) return
      // Do NOT call setPointerCapture on pointerdown — capturing immediately redirects
      // synthesized click/dblclick events away from child <g> room elements in Chromium/WebView.
      // Capture only once drag distance exceeds threshold in onSvgPointerMove.
      panningRef.current = {
        startX: ev.clientX,
        startY: ev.clientY,
        origX: panRef.current.x,
        origY: panRef.current.y,
        moved: false,
        tapRoomId: activeBuilding && nodeId ? nodeId : undefined,
      }
    }

    const onSvgPointerMove = (ev: React.PointerEvent<SVGSVGElement>) => {
      if (activePointersRef.current.has(ev.pointerId)) {
        activePointersRef.current.set(ev.pointerId, { x: ev.clientX, y: ev.clientY })
      }

      if (pinchRef.current && activePointersRef.current.size >= 2) {
        const pts = Array.from(activePointersRef.current.values())
        const p1 = pts[0]
        const p2 = pts[1]
        const currDist = Math.max(8, Math.hypot(p2.x - p1.x, p2.y - p1.y))
        const pinch = pinchRef.current
        const nextZ = Math.max(
          0.25,
          Math.min(3.0, Number((pinch.startZoom * (currDist / pinch.startDist)).toFixed(3)))
        )
        const midVb = clientToViewBox(ev.currentTarget, (p1.x + p2.x) / 2, (p1.y + p2.y) / 2)
        updateViewport(nextZ, {
          x: midVb.x - 410 - (pinch.worldMidX - 410) * nextZ,
          y: midVb.y - 260 - (pinch.worldMidY - 260) * nextZ,
        })
        return
      }

      const drag = draggingNodeRef.current
      if (drag && !activeBuilding) {
        if (!drag.moved) {
          const dist = Math.hypot(ev.clientX - drag.startClientX, ev.clientY - drag.startClientY)
          if (dist < 4) return
          drag.moved = true
          try {
            ev.currentTarget.setPointerCapture(ev.pointerId)
          } catch {
            // ignore
          }
        }
        const pt = clientToSvg(ev.currentTarget, ev.clientX, ev.clientY)
        const nx = Math.round(Math.max(-5000, Math.min(5000, pt.x + drag.dx)))
        const ny = Math.round(Math.max(-5000, Math.min(5000, pt.y + drag.dy)))
        const dragId = drag.id
        const nextPt = { x: nx, y: ny }
        drag.lastPos = nextPt
        setDragPos((prev) => ({ ...prev, [dragId]: nextPt }))
      } else if (panningRef.current) {
        const panState = panningRef.current
        if (!panState.moved) {
          const dist = Math.hypot(ev.clientX - panState.startX, ev.clientY - panState.startY)
          if (dist < 5) return
          panState.moved = true
          try {
            ev.currentTarget.setPointerCapture(ev.pointerId)
          } catch {
            // ignore
          }
        }
        const r = ev.currentTarget.getBoundingClientRect()
        const vbScale = Math.max(0.0001, Math.min(r.width / 820, r.height / 520))
        updateViewport(zoomRef.current, {
          x: panState.origX + (ev.clientX - panState.startX) / vbScale,
          y: panState.origY + (ev.clientY - panState.startY) / vbScale,
        })
      }
    }

    const onSvgPointerUp = (ev: React.PointerEvent<SVGSVGElement>) => {
      activePointersRef.current.delete(ev.pointerId)
      try {
        if (ev.currentTarget.hasPointerCapture(ev.pointerId)) {
          ev.currentTarget.releasePointerCapture(ev.pointerId)
        }
      } catch {
        // ignore
      }

      if (pinchRef.current) {
        if (activePointersRef.current.size < 2) {
          pinchRef.current = null
          // Smoothly continue panning with the remaining finger without jumping
          const remaining = Array.from(activePointersRef.current.values())[0]
          if (remaining) {
            panningRef.current = {
              startX: remaining.x,
              startY: remaining.y,
              origX: panRef.current.x,
              origY: panRef.current.y,
              moved: true,
            }
          } else {
            panningRef.current = null
          }
        }
        return
      }

      const drag = draggingNodeRef.current
      if (drag) {
        draggingNodeRef.current = null
        if (drag.moved && drag.lastPos) {
          const finalPos = drag.lastPos
          const targetId = drag.id
          const nextNodes = board.nodes.map((n) =>
            n.id === targetId ? { ...n, pos: finalPos } : n
          )
          onSaveMapBoard({ ...board, nodes: nextNodes })
        }
      }
      if (panningRef.current && activePointersRef.current.size === 0) {
        const tapRoomId = !panningRef.current.moved ? panningRef.current.tapRoomId : undefined
        panningRef.current = null
        if (tapRoomId) {
          setSelectedId(tapRoomId)
        }
      }
    }

    const stepZoomBy = (factor: number) => {
      const curZ = zoomRef.current
      const curP = panRef.current
      const nextZ = Math.max(0.25, Math.min(3.0, Number((curZ * factor).toFixed(3))))
      // Scale pan proportionally around viewport center (410, 260)
      const ratio = nextZ / curZ
      updateViewport(nextZ, {
        x: curP.x * ratio,
        y: curP.y * ratio,
      })
    }

    // Empty state
    if (!activeBuilding && board.nodes.length === 0) {
      return (
        <div className={`map-sketch-stage map-sketch-empty ${isModal ? 'modal' : ''}`}>
          <Compass size={26} style={{ opacity: 0.45 }} />
          <p>尚未绘制勘察地图</p>
          <span>
            进入场景或移动后 KP 会自动增量绘制；对老存档或遗漏区域，可在下方输入一句定向要求（例如“画出目前到访过的城镇地点与相对方位”）补充生成。
          </span>
        </div>
      )
    }

    // Build indoor geometry if inside a building
    let indoorLayout: {
      offX: number
      offY: number
      totalW: number
      totalH: number
      gap: number
      roomRect: Record<string, { x: number; y: number; w: number; h: number }>
    } | null = null

    if (activeBuilding && activeFloor && activeFloor.rooms.length > 0) {
      const gap = 20
      const maxCol = Math.max(1, ...activeFloor.rooms.map((r) => (r.col ?? 0) + Math.max(1, r.w ?? 1)))
      const maxRow = Math.max(1, ...activeFloor.rooms.map((r) => (r.row ?? 0) + Math.max(1, r.h ?? 1)))
      const cellW = Math.min(198, Math.floor((736 - (maxCol - 1) * gap) / maxCol))
      const cellH = Math.min(122, Math.floor((436 - (maxRow - 1) * gap) / maxRow))
      const totalW = maxCol * cellW + (maxCol - 1) * gap
      const totalH = maxRow * cellH + (maxRow - 1) * gap
      const offX = (820 - totalW) / 2
      const offY = (520 - totalH) / 2
      const roomRect: Record<string, { x: number; y: number; w: number; h: number }> = {}
      activeFloor.rooms.forEach((r) => {
        const col = r.col ?? 0
        const row = r.row ?? 0
        const rw = Math.max(1, r.w ?? 1)
        const rh = Math.max(1, r.h ?? 1)
        roomRect[r.id] = {
          x: offX + col * (cellW + gap),
          y: offY + row * (cellH + gap),
          w: rw * cellW + (rw - 1) * gap,
          h: rh * cellH + (rh - 1) * gap,
        }
      })
      indoorLayout = { offX, offY, totalW, totalH, gap, roomRect }
    }

    const transformStr = `translate(${410 + pan.x}, ${260 + pan.y}) scale(${zoom}) translate(-410, -260)`

    const gridStep = Math.max(10, Math.round(18 * zoom))
    const bgStyle = {
      backgroundSize: `${gridStep}px ${gridStep}px`,
      backgroundPosition: `${Math.round(pan.x)}px ${Math.round(pan.y)}px`,
    }

    return (
      <div className={`map-sketch-stage ${isModal ? 'modal' : ''}`} style={bgStyle}>
        <svg
          viewBox="0 0 820 520"
          className="map-sketch-svg"
          onWheel={onWheel}
          onPointerDown={onBgPointerDown}
          onPointerMove={onSvgPointerMove}
          onPointerUp={onSvgPointerUp}
          onPointerCancel={onSvgPointerUp}
        >
          <g transform={transformStr}>
            {!activeBuilding ? (
              <>
                {/* Macro Edges */}
                {board.edges.map((e, idx) => {
                  const a = effectivePos[e.from]
                  const b = effectivePos[e.to]
                  if (!a || !b) return null
                  const mx = (a.x + b.x) / 2
                  const my = (a.y + b.y) / 2
                  const dirText = DIR_ZH[e.direction] ? `${e.direction}` : e.direction
                  const shortLbl = e.label ? `${dirText} · ${e.label}` : dirText
                  const pillW = Math.max(58, shortLbl.length * 8.5 + 16)
                  const isLocked = e.kind === 'locked'
                  const isDashed = e.kind === 'trail' || e.kind === 'locked' || e.kind === 'water'
                  return (
                    <g key={e.id}>
                      <path
                        d={roughLinePath(a.x, a.y, b.x, b.y, idx + 3)}
                        fill="none"
                        stroke={isLocked ? 'var(--warn)' : 'var(--text-muted)'}
                        strokeWidth={e.kind === 'road' ? 2.1 : 1.5}
                        strokeOpacity={e.kind === 'road' ? 0.78 : 0.62}
                        strokeDasharray={isDashed ? (isLocked ? '5 4' : '6 5') : undefined}
                      />
                      <rect
                        x={mx - pillW / 2}
                        y={my - 10}
                        width={pillW}
                        height={20}
                        rx={3}
                        fill="var(--bg-surface)"
                        stroke="var(--border-default)"
                        strokeWidth={1}
                      />
                      <text
                        x={mx}
                        y={my + 4}
                        textAnchor="middle"
                        fontSize={11.5}
                        fill={isLocked ? 'var(--warn)' : 'var(--text-secondary)'}
                      >
                        {shortLbl}
                      </text>
                    </g>
                  )
                })}

                {/* Macro Nodes (Vintage Hand-Drawn Sketch Style — NO AI clue counts!) */}
                {board.nodes.map((n, idx) => {
                  const p = effectivePos[n.id]
                  if (!p) return null
                  const isSel = n.id === selectedId
                  const isCurr = n.status === 'current' || n.id === board.currentLocationId
                  const isHeard = n.status === 'heard'
                  const isLocked = n.status === 'locked'
                  const indoorB = board.indoors?.[n.id]
                  const floorCount = indoorB?.floors?.length ?? 0
                  const hasNote = Boolean(n.playerNote?.trim())
                  const w = 140
                  const h = floorCount > 0 ? 58 : 48
                  const x = p.x - w / 2
                  const y = p.y - h / 2
                  const strokeCol = isSel
                    ? 'var(--accent)'
                    : isCurr
                      ? 'var(--danger)'
                      : isLocked
                        ? 'var(--warn)'
                        : 'var(--text-primary)'

                  return (
                    <g
                      key={n.id}
                      data-map-node={n.id}
                      style={{ cursor: 'grab' }}
                      onPointerDown={(ev) => {
                        ev.stopPropagation()
                        const svgEl = ev.currentTarget.ownerSVGElement
                        if (!svgEl) return
                        activePointersRef.current.set(ev.pointerId, { x: ev.clientX, y: ev.clientY })
                        if (beginPinchIfTwoPointers(svgEl)) return
                        setSelectedId(n.id)
                        const pt = clientToSvg(svgEl, ev.clientX, ev.clientY)
                        draggingNodeRef.current = {
                          id: n.id,
                          dx: p.x - pt.x,
                          dy: p.y - pt.y,
                          startClientX: ev.clientX,
                          startClientY: ev.clientY,
                          moved: false,
                        }
                      }}
                      onDoubleClick={(ev) => {
                        ev.stopPropagation()
                        if (floorCount > 0) enterBuilding(n.id)
                      }}
                    >
                      <rect
                        x={x}
                        y={y}
                        width={w}
                        height={h}
                        fill="var(--bg-surface)"
                        fillOpacity={isHeard ? 0.72 : 0.96}
                      />
                      <path
                        d={roughRectPath(x, y, w, h, idx + 1)}
                        fill="none"
                        stroke={strokeCol}
                        strokeWidth={isSel ? 2.2 : 1.45}
                        strokeDasharray={isHeard ? '6 4' : undefined}
                      />
                      <text
                        x={p.x}
                        y={y + (floorCount > 0 ? 24 : 23)}
                        textAnchor="middle"
                        fontSize={13}
                        fontWeight={600}
                        fill={isHeard ? 'var(--text-muted)' : 'var(--text-primary)'}
                      >
                        {n.name.length > 9 ? `${n.name.slice(0, 8)}…` : n.name}
                      </text>
                      <text
                        x={p.x}
                        y={y + (floorCount > 0 ? 44 : 40)}
                        textAnchor="middle"
                        fontSize={11.5}
                        fill={floorCount > 0 ? 'var(--accent)' : 'var(--text-muted)'}
                      >
                        {floorCount > 0
                          ? `⊞ 室内 ${floorCount} 层 · 双击进入`
                          : hasNote
                            ? `${statusMeta(n.status).label} · 有笔记`
                            : statusMeta(n.status).label}
                      </text>
                      {isCurr && (
                        <>
                          <circle
                            cx={x + w - 10}
                            cy={y + 10}
                            r={6}
                            fill="var(--danger)"
                            className="map-pulse-ring"
                          />
                          <circle cx={x + w - 10} cy={y + 10} r={4.5} fill="var(--danger)" />
                        </>
                      )}
                    </g>
                  )
                })}
              </>
            ) : (
              indoorLayout &&
              activeFloor && (
                <>
                  {/* Outer Architectural Sketch Wall */}
                  <rect
                    x={indoorLayout.offX - 18}
                    y={indoorLayout.offY - 18}
                    width={indoorLayout.totalW + 36}
                    height={indoorLayout.totalH + 36}
                    fill="none"
                    stroke="var(--border-strong)"
                    strokeWidth={2.2}
                    strokeDasharray={activeFloor.floor.toUpperCase().startsWith('B') ? '8 6' : undefined}
                  />

                  {/* Rooms */}
                  {activeFloor.rooms.map((r, idx) => {
                    const b = indoorLayout!.roomRect[r.id]
                    if (!b) return null
                    const isSel = r.id === selectedId
                    const isCurr = r.status === 'current' || r.id === board.currentRoomId
                    const isHeard = r.status === 'heard'
                    const isLocked = r.status === 'locked'
                    const hasNote = Boolean(r.playerNote?.trim())
                    const strokeCol = isSel
                      ? 'var(--accent)'
                      : isCurr
                        ? 'var(--danger)'
                        : isLocked
                          ? 'var(--warn)'
                          : 'var(--text-primary)'
                    return (
                      <g
                        key={r.id}
                        data-map-node={r.id}
                        style={{ cursor: 'pointer' }}
                        onClick={(ev) => {
                          ev.stopPropagation()
                          setSelectedId(r.id)
                        }}
                      >
                        <rect
                          x={b.x}
                          y={b.y}
                          width={b.w}
                          height={b.h}
                          fill="var(--bg-surface)"
                          fillOpacity={isHeard ? 0.68 : 0.96}
                        />
                        <path
                          d={roughRectPath(b.x, b.y, b.w, b.h, idx + 11)}
                          fill="none"
                          stroke={strokeCol}
                          strokeWidth={isSel ? 2.3 : 1.55}
                          strokeDasharray={isHeard ? '7 5' : undefined}
                        />
                        <text
                          x={b.x + b.w / 2}
                          y={b.y + b.h / 2 - 4}
                          textAnchor="middle"
                          fontSize={13.5}
                          fontWeight={600}
                          fill={isHeard ? 'var(--text-muted)' : 'var(--text-primary)'}
                        >
                          {r.name}
                        </text>
                        <text
                          x={b.x + b.w / 2}
                          y={b.y + b.h / 2 + 17}
                          textAnchor="middle"
                          fontSize={11.5}
                          fill={statusMeta(r.status).colorVar}
                        >
                          {isCurr
                            ? '● 当前位置'
                            : hasNote
                              ? `${statusMeta(r.status).label} · 有笔记`
                              : statusMeta(r.status).label}
                        </text>
                      </g>
                    )
                  })}

                  {/* Doors & Stairs */}
                  {activeFloor.doors.map((d) => {
                    const a = indoorLayout!.roomRect[d.from]
                    const b = indoorLayout!.roomRect[d.to]
                    if (!a || !b) return null
                    const gap = indoorLayout!.gap
                    let mx = (a.x + a.w / 2 + b.x + b.w / 2) / 2
                    let my = (a.y + a.h / 2 + b.y + b.h / 2) / 2
                    if (Math.abs(a.x + a.w - b.x) < 42) {
                      mx = a.x + a.w + gap / 2
                      my = (Math.max(a.y, b.y) + Math.min(a.y + a.h, b.y + b.h)) / 2
                    } else if (Math.abs(b.x + b.w - a.x) < 42) {
                      mx = b.x + b.w + gap / 2
                      my = (Math.max(a.y, b.y) + Math.min(a.y + a.h, b.y + b.h)) / 2
                    } else if (Math.abs(a.y + a.h - b.y) < 42) {
                      my = a.y + a.h + gap / 2
                      mx = (Math.max(a.x, b.x) + Math.min(a.x + a.w, b.x + b.w)) / 2
                    } else if (Math.abs(b.y + b.h - a.y) < 42) {
                      my = b.y + b.h + gap / 2
                      mx = (Math.max(a.x, b.x) + Math.min(a.x + a.w, b.x + b.w)) / 2
                    }
                    const textLbl =
                      d.label ||
                      (d.kind === 'locked' ? '上锁' : d.kind === 'stairs' ? '楼梯' : '通道')
                    const shown = d.kind === 'locked' ? `🔒 ${textLbl}` : textLbl
                    const pillW = Math.max(50, shown.length * 10.5 + 14)
                    return (
                      <g key={d.id}>
                        <rect
                          x={mx - pillW / 2}
                          y={my - 11}
                          width={pillW}
                          height={22}
                          rx={4}
                          fill="var(--bg-canvas)"
                          stroke={d.kind === 'locked' ? 'var(--warn)' : 'var(--accent)'}
                          strokeWidth={1.3}
                        />
                        <text
                          x={mx}
                          y={my + 4}
                          textAnchor="middle"
                          fontSize={11.5}
                          fontWeight={500}
                          fill={d.kind === 'locked' ? 'var(--warn)' : 'var(--text-primary)'}
                        >
                          {shown}
                        </text>
                      </g>
                    )
                  })}
                </>
              )
            )}
          </g>
        </svg>

        {/* Compass Rose */}
        <div className="map-compass-badge" aria-hidden="true">
          <div className="map-compass-n">N</div>
          <div className="map-compass-mid">
            <span>W</span>
            <span>✦</span>
            <span>E</span>
          </div>
          <div className="map-compass-s">S</div>
        </div>

        {/* Zoom Controls & Fit Viewport Pill */}
        <div className="map-zoom-controls">
          <button
            type="button"
            className="map-zoom-step-btn"
            onClick={() => stepZoomBy(0.82)}
            title="缩小地图"
            aria-label="缩小地图"
          >
            −
          </button>
          <button
            type="button"
            className="map-zoom-reset"
            onClick={() => {
              if (!activeBuilding) {
                fitViewportToPositions(effectivePos)
              } else {
                updateViewport(1, { x: 0, y: 0 })
              }
            }}
            title="缩放居中以完整显示全部地点（支持双指捏合缩放 · 单指拖动平移）"
          >
            {Math.round(zoom * 100)}% · 适配
          </button>
          <button
            type="button"
            className="map-zoom-step-btn"
            onClick={() => stepZoomBy(1.22)}
            title="放大地图"
            aria-label="放大地图"
          >
            +
          </button>
        </div>
      </div>
    )
  }

  const renderInspector = () => {
    const item = selectedRoom ?? selectedMacroNode
    if (!item) return null
    const st = statusMeta(item.status)
    const indoorForSelected =
      selectedMacroNode && board.indoors?.[selectedMacroNode.id]
        ? board.indoors[selectedMacroNode.id]
        : null

    const routes: string[] = selectedMacroNode
      ? board.edges
          .filter((e) => e.from === selectedMacroNode.id || e.to === selectedMacroNode.id)
          .map((e) => {
            const isOut = e.from === selectedMacroNode.id
            const other = board.nodes.find((n) => n.id === (isOut ? e.to : e.from))
            const dirStr = DIR_ZH[e.direction] || e.direction
            const prefix = isOut ? `向${dirStr}` : `${dirStr}侧来路`
            return `${prefix} → ${other?.name ?? (isOut ? e.to : e.from)}${e.label ? `（${e.label}）` : ''}`
          })
      : activeFloor && selectedRoom
        ? activeFloor.doors
            .filter((d) => d.from === selectedRoom.id || d.to === selectedRoom.id)
            .map((d) => {
              const other = activeFloor.rooms.find(
                (r) => r.id === (d.from === selectedRoom.id ? d.to : d.from)
              )
              return `${d.kind === 'locked' ? '🔒 ' : ''}${d.label || '通道'} ↔ ${other?.name ?? ''}`
            })
        : []

    return (
      <div className="map-inspector-card">
        <div className="map-inspector-head">
          <div className="map-inspector-title-row">
            {item.status === 'current' ? (
              <MapPin size={13} style={{ color: 'var(--danger)', flexShrink: 0 }} />
            ) : item.status === 'locked' ? (
              <Lock size={13} style={{ color: 'var(--warn)', flexShrink: 0 }} />
            ) : (
              <Compass size={13} style={{ color: 'var(--text-muted)', flexShrink: 0 }} />
            )}
            <strong>{item.name}</strong>
          </div>
          <span className={`map-status-pill ${st.toneClass}`}>{st.label}</span>
        </div>

        {item.summary && <p className="map-inspector-summary">{item.summary}</p>}

        {indoorForSelected && indoorForSelected.floors.length > 0 && (
          <button
            type="button"
            className="map-drill-btn"
            onClick={() => enterBuilding(indoorForSelected.buildingId)}
          >
            <Layers size={12} />
            <span>
              进入室内楼层平面（{indoorForSelected.floors.map((f) => f.floor).join(' / ')}）
            </span>
            <ChevronRight size={12} />
          </button>
        )}

        {routes.length > 0 && (
          <div className="map-inspector-routes">
            {routes.map((rt, i) => (
              <span key={i} className="map-route-chip">
                {rt}
              </span>
            ))}
          </div>
        )}

        {/* 100% Player-owned personal note (AI NEVER writes or overwrites this) */}
        <div className="map-player-note-box">
          <span className="map-player-note-label">我的勘察备注</span>
          {editingNote ? (
            <input
              className="field-input map-player-note-input"
              autoFocus
              value={noteDraft}
              placeholder="记录你自己的推断、疑问或待办…"
              onChange={(e) => setNoteDraft(e.target.value)}
              onBlur={() => handleSavePlayerNote(noteDraft)}
              onKeyDown={(e) => {
                if (e.key === 'Enter' && !e.nativeEvent.isComposing) {
                  e.preventDefault()
                  handleSavePlayerNote(noteDraft)
                } else if (e.key === 'Escape') {
                  setEditingNote(false)
                }
              }}
            />
          ) : (
            <button
              type="button"
              className={`map-player-note-display ${item.playerNote ? '' : 'empty'}`}
              onClick={() => setEditingNote(true)}
            >
              {item.playerNote || '点击添加我的个人备注…'}
            </button>
          )}
        </div>
      </div>
    )
  }

  const renderToolbar = (isModal: boolean) => (
    <div className="map-board-toolbar">
      <div className="map-breadcrumb">
        <button
          type="button"
          className={`map-crumb-btn ${!activeBuilding ? 'active' : ''}`}
          onClick={() => {
            setActiveBuildingId(null)
            setActiveFloorKey('')
            updateViewport(1, { x: 0, y: 0 })
          }}
        >
          区域总览
        </button>
        {activeBuilding && (
          <>
            <ChevronRight size={12} className="map-crumb-sep" />
            <span className="map-crumb-building">{activeBuilding.buildingName}</span>
            <div className="map-floor-strip">
              {activeBuilding.floors.map((fl) => (
                <button
                  key={fl.floor}
                  type="button"
                  className={`map-floor-chip ${activeFloor?.floor === fl.floor ? 'active' : ''}`}
                  onClick={() => {
                    setActiveFloorKey(fl.floor)
                    updateViewport(1, { x: 0, y: 0 })
                  }}
                >
                  {fl.floor}
                </button>
              ))}
            </div>
          </>
        )}
      </div>

      <div className="map-toolbar-actions">
        {!activeBuilding && board.nodes.length > 0 && (
          <button
            type="button"
            className="map-tool-btn"
            onClick={handleResetLayout}
            title="按八方位自动重新整理布局"
          >
            <RotateCcw size={12} />
            <span>重排</span>
          </button>
        )}
        <button
          type="button"
          className="map-tool-btn"
          onClick={() => setFullscreenOpen(!isModal)}
          title={isModal ? '收起大地图' : '展开全屏大地图'}
        >
          {isModal ? <Minimize2 size={12} /> : <Maximize2 size={12} />}
          <span>{isModal ? '收起' : '展开'}</span>
        </button>
      </div>
    </div>
  )

  return (
    <div className="map-board-root">
      {renderToolbar(false)}

      {/* Main Vintage Hand-Drawn Map Canvas */}
      {renderCanvas(false)}

      {/* Selected Node / Room Inspector */}
      {renderInspector()}

      {/* Targeted Supplement Bar (NO 1-click full generate!) */}
      <div className="map-supplement-bar">
        <input
          className="field-input map-supplement-input"
          placeholder={
            liveMode
              ? '定向补充地图（如：补全老宅二楼房间 / 标出码头东侧路径）…'
              : '开启真实对局后支持按指令定向补充地图'
          }
          value={supplementText}
          disabled={!liveMode || supplementing}
          onChange={(e) => setSupplementText(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && !e.nativeEvent.isComposing) {
              e.preventDefault()
              void handleSupplementSubmit()
            }
          }}
        />
        <button
          type="button"
          className="map-supplement-btn"
          disabled={!liveMode || supplementing || !supplementText.trim()}
          onClick={() => void handleSupplementSubmit()}
          title="仅按你填写的范围，对照已公开剧情静默增量补充（保留手动拖拽位置与个人备注）"
        >
          {supplementing ? <Loader2 size={12} className="spin" /> : <Sparkles size={12} />}
          <span>{supplementing ? '补充中…' : '补充生成'}</span>
        </button>
      </div>

      {/* Collapsible Legacy Map Q&A Drawer */}
      <div className={`map-qa-drawer ${qaOpen ? 'open' : ''}`}>
        <button
          type="button"
          className="map-qa-toggle"
          onClick={() => setQaOpen((v) => !v)}
        >
          <MessageSquare size={12} />
          <span>向 KP 核对空间 / 方位细节</span>
          {mapChat.length > 0 && <span className="map-qa-count">{mapChat.length}</span>}
          <span style={{ marginLeft: 'auto', display: 'inline-flex' }}>
            {qaOpen ? <ChevronDown size={13} /> : <ChevronRight size={13} />}
          </span>
        </button>

        {qaOpen && (
          <div className="map-qa-body">
            {mapChat.length > 0 && (
              <div className="map-qa-clear-row">
                <span className="map-chat-hint">仅基于已探索公开记录 · 不入主对话流</span>
                <button
                  type="button"
                  className="icon-btn"
                  style={{ width: 22, height: 22 }}
                  onClick={onClearMapChat}
                  title="清空核对记录"
                >
                  <Trash2 size={12} />
                </button>
              </div>
            )}
            <div className="map-qa-messages">
              {mapChat.length === 0 && !streamingMapMsg && !mapLoading ? (
                <div className="map-qa-empty">
                  对某个角落的距离、朝向或路线拿不准时，可以直接在这里向 KP 确认（不消耗主剧情轮次）。
                </div>
              ) : (
                <>
                  {mapChat.map((m) => (
                    <div key={m.id} className={`map-msg ${m.role}`}>
                      <div className="map-msg-head">
                        <span>{m.role === 'user' ? '你' : 'KP · 空间核对'}</span>
                        <span>{m.timestamp}</span>
                      </div>
                      <div className="map-msg-body">{m.content}</div>
                    </div>
                  ))}
                  {streamingMapMsg && (
                    <div className="map-msg kp">
                      <div className="map-msg-head">
                        <span>KP · 空间核对</span>
                        <span>整理中…</span>
                      </div>
                      <div className="map-msg-body">{streamingMapMsg.text}</div>
                    </div>
                  )}
                  {mapLoading && !streamingMapMsg && (
                    <div className="map-msg kp">
                      <div className="map-msg-body" style={{ color: 'var(--text-muted)' }}>
                        正在核对已公开的空间记录…
                      </div>
                    </div>
                  )}
                  <div ref={qaEndRef} />
                </>
              )}
            </div>
            <div className="map-qa-composer">
              <input
                className="field-input"
                placeholder="问 KP 某处方位或路线…"
                value={mapInput}
                disabled={mapLoading}
                onChange={(e) => setMapInput(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' && !e.nativeEvent.isComposing) {
                    e.preventDefault()
                    handleSendQa()
                  }
                }}
              />
              <button
                type="button"
                className="map-send-btn"
                disabled={!mapInput.trim() || mapLoading}
                onClick={handleSendQa}
                title="发送空间核对问题"
              >
                <Send size={13} />
              </button>
            </div>
          </div>
        )}
      </div>

      {/* Fullscreen Wide Map Modal */}
      {fullscreenOpen && (
        <div className="modal-backdrop" onClick={() => setFullscreenOpen(false)}>
          <div
            className="modal-card map-fullscreen-modal animate-entry"
            onClick={(e) => e.stopPropagation()}
            role="dialog"
            aria-modal="true"
          >
            {renderToolbar(true)}
            <div className="map-fullscreen-body">
              <div className="map-fullscreen-canvas">{renderCanvas(true)}</div>
              <div className="map-fullscreen-side">
                {renderInspector()}
                <div className="map-supplement-bar" style={{ padding: 0, border: 'none' }}>
                  <input
                    className="field-input map-supplement-input"
                    placeholder="输入定向补充说明…"
                    value={supplementText}
                    disabled={!liveMode || supplementing}
                    onChange={(e) => setSupplementText(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter' && !e.nativeEvent.isComposing) {
                        e.preventDefault()
                        void handleSupplementSubmit()
                      }
                    }}
                  />
                  <button
                    type="button"
                    className="map-supplement-btn"
                    disabled={!liveMode || supplementing || !supplementText.trim()}
                    onClick={() => void handleSupplementSubmit()}
                  >
                    {supplementing ? <Loader2 size={12} className="spin" /> : <Sparkles size={12} />}
                    <span>{supplementing ? '补充中' : '补充'}</span>
                  </button>
                </div>
                <div className="map-legend-box">
                  <span>
                    <i className="dot current" />
                    当前所在
                  </span>
                  <span>
                    <i className="dot visited" />
                    已到访
                  </span>
                  <span>
                    <i className="dot heard" />
                    仅听闻（虚线迷雾）
                  </span>
                  <span>
                    <i className="dot locked" />
                    封锁 / 上锁
                  </span>
                </div>
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
