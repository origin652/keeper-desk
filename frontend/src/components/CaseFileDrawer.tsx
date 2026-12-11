import { useEffect, useMemo, useRef, useState } from 'react'
import {
  X,
  FileSpreadsheet,
  FolderOpen,
  Upload,
  Download,
  Link2,
  Check,
  Newspaper,
  FileText,
  Table2,
  Map as MapIcon,
  ExternalLink,
  BookMarked,
  Trash2,
  Plus,
  Compass,
  Maximize2,
  Briefcase,
  MapPin,
  ChevronDown,
  ChevronRight,
  Users,
  Lock,
  Share2,
  RefreshCw,
  BookOpen,
  Search,
  Sparkles,
  Flame,
  Pencil,
  MessageSquare,
} from 'lucide-react'
import type {
  CampaignSummary,
  CharacterBoard,
  HandoutCategory,
  HandoutItem,
  InvestigatorSheet,
  MapBoard,
  MapChatMessage,
  PlayerNote,
  RulesetKbItem,
  RulesetManifest,
  StashedItem,
  TeammateRecommendation,
  TeammateRelationship,
  VirtualTeammate,
} from '../types/trpg'
import { api } from '../services/api'
import { relayTransport } from '../services/relayTransport'
import { evalRulesetWhen } from '../utils/rulesetEval'
import { MarkdownContent } from './MarkdownContent'
import { CharacterBoardView } from './CharacterBoardView'
import { MapBoardView } from './MapBoardView'

export type AuxTabKey = 'handouts' | 'notes' | 'characters' | 'map' | 'sheet' | 'ruleset'

interface CaseFileDrawerProps {
  open: boolean
  activeTab: AuxTabKey
  selectedHandoutId: string | null
  handouts: HandoutItem[]
  selectedHandoutIdsForSend: string[]
  notes: PlayerNote[]
  selectedNoteIds: string[]
  characterBoard: CharacterBoard
  characterRefreshing?: boolean
  handoutRefreshing?: boolean
  liveMode?: boolean
  campaignId?: string
  campaignStatus?: CampaignSummary['status']
  tutorialMode?: boolean
  tutorialTrackId?: string
  rulesetManifest?: RulesetManifest | null
  mapBoard: MapBoard
  mapSupplementing?: boolean
  mapChat: MapChatMessage[]
  streamingMapMsg: { id: string; text: string } | null
  mapLoading: boolean
  investigator: InvestigatorSheet
  teammates?: VirtualTeammate[]
  allowTeammates?: boolean
  teammateSlots?: number
  teammateRecommendation?: TeammateRecommendation | null
  teammateBusy?: boolean
  availableGuestCampaigns?: CampaignSummary[]
  onAutoGenerateTeammate?: (opts?: { relationship?: TeammateRelationship; entryHook?: string }) => Promise<void> | void
  onLinkExistingTeammate?: (
    sourceCampaignId: string,
    opts?: { relationship?: TeammateRelationship; entryHook?: string }
  ) => Promise<void> | void
  onImportExcelTeammate?: (
    file: File,
    opts?: { relationship?: TeammateRelationship; entryHook?: string }
  ) => Promise<void> | void
  onUpdateTeammate?: (
    teammateId: string,
    patch: Partial<{
      name: string
      occupation: string
      age: number
      personality: string
      background: string
      relationship: TeammateRelationship
      entryHook: string
      rulesetIdentity: Record<string, string>
      gear: string[]
      skills: Array<{ name: string; value: number }>
    }>
  ) => Promise<void> | void
  onDeleteTeammate?: (teammateId: string) => Promise<void> | void
  onAskTeammate?: (teammateId: string, question?: string) => Promise<void> | void
  onOpenTeammateOoc?: () => void
  onPrefillDispatchTeammate?: (teammateName: string) => void
  onClose: () => void
  onTabChange: (tab: AuxTabKey) => void
  onSelectHandout: (id: string) => void
  onToggleHandoutForSend: (id: string) => void
  onClearSelectedHandouts: () => void
  onFocusComposerWithHandouts: () => void
  onToggleHandoutPossession: (id: string, next: 'held' | 'returned') => void
  onOpenLocalFile: (relativePath: string) => void
  onDownloadExcel?: () => void
  onImportExcel: (file: File) => void
  onOpenLinkInvestigator: () => void
  onAddFreeNote: (text: string) => void
  onUpdateNoteComment: (noteId: string, comment: string) => void
  onDeleteNote: (noteId: string) => void
  onToggleNoteSelect: (noteId: string) => void
  onClearSelectedNotes: () => void
  onFocusComposerWithNotes: () => void
  onSendMapMessage: (text: string) => void
  onClearMapChat: () => void
  onSaveMapBoard: (board: MapBoard) => void
  onSupplementMap: (instruction: string) => Promise<void> | void
  onUpdateInventory: (gear: string[], stashedGear: StashedItem[]) => void
  onRequestInventoryTransfer: (
    direction: 'stash' | 'retrieve',
    items: string[],
    location?: string
  ) => void
  inventoryTransferLocked?: boolean
  inventoryTransferLockReason?: string
  onUpdateCharacterNote: (charId: string, note: string) => void
  onRefreshCharacterBoard?: () => void
  onRefreshHandouts?: (hint?: string) => void
  onUpdateRulesetSection?: (sectionId: string, value: unknown) => Promise<void> | void
  onCastAbility?: (ability: {
    name: string
    cost: number
    useHpFallback?: boolean
    sectionId?: string
    components?: string
    effect?: string
  }) => Promise<void> | void
  onLockSlotSwap?: (sectionId: string) => Promise<void> | void
  onOpenModularComposer?: () => void
}

function formatHandoutParagraphs(paragraphs: string[] | undefined): string {
  return (paragraphs ?? [])
    .map((p) => {
      const normalized = String(p ?? '')
        .replace(/\\r\\n/g, '\n')
        .replace(/\\n/g, '\n')
        .replace(/\\t/g, '  ')
      // Preserve intentional single line breaks (e.g. business cards, poems, addresses)
      return normalized.replace(/([^\n])\n(?!\n|[-*>] |\d+\. |\|)/g, '$1  \n')
    })
    .join('\n\n')
}

