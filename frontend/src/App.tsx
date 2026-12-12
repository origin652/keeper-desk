import { useCallback, useEffect, useRef, useState } from 'react'
import {
  PanelLeft,
  FolderOpen,
  Sun,
  Moon,
  ArrowUp,
  Clock,
  CloudRain,
  Dices,
  Brain,
  Swords,
  EyeOff,
  Newspaper,
  Compass,
  MoreHorizontal,
  MoreVertical,
  Minimize2,
  BookMarked,
  BookOpen,
  ChevronDown,
  Feather,
  ScrollText,
  Archive,
  X,
  Cloud,
  CloudOff,
  AlertTriangle,
  RefreshCw,
  Link2,
  Upload,
  ShieldCheck,
  GraduationCap,
  Loader2,
  Lock,
  Unlock,
  Monitor,
  Wifi,
  WifiOff,
  Users,
} from 'lucide-react'
import { Sidebar } from './components/Sidebar'
import { RemoteConnectScreen } from './components/RemoteConnectScreen'
import {
  isDesktopCapableRuntime,
  relayTransport,
  type CampaignWsHandle,
  type RemoteRelayStatus,
} from './services/relayTransport'
import { ChatStream } from './components/ChatStream'
import { CaseFileDrawer, type AuxTabKey } from './components/CaseFileDrawer'
import { TeammateOocPanel } from './components/TeammateOocPanel'
import { NewCampaignModal, type NewCampaignOptions } from './components/NewCampaignModal'
import { RulesetManagerModal } from './components/RulesetManagerModal'
import {
  ModularComposerModal,
  type ComposedAbilityPayload,
} from './components/ModularComposerModal'
import { PrequelLoader } from './components/PrequelLoader'
import { AcpAuthModal } from './components/AcpAuthModal'
import { SyncModal } from './components/SyncModal'
import { NovelModal } from './components/NovelModal'
import { LinkInvestigatorModal } from './components/LinkInvestigatorModal'
import { WelcomeNoticeModal, shouldShowWelcomeNotice } from './components/WelcomeNoticeModal'
import { SelectionNotePopover } from './components/SelectionNotePopover'
import {
  DEMO_CAMPAIGNS,
  DEMO_HANDOUTS,
  DEMO_INVESTIGATOR,
  EXTRA_DEMO_HANDOUT,
  INITIAL_STREAM,
} from './data/demoCampaign'
import {
  api,
  type AcpAuthStatus,
  type AcpQuotaResponse,
  type CampaignSnapshot,
  type NovelProgress,
  type NovelRecord,
  type PrequelDownloadPrompt,
  type PrequelStatusSnapshot,
  type SyncRemoteUpdate,
  type SyncStatusResponse,
} from './services/api'
import { formatBucketTooltip, quotaTone, selectQuotaGroup } from './utils/quotaFormat'
import type {
  CampaignSummary,
  CharacterBoard,
  DiceRollRecord,
  HandoutItem,
  InvestigatorSheet,
  MadnessBoutState,
  MapBoard,
  MapChatMessage,
  PendingDiceRequest,
  PlayerNote,
  RulesetManifest,
  StashedItem,
  StreamEntry,
  TeammateOocMessage,
  TeammateRecommendation,
  TeammateRelationship,
  ThemeMode,
  UndoStatus,
  VirtualTeammate,
} from './types/trpg'

const EMPTY_CHARACTER_BOARD: CharacterBoard = { characters: [], relations: [] }
const EMPTY_MAP_BOARD: MapBoard = {
  currentLocationId: '',
  currentRoomId: '',
  nodes: [],
  edges: [],
  indoors: {},
}
const EMPTY_CAMPAIGN: CampaignSummary = {
  id: '',
  title: '尚未打开存档',
  era: '—',
  location: '—',
  inGameTime: '—',
  weather: '—',
  status: 'active',
  investigatorName: '—',
}

const DEMO_IDS = new Set(DEMO_CAMPAIGNS.map((c) => c.id))

const THEME_STORAGE_KEY = 'keeper-desk-theme'
const SHOW_DEMO_STORAGE_KEY = 'keeper-desk-show-demos'

export function App() {
  const [theme, setTheme] = useState<ThemeMode>(() => {
    try {
      const saved = window.localStorage.getItem(THEME_STORAGE_KEY)
      if (saved === 'light' || saved === 'dark') return saved
    } catch {
      // ignore storage errors
    }
    return 'dark'
  })
  const [sidebarCollapsed, setSidebarCollapsed] = useState(
    () => typeof window !== 'undefined' && window.innerWidth < 1100
  )
  const [auxOpen, setAuxOpen] = useState(
    () => typeof window === 'undefined' || window.innerWidth >= 900
  )
  const [remoteStatus, setRemoteStatus] = useState<RemoteRelayStatus>(() =>
    relayTransport.getStatus()
  )
  const [remoteBootstrapTick, setRemoteBootstrapTick] = useState(0)
  const [welcomeNoticeOpen, setWelcomeNoticeOpen] = useState(() => shouldShowWelcomeNotice())
  const [auxTab, setAuxTab] = useState<AuxTabKey>('handouts')
  const [selectedHandoutId, setSelectedHandoutId] = useState<string | null>(
    DEMO_HANDOUTS[0].id
  )
  const [selectedHandoutIdsForSend, setSelectedHandoutIdsForSend] = useState<string[]>([])
  const [notes, setNotes] = useState<PlayerNote[]>([])
  const [selectedNoteIds, setSelectedNoteIds] = useState<string[]>([])
  const [characterBoard, setCharacterBoard] = useState<CharacterBoard>(EMPTY_CHARACTER_BOARD)
  const [characterRefreshing, setCharacterRefreshing] = useState(false)
  const [handoutRefreshing, setHandoutRefreshing] = useState(false)
  const [mapBoard, setMapBoard] = useState<MapBoard>(EMPTY_MAP_BOARD)
  const [mapSupplementing, setMapSupplementing] = useState(false)
  const [mapChat, setMapChat] = useState<MapChatMessage[]>([])
  const [streamingMapMsg, setStreamingMapMsg] = useState<{
    id: string
    text: string
  } | null>(null)
  const [mapLoading, setMapLoading] = useState(false)
  const [madnessBout, setMadnessBout] = useState<MadnessBoutState | null>(null)
  const [madnessSubmitting, setMadnessSubmitting] = useState(false)
  const [showDemoCampaigns, setShowDemoCampaigns] = useState<boolean>(() => {
    try {
      return window.localStorage.getItem(SHOW_DEMO_STORAGE_KEY) === 'true'
    } catch {
      return false
    }
  })
  const [demoMenuOpen, setDemoMenuOpen] = useState(false)

  const [backendOnline, setBackendOnline] = useState(false)
  const [acpStatus, setAcpStatus] = useState<AcpAuthStatus | null>(null)
  const [quota, setQuota] = useState<AcpQuotaResponse | null>(null)
  const [quotaRefreshing, setQuotaRefreshing] = useState(false)
  const [campaigns, setCampaigns] = useState<CampaignSummary[]>([])
  const [activeCampaignId, setActiveCampaignId] = useState<string>('')
  const [investigator, setInvestigator] = useState<InvestigatorSheet>(DEMO_INVESTIGATOR)
  const [handouts, setHandouts] = useState<HandoutItem[]>([])
  const [entries, setEntries] = useState<StreamEntry[]>([])
  const [undoStatus, setUndoStatus] = useState<UndoStatus | null>(null)
  const [undoing, setUndoing] = useState(false)

  const [inputText, setInputText] = useState('')
  const [stagedCast, setStagedCast] = useState<{
    name: string
    cost: number
    useHpFallback?: boolean
    sectionId?: string
    components?: string
    effect?: string
  } | null>(null)
  const [stagedCompose, setStagedCompose] = useState<ComposedAbilityPayload | null>(null)
  const [sending, setSending] = useState(false)
  const [backendBusy, setBackendBusy] = useState<{ busy: boolean; reason: string }>({
    busy: false,
    reason: '',
  })
  const [focusStatus, setFocusStatus] = useState<string | null>(null)
  const [streamingKp, setStreamingKp] = useState<{
    id: string
    timestamp: string
    text: string
  } | null>(null)
  const [newCampaignOpen, setNewCampaignOpen] = useState(false)
  const [rulesetModalOpen, setRulesetModalOpen] = useState(false)
  const [composerModalOpen, setComposerModalOpen] = useState(false)
  const [rulesets, setRulesets] = useState<RulesetManifest[]>([])
  const [activeRulesetManifest, setActiveRulesetManifest] = useState<RulesetManifest | null>(null)
  const [acpModalOpen, setAcpModalOpen] = useState(false)
  const [syncModalOpen, setSyncModalOpen] = useState(false)
  const [syncStatus, setSyncStatus] = useState<SyncStatusResponse | null>(null)
  const [npcModelTier, setNpcModelTier] = useState('inherit')
  const [contextUsage, setContextUsage] = useState<{ used: number; size: number }>({
    used: 0,
    size: 1048576,
  })
  const [compacting, setCompacting] = useState(false)
  const [prequelState, setPrequelState] = useState<{
    running: boolean
    preference: string
    useRealEventSearch: boolean
  }>({ running: false, preference: '', useRealEventSearch: true })
  const [prequelStatus, setPrequelStatus] = useState<PrequelStatusSnapshot | null>(null)
  const [prequelResuming, setPrequelResuming] = useState(false)
  const [prequelDiscarding, setPrequelDiscarding] = useState(false)
  const [downloadPrompt, setDownloadPrompt] = useState<PrequelDownloadPrompt | null>(null)
  const [downloadError, setDownloadError] = useState('')
  const [downloadStatusText, setDownloadStatusText] = useState('')
  const lastAutoOpenedDownloadRef = useRef('')
  const [toast, setToast] = useState<string | null>(null)
  const [actMenuOpen, setActMenuOpen] = useState(false)
  const [mobileTopMenuOpen, setMobileTopMenuOpen] = useState(false)
  const [jumpToEntry, setJumpToEntry] = useState<{ id: string; nonce: number } | null>(null)
  const [novelModalOpen, setNovelModalOpen] = useState(false)
  const [novelGenerating, setNovelGenerating] = useState(false)
  const [novelProgress, setNovelProgress] = useState<NovelProgress | null>(null)
  const [lastReadyNovelId, setLastReadyNovelId] = useState<string | null>(null)
  const [directiveModalOpen, setDirectiveModalOpen] = useState(false)
  const [linkInvModalOpen, setLinkInvModalOpen] = useState(false)
  const [teammates, setTeammates] = useState<VirtualTeammate[]>([])
  const [teammateRecommendation, setTeammateRecommendation] =
    useState<TeammateRecommendation | null>(null)
  const [teammateOocMessages, setTeammateOocMessages] = useState<TeammateOocMessage[]>([])
  const [teammateOocOpen, setTeammateOocOpen] = useState(false)
  const [teammateBusy, setTeammateBusy] = useState(false)
  const chargenUploadRef = useRef<HTMLInputElement>(null)
  const [directiveDraft, setDirectiveDraft] = useState('')
  const [savingDirective, setSavingDirective] = useState(false)

  const textareaRef = useRef<HTMLTextAreaElement>(null)
  const menuRef = useRef<HTMLDivElement>(null)
  const actMenuRef = useRef<HTMLDivElement>(null)
  const wsRef = useRef<CampaignWsHandle | null>(null)
  const swipeTouchRef = useRef<{
    x: number
    y: number
    time: number
    ignored: boolean
    hScrollEl: HTMLElement | null
    hScrollLeft: number
  } | null>(null)

  const visibleCampaigns = showDemoCampaigns
    ? [...campaigns, ...DEMO_CAMPAIGNS]
    : campaigns
  const isLiveCampaign =
    backendOnline && Boolean(activeCampaignId) && !DEMO_IDS.has(activeCampaignId)
  const activeCampaign =
    visibleCampaigns.find((c) => c.id === activeCampaignId) ??
    visibleCampaigns[0] ??
    EMPTY_CAMPAIGN

  useEffect(() => {
    try {
      window.localStorage.setItem(SHOW_DEMO_STORAGE_KEY, String(showDemoCampaigns))
    } catch {
      // ignore storage errors
    }
  }, [showDemoCampaigns])

  useEffect(() => {
    document.documentElement.setAttribute('data-theme', theme)
    try {
      window.localStorage.setItem(THEME_STORAGE_KEY, theme)
    } catch {
      // ignore storage errors
    }
    const favicon = document.getElementById('app-favicon') as HTMLLinkElement | null
    if (favicon) {
      favicon.setAttribute('href', theme === 'light' ? '/logo-light.svg' : '/logo-dark.svg')
    }
    const metaTheme = document.getElementById('meta-theme-color')
    if (metaTheme) {
      metaTheme.setAttribute('content', theme === 'light' ? '#fcfcfd' : '#18191b')
    }
    const tauriInvoke = (
      window as unknown as {
        __TAURI__?: {
          core?: { invoke?: (cmd: string, args?: Record<string, unknown>) => Promise<unknown> }
        }
      }
    ).__TAURI__?.core?.invoke
    if (typeof tauriInvoke === 'function') {
      void tauriInvoke('set_app_theme', { theme }).catch(() => {})
    }
    const statusBar = (
      window as unknown as {
        Capacitor?: {
          isNativePlatform?: () => boolean
          Plugins?: {
            StatusBar?: {
              setOverlaysWebView?: (opts: { overlay: boolean }) => Promise<void>
              setStyle?: (opts: { style: 'DARK' | 'LIGHT' }) => Promise<void>
              setBackgroundColor?: (opts: { color: string }) => Promise<void>
            }
          }
        }
      }
    ).Capacitor
    if (statusBar?.isNativePlatform?.() && statusBar.Plugins?.StatusBar) {
      const sb = statusBar.Plugins.StatusBar
      void sb.setOverlaysWebView?.({ overlay: false }).catch(() => {})
      void sb.setStyle?.({ style: theme === 'light' ? 'LIGHT' : 'DARK' }).catch(() => {})
      void sb
        .setBackgroundColor?.({ color: theme === 'light' ? '#fcfcfd' : '#18191b' })
        .catch(() => {})
    }
  }, [theme])

  useEffect(() => {
    const unsub = relayTransport.subscribeStatus((st) => {
      setRemoteStatus((prev) => {
        if (!prev.hostOnline && st.hostOnline) {
          setRemoteBootstrapTick((n) => n + 1)
        }
        return st
      })
    })
    if (relayTransport.isRemoteMode() && relayTransport.isConfigured()) {
      relayTransport.ensureConnected()
    }
    return unsub
  }, [])

  useEffect(() => {
    const onDocClick = (e: MouseEvent) => {
      if (menuRef.current && !menuRef.current.contains(e.target as Node)) {
        setDemoMenuOpen(false)
      }
    }
    document.addEventListener('mousedown', onDocClick)
    return () => document.removeEventListener('mousedown', onDocClick)
  }, [])

  const showToast = useCallback((msg: string) => {
    setToast(msg)
    window.setTimeout(() => {
      setToast((curr) => (curr === msg ? null : curr))
    }, 2800)
  }, [])

  const getAndroidModuleDownloadPlugin = useCallback(() => {
    return (
      window as unknown as {
        Capacitor?: {
          Plugins?: {
            ModuleDownload?: {
              openModuleDownloadWindow: (opts: {
                url: string
                title: string
                campaignId: string
              }) => Promise<void>
              closeModuleDownloadWindow: () => Promise<void>
              readDownloadChunk: (opts: {
                path: string
                offset: number
                length: number
              }) => Promise<{ base64: string; bytesRead: number; totalSize: number; eof: boolean }>
              cleanupDownload: (opts: { path: string }) => Promise<void>
              addListener: (
                eventName: string,
                listenerFunc: (data: Record<string, unknown>) => void
              ) =>
                | { remove: () => Promise<void> | void }
                | Promise<{ remove: () => Promise<void> | void }>
            }
          }
        }
      }
    ).Capacitor?.Plugins?.ModuleDownload
  }, [])

  const openDownloadPopup = useCallback(async (prompt: PrequelDownloadPrompt) => {
    const tauriInvoke = (
      window as unknown as {
        __TAURI__?: {
          core?: { invoke?: (cmd: string, args?: Record<string, unknown>) => Promise<unknown> }
        }
      }
    ).__TAURI__?.core?.invoke
    const isRemote = relayTransport.isRemoteMode()
    if (tauriInvoke) {
      try {
        await tauriInvoke('open_module_download_window', {
          url: prompt.url,
          title: prompt.title,
          targetDir: isRemote ? '' : prompt.targetDir,
          useLocalTemp: isRemote,
          campaignId: prompt.campaignId,
        })
        return
      } catch (err) {
        console.warn('Tauri download popup failed, falling back to browser:', err)
      }
    }
    const androidDl = getAndroidModuleDownloadPlugin()
    if (androidDl?.openModuleDownloadWindow) {
      try {
        await androidDl.openModuleDownloadWindow({
          url: prompt.url,
          title: prompt.title,
          campaignId: prompt.campaignId,
        })
        return
      } catch (err) {
        console.warn('Android in-app download popup failed, falling back to browser:', err)
      }
    }
    window.open(prompt.url, '_blank', 'noopener,noreferrer')
  }, [getAndroidModuleDownloadPlugin])

  // In Desktop Remote Client mode, when the local Tauri download popup finishes saving a CNMods
  // file to the player's PC temp folder, automatically read & upload it over E2EE Relay to the
  // remote Linux/desktop host so the user never has to locate or manually upload the file.
  useEffect(() => {
    const tauriGlobal = (
      window as unknown as {
        __TAURI__?: {
          core?: { invoke?: (cmd: string, args?: Record<string, unknown>) => Promise<unknown> }
          event?: {
            listen?: (
              event: string,
              handler: (ev: {
                payload: { campaignId?: string; path?: string; fileName?: string }
              }) => void
            ) => Promise<() => void>
          }
        }
      }
    ).__TAURI__
    const listen = tauriGlobal?.event?.listen
    const invoke = tauriGlobal?.core?.invoke
    if (!listen || !invoke) return

    let unlisten: (() => void) | null = null
    let disposed = false
    void listen('module-download-finished', (ev) => {
      if (!relayTransport.isRemoteMode()) return
      const payload = ev?.payload
      const cid = String(payload?.campaignId || '').trim()
      const filePath = String(payload?.path || '').trim()
      const fileName = String(payload?.fileName || 'module.bin').trim() || 'module.bin'
      if (!cid || !filePath) return

      setDownloadError('')
      setDownloadStatusText(`已在本机下载完成《${fileName}》，正在加密传给远端主机…`)
      void (async () => {
        try {
          const raw = await invoke('read_and_cleanup_remote_module_download', { path: filePath })
          const bytes =
            raw instanceof ArrayBuffer
              ? new Uint8Array(raw)
              : ArrayBuffer.isView(raw)
                ? new Uint8Array(raw.buffer, raw.byteOffset, raw.byteLength)
                : Array.isArray(raw)
                  ? new Uint8Array(raw as number[])
                  : null
          if (!bytes || bytes.byteLength === 0) {
            throw new Error('未能读取本机下载的模组文件')
          }
          const fileBuf = bytes.buffer.slice(
            bytes.byteOffset,
            bytes.byteOffset + bytes.byteLength
          ) as ArrayBuffer
          const file = new File([fileBuf], fileName)
          await api.uploadModuleDownload(cid, file)
          setDownloadStatusText('已传给远端主机，正在解析模组正文…')
        } catch (err) {
          setDownloadStatusText('')
          setDownloadError(
            `本机下载后自动回传远端主机失败：${err instanceof Error ? err.message : String(err)}（可点击「手动选择已下载文件」重试）`
          )
        }
      })()
    }).then((fn) => {
      if (disposed) {
        fn()
      } else {
        unlisten = fn
      }
    })

    return () => {
      disposed = true
      if (unlisten) unlisten()
    }
  }, [])

  // On Android APK (Capacitor), listen for native in-app WebView download completion,
  // read the cached file in safe 1MB chunks, clean it up, and upload it over E2EE Relay.
  useEffect(() => {
    const androidDl = getAndroidModuleDownloadPlugin()
    if (!androidDl?.addListener) return

    let disposed = false
    let finishHandle: { remove: () => Promise<void> | void } | null = null
    let errHandle: { remove: () => Promise<void> | void } | null = null

    try {
      void Promise.resolve(
        androidDl.addListener('moduleDownloadFinished', (payload) => {
          const cid = String(payload?.campaignId || '').trim()
          const filePath = String(payload?.path || '').trim()
          const fileName = String(payload?.fileName || 'module.zip').trim() || 'module.zip'
          if (!cid || !filePath) return

          setDownloadError('')
          setDownloadStatusText(`已在手机端下载完成《${fileName}》，正在加密传给远端主机…`)
          void (async () => {
            try {
              const parts: BlobPart[] = []
              let offset = 0
              const chunkSize = 1024 * 1024
              while (true) {
                const chunk = await androidDl.readDownloadChunk({
                  path: filePath,
                  offset,
                  length: chunkSize,
                })
                if (chunk.base64) {
                  const binStr = atob(chunk.base64)
                  const arr = new Uint8Array(binStr.length)
                  for (let i = 0; i < binStr.length; i++) {
                    arr[i] = binStr.charCodeAt(i)
                  }
                  parts.push(arr.buffer)
                }
                offset += chunk.bytesRead
                if (chunk.eof || chunk.bytesRead <= 0) break
              }
              if (parts.length === 0) {
                throw new Error('未能读取手机端缓存的模组文件')
              }
              const file = new File(parts, fileName)
              await api.uploadModuleDownload(cid, file)
              setDownloadStatusText('已传给远端主机，正在解析模组正文…')
            } catch (err) {
              setDownloadStatusText('')
              setDownloadError(
                `手机端下载后自动回传失败：${err instanceof Error ? err.message : String(err)}（可点击「手动选择已下载文件」重试）`
              )
            } finally {
              try {
                await androidDl.cleanupDownload({ path: filePath })
              } catch {
                // ignore cleanup errors
              }
            }
          })()
        })
      )
        .then((h) => {
          if (!h) return
          if (disposed) void h.remove?.()
          else finishHandle = h
        })
        .catch(() => {})

      void Promise.resolve(
        androidDl.addListener('moduleDownloadError', (payload) => {
          const msg = String(payload?.error || '下载失败')
          setDownloadStatusText('')
          setDownloadError(`内置弹窗下载出错：${msg}`)
        })
      )
        .then((h) => {
          if (!h) return
          if (disposed) void h.remove?.()
          else errHandle = h
        })
        .catch(() => {})
    } catch (err) {
      console.warn('Failed to attach Android ModuleDownload listeners:', err)
    }

    return () => {
      disposed = true
      try {
        if (finishHandle) void finishHandle.remove?.()
        if (errHandle) void errHandle.remove?.()
      } catch {
        // ignore
      }
    }
  }, [getAndroidModuleDownloadPlugin])

  const openExternalDownloadUrl = useCallback(async (url: string) => {
    const tauriInvoke = (
      window as unknown as {
        __TAURI__?: {
          core?: { invoke?: (cmd: string, args?: Record<string, unknown>) => Promise<unknown> }
        }
      }
    ).__TAURI__?.core?.invoke
    if (tauriInvoke) {
      try {
        await tauriInvoke('open_external_url', { url })
        return
      } catch {
        // fallback below
      }
    }
    window.open(url, '_blank', 'noopener,noreferrer')
  }, [])

  const closeDownloadPopup = useCallback(async () => {
    const tauriInvoke = (
      window as unknown as {
        __TAURI__?: {
          core?: { invoke?: (cmd: string, args?: Record<string, unknown>) => Promise<unknown> }
        }
      }
    ).__TAURI__?.core?.invoke
    if (tauriInvoke) {
      try {
        await tauriInvoke('close_module_download_window')
      } catch {
        // ignore
      }
    }
    const androidDl = getAndroidModuleDownloadPlugin()
    if (androidDl?.closeModuleDownloadWindow) {
      try {
        await androidDl.closeModuleDownloadWindow()
      } catch {
        // ignore
      }
    }
  }, [getAndroidModuleDownloadPlugin])

  const refreshQuota = useCallback(async (force = false) => {
    setQuotaRefreshing(true)
    try {
      const q = await api.getQuotaUsage(force)
      setQuota(q.supported ? q : null)
    } catch {
      // Silently ignore quota errors so unsupported environments stay clean
    } finally {
      setQuotaRefreshing(false)
    }
  }, [])

  const refreshAuth = useCallback(async () => {
    try {
      const st = await api.getAuthStatus()
      setAcpStatus(st)
      setBackendOnline(true)
      if (st.connected) {
        void refreshQuota(true)
      } else {
        setQuota(null)
      }
    } catch {
      setBackendOnline(false)
    }
  }, [refreshQuota])

  const loadLiveCampaign = useCallback(async (cid: string) => {
    try {
      const snap = await api.getCampaign(cid)
      setActiveCampaignId(cid)
      if (snap.meta) {
        setCampaigns((prev) =>
          prev.map((c) => (c.id === cid ? { ...c, ...snap.meta } : c))
        )
      }
      setActMenuOpen(false)
      setMobileTopMenuOpen(false)
      setNovelModalOpen(false)
      setNovelGenerating(false)
      setNovelProgress(null)
      setLastReadyNovelId(null)
      if (snap.investigator) setInvestigator(snap.investigator)
      setTeammates(snap.teammates ?? [])
      setTeammateRecommendation(snap.teammateRecommendation ?? null)
      setTeammateOocMessages(snap.teammateOocMessages ?? [])
      if (!(snap.teammates && snap.teammates.length > 0)) {
        setTeammateOocOpen(false)
      }
      setActiveRulesetManifest(snap.rulesetManifest ?? null)
      if (!snap.rulesetManifest?.ui?.showRulesTab && !snap.rulesetManifest?.hasKnowledgeBase) {
        setAuxTab((prev) => (prev === 'ruleset' ? 'handouts' : prev))
      }
      setHandouts(snap.handouts ?? [])
      setSelectedHandoutId(snap.handouts?.[0]?.id ?? null)
      setSelectedHandoutIdsForSend([])
      setEntries(snap.entries ?? [])
      setUndoStatus(snap.undoStatus ?? null)
      setUndoing(false)
      setNotes(snap.notes ?? [])
      setSelectedNoteIds([])
      setStagedCast(null)
      setStagedCompose(null)
      setCharacterBoard(snap.characterBoard ?? EMPTY_CHARACTER_BOARD)
      setMapBoard(snap.mapBoard ?? EMPTY_MAP_BOARD)
      setMapChat(snap.mapChat ?? [])
      setMadnessBout(snap.madnessBout ?? null)
      setMadnessSubmitting(false)
      setStreamingMapMsg(null)
      setMapLoading(false)
      setStreamingKp(null)
      setFocusStatus(null)
      setBackendBusy(snap.busyState ?? { busy: false, reason: '' })
      setSending(false)
      if (snap.usage) {
        setContextUsage(snap.usage)
      }
      if (snap.models?.availableModels?.length) {
        setAcpStatus((prev) =>
          prev
            ? {
                ...prev,
                availableModels: snap.models!.availableModels,
                currentModelId: snap.models!.currentModelId,
              }
            : prev
        )
      }
      setPrequelState((prev) => ({
        ...prev,
        running: snap.meta.status === 'prequel',
      }))
      setPrequelStatus(snap.meta.status === 'prequel' ? (snap.prequelStatus ?? null) : null)
      setDownloadPrompt(snap.pendingDownload ?? null)
      setDownloadError('')
    } catch (err) {
      showToast(`读取存档失败：${String(err)}`)
    }
  }, [showToast])

  const removeCancelledCampaignFromUi = useCallback(
    (cancelledId: string) => {
      setPrequelState((prev) => ({ ...prev, running: false }))
      setPrequelStatus(null)
      setPrequelResuming(false)
      setPrequelDiscarding(false)
      setDownloadPrompt(null)
      setDownloadError('')
      lastAutoOpenedDownloadRef.current = ''
      setFocusStatus(null)
      void closeDownloadPopup()
      setCampaigns((prev) => {
        const remaining = prev.filter((c) => c.id !== cancelledId)
        if (activeCampaignId === cancelledId) {
          const nextCamp = remaining.find((c) => !c.shelved) ?? remaining[0]
          if (nextCamp) {
            void loadLiveCampaign(nextCamp.id)
          } else {
            setActiveCampaignId('')
            setEntries([])
            setHandouts([])
            setNotes([])
            setCharacterBoard(EMPTY_CHARACTER_BOARD)
          }
        }
        return remaining
      })
    },
    [activeCampaignId, closeDownloadPopup, loadLiveCampaign]
  )

  // Initial backend probe & saved campaign list
  useEffect(() => {
    if (remoteStatus.remoteMode && (!remoteStatus.configured || !remoteStatus.hostOnline)) {
      if (remoteStatus.remoteMode) setBackendOnline(false)
      return
    }
    let cancelled = false
    ;(async () => {
      try {
        await api.checkHealth()
        if (cancelled) return
        setBackendOnline(true)
        const [authSt, listRes, syncSt, rsRes] = await Promise.all([
          api.getAuthStatus(),
          api.listCampaigns(),
          api.getSyncStatus().catch(() => null),
          api.listRulesets().catch(() => ({ rulesets: [] as RulesetManifest[] })),
        ])
        if (cancelled) return
        setAcpStatus(authSt)
        if (rsRes?.rulesets?.length) setRulesets(rsRes.rulesets)
        if (authSt.connected) {
          void refreshQuota(false)
        }
        if (syncSt) setSyncStatus(syncSt)
        if (listRes.campaigns.length > 0) {
          setCampaigns(listRes.campaigns)
          const firstId = (
            listRes.campaigns.find((c) => !c.shelved) ?? listRes.campaigns[0]
          ).id
          await loadLiveCampaign(firstId)
          if (syncSt?.config.configured && syncSt.config.autoSync) {
            void api
              .syncSingleCampaign(firstId)
              .then((r) => {
                if (!cancelled && r.status) setSyncStatus(r.status)
                if (!cancelled && (r.action === 'pulled' || r.action === 'auto_merged')) {
                  void loadLiveCampaign(firstId)
                }
              })
              .catch(() => {})
          }
        } else if (syncSt?.config.configured && syncSt.config.autoSync) {
          void api.checkCloudUpdates().then(() => api.getSyncStatus()).then((s) => {
            if (!cancelled) setSyncStatus(s)
          }).catch(() => {})
        }
      } catch {
        // Stay gracefully in offline preview mode
        setBackendOnline(false)
      }
    })()
    return () => {
      cancelled = true
    }
  }, [loadLiveCampaign, remoteStatus.remoteMode, remoteStatus.configured, remoteStatus.hostOnline, remoteBootstrapTick])

  // WebSocket subscription for active live campaign (with automatic reconnect + resync)
  useEffect(() => {
    if (!isLiveCampaign) {
      wsRef.current?.close()
      wsRef.current = null
      return
    }

    let disposed = false
    let reconnectTimer: number | null = null
    let hasConnectedOnce = false

    const connect = () => {
      if (disposed) return
      const ws = api.connectCampaignWs(activeCampaignId, (type, payload) => {
        if (type === 'focus') {
          setFocusStatus((payload.text as string | null) ?? null)
        } else if (type === 'busy_state_changed') {
          setBackendBusy({
            busy: Boolean(payload.busy),
            reason: String(payload.reason ?? ''),
          })
        } else if (type === 'kp_stream_start') {
          setStreamingKp({
            id: String(payload.id ?? ''),
            timestamp: String(payload.timestamp ?? ''),
            text: '',
          })
        } else if (type === 'kp_chunk') {
          const chunk = String(payload.text ?? '')
          setStreamingKp((prev) =>
            prev
              ? { ...prev, text: prev.text + chunk }
              : { id: `kp-${Date.now()}`, timestamp: '', text: chunk }
          )
        } else if (type === 'kp_stream_end') {
          const finalEntry = payload.entry as StreamEntry | null
          setStreamingKp(null)
          setFocusStatus(null)
          if (finalEntry) {
            setEntries((prev) =>
              prev.some((e) => e.id === finalEntry.id) ? prev : [...prev, finalEntry]
            )
          }
        } else if (type === 'stream_entry') {
          const entry = payload.entry as StreamEntry
          if (entry) {
            setEntries((prev) =>
              prev.some((e) => e.id === entry.id) ? prev : [...prev, entry]
            )
          }
        } else if (type === 'stream_entry_updated') {
          const updated = payload.entry as StreamEntry
          if (updated) {
            setEntries((prev) =>
              prev.map((e) => (e.id === updated.id ? updated : e))
            )
          }
        } else if (type === 'sheet_updated') {
          const inv = payload.investigator as InvestigatorSheet
          if (inv) setInvestigator(inv)
        } else if (type === 'teammates_updated') {
          const tms = payload.teammates as VirtualTeammate[] | undefined
          if (Array.isArray(tms)) {
            setTeammates(tms)
            if (tms.length === 0) setTeammateOocOpen(false)
          }
        } else if (type === 'teammate_ooc_message') {
          const msg = payload.message as TeammateOocMessage | undefined
          if (msg && msg.id) {
            setTeammateOocMessages((prev) =>
              prev.some((m) => m.id === msg.id) ? prev : [...prev, msg]
            )
          }
        } else if (type === 'teammate_ooc_updated') {
          const msgs = payload.messages as TeammateOocMessage[] | undefined
          if (Array.isArray(msgs)) setTeammateOocMessages(msgs)
        } else if (type === 'madness_bout_updated') {
          setMadnessBout((payload.madnessBout as MadnessBoutState | null) ?? null)
          setMadnessSubmitting(false)
        } else if (type === 'character_board_updated') {
          const cb = payload.characterBoard as CharacterBoard | undefined
          if (cb) setCharacterBoard(cb)
        } else if (type === 'map_board_updated') {
          const mb = payload.mapBoard as MapBoard | undefined
          if (mb) setMapBoard(mb)
        } else if (type === 'campaign_meta_updated') {
          const meta = payload.meta as CampaignSummary
          if (meta) {
            setCampaigns((prev) =>
              prev.map((c) => (c.id === meta.id ? { ...c, ...meta } : c))
            )
          }
        } else if (type === 'handout_delivered') {
          const ho = payload.handout as HandoutItem
          const entry = payload.entry as StreamEntry
          if (ho) {
            setHandouts((prev) => [ho, ...prev.filter((h) => h.id !== ho.id)])
            setSelectedHandoutId(ho.id)
            if (ho.possession === 'returned') {
              setSelectedHandoutIdsForSend((prev) => prev.filter((id) => id !== ho.id))
            }
          }
          if (entry) {
            setEntries((prev) =>
              prev.some((e) => e.id === entry.id) ? prev : [...prev, entry]
            )
          }
        } else if (type === 'handout_updated') {
          const ho = payload.handout as HandoutItem
          if (ho) {
            setHandouts((prev) =>
              prev.some((h) => h.id === ho.id)
                ? prev.map((h) => (h.id === ho.id ? { ...h, ...ho } : h))
                : [ho, ...prev]
            )
            if (ho.possession === 'returned') {
              setSelectedHandoutIdsForSend((prev) => prev.filter((id) => id !== ho.id))
            }
          }
        } else if (type === 'handouts_synced') {
          const syncedList = payload.handouts as HandoutItem[] | undefined
          const addedIds = payload.addedIds as string[] | undefined
          if (syncedList) {
            setHandouts(syncedList)
            const returnedSet = new Set(
              syncedList.filter((h) => h.possession === 'returned').map((h) => h.id)
            )
            setSelectedHandoutIdsForSend((prev) => prev.filter((id) => !returnedSet.has(id)))
          }
          if (addedIds?.length) {
            setSelectedHandoutId(addedIds[0])
          }
        } else if (type === 'undo_status_updated') {
          setUndoStatus((payload.undoStatus as UndoStatus | null) ?? null)
        } else if (type === 'turn_undone') {
          const nextEntries = payload.entries as StreamEntry[] | undefined
          if (nextEntries) setEntries(nextEntries)
          setUndoStatus((payload.undoStatus as UndoStatus | null) ?? null)
          setFocusStatus(null)
          setStreamingKp(null)
          setUndoing(false)
        } else if (type === 'prequel_download_needed') {
          const prompt = payload as unknown as PrequelDownloadPrompt
          if (prompt?.url) {
            setDownloadPrompt(prompt)
            setDownloadError('')
            setDownloadStatusText(
              relayTransport.isRemoteMode()
                ? '正在等待当前游玩端下载完成，下载后将自动加密回传给远端主机…'
                : ''
            )
            const dedupKey = `${prompt.campaignId}:${prompt.keyId ?? ''}:${prompt.url}`
            if (lastAutoOpenedDownloadRef.current !== dedupKey) {
              lastAutoOpenedDownloadRef.current = dedupKey
              void openDownloadPopup(prompt)
            }
          }
        } else if (type === 'prequel_download_resolved') {
          setDownloadPrompt(null)
          setDownloadError('')
          setDownloadStatusText('')
          lastAutoOpenedDownloadRef.current = ''
          void closeDownloadPopup()
          const modTitle = String(payload.title ?? payload.fileName ?? '模组')
          showToast(`已自动获取并解析《${modTitle}》，正在继续前传演化…`)
        } else if (type === 'prequel_download_error') {
          setDownloadError(String(payload.message ?? '文件解析失败，请重新下载或手动选择文档'))
        } else if (type === 'prequel_complete') {
          const meta = payload.meta as CampaignSummary
          const newEntries = (payload.entries as StreamEntry[]) ?? []
          const invSheet = payload.investigator as InvestigatorSheet | null | undefined
          const models = payload.models as
            | { availableModels: Array<{ modelId: string; name: string }>; currentModelId: string }
            | undefined
          setPrequelState((prev) => ({ ...prev, running: false }))
          setPrequelStatus(null)
          setPrequelResuming(false)
          setPrequelDiscarding(false)
          setFocusStatus(null)
          setDownloadPrompt(null)
          setDownloadError('')
          lastAutoOpenedDownloadRef.current = ''
          void closeDownloadPopup()
          if (meta) {
            setCampaigns((prev) =>
              prev.map((c) => (c.id === meta.id ? { ...c, ...meta } : c))
            )
          }
          if (newEntries.length) {
            setEntries((prev) => {
              const seen = new Set(prev.map((e) => e.id))
              const fresh = newEntries.filter((e) => !seen.has(e.id))
              return fresh.length ? [...prev, ...fresh] : prev
            })
          }
          if (invSheet) {
            setInvestigator(invSheet)
          }
          if (models?.availableModels?.length) {
            setAcpStatus((prev) =>
              prev
                ? {
                    ...prev,
                    availableModels: models.availableModels,
                    currentModelId: models.currentModelId,
                  }
                : prev
            )
          }
          if (!payload.silentToast) {
            showToast('前传演化完成，进入 KP 指导车卡阶段')
          }
        } else if (type === 'usage_update') {
          const used = Number(payload.used ?? 0)
          const size = Number(payload.size ?? 1048576)
          setContextUsage({ used, size })
        } else if (type === 'quota_updated') {
          const q = payload.quota as AcpQuotaResponse | undefined
          if (q?.supported) setQuota(q)
        } else if (type === 'compaction_done') {
          setCompacting(false)
          const reason = payload.reason === 'auto' ? '已自动' : '已完成'
          const afterK = Math.round(Number(payload.afterUsed ?? 0) / 1000)
          showToast(`${reason}无损整理记忆（当前上下文约 ${afterK}k）`)
        } else if (type === 'map_chat_user') {
          const msg = payload.message as MapChatMessage
          if (msg) {
            setMapChat((prev) =>
              prev.some((m) => m.id === msg.id) ? prev : [...prev, msg]
            )
          }
        } else if (type === 'map_chat_start') {
          setMapLoading(true)
          setStreamingMapMsg({
            id: String(payload.id ?? `map-kp-${Date.now()}`),
            text: '',
          })
        } else if (type === 'map_chat_chunk') {
          const chunk = String(payload.text ?? '')
          setStreamingMapMsg((prev) =>
            prev
              ? { ...prev, text: prev.text + chunk }
              : { id: String(payload.id ?? `map-kp-${Date.now()}`), text: chunk }
          )
        } else if (type === 'map_chat_done') {
          const msg = payload.message as MapChatMessage
          setStreamingMapMsg(null)
          setMapLoading(false)
          if (msg) {
            setMapChat((prev) =>
              prev.some((m) => m.id === msg.id) ? prev : [...prev, msg]
            )
          }
        } else if (type === 'map_chat_error') {
          setStreamingMapMsg(null)
          setMapLoading(false)
          showToast(`地图整理出错：${String(payload.message ?? '未知错误')}`)
        } else if (type === 'novel_progress') {
          setNovelGenerating(true)
          setNovelProgress(payload as unknown as NovelProgress)
        } else if (type === 'novel_ready') {
          const novel = payload.novel as NovelRecord | undefined
          setNovelGenerating(false)
          setNovelProgress(null)
          if (novel?.id) {
            setLastReadyNovelId(novel.id)
            showToast(`结团小说《${novel.title}》已生成！`)
          }
        } else if (type === 'novel_error') {
          setNovelGenerating(false)
          setNovelProgress(null)
          showToast(`结团小说生成失败：${String(payload.message ?? '未知错误')}`)
        } else if (type === 'sync_pulled') {
          const snap = payload.snapshot as CampaignSnapshot | undefined
          if (snap) {
            if (snap.meta) {
              setCampaigns((prev) =>
                prev.map((c) => (c.id === snap.meta.id ? { ...c, ...snap.meta } : c))
              )
            }
            if (snap.investigator) setInvestigator(snap.investigator)
            setTeammates(snap.teammates ?? [])
            setTeammateRecommendation(snap.teammateRecommendation ?? null)
            setTeammateOocMessages(snap.teammateOocMessages ?? [])
            setHandouts(snap.handouts ?? [])
            setEntries(snap.entries ?? [])
            setNotes(snap.notes ?? [])
            setCharacterBoard(snap.characterBoard ?? EMPTY_CHARACTER_BOARD)
            setMapBoard(snap.mapBoard ?? EMPTY_MAP_BOARD)
            setMapChat(snap.mapChat ?? [])
            setMadnessBout(snap.madnessBout ?? null)
          }
          void api.getSyncStatus().then(setSyncStatus).catch(() => {})
          const info = (payload.info as { action?: string; rev?: number } | undefined) ?? {}
          if (info.action === 'auto_merged') {
            showToast(`已自动无冲突合并云端改动（rev #${info.rev ?? ''}）`)
          } else if (info.action === 'pulled') {
            showToast(`已拉取云端增量进度（rev #${info.rev ?? ''}）`)
          }
        } else if (type === 'sync_conflict') {
          void api.getSyncStatus().then(setSyncStatus).catch(() => {})
          showToast('检测到云端双端并发冲突，请点击顶栏「云同步」选择保留方案')
        } else if (type === 'sync_remote_available') {
          const cid = String(payload.campaignId ?? '')
          const upd = payload.update as SyncRemoteUpdate | undefined
          if (cid && upd) {
            setSyncStatus((prev) =>
              prev
                ? {
                    ...prev,
                    remoteUpdates: { ...prev.remoteUpdates, [cid]: upd },
                  }
                : prev
            )
          }
        } else if (type === 'prequel_activity') {
          setPrequelStatus(payload as unknown as PrequelStatusSnapshot)
        } else if (type === 'prequel_cancelled') {
          const cid = String(payload.campaignId ?? activeCampaignId)
          removeCancelledCampaignFromUi(cid)
          showToast('已取消本次开团并清理未完成存档')
        } else if (type === 'prequel_error') {
          const ps = payload.prequelStatus as PrequelStatusSnapshot | undefined
          const msg = String(payload.message ?? '未知错误')
          setPrequelState((prev) => ({ ...prev, running: true }))
          setPrequelResuming(false)
          setPrequelStatus(
            ps && ps.status
              ? ps
              : {
                  status: 'paused',
                  currentAction: '演化已暂停',
                  error: msg,
                }
          )
          setFocusStatus(null)
          setDownloadPrompt(null)
          setDownloadError('')
          lastAutoOpenedDownloadRef.current = ''
          void closeDownloadPopup()
          showToast(`前传演化中断已暂停：${msg}`)
        } else if (type === 'error') {
          setFocusStatus(null)
          showToast(`KP 执行出错：${String(payload.message ?? '未知错误')}`)
        }
      })

      ws.onopen = () => {
        if (hasConnectedOnce && !disposed) {
          // Resync any messages and status persisted while the socket was temporarily disconnected
          void api
            .getCampaign(activeCampaignId)
            .then((snap) => {
              if (disposed) return
              if (snap.meta) {
                setCampaigns((prev) =>
                  prev.map((c) => (c.id === activeCampaignId ? { ...c, ...snap.meta } : c))
                )
                setPrequelState((prev) => ({
                  ...prev,
                  running: snap.meta.status === 'prequel',
                }))
                setPrequelStatus(snap.meta.status === 'prequel' ? (snap.prequelStatus ?? null) : null)
              }
              if (snap.busyState) {
                setBackendBusy(snap.busyState)
              }
              if (snap.investigator) setInvestigator(snap.investigator)
              setTeammates(snap.teammates ?? [])
              setTeammateRecommendation(snap.teammateRecommendation ?? null)
              setTeammateOocMessages(snap.teammateOocMessages ?? [])
              setHandouts(snap.handouts ?? [])
              setEntries(snap.entries ?? [])
              setUndoStatus(snap.undoStatus ?? null)
              setNotes(snap.notes ?? [])
              setCharacterBoard(snap.characterBoard ?? EMPTY_CHARACTER_BOARD)
              setMapBoard(snap.mapBoard ?? EMPTY_MAP_BOARD)
              setMapChat(snap.mapChat ?? [])
              setMadnessBout(snap.madnessBout ?? null)
              if (snap.usage) setContextUsage(snap.usage)
            })
            .catch(() => {})
        }
        hasConnectedOnce = true
      }

      ws.onclose = () => {
        if (disposed) return
        reconnectTimer = window.setTimeout(connect, 2000)
      }

      wsRef.current = ws
    }

    connect()

    return () => {
      disposed = true
      if (reconnectTimer !== null) window.clearTimeout(reconnectTimer)
      wsRef.current?.close()
      wsRef.current = null
    }
  }, [
    activeCampaignId,
    isLiveCampaign,
    showToast,
    openDownloadPopup,
    closeDownloadPopup,
    removeCancelledCampaignFromUi,
  ])

  // Safety-net polling while prequel overlay is visible: prevents ever getting stuck if a WS completion packet was missed
  useEffect(() => {
    if (!prequelState.running || !isLiveCampaign || !activeCampaignId) return
    let stopped = false
    const timer = window.setInterval(() => {
      void api
        .getCampaign(activeCampaignId)
        .then((snap) => {
          if (stopped) return
          if (snap.meta && snap.meta.status !== 'prequel') {
            setCampaigns((prev) =>
              prev.map((c) => (c.id === activeCampaignId ? { ...c, ...snap.meta } : c))
            )
            if (snap.investigator) setInvestigator(snap.investigator)
            setTeammates(snap.teammates ?? [])
            setTeammateRecommendation(snap.teammateRecommendation ?? null)
            setTeammateOocMessages(snap.teammateOocMessages ?? [])
            setEntries(snap.entries ?? [])
            setHandouts(snap.handouts ?? [])
            setPrequelState((prev) => ({ ...prev, running: false }))
            setPrequelStatus(null)
          } else if (snap.prequelStatus) {
            setPrequelStatus(snap.prequelStatus)
          }
        })
        .catch(() => {})
    }, 3000)
    return () => {
      stopped = true
      window.clearInterval(timer)
    }
  }, [prequelState.running, isLiveCampaign, activeCampaignId])

  const openHandout = (handoutId: string) => {
    setHandouts((prev) =>
      prev.map((h) => (h.id === handoutId ? { ...h, unread: false } : h))
    )
    setSelectedHandoutId(handoutId)
    setAuxTab('handouts')
    setAuxOpen(true)
  }

  const openSheet = () => {
    setAuxTab('sheet')
    setAuxOpen(true)
  }

  const unreadCount = handouts.filter((h) => h.unread).length

  // --- Demo Triggers (for offline showcase inspection) ---
  const pushInlineDiceCard = (request: PendingDiceRequest) => {
    setDemoMenuOpen(false)
    setEntries((prev) => [
      ...prev,
      {
        id: `card-${request.id}`,
        type: 'dice_card',
        timestamp: '21:42',
        status: 'pending',
        request,
      },
    ])
  }

  const triggerSkillDemo = () => {
    pushInlineDiceCard({
      id: `req-skill-${Date.now()}`,
      kind: 'skill',
      title: '侦查检定',
      skillName: '侦查',
      skillValue: 65,
      difficulty: 'hard',
      bonusPenalty: 0,
      reason: '隔着门缝辨认门外石阶上来人的装束与手中物件。',
      allowLuck: true,
      allowPush: true,
    })
  }

  const triggerSanityDemo = () => {
    pushInlineDiceCard({
      id: `req-san-${Date.now()}`,
      kind: 'sanity',
      title: '理智检定',
      skillName: '理智',
      skillValue: investigator.vitals.san,
      difficulty: 'regular',
      bonusPenalty: 0,
      reason: '门缝外出现异样声响与非自然残影。',
      sanLossSuccess: '1',
      sanLossFail: '1d6',
    })
  }

  const triggerCombatDemo = () => {
    pushInlineDiceCard({
      id: `req-combat-${Date.now()}`,
      kind: 'combat_defense',
      title: '近战应对 · 码头打手',
      skillName: '闪避',
      skillValue: 50,
      difficulty: 'regular',
      bonusPenalty: 0,
      attackerName: '码头打手',
      attackerSuccessLevel: 'regular',
      attackerRoll: 38,
      reason: '对方持撬棍向你挥击（斗殴 38，常规成功）。',
    })
  }

  const triggerStealthDemo = () => {
    setDemoMenuOpen(false)
    setFocusStatus('KP 正在推演局势…')
    window.setTimeout(() => {
      setFocusStatus(null)
      setEntries((prev) => [
        ...prev,
        {
          id: `kp-stealth-${Date.now()}`,
          type: 'kp_narration',
          timestamp: '21:42',
          content:
            '楼下门廊的木板轻响了一声，随后安静下来。窗外三号码头方向，两盏熄灭的汽灯一前一后亮了起来。',
        },
      ])
    }, 1250)
  }

  const triggerHandoutDemo = () => {
    setDemoMenuOpen(false)
    const exists = handouts.some((h) => h.id === EXTRA_DEMO_HANDOUT.id)
    if (!exists) {
      setHandouts((prev) => [EXTRA_DEMO_HANDOUT, ...prev])
    }
    setEntries((prev) => [
      ...prev,
      {
        id: `ho-deliv-${Date.now()}`,
        type: 'handout_delivered',
        timestamp: '21:48',
        handoutId: EXTRA_DEMO_HANDOUT.id,
        title: EXTRA_DEMO_HANDOUT.title,
        fileName: EXTRA_DEMO_HANDOUT.fileName,
        category: EXTRA_DEMO_HANDOUT.category,
        summary: EXTRA_DEMO_HANDOUT.summary,
      },
    ])
    openHandout(EXTRA_DEMO_HANDOUT.id)
  }

  // --- Inline Dice Completion ---
  const handleDiceComplete = (requestId: string, record: DiceRollRecord) => {
    if (isLiveCampaign) {
      // Live mode state & KP follow-up are pushed over WebSocket by backend
      return
    }

    setEntries((prev) =>
      prev.map((e) =>
        e.type === 'dice_card' && e.request.id === requestId
          ? { ...e, status: 'resolved', record }
          : e
      )
    )

    setInvestigator((prev) => {
      const nextVitals = { ...prev.vitals }
      let nextMadness = prev.madnessState
      if (record.luckSpent) {
        nextVitals.luck = Math.max(0, nextVitals.luck - record.luckSpent)
      }
      if (record.sanLost) {
        nextVitals.san = Math.max(0, nextVitals.san - record.sanLost)
        const dailyLoss = nextVitals.sanStartOfDay - nextVitals.san
        if (dailyLoss >= Math.floor(nextVitals.sanStartOfDay / 5)) {
          nextMadness = '不定性疯狂'
        } else if (record.sanLost >= 5) {
          nextMadness = '临时疯狂'
        }
      }
      const succeeded = record.outcome !== 'fail' && record.outcome !== 'fumble'
      const nextSkills = prev.skills.map((sk) =>
        succeeded && sk.name === record.skillName ? { ...sk, ticked: true } : sk
      )
      return { ...prev, vitals: nextVitals, madnessState: nextMadness, skills: nextSkills }
    })

    setFocusStatus('KP 正在推演局势…')
    window.setTimeout(() => {
      setFocusStatus(null)
      const ok = record.outcome !== 'fail' && record.outcome !== 'fumble'
      setEntries((prev) => [
        ...prev,
        {
          id: `kp-follow-${Date.now()}`,
          type: 'kp_narration',
          timestamp: '21:45',
          content: ok
            ? '石阶尽头站着两名拎着马灯的男人。为首那位穿深色大衣的人停在蓄水井旁，正低头查看铁盖边缘。'
            : '雨水顺着门缝落进眼里，窗外只看见两团晃动的马灯光。你靠门时脚下木板轻响了一声，屋外的脚步声停住了。',
        },
      ])
    }, 800)
  }

  const handleRequestPush = (origReq: PendingDiceRequest, failedRoll: number) => {
    setEntries((prev) => [
      ...prev.map((e) =>
        e.type === 'dice_card' && e.request.id === origReq.id
          ? {
              ...e,
              status: 'skipped' as const,
              skipNote: `初掷 ${failedRoll} 失败，已申请孤注一掷`,
            }
          : e
      ),
      {
        id: `push-ask-${Date.now()}`,
        type: 'kp_narration',
        timestamp: '21:43',
        content: '拉开门栓探身查看若再次失败，门外的人会直接察觉屋里有人并堵住出口。',
      },
      {
        id: `card-push-${Date.now()}`,
        type: 'dice_card',
        timestamp: '21:43',
        status: 'pending',
        request: {
          ...origReq,
          id: `push-confirm-${Date.now()}`,
          kind: 'push_confirm',
          title: `${origReq.skillName} · 孤注一掷`,
          allowLuck: false,
          allowPush: false,
          pushRiskWarning: '若再次失败，行踪将被门外的人直接发现。',
        },
      },
    ])
  }

  // --- Player Freeform Roleplay Send (NEVER blocked by pending dice cards!) ---
  const triggerMadnessBoutDemo = () => {
    setDemoMenuOpen(false)
    const total = Math.floor(Math.random() * 4) + 1
    setInvestigator((prev) => ({
      ...prev,
      madnessState: '临时疯狂',
      madnessNote: `急性偏执与恐慌（发作期 ${total} 轮）`,
    }))
    setMadnessBout({
      active: true,
      madnessType: '临时疯狂',
      symptomName: '急性偏执与恐慌',
      totalRounds: total,
      remainingRounds: total,
      roundIndex: 1,
      includeNearNormal: Math.random() < 0.6,
      choiceSetId: `mad-demo-${Date.now()}`,
      choices: [
        { id: 'opt-0', text: '死死顶住木门插销，把煤油灯拧灭缩在墙角不敢出声' },
        { id: 'opt-1', text: '强压住发抖的手，抓起桌上的怀表和手电准备从后窗撤离' },
        { id: 'opt-2', text: '一把掀翻手边的记录桌挡在身前，冲门外嘶哑地吼着让对方滚开' },
      ],
    })
  }

  const handleSelectMadnessChoice = async (choiceIndex: number) => {
    if (!madnessBout || !madnessBout.choiceSetId || madnessSubmitting || Boolean(focusStatus)) {
      return
    }
    if (isLiveCampaign) {
      setMadnessSubmitting(true)
      try {
        const res = await api.submitMadnessChoice(
          activeCampaignId,
          madnessBout.choiceSetId,
          choiceIndex
        )
        if (res.playerEntry) {
          setEntries((prev) =>
            prev.some((e) => e.id === res.playerEntry.id)
              ? prev
              : [...prev, res.playerEntry]
          )
        }
        setMadnessBout(res.madnessBout ?? null)
        if (res.slipped) {
          showToast('意志滑脱——身体失控执行了另一项冲动')
        }
        setFocusStatus('KP 正在推演局势…')
      } catch (err) {
        showToast(`提交疯狂行动失败：${String(err)}`)
      } finally {
        setMadnessSubmitting(false)
      }
      return
    }

    // Offline demo mode simulation (true 20% slip + 1d4 countdown)
    const opts = madnessBout.choices
    const slipped = opts.length > 1 && Math.random() < 0.2
    let execIdx = choiceIndex
    if (slipped) {
      const others = opts.map((_, i) => i).filter((i) => i !== choiceIndex)
      execIdx = others[Math.floor(Math.random() * others.length)]
    }
    const chosenText = opts[choiceIndex].text
    const executedText = opts[execIdx].text
    const remAfter = madnessBout.remainingRounds - 1

    setEntries((prev) => [
      ...prev,
      {
        id: `player-mad-${Date.now()}`,
        type: 'player_action',
        timestamp: activeCampaign.inGameTime,
        content: executedText,
        madnessMeta: {
          slipped,
          chosenText,
          executedText,
          symptomName: madnessBout.symptomName,
          madnessType: madnessBout.madnessType,
          roundIndex: madnessBout.roundIndex,
          totalRounds: madnessBout.totalRounds,
        },
      },
    ])
    if (slipped) {
      showToast('意志滑脱——身体失控执行了另一项冲动')
    }
    if (remAfter <= 0) {
      setMadnessBout(null)
      setInvestigator((prev) => ({
        ...prev,
        madnessState: '清醒',
        madnessNote: '',
      }))
    } else {
      setMadnessBout({
        ...madnessBout,
        remainingRounds: remAfter,
        roundIndex: madnessBout.roundIndex + 1,
        choiceSetId: `mad-demo-${Date.now()}`,
      })
    }
  }

  const attachedNotes = notes.filter((n) => selectedNoteIds.includes(n.id))
  const attachedHandouts = handouts.filter(
    (h) => h.possession !== 'returned' && selectedHandoutIdsForSend.includes(h.id)
  )

  const handleToggleHandoutForSend = useCallback(
    (handoutId: string) => {
      const target = handouts.find((h) => h.id === handoutId)
      if (target?.possession === 'returned') {
        showToast('该档案原件已收回且无副本，仅保留记忆对照，无法出示')
        return
      }
      setSelectedHandoutIdsForSend((prev) =>
        prev.includes(handoutId)
          ? prev.filter((id) => id !== handoutId)
          : [...prev, handoutId]
      )
    },
    [handouts, showToast]
  )

  const handleClearSelectedHandouts = useCallback(() => {
    setSelectedHandoutIdsForSend([])
  }, [])

  const handleFocusComposerWithHandouts = useCallback(() => {
    textareaRef.current?.focus()
  }, [])

  const handleToggleHandoutPossession = useCallback(
    async (handoutId: string, next: 'held' | 'returned') => {
      setHandouts((prev) =>
        prev.map((h) =>
          h.id === handoutId
            ? {
                ...h,
                possession: next,
                possessionNote:
                  next === 'returned'
                    ? h.possessionNote || '原件已收回，仅保留记忆对照'
                    : '',
              }
            : h
        )
      )
      if (next === 'returned') {
        setSelectedHandoutIdsForSend((prev) => prev.filter((id) => id !== handoutId))
      }
      if (isLiveCampaign) {
        try {
          const res = await api.updateHandoutPossession(
            activeCampaignId,
            handoutId,
            next,
            next === 'returned' ? '原件已收回，仅保留记忆对照' : ''
          )
          if (res.handout) {
            setHandouts((prev) =>
              prev.map((h) => (h.id === res.handout.id ? { ...h, ...res.handout } : h))
            )
          }
          showToast(
            next === 'returned'
              ? '已标为「仅记忆对照」（可继续阅读，无法当面出示）'
              : '已恢复为「随身持有」（可勾选出示给 NPC）'
          )
        } catch (err) {
          showToast(`更新档案持有状态失败：${String(err)}`)
        }
      } else {
        showToast(
          next === 'returned'
            ? '已标为「仅记忆对照」（可继续阅读，无法当面出示）'
            : '已恢复为「随身持有」（可勾选出示给 NPC）'
        )
      }
    },
    [isLiveCampaign, activeCampaignId, showToast]
  )

  const handleToggleNoteSelect = useCallback((noteId: string) => {
    setSelectedNoteIds((prev) =>
      prev.includes(noteId) ? prev.filter((id) => id !== noteId) : [...prev, noteId]
    )
  }, [])

  const handleClearSelectedNotes = useCallback(() => {
    setSelectedNoteIds([])
  }, [])

  const handleFocusComposerWithNotes = useCallback(() => {
    textareaRef.current?.focus()
  }, [])

  const handleUndoLastTurn = useCallback(async () => {
    if (!isLiveCampaign || undoing) return
    setUndoing(true)
    try {
      const res = await api.undoLastTurn(activeCampaignId)
      if (res.entries) setEntries(res.entries)
      setUndoStatus(res.undoStatus ?? null)
      setFocusStatus(null)
      setStreamingKp(null)
      if (res.restoredText) {
        setInputText(res.restoredText)
        window.setTimeout(() => {
          if (textareaRef.current) {
            textareaRef.current.focus()
            textareaRef.current.style.height = 'auto'
            textareaRef.current.style.height = `${Math.min(140, textareaRef.current.scrollHeight)}px`
          }
        }, 20)
      }
      if (res.restoredHandoutIds?.length) {
        setSelectedHandoutIdsForSend(res.restoredHandoutIds)
      }
      if (res.restoredNoteIds?.length) {
        setSelectedNoteIds(res.restoredNoteIds)
      }
      showToast('已撤回本轮并将原内容放回输入框')
    } catch (err) {
      showToast(`无法撤回：${String(err)}`)
    } finally {
      setUndoing(false)
    }
  }, [isLiveCampaign, activeCampaignId, undoing, showToast])

  const mandatoryPendingDice = entries.find(
    (e): e is Extract<StreamEntry, { type: 'dice_card' }> =>
      e.type === 'dice_card' &&
      e.status === 'pending' &&
      (e.request.kind === 'sanity' || e.request.kind === 'combat_defense')
  )

  const isArchiveLocked = Boolean(
    activeCampaign?.status === 'archived' && activeCampaign?.chatLocked
  )

  const sendLockReason: string | null = (() => {
    if (isArchiveLocked) return '本局已由你封档锁定（可点右上角「解除封档」继续复盘）'
    if (prequelState.running || activeCampaign?.status === 'prequel')
      return '正在演化世界背景与前传，请稍候…'
    if (backendBusy.busy) return backendBusy.reason || '当前回合尚未结束，请稍候…'
    if (sending) return '正在发送行动…'
    if (undoing) return '正在撤回上一轮并恢复存档…'
    if (compacting) return '正在整理归档上下文记忆…'
    if (streamingKp) return '守秘人正在输出回复，请等本轮说完…'
    if (focusStatus) return focusStatus
    if (
      isLiveCampaign &&
      !entries.some((e) => e.type === 'kp_narration') &&
      (activeCampaign?.status === 'chargen' || activeCampaign?.tutorialMode)
    ) {
      return '正在等待守秘人开场白…'
    }
    if (mandatoryPendingDice) {
      return mandatoryPendingDice.request.kind === 'sanity'
        ? '请先完成对话流中的理智检定（SC）卡片'
        : '请先完成对话流中的近战受击应对卡片'
    }
    if (madnessBout?.active) return '疯狂发作期请从上方冲动选项中选择行动'
    return null
  })()

  const handleSend = async () => {
    if (sendLockReason) {
      showToast(sendLockReason)
      return
    }
    const text = inputText.trim()
    const toAttach = notes.filter((n) => selectedNoteIds.includes(n.id))
    const toAttachHandouts = handouts.filter(
      (h) => h.possession !== 'returned' && selectedHandoutIdsForSend.includes(h.id)
    )
    if (
      !text &&
      toAttach.length === 0 &&
      toAttachHandouts.length === 0 &&
      !stagedCast &&
      !stagedCompose
    )
      return
    const prevNoteIds = [...selectedNoteIds]
    const prevHandoutIds = [...selectedHandoutIdsForSend]
    const prevCast = stagedCast
    const prevCompose = stagedCompose
    setInputText('')
    setSelectedNoteIds([])
    setSelectedHandoutIdsForSend([])
    setStagedCast(null)
    setStagedCompose(null)
    if (textareaRef.current) {
      textareaRef.current.value = ''
      textareaRef.current.style.height = 'auto'
    }

    if (isLiveCampaign) {
      setSending(true)
      try {
        const res = await api.sendMessage(
          activeCampaignId,
          text,
          toAttach,
          toAttachHandouts.map((h) => h.id),
          {
            attachedCast: prevCast,
            attachedCompose: prevCompose,
          }
        )
        if (res.playerEntry) {
          setEntries((prev) =>
            prev.some((e) => e.id === res.playerEntry.id)
              ? prev
              : [...prev, res.playerEntry]
          )
        }
        setFocusStatus('KP 正在推演局势…')
      } catch (err) {
        // Restore draft if sending was rejected (e.g. 409 busy) so user never loses typed text
        setInputText((cur) => (cur ? cur : text))
        setSelectedNoteIds((cur) => (cur.length ? cur : prevNoteIds))
        setSelectedHandoutIdsForSend((cur) => (cur.length ? cur : prevHandoutIds))
        setStagedCast((cur) => cur ?? prevCast)
        setStagedCompose((cur) => cur ?? prevCompose)
        showToast(`发送失败：${String(err)}`)
      } finally {
        setSending(false)
      }
      return
    }

    // Offline preview fallback
    const hadPendingCombat = entries.some(
      (e) =>
        e.type === 'dice_card' &&
        e.status === 'pending' &&
        e.request.kind === 'combat_defense'
    )

    const fallbackContent =
      text ||
      (toAttachHandouts.length > 0 && toAttach.length > 0
        ? '（向对方出示以下随身档案与手记）'
        : toAttachHandouts.length > 0
          ? '（向对方出示以下随身档案）'
          : '（向对方出示以下随身手记记录）')

    setEntries((prev) => [
      ...prev.map((e) =>
        e.type === 'dice_card' && e.status === 'pending'
          ? { ...e, status: 'skipped' as const, skipNote: '已由新行动接续' }
          : e
      ),
      {
        id: `player-${Date.now()}`,
        type: 'player_action',
        timestamp: '21:46',
        content: fallbackContent,
        attachedNotes: toAttach.length > 0 ? toAttach : undefined,
        attachedHandouts:
          toAttachHandouts.length > 0
            ? toAttachHandouts.map((h) => ({
                id: h.id,
                title: h.title,
                fileName: h.fileName,
                category: h.category,
              }))
            : undefined,
      },
    ])

    setFocusStatus('KP 正在推演局势…')
    window.setTimeout(() => {
      setFocusStatus(null)
      if (hadPendingCombat) {
        setEntries((prev) => [
          ...prev,
          {
            id: `kp-flee-${Date.now()}`,
            type: 'kp_narration',
            timestamp: '21:47',
            content:
              '你避开正面冲突折向楼梯口，对方一棍砸在桌角上。狭窄湿滑的木梯就在身前，脚步声紧跟着追了上来。',
          },
          {
            id: `card-flee-${Date.now()}`,
            type: 'dice_card',
            timestamp: '21:47',
            status: 'pending',
            request: {
              id: `req-flee-${Date.now()}`,
              kind: 'skill',
              title: '闪避检定',
              skillName: '闪避',
              skillValue: 50,
              difficulty: 'regular',
              bonusPenalty: 1,
              reason: '在狭窄楼梯口抢先拉开身位。',
              allowLuck: true,
              allowPush: true,
            },
          },
        ])
      } else {
        setEntries((prev) => [
          ...prev,
          {
            id: `npc-shen-${Date.now()}`,
            type: 'npc_speech',
            timestamp: '21:47',
            npcId: 'npc-shen',
            npcName: '沈知微',
            npcRole: '航运公署稽核员 · 独立角色',
            avatarInitials: '沈',
            avatarTone: 'teal',
            dialogue:
              '“门没锁，屋里就别关灯了。外头雨大，顺路过来拿份签收底单。”',
            kpCue: '门外叩了三下，停了一息，门把手轻轻压了下来。',
          },
        ])
      }
    }, 900)
  }

  const handleStartNewCampaign = async (opts: NewCampaignOptions) => {
    setNewCampaignOpen(false)
    setNpcModelTier(opts.npcModelTier)

    if (backendOnline) {
      try {
        const res = await api.createCampaign(
          opts.preference,
          opts.useRealEventSearch,
          opts.kpModel,
          opts.kpThoughtLevel,
          opts.npcModelTier,
          opts.campaignScope,
          opts.archiveRegion,
          opts.useScifiSparks,
          opts.kpDirective,
          opts.moduleOrigin,
          opts.moduleMode,
          opts.stagedModuleToken,
          opts.difficultyMode,
          opts.cnmodsKeyId,
          {
            rulesetId: opts.rulesetId,
            rulesetEraId: opts.rulesetEraId,
            tutorialMode: opts.tutorialMode,
            tutorialTrackId: opts.tutorialTrackId,
            rulesetScenarioFile: opts.rulesetScenarioFile,
            rulesetRemoteModuleUrl: opts.rulesetRemoteModuleUrl,
            rulesetRemoteModuleTitle: opts.rulesetRemoteModuleTitle,
            allowTeammates: opts.allowTeammates,
          }
        )
        setDownloadPrompt(null)
        setDownloadError('')
        lastAutoOpenedDownloadRef.current = ''
        const camp = res.campaign
        setCampaigns((prev) => [camp, ...prev])
        setActiveCampaignId(camp.id)
        const chosenRs = rulesets.find((r) => r.id === opts.rulesetId) ?? null
        setActiveRulesetManifest(chosenRs)
        setEntries([])
        setTeammates([])
        setTeammateRecommendation(null)
        setTeammateOocMessages([])
        setTeammateOocOpen(false)
        setHandouts([])
        setSelectedHandoutIdsForSend([])
        setNotes([])
        setSelectedNoteIds([])
        setCharacterBoard(EMPTY_CHARACTER_BOARD)
        setMapBoard(EMPTY_MAP_BOARD)
        setMapChat([])
        setMadnessBout(null)
        setMadnessSubmitting(false)
        setStreamingMapMsg(null)
        setMapLoading(false)
        setSelectedHandoutId(null)
        setAcpStatus((prev) =>
          prev
            ? {
                ...prev,
                currentModel: opts.kpModel || prev.currentModel,
                currentThoughtLevel: opts.kpThoughtLevel || prev.currentThoughtLevel,
              }
            : prev
        )
        if (opts.tutorialMode) {
          setPrequelState({
            running: false,
            preference: '',
            useRealEventSearch: false,
          })
          await loadLiveCampaign(camp.id)
          setFocusStatus('教学守秘人正在准备引导开场白…')
          return
        }
        setPrequelState({
          running: true,
          preference: opts.preference,
          useRealEventSearch: opts.useRealEventSearch,
        })
        setPrequelStatus({
          status: 'running',
          currentAction: '正在启动前传推演环境…',
          recentSteps: [],
          startedAt: Date.now() / 1000,
        })
        return
      } catch (err) {
        showToast(`创建真实对局失败：${String(err)}`)
        return
      }
    }

    setPrequelState({
      running: true,
      preference: opts.preference,
      useRealEventSearch: opts.useRealEventSearch,
    })
  }

  const handleDemoPrequelDone = useCallback(() => {
    setPrequelState((prev) => ({ ...prev, running: false }))
    const newId = `camp-demo-${Date.now()}`
    DEMO_IDS.add(newId)
    const title = prequelState.preference
      ? `${prequelState.preference.slice(0, 14)} · 档案`
      : '1976年冬 · 岷江旧水电调度站'
    setCampaigns((prev) => [
      {
        id: newId,
        title,
        era: prequelState.preference ? '自定义时代' : '1976年冬 · 四川',
        location: '旧水电调度站',
        inGameTime: '第 1 日 · 16:20',
        weather: '山谷大雾',
        status: 'chargen',
        investigatorName: '待车卡',
      },
      ...prev,
    ])
    setActiveCampaignId(newId)
    setEntries([
      {
        id: `div-new-${Date.now()}`,
        type: 'system_divider',
        label: '前传演化已完成 · 守秘人简报与车卡',
      },
      {
        id: `kp-brief-${Date.now()}`,
        type: 'kp_narration',
        timestamp: '简报',
        sceneTag: title,
        content:
          '上游改道后，三号水电调度站已停机待封，只留三名技术员看守设备。近两周值班簿上的交接时间前后对不上，站里报修的电话线一直没接通。\n\n请先定下你的调查员：可以直接告诉我你想扮演什么身份、让我按 CoC 7e 规则掷属性，或者从右侧角色卡栏导入已有的 `.xlsx` 车卡表。',
      },
    ])
  }, [prequelState.preference])

  const handleSelectCampaign = async (id: string) => {
    if (backendOnline && !DEMO_IDS.has(id)) {
      await loadLiveCampaign(id)
      return
    }
    setActiveCampaignId(id)
    setInvestigator(DEMO_INVESTIGATOR)
    setHandouts(DEMO_HANDOUTS)
    setSelectedHandoutId(DEMO_HANDOUTS[0].id)
    setSelectedHandoutIdsForSend([])
    setEntries(INITIAL_STREAM)
    setCharacterBoard(EMPTY_CHARACTER_BOARD)
    setMapBoard(EMPTY_MAP_BOARD)
    setMapChat([])
    setMadnessBout(null)
    setMadnessSubmitting(false)
    setStreamingMapMsg(null)
    setMapLoading(false)
    setPrequelState((prev) => ({ ...prev, running: false }))
  }

  const handleDownloadExcel = async () => {
    if (!isLiveCampaign || !activeCampaignId) {
      showToast('请先开启真实对局后再下载角色卡 .xlsx')
      return
    }
    try {
      const fallback = `${investigator.name && investigator.name !== '待车卡' ? investigator.name : 'investigator'}.xlsx`
      const res = await api.downloadInvestigatorExcel(activeCampaignId, fallback)
      if (res.savedPath) {
        showToast(`已下载角色卡到本地：${res.savedPath}`)
      } else {
        showToast(`已开始下载角色卡：${res.fileName}`)
      }
    } catch (err) {
      showToast(`下载 .xlsx 失败：${err instanceof Error ? err.message : String(err)}`)
    }
  }

  const handleOpenLocalFile = async (relativePath: string) => {
    if (!isLiveCampaign) {
      showToast(`当前为离线演示存档；开启真实对局后将直接打开 ${relativePath}`)
      return
    }
    if (relayTransport.isRemoteMode() && relativePath.toLowerCase().endsWith('.xlsx')) {
      await handleDownloadExcel()
      return
    }
    try {
      await api.openBrightFile(activeCampaignId, relativePath)
      showToast(`已打开 ${relativePath}`)
    } catch (err) {
      showToast(`打开失败：${String(err)}`)
    }
  }

  const handleAutoGenerateTeammate = async (opts?: {
    relationship?: TeammateRelationship
    entryHook?: string
  }) => {
    if (!isLiveCampaign || !activeCampaignId) return
    setTeammateBusy(true)
    try {
      const res = await api.autoGenerateTeammate(activeCampaignId, opts)
      setTeammates(res.teammates)
      showToast(`已互补生成搭档：${res.teammate.name}（${res.teammate.occupation}）`)
    } catch (err) {
      showToast(`生成搭档失败：${err instanceof Error ? err.message : String(err)}`)
    } finally {
      setTeammateBusy(false)
    }
  }

  const handleLinkExistingTeammate = async (
    sourceCampaignId: string,
    opts?: { relationship?: TeammateRelationship; entryHook?: string }
  ) => {
    if (!isLiveCampaign || !activeCampaignId) return
    setTeammateBusy(true)
    try {
      const res = await api.linkExistingTeammate(activeCampaignId, sourceCampaignId, opts)
      setTeammates(res.teammates)
      showToast(`已邀请老卡客串搭档：${res.teammate.name}`)
    } catch (err) {
      showToast(`拉取老卡失败：${err instanceof Error ? err.message : String(err)}`)
    } finally {
      setTeammateBusy(false)
    }
  }

  const handleImportExcelTeammate = async (
    file: File,
    opts?: { relationship?: TeammateRelationship; entryHook?: string }
  ) => {
    if (!isLiveCampaign || !activeCampaignId) return
    setTeammateBusy(true)
    try {
      const res = await api.importExcelTeammate(activeCampaignId, file, opts)
      setTeammates(res.teammates)
      showToast(`已导入搭档车卡：${res.teammate.name}`)
    } catch (err) {
      showToast(`导入搭档车卡失败：${err instanceof Error ? err.message : String(err)}`)
    } finally {
      setTeammateBusy(false)
    }
  }

  const handleUpdateTeammate = async (
    teammateId: string,
    patch: Parameters<typeof api.updateTeammate>[2]
  ) => {
    if (!isLiveCampaign || !activeCampaignId) return
    setTeammateBusy(true)
    try {
      const res = await api.updateTeammate(activeCampaignId, teammateId, patch)
      setTeammates(res.teammates)
      showToast(`已保存搭档「${res.teammate.name}」的修改`)
    } catch (err) {
      showToast(`保存搭档修改失败：${err instanceof Error ? err.message : String(err)}`)
    } finally {
      setTeammateBusy(false)
    }
  }

  const handleDeleteTeammate = async (teammateId: string) => {
    if (!isLiveCampaign || !activeCampaignId) return
    setTeammateBusy(true)
    try {
      const res = await api.deleteTeammate(activeCampaignId, teammateId)
      setTeammates(res.teammates)
      if (res.teammates.length === 0) setTeammateOocOpen(false)
      showToast('已移除该虚拟队友')
    } catch (err) {
      showToast(`移除搭档失败：${err instanceof Error ? err.message : String(err)}`)
    } finally {
      setTeammateBusy(false)
    }
  }

  const handleOocDiscuss = async (payload: {
    message: string
    targetTeammateId: string
    attachedHandoutIds: string[]
  }) => {
    if (!isLiveCampaign || !activeCampaignId) return
    const res = await api.oocDiscussTeammates(activeCampaignId, payload)
    if (Array.isArray(res.messages)) {
      setTeammateOocMessages(res.messages)
    }
  }

  const handleOocDirective = async (payload: {
    teammateId: string
    instruction: string
    immediate: boolean
    oocMessageId?: string
    attachedHandoutIds?: string[]
  }) => {
    if (!isLiveCampaign || !activeCampaignId) return
    const res = await api.oocDirectiveTeammate(activeCampaignId, payload)
    if (Array.isArray(res.teammates)) {
      setTeammates(res.teammates)
    }
    if (Array.isArray(res.messages)) {
      setTeammateOocMessages(res.messages)
    }
    if (payload.immediate) {
      showToast('已拍板交由队友出面执行，KP 正在演出现场…')
    } else {
      showToast('已记下战术指挥，将在你的下一回合自动带入（0 Token）')
    }
  }

  const handleAskTeammate = async (teammateId: string, question = '') => {
    if (!isLiveCampaign || !activeCampaignId) return
    setTeammateOocOpen(true)
    await handleOocDiscuss({
      message: question,
      targetTeammateId: teammateId,
      attachedHandoutIds: [],
    })
  }

  const handleChangeTeammateModel = async (payload: {
    modelId?: string
    modelTier?: 'flash_lite' | 'flash' | 'inherit'
  }) => {
    if (!isLiveCampaign || !activeCampaignId) return
    try {
      const res = await api.updateTeammateSettings(activeCampaignId, payload)
      setCampaigns((prev) =>
        prev.map((c) =>
          c.id === activeCampaignId
            ? {
                ...c,
                ...res.meta,
                teammateModelId: res.teammateModelId,
                teammateModelTier: res.teammateModelTier,
              }
            : c
        )
      )
      let label = ''
      if (payload.modelId !== undefined) {
        if (!payload.modelId) {
          label = '自动轻量（默认）'
        } else if (payload.modelId === 'inherit') {
          label = '跟随 KP'
        } else {
          const hit = (acpStatus?.availableModels ?? []).find((m) => m.modelId === payload.modelId)
          label = hit?.name || payload.modelId
        }
      } else {
        label =
          payload.modelTier === 'inherit'
            ? '跟随 KP'
            : payload.modelTier === 'flash'
              ? '中思考（均衡）'
              : '低思考（省流）'
      }
      showToast(`虚拟搭档模型已切换为：${label}`)
    } catch (err) {
      showToast(`切换搭档模型失败：${err instanceof Error ? err.message : String(err)}`)
    }
  }

  const handlePrefillDispatchTeammate = (teammateName: string) => {
    setInputText((prev) =>
      prev.trim()
        ? `${prev.trim()}；同时让${teammateName}分头去`
        : `让${teammateName}分头去`
    )
    setAuxOpen(false)
    window.setTimeout(() => textareaRef.current?.focus(), 60)
  }

  const handleImportExcel = async (file: File) => {
    if (!isLiveCampaign) {
      showToast('请先点击左侧「新开一局」创建真实存档后再导入 .xlsx 车卡')
      return
    }
    try {
      const res = await api.importExcel(activeCampaignId, file)
      showToast(`已上传 ${res.fileName}，KP 正在审阅是否适配本局…`)
    } catch (err) {
      showToast(`上传失败：${String(err)}`)
    }
  }

  const handleLinkExistingInvestigator = async (sourceCampaignId: string, invName: string) => {
    if (!isLiveCampaign) {
      showToast('请先点击左侧「新开一局」创建真实存档后再关联已有车卡')
      return
    }
    try {
      await api.linkExistingInvestigator(activeCampaignId, sourceCampaignId)
      showToast(`已关联「${invName}」车卡，KP 正在审阅是否适配本局…`)
    } catch (err) {
      showToast(`关联失败：${String(err)}`)
    }
  }

  const handleUpdateConfig = async (cfg: {
    kpModel?: string
    kpThoughtLevel?: string
    npcModelTier?: string
  }) => {
    if (cfg.npcModelTier) setNpcModelTier(cfg.npcModelTier)
    if (!isLiveCampaign) {
      setAcpStatus((prev) =>
        prev
          ? {
              ...prev,
              currentModel: cfg.kpModel ?? prev.currentModel,
              currentThoughtLevel: cfg.kpThoughtLevel ?? prev.currentThoughtLevel,
            }
          : prev
      )
      showToast('已更新默认偏好（新开真实对局时自动生效）')
      return
    }
    try {
      const res = await api.updateCampaignConfig(activeCampaignId, cfg)
      setAcpStatus((prev) =>
        prev
          ? {
              ...prev,
              currentModel: res.currentModel || cfg.kpModel || prev.currentModel,
              currentThoughtLevel:
                res.currentThoughtLevel || cfg.kpThoughtLevel || prev.currentThoughtLevel,
            }
          : prev
      )
      showToast('已即时更新 KP 模型 / 思考等级配置')
    } catch (err) {
      showToast(`更新配置失败：${String(err)}`)
    }
  }

  const persistNotes = useCallback(
    (nextNotes: PlayerNote[]) => {
      setNotes(nextNotes)
      if (isLiveCampaign) {
        void api.saveNotes(activeCampaignId, nextNotes).catch((err) => {
          showToast(`保存手记失败：${String(err)}`)
        })
      }
    },
    [isLiveCampaign, activeCampaignId, showToast]
  )

  const handleAddHighlightNote = useCallback(
    (quote: string, source: string, comment: string) => {
      const note: PlayerNote = {
        id: `note-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`,
        quote,
        comment,
        source,
        createdAt: activeCampaign.inGameTime,
      }
      persistNotes([...notes, note])
      showToast('已记入随身手记')
    },
    [notes, activeCampaign.inGameTime, persistNotes, showToast]
  )

  const handleAddFreeNote = useCallback(
    (text: string) => {
      const note: PlayerNote = {
        id: `note-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`,
        quote: '',
        comment: text,
        source: '随记',
        createdAt: activeCampaign.inGameTime,
      }
      persistNotes([...notes, note])
    },
    [notes, activeCampaign.inGameTime, persistNotes]
  )

  const handleUpdateNoteComment = useCallback(
    (noteId: string, comment: string) => {
      persistNotes(notes.map((n) => (n.id === noteId ? { ...n, comment } : n)))
    },
    [notes, persistNotes]
  )

  const handleDeleteNote = useCallback(
    (noteId: string) => {
      setSelectedNoteIds((prev) => prev.filter((id) => id !== noteId))
      persistNotes(notes.filter((n) => n.id !== noteId))
    },
    [notes, persistNotes]
  )

  const handleSaveMapBoard = useCallback(
    (nextBoard: MapBoard) => {
      setMapBoard(nextBoard)
      if (!isLiveCampaign) return
      void api.saveMapBoard(activeCampaignId, nextBoard).catch((err) => {
        showToast(`保存地图变更失败：${String(err)}`)
      })
    },
    [isLiveCampaign, activeCampaignId, showToast]
  )

  const handleSupplementMap = useCallback(
    async (instruction: string) => {
      if (!isLiveCampaign) {
        showToast('请先开启真实对局再定向补充地图')
        return
      }
      if (mapSupplementing) return
      setMapSupplementing(true)
      try {
        const res = await api.supplementMapBoard(activeCampaignId, instruction)
        if (res.mapBoard) setMapBoard(res.mapBoard)
        showToast(res.changed ? '已按你的要求定向补充勘察地图' : '当前公开记录中暂无可新增的空间信息')
      } catch (err) {
        showToast(`定向补充地图失败：${String(err instanceof Error ? err.message : err)}`)
      } finally {
        setMapSupplementing(false)
      }
    },
    [isLiveCampaign, activeCampaignId, mapSupplementing, showToast]
  )

  const handleSendMapMessage = useCallback(
    async (text: string) => {
      if (isLiveCampaign) {
        setMapLoading(true)
        try {
          const res = await api.sendMapMessage(activeCampaignId, text)
          if (res.message) {
            setMapChat((prev) =>
              prev.some((m) => m.id === res.message.id) ? prev : [...prev, res.message]
            )
          }
        } catch (err) {
          setMapLoading(false)
          showToast(`发送地图提问失败：${String(err)}`)
        }
        return
      }

      // Offline preview fallback
      const userMsg: MapChatMessage = {
        id: `map-u-${Date.now()}`,
        role: 'user',
        timestamp: activeCampaign.inGameTime,
        content: text,
      }
      setMapChat((prev) => [...prev, userMsg])
      setMapLoading(true)
      window.setTimeout(() => {
        setMapLoading(false)
        setMapChat((prev) => [
          ...prev,
          {
            id: `map-kp-${Date.now()}`,
            role: 'kp',
            timestamp: activeCampaign.inGameTime,
            content:
              '### 已探索区域（营口南堤 · 演示存档）\n\n```\n        [北 · 三号码头方向（仅目击汽灯）]\n                       │\n  ┌───────────────┐    │\n  │ 一层值班室     │────┼─── [后院木门（带插销）]\n  │ (气压计/铁炉)  │    │          │\n  ├───────────────┤    │    ┌─────┴──────┐\n  │ 楼梯与壁橱     │    │    │ 地下蓄水井  │ (两道铅封)\n  │ (通二楼风球台) │    │    └─────┬──────┘\n  └───────────────┘    │          ┆ 暗渠（未探明）\n                       ▼          ▼\n            ~~~~ 辽河口南滩（退潮滩涂） ~~~~\n```\n\n- **当前位置**：旧气象信号台一层值班室。\n- **未探明区域**：二楼风球台、地下蓄水井内部及暗渠出口。',
          },
        ])
      }, 650)
    },
    [isLiveCampaign, activeCampaignId, activeCampaign.inGameTime, showToast]
  )

  const handleClearMapChat = useCallback(async () => {
    setMapChat([])
    setStreamingMapMsg(null)
    setMapLoading(false)
    if (isLiveCampaign) {
      try {
        await api.clearMapChat(activeCampaignId)
      } catch (err) {
        showToast(`清空地图对话失败：${String(err)}`)
      }
    }
  }, [isLiveCampaign, activeCampaignId, showToast])

  const handleUpdateInventory = useCallback(
    (gear: string[], stashedGear: StashedItem[]) => {
      setInvestigator((prev) => ({ ...prev, gear, stashedGear }))
      if (isLiveCampaign) {
        void api.updateInventory(activeCampaignId, gear, stashedGear).catch((err) => {
          showToast(`更新物品清单失败：${String(err)}`)
        })
      }
    },
    [isLiveCampaign, activeCampaignId, showToast]
  )

  const handleRequestInventoryTransfer = useCallback(
    async (direction: 'stash' | 'retrieve', items: string[], location = '') => {
      if (!items.length) return
      if (madnessBout?.active) {
        showToast('当前处于疯狂发作期，无法自由整理物品')
        return
      }
      if (mandatoryPendingDice) {
        showToast('当前有强制理智检定或受击应对未结算，无法整理物品')
        return
      }
      if (focusStatus) {
        showToast('KP 正在推演当前回合，请稍候再整理物品')
        return
      }

      if (isLiveCampaign) {
        try {
          const res = await api.requestInventoryTransfer(
            activeCampaignId,
            direction,
            items,
            location
          )
          if (res.playerEntry) {
            setEntries((prev) =>
              prev.some((e) => e.id === res.playerEntry.id)
                ? prev
                : [...prev, res.playerEntry]
            )
          }
          setFocusStatus('KP 正在判定物品切换…')
        } catch (err) {
          showToast(`提交物品切换失败：${String(err)}`)
        }
        return
      }

      // Offline preview fallback
      const joined = items.join('、')
      if (direction === 'stash') {
        const loc = location.trim() || '手边暂存'
        setInvestigator((prev) => ({
          ...prev,
          gear: (prev.gear ?? []).filter((g) => !items.includes(g)),
          stashedGear: [
            ...(prev.stashedGear ?? []),
            ...items.map((item) => ({ item, location: loc })),
          ],
        }))
        setEntries((prev) => [
          ...prev,
          {
            id: `player-inv-${Date.now()}`,
            type: 'player_action',
            timestamp: activeCampaign.inGameTime,
            content: `（整理物品：尝试将「${joined}」暂放到「${loc}」）`,
          },
          {
            id: `kp-inv-${Date.now() + 1}`,
            type: 'kp_narration',
            timestamp: activeCampaign.inGameTime,
            content: `你将${joined}拢在一起妥善放到了${loc}，腾出了口袋里的空当。`,
          },
        ])
      } else {
        setInvestigator((prev) => ({
          ...prev,
          stashedGear: (prev.stashedGear ?? []).filter((s) => !items.includes(s.item)),
          gear: [...(prev.gear ?? []), ...items],
        }))
        setEntries((prev) => [
          ...prev,
          {
            id: `player-inv-${Date.now()}`,
            type: 'player_action',
            timestamp: activeCampaign.inGameTime,
            content: `（整理物品：尝试将「${joined}」带回身上）`,
          },
          {
            id: `kp-inv-${Date.now() + 1}`,
            type: 'kp_narration',
            timestamp: activeCampaign.inGameTime,
            content: `你把${joined}从存放处取回，重新收进大衣口袋与随身挎包里。`,
          },
        ])
      }
    },
    [
      isLiveCampaign,
      activeCampaignId,
      activeCampaign.inGameTime,
      madnessBout?.active,
      mandatoryPendingDice,
      focusStatus,
      showToast,
    ]
  )

  const handleUpdateCharacterNote = useCallback(
    (charId: string, note: string) => {
      const nextBoard: CharacterBoard = {
        ...characterBoard,
        characters: characterBoard.characters.map((c) =>
          c.id === charId ? { ...c, playerNote: note } : c
        ),
      }
      setCharacterBoard(nextBoard)
      if (isLiveCampaign) {
        void api.saveCharacterBoard(activeCampaignId, nextBoard).catch((err) => {
          showToast(`保存人物备注失败：${String(err)}`)
        })
      }
    },
    [characterBoard, isLiveCampaign, activeCampaignId, showToast]
  )

  const handleRefreshCharacterBoard = useCallback(async () => {
    if (!isLiveCampaign || characterRefreshing) return
    setCharacterRefreshing(true)
    try {
      const res = await api.refreshCharacterBoard(activeCampaignId)
      if (res.characterBoard) setCharacterBoard(res.characterBoard)
      showToast(
        res.changed === false
          ? 'KP 检查完毕：当前人物关系已是最新，无需改动'
          : '已静默更新最新人物关系（未新增对话轮次）'
      )
    } catch (err) {
      showToast(`刷新人物关系失败：${String(err)}`)
    } finally {
      setCharacterRefreshing(false)
    }
  }, [isLiveCampaign, activeCampaignId, characterRefreshing, showToast])

  const handleRefreshHandouts = useCallback(
    async (hint = '') => {
      if (!isLiveCampaign || handoutRefreshing) return
      const trimmedHint = hint.trim()
      setHandoutRefreshing(true)
      try {
        const res = await api.refreshHandouts(activeCampaignId, trimmedHint)
        if (res.handouts) {
          setHandouts(res.handouts)
          const returnedSet = new Set(
            res.handouts.filter((h) => h.possession === 'returned').map((h) => h.id)
          )
          setSelectedHandoutIdsForSend((prev) => prev.filter((id) => !returnedSet.has(id)))
          if (res.addedCount > 0 && res.handouts.length > 0) {
            const firstAdded = res.handouts.find((h) => res.addedTitles.includes(h.title))
            if (firstAdded) setSelectedHandoutId(firstAdded.id)
          }
        }
        if (res.addedCount > 0) {
          const preview = res.addedTitles
            .filter(Boolean)
            .slice(0, 2)
            .map((t) => `《${t}》`)
            .join('、')
          const suffix = res.addedCount > 2 ? `等 ${res.addedCount} 份` : ''
          showToast(`已静默补录 ${res.addedCount} 份档案：${preview}${suffix}`)
        } else if (res.changed) {
          showToast('已静默更新档案持有状态（未新增对话轮次）')
        } else if (trimmedHint) {
          showToast(`KP 核查完毕：暂未在公开剧情中确认「${trimmedHint}」，未补录`)
        } else {
          showToast('KP 核查完毕：当前档案已是最新，无需补录')
        }
      } catch (err) {
        showToast(`同步档案失败：${String(err)}`)
      } finally {
        setHandoutRefreshing(false)
      }
    },
    [isLiveCampaign, activeCampaignId, handoutRefreshing, showToast]
  )

  const handleCompactContext = async () => {
    if (!isLiveCampaign || compacting) return
    setCompacting(true)
    try {
      await api.compactContext(activeCampaignId)
    } catch (err) {
      setCompacting(false)
      showToast(`整理记忆失败：${String(err)}`)
    }
  }

  const formatTokens = (n: number) =>
    n >= 1000000 ? `${(n / 1000000).toFixed(1)}M` : `${Math.round(n / 1000)}k`

  const activeQuotaGroup = acpStatus?.connected
    ? selectQuotaGroup(quota, acpStatus.currentModelId || acpStatus.currentModel)
    : null

  const campaignActs = activeCampaign.acts ?? []
  const currentAct =
    activeCampaign.currentAct ??
    (campaignActs.length > 0 ? campaignActs[campaignActs.length - 1] : null)

  useEffect(() => {
    if (!actMenuOpen) return
    const onDocClick = (e: MouseEvent) => {
      if (actMenuRef.current && !actMenuRef.current.contains(e.target as Node)) {
        setActMenuOpen(false)
      setMobileTopMenuOpen(false)
      }
    }
    document.addEventListener('mousedown', onDocClick)
    return () => document.removeEventListener('mousedown', onDocClick)
  }, [actMenuOpen])

  const handleJumpToAct = (entryId: string) => {
    setActMenuOpen(false)
    setJumpToEntry({ id: entryId, nonce: Date.now() })
  }

  const handleToggleShelve = async (cid: string, shelved: boolean) => {
    try {
      const res = await api.setCampaignShelved(cid, shelved)
      const nextList = campaigns.map((c) =>
        c.id === cid ? { ...c, ...res.meta, shelved } : c
      )
      setCampaigns(nextList)
      const title = res.meta?.title || campaigns.find((c) => c.id === cid)?.title || '该存档'
      if (shelved && cid === activeCampaignId) {
        const nextVisible = nextList.find((c) => !c.shelved)
        if (nextVisible) {
          await loadLiveCampaign(nextVisible.id)
        } else {
          setActiveCampaignId('')
          setEntries([])
          setHandouts([])
          setNotes([])
          setCharacterBoard(EMPTY_CHARACTER_BOARD)
          setMapChat([])
          setMadnessBout(null)
        }
      }
      showToast(
        shelved
          ? `已归档收纳「${title}」（移出主列表与去重检索，可在侧栏底部封存盒随时恢复）`
          : `已将「${title}」恢复至主列表`
      )
    } catch (err) {
      showToast(`操作失败：${String(err)}`)
    }
  }

  if (remoteStatus.remoteMode && !remoteStatus.configured) {
    return (
      <RemoteConnectScreen
        status={remoteStatus}
        onConnected={() => setRemoteBootstrapTick((n) => n + 1)}
      />
    )
  }

  const handleMobileTouchStart = useCallback((e: React.TouchEvent<HTMLDivElement>) => {
    if (typeof window === 'undefined' || window.innerWidth >= 900) {
      swipeTouchRef.current = null
      return
    }
    if (e.touches.length !== 1) {
      swipeTouchRef.current = null
      return
    }
    const target = e.target as HTMLElement | null
    const selectedText = window.getSelection()?.toString()?.trim() ?? ''
    let ignored = Boolean(selectedText)
    let hScrollEl: HTMLElement | null = null
    let hScrollLeft = 0
    if (!ignored && target) {
      if (
        target.closest(
          '.modal-backdrop, .selection-popover, .map-sketch-stage, .map-sketch-svg, .map-board-root, .sketch-lightbox, .map-canvas-viewport, .map-canvas, .map-board, input, textarea, select, [contenteditable="true"]'
        )
      ) {
        ignored = true
      } else {
        // Track inner horizontal scroll containers (tables, code blocks, topbar chips) without blocking
        // swipe on normal chat paragraphs or when the scroller is already at its boundary.
        let cur: HTMLElement | null = target
        while (cur && cur !== e.currentTarget) {
          if (
            !cur.classList.contains('chat-scroll') &&
            !cur.classList.contains('main-pane') &&
            !cur.classList.contains('aux-body') &&
            !cur.classList.contains('campaign-list') &&
            cur.scrollWidth > cur.clientWidth + 6
          ) {
            const ovx = window.getComputedStyle(cur).overflowX
            if (ovx === 'auto' || ovx === 'scroll') {
              hScrollEl = cur
              hScrollLeft = cur.scrollLeft
              break
            }
          }
          cur = cur.parentElement
        }
      }
    }
    const t = e.touches[0]
    swipeTouchRef.current = {
      x: t.clientX,
      y: t.clientY,
      time: Date.now(),
      ignored,
      hScrollEl,
      hScrollLeft,
    }
  }, [])

  const handleMobileTouchEnd = useCallback(
    (e: React.TouchEvent<HTMLDivElement>) => {
      const start = swipeTouchRef.current
      swipeTouchRef.current = null
      if (!start || start.ignored || e.changedTouches.length !== 1) return
      if (typeof window === 'undefined' || window.innerWidth >= 900) return
      // Re-check if user just created a text selection during the touch
      if (window.getSelection()?.toString()?.trim()) return
      // If an inner horizontal scroller (e.g. a wide Markdown table) actually scrolled, keep it as a table scroll
      if (start.hScrollEl && Math.abs(start.hScrollEl.scrollLeft - start.hScrollLeft) > 3) {
        return
      }

      const t = e.changedTouches[0]
      const dx = t.clientX - start.x
      const dy = t.clientY - start.y
      const elapsed = Date.now() - start.time

      if (elapsed > 750 || Math.abs(dx) < 56 || Math.abs(dx) < Math.abs(dy) * 1.65) {
        return
      }

      if (!sidebarCollapsed) {
        if (dx < 0) setSidebarCollapsed(true)
        return
      }
      if (auxOpen) {
        if (dx > 0) setAuxOpen(false)
        return
      }
      if (dx > 0) {
        setSidebarCollapsed(false)
      } else {
        setAuxOpen(true)
      }
    },
    [sidebarCollapsed, auxOpen]
  )

  return (
    <div
      className="app-shell"
      onTouchStart={handleMobileTouchStart}
      onTouchEnd={handleMobileTouchEnd}
    >
      {(!sidebarCollapsed || auxOpen) && (
        <div
          className="mobile-sheet-backdrop"
          onClick={() => {
            setSidebarCollapsed(true)
            setAuxOpen(false)
          }}
        />
      )}
      <Sidebar
        collapsed={sidebarCollapsed}
        campaigns={visibleCampaigns}
        activeCampaignId={activeCampaignId}
        investigator={investigator}
        rulesetManifest={activeRulesetManifest}
        acpConnected={acpStatus === null ? null : Boolean(acpStatus.connected)}
        subscriptionTier={acpStatus?.subscriptionTier}
        currentModelId={acpStatus?.currentModelId || acpStatus?.currentModel}
        quota={quota}
        quotaRefreshing={quotaRefreshing}
        onSelectCampaign={(cid) => {
          void handleSelectCampaign(cid)
          if (typeof window !== 'undefined' && window.innerWidth < 900) {
            setSidebarCollapsed(true)
          }
        }}
        onToggleShelve={backendOnline ? (cid, sh) => void handleToggleShelve(cid, sh) : undefined}
        onOpenNewCampaign={() => {
          setNewCampaignOpen(true)
          if (typeof window !== 'undefined' && window.innerWidth < 900) {
            setSidebarCollapsed(true)
          }
        }}
        onOpenSheet={() => {
          openSheet()
          if (typeof window !== 'undefined' && window.innerWidth < 900) {
            setSidebarCollapsed(true)
          }
        }}
        onOpenAcpAuth={() => setAcpModalOpen(true)}
        onRefreshQuota={() => void refreshQuota(true)}
      />

      <main className="main-pane">
        <header className="topbar">
          <div className="topbar-left">
            <button
              className={`icon-btn ${!sidebarCollapsed ? 'active' : ''}`}
              onClick={() =>
                setSidebarCollapsed((v) => {
                  const nextCollapsed = !v
                  if (!nextCollapsed && typeof window !== 'undefined' && window.innerWidth < 900) {
                    setAuxOpen(false)
                  }
                  return nextCollapsed
                })
              }
              title="切换左侧档案栏"
            >
              <PanelLeft size={16} />
            </button>

            <div className="scene-breadcrumb">
              <h1 title={activeCampaign.title}>{activeCampaign.title}</h1>
              <span className="scene-clock tabular">
                <span className="scene-time">
                  <Clock size={12} />
                  <span>{activeCampaign.inGameTime}</span>
                </span>
                {activeCampaign.weather && activeCampaign.weather !== '—' && (
                  <span className="scene-weather" title={activeCampaign.weather}>
                    <CloudRain size={12} />
                    <span>{activeCampaign.weather}</span>
                  </span>
                )}
              </span>
            </div>
          </div>

          <div className="topbar-right" ref={menuRef}>
            {currentAct && (
              <div className="act-nav-wrap" ref={actMenuRef}>
                <button
                  type="button"
                  className={`act-nav-btn ${actMenuOpen ? 'active' : ''}`}
                  onClick={() => setActMenuOpen((v) => !v)}
                  title={`${currentAct.label} · ${currentAct.title}（点击展开幕次目录跳转）`}
                >
                  <BookOpen size={12} />
                  <span className="act-nav-label">{currentAct.label}</span>
                  <span className="act-nav-title">{currentAct.title}</span>
                  <ChevronDown size={11} className="act-nav-caret" />
                </button>
                {actMenuOpen && (
                  <div className="act-popover animate-entry">
                    <div className="act-popover-head">
                      <span>幕次目录</span>
                      <span className="tabular">{campaignActs.length || 1} 幕</span>
                    </div>
                    <div className="act-popover-list">
                      {(campaignActs.length > 0 ? campaignActs : [currentAct]).map((act) => {
                        const isCur = act.id === currentAct.id
                        return (
                          <button
                            key={act.id}
                            type="button"
                            className={`act-popover-item ${isCur ? 'current' : ''}`}
                            onClick={() => handleJumpToAct(act.id)}
                          >
                            <div className="act-popover-row">
                              <span className="act-popover-badge">{act.label}</span>
                              <span className="act-popover-name">{act.title}</span>
                            </div>
                            {(act.inGameTime || act.location) && (
                              <div className="act-popover-sub tabular">
                                {[act.inGameTime, act.location].filter(Boolean).join(' · ')}
                              </div>
                            )}
                          </button>
                        )
                      })}
                    </div>
                  </div>
                )}
              </div>
            )}
            {showDemoCampaigns && !isLiveCampaign && (
              <>
                <button
                  className={`ghost-top-btn ${demoMenuOpen ? 'active' : ''}`}
                  onClick={() => setDemoMenuOpen((v) => !v)}
                  title="演示触发器"
                >
                  <MoreHorizontal size={15} />
                  <span>演示</span>
                </button>

                {demoMenuOpen && (
                  <div className="demo-popover animate-entry">
                    <div className="demo-popover-title">离线界面预览触发器</div>
                    <button className="demo-menu-item" onClick={triggerSkillDemo}>
                      <Dices size={14} />
                      插入明骰卡片（烧幸运 / 孤注一掷）
                    </button>
                    <button className="demo-menu-item" onClick={triggerSanityDemo}>
                      <Brain size={14} />
                      插入理智检定 SC 卡片
                    </button>
                    <button className="demo-menu-item" onClick={triggerMadnessBoutDemo}>
                      <Brain size={14} />
                      模拟临时疯狂 1d4 发作（3选1 + 20%失控）
                    </button>
                    <button className="demo-menu-item" onClick={triggerCombatDemo}>
                      <Swords size={14} />
                      插入近战应对卡片
                    </button>
                    <button className="demo-menu-item" onClick={triggerStealthDemo}>
                      <EyeOff size={14} />
                      模拟暗骰静默推进
                    </button>
                    <button className="demo-menu-item" onClick={triggerHandoutDemo}>
                      <Newspaper size={14} />
                      派发纸质资料到明仓
                    </button>
                    <button
                      className="demo-menu-item"
                      onClick={() => {
                        setDemoMenuOpen(false)
                        setNewCampaignOpen(true)
                      }}
                    >
                      <Compass size={14} />
                      预览开局前传进度条
                    </button>
                  </div>
                )}
              </>
            )}

            {isLiveCampaign && (
              <button
                className={`ghost-top-btn desktop-top-only ${
                  activeCampaign.tutorialMode || activeCampaign.difficultyMode === 'beginner'
                    ? 'active'
                    : ''
                }`}
                disabled={Boolean(activeCampaign.tutorialMode)}
                onClick={async () => {
                  if (!activeCampaignId || activeCampaign.tutorialMode) return
                  const next = activeCampaign.difficultyMode === 'beginner' ? 'classic' : 'beginner'
                  try {
                    await api.updateDifficulty(activeCampaignId, next)
                    setCampaigns((prev) =>
                      prev.map((c) =>
                        c.id === activeCampaignId ? { ...c, difficultyMode: next } : c
                      )
                    )
                    showToast(
                      next === 'beginner'
                        ? '已切换为「新手友好」模式（张力不减，开启防秒杀缓冲与跨幕回补幸运）'
                        : '已切换为「经典冷峻」CoC 7e 标准模式'
                    )
                  } catch (err) {
                    showToast(`切换失败：${String(err)}`)
                  }
                }}
                title={
                  activeCampaign.tutorialMode
                    ? '新手引导模式已锁定为「新手友好」难度'
                    : activeCampaign.difficultyMode === 'beginner'
                      ? '当前为新手友好模式（点击可切换为经典冷峻 CoC 7e）'
                      : '当前为经典冷峻 CoC 7e（点击可切换为新手友好模式）'
                }
              >
                {activeCampaign.tutorialMode ? (
                  <GraduationCap size={14} />
                ) : (
                  <ShieldCheck size={14} />
                )}
                <span>
                  {activeCampaign.tutorialMode
                    ? '教学新手模式'
                    : activeCampaign.difficultyMode === 'beginner'
                      ? '新手友好'
                      : '经典模式'}
                </span>
              </button>
            )}

            {isLiveCampaign && !activeCampaign.tutorialMode && (
              <button
                className={`ghost-top-btn desktop-top-only ${directiveModalOpen ? 'active' : ''}`}
                onClick={() => {
                  setDirectiveDraft(activeCampaign.kpDirective ?? '')
                  setDirectiveModalOpen(true)
                }}
                title="查看或修改本局全局 KP 指令（无预设，自由定制带团准则）"
              >
                <ScrollText size={14} />
                <span>KP 指令</span>
                {Boolean(activeCampaign.kpDirective?.trim()) && (
                  <span className="directive-active-dot" />
                )}
              </button>
            )}

            {isLiveCampaign && activeCampaign.status === 'archived' && (
              <>
                <button
                  className={`ghost-top-btn desktop-top-only novel-top-btn ${novelModalOpen ? 'active' : ''}`}
                  onClick={() => setNovelModalOpen(true)}
                  title="结团后可选：按任意视角一键将本局跑团改编为小说"
                >
                  <Feather size={14} />
                  <span>{novelGenerating ? '小说生成中…' : '结团小说'}</span>
                </button>
                <button
                  className={`ghost-top-btn desktop-top-only ${isArchiveLocked ? 'active' : ''}`}
                  onClick={async () => {
                    if (!activeCampaignId) return
                    try {
                      const nextLocked = !isArchiveLocked
                      const res = await api.setCampaignArchiveLocked(activeCampaignId, nextLocked)
                      setCampaigns((prev) =>
                        prev.map((c) => (c.id === activeCampaignId ? { ...c, ...res.meta } : c))
                      )
                      showToast(
                        nextLocked
                          ? '已正式封档锁定本局输入（随时可点「解除封档」重开复盘）'
                          : '已解除封档锁定，可继续与 KP 商量善后或复盘'
                      )
                    } catch (err) {
                      showToast(err instanceof Error ? err.message : '操作失败')
                    }
                  }}
                  title={
                    isArchiveLocked
                      ? '重新开放本局对话，继续与守秘人商量善后或复盘'
                      : '聊完善后与复盘后，点此正式封档锁定本局输入'
                  }
                >
                  {isArchiveLocked ? <Unlock size={14} /> : <Lock size={14} />}
                  <span>{isArchiveLocked ? '解除封档' : '确认封档'}</span>
                </button>
              </>
            )}

            {(() => {
              const hasSyncConflict = (syncStatus?.conflicts?.length ?? 0) > 0
              const hasRemoteUpdate = Boolean(
                !hasSyncConflict && syncStatus?.remoteUpdates?.[activeCampaignId]
              )
              return (
                <button
                  className={`ghost-top-btn desktop-top-only sync-top-btn ${
                    hasSyncConflict
                      ? 'sync-conflict'
                      : hasRemoteUpdate
                        ? 'sync-update'
                        : syncStatus?.state === 'offline'
                          ? 'sync-offline'
                          : syncStatus?.config.configured
                            ? 'sync-ready'
                            : ''
                  }`}
                  onClick={() => setSyncModalOpen(true)}
                  title="Cloudflare R2 端到端加密云同步"
                >
                  {hasSyncConflict ? (
                    <AlertTriangle size={14} />
                  ) : syncStatus?.state === 'offline' ? (
                    <CloudOff size={14} />
                  ) : syncStatus?.state === 'syncing' ? (
                    <RefreshCw size={14} className="spin" />
                  ) : (
                    <Cloud size={14} />
                  )}
                  <span>
                    {hasSyncConflict
                      ? '同步冲突'
                      : syncStatus?.state === 'syncing'
                        ? '同步中'
                        : hasRemoteUpdate
                          ? '云端有更新'
                          : syncStatus?.state === 'offline'
                            ? '待同步'
                            : syncStatus?.config.configured
                              ? '已同步'
                              : '云同步'}
                  </span>
                </button>
              )
            })()}

            {remoteStatus.remoteMode && (
              <>
                <button
                  type="button"
                  className={`ghost-top-btn desktop-top-only remote-host-pill ${
                    remoteStatus.hostOnline ? 'online' : 'offline'
                  }`}
                  onClick={() => {
                    if (window.confirm('要断开当前远程主机并重新输入配对码吗？')) {
                      relayTransport.disconnectAndClear()
                    }
                  }}
                  title={
                    remoteStatus.hostOnline
                      ? `已端到端加密连接：${remoteStatus.hostDeviceName || '远端主机'}（点击可切换/断开）`
                      : '远端主机当前未在线（点击可重新配对）'
                  }
                >
                  {remoteStatus.hostOnline ? <Wifi size={14} /> : <WifiOff size={14} />}
                  <span>
                    {remoteStatus.hostOnline
                      ? isDesktopCapableRuntime() && remoteStatus.hostDeviceName
                        ? remoteStatus.hostDeviceName
                        : '主机在线'
                      : '主机离线'}
                  </span>
                </button>
                {isDesktopCapableRuntime() && (
                  <button
                    type="button"
                    className="ghost-top-btn"
                    onClick={() => relayTransport.exitDesktopRemoteMode()}
                    title="切回本机桌面模式（连接本机后端）"
                  >
                    <Monitor size={14} />
                    <span>切回本机</span>
                  </button>
                )}
              </>
            )}

            <button
              className={`ghost-top-btn ${auxOpen ? 'active' : ''}`}
              onClick={() => {
                setAuxOpen((v) => {
                  const next = !v
                  if (next && typeof window !== 'undefined' && window.innerWidth < 900) {
                    setSidebarCollapsed(true)
                  }
                  return next
                })
              }}
            >
              <FolderOpen size={14} />
              <span>档案 ({handouts.length})</span>
              {unreadCount > 0 && <span className="unread-dot" />}
            </button>

            <button
              className="icon-btn desktop-top-only"
              onClick={() => setTheme((t) => (t === 'dark' ? 'light' : 'dark'))}
              title="切换暗色 / 浅色"
            >
              {theme === 'dark' ? <Sun size={15} /> : <Moon size={15} />}
            </button>

            <button
              type="button"
              className={`icon-btn mobile-top-more-btn ${mobileTopMenuOpen ? 'active' : ''}`}
              onClick={() => setMobileTopMenuOpen((v) => !v)}
              title="查看时间/天气与更多工具"
              aria-label="展开顶栏详情与菜单"
            >
              <MoreVertical size={18} />
            </button>
          </div>
        </header>

        {mobileTopMenuOpen && (
          <>
            <div
              className="mobile-top-popover-backdrop"
              onClick={() => setMobileTopMenuOpen(false)}
            />
            <div className="mobile-top-popover animate-entry" role="dialog" aria-label="场景信息与工具菜单">
              <div className="mobile-top-info-card">
                <div className="mobile-top-info-title">{activeCampaign.title}</div>
                <div className="mobile-top-info-row tabular">
                  <Clock size={13} />
                  <span>{activeCampaign.inGameTime}</span>
                </div>
                {activeCampaign.location && activeCampaign.location !== '待定' && (
                  <div className="mobile-top-info-row">
                    <Compass size={13} />
                    <span>{activeCampaign.location}</span>
                  </div>
                )}
                {activeCampaign.weather && activeCampaign.weather !== '—' && (
                  <div className="mobile-top-info-row">
                    <CloudRain size={13} />
                    <span>{activeCampaign.weather}</span>
                  </div>
                )}
                {currentAct && (
                  <div className="mobile-top-acts">
                    <div className="mobile-top-acts-head">
                      <BookOpen size={12} />
                      <span>
                        当前：{currentAct.label} · {currentAct.title}
                      </span>
                    </div>
                    {campaignActs.length > 1 && (
                      <div className="mobile-top-acts-list">
                        {campaignActs.map((act) => (
                          <button
                            key={act.id}
                            type="button"
                            className={`mobile-top-act-chip ${act.id === currentAct.id ? 'current' : ''}`}
                            onClick={() => {
                              setMobileTopMenuOpen(false)
                              handleJumpToAct(act.id)
                            }}
                          >
                            {act.label} · {act.title}
                          </button>
                        ))}
                      </div>
                    )}
                  </div>
                )}
              </div>

              <div className="mobile-top-actions">
                {isLiveCampaign && (
                  <button
                    type="button"
                    className="mobile-top-action-item"
                    disabled={Boolean(activeCampaign.tutorialMode)}
                    onClick={async () => {
                      if (!activeCampaignId || activeCampaign.tutorialMode) return
                      const next = activeCampaign.difficultyMode === 'beginner' ? 'classic' : 'beginner'
                      setMobileTopMenuOpen(false)
                      try {
                        await api.updateDifficulty(activeCampaignId, next)
                        setCampaigns((prev) =>
                          prev.map((c) =>
                            c.id === activeCampaignId ? { ...c, difficultyMode: next } : c
                          )
                        )
                        showToast(
                          next === 'beginner'
                            ? '已切换为「新手友好」模式'
                            : '已切换为「经典冷峻」CoC 7e 标准模式'
                        )
                      } catch (err) {
                        showToast(`切换失败：${String(err)}`)
                      }
                    }}
                  >
                    {activeCampaign.tutorialMode ? <GraduationCap size={15} /> : <ShieldCheck size={15} />}
                    <span>
                      规则模式：
                      {activeCampaign.tutorialMode
                        ? '教学新手'
                        : activeCampaign.difficultyMode === 'beginner'
                          ? '新手友好（点此切经典）'
                          : '经典冷峻（点此切新手）'}
                    </span>
                  </button>
                )}

                {isLiveCampaign && !activeCampaign.tutorialMode && (
                  <button
                    type="button"
                    className="mobile-top-action-item"
                    onClick={() => {
                      setMobileTopMenuOpen(false)
                      setDirectiveDraft(activeCampaign.kpDirective ?? '')
                      setDirectiveModalOpen(true)
                    }}
                  >
                    <ScrollText size={15} />
                    <span>
                      KP 全局指令{activeCampaign.kpDirective?.trim() ? '（已设置）' : ''}
                    </span>
                  </button>
                )}

                {isLiveCampaign && activeCampaign.status === 'archived' && (
                  <>
                    <button
                      type="button"
                      className="mobile-top-action-item"
                      onClick={() => {
                        setMobileTopMenuOpen(false)
                        setNovelModalOpen(true)
                      }}
                    >
                      <Feather size={15} />
                      <span>{novelGenerating ? '结团小说生成中…' : '结团改编小说'}</span>
                    </button>
                    <button
                      type="button"
                      className="mobile-top-action-item"
                      onClick={async () => {
                        if (!activeCampaignId) return
                        setMobileTopMenuOpen(false)
                        try {
                          const nextLocked = !isArchiveLocked
                          const res = await api.setCampaignArchiveLocked(activeCampaignId, nextLocked)
                          setCampaigns((prev) =>
                            prev.map((c) => (c.id === activeCampaignId ? { ...c, ...res.meta } : c))
                          )
                          showToast(nextLocked ? '已封档锁定本局' : '已解除封档锁定')
                        } catch (err) {
                          showToast(err instanceof Error ? err.message : '操作失败')
                        }
                      }}
                    >
                      {isArchiveLocked ? <Unlock size={15} /> : <Lock size={15} />}
                      <span>{isArchiveLocked ? '解除封档锁定' : '确认封档锁定'}</span>
                    </button>
                  </>
                )}

                <button
                  type="button"
                  className="mobile-top-action-item"
                  onClick={() => {
                    setMobileTopMenuOpen(false)
                    setSyncModalOpen(true)
                  }}
                >
                  <Cloud size={15} />
                  <span>
                    云同步状态：
                    {(syncStatus?.conflicts?.length ?? 0) > 0
                      ? '存在冲突'
                      : syncStatus?.state === 'syncing'
                        ? '同步中…'
                        : syncStatus?.config.configured
                          ? '已配置'
                          : '未配置'}
                  </span>
                </button>

                {remoteStatus.remoteMode && (
                  <button
                    type="button"
                    className="mobile-top-action-item"
                    onClick={() => {
                      setMobileTopMenuOpen(false)
                      if (window.confirm('要断开当前远程主机并重新输入配对码吗？')) {
                        relayTransport.disconnectAndClear()
                      }
                    }}
                  >
                    {remoteStatus.hostOnline ? <Wifi size={15} /> : <WifiOff size={15} />}
                    <span>
                      远程主机：{remoteStatus.hostOnline ? (remoteStatus.hostDeviceName || '在线') : '离线'}（点此切换）
                    </span>
                  </button>
                )}

                <button
                  type="button"
                  className="mobile-top-action-item"
                  onClick={() => {
                    setTheme((t) => (t === 'dark' ? 'light' : 'dark'))
                    setMobileTopMenuOpen(false)
                  }}
                >
                  {theme === 'dark' ? <Sun size={15} /> : <Moon size={15} />}
                  <span>切换为{theme === 'dark' ? '浅色' : '暗色'}主题</span>
                </button>
              </div>
            </div>
          </>
        )}

        {remoteStatus.remoteMode && !remoteStatus.hostOnline && (
          <div className="remote-offline-banner animate-entry">
            <WifiOff size={14} />
            <span>
              {remoteStatus.reconnecting
                ? '正在重新连接 Cloudflare 加密中继…'
                : '远端主机（电脑端或 Linux 内核）当前未在线，请确认远端已启动并开启加密中继。'}
            </span>
            <button
              type="button"
              className="sync-banner-btn"
              onClick={() => relayTransport.ensureConnected()}
            >
              立即重试
            </button>
            {isDesktopCapableRuntime() && (
              <button
                type="button"
                className="sync-banner-btn"
                onClick={() => relayTransport.exitDesktopRemoteMode()}
              >
                切回本机
              </button>
            )}
          </div>
        )}

        {isLiveCampaign && activeCampaign.shelved && (
          <div className="shelved-banner animate-entry">
            <Archive size={13} />
            <span>此存档目前处于「封存归档」状态（已隐藏于主列表且不参与新局去重检索）</span>
            <button
              type="button"
              className="sync-banner-btn"
              onClick={() => void handleToggleShelve(activeCampaignId, false)}
            >
              恢复至主列表
            </button>
          </div>
        )}

        {syncStatus?.remoteUpdates?.[activeCampaignId] &&
          !(syncStatus?.conflicts ?? []).some((c) => c.campaignId === activeCampaignId) && (
          <div className="sync-remote-banner animate-entry">
            <Cloud size={14} />
            <span>
              检测到来自{' '}
              <strong>
                {syncStatus.remoteUpdates[activeCampaignId].deviceName || '另一台设备'}
              </strong>{' '}
              的新进度（rev #{syncStatus.remoteUpdates[activeCampaignId].remoteRev}）
            </span>
            <button
              className="sync-banner-btn"
              onClick={async () => {
                try {
                  const res = await api.syncSingleCampaign(activeCampaignId)
                  setSyncStatus(res.status)
                  if (res.ok) {
                    await loadLiveCampaign(activeCampaignId)
                  } else if (res.action === 'conflict') {
                    setSyncModalOpen(true)
                    showToast('检测到双端并发冲突，请在弹窗中选择保留方案')
                  }
                } catch (err) {
                  showToast(`拉取失败：${String(err)}`)
                }
              }}
            >
              拉取增量
            </button>
          </div>
        )}

        <ChatStream
          campaignId={activeCampaignId}
          liveMode={isLiveCampaign}
          entries={entries}
          streamingKp={streamingKp}
          currentLuck={investigator.vitals.luck}
          currentInt={investigator.characteristics.INT}
          dodgeValue={
            investigator.skills.find((s) => s.name === '闪避')?.value ?? 32
          }
          brawlValue={
            investigator.skills.find((s) => s.name === '斗殴')?.value ?? 25
          }
          investigator={investigator}
          teammates={teammates}
          rulesetManifest={activeRulesetManifest}
          undoStatus={undoStatus}
          undoing={undoing}
          kpBusy={Boolean(focusStatus) || Boolean(streamingKp)}
          jumpToEntry={jumpToEntry}
          onOpenHandout={openHandout}
          onDiceComplete={handleDiceComplete}
          onRequestPush={handleRequestPush}
          onUndoLastTurn={() => void handleUndoLastTurn()}
        />

        <div className="composer-wrap">
          <div className="composer-inner">
            {focusStatus && (
              <div className="live-focus-bar animate-entry">
                <span className="live-focus-dot pulse-dot" />
                <span>{focusStatus}</span>
              </div>
            )}

            {madnessBout?.active ? (
              <div className="madness-panel animate-entry">
                <div className="madness-panel-head">
                  <div className="madness-panel-title">
                    <Brain size={14} />
                    <strong>
                      {madnessBout.madnessType || '临时疯狂'}发作 · {madnessBout.symptomName}
                    </strong>
                    <span className="madness-round-badge tabular">
                      第 {madnessBout.roundIndex} / {madnessBout.totalRounds} 轮
                    </span>
                  </div>
                  <span className="madness-panel-sub">
                    输入已锁定 · 20% 概率意志失控偏离所选
                  </span>
                </div>

                {madnessBout.choices.length > 0 ? (
                  <div className="madness-choice-list">
                    {madnessBout.choices.map((opt, idx) => (
                      <button
                        key={opt.id}
                        className="madness-choice-btn"
                        disabled={madnessSubmitting || Boolean(focusStatus)}
                        onClick={() => void handleSelectMadnessChoice(idx)}
                      >
                        <span className="madness-choice-idx tabular">{idx + 1}</span>
                        <span className="madness-choice-text">{opt.text}</span>
                      </button>
                    ))}
                  </div>
                ) : (
                  <div className="madness-waiting-note">
                    意识失控中，请先完成当前检定或等待局势演变…
                  </div>
                )}
              </div>
            ) : mandatoryPendingDice ? (
              <div className="mandatory-dice-lock animate-entry">
                <div className="mandatory-dice-lock-info">
                  {mandatoryPendingDice.request.kind === 'sanity' ? (
                    <Brain size={15} />
                  ) : (
                    <Swords size={15} />
                  )}
                  <div>
                    <strong>
                      {mandatoryPendingDice.request.kind === 'sanity'
                        ? '强制理智检定（SC）· 输入已锁定'
                        : '强制近战受击应对 · 输入已锁定'}
                    </strong>
                    <span>
                      {mandatoryPendingDice.request.title} — 不可跳过，请先完成上方掷骰卡片结算
                    </span>
                  </div>
                </div>
                <button
                  type="button"
                  className="sync-secondary-btn"
                  onClick={() => {
                    const el = document.getElementById(
                      `dice-entry-${mandatoryPendingDice.id}`
                    )
                    el?.scrollIntoView({ behavior: 'smooth', block: 'center' })
                  }}
                >
                  定位到检定卡片
                </button>
              </div>
            ) : (
              <>
                {isLiveCampaign && activeCampaign?.status === 'chargen' && activeCampaign?.tutorialMode && (
                  <div className="chargen-link-bar tutorial-chargen-bar animate-entry">
                    <span className="chargen-link-bar-left">
                      <GraduationCap size={14} style={{ color: 'var(--accent)', flexShrink: 0 }} />
                      <span>
                        新手引导车卡中 · 禁止导入外部表格，请跟随守秘人逐项了解属性并完成建卡
                      </span>
                    </span>
                  </div>
                )}

                {isLiveCampaign && activeCampaign?.status === 'chargen' && !activeCampaign?.tutorialMode && (
                  <div className="chargen-link-bar animate-entry">
                    <span className="chargen-link-bar-left">
                      <Link2 size={13} style={{ color: 'var(--accent)', flexShrink: 0 }} />
                      <span>车卡阶段 · 可直接对话建卡，或关联已有调查员 .xlsx 交由 KP 审阅适配性</span>
                    </span>
                    <span className="chargen-link-bar-actions">
                      <button
                        type="button"
                        className="chargen-link-btn"
                        disabled={Boolean(focusStatus) || Boolean(streamingKp)}
                        onClick={() => setLinkInvModalOpen(true)}
                      >
                        <Link2 size={12} />
                        关联已有车卡
                      </button>
                      <button
                        type="button"
                        className="chargen-link-btn"
                        disabled={Boolean(focusStatus) || Boolean(streamingKp)}
                        onClick={() => chargenUploadRef.current?.click()}
                      >
                        <Upload size={12} />
                        上传 .xlsx
                      </button>
                      <input
                        ref={chargenUploadRef}
                        type="file"
                        accept=".xlsx"
                        style={{ display: 'none' }}
                        onChange={(e) => {
                          const f = e.target.files?.[0]
                          if (f) void handleImportExcel(f)
                          e.target.value = ''
                        }}
                      />
                    </span>
                  </div>
                )}

                {attachedHandouts.length > 0 && (
                  <div className="attached-notes-bar attached-handouts-bar animate-entry">
                    <span className="attached-notes-label">
                      <FolderOpen size={12} />
                      出示档案 ({attachedHandouts.length})
                    </span>
                    <div className="attached-notes-chips">
                      {attachedHandouts.map((h) => (
                        <span key={h.id} className="attached-note-chip">
                          <span className="attached-note-chip-text">
                            {h.title.slice(0, 22)}
                            {h.title.length > 22 ? '…' : ''}
                          </span>
                          <button
                            type="button"
                            className="attached-note-chip-rm"
                            onClick={() => handleToggleHandoutForSend(h.id)}
                            title="取消出示"
                          >
                            <X size={11} />
                          </button>
                        </span>
                      ))}
                    </div>
                    <button
                      type="button"
                      className="attached-notes-clear"
                      onClick={handleClearSelectedHandouts}
                    >
                      清空
                    </button>
                  </div>
                )}

                {attachedNotes.length > 0 && (
                  <div className="attached-notes-bar animate-entry">
                    <span className="attached-notes-label">
                      <BookMarked size={12} />
                      出示手记 ({attachedNotes.length})
                    </span>
                    <div className="attached-notes-chips">
                      {attachedNotes.map((n) => {
                        const snippet = (n.quote || n.comment || n.source).slice(0, 18)
                        return (
                          <span key={n.id} className="attached-note-chip">
                            <span className="attached-note-chip-text">
                              {snippet}
                              {(n.quote || n.comment || '').length > 18 ? '…' : ''}
                            </span>
                            <button
                              type="button"
                              className="attached-note-chip-rm"
                              onClick={() => handleToggleNoteSelect(n.id)}
                              title="取消引用"
                            >
                              <X size={11} />
                            </button>
                          </span>
                        )
                      })}
                    </div>
                    <button
                      type="button"
                      className="attached-notes-clear"
                      onClick={handleClearSelectedNotes}
                    >
                      清空
                    </button>
                  </div>
                )}

                {(stagedCast || stagedCompose) && (
                  <div className="attached-abilities-bar">
                    {stagedCast && (
                      <span className={`attached-ability-chip ${stagedCast.useHpFallback ? 'danger' : 'cast'}`}>
                        <span>
                          ✨ 待施放：{stagedCast.name}（−{stagedCast.cost}{' '}
                          {stagedCast.useHpFallback ? 'HP 以血代蓝' : 'MP'}，发送时自动扣费）
                        </span>
                        <button
                          type="button"
                          className="attached-note-chip-rm"
                          onClick={() => setStagedCast(null)}
                          title="取消本次施放"
                        >
                          <X size={11} />
                        </button>
                      </span>
                    )}
                    {stagedCompose && (
                      <span className="attached-ability-chip compose">
                        <span>
                          🧪 待构筑：{stagedCompose.name}（复杂度 {stagedCompose.cost}
                          {stagedCompose.checkSkill
                            ? ` · 需 ${stagedCompose.checkSkill} ${stagedCompose.difficultyLabel}检定，成功自动入卡`
                            : ''}
                          ）
                        </span>
                        <button
                          type="button"
                          className="attached-note-chip-rm"
                          onClick={() => setStagedCompose(null)}
                          title="取消本次构筑申请"
                        >
                          <X size={11} />
                        </button>
                      </span>
                    )}
                  </div>
                )}

                {isLiveCampaign &&
                  activeCampaign?.status === 'archived' &&
                  !isArchiveLocked &&
                  !sendLockReason && (
                    <div className="composer-epilogue-bar" role="status">
                      <span>
                        已进入结团后日谈与复盘阶段，可继续与 KP 商量善后、成长或询问幕后真相；聊完后由你自行封档。
                      </span>
                      <button
                        type="button"
                        className="composer-epilogue-lock-btn"
                        onClick={async () => {
                          if (!activeCampaignId) return
                          try {
                            const res = await api.setCampaignArchiveLocked(activeCampaignId, true)
                            setCampaigns((prev) =>
                              prev.map((c) =>
                                c.id === activeCampaignId ? { ...c, ...res.meta } : c
                              )
                            )
                            showToast('已正式封档锁定本局输入（随时可点右上角「解除封档」重开）')
                          } catch (err) {
                            showToast(err instanceof Error ? err.message : '封档失败')
                          }
                        }}
                      >
                        <Lock size={11} />
                        <span>确认封档</span>
                      </button>
                    </div>
                  )}

                {sendLockReason && (
                  <div className="composer-lock-hint" role="status" aria-live="polite">
                    {isArchiveLocked ? <Lock size={12} /> : <Loader2 size={12} className="spin" />}
                    <span>
                      {sendLockReason}
                      {!isArchiveLocked && !mandatoryPendingDice && !madnessBout?.active
                        ? '（可先输入草稿，完成后自动解锁发送）'
                        : ''}
                    </span>
                  </div>
                )}

                <div className="composer-box">
                  <textarea
                    ref={textareaRef}
                    className="composer-textarea"
                    rows={1}
                    placeholder={
                      stagedCast
                        ? `描述你要对谁、如何施放「${stagedCast.name}」，或直接回车施放…`
                        : stagedCompose
                          ? `可补充说明你如何构筑「${stagedCompose.name}」，或直接回车提交检定…`
                          : attachedHandouts.length > 0 || attachedNotes.length > 0
                        ? `输入你要对对方说的话，或直接回车出示已选的 ${
                            attachedHandouts.length > 0
                              ? `${attachedHandouts.length} 份档案`
                              : ''
                          }${
                            attachedHandouts.length > 0 && attachedNotes.length > 0
                              ? '与 '
                              : ''
                          }${
                            attachedNotes.length > 0
                              ? `${attachedNotes.length} 条手记`
                              : ''
                          }…`
                        : sendLockReason
                          ? '可先在此输入草稿，待本轮结束后再发送…'
                          : '输入你的行动或对话…'
                    }
                    value={inputText}
                    onChange={(e) => {
                      setInputText(e.target.value)
                      e.target.style.height = 'auto'
                      e.target.style.height = `${Math.min(140, e.target.scrollHeight)}px`
                    }}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
                        e.preventDefault()
                        if (!sendLockReason) {
                          void handleSend()
                        }
                      }
                    }}
                  />
                  <button
                    className="send-btn"
                    onClick={() => void handleSend()}
                    disabled={
                      Boolean(sendLockReason) ||
                      (!inputText.trim() &&
                        attachedNotes.length === 0 &&
                        attachedHandouts.length === 0 &&
                        !stagedCast &&
                        !stagedCompose)
                    }
                    title={sendLockReason ?? '发送 (Enter)'}
                  >
                    {sendLockReason && !mandatoryPendingDice && !isArchiveLocked ? (
                      <Loader2 size={15} className="spin" />
                    ) : (
                      <ArrowUp size={16} />
                    )}
                  </button>
                </div>
              </>
            )}

            <div className="composer-hint">
              <span style={{ display: 'inline-flex', alignItems: 'center', gap: 8 }}>
                {isLiveCampaign ? (
                  <>
                    <span className="tabular">
                      上下文 {formatTokens(contextUsage.used)} / {formatTokens(contextUsage.size)}
                    </span>
                    <button
                      className="context-compact-btn"
                      onClick={() => void handleCompactContext()}
                      disabled={compacting || Boolean(focusStatus)}
                      title="先归档 KP 暗仓备忘与角色记忆，再执行原生 /compact 压缩并回捞真值"
                    >
                      <Minimize2 size={11} />
                      {compacting ? '整理中…' : '整理记忆'}
                    </button>
                    {activeQuotaGroup && activeQuotaGroup.buckets.length > 0 && (
                      <button
                        type="button"
                        className="composer-quota-pill tabular"
                        onClick={() => setAcpModalOpen(true)}
                        title={activeQuotaGroup.buckets
                          .map((b) => formatBucketTooltip(activeQuotaGroup.name, b))
                          .join('\n')}
                      >
                        <span className="composer-quota-sep">·</span>
                        {activeQuotaGroup.buckets.slice(0, 2).map((b, i) => (
                          <span
                            key={b.id}
                            className={`composer-quota-item ${quotaTone(b.remainingPercent)}`}
                          >
                            {i > 0 && <span className="composer-quota-slash">/</span>}
                            {b.label} {b.remainingPercent}%
                          </span>
                        ))}
                      </button>
                    )}
                  </>
                ) : (
                  '演示存档 · 点击「新开一局」启动真实 ACP'
                )}
              </span>
              <span>Enter 发送 · Shift+Enter 换行</span>
            </div>
          </div>
        </div>

        {prequelState.running && (
          <PrequelLoader
            useRealEventSearch={prequelState.useRealEventSearch}
            preference={prequelState.preference}
            liveMode={isLiveCampaign}
            prequelStatus={prequelStatus}
            onDemoFinished={handleDemoPrequelDone}
            resuming={prequelResuming}
            discarding={prequelDiscarding}
            onResumePrequel={async () => {
              if (!activeCampaignId || prequelResuming) return
              setPrequelResuming(true)
              try {
                const res = await api.resumePrequel(activeCampaignId)
                if (res.prequelStatus) {
                  setPrequelStatus(res.prequelStatus)
                }
                showToast('正在从已保留进度继续前传演化…')
              } catch (err) {
                showToast(`继续演化失败：${String(err)}`)
              } finally {
                setPrequelResuming(false)
              }
            }}
            onDiscardPrequel={async () => {
              if (!activeCampaignId || prequelDiscarding) return
              const targetId = activeCampaignId
              setPrequelDiscarding(true)
              await closeDownloadPopup()
              try {
                await api.discardPrequel(targetId)
              } catch {
                // fallback clean up if already deleted
              }
              removeCancelledCampaignFromUi(targetId)
              showToast('已删除未完成的前传存档')
            }}
            downloadPrompt={downloadPrompt}
            downloadError={downloadError}
            downloadStatusText={downloadStatusText}
            onReopenDownload={() => {
              if (downloadPrompt) void openDownloadPopup(downloadPrompt)
            }}
            onOpenExternalBrowser={() => {
              if (downloadPrompt?.url) {
                void closeDownloadPopup()
                void openExternalDownloadUrl(downloadPrompt.url)
                showToast(
                  relayTransport.isRemoteMode()
                    ? '已在默认浏览器打开下载页，下载完成后请点击「手动选择已下载文件」回传给远端主机'
                    : '已在默认浏览器打开下载页，下载到系统「下载」文件夹后将自动接管'
                )
              }
            }}
            onManualUpload={async (file) => {
              if (!activeCampaignId) return
              setDownloadError('')
              try {
                await api.uploadModuleDownload(activeCampaignId, file)
              } catch (err) {
                setDownloadError(String(err instanceof Error ? err.message : err))
              }
            }}
            onRerollDownload={async () => {
              if (!activeCampaignId) return
              await closeDownloadPopup()
              setDownloadError('')
              lastAutoOpenedDownloadRef.current = ''
              try {
                await api.moduleDownloadAction(activeCampaignId, 'reroll')
              } catch (err) {
                showToast(`重抽失败：${String(err)}`)
              }
            }}
            onCancelDownload={async () => {
              if (!activeCampaignId) return
              const targetId = activeCampaignId
              await closeDownloadPopup()
              try {
                await api.moduleDownloadAction(targetId, 'cancel')
              } catch {
                // ignore if backend already cleaned up
              }
              removeCancelledCampaignFromUi(targetId)
              showToast('已取消本次开团并删除未完成存档')
            }}
          />
        )}

        {teammates.length > 0 && (
          <>
            <TeammateOocPanel
              open={teammateOocOpen}
              teammates={teammates}
              messages={teammateOocMessages}
              handouts={handouts}
              campaignBusy={Boolean(focusStatus) || Boolean(streamingKp) || Boolean(backendBusy?.busy)}
              availableModels={acpStatus?.availableModels ?? []}
              currentKpModelId={acpStatus?.currentModelId ?? ''}
              selectedModelId={activeCampaign.teammateModelId ?? ''}
              modelTier={activeCampaign.teammateModelTier ?? 'flash_lite'}
              onChangeModel={handleChangeTeammateModel}
              onClose={() => setTeammateOocOpen(false)}
              onDiscuss={handleOocDiscuss}
              onDirective={handleOocDirective}
            />
            <button
              type="button"
              className={`teammate-ooc-fab ${teammateOocOpen ? 'open' : ''} ${
                teammates.some((t) => t.pendingDirective) ? 'has-directive' : ''
              }`}
              onClick={() => setTeammateOocOpen((v) => !v)}
              title={`队友 OOC 桌下频道（${teammates.map((t) => t.name).join('、')}）`}
              aria-label="打开或收起队友 OOC 频道"
            >
              {teammateOocOpen ? <X size={20} /> : <Users size={20} />}
              <span className="teammate-ooc-fab-badge tabular">{teammates.length}</span>
            </button>
          </>
        )}
      </main>

      <CaseFileDrawer
        open={auxOpen}
        activeTab={auxTab}
        selectedHandoutId={selectedHandoutId}
        handouts={handouts}
        selectedHandoutIdsForSend={selectedHandoutIdsForSend}
        notes={notes}
        selectedNoteIds={selectedNoteIds}
        characterBoard={characterBoard}
        characterRefreshing={characterRefreshing}
        handoutRefreshing={handoutRefreshing}
        liveMode={isLiveCampaign}
        campaignId={activeCampaignId}
        campaignStatus={activeCampaign.status}
        tutorialMode={Boolean(activeCampaign.tutorialMode)}
        tutorialTrackId={activeCampaign.tutorialTrackId}
        rulesetManifest={activeRulesetManifest}
        mapBoard={mapBoard}
        mapSupplementing={mapSupplementing}
        mapChat={mapChat}
        streamingMapMsg={streamingMapMsg}
        mapLoading={mapLoading}
        investigator={investigator}
        teammates={teammates}
        allowTeammates={Boolean(activeCampaign.allowTeammates || (activeCampaign.teammateSlots ?? 0) > 0)}
        teammateSlots={activeCampaign.teammateSlots ?? 0}
        teammateRecommendation={teammateRecommendation}
        teammateBusy={teammateBusy}
        availableGuestCampaigns={campaigns.filter(
          (c) =>
            c.id !== activeCampaignId &&
            c.investigatorName &&
            c.investigatorName !== '待车卡' &&
            !c.id.startsWith('demo-')
        )}
        onAutoGenerateTeammate={handleAutoGenerateTeammate}
        onLinkExistingTeammate={handleLinkExistingTeammate}
        onImportExcelTeammate={handleImportExcelTeammate}
        onUpdateTeammate={handleUpdateTeammate}
        onDeleteTeammate={handleDeleteTeammate}
        onAskTeammate={handleAskTeammate}
        onOpenTeammateOoc={() => {
          setAuxOpen(false)
          setTeammateOocOpen(true)
        }}
        onPrefillDispatchTeammate={handlePrefillDispatchTeammate}
        onClose={() => setAuxOpen(false)}
        onTabChange={setAuxTab}
        onSelectHandout={openHandout}
        onToggleHandoutForSend={handleToggleHandoutForSend}
        onClearSelectedHandouts={handleClearSelectedHandouts}
        onFocusComposerWithHandouts={handleFocusComposerWithHandouts}
        onToggleHandoutPossession={(id, next) => void handleToggleHandoutPossession(id, next)}
        onOpenLocalFile={handleOpenLocalFile}
        onDownloadExcel={isLiveCampaign ? () => void handleDownloadExcel() : undefined}
        onImportExcel={handleImportExcel}
        onOpenLinkInvestigator={() => {
          if (!isLiveCampaign) {
            showToast('请先点击左侧「新开一局」创建真实存档后再关联已有车卡')
            return
          }
          setLinkInvModalOpen(true)
        }}
        onAddFreeNote={handleAddFreeNote}
        onUpdateNoteComment={handleUpdateNoteComment}
        onDeleteNote={handleDeleteNote}
        onToggleNoteSelect={handleToggleNoteSelect}
        onClearSelectedNotes={handleClearSelectedNotes}
        onFocusComposerWithNotes={handleFocusComposerWithNotes}
        onSendMapMessage={(text) => void handleSendMapMessage(text)}
        onClearMapChat={() => void handleClearMapChat()}
        onSaveMapBoard={handleSaveMapBoard}
        onSupplementMap={(instruction) => handleSupplementMap(instruction)}
        onUpdateInventory={handleUpdateInventory}
        onRequestInventoryTransfer={(dir, items, loc) =>
          void handleRequestInventoryTransfer(dir, items, loc)
        }
        inventoryTransferLocked={
          Boolean(focusStatus) ||
          Boolean(streamingKp) ||
          Boolean(madnessBout?.active) ||
          Boolean(mandatoryPendingDice)
        }
        inventoryTransferLockReason={
          madnessBout?.active
            ? '疯狂发作期无法整理物品'
            : mandatoryPendingDice
              ? '请先完成强制检定卡片'
              : 'KP 正在推演本轮，请稍候'
        }
        onUpdateCharacterNote={handleUpdateCharacterNote}
        onRefreshCharacterBoard={() => void handleRefreshCharacterBoard()}
        onRefreshHandouts={(hint) => void handleRefreshHandouts(hint)}
        onUpdateRulesetSection={async (sectionId, value) => {
          if (!isLiveCampaign || !activeCampaignId) return
          try {
            const res = await api.updateCampaignRulesetState(activeCampaignId, {
              sectionId,
              sectionValue: value,
            })
            if (res.investigator) setInvestigator(res.investigator)
          } catch (err) {
            showToast(`更新状态失败：${String(err)}`)
          }
        }}
        onCastAbility={(ability) => {
          if (!isLiveCampaign || !activeCampaignId) return
          setStagedCast(ability)
          textareaRef.current?.focus()
          showToast(
            `已将「${ability.name}」挂载到输入框（发送时扣除 ${ability.cost} ${
              ability.useHpFallback ? 'HP' : 'MP'
            }）`
          )
        }}
        onLockSlotSwap={async (sectionId) => {
          if (!isLiveCampaign || !activeCampaignId) return
          try {
            const res = await api.updateCampaignRulesetState(activeCampaignId, {
              lockSlotSwapSectionId: sectionId,
            })
            if (res.investigator) setInvestigator(res.investigator)
            showToast('已确认锁定当前槽位配置')
          } catch (err) {
            showToast(`锁定槽位失败：${String(err)}`)
          }
        }}
        onOpenModularComposer={() => setComposerModalOpen(true)}
      />

      <SelectionNotePopover onAddNote={handleAddHighlightNote} />

      <NewCampaignModal
        open={newCampaignOpen}
        acpStatus={acpStatus}
        rulesets={rulesets}
        onOpenRulesetManager={() => setRulesetModalOpen(true)}
        onConsentRuleset={async (rid) => {
          try {
            const res = await api.consentRulesetExternal(rid)
            setRulesets(res.rulesets)
            if (activeRulesetManifest?.id === rid && res.ruleset) {
              setActiveRulesetManifest(res.ruleset)
            }
            showToast('已授权该规则包访问外部百科/模组域名')
          } catch (err) {
            showToast(`授权失败：${String(err)}`)
          }
        }}
        onClose={() => setNewCampaignOpen(false)}
        onStart={(opts) => void handleStartNewCampaign(opts)}
      />

      <RulesetManagerModal
        open={rulesetModalOpen}
        rulesets={rulesets}
        onClose={() => setRulesetModalOpen(false)}
        onRulesetsChanged={(next) => {
          setRulesets(next)
          if (activeRulesetManifest) {
            const updated = next.find((r) => r.id === activeRulesetManifest.id)
            if (updated) setActiveRulesetManifest(updated)
          }
        }}
        onToast={showToast}
      />

      <ModularComposerModal
        open={composerModalOpen}
        composer={activeRulesetManifest?.mechanics?.modularComposer ?? null}
        mode={
          activeCampaign.status !== 'chargen' &&
          Boolean(activeRulesetManifest?.mechanics?.modularComposer?.checkSkill)
            ? 'check'
            : 'direct'
        }
        knownComponents={(() => {
          const kKey = activeRulesetManifest?.mechanics?.modularComposer?.knownIdentityKey
          if (!kKey) return null
          const raw = (investigator.rulesetData?.identity as Record<string, unknown> | undefined)?.[
            kKey
          ]
          return Array.isArray(raw) ? raw.map((x) => String(x)) : null
        })()}
        onClose={() => setComposerModalOpen(false)}
        onSaveItem={async (item) => {
          const comp = activeRulesetManifest?.mechanics?.modularComposer
          if (!isLiveCampaign || !activeCampaignId || !comp) return
          if (activeCampaign.status !== 'chargen' && comp.checkSkill) {
            setStagedCompose(item)
            textareaRef.current?.focus()
            showToast(
              `已将构筑申请「${item.name}」挂载到输入框（发送后过 ${comp.checkSkill} ${item.difficultyLabel}检定成功将自动入卡）`
            )
            return
          }
          const curRaw = investigator.rulesetData?.sections?.[comp.targetSectionId]
          const curList = Array.isArray(curRaw) ? (curRaw as Array<Record<string, unknown>>) : []
          const secDef = activeRulesetManifest?.sheet?.customSections?.find(
            (s) => s.id === comp.targetSectionId
          )
          const slotKey = secDef?.slotResourceKey || ''
          const rawLimit = slotKey
            ? investigator.rulesetData?.extraResources?.[slotKey]
            : undefined
          const slotLimit =
            rawLimit !== undefined && !Number.isNaN(Number(rawLimit))
              ? Number(rawLimit)
              : undefined
          const preparedCount = curList.filter((it) => it.prepared !== false).length
          const willPrepare = slotLimit === undefined || preparedCount < slotLimit
          const itemToSave = {
            name: item.name,
            components: item.components,
            cost: item.cost,
            effect: item.effect,
            prepared: willPrepare,
          }
          const nextList = [...curList, itemToSave]
          try {
            const res = await api.updateCampaignRulesetState(activeCampaignId, {
              sectionId: comp.targetSectionId,
              sectionValue: nextList,
            })
            if (res.investigator) setInvestigator(res.investigator)
            const label = String(item.name ?? '新能力')
            if (willPrepare) {
              showToast(`已构筑并装入槽位：「${label}」`)
            } else {
              const h = secDef?.swapRestHours
              showToast(
                h
                  ? `「${label}」已存入备用笔记（当前槽位已满，长休满 ${h} 小时后可换槽）`
                  : `「${label}」已存入备用笔记（当前槽位已满）`
              )
            }
          } catch (err) {
            showToast(`保存构筑结果失败：${String(err)}`)
          }
        }}
      />

      <AcpAuthModal
        open={acpModalOpen}
        status={acpStatus}
        quota={quota}
        quotaRefreshing={quotaRefreshing}
        backendOnline={backendOnline}
        npcModelTier={npcModelTier}
        showDemoCampaigns={showDemoCampaigns}
        onClose={() => setAcpModalOpen(false)}
        onRefreshQuota={() => void refreshQuota(true)}
        onToggleShowDemo={(next) => {
          setShowDemoCampaigns(next)
          if (!next && DEMO_IDS.has(activeCampaignId)) {
            if (campaigns.length > 0) {
              void loadLiveCampaign(campaigns[0].id)
            } else {
              setActiveCampaignId('')
              setEntries([])
              setHandouts([])
              setNotes([])
              setCharacterBoard(EMPTY_CHARACTER_BOARD)
            }
          } else if (next && !activeCampaignId) {
            setActiveCampaignId(DEMO_CAMPAIGNS[0].id)
            setInvestigator(DEMO_INVESTIGATOR)
            setHandouts(DEMO_HANDOUTS)
            setSelectedHandoutId(DEMO_HANDOUTS[0].id)
            setEntries(INITIAL_STREAM)
          }
        }}
        onTriggerLogin={async () => {
          try {
            const res = await api.triggerLogin()
            showToast(res.message)
          } catch (err) {
            showToast(`启动登录失败：${String(err)}`)
          }
        }}
        onRefresh={() => void refreshAuth()}
        onUpdateConfig={(cfg) => void handleUpdateConfig(cfg)}
        onSaveRuntime={async (cfg) => {
          try {
            const st = await api.updateRuntimeConfig(cfg)
            setAcpStatus(st)
            if (st.connected && st.engineMode !== 'openai_api') {
              void refreshQuota(true)
            } else {
              setQuota(null)
            }
            if (cfg.engineMode === 'openai_api') {
              showToast(
                st.connected
                  ? st.warning
                    ? `已切换至自定义 API（${st.apiModel || cfg.apiModel}），提示：未能获取模型列表，已按手动模型直接启用`
                    : `已切换至自定义 API（${st.apiModel || cfg.apiModel}）`
                  : `API 配置已保存（${st.error || '请检查地址、密钥或模型名'}）`
              )
            } else {
              showToast(
                st.connected
                  ? `已切换至 ${cfg.acpTarget === 'wsl' ? `WSL (${cfg.wslDistro})` : '本机 ACP'}`
                  : `已切换环境（${st.error || '请点击 ACP 登录'}）`
              )
            }
          } catch (err) {
            showToast(`保存引擎配置失败：${String(err)}`)
          }
        }}
      />

      <SyncModal
        open={syncModalOpen}
        activeCampaignId={activeCampaignId}
        syncStatus={syncStatus}
        onClose={() => setSyncModalOpen(false)}
        onStatusChange={setSyncStatus}
        onCampaignsChanged={async () => {
          const listRes = await api.listCampaigns()
          if (listRes.campaigns.length > 0) {
            setCampaigns(listRes.campaigns)
            const exists = listRes.campaigns.some((c) => c.id === activeCampaignId)
            await loadLiveCampaign(exists ? activeCampaignId : listRes.campaigns[0].id)
          }
        }}
        onToast={showToast}
      />

      <NovelModal
        open={novelModalOpen}
        campaignId={activeCampaignId}
        campaignTitle={activeCampaign.title}
        generating={novelGenerating}
        progress={novelProgress}
        lastReadyNovelId={lastReadyNovelId}
        onClose={() => setNovelModalOpen(false)}
        onStartGenerating={() => {
          setNovelGenerating(true)
          setNovelProgress({
            stage: 'compiling',
            message: '正在汇总本局跑团实录、幕次脉络与档案素材…',
            currentChapter: 0,
            totalChapters: 1,
          })
        }}
        onToast={showToast}
      />

      {directiveModalOpen && !activeCampaign?.tutorialMode && (
        <div className="modal-backdrop" onClick={() => setDirectiveModalOpen(false)}>
          <div
            className="modal-card animate-entry"
            onClick={(e) => e.stopPropagation()}
            role="dialog"
            aria-modal="true"
          >
            <div className="modal-header">
              <div>
                <div className="modal-kicker">GLOBAL KP DIRECTIVE · 全局指令</div>
                <h2 className="modal-title">本局全局 KP 指令</h2>
              </div>
              <button className="icon-btn" onClick={() => setDirectiveModalOpen(false)}>
                <X size={16} />
              </button>
            </div>
            <div className="modal-body">
              <div className="field-group">
                <label className="field-label">
                  留空则按默认 CoC 7e 规则带团；填写后将持续作用于本局每一轮与上下文压缩回捞
                </label>
                <textarea
                  className="field-input field-textarea"
                  rows={5}
                  maxLength={800}
                  placeholder="输入希望本局 KP 全程遵守的特别指令…"
                  value={directiveDraft}
                  onChange={(e) => setDirectiveDraft(e.target.value)}
                />
                <span style={{ fontSize: 11, color: 'var(--text-muted)', textAlign: 'right' }}>
                  {directiveDraft.length} / 800
                </span>
              </div>
              <div className="modal-actions-row">
                <button
                  className="btn-ghost"
                  onClick={() => setDirectiveModalOpen(false)}
                >
                  取消
                </button>
                <button
                  className="btn-primary"
                  disabled={savingDirective}
                  onClick={async () => {
                    if (!activeCampaignId) return
                    setSavingDirective(true)
                    try {
                      const res = await api.updateDirective(activeCampaignId, directiveDraft)
                      setCampaigns((prev) =>
                        prev.map((c) =>
                          c.id === activeCampaignId ? { ...c, kpDirective: res.kpDirective } : c
                        )
                      )
                      setDirectiveModalOpen(false)
                      showToast(res.kpDirective ? '已保存本局全局 KP 指令' : '已清空全局 KP 指令')
                    } catch (err) {
                      showToast(`保存失败：${String(err)}`)
                    } finally {
                      setSavingDirective(false)
                    }
                  }}
                >
                  {savingDirective ? '保存中…' : '保存指令'}
                </button>
              </div>
            </div>
          </div>
        </div>
      )}

      {toast && <div className="toast-pill animate-entry">{toast}</div>}

      <LinkInvestigatorModal
        open={linkInvModalOpen}
        campaignId={activeCampaignId}
        campaignTitle={activeCampaign?.title ?? '当前调查团'}
        campaignEra={activeCampaign?.era ?? ''}
        busy={Boolean(focusStatus) || Boolean(streamingKp)}
        onClose={() => setLinkInvModalOpen(false)}
        onLinked={handleLinkExistingInvestigator}
        onUploadExcel={(f) => void handleImportExcel(f)}
        onToast={showToast}
      />

      <WelcomeNoticeModal
        open={welcomeNoticeOpen}
        onClose={() => setWelcomeNoticeOpen(false)}
      />
    </div>
  )
}