function normalizeSvgMarkup(raw: string): string {
  return raw.replace(/<svg\b([^>]*)>/i, (full, attrs: string) => {
    if (/viewBox\s*=/i.test(attrs)) return full
    const wm = attrs.match(/\bwidth\s*=\s*["'](\d+(?:\.\d+)?)(?:px)?["']/i)
    const hm = attrs.match(/\bheight\s*=\s*["'](\d+(?:\.\d+)?)(?:px)?["']/i)
    if (wm && hm) {
      return `<svg${attrs} viewBox="0 0 ${wm[1]} ${hm[1]}">`
    }
    return full
  })
}

function SignalStationSvg() {
  return (
    <div
      className="archival-paper"
      style={{ borderRadius: 'var(--radius-md)', padding: 16 }}
    >
      <div
        style={{
          fontFamily: 'var(--font-serif)',
          fontSize: 13,
          fontWeight: 700,
          marginBottom: 8,
          display: 'flex',
          justifyContent: 'space-between',
          borderBottom: '1px solid var(--paper-rule)',
          paddingBottom: 6,
        }}
      >
        <span>南堤旧气象信号台 · 平面测绘草图</span>
        <span style={{ fontSize: 11, color: 'var(--paper-muted)' }}>比例 1:200 · 北 ↑</span>
      </div>
      <svg
        viewBox="0 0 440 272"
        style={{ width: '100%', height: 'auto', display: 'block' }}
        role="img"
        aria-label="旧气象信号台与地下蓄水井平面草图"
      >
        <defs>
          <pattern id="grid" width="20" height="20" patternUnits="userSpaceOnUse">
            <path
              d="M 20 0 L 0 0 0 20"
              fill="none"
              stroke="rgba(30,27,22,0.08)"
              strokeWidth="0.7"
            />
          </pattern>
        </defs>
        <rect width="440" height="272" fill="url(#grid)" />

        {/* Riverbank shoreline */}
        <path
          d="M 0 226 Q 120 206, 240 222 T 440 210 L 440 272 L 0 272 Z"
          fill="rgba(48, 76, 86, 0.14)"
          stroke="rgba(48, 76, 86, 0.45)"
          strokeWidth="1.2"
          strokeDasharray="4 3"
        />
        <text x="292" y="252" fontSize="11" fill="#3a4c52" fontFamily="serif">
          辽河口南滩（退潮暗渠）
        </text>

        {/* Main Signal Station */}
        <rect
          x="22"
          y="34"
          width="176"
          height="116"
          fill="rgba(255,255,255,0.38)"
          stroke="#1e1b16"
          strokeWidth="1.8"
        />
        <line x1="110" y1="34" x2="110" y2="150" stroke="#1e1b16" strokeWidth="1.2" />
        <text x="66" y="74" textAnchor="middle" fontSize="11.5" fill="#1e1b16" fontFamily="serif" fontWeight="600">
          一层值班室
        </text>
        <text x="66" y="94" textAnchor="middle" fontSize="9.5" fill="#5b5244" fontFamily="serif">
          气压计 / 铁炉
        </text>
        <text x="154" y="74" textAnchor="middle" fontSize="11.5" fill="#1e1b16" fontFamily="serif" fontWeight="600">
          楼梯与壁橱
        </text>
        <text x="154" y="94" textAnchor="middle" fontSize="9.5" fill="#5b5244" fontFamily="serif">
          通二楼风球台
        </text>

        {/* Back door & path */}
        <rect x="195" y="106" width="6" height="24" fill="#8c2d25" />
        <text x="206" y="140" fontSize="9.5" fill="#8c2d25" fontFamily="serif">
          后院木门（插销）
        </text>

        {/* Courtyard & Sealed Cistern */}
        <rect
          x="198"
          y="42"
          width="216"
          height="136"
          fill="none"
          stroke="#1e1b16"
          strokeWidth="1.2"
          strokeDasharray="5 3"
        />
        <circle
          cx="342"
          cy="112"
          r="30"
          fill="rgba(140, 45, 37, 0.12)"
          stroke="#8c2d25"
          strokeWidth="1.8"
        />
        <circle
          cx="342"
          cy="112"
          r="21"
          fill="none"
          stroke="#8c2d25"
          strokeWidth="1"
          strokeDasharray="3 2"
        />
        <text
          x="342"
          y="109"
          textAnchor="middle"
          fontSize="10.5"
          fill="#8c2d25"
          fontFamily="serif"
          fontWeight="700"
        >
          地下蓄水井
        </text>
        <text
          x="342"
          y="123"
          textAnchor="middle"
          fontSize="9"
          fill="#8c2d25"
          fontFamily="serif"
        >
          两道铅封
        </text>

        {/* Underground tunnel dotted line */}
        <line
          x1="342"
          y1="142"
          x2="342"
          y2="218"
          stroke="#8c2d25"
          strokeWidth="1.4"
          strokeDasharray="3 3"
        />
        <text x="350" y="192" fontSize="9.5" fill="#8c2d25" fontFamily="serif">
          暗渠直通江底
        </text>

        {/* Oil drums note */}
        <rect x="216" y="56" width="60" height="24" fill="rgba(30,27,22,0.08)" stroke="#1e1b16" strokeWidth="1" />
        <text x="246" y="72" textAnchor="middle" fontSize="9.5" fill="#1e1b16" fontFamily="serif">
          重油桶×7
        </text>
      </svg>
    </div>
  )
}

export function CaseFileDrawer({
  open,
  activeTab,
  selectedHandoutId,
  handouts,
  selectedHandoutIdsForSend,
  notes,
  selectedNoteIds,
  characterBoard,
  characterRefreshing,
  handoutRefreshing,
  liveMode,
  campaignId,
  campaignStatus,
  tutorialMode,
  tutorialTrackId,
  rulesetManifest,
  mapBoard,
  mapSupplementing,
  mapChat,
  streamingMapMsg,
  mapLoading,
  investigator,
  teammates = [],
  allowTeammates = false,
  teammateSlots = 0,
  teammateRecommendation = null,
  teammateBusy = false,
  availableGuestCampaigns = [],
  onAutoGenerateTeammate,
  onLinkExistingTeammate,
  onImportExcelTeammate,
  onUpdateTeammate,
  onDeleteTeammate,
  onAskTeammate,
  onOpenTeammateOoc,
  onPrefillDispatchTeammate,
  onClose,
  onTabChange,
  onSelectHandout,
  onToggleHandoutForSend,
  onClearSelectedHandouts,
  onFocusComposerWithHandouts,
  onToggleHandoutPossession,
  onOpenLocalFile,
  onDownloadExcel,
  onImportExcel,
  onOpenLinkInvestigator,
  onAddFreeNote,
  onUpdateNoteComment,
  onDeleteNote,
  onToggleNoteSelect,
  onClearSelectedNotes,
  onFocusComposerWithNotes,
  onSendMapMessage,
  onClearMapChat,
  onSaveMapBoard,
  onSupplementMap,
  onUpdateInventory,
  onRequestInventoryTransfer,
  inventoryTransferLocked,
  inventoryTransferLockReason,
  onUpdateCharacterNote,
  onRefreshCharacterBoard,
  onRefreshHandouts,
  onUpdateRulesetSection,
  onCastAbility,
  onLockSlotSwap,
  onOpenModularComposer,
}: CaseFileDrawerProps) {
  const [categoryFilter, setCategoryFilter] = useState<'all' | HandoutCategory>('all')
  const [backfillOpen, setBackfillOpen] = useState(false)
  const [backfillHint, setBackfillHint] = useState('')
  const [skillQuery, setSkillQuery] = useState('')
  const [sheetViewSlot, setSheetViewSlot] = useState<'main' | number>('main')
  const [guestSourceId, setGuestSourceId] = useState('')
  const [newTmRelationship, setNewTmRelationship] = useState<TeammateRelationship>('ally')
  const [newTmHook, setNewTmHook] = useState('')
  const [editingTmId, setEditingTmId] = useState<string | null>(null)
  const [tmEditDraft, setTmEditDraft] = useState<{
    name: string
    occupation: string
    age: string
    relationship: TeammateRelationship
    entryHook: string
    personality: string
    background: string
    gearText: string
    skillsText: string
    rulesetIdentity: Record<string, string>
  } | null>(null)
  const [askDraft, setAskDraft] = useState('')
  const tmFileInputRef = useRef<HTMLInputElement>(null)
  const [freeNoteText, setFreeNoteText] = useState('')
  const [editingNoteId, setEditingNoteId] = useState<string | null>(null)
  const [editingComment, setEditingComment] = useState('')
  const [sketchFitMode, setSketchFitMode] = useState<'fit' | 'scroll'>('fit')
  const [zoomedSketch, setZoomedSketch] = useState<{ title: string; svg: string } | null>(
    null
  )
  const [sketchZoom, setSketchZoom] = useState(1)
  const [sketchPan, setSketchPan] = useState({ x: 0, y: 0 })
  const sketchZoomRef = useRef(1)
  const sketchPanRef = useRef({ x: 0, y: 0 })
  const sketchPointersRef = useRef<Map<number, { x: number; y: number }>>(new Map())
  const sketchPanStartRef = useRef<{ startX: number; startY: number; origX: number; origY: number } | null>(null)
  const sketchPinchRef = useRef<{
    startDist: number
    startZoom: number
    startMidX: number
    startMidY: number
    origPanX: number
    origPanY: number
  } | null>(null)

  const updateSketchTransform = (nextZoom: number, nextPan: { x: number; y: number }) => {
    const z = Math.max(0.5, Math.min(4.0, Number(nextZoom.toFixed(3))))
    sketchZoomRef.current = z
    sketchPanRef.current = nextPan
    setSketchZoom(z)
    setSketchPan(nextPan)
  }

  useEffect(() => {
    sketchPointersRef.current.clear()
    sketchPanStartRef.current = null
    sketchPinchRef.current = null
    updateSketchTransform(1, { x: 0, y: 0 })
  }, [zoomedSketch])
  const [drawerWidth, setDrawerWidth] = useState<number | null>(() => {
    try {
      const saved = Number(window.localStorage.getItem('keeper-desk-drawer-width'))
      if (Number.isFinite(saved) && saved >= 340 && saved <= 720) return saved
    } catch {
      // ignore
    }
    return null
  })
  const [resizingDrawer, setResizingDrawer] = useState(false)
  const [inventoryOpen, setInventoryOpen] = useState(true)
  const [kbQuery, setKbQuery] = useState('')
  const [kbCategory, setKbCategory] = useState('')
  const [kbItems, setKbItems] = useState<RulesetKbItem[]>([])
  const [kbLoading, setKbLoading] = useState(false)

  const activeTrackHideComposer = Boolean(
    tutorialMode &&
      rulesetManifest?.tutorial?.tracks?.find(
        (t) => t.id === (tutorialTrackId || rulesetManifest.tutorial?.tracks?.[0]?.id)
      )?.hideModularComposer
  )

  const showRulesTab = Boolean(
    rulesetManifest &&
      (rulesetManifest.ui?.showRulesTab || rulesetManifest.hasKnowledgeBase)
  )

  useEffect(() => {
    if (!open || activeTab !== 'ruleset' || !rulesetManifest?.id) return
    let cancelled = false
    setKbLoading(true)
    void api
      .queryRulesetKb(rulesetManifest.id, kbQuery.trim(), kbCategory, 20, campaignId ?? '')
      .then((res) => {
        if (!cancelled) setKbItems(res.items ?? [])
      })
      .catch(() => {
        if (!cancelled) setKbItems([])
      })
      .finally(() => {
        if (!cancelled) setKbLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [open, activeTab, rulesetManifest?.id, kbQuery, kbCategory, campaignId])
  const [stashingIdx, setStashingIdx] = useState<number | null>(null)
  const [stashLocInput, setStashLocInput] = useState('')
  const [selectedGearItems, setSelectedGearItems] = useState<string[]>([])
  const [selectedStashItems, setSelectedStashItems] = useState<string[]>([])
  const [batchStashLoc, setBatchStashLoc] = useState('')
  const fileInputRef = useRef<HTMLInputElement>(null)

  const handleResizePointerDown = (ev: React.PointerEvent<HTMLDivElement>) => {
    if (!open) return
    ev.preventDefault()
    const aside = ev.currentTarget.parentElement as HTMLElement | null
    const startX = ev.clientX
    const startW = aside ? aside.getBoundingClientRect().width : drawerWidth ?? 420
    setResizingDrawer(true)
    const onMove = (me: PointerEvent) => {
      const maxW = Math.min(720, Math.round(window.innerWidth * 0.56))
      const nextW = Math.round(Math.max(340, Math.min(maxW, startW + (startX - me.clientX))))
      setDrawerWidth(nextW)
    }
    const onUp = () => {
      setResizingDrawer(false)
      window.removeEventListener('pointermove', onMove)
      window.removeEventListener('pointerup', onUp)
      setDrawerWidth((cur) => {
        if (cur !== null) {
          try {
            window.localStorage.setItem('keeper-desk-drawer-width', String(cur))
          } catch {
            // ignore
          }
        }
        return cur
      })
    }
    window.addEventListener('pointermove', onMove)
    window.addEventListener('pointerup', onUp)
  }

  const filteredHandouts = useMemo(() => {
    if (categoryFilter === 'all') return handouts
    return handouts.filter((h) => h.category === categoryFilter)
  }, [handouts, categoryFilter])

  const selectedHandout = useMemo(() => {
    return (
      handouts.find((h) => h.id === selectedHandoutId) ??
      filteredHandouts[0] ??
      null
    )
  }, [handouts, filteredHandouts, selectedHandoutId])

  const filteredSkills = useMemo(() => {
    const q = skillQuery.trim().toLowerCase()
    if (!q) return investigator.skills
    return investigator.skills.filter(
      (s) => s.name.toLowerCase().includes(q) || s.category.includes(q)
    )
  }, [investigator.skills, skillQuery])

  const charPairs: Array<[string, number]> = [
    ['STR 力量', investigator.characteristics.STR],
    ['CON 体质', investigator.characteristics.CON],
    ['SIZ 体型', investigator.characteristics.SIZ],
    ['DEX 敏捷', investigator.characteristics.DEX],
    ['APP 外貌', investigator.characteristics.APP],
    ['INT 智力', investigator.characteristics.INT],
    ['POW 意志', investigator.characteristics.POW],
    ['EDU 教育', investigator.characteristics.EDU],
  ]

  return (
    <aside
      className={`aux-pane ${open ? '' : 'closed'} ${resizingDrawer ? 'resizing' : ''}`}
      style={open && drawerWidth ? { width: `${drawerWidth}px` } : undefined}
    >
      {open && (
        <div
          className="aux-resize-handle"
          onPointerDown={handleResizePointerDown}
          onDoubleClick={() => {
            setDrawerWidth(null)
            try {
              window.localStorage.removeItem('keeper-desk-drawer-width')
            } catch {
              // ignore
            }
          }}
          title="拖动调整侧栏宽度（双击恢复默认）"
        />
      )}
      <div className="aux-header">
        <div className="aux-tabs">
          <button
            className={`aux-tab ${activeTab === 'handouts' ? 'active' : ''}`}
            onClick={() => onTabChange('handouts')}
          >
            <FolderOpen size={13} />
            档案 ({handouts.length})
          </button>
          <button
            className={`aux-tab ${activeTab === 'notes' ? 'active' : ''}`}
            onClick={() => onTabChange('notes')}
          >
            <BookMarked size={13} />
            手记 ({notes.length})
          </button>
          <button
            className={`aux-tab ${activeTab === 'characters' ? 'active' : ''}`}
            onClick={() => onTabChange('characters')}
          >
            <Users size={13} />
            人物 ({characterBoard.characters.length})
          </button>
          <button
            className={`aux-tab ${activeTab === 'map' ? 'active' : ''}`}
            onClick={() => onTabChange('map')}
          >
            <Compass size={13} />
            地图
          </button>
          <button
            className={`aux-tab ${activeTab === 'sheet' ? 'active' : ''}`}
            onClick={() => onTabChange('sheet')}
          >
            <FileSpreadsheet size={13} />
            角色卡
          </button>
          {showRulesTab && (
            <button
              className={`aux-tab ${activeTab === 'ruleset' ? 'active' : ''}`}
              onClick={() => onTabChange('ruleset')}
            >
              <BookOpen size={13} />
              规则
            </button>
          )}
        </div>

        <button className="icon-btn" onClick={onClose} title="收起侧栏">
          <X size={15} />
        </button>
      </div>

      {activeTab === 'handouts' ? (
        <div className="aux-body">
          <div className="handout-filter-bar">
            <div className="filter-row">
              {(
                [
                  ['all', '全部'],
                  ['newspaper', '报刊'],
                  ['letter', '信件日记'],
                  ['ledger', '账本表格'],
                  ['sketch', '简图'],
                ] as const
              ).map(([key, label]) => (
                <button
                  key={key}
                  className={`filter-chip ${categoryFilter === key ? 'active' : ''}`}
                  onClick={() => setCategoryFilter(key)}
                >
                  {label}
                </button>
              ))}
            </div>
            {liveMode && onRefreshHandouts && (
              <div className="handout-sync-actions">
                <button
                  type="button"
                  className="handout-sync-btn"
                  disabled={Boolean(handoutRefreshing)}
                  onClick={() => onRefreshHandouts('')}
                  title="静默唤醒 KP 核查最近公开剧情，自动补录遗漏文书或同步收回状态（不产生对话轮次）"
                >
                  <RefreshCw size={11} className={handoutRefreshing ? 'spin' : ''} />
                  {handoutRefreshing ? '同步中…' : '静默同步'}
                </button>
                <button
                  type="button"
                  className={`handout-sync-btn ${backfillOpen ? 'active' : ''}`}
                  disabled={Boolean(handoutRefreshing)}
                  onClick={() => setBackfillOpen((prev) => !prev)}
                  title="指定一份剧情里已获得的文书，让 KP 静默核查并补录进档案"
                >
                  <Plus size={11} />
                  指定补录
                </button>
              </div>
            )}
          </div>

          {backfillOpen && liveMode && onRefreshHandouts && (
            <form
              className="handout-backfill-bar animate-entry"
              onSubmit={(e) => {
                e.preventDefault()
                const trimmed = backfillHint.trim()
                if (!trimmed || handoutRefreshing) return
                onRefreshHandouts(trimmed)
                setBackfillHint('')
                setBackfillOpen(false)
              }}
            >
              <input
                type="text"
                className="modal-input handout-backfill-input"
                placeholder="指定要补录的文书（如：手术知情同意书）"
                value={backfillHint}
                onChange={(e) => setBackfillHint(e.target.value)}
                disabled={Boolean(handoutRefreshing)}
                autoFocus
              />
              <button
                type="submit"
                className="notebook-select-go"
                disabled={!backfillHint.trim() || Boolean(handoutRefreshing)}
              >
                补录
              </button>
              <button
                type="button"
                className="notebook-select-clear"
                onClick={() => {
                  setBackfillOpen(false)
                  setBackfillHint('')
                }}
              >
                取消
              </button>
            </form>
          )}

          {selectedHandoutIdsForSend.length > 0 && (
            <div className="notebook-select-bar animate-entry">
              <span>已勾选 {selectedHandoutIdsForSend.length} 份随身档案待出示给 NPC</span>
              <div className="notebook-select-bar-actions">
                <button
                  type="button"
                  className="notebook-select-go"
                  onClick={onFocusComposerWithHandouts}
                >
                  去输入框发送
                </button>
                <button
                  type="button"
                  className="notebook-select-clear"
                  onClick={onClearSelectedHandouts}
                >
                  清空
                </button>
              </div>
            </div>
          )}

          <div className="handout-list">
            {filteredHandouts.map((item) => {
              const isSelected = selectedHandout?.id === item.id
              const isReturned = item.possession === 'returned'
              const isChecked = !isReturned && selectedHandoutIdsForSend.includes(item.id)
              return (
                <div
                  key={item.id}
                  className={`handout-list-row ${isSelected ? 'selected' : ''} ${
                    isChecked ? 'checked-for-send' : ''
                  } ${isReturned ? 'returned' : ''}`}
                >
                  <button
                    type="button"
                    className={`handout-check-btn ${isChecked ? 'checked' : ''} ${
                      isReturned ? 'locked' : ''
                    }`}
                    disabled={isReturned}
                    onClick={(e) => {
                      e.stopPropagation()
                      if (!isReturned) onToggleHandoutForSend(item.id)
                    }}
                    title={
                      isReturned
                        ? item.possessionNote
                          ? `无法出示（${item.possessionNote}）`
                          : '原件已收回且无副本，仅保留记忆对照，无法出示给 NPC'
                        : isChecked
                          ? '取消勾选出示'
                          : '勾选此档案出示给 NPC'
                    }
                  >
                    {isReturned ? (
                      <Lock size={10} />
                    ) : isChecked ? (
                      <Check size={11} />
                    ) : null}
                  </button>
                  <button
                    type="button"
                    className="handout-list-item-main"
                    onClick={() => onSelectHandout(item.id)}
                  >
                    <div className="handout-list-left">
                      {item.category === 'newspaper' && (
                        <Newspaper size={13} className="muted-icon" />
                      )}
                      {item.category === 'letter' && (
                        <FileText size={13} className="muted-icon" />
                      )}
                      {item.category === 'ledger' && (
                        <Table2 size={13} className="muted-icon" />
                      )}
                      {item.category === 'sketch' && (
                        <MapIcon size={13} className="muted-icon" />
                      )}
                      <strong>{item.title}</strong>
                      {isReturned && (
                        <span
                          className="handout-memory-tag"
                          title={item.possessionNote || '原件已收回，仅留记忆对照'}
                        >
                          仅记忆
                        </span>
                      )}
                      {item.unread && <span className="unread-dot" />}
                    </div>
                    <span className="handout-list-time tabular">{item.acquiredAt}</span>
                  </button>
                </div>
              )
            })}
          </div>

          {selectedHandout && (
            <div className="animate-entry" key={selectedHandout.id}>
              {selectedHandout.possession === 'returned' && (
                <div className="handout-returned-banner">
                  <Lock size={12} />
                  <span>
                    {selectedHandout.possessionNote
                      ? `仅记忆对照（${selectedHandout.possessionNote}）· 无法当面出示`
                      : '原件已收回且无副本 · 仅保留记忆对照阅读，无法当面出示给 NPC'}
                  </span>
                </div>
              )}

              <div className="handout-detail-toolbar">
                <span className="handout-path-label">
                  {selectedHandout.category === 'newspaper' && <Newspaper size={13} />}
                  {selectedHandout.category === 'letter' && <FileText size={13} />}
                  {selectedHandout.category === 'ledger' && <Table2 size={13} />}
                  {selectedHandout.category === 'sketch' && <MapIcon size={13} />}
                  <span>handouts/{selectedHandout.fileName}</span>
                </span>
                <div className="handout-detail-actions">
                  <button
                    type="button"
                    className={`icon-btn handout-present-btn ${
                      selectedHandoutIdsForSend.includes(selectedHandout.id) ? 'active' : ''
                    }`}
                    disabled={selectedHandout.possession === 'returned'}
                    onClick={() => onToggleHandoutForSend(selectedHandout.id)}
                    title={
                      selectedHandout.possession === 'returned'
                        ? '原件已收回且无副本，无法出示给 NPC'
                        : selectedHandoutIdsForSend.includes(selectedHandout.id)
                          ? '取消出示'
                          : '将这份随身档案加入输入框出示给 NPC'
                    }
                  >
                    <Share2 size={11} />
                    {selectedHandout.possession === 'returned'
                      ? '不可出示'
                      : selectedHandoutIdsForSend.includes(selectedHandout.id)
                        ? '已选出示'
                        : '出示给 NPC'}
                  </button>
                  <button
                    type="button"
                    className="icon-btn handout-poss-btn"
                    onClick={() =>
                      onToggleHandoutPossession(
                        selectedHandout.id,
                        selectedHandout.possession === 'returned' ? 'held' : 'returned'
                      )
                    }
                    title={
                      selectedHandout.possession === 'returned'
                        ? '若已取回原件或抄录了副本，点击恢复可出示状态'
                        : '若原件已交还/收回且无副本，点击标为仅记忆对照'
                    }
                  >
                    {selectedHandout.possession === 'returned' ? '标为持有' : '标为已收回'}
                  </button>
                  <button
                    type="button"
                    className="icon-btn"
                    style={{ width: 'auto', padding: '0 7px', fontSize: 11.5, gap: 4 }}
                    onClick={() => onOpenLocalFile(`handouts/${selectedHandout.fileName}`)}
                  >
                    <ExternalLink size={12} />
                    原文件
                  </button>
                </div>
              </div>

              {selectedHandout.category === 'newspaper' && (
                <article
                  className="archival-paper paper-reader"
                  data-notable-source={selectedHandout.title}
                >
                  <div className="paper-masthead">{selectedHandout.masthead}</div>
                  <div className="paper-dateline">
                    <span>{selectedHandout.dateline}</span>
                    <span>{selectedHandout.byline}</span>
                  </div>
                  <h3 className="paper-headline">{selectedHandout.title}</h3>
                  <div className="paper-body">
                    <MarkdownContent
                      content={formatHandoutParagraphs(selectedHandout.paragraphs)}
                    />
                  </div>
                  {selectedHandout.marginalia && (
                    <div className="paper-marginalia">
                      <MarkdownContent content={selectedHandout.marginalia} />
                    </div>
                  )}
                </article>
              )}

              {selectedHandout.category === 'letter' && (
                <article
                  className="archival-paper paper-reader"
                  data-notable-source={selectedHandout.title}
                >
                  <div
                    style={{
                      fontSize: 11.5,
                      color: 'var(--paper-muted)',
                      borderBottom: '1px solid var(--paper-rule)',
                      paddingBottom: 6,
                      marginBottom: 12,
                    }}
                  >
                    <div>{selectedHandout.dateline}</div>
                    {selectedHandout.sender && (
                      <div style={{ marginTop: 2 }}>{selectedHandout.sender}</div>
                    )}
                  </div>
                  <div className="paper-body">
                    <MarkdownContent
                      content={formatHandoutParagraphs(selectedHandout.paragraphs)}
                    />
                  </div>
                  {selectedHandout.marginalia && (
                    <div className="paper-marginalia">
                      <MarkdownContent content={selectedHandout.marginalia} />
                    </div>
                  )}
                </article>
              )}

              {selectedHandout.category === 'ledger' && selectedHandout.ledger && (
                <div className="excel-preview">
                  <div className="excel-toolbar">
                    <span className="tabular">
                      工作表：{selectedHandout.ledger.sheetName}
                    </span>
                    <button
                      className="btn-ghost btn-sm"
                      onClick={() => onOpenLocalFile(`handouts/${selectedHandout.fileName}`)}
                    >
                      <FileSpreadsheet size={12} />
                      Excel 打开
                    </button>
                  </div>
                  <div className="excel-table-wrap">
                    <table className="excel-table">
                      <thead>
                        <tr>
                          <th>#</th>
                          {selectedHandout.ledger.columns.map((col, i) => (
                            <th key={i}>{col}</th>
                          ))}
                        </tr>
                      </thead>
                      <tbody>
                        {selectedHandout.ledger.rows.map((row, rIdx) => (
                          <tr key={rIdx} className={row.flagged ? 'flagged' : ''}>
                            <td className="tabular" style={{ color: 'var(--text-muted)' }}>
                              {rIdx + 2}
                            </td>
                            {row.cells.map((cell, cIdx) => (
                              <td key={cIdx}>
                                {cell}
                                {row.flagged && cIdx === row.cells.length - 1 && row.note && (
                                  <div className="excel-flag-note">{row.note}</div>
                                )}
                              </td>
                            ))}
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              )}

              {selectedHandout.category === 'sketch' && (
                <>
                  {selectedHandout.svgMarkup ? (
                    <div className="sketch-card-wrap">
                      <div className="sketch-toolbar">
                        <div className="sketch-mode-pills">
                          <button
                            className={`filter-chip ${sketchFitMode === 'fit' ? 'active' : ''}`}
                            onClick={() => setSketchFitMode('fit')}
                          >
                            适应栏宽
                          </button>
                          <button
                            className={`filter-chip ${sketchFitMode === 'scroll' ? 'active' : ''}`}
                            onClick={() => setSketchFitMode('scroll')}
                          >
                            原尺寸横滚
                          </button>
                        </div>
                        <button
                          className="icon-btn"
                          style={{ width: 'auto', padding: '0 7px', fontSize: 11.5, gap: 4 }}
                          onClick={() =>
                            setZoomedSketch({
                              title: selectedHandout.title,
                              svg: normalizeSvgMarkup(selectedHandout.svgMarkup!),
                            })
                          }
                        >
                          <Maximize2 size={12} />
                          放大预览
                        </button>
                      </div>
                      <div
                        className={`archival-paper sketch-svg-frame ${sketchFitMode}`}
                        data-notable-source={selectedHandout.title}
                        onClick={() => {
                          if (sketchFitMode === 'fit') {
                            setZoomedSketch({
                              title: selectedHandout.title,
                              svg: normalizeSvgMarkup(selectedHandout.svgMarkup!),
                            })
                          }
                        }}
                        title={sketchFitMode === 'fit' ? '点击可放大查看完整原图' : undefined}
                        dangerouslySetInnerHTML={{
                          __html: normalizeSvgMarkup(selectedHandout.svgMarkup),
                        }}
                      />
                    </div>
                  ) : selectedHandout.svgKey === 'signal_station_map' ? (
                    <SignalStationSvg />
                  ) : null}

                  {((selectedHandout.paragraphs && selectedHandout.paragraphs.length > 0) ||
                    (!selectedHandout.svgMarkup &&
                      selectedHandout.svgKey !== 'signal_station_map')) && (
                    <article
                      className="archival-paper paper-doc"
                      data-notable-source={selectedHandout.title}
                      style={selectedHandout.svgMarkup ? { marginTop: 10 } : undefined}
                    >
                      {selectedHandout.masthead && (
                        <div className="paper-masthead">{selectedHandout.masthead}</div>
                      )}
                      <h3 className="paper-headline" style={{ fontSize: 15.5, marginBottom: 8 }}>
                        {selectedHandout.title}
                      </h3>
                      {(selectedHandout.dateline || selectedHandout.byline || selectedHandout.sender) && (
                        <div
                          style={{
                            fontSize: 11.5,
                            color: 'var(--paper-muted)',
                            borderBottom: '1px solid var(--paper-rule)',
                            paddingBottom: 6,
                            marginBottom: 12,
                          }}
                        >
                          {selectedHandout.dateline && <div>{selectedHandout.dateline}</div>}
                          {(selectedHandout.byline || selectedHandout.sender) && (
                            <div style={{ marginTop: 2 }}>
                              {selectedHandout.byline || selectedHandout.sender}
                            </div>
                          )}
                        </div>
                      )}
                      <div className="paper-body">
                        <MarkdownContent
                          content={
                            selectedHandout.paragraphs && selectedHandout.paragraphs.length > 0
                              ? formatHandoutParagraphs(selectedHandout.paragraphs)
                              : selectedHandout.summary || '（此略图档案暂无正文文字）'
                          }
                        />
                      </div>
                      {selectedHandout.marginalia && (
                        <div className="paper-marginalia">
                          <MarkdownContent content={selectedHandout.marginalia} />
                        </div>
                      )}
                    </article>
                  )}
                </>
              )}
            </div>
          )}
        </div>
      ) : activeTab === 'notes' ? (
        <div className="aux-body">
          <div className="notebook-toolbar">
            <span style={{ fontSize: 12, color: 'var(--text-muted)' }}>
              在对话或档案中划选文字即可随时标记，自动汇入本页
            </span>
            <button
              className="btn-ghost btn-sm"
              onClick={() => onOpenLocalFile('investigator_notes.md')}
              title="打开本地 Markdown 手记文件"
            >
              <ExternalLink size={12} />
              打开 .md
            </button>
          </div>

          <form
            className="notebook-quick-add"
            onSubmit={(e) => {
              e.preventDefault()
              const trimmed = freeNoteText.trim()
              if (!trimmed) return
              onAddFreeNote(trimmed)
              setFreeNoteText('')
            }}
          >
            <input
              className="field-input"
              placeholder="直接记一条自己的想法或推测（回车添加）…"
              value={freeNoteText}
              onChange={(e) => setFreeNoteText(e.target.value)}
            />
            <button
              type="submit"
              className="btn-secondary"
              style={{ flex: 'none', padding: '0 10px' }}
              disabled={!freeNoteText.trim()}
            >
              <Plus size={14} />
            </button>
          </form>

          {selectedNoteIds.length > 0 && (
            <div className="notebook-select-bar animate-entry">
              <span className="notebook-select-count tabular">
                已勾选 {selectedNoteIds.length} 条 · 将随下条发言出示
              </span>
              <div style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
                <button
                  type="button"
                  className="btn-ghost btn-sm"
                  style={{ padding: '3px 8px', fontSize: 11.5 }}
                  onClick={onClearSelectedNotes}
                >
                  清空
                </button>
                <button
                  type="button"
                  className="btn-primary btn-sm"
                  style={{ padding: '3px 9px', fontSize: 11.5 }}
                  onClick={onFocusComposerWithNotes}
                >
                  去发言出示
                </button>
              </div>
            </div>
          )}

          {notes.length === 0 ? (
            <div className="notebook-empty">
              <BookMarked size={20} className="muted-icon" />
              <p>暂无摘录</p>
              <span>用鼠标拖选任意 KP 叙述、角色对白或纸质材料中的句子，点击「记入笔记」即可整理成一页手记。</span>
            </div>
          ) : (
            <div className="notebook-page">
              {notes.map((n, idx) => {
                const isEditing = editingNoteId === n.id
                const isChecked = selectedNoteIds.includes(n.id)
                return (
                  <div
                    key={n.id}
                    className={`notebook-entry animate-entry ${isChecked ? 'selected' : ''}`}
                  >
                    <div className="notebook-entry-head">
                      <label className="notebook-check-label" title="勾选此条笔记，随发言出示给 NPC">
                        <button
                          type="button"
                          role="checkbox"
                          aria-checked={isChecked}
                          className={`notebook-check ${isChecked ? 'checked' : ''}`}
                          onClick={() => onToggleNoteSelect(n.id)}
                        >
                          {isChecked && <Check size={10} strokeWidth={3} />}
                        </button>
                        <span className="notebook-entry-meta">
                          <span className="tabular">{idx + 1}.</span> {n.source}
                          {n.createdAt ? ` · ${n.createdAt}` : ''}
                        </span>
                      </label>
                      <button
                        className="icon-btn"
                        style={{ width: 22, height: 22 }}
                        onClick={() => onDeleteNote(n.id)}
                        title="删除此条笔记"
                      >
                        <Trash2 size={12} />
                      </button>
                    </div>

                    {n.quote && <blockquote className="notebook-quote">{n.quote}</blockquote>}

                    {isEditing ? (
                      <form
                        className="notebook-edit-form"
                        onSubmit={(e) => {
                          e.preventDefault()
                          onUpdateNoteComment(n.id, editingComment.trim())
                          setEditingNoteId(null)
                        }}
                      >
                        <input
                          className="field-input"
                          autoFocus
                          placeholder="输入你的批注…"
                          value={editingComment}
                          onChange={(e) => setEditingComment(e.target.value)}
                          onBlur={() => {
                            onUpdateNoteComment(n.id, editingComment.trim())
                            setEditingNoteId(null)
                          }}
                        />
                      </form>
                    ) : (
                      <div
                        className={`notebook-comment ${n.comment ? '' : 'empty'}`}
                        onClick={() => {
                          setEditingNoteId(n.id)
                          setEditingComment(n.comment)
                        }}
                        title="点击编辑批注"
                      >
                        {n.comment || '点击添加批注…'}
                      </div>
                    )}
                  </div>
                )
              })}
            </div>
          )}
        </div>
      ) : activeTab === 'characters' ? (
        <CharacterBoardView
          investigatorName={investigator.name}
          board={characterBoard}
          liveMode={liveMode}
          refreshing={characterRefreshing}
          onRefresh={onRefreshCharacterBoard}
          onUpdatePlayerNote={onUpdateCharacterNote}
        />
      ) : activeTab === 'map' ? (
        <MapBoardView
          board={mapBoard}
          liveMode={Boolean(liveMode)}
          supplementing={Boolean(mapSupplementing)}
          mapChat={mapChat}
          streamingMapMsg={streamingMapMsg}
          mapLoading={mapLoading}
          onSaveMapBoard={onSaveMapBoard}
          onSupplementMap={onSupplementMap}
          onSendMapMessage={onSendMapMessage}
          onClearMapChat={onClearMapChat}
        />
      ) : activeTab === 'ruleset' && rulesetManifest ? (
        <div className="aux-body">
          <div className="ruleset-tab-header">
            <div>
              <strong>{rulesetManifest.name}</strong>
              <span className="ruleset-id-pill">v{rulesetManifest.version}</span>
            </div>
            {rulesetManifest.mechanics?.modularComposer &&
              !activeTrackHideComposer &&
              evalRulesetWhen(rulesetManifest.mechanics.modularComposer.when, investigator) &&
              onOpenModularComposer && (
                <button
                  type="button"
                  className="btn-secondary btn-sm"
                  onClick={onOpenModularComposer}
                >
                  <Sparkles size={13} />
                  {rulesetManifest.mechanics.modularComposer.title}
                </button>
              )}
          </div>

          <div className="ruleset-kb-search">
            <Search size={13} className="muted-icon" />
            <input
              type="text"
              value={kbQuery}
              onChange={(e) => setKbQuery(e.target.value)}
              placeholder="搜索本地规则知识库（种族、职业、法术组件、怪物、背景）…"
            />
          </div>

          {rulesetManifest.knowledge?.categories &&
            rulesetManifest.knowledge.categories.length > 0 && (
              <div className="filter-row">
                <button
                  type="button"
                  className={`filter-chip ${kbCategory === '' ? 'active' : ''}`}
                  onClick={() => setKbCategory('')}
                >
                  全部
                </button>
                {rulesetManifest.knowledge.categories.map((cat) => (
                  <button
                    key={cat.id}
                    type="button"
                    className={`filter-chip ${kbCategory === cat.id ? 'active' : ''}`}
                    onClick={() => setKbCategory(cat.id)}
                  >
                    {cat.label}
                  </button>
                ))}
              </div>
            )}

          {kbLoading ? (
            <div className="ruleset-kb-empty">正在检索规则知识库…</div>
          ) : kbItems.length === 0 ? (
            <div className="ruleset-kb-empty">未找到匹配词条，可换个关键词或切换分类。</div>
          ) : (
            <div className="ruleset-kb-list">
              {kbItems.map((item, idx) => {
                const catLabel =
                  rulesetManifest.knowledge?.categories?.find((c) => c.id === item.category)
                    ?.label || item.category
                const cleanContent = (() => {
                  const raw = String(item.content || '')
                  const lines = raw.split(/\r?\n/)
                  if (
                    lines.length > 0 &&
                    /^#{1,3}\s+/.test(lines[0]) &&
                    lines[0].replace(/^#{1,3}\s+/, '').trim() === item.title.trim()
                  ) {
                    return lines.slice(1).join('\n').trim()
                  }
                  return raw
                })()
                return (
                  <div key={`${item.source}-${idx}`} className="ruleset-kb-card">
                    <div className="ruleset-kb-card-head">
                      <strong>{item.title}</strong>
                      <span className="ruleset-kb-cat">{catLabel}</span>
                    </div>
                    <div className="ruleset-kb-card-body">
                      <MarkdownContent content={cleanContent} />
                    </div>
                  </div>
                )
              })}
            </div>
          )}
        </div>
      ) : (
        <div className="aux-body">
          {(allowTeammates || teammateSlots > 0 || teammates.length > 0) && (() => {
            const maxSlots = allowTeammates || teammateSlots > 0 ? Math.max(2, teammateSlots, teammates.length) : teammates.length
            return (
            <div
              style={{
                display: 'flex',
                gap: 5,
                padding: 3,
                borderRadius: 'var(--radius-sm)',
                background: 'var(--bg-canvas)',
                border: '1px solid var(--border-subtle)',
                marginBottom: 8,
                flexWrap: 'wrap',
              }}
            >
              <button
                type="button"
                onClick={() => {
                  setSheetViewSlot('main')
                  setEditingTmId(null)
                }}
                style={{
                  flex: 1,
                  minWidth: 72,
                  padding: '5px 8px',
                  borderRadius: 'calc(var(--radius-sm) - 2px)',
                  border: 'none',
                  cursor: 'pointer',
                  fontSize: 12,
                  fontWeight: sheetViewSlot === 'main' ? 600 : 500,
                  background: sheetViewSlot === 'main' ? 'var(--bg-surface)' : 'transparent',
                  color: sheetViewSlot === 'main' ? 'var(--text-primary)' : 'var(--text-muted)',
                  boxShadow: sheetViewSlot === 'main' ? 'var(--shadow-sm)' : 'none',
                }}
              >
                主卡 · {investigator.name}
              </button>
              {Array.from({ length: maxSlots }).map((_, idx) => {
                const tm = teammates[idx]
                const active = sheetViewSlot === idx
                const suffix = tm
                  ? tm.status === 'dispatched'
                    ? ' · 外派'
                    : tm.status === 'unmet'
                      ? ' · 未会合'
                      : ''
                  : ''
                return (
                  <button
                    key={idx}
                    type="button"
                    onClick={() => {
                      setSheetViewSlot(idx)
                      setEditingTmId(null)
                    }}
                    style={{
                      flex: 1,
                      minWidth: 72,
                      padding: '5px 8px',
                      borderRadius: 'calc(var(--radius-sm) - 2px)',
                      border: 'none',
                      cursor: 'pointer',
                      fontSize: 12,
                      fontWeight: active ? 600 : 500,
                      background: active ? 'var(--bg-surface)' : 'transparent',
                      color: active ? 'var(--text-primary)' : 'var(--text-muted)',
                      boxShadow: active ? 'var(--shadow-sm)' : 'none',
                    }}
                  >
                    {tm ? `${tm.name}${suffix}` : `搭档 ${idx + 1}（可选）`}
                  </button>
                )
              })}
            </div>
            )
          })()}

          {typeof sheetViewSlot === 'number' ? (() => {
            const tm = teammates[sheetViewSlot] ?? null
            const canEditTeammate =
              campaignStatus === 'chargen' && !tutorialMode && (allowTeammates || teammateSlots > 0)
            if (!tm) {
              return (
                <div
                  style={{
                    padding: '14px 13px',
                    borderRadius: 'var(--radius-sm)',
                    background: 'var(--bg-surface)',
                    border: '1px solid var(--border-subtle)',
                    display: 'flex',
                    flexDirection: 'column',
                    gap: 10,
                    fontSize: 12.5,
                  }}
                >
                  <div style={{ fontWeight: 600, color: 'var(--text-primary)' }}>
                    配置同行虚拟队友（搭档 {sheetViewSlot + 1}）
                  </div>
                  {teammateRecommendation && (
                    <div
                      style={{
                        padding: '8px 10px',
                        borderRadius: 'var(--radius-sm)',
                        background: 'color-mix(in srgb, var(--accent) 10%, var(--bg-canvas))',
                        border: '1px solid color-mix(in srgb, var(--accent) 32%, var(--border-subtle))',
                        fontSize: 12,
                        lineHeight: 1.55,
                        color: 'var(--text-primary)',
                      }}
                    >
                      <strong>本局规模建议（推荐 {teammateRecommendation.recommendedCount} 位）：</strong>
                      {teammateRecommendation.reason}
                    </div>
                  )}
                  <p style={{ margin: 0, color: 'var(--text-secondary)', lineHeight: 1.6 }}>
                    {canEditTeammate
                      ? '仅在车卡阶段可增删或编辑虚拟队友，正式开演后将锁定编队。生成后既可直接手改，也能在主聊天框里跟 KP 协商改世界观身份/人设/守恒换技能。'
                      : '当前已过车卡阶段，本槽位未配置虚拟队友（正式开演后不可中途增删）。'}
                  </p>
                  {canEditTeammate && (
                    <>
                      <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                        <label style={{ fontSize: 11.5, color: 'var(--text-muted)', fontWeight: 600 }}>
                          与主调查员的初始关系
                        </label>
                        <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr 1fr', gap: 5 }}>
                          {(
                            [
                              { v: 'ally', l: '旧识 / 搭档' },
                              { v: 'colleague', l: '同僚 / 共事' },
                              { v: 'stranger', l: '陌生人 · 偶遇' },
                            ] as const
                          ).map((opt) => (
                            <button
                              key={opt.v}
                              type="button"
                              onClick={() => setNewTmRelationship(opt.v)}
                              className={newTmRelationship === opt.v ? 'btn-primary btn-sm' : 'btn-secondary btn-sm'}
                              style={{ justifyContent: 'center', fontSize: 11.5 }}
                            >
                              {opt.l}
                            </button>
                          ))}
                        </div>
                        <input
                          className="field-input"
                          style={{ fontSize: 12 }}
                          value={newTmHook}
                          onChange={(e) => setNewTmHook(e.target.value)}
                          placeholder={
                            newTmRelationship === 'stranger'
                              ? '可选：写一句陌生人入局契机（如同受委托/同车旅客），第一幕自然碰面后解锁同行'
                              : '可选：补充一句你们同行的理由或关系背景（留空自动生成）'
                          }
                        />
                      </div>
                      <input
                        ref={tmFileInputRef}
                        type="file"
                        accept=".xlsx"
                        style={{ display: 'none' }}
                        onChange={(e) => {
                          const f = e.target.files?.[0]
                          if (f && onImportExcelTeammate) {
                            void onImportExcelTeammate(f, {
                              relationship: newTmRelationship,
                              entryHook: newTmHook.trim(),
                            })
                          }
                          e.target.value = ''
                        }}
                      />
                      <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
                        <button
                          type="button"
                          className="btn-primary btn-sm"
                          disabled={teammateBusy}
                          onClick={() => {
                            if (onAutoGenerateTeammate) {
                              void onAutoGenerateTeammate({
                                relationship: newTmRelationship,
                                entryHook: newTmHook.trim(),
                              })
                              setNewTmHook('')
                            }
                          }}
                        >
                          <Sparkles size={13} />
                          {teammateBusy ? '正在生成…' : '一键按主卡短板互补生成（0 Token）'}
                        </button>
                        {availableGuestCampaigns.length > 0 && onLinkExistingTeammate && (
                          <div style={{ display: 'flex', gap: 6 }}>
                            <select
                              className="field-input"
                              style={{ flex: 1, fontSize: 12 }}
                              value={guestSourceId || availableGuestCampaigns[0]?.id || ''}
                              onChange={(e) => setGuestSourceId(e.target.value)}
                            >
                              {availableGuestCampaigns.map((c) => (
                                <option key={c.id} value={c.id}>
                                  {c.investigatorName} · 《{c.title}》
                                </option>
                              ))}
                            </select>
                            <button
                              type="button"
                              className="btn-secondary btn-sm"
                              disabled={teammateBusy}
                              onClick={() => {
                                const sid = guestSourceId || availableGuestCampaigns[0]?.id
                                if (sid) {
                                  void onLinkExistingTeammate(sid, {
                                    relationship: newTmRelationship,
                                    entryHook: newTmHook.trim(),
                                  })
                                  setNewTmHook('')
                                }
                              }}
                            >
                              <Link2 size={13} />
                              老卡客串
                            </button>
                          </div>
                        )}
                        {onImportExcelTeammate && (
                          <button
                            type="button"
                            className="btn-secondary btn-sm"
                            disabled={teammateBusy}
                            onClick={() => tmFileInputRef.current?.click()}
                          >
                            <Upload size={13} />
                            上传外部 .xlsx 作为搭档
                          </button>
                        )}
                      </div>
                    </>
                  )}
                </div>
              )
            }

            const statusBadge =
              tm.status === 'unmet'
                ? { text: '尚未会合（陌生人）', color: '#a78bfa' }
                : tm.status === 'dispatched'
                  ? { text: '外派执行任务中', color: 'var(--warn)' }
                  : tm.status === 'incapacitated'
                    ? { text: '重伤 / 失去行动能力', color: 'var(--danger)' }
                    : { text: '同行中', color: 'var(--ok)' }
            const tmIdentityEntries = Object.entries(tm.rulesetIdentity ?? {}).filter(([, v]) => Boolean(v))
            const isEditingThisTm = canEditTeammate && editingTmId === tm.id && tmEditDraft !== null

            const startEditTm = () => {
              setEditingTmId(tm.id)
              setTmEditDraft({
                name: tm.name,
                occupation: tm.occupation,
                age: String(tm.age ?? 26),
                relationship: (tm.relationship ?? 'ally') as TeammateRelationship,
                entryHook: tm.entryHook ?? '',
                personality: tm.personality ?? '',
                background: tm.background ?? '',
                gearText: (tm.gear ?? []).join('\n'),
                skillsText: (tm.skills ?? []).map((s) => `${s.name}:${s.value}`).join(', '),
                rulesetIdentity: { ...(tm.rulesetIdentity ?? {}) },
              })
            }

            const saveEditTm = async () => {
              if (!tmEditDraft || !onUpdateTeammate) return
              const parsedSkills = tmEditDraft.skillsText
                .split(/[,，\n]/)
                .map((seg) => seg.trim())
                .filter(Boolean)
                .map((seg) => {
                  const m = seg.match(/^(.+?)[:：\s]+(\d+)$/)
                  return m ? { name: m[1].trim(), value: Number(m[2]) } : null
                })
                .filter((x): x is { name: string; value: number } => Boolean(x && x.name && !Number.isNaN(x.value)))
              const parsedGear = tmEditDraft.gearText
                .split('\n')
                .map((x) => x.trim())
                .filter(Boolean)
              await onUpdateTeammate(tm.id, {
                name: tmEditDraft.name.trim() || tm.name,
                occupation: tmEditDraft.occupation.trim() || tm.occupation,
                age: Number(tmEditDraft.age) || tm.age,
                relationship: tmEditDraft.relationship,
                entryHook: tmEditDraft.entryHook.trim(),
                personality: tmEditDraft.personality.trim(),
                background: tmEditDraft.background.trim(),
                gear: parsedGear,
                skills: parsedSkills.length > 0 ? parsedSkills : undefined,
                rulesetIdentity: tmEditDraft.rulesetIdentity,
              })
              setEditingTmId(null)
              setTmEditDraft(null)
            }

            return (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
                <div
                  style={{
                    padding: '11px 12px',
                    borderRadius: 'var(--radius-sm)',
                    background: 'var(--bg-surface)',
                    border: '1px solid var(--border-subtle)',
                    fontSize: 12.5,
                  }}
                >
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8 }}>
                    <strong>
                      {tm.name} · {tm.age}岁
                    </strong>
                    <span style={{ fontSize: 11.5, fontWeight: 600, color: statusBadge.color }}>
                      ● {statusBadge.text}
                    </span>
                  </div>
                  <div style={{ color: 'var(--text-secondary)', marginTop: 3 }}>
                    {tm.occupation}
                    {tm.relationshipLabel ? ` · ${tm.relationshipLabel}` : ''}
                    {tm.sourceLabel ? ` · ${tm.sourceLabel}` : ''}
                  </div>
                  {tmIdentityEntries.length > 0 && (
                    <div className="sheet-identity-row" style={{ marginTop: 5 }}>
                      {tmIdentityEntries.map(([k, v]) => (
                        <span key={k} className="sheet-identity-pill">
                          {v}
                        </span>
                      ))}
                    </div>
                  )}
                  <div
                    style={{
                      display: 'grid',
                      gridTemplateColumns: 'repeat(4, 1fr)',
                      gap: 6,
                      marginTop: 9,
                      paddingTop: 8,
                      borderTop: '1px solid var(--border-subtle)',
                      textAlign: 'center',
                    }}
                  >
                    <div>
                      <div style={{ fontSize: 11, color: 'var(--text-muted)' }}>HP</div>
                      <strong className="tabular">
                        {tm.vitals.hp}/{tm.vitals.hpMax}
                      </strong>
                    </div>
                    <div>
                      <div style={{ fontSize: 11, color: 'var(--text-muted)' }}>SAN</div>
                      <strong className="tabular">
                        {tm.vitals.san}/{tm.vitals.sanMax}
                      </strong>
                    </div>
                    <div>
                      <div style={{ fontSize: 11, color: 'var(--text-muted)' }}>MP</div>
                      <strong className="tabular">
                        {tm.vitals.mp}/{tm.vitals.mpMax}
                      </strong>
                    </div>
                    <div>
                      <div style={{ fontSize: 11, color: 'var(--text-muted)' }}>幸运</div>
                      <strong className="tabular">{tm.vitals.luck}</strong>
                    </div>
                  </div>
                </div>

                {canEditTeammate && onUpdateTeammate && (
                  <div
                    style={{
                      padding: '9px 11px',
                      borderRadius: 'var(--radius-sm)',
                      background: 'var(--bg-surface)',
                      border: '1px solid var(--border-subtle)',
                      display: 'flex',
                      flexDirection: 'column',
                      gap: 8,
                      fontSize: 12,
                    }}
                  >
                    <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 6 }}>
                      <span style={{ color: 'var(--text-secondary)' }}>
                        可在主聊天框找 KP 协商改设定，或直接手改（0 Token）
                      </span>
                      {!isEditingThisTm && (
                        <button
                          type="button"
                          className="btn-secondary btn-sm"
                          onClick={startEditTm}
                        >
                          <Pencil size={12} /> 手动编辑
                        </button>
                      )}
                    </div>
                    {isEditingThisTm && tmEditDraft && (
                      <div style={{ display: 'flex', flexDirection: 'column', gap: 7 }}>
                        <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr 64px', gap: 6 }}>
                          <input
                            className="field-input"
                            style={{ fontSize: 12 }}
                            placeholder="姓名"
                            value={tmEditDraft.name}
                            onChange={(e) => setTmEditDraft({ ...tmEditDraft, name: e.target.value })}
                          />
                          <input
                            className="field-input"
                            style={{ fontSize: 12 }}
                            placeholder="职业"
                            value={tmEditDraft.occupation}
                            onChange={(e) => setTmEditDraft({ ...tmEditDraft, occupation: e.target.value })}
                          />
                          <input
                            className="field-input"
                            style={{ fontSize: 12 }}
                            placeholder="年龄"
                            value={tmEditDraft.age}
                            onChange={(e) => setTmEditDraft({ ...tmEditDraft, age: e.target.value })}
                          />
                        </div>
                        <select
                          className="field-input"
                          style={{ fontSize: 12 }}
                          value={tmEditDraft.relationship}
                          onChange={(e) =>
                            setTmEditDraft({
                              ...tmEditDraft,
                              relationship: e.target.value as TeammateRelationship,
                            })
                          }
                        >
                          <option value="ally">旧识 / 搭档（开场直接同行）</option>
                          <option value="colleague">同僚 / 共事委托（开场直接同行）</option>
                          <option value="stranger">陌生人 / 临时结伴（开场未会合，第一幕自然碰面）</option>
                        </select>
                        {(rulesetManifest?.sheet?.identityFields ?? []).map((fld) => (
                          <div key={fld.key} style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                            <span style={{ fontSize: 11.5, color: 'var(--text-muted)', minWidth: 54 }}>
                              {fld.label}
                            </span>
                            {fld.options && fld.options.length > 0 ? (
                              <select
                                className="field-input"
                                style={{ flex: 1, fontSize: 12 }}
                                value={tmEditDraft.rulesetIdentity[fld.key] ?? ''}
                                onChange={(e) =>
                                  setTmEditDraft({
                                    ...tmEditDraft,
                                    rulesetIdentity: {
                                      ...tmEditDraft.rulesetIdentity,
                                      [fld.key]: e.target.value,
                                    },
                                  })
                                }
                              >
                                <option value="">（留空）</option>
                                {fld.options.map((o) => (
                                  <option key={o} value={o}>
                                    {o}
                                  </option>
                                ))}
                              </select>
                            ) : (
                              <input
                                className="field-input"
                                style={{ flex: 1, fontSize: 12 }}
                                value={tmEditDraft.rulesetIdentity[fld.key] ?? ''}
                                onChange={(e) =>
                                  setTmEditDraft({
                                    ...tmEditDraft,
                                    rulesetIdentity: {
                                      ...tmEditDraft.rulesetIdentity,
                                      [fld.key]: e.target.value,
                                    },
                                  })
                                }
                              />
                            )}
                          </div>
                        ))}
                        <input
                          className="field-input"
                          style={{ fontSize: 12 }}
                          placeholder="入局契机 / 初识理由"
                          value={tmEditDraft.entryHook}
                          onChange={(e) => setTmEditDraft({ ...tmEditDraft, entryHook: e.target.value })}
                        />
                        <textarea
                          className="field-input"
                          rows={2}
                          style={{ fontSize: 12 }}
                          placeholder="性格与说话风格"
                          value={tmEditDraft.personality}
                          onChange={(e) => setTmEditDraft({ ...tmEditDraft, personality: e.target.value })}
                        />
                        <textarea
                          className="field-input"
                          rows={2}
                          style={{ fontSize: 12 }}
                          placeholder="背景简介"
                          value={tmEditDraft.background}
                          onChange={(e) => setTmEditDraft({ ...tmEditDraft, background: e.target.value })}
                        />
                        <textarea
                          className="field-input"
                          rows={2}
                          style={{ fontSize: 12 }}
                          placeholder="技能列表（格式：话术:65, 说服:60, 侦查:55）"
                          value={tmEditDraft.skillsText}
                          onChange={(e) => setTmEditDraft({ ...tmEditDraft, skillsText: e.target.value })}
                        />
                        <textarea
                          className="field-input"
                          rows={2}
                          style={{ fontSize: 12 }}
                          placeholder="随身物品（每行一件）"
                          value={tmEditDraft.gearText}
                          onChange={(e) => setTmEditDraft({ ...tmEditDraft, gearText: e.target.value })}
                        />
                        <div style={{ display: 'flex', gap: 6, justifyContent: 'flex-end' }}>
                          <button
                            type="button"
                            className="btn-ghost btn-sm"
                            onClick={() => {
                              setEditingTmId(null)
                              setTmEditDraft(null)
                            }}
                          >
                            取消
                          </button>
                          <button
                            type="button"
                            className="btn-primary btn-sm"
                            disabled={teammateBusy}
                            onClick={() => void saveEditTm()}
                          >
                            <Check size={12} /> 保存修改
                          </button>
                        </div>
                      </div>
                    )}
                  </div>
                )}

                {tm.status === 'unmet' && (
                  <div
                    style={{
                      padding: '9px 11px',
                      borderRadius: 'var(--radius-sm)',
                      background: 'rgba(167, 139, 250, 0.1)',
                      border: '1px solid rgba(167, 139, 250, 0.3)',
                      fontSize: 12,
                      lineHeight: 1.55,
                    }}
                  >
                    <strong>陌生人尚未会合：</strong>
                    开场第一幕由 KP 安排自然碰面后自动切为「同行中」，解锁代投、协助与当面交涉；期间仍可在队友 OOC 栏以桌下 PL 视角通气。
                  </div>
                )}

                {tm.pendingDirective && (
                  <div
                    style={{
                      padding: '8px 10px',
                      borderRadius: 'var(--radius-sm)',
                      background: 'color-mix(in srgb, var(--accent) 10%, var(--bg-canvas))',
                      border: '1px solid color-mix(in srgb, var(--accent) 30%, var(--border-subtle))',
                      fontSize: 12,
                    }}
                  >
                    <strong>待带入下一回合指挥：</strong>
                    {tm.pendingDirective}
                  </div>
                )}

                {tm.status === 'dispatched' && tm.dispatchedTask && (
                  <div
                    style={{
                      padding: '9px 11px',
                      borderRadius: 'var(--radius-sm)',
                      background: 'color-mix(in srgb, var(--warn) 10%, var(--bg-canvas))',
                      border: '1px solid color-mix(in srgb, var(--warn) 32%, var(--border-subtle))',
                      fontSize: 12,
                      lineHeight: 1.55,
                    }}
                  >
                    <strong>当前外派：</strong>
                    {tm.dispatchedTask.destination} — {tm.dispatchedTask.goal}
                    {tm.dispatchedTask.expectedReturn && (
                      <div style={{ color: 'var(--text-muted)', marginTop: 2 }}>
                        预计汇合：{tm.dispatchedTask.expectedReturn}（归队时 KP 将按真实技能多步掷骰结算）
                      </div>
                    )}
                  </div>
                )}

                {campaignStatus === 'active' && tm.status !== 'incapacitated' && (
                  <div
                    style={{
                      padding: '10px 11px',
                      borderRadius: 'var(--radius-sm)',
                      background: 'var(--bg-surface)',
                      border: '1px solid var(--border-subtle)',
                      display: 'flex',
                      flexDirection: 'column',
                      gap: 7,
                    }}
                  >
                    <div style={{ fontSize: 11.5, fontWeight: 600, color: 'var(--text-muted)' }}>
                      搭档互动（盲态 OOC · 零剧透）
                    </div>
                    {onOpenTeammateOoc ? (
                      <button
                        type="button"
                        className="btn-primary btn-sm"
                        onClick={onOpenTeammateOoc}
                      >
                        <MessageSquare size={13} />
                        打开队友 OOC 栏（商量话术 / 指挥出面）
                      </button>
                    ) : (
                      <div style={{ display: 'flex', gap: 6 }}>
                        <input
                          className="field-input"
                          style={{ flex: 1, fontSize: 12 }}
                          placeholder="留空让搭档自由盲推，或输入想问的问题…"
                          value={askDraft}
                          onChange={(e) => setAskDraft(e.target.value)}
                        />
                        <button
                          type="button"
                          className="btn-primary btn-sm"
                          disabled={teammateBusy}
                          onClick={() => {
                            if (!onAskTeammate) return
                            const q = askDraft.trim()
                            setAskDraft('')
                            void onAskTeammate(tm.id, q)
                          }}
                        >
                          <Sparkles size={12} />
                          {teammateBusy ? '思考中…' : '问问搭档'}
                        </button>
                      </div>
                    )}
                    {tm.status === 'following' && onPrefillDispatchTeammate && (
                      <button
                        type="button"
                        className="btn-secondary btn-sm"
                        onClick={() => onPrefillDispatchTeammate(tm.name)}
                        title="在输入框填入分头行动指令，由 KP 按技能多步实骰结算"
                      >
                        <Compass size={13} />
                        安排 {tm.name} 分头行动（KP 多步实骰）
                      </button>
                    )}
                  </div>
                )}

                <div
                  style={{
                    padding: '10px 12px',
                    borderRadius: 'var(--radius-sm)',
                    background: 'var(--bg-surface)',
                    border: '1px solid var(--border-subtle)',
                    fontSize: 12,
                    lineHeight: 1.6,
                    color: 'var(--text-secondary)',
                  }}
                >
                  <div>
                    <strong style={{ color: 'var(--text-primary)' }}>特长：</strong>
                    {tm.specialty}
                  </div>
                  <div style={{ marginTop: 4 }}>
                    <strong style={{ color: 'var(--text-primary)' }}>性格：</strong>
                    {tm.personality}
                  </div>
                  {tm.entryHook && (
                    <div style={{ marginTop: 4 }}>
                      <strong style={{ color: 'var(--text-primary)' }}>入局契机：</strong>
                      {tm.entryHook}
                    </div>
                  )}
                  {tm.background && (
                    <div style={{ marginTop: 4 }}>
                      <strong style={{ color: 'var(--text-primary)' }}>背景：</strong>
                      {tm.background}
                    </div>
                  )}
                </div>

                {tm.memoryNotes && tm.memoryNotes.length > 0 && (
                  <div className="sheet-block">
                    <div className="sheet-block-title">搭档亲历记忆（小本本）</div>
                    <ul style={{ margin: 0, paddingLeft: 18, fontSize: 12, color: 'var(--text-secondary)', lineHeight: 1.6 }}>
                      {tm.memoryNotes.map((mn) => (
                        <li key={mn.id}>
                          {mn.time ? `[${mn.time}] ` : ''}
                          {mn.text}
                        </li>
                      ))}
                    </ul>
                  </div>
                )}

                <div className="sheet-block">
                  <div className="sheet-block-title">主要技能</div>
                  <div className="skills-grid">
                    {[...tm.skills]
                      .sort((a, b) => b.value - a.value)
                      .map((sk) => (
                        <div key={sk.name} className="skill-pill">
                          <span>{sk.name}</span>
                          <strong className="tabular">{sk.value}</strong>
                        </div>
                      ))}
                  </div>
                </div>

                {tm.gear.length > 0 && (
                  <div className="sheet-block">
                    <div className="sheet-block-title">随身装备</div>
                    <ul style={{ margin: 0, paddingLeft: 18, fontSize: 12, color: 'var(--text-secondary)', lineHeight: 1.6 }}>
                      {tm.gear.map((g, i) => (
                        <li key={i}>{g}</li>
                      ))}
                    </ul>
                  </div>
                )}

                {canEditTeammate && onDeleteTeammate && (
                  <button
                    type="button"
                    className="btn-ghost btn-sm"
                    disabled={teammateBusy}
                    onClick={() => void onDeleteTeammate(tm.id)}
                    style={{ color: 'var(--danger)', alignSelf: 'flex-start' }}
                  >
                    <Trash2 size={13} />
                    移除此搭档
                  </button>
                )}
              </div>
            )
          })() : (
            <>
          {campaignStatus === 'chargen' && !tutorialMode && (
            <input
              ref={fileInputRef}
              type="file"
              accept=".xlsx"
              style={{ display: 'none' }}
              onChange={(e) => {
                const f = e.target.files?.[0]
                if (f) onImportExcel(f)
                e.target.value = ''
              }}
            />
          )}
          <div className="sheet-actions">
            {onDownloadExcel && (
              <button
                className="btn-secondary"
                onClick={onDownloadExcel}
                title="将当前最新角色卡 .xlsx 下载到本机「下载」文件夹"
              >
                <Download size={14} />
                下载 .xlsx
              </button>
            )}
            {!relayTransport.isRemoteMode() && (
              <button
                className="btn-secondary"
                onClick={() => onOpenLocalFile(investigator.excelFileName)}
              >
                <FileSpreadsheet size={14} />
                在 Excel 中打开
              </button>
            )}
            {campaignStatus === 'chargen' && !tutorialMode && (
              <>
                <button
                  className="btn-secondary"
                  onClick={onOpenLinkInvestigator}
                  title="从已有存档中关联调查员 .xlsx 交由 KP 审阅适配性"
                >
                  <Link2 size={14} />
                  关联已有车卡
                </button>
                <button
                  className="btn-secondary"
                  onClick={() => fileInputRef.current?.click()}
                >
                  <Upload size={14} />
                  上传 .xlsx
                </button>
              </>
            )}
          </div>

          <div
            style={{
              padding: '10px 12px',
              borderRadius: 'var(--radius-sm)',
              background: 'var(--bg-surface)',
              border: '1px solid var(--border-subtle)',
              fontSize: 12.5,
            }}
          >
            <div style={{ display: 'flex', justifyContent: 'space-between' }}>
              <strong>
                {investigator.name} · {investigator.age}岁
              </strong>
              <span style={{ color: 'var(--text-muted)' }}>{investigator.era}</span>
            </div>
            <div style={{ color: 'var(--text-secondary)', marginTop: 3 }}>
              {investigator.occupation} · 住地：{investigator.residence}
            </div>
            {(rulesetManifest?.sheet?.identityFields ?? []).length > 0 && (
              <div className="sheet-identity-row">
                {(rulesetManifest?.sheet?.identityFields ?? []).map((f) => {
                  const val = investigator.rulesetData?.identity?.[f.key]
                  if (!val) return null
                  return (
                    <span key={f.key} className="sheet-identity-pill">
                      {f.label}：{val}
                    </span>
                  )
                })}
              </div>
            )}
            <div style={{ color: 'var(--text-muted)', marginTop: 3, fontSize: 11.5 }}>
              信用评级 {investigator.creditRating} · {investigator.cash}
            </div>
          </div>

          <div className="char-grid">
            {charPairs.map(([label, val]) => (
              <div key={label} className="char-cell">
                <span>{label}</span>
                <strong className="tabular">{val}</strong>
                <small className="tabular">
                  {Math.floor(val / 2)} / {Math.floor(val / 5)}
                </small>
              </div>
            ))}
          </div>

          <div className="derived-strip">
            <div className="char-cell">
              <span>伤害加值 DB</span>
              <strong className="tabular">{investigator.vitals.db}</strong>
            </div>
            <div className="char-cell">
              <span>体格 Build</span>
              <strong className="tabular">{investigator.vitals.build}</strong>
            </div>
            <div className="char-cell">
              <span>移动力 MOV</span>
              <strong className="tabular">{investigator.vitals.mov}</strong>
            </div>
            {(rulesetManifest?.sheet?.extraResources ?? [])
              .filter((r) => evalRulesetWhen(r.when, investigator))
              .map((r) => {
                const val = investigator.rulesetData?.extraResources?.[r.key] ?? r.default ?? 0
                return (
                  <div key={r.key} className="char-cell">
                    <span>{r.label}</span>
                    <strong className="tabular">{String(val)}</strong>
                  </div>
                )
              })}
          </div>

          {(rulesetManifest?.sheet?.customSections ?? [])
            .filter((sec) => evalRulesetWhen(sec.when, investigator))
            .map((sec) => {
              const rawVal = investigator.rulesetData?.sections?.[sec.id]
              if (sec.kind === 'status_modes') {
                const curMode = String(rawVal ?? sec.modes?.[0]?.id ?? '')
                const curObj = sec.modes?.find((m) => m.id === curMode)
                return (
                  <div key={sec.id} className="ruleset-section-card">
                    <div className="ruleset-section-head">
                      <strong>{sec.title}</strong>
                    </div>
                    <div className="ruleset-mode-bar">
                      {(sec.modes ?? []).map((m) => (
                        <button
                          key={m.id}
                          type="button"
                          className={`ruleset-mode-btn ${curMode === m.id ? 'active' : ''}`}
                          onClick={() => void onUpdateRulesetSection?.(sec.id, m.id)}
                          title={m.summary || m.label}
                        >
                          {m.label}
                        </button>
                      ))}
                    </div>
                    {curObj?.summary && (
                      <div className="ruleset-section-hint">{curObj.summary}</div>
                    )}
                  </div>
                )
              }

              if (sec.kind === 'abilities') {
                const list = Array.isArray(rawVal) ? (rawVal as Array<Record<string, unknown>>) : []
                const composer = rulesetManifest?.mechanics?.modularComposer
                const showComposer =
                  composer &&
                  !activeTrackHideComposer &&
                  composer.targetSectionId === sec.id &&
                  evalRulesetWhen(composer.when, investigator) &&
                  Boolean(onOpenModularComposer)
                const slotKey = sec.slotResourceKey || 'memorySlots'
                const rawSlotLimit = investigator.rulesetData?.extraResources?.[slotKey]
                const slotLimit =
                  rawSlotLimit !== undefined && !Number.isNaN(Number(rawSlotLimit))
                    ? Number(rawSlotLimit)
                    : undefined
                const swapHours = Number(sec.swapRestHours ?? 0)
                const swapUnlocked = Boolean(investigator.rulesetData?.slotSwapUnlocked?.[sec.id])
                const canSwap =
                  !swapHours || campaignStatus === 'chargen' || swapUnlocked

                const indexed = list.map((ab, origIdx) => ({
                  ab,
                  origIdx,
                  prepared: ab.prepared !== false,
                }))
                const preparedEntries = indexed.filter((x) => x.prepared)
                const reserveEntries = indexed.filter((x) => !x.prepared)
                const hasFreeSlot =
                  slotLimit === undefined || preparedEntries.length < slotLimit

                const togglePrepared = (origIdx: number, nextPrepared: boolean) => {
                  const nextList = list.map((it, i) =>
                    i === origIdx ? { ...it, prepared: nextPrepared } : it
                  )
                  void onUpdateRulesetSection?.(sec.id, nextList)
                }
                const removeReserveItem = (origIdx: number) => {
                  const nextList = list.filter((_, i) => i !== origIdx)
                  void onUpdateRulesetSection?.(sec.id, nextList)
                }

                return (
                  <div key={sec.id} className="ruleset-section-card">
                    <div className="ruleset-section-head">
                      <strong>
                        {sec.title}
                        {slotLimit !== undefined && (
                          <span className="ruleset-slot-count tabular">
                            （已装 {preparedEntries.length} / {slotLimit}）
                          </span>
                        )}
                      </strong>
                      {showComposer && (
                        <button
                          type="button"
                          className="handout-sync-btn"
                          onClick={onOpenModularComposer}
                        >
                          <Sparkles size={11} />
                          构筑
                        </button>
                      )}
                    </div>

                    {swapHours > 0 && campaignStatus !== 'chargen' && (
                      swapUnlocked ? (
                        <div className="ruleset-swap-banner unlocked">
                          <span>长休完成 · 现在可自由卸下或替换槽位</span>
                          {liveMode && onLockSlotSwap && (
                            <button
                              type="button"
                              className="ruleset-cast-btn"
                              onClick={() => void onLockSlotSwap(sec.id)}
                            >
                              锁定槽位
                            </button>
                          )}
                        </div>
                      ) : (
                        <div className="ruleset-swap-banner locked">
                          <span>
                            空槽可直接装入；卸下或替换需长休满 {swapHours} 小时后自动解锁
                          </span>
                        </div>
                      )
                    )}

                    {preparedEntries.length === 0 ? (
                      <div className="ruleset-section-empty">暂未装入能力或法术。</div>
                    ) : (
                      <div className="ruleset-item-list">
                        {preparedEntries.map(({ ab, origIdx }) => {
                          const abName = String(ab.name ?? `项目 #${origIdx + 1}`)
                          const cost = Number(ab.cost ?? 0)
                          const canSpendMp = cost <= investigator.vitals.mp
                          return (
                            <div key={origIdx} className="ruleset-item-row">
                              <div className="ruleset-item-main">
                                <div className="ruleset-item-title">
                                  <strong>{abName}</strong>
                                  {cost > 0 && (
                                    <span className="ruleset-cost-pill tabular">消耗 {cost}</span>
                                  )}
                                </div>
                                {Boolean(ab.components) && (
                                  <div className="ruleset-item-sub">{String(ab.components)}</div>
                                )}
                                {Boolean(ab.effect) && (
                                  <div className="ruleset-item-desc">{String(ab.effect)}</div>
                                )}
                              </div>
                              {liveMode && (
                                <div className="ruleset-item-actions">
                                  {onCastAbility && cost > 0 && (
                                    <>
                                      <button
                                        type="button"
                                        className="ruleset-cast-btn"
                                        disabled={!canSpendMp}
                                        onClick={() =>
                                          void onCastAbility({
                                            name: abName,
                                            cost,
                                            useHpFallback: false,
                                            sectionId: sec.id,
                                            components: ab.components ? String(ab.components) : '',
                                            effect: ab.effect ? String(ab.effect) : '',
                                          })
                                        }
                                        title={canSpendMp ? `挂载到输入框，随本轮行动施放（消耗 ${cost} 点魔力）` : '当前魔力不足'}
                                      >
                                        施放
                                      </button>
                                      {sec.allowHpFallback && !canSpendMp && (
                                        <button
                                          type="button"
                                          className="ruleset-cast-btn danger"
                                          onClick={() =>
                                            void onCastAbility({
                                              name: abName,
                                              cost,
                                              useHpFallback: true,
                                              sectionId: sec.id,
                                              components: ab.components ? String(ab.components) : '',
                                              effect: ab.effect ? String(ab.effect) : '',
                                            })
                                          }
                                          title="挂载到输入框：奋力一搏（消耗等量体力替代魔力值发动）"
                                        >
                                          <Flame size={11} />
                                          以血代蓝
                                        </button>
                                      )}
                                    </>
                                  )}
                                  {onUpdateRulesetSection && canSwap && (
                                    <button
                                      type="button"
                                      className="ruleset-cast-btn muted"
                                      onClick={() => togglePrepared(origIdx, false)}
                                      title="从槽位卸下并保留到备用笔记"
                                    >
                                      卸下
                                    </button>
                                  )}
                                </div>
                              )}
                            </div>
                          )
                        })}
                      </div>
                    )}

                    {reserveEntries.length > 0 && (
                      <div className="ruleset-reserve-block">
                        <div className="ruleset-reserve-head">
                          备用 / 已知笔记（未装槽 · {reserveEntries.length}）
                        </div>
                        <div className="ruleset-item-list">
                          {reserveEntries.map(({ ab, origIdx }) => {
                            const abName = String(ab.name ?? `备用 #${origIdx + 1}`)
                            const cost = Number(ab.cost ?? 0)
                            return (
                              <div key={origIdx} className="ruleset-item-row reserve">
                                <div className="ruleset-item-main">
                                  <div className="ruleset-item-title">
                                    <strong>{abName}</strong>
                                    {cost > 0 && (
                                      <span className="ruleset-cost-pill tabular">消耗 {cost}</span>
                                    )}
                                  </div>
                                  {Boolean(ab.components) && (
                                    <div className="ruleset-item-sub">{String(ab.components)}</div>
                                  )}
                                  {Boolean(ab.effect) && (
                                    <div className="ruleset-item-desc">{String(ab.effect)}</div>
                                  )}
                                </div>
                                {liveMode && onUpdateRulesetSection && (
                                  <div className="ruleset-item-actions">
                                    <button
                                      type="button"
                                      className="ruleset-cast-btn"
                                      disabled={!hasFreeSlot}
                                      onClick={() => togglePrepared(origIdx, true)}
                                      title={
                                        hasFreeSlot
                                          ? '装入空槽位以备实战施放'
                                          : swapHours > 0
                                            ? `当前槽位已满，请先卸下或长休满 ${swapHours} 小时后换槽`
                                            : '当前槽位已满'
                                      }
                                    >
                                      装槽
                                    </button>
                                    <button
                                      type="button"
                                      className="ruleset-cast-btn muted"
                                      onClick={() => removeReserveItem(origIdx)}
                                      title="从备用笔记中移除"
                                    >
                                      删除
                                    </button>
                                  </div>
                                )}
                              </div>
                            )
                          })}
                        </div>
                      </div>
                    )}
                  </div>
                )
              }

              if (sec.kind === 'traits') {
                const list = Array.isArray(rawVal) ? (rawVal as Array<Record<string, unknown>>) : []
                return (
                  <div key={sec.id} className="ruleset-section-card">
                    <div className="ruleset-section-head">
                      <strong>{sec.title}</strong>
                    </div>
                    {list.length === 0 ? (
                      <div className="ruleset-section-empty">尚未登记。</div>
                    ) : (
                      <div className="ruleset-item-list">
                        {list.map((tr, idx) => (
                          <div key={idx} className="ruleset-item-row">
                            <div className="ruleset-item-main">
                              <div className="ruleset-item-title">
                                <strong>{String(tr.name ?? `特质 #${idx + 1}`)}</strong>
                                {Boolean(tr.category) && (
                                  <span className="ruleset-kb-cat">{String(tr.category)}</span>
                                )}
                              </div>
                              {Boolean(tr.effect) && (
                                <div className="ruleset-item-desc">{String(tr.effect)}</div>
                              )}
                              {Boolean(tr.cooldownNote) && (
                                <div className="ruleset-item-sub">{String(tr.cooldownNote)}</div>
                              )}
                            </div>
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                )
              }

              return null
            })}

          <div className="inventory-card">
            <button
              type="button"
              className="inventory-header"
              onClick={() => setInventoryOpen((v) => !v)}
            >
              <span className="inventory-header-left">
                <Briefcase size={13} className="muted-icon" />
                <strong>随身与存放物品</strong>
              </span>
              <span className="inventory-header-right tabular">
                随身 {(investigator.gear ?? []).length} · 存放{' '}
                {(investigator.stashedGear ?? []).length}
                {inventoryOpen ? <ChevronDown size={13} /> : <ChevronRight size={13} />}
              </span>
            </button>

            {inventoryOpen && (
              <div className="inventory-body">
                <div className="inventory-section">
                  <div className="inventory-subhead-row">
                    <span className="inventory-subhead">随身携带</span>
                    <span className="inventory-subhead-hint">可多选 · 由 KP 判定并扮演</span>
                  </div>
                  {(() => {
                    const currentGear = investigator.gear ?? []
                    const activeSelectedGear = selectedGearItems.filter((g) =>
                      currentGear.includes(g)
                    )
                    return (
                      <>
                        {activeSelectedGear.length > 0 && (
                          <form
                            className="inventory-batch-bar animate-entry"
                            onSubmit={(e) => {
                              e.preventDefault()
                              if (inventoryTransferLocked) return
                              onRequestInventoryTransfer(
                                'stash',
                                activeSelectedGear,
                                batchStashLoc.trim()
                              )
                              setSelectedGearItems([])
                              setBatchStashLoc('')
                              setStashingIdx(null)
                            }}
                          >
                            <div className="inventory-batch-top">
                              <span className="notebook-select-count">
                                已勾 {activeSelectedGear.length} 件随身物品
                              </span>
                              <button
                                type="button"
                                className="notebook-select-clear"
                                onClick={() => {
                                  setSelectedGearItems([])
                                  setBatchStashLoc('')
                                }}
                              >
                                清空
                              </button>
                            </div>
                            <div className="inventory-batch-form-row">
                              <input
                                className="field-input"
                                placeholder="放在哪儿？（留空则放手边/此处）"
                                value={batchStashLoc}
                                onChange={(e) => setBatchStashLoc(e.target.value)}
                                disabled={inventoryTransferLocked}
                              />
                              <button
                                type="submit"
                                className="notebook-select-go"
                                disabled={inventoryTransferLocked}
                                title={
                                  inventoryTransferLocked
                                    ? inventoryTransferLockReason || '当前状态暂不可整理物品'
                                    : '向主对话提交，由 KP 判断此刻能否放下并扮演'
                                }
                              >
                                放他处
                              </button>
                            </div>
                          </form>
                        )}
                        {currentGear.length === 0 ? (
                          <div className="inventory-empty">暂无随身记录</div>
                        ) : (
                          <div className="inventory-list">
                            {currentGear.map((item, idx) => {
                              const isChecked = activeSelectedGear.includes(item)
                              return (
                                <div key={`${item}-${idx}`} className="inventory-item-wrap">
                                  <div
                                    className={`inventory-row ${isChecked ? 'selected' : ''}`}
                                  >
                                    <button
                                      type="button"
                                      className={`inventory-check-btn ${
                                        isChecked ? 'checked' : ''
                                      }`}
                                      onClick={() =>
                                        setSelectedGearItems((prev) =>
                                          prev.includes(item)
                                            ? prev.filter((x) => x !== item)
                                            : [...prev, item]
                                        )
                                      }
                                      title={isChecked ? '取消勾选' : '勾选后批量放他处'}
                                    >
                                      {isChecked && <Check size={10} />}
                                    </button>
                                    <span className="inventory-item-name">{item}</span>
                                    <div className="inventory-row-actions">
                                      <button
                                        type="button"
                                        className="inventory-action-btn"
                                        disabled={inventoryTransferLocked}
                                        onClick={() => {
                                          if (stashingIdx === idx) {
                                            setStashingIdx(null)
                                          } else {
                                            setStashingIdx(idx)
                                            setStashLocInput('')
                                          }
                                        }}
                                        title={
                                          inventoryTransferLocked
                                            ? inventoryTransferLockReason || '当前状态暂不可切换'
                                            : '请求 KP 判定能否放到他处并扮演'
                                        }
                                      >
                                        放他处
                                      </button>
                                      <button
                                        type="button"
                                        className="inventory-action-btn danger"
                                        onClick={() => {
                                          const nextGear = currentGear.filter(
                                            (_, i) => i !== idx
                                          )
                                          setSelectedGearItems((prev) =>
                                            prev.filter((x) => x !== item)
                                          )
                                          onUpdateInventory(
                                            nextGear,
                                            investigator.stashedGear ?? []
                                          )
                                        }}
                                        title="移除（已消耗/已转交）"
                                      >
                                        <X size={11} />
                                      </button>
                                    </div>
                                  </div>
                                  {stashingIdx === idx && (
                                    <form
                                      className="inventory-stash-form"
                                      onSubmit={(e) => {
                                        e.preventDefault()
                                        if (inventoryTransferLocked) return
                                        onRequestInventoryTransfer(
                                          'stash',
                                          [item],
                                          stashLocInput.trim()
                                        )
                                        setSelectedGearItems((prev) =>
                                          prev.filter((x) => x !== item)
                                        )
                                        setStashingIdx(null)
                                        setStashLocInput('')
                                      }}
                                    >
                                      <input
                                        className="field-input"
                                        autoFocus
                                        placeholder="放在哪儿？（留空则放手边/此处）"
                                        value={stashLocInput}
                                        onChange={(e) => setStashLocInput(e.target.value)}
                                        disabled={inventoryTransferLocked}
                                      />
                                      <button
                                        type="submit"
                                        className="btn-secondary btn-sm"
                                        style={{ flex: 'none' }}
                                        disabled={inventoryTransferLocked}
                                      >
                                        提交 KP
                                      </button>
                                    </form>
                                  )}
                                </div>
                              )
                            })}
                          </div>
                        )}
                      </>
                    )
                  })()}
                </div>

                <div className="inventory-section">
                  <div className="inventory-subhead-row">
                    <span className="inventory-subhead">存放他处（非随身）</span>
                  </div>
                  {(() => {
                    const currentStash = investigator.stashedGear ?? []
                    const stashNames = new Set(currentStash.map((s) => s.item))
                    const activeSelectedStash = selectedStashItems.filter((s) =>
                      stashNames.has(s)
                    )
                    return (
                      <>
                        {activeSelectedStash.length > 0 && (
                          <div className="inventory-batch-bar animate-entry">
                            <div className="inventory-batch-top">
                              <span className="notebook-select-count">
                                已勾 {activeSelectedStash.length} 件存放物品
                              </span>
                              <div className="inventory-batch-btns">
                                <button
                                  type="button"
                                  className="notebook-select-go"
                                  disabled={inventoryTransferLocked}
                                  onClick={() => {
                                    if (inventoryTransferLocked) return
                                    onRequestInventoryTransfer('retrieve', activeSelectedStash)
                                    setSelectedStashItems([])
                                  }}
                                  title={
                                    inventoryTransferLocked
                                      ? inventoryTransferLockReason || '当前状态暂不可整理物品'
                                      : '向主对话提交，由 KP 判断此刻能否取回带在身上并扮演'
                                  }
                                >
                                  带回身上
                                </button>
                                <button
                                  type="button"
                                  className="notebook-select-clear"
                                  onClick={() => setSelectedStashItems([])}
                                >
                                  清空
                                </button>
                              </div>
                            </div>
                          </div>
                        )}
                        {currentStash.length === 0 ? (
                          <div className="inventory-empty">暂无寄放他处的物品</div>
                        ) : (
                          <div className="inventory-list">
                            {currentStash.map((entry, idx) => {
                              const isChecked = activeSelectedStash.includes(entry.item)
                              return (
                                <div
                                  key={`${entry.item}-${idx}`}
                                  className={`inventory-row stashed ${
                                    isChecked ? 'selected' : ''
                                  }`}
                                >
                                  <button
                                    type="button"
                                    className={`inventory-check-btn ${
                                      isChecked ? 'checked' : ''
                                    }`}
                                    style={{ marginTop: 2 }}
                                    onClick={() =>
                                      setSelectedStashItems((prev) =>
                                        prev.includes(entry.item)
                                          ? prev.filter((x) => x !== entry.item)
                                          : [...prev, entry.item]
                                      )
                                    }
                                    title={isChecked ? '取消勾选' : '勾选后批量带回身上'}
                                  >
                                    {isChecked && <Check size={10} />}
                                  </button>
                                  <div className="inventory-stashed-main">
                                    <span className="inventory-item-name">{entry.item}</span>
                                    <div className="inventory-stashed-meta">
                                      <span className="inventory-loc-pill">
                                        <MapPin size={10} />
                                        {entry.location}
                                      </span>
                                      {entry.note && (
                                        <span className="inventory-note-text">
                                          {entry.note}
                                        </span>
                                      )}
                                    </div>
                                  </div>
                                  <div className="inventory-row-actions">
                                    <button
                                      type="button"
                                      className="inventory-action-btn"
                                      disabled={inventoryTransferLocked}
                                      onClick={() => {
                                        if (inventoryTransferLocked) return
                                        onRequestInventoryTransfer('retrieve', [entry.item])
                                        setSelectedStashItems((prev) =>
                                          prev.filter((x) => x !== entry.item)
                                        )
                                      }}
                                      title={
                                        inventoryTransferLocked
                                          ? inventoryTransferLockReason || '当前状态暂不可切换'
                                          : '请求 KP 判定能否取回带身上并扮演'
                                      }
                                    >
                                      带身上
                                    </button>
                                    <button
                                      type="button"
                                      className="inventory-action-btn danger"
                                      onClick={() => {
                                        const nextStash = currentStash.filter(
                                          (_, i) => i !== idx
                                        )
                                        setSelectedStashItems((prev) =>
                                          prev.filter((x) => x !== entry.item)
                                        )
                                        onUpdateInventory(investigator.gear ?? [], nextStash)
                                      }}
                                      title="移除（已消耗/已转交）"
                                    >
                                      <X size={11} />
                                    </button>
                                  </div>
                                </div>
                              )
                            })}
                          </div>
                        )}
                      </>
                    )
                  })()}
                </div>
              </div>
            )}
          </div>

          <div className="field-group">
            <input
              className="field-input"
              placeholder="筛选技能名称或分类（如：侦查、交涉、学术）…"
              value={skillQuery}
              onChange={(e) => setSkillQuery(e.target.value)}
            />
          </div>

          <div className="skill-list">
            {filteredSkills.map((sk) => (
              <div key={sk.name} className="skill-row">
                <span
                  className={`skill-tick ${sk.ticked ? 'checked' : ''}`}
                  title={sk.ticked ? '本局已成功使用，幕间可成长' : '未打勾'}
                >
                  {sk.ticked && <Check size={10} strokeWidth={3} />}
                </span>
                <span>{sk.name}</span>
                <strong className="tabular" style={{ textAlign: 'right' }}>
                  {sk.value}
                </strong>
                <span
                  className="tabular"
                  style={{ fontSize: 11, color: 'var(--text-muted)', textAlign: 'right' }}
                >
                  {Math.floor(sk.value / 2)} / {Math.floor(sk.value / 5)}
                </span>
              </div>
            ))}
          </div>

          <div style={{ marginTop: 4 }}>
            <div
              style={{
                fontSize: 11.5,
                fontWeight: 600,
                color: 'var(--text-muted)',
                marginBottom: 8,
                letterSpacing: '0.05em',
              }}
            >
              调查员背景档案
            </div>
            <div className="backstory-list">
              {investigator.backstory.map((b) => (
                <div key={b.label} className="backstory-item">
                  <span>{b.label}</span>
                  <p>{b.value}</p>
                </div>
              ))}
            </div>
          </div>
            </>
          )}
        </div>
      )}

      {zoomedSketch && (
        <div
          className="modal-backdrop"
          style={{ zIndex: 95 }}
          onClick={() => setZoomedSketch(null)}
        >
          <div
            className="sketch-lightbox animate-entry"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="sketch-lightbox-head">
              <strong>{zoomedSketch.title}</strong>
              <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                <button
                  type="button"
                  className="map-zoom-step-btn"
                  onClick={() => updateSketchTransform(sketchZoomRef.current * 0.8, sketchPanRef.current)}
                  title="缩小"
                >
                  −
                </button>
                <button
                  type="button"
                  className="map-zoom-reset"
                  style={{ position: 'static' }}
                  onClick={() => updateSketchTransform(1, { x: 0, y: 0 })}
                  title="重置缩放"
                >
                  {Math.round(sketchZoom * 100)}%
                </button>
                <button
                  type="button"
                  className="map-zoom-step-btn"
                  onClick={() => updateSketchTransform(sketchZoomRef.current * 1.25, sketchPanRef.current)}
                  title="放大"
                >
                  +
                </button>
                <button
                  className="icon-btn"
                  onClick={() => setZoomedSketch(null)}
                  title="关闭预览"
                >
                  <X size={16} />
                </button>
              </div>
            </div>
            <div
              className="archival-paper sketch-lightbox-body sketch-lightbox-pannable"
              onWheel={(ev) => {
                ev.preventDefault()
                const factor = ev.deltaY < 0 ? 1.15 : 0.87
                updateSketchTransform(sketchZoomRef.current * factor, sketchPanRef.current)
              }}
              onPointerDown={(ev) => {
                sketchPointersRef.current.set(ev.pointerId, { x: ev.clientX, y: ev.clientY })
                try {
                  ev.currentTarget.setPointerCapture(ev.pointerId)
                } catch {
                  // ignore
                }
                if (sketchPointersRef.current.size >= 2) {
                  const pts = Array.from(sketchPointersRef.current.values())
                  sketchPanStartRef.current = null
                  sketchPinchRef.current = {
                    startDist: Math.max(8, Math.hypot(pts[1].x - pts[0].x, pts[1].y - pts[0].y)),
                    startZoom: sketchZoomRef.current,
                    startMidX: (pts[0].x + pts[1].x) / 2,
                    startMidY: (pts[0].y + pts[1].y) / 2,
                    origPanX: sketchPanRef.current.x,
                    origPanY: sketchPanRef.current.y,
                  }
                } else {
                  sketchPanStartRef.current = {
                    startX: ev.clientX,
                    startY: ev.clientY,
                    origX: sketchPanRef.current.x,
                    origY: sketchPanRef.current.y,
                  }
                }
              }}
              onPointerMove={(ev) => {
                if (sketchPointersRef.current.has(ev.pointerId)) {
                  sketchPointersRef.current.set(ev.pointerId, { x: ev.clientX, y: ev.clientY })
                }
                if (sketchPinchRef.current && sketchPointersRef.current.size >= 2) {
                  const pts = Array.from(sketchPointersRef.current.values())
                  const currDist = Math.max(8, Math.hypot(pts[1].x - pts[0].x, pts[1].y - pts[0].y))
                  const midX = (pts[0].x + pts[1].x) / 2
                  const midY = (pts[0].y + pts[1].y) / 2
                  const p = sketchPinchRef.current
                  const nextZ = Math.max(0.5, Math.min(4.0, p.startZoom * (currDist / p.startDist)))
                  const r = ev.currentTarget.getBoundingClientRect()
                  const cx = p.startMidX - (r.left + r.width / 2)
                  const cy = p.startMidY - (r.top + r.height / 2)
                  const ratio = nextZ / p.startZoom
                  updateSketchTransform(nextZ, {
                    x: p.origPanX * ratio + (midX - p.startMidX) + cx * (1 - ratio),
                    y: p.origPanY * ratio + (midY - p.startMidY) + cy * (1 - ratio),
                  })
                } else if (sketchPanStartRef.current) {
                  const ps = sketchPanStartRef.current
                  updateSketchTransform(sketchZoomRef.current, {
                    x: ps.origX + (ev.clientX - ps.startX),
                    y: ps.origY + (ev.clientY - ps.startY),
                  })
                }
              }}
              onPointerUp={(ev) => {
                sketchPointersRef.current.delete(ev.pointerId)
                try {
                  if (ev.currentTarget.hasPointerCapture(ev.pointerId)) {
                    ev.currentTarget.releasePointerCapture(ev.pointerId)
                  }
                } catch {
                  // ignore
                }
                if (sketchPointersRef.current.size < 2) {
                  sketchPinchRef.current = null
                  const rem = Array.from(sketchPointersRef.current.values())[0]
                  sketchPanStartRef.current = rem
                    ? {
                        startX: rem.x,
                        startY: rem.y,
                        origX: sketchPanRef.current.x,
                        origY: sketchPanRef.current.y,
                      }
                    : null
                }
              }}
              onPointerCancel={(ev) => {
                sketchPointersRef.current.delete(ev.pointerId)
                if (sketchPointersRef.current.size < 2) {
                  sketchPinchRef.current = null
                  sketchPanStartRef.current = null
                }
              }}
            >
              <div
                className="sketch-lightbox-canvas"
                style={{
                  transform: `translate(${sketchPan.x}px, ${sketchPan.y}px) scale(${sketchZoom})`,
                  transformOrigin: 'center center',
                }}
                dangerouslySetInnerHTML={{ __html: zoomedSketch.svg }}
              />
            </div>
          </div>
        </div>
      )}
    </aside>
  )
}
