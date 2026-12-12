import type {
  CampaignSummary,
  CharacterBoard,
  DiceRollRecord,
  HandoutItem,
  InvestigatorSheet,
  MadnessBoutState,
  MapBoard,
  MapChatMessage,
  PlayerNote,
  RulesetKbItem,
  RulesetManifest,
  StashedItem,
  StreamEntry,
  UndoStatus,
  TeammateOocMessage,
  TeammateRecommendation,
  TeammateRelationship,
  VirtualTeammate,
} from '../types/trpg'

export interface SelectOption {
  value: string
  name: string
}

export interface AcpAuthStatus {
  installed: boolean
  connected: boolean
  engineMode?: 'acp' | 'openai_api'
  acpTarget?: 'windows' | 'wsl' | 'native'
  wslDistro?: string
  proxyUrl?: string
  apiBaseUrl?: string
  apiModel?: string
  apiMaxContext?: number
  apiMaxOutput?: number
  apiHasKey?: boolean
  apiKeyPreview?: string
  binary: string | null
  version: string | null
  availableModels: Array<{ modelId: string; name: string }>
  currentModelId: string
  modelOptions?: SelectOption[]
  currentModel?: string
  thoughtOptions?: SelectOption[]
  currentThoughtLevel?: string
  subscriptionTier?: string | null
  subscriptionTierId?: string | null
  warning?: string | null
  error?: string
}

export interface RuntimeConfigPayload {
  acpTarget: 'windows' | 'wsl' | 'native'
  wslDistro: string
  proxyUrl: string
  engineMode?: 'acp' | 'openai_api'
  apiBaseUrl?: string
  apiKey?: string
  clearApiKey?: boolean
  apiModel?: string
  apiMaxContext?: number
  apiMaxOutput?: number
}

export interface AcpQuotaBucket {
  id: string
  window: string
  label: string
  name: string
  remainingFraction: number
  remainingPercent: number
  resetTime: string
  description: string
}

export interface AcpQuotaGroup {
  name: string
  description: string
  buckets: AcpQuotaBucket[]
}

export interface AcpQuotaResponse {
  supported: boolean
  description?: string
  groups: AcpQuotaGroup[]
  fetchedAt?: number
}

export interface PrequelStatusSnapshot {
  status: 'idle' | 'running' | 'paused'
  currentAction?: string
  recentSteps?: Array<{ time: string; text: string }>
  startedAt?: number
  failedAt?: string
  npcCount?: number
  npcTurnCount?: number
  hasMemo?: boolean
  hasTruth?: boolean
  error?: string
}

export interface CampaignSnapshot {
  meta: CampaignSummary
  investigator: InvestigatorSheet
  teammates?: VirtualTeammate[]
  teammateRecommendation?: TeammateRecommendation | null
  teammateOocMessages?: TeammateOocMessage[]
  handouts: HandoutItem[]
  entries: StreamEntry[]
  notes?: PlayerNote[]
  mapChat?: MapChatMessage[]
  mapBoard?: MapBoard
  madnessBout?: MadnessBoutState | null
  characterBoard?: CharacterBoard
  models?: {
    availableModels: Array<{ modelId: string; name: string }>
    currentModelId: string
  }
  usage?: {
    used: number
    size: number
  }
  undoStatus?: UndoStatus
  pendingDownload?: PrequelDownloadPrompt | null
  rulesetManifest?: RulesetManifest | null
  busyState?: { busy: boolean; reason: string }
  prequelStatus?: PrequelStatusSnapshot | null
}

export interface CnmodsModuleItem {
  keyId: number
  title: string
  article: string
  moduleType: string
  moduleVersion: string
  moduleAge: string
  occurrencePlace: string
  minAmount: number | null
  maxAmount: number | null
  minDuration: number | null
  maxDuration: number | null
  opinion: string
  url: string
  hostKind: 'jianguoyun' | 'lanzou' | 'other'
  directDownloadable: boolean
  commandFlag: number
}

export interface PrequelDownloadPrompt {
  campaignId: string
  keyId?: number | null
  title: string
  article: string
  url: string
  hostKind: string
  targetDir: string
  allowReroll: boolean
}

export interface ServerDicePreview {
  roll_id: string
  skillName: string
  skillValue: number
  difficulty: 'regular' | 'hard' | 'extreme'
  threshold: number
  rolled: number
  tens_candidates: number[]
  bonus_penalty: number
  outcome: 'critical' | 'extreme' | 'hard' | 'regular' | 'fail' | 'fumble'
  luckCost: number | null
  currentLuck: number
  sanFormula: string | null
  sanLossFixed: number | null
  combatChoice: 'dodge' | 'fight_back' | null
  teammateId?: string
  actorName?: string
  assistMode?: 'none' | 'substitute' | 'assist'
}

export interface SyncConfigPublic {
  enabled: boolean
  configured: boolean
  workerUrl: string
  hasKey: boolean
  keyPreview: string
  autoSync: boolean
  deviceId: string
  deviceName: string
}

export interface SyncConflictInfo {
  campaignId: string
  localRev: number
  remoteRev: number
  localSummary: string
  remoteSummary: string
  remoteDevice: string
  remoteUpdatedAt: number
  reasons: string[]
}

export interface SyncRemoteUpdate {
  remoteRev: number
  localRev: number
  updatedAt: number
  deviceName: string
  title: string
}

export interface SyncStatusResponse {
  config: SyncConfigPublic
  state: 'unconfigured' | 'idle' | 'syncing' | 'offline' | 'conflict'
  lastSyncAt: number | null
  lastError: string | null
  pendingCampaigns: string[]
  remoteUpdates: Record<string, SyncRemoteUpdate>
  conflicts: SyncConflictInfo[]
}

export interface CloudCampaignInfo {
  campaignId: string
  title: string
  era: string
  location: string
  inGameTime: string
  investigatorName: string
  remoteRev: number
  localRev: number
  hasLocal: boolean
  needsPull: boolean
  updatedAt: number
  deviceName: string
  historyRevs: number[]
}

import { relayTransport, type CampaignWsHandle } from './relayTransport'

export interface RelayHostStatus {
  enabled: boolean
  connected: boolean
  connecting: boolean
  workerUrl: string
  deviceName: string
  connectedClients: number
  lastError: string
  connectedAt: number
  syncConfigured: boolean
}

function getApiBase(): string {
  const win = window as unknown as { __KEEPER_API_BASE__?: string }
  if (win.__KEEPER_API_BASE__) {
    return win.__KEEPER_API_BASE__.replace(/\/+$/, '')
  }
  if (
    window.location.protocol === 'tauri:' ||
    window.location.hostname === 'tauri.localhost' ||
    window.location.protocol === 'file:'
  ) {
    return 'http://127.0.0.1:8765'
  }
  return ''
}

function apiUrl(path: string): string {
  return `${getApiBase()}${path}`
}

async function apiFetch(path: string, init?: RequestInit): Promise<Response> {
  if (relayTransport.isRemoteMode()) {
    return relayTransport.request(path, init)
  }
  return fetch(apiUrl(path), init)
}

async function apiJson<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await apiFetch(url, {
    headers: { 'Content-Type': 'application/json', ...(init?.headers ?? {}) },
    ...init,
  })
  if (!res.ok) {
    const detail = await res.text()
    try {
      const parsed = JSON.parse(detail) as { detail?: string }
      if (parsed.detail) throw new Error(parsed.detail)
    } catch (err) {
      if (err instanceof Error && err.message !== detail) throw err
    }
    throw new Error(detail || `HTTP ${res.status}`)
  }
  return res.json() as Promise<T>
}

export interface ExistingInvestigatorOption {
  campaignId: string
  campaignTitle: string
  campaignStatus: string
  campaignEra: string
  campaignLocation: string
  shelved: boolean
  name: string
  occupation: string
  age: number | null
  era: string
  residence: string
  san: number | null
  sanMax: number | null
  hp: number | null
  hpMax: number | null
  mythos: number
  excelFileName: string
  updatedAt: number
}

export interface NovelRecord {
  id: string
  title: string
  fileName: string
  relativePath: string
  povMode: 'investigator_first' | 'investigator_third' | 'omniscient' | 'npc' | 'custom'
  povLabel: string
  lengthMode: 'short' | 'chapters'
  includeTruth: boolean
  npcId?: string
  npcName?: string
  customStyle?: string
  wordCount: number
  chapterCount: number
  createdAt: string
}

export interface NovelProgress {
  stage: string
  message: string
  currentChapter: number
  totalChapters: number
}

export interface NovelListResponse {
  status: string
  canGenerate: boolean
  generating: boolean
  progress?: NovelProgress | null
  novels: NovelRecord[]
  coreNpcs: Array<{ id: string; name: string; role: string }>
}

export interface NovelGenerateOptions {
  povMode: 'investigator_first' | 'investigator_third' | 'omniscient' | 'npc' | 'custom'
  npcId?: string
  customPov?: string
  lengthMode: 'short' | 'chapters'
  includeTruth: boolean
  styleNote?: string
}

export const api = {
  checkHealth: () => apiJson<{ ok: boolean }>('/api/health'),
  getAuthStatus: () => apiJson<AcpAuthStatus>('/api/auth/status'),
  getQuotaUsage: (force = false) =>
    apiJson<AcpQuotaResponse>(`/api/auth/quota${force ? '?force=true' : ''}`),
  triggerLogin: () =>
    apiJson<{ launched: boolean; message: string }>('/api/auth/login', {
      method: 'POST',
    }),
  updateRuntimeConfig: (cfg: RuntimeConfigPayload) =>
    apiJson<AcpAuthStatus>('/api/auth/runtime', {
      method: 'POST',
      body: JSON.stringify(cfg),
    }),

  probeApiModels: (cfg: { apiBaseUrl: string; apiKey?: string; proxyUrl?: string }) =>
    apiJson<{
      ok: boolean
      models: Array<{ modelId: string; name: string }>
      warning?: string
    }>(
      '/api/auth/api-models',
      {
        method: 'POST',
        body: JSON.stringify(cfg),
      }
    ),

  listCampaigns: () => apiJson<{ campaigns: CampaignSummary[] }>('/api/campaigns'),
  createCampaign: (
    preference: string,
    useRealEventSearch: boolean,
    kpModel = '',
    kpThoughtLevel = '',
    npcModelTier = 'inherit',
    campaignScope: 'short' | 'standard' | 'long' = 'standard',
    archiveRegion: 'any' | 'random' | 'us' | 'eu' | 'cn' = 'any',
    useScifiSparks = false,
    kpDirective = '',
    moduleOrigin:
      | 'original'
      | 'upload'
      | 'online_free'
      | 'cnmods'
      | 'ruleset_bundled'
      | 'ruleset_remote'
      | 'tutorial' = 'original',
    moduleMode: 'faithful' | 'reskin' | 'evolve' = 'reskin',
    stagedModuleToken = '',
    difficultyMode: 'classic' | 'beginner' = 'classic',
    cnmodsKeyId: number | null = null,
    rulesetOpts?: {
      rulesetId?: string
      rulesetEraId?: string
      tutorialMode?: boolean
      tutorialTrackId?: string
      rulesetScenarioFile?: string
      rulesetRemoteModuleUrl?: string
      rulesetRemoteModuleTitle?: string
      allowTeammates?: boolean
      teammateSlots?: number
    }
  ) =>
    apiJson<{ campaign: CampaignSummary }>('/api/campaigns', {
      method: 'POST',
      body: JSON.stringify({
        preference,
        useRealEventSearch,
        kpModel,
        kpThoughtLevel,
        npcModelTier,
        campaignScope,
        archiveRegion,
        useScifiSparks,
        kpDirective,
        moduleOrigin,
        moduleMode,
        stagedModuleToken,
        difficultyMode,
        cnmodsKeyId,
        rulesetId: rulesetOpts?.rulesetId ?? 'coc7e',
        rulesetEraId: rulesetOpts?.rulesetEraId ?? '',
        tutorialMode: Boolean(rulesetOpts?.tutorialMode),
        tutorialTrackId: rulesetOpts?.tutorialTrackId ?? '',
        rulesetScenarioFile: rulesetOpts?.rulesetScenarioFile ?? '',
        rulesetRemoteModuleUrl: rulesetOpts?.rulesetRemoteModuleUrl ?? '',
        rulesetRemoteModuleTitle: rulesetOpts?.rulesetRemoteModuleTitle ?? '',
        allowTeammates: rulesetOpts?.allowTeammates ?? (rulesetOpts?.teammateSlots ?? 0) > 0,
        teammateSlots: rulesetOpts?.teammateSlots ?? 0,
      }),
    }),

  searchCnmodsCoc: (params: {
    q?: string
    page?: number
    pageSize?: number
    version?: string
    age?: string
    place?: string
    commandOnly?: boolean
  }) => {
    const sp = new URLSearchParams()
    if (params.q) sp.set('q', params.q)
    if (params.page) sp.set('page', String(params.page))
    if (params.pageSize) sp.set('pageSize', String(params.pageSize))
    if (params.version) sp.set('version', params.version)
    if (params.age) sp.set('age', params.age)
    if (params.place) sp.set('place', params.place)
    if (params.commandOnly) sp.set('commandOnly', 'true')
    const qs = sp.toString()
    return apiJson<{
      ok: boolean
      total: number
      page: number
      pageSize: number
      items: CnmodsModuleItem[]
    }>(`/api/modules/cnmods/search${qs ? `?${qs}` : ''}`)
  },

  moduleDownloadAction: (campaignId: string, action: 'reroll' | 'cancel') =>
    apiJson<{ ok: boolean; action: string }>(
      `/api/campaigns/${campaignId}/module-download/action`,
      {
        method: 'POST',
        body: JSON.stringify({ action }),
      }
    ),

  uploadModuleDownload: async (campaignId: string, file: File) => {
    // Fast path for Desktop Remote Client: extract module text locally via the PC's own
    // sidecar so a 30MB image-heavy .zip turns into ~40KB of plain text over E2EE Relay.
    if (relayTransport.isRemoteMode()) {
      const localBase = getApiBase()
      if (localBase.startsWith('http://127.0.0.1:')) {
        try {
          const localFd = new FormData()
          localFd.append('file', file)
          const localRes = await fetch(`${localBase}/api/modules/extract-text`, {
            method: 'POST',
            body: localFd,
          })
          if (localRes.ok) {
            const extracted = (await localRes.json()) as {
              ok?: boolean
              fileName?: string
              text?: string
              charCount?: number
            }
            if (extracted.text && extracted.text.trim().length >= 80) {
              return await apiJson<{ ok: boolean; fileName: string; charCount: number }>(
                `/api/campaigns/${campaignId}/module-download/text`,
                {
                  method: 'POST',
                  body: JSON.stringify({
                    fileName: extracted.fileName || file.name,
                    text: extracted.text,
                  }),
                }
              )
            }
          } else {
            let localDetail = ''
            try {
              const j = (await localRes.json()) as { detail?: string }
              if (j.detail) localDetail = j.detail
            } catch {
              // ignore
            }
            // If the local sidecar already parsed the archive and explicitly found it invalid/empty,
            // surface that actionable error immediately instead of uploading 30MB to get the same error.
            if (localRes.status === 400 && localDetail) {
              throw new Error(localDetail)
            }
          }
        } catch (err) {
          if (err instanceof Error && (err.message.includes('解析模组') || err.message.includes('提取出足够') || err.message.includes('超过 50 MB'))) {
            throw err
          }
          // Otherwise fall back cleanly to raw binary upload over E2EE Relay
        }
      }
    }

    const fd = new FormData()
    fd.append('file', file)
    const res = await apiFetch(`/api/campaigns/${campaignId}/module-download/upload`, {
      method: 'POST',
      body: fd,
    })
    if (!res.ok) {
      let detail = `HTTP ${res.status}`
      try {
        const j = (await res.json()) as { detail?: string }
        if (j.detail) detail = j.detail
      } catch {
        // ignore
      }
      throw new Error(detail)
    }
    return (await res.json()) as { ok: boolean; fileName: string; charCount: number }
  },

  extractModuleFile: async (file: File) => {
    const fd = new FormData()
    fd.append('file', file)
    const res = await apiFetch('/api/modules/extract', {
      method: 'POST',
      body: fd,
    })
    if (!res.ok) {
      let detail = `HTTP ${res.status}`
      try {
        const j = (await res.json()) as { detail?: string }
        if (j.detail) detail = j.detail
      } catch {
        // ignore
      }
      throw new Error(detail)
    }
    return (await res.json()) as {
      ok: boolean
      token: string
      fileName: string
      title: string
      charCount: number
    }
  },

  updateDirective: (id: string, kpDirective: string) =>
    apiJson<{ saved: boolean; kpDirective: string; meta: CampaignSummary }>(
      `/api/campaigns/${id}/directive`,
      {
        method: 'PUT',
        body: JSON.stringify({ kpDirective }),
      }
    ),

  updateDifficulty: (id: string, difficultyMode: 'classic' | 'beginner') =>
    apiJson<{ saved: boolean; difficultyMode: 'classic' | 'beginner'; meta: CampaignSummary }>(
      `/api/campaigns/${id}/difficulty`,
      {
        method: 'PUT',
        body: JSON.stringify({ difficultyMode }),
      }
    ),

  setCampaignShelved: (id: string, shelved: boolean) =>
    apiJson<{ shelved: boolean; meta: CampaignSummary }>(
      `/api/campaigns/${id}/shelve`,
      {
        method: 'PUT',
        body: JSON.stringify({ shelved }),
      }
    ),
  setCampaignArchiveLocked: (id: string, locked: boolean) =>
    apiJson<{ locked: boolean; meta: CampaignSummary }>(
      `/api/campaigns/${id}/archive-lock`,
      {
        method: 'PUT',
        body: JSON.stringify({ locked }),
      }
    ),
  getCampaign: (id: string) => apiJson<CampaignSnapshot>(`/api/campaigns/${id}`),

  resumePrequel: (id: string) =>
    apiJson<{ ok: boolean; alreadyRunning?: boolean; prequelStatus: PrequelStatusSnapshot }>(
      `/api/campaigns/${id}/prequel/resume`,
      { method: 'POST' }
    ),

  discardPrequel: (id: string) =>
    apiJson<{ ok: boolean; deleted: boolean; campaignId: string }>(
      `/api/campaigns/${id}/prequel/discard`,
      { method: 'POST' }
    ),

  sendMessage: (
    id: string,
    text: string,
    attachedNotes: PlayerNote[] = [],
    attachedHandoutIds: string[] = [],
    extras?: {
      attachedCast?: {
        name: string
        cost: number
        useHpFallback?: boolean
        sectionId?: string
        components?: string
        effect?: string
      } | null
      attachedCompose?: {
        sectionId: string
        name: string
        components: string
        cost: number
        effect: string
        checkSkill?: string
        difficulty?: 'regular' | 'hard' | 'extreme'
      } | null
    }
  ) =>
    apiJson<{ accepted: boolean; playerEntry: StreamEntry }>(
      `/api/campaigns/${id}/message`,
      {
        method: 'POST',
        body: JSON.stringify({
          text,
          attachedNotes,
          attachedHandoutIds,
          ...(extras?.attachedCast ? { attachedCast: extras.attachedCast } : {}),
          ...(extras?.attachedCompose ? { attachedCompose: extras.attachedCompose } : {}),
        }),
      }
    ),

  undoLastTurn: (id: string) =>
    apiJson<{
      undone: boolean
      removedEntryIds: string[]
      restoredText: string
      restoredHandoutIds: string[]
      restoredNoteIds: string[]
      entries: StreamEntry[]
      undoStatus: UndoStatus
    }>(`/api/campaigns/${id}/undo-last-turn`, {
      method: 'POST',
    }),

  updateHandoutPossession: (
    id: string,
    handoutId: string,
    possession: 'held' | 'returned',
    possessionNote = ''
  ) =>
    apiJson<{ saved: boolean; handout: HandoutItem }>(
      `/api/campaigns/${id}/handouts/${handoutId}/possession`,
      {
        method: 'PUT',
        body: JSON.stringify({ possession, possessionNote }),
      }
    ),

  submitMadnessChoice: (id: string, choiceSetId: string, choiceIndex: number) =>
    apiJson<{
      accepted: boolean
      slipped: boolean
      chosenText: string
      executedText: string
      playerEntry: StreamEntry
      madnessBout: MadnessBoutState | null
    }>(`/api/campaigns/${id}/madness-choice`, {
      method: 'POST',
      body: JSON.stringify({ choiceSetId, choiceIndex }),
    }),

  rollDice: (
    id: string,
    rollId: string,
    combatChoice?: 'dodge' | 'fight_back',
    teammateOpts?: { teammateId?: string; assistMode?: 'none' | 'substitute' | 'assist' }
  ) =>
    apiJson<ServerDicePreview>(`/api/campaigns/${id}/dice/${rollId}/roll`, {
      method: 'POST',
      body: JSON.stringify({
        combatChoice: combatChoice ?? null,
        teammateId: teammateOpts?.teammateId ?? '',
        assistMode: teammateOpts?.assistMode ?? 'none',
      }),
    }),

  rollSanLoss: (id: string, rollId: string) =>
    apiJson<{ sanLost: number; rolls: number[]; formula: string }>(
      `/api/campaigns/${id}/dice/${rollId}/san-loss`,
      { method: 'POST' }
    ),

  commitDice: (id: string, rollId: string, spendLuck = false, modifierId = '') =>
    apiJson<{
      record: DiceRollRecord
      investigator: InvestigatorSheet
      autoEnrolledNote?: string
    }>(
      `/api/campaigns/${id}/dice/${rollId}/commit`,
      {
        method: 'POST',
        body: JSON.stringify({ spendLuck, modifierId }),
      }
    ),

  requestPush: (id: string, rollId: string) =>
    apiJson<{ requested: boolean }>(`/api/campaigns/${id}/dice/${rollId}/push`, {
      method: 'POST',
    }),

  switchModel: (id: string, modelId: string) =>
    apiJson<{ switched: boolean; modelId: string }>(`/api/campaigns/${id}/model`, {
      method: 'POST',
      body: JSON.stringify({ modelId }),
    }),

  updateCampaignConfig: (
    id: string,
    cfg: { kpModel?: string; kpThoughtLevel?: string; npcModelTier?: string }
  ) =>
    apiJson<{
      updated: boolean
      currentModel?: string
      currentThoughtLevel?: string
    }>(`/api/campaigns/${id}/config`, {
      method: 'POST',
      body: JSON.stringify(cfg),
    }),

  compactContext: (id: string) =>
    apiJson<{ compacted: boolean; beforeUsed?: number; afterUsed?: number }>(
      `/api/campaigns/${id}/compact`,
      { method: 'POST' }
    ),

  saveNotes: (id: string, notes: PlayerNote[]) =>
    apiJson<{ saved: boolean; notes: PlayerNote[]; file: string }>(
      `/api/campaigns/${id}/notes`,
      {
        method: 'PUT',
        body: JSON.stringify({ notes }),
      }
    ),

  updateInventory: (id: string, gear: string[], stashedGear: StashedItem[]) =>
    apiJson<{ saved: boolean; investigator: InvestigatorSheet }>(
      `/api/campaigns/${id}/inventory`,
      {
        method: 'PUT',
        body: JSON.stringify({ gear, stashedGear }),
      }
    ),

  requestInventoryTransfer: (
    id: string,
    direction: 'stash' | 'retrieve',
    items: string[],
    location = ''
  ) =>
    apiJson<{ accepted: boolean; playerEntry: StreamEntry }>(
      `/api/campaigns/${id}/inventory/transfer`,
      {
        method: 'POST',
        body: JSON.stringify({ direction, items, location }),
      }
    ),

  saveCharacterBoard: (id: string, board: CharacterBoard) =>
    apiJson<{ saved: boolean; characterBoard: CharacterBoard }>(
      `/api/campaigns/${id}/characters`,
      {
        method: 'PUT',
        body: JSON.stringify(board),
      }
    ),

  refreshCharacterBoard: (id: string) =>
    apiJson<{ refreshed: boolean; changed?: boolean; characterBoard: CharacterBoard }>(
      `/api/campaigns/${id}/characters/refresh`,
      { method: 'POST' }
    ),

  refreshHandouts: (id: string, hint = '') =>
    apiJson<{
      refreshed: boolean
      changed: boolean
      addedCount: number
      addedTitles: string[]
      handouts: HandoutItem[]
    }>(`/api/campaigns/${id}/handouts/refresh`, {
      method: 'POST',
      body: JSON.stringify({ hint }),
    }),

  sendMapMessage: (id: string, text: string) =>
    apiJson<{ accepted: boolean; message: MapChatMessage }>(
      `/api/campaigns/${id}/map-chat`,
      {
        method: 'POST',
        body: JSON.stringify({ text }),
      }
    ),

  clearMapChat: (id: string) =>
    apiJson<{ cleared: boolean }>(`/api/campaigns/${id}/map-chat`, {
      method: 'DELETE',
    }),

  saveMapBoard: (id: string, board: MapBoard) =>
    apiJson<{ saved: boolean; mapBoard: MapBoard }>(`/api/campaigns/${id}/map-board`, {
      method: 'PUT',
      body: JSON.stringify(board),
    }),

  supplementMapBoard: (id: string, instruction: string) =>
    apiJson<{ supplemented: boolean; changed: boolean; mapBoard: MapBoard }>(
      `/api/campaigns/${id}/map-board/supplement`,
      {
        method: 'POST',
        body: JSON.stringify({ instruction }),
      }
    ),

  openBrightFile: (id: string, relativePath: string) =>
    apiJson<{ opened: boolean; path: string }>(`/api/campaigns/${id}/open-file`, {
      method: 'POST',
      body: JSON.stringify({ relativePath }),
    }),

  listNovels: (id: string) =>
    apiJson<NovelListResponse>(`/api/campaigns/${id}/novels`),

  getNovel: (id: string, novelId: string) =>
    apiJson<{ novel: NovelRecord; content: string }>(
      `/api/campaigns/${id}/novels/${encodeURIComponent(novelId)}`
    ),

  generateNovel: (id: string, opts: NovelGenerateOptions) =>
    apiJson<{ started: boolean }>(`/api/campaigns/${id}/novels/generate`, {
      method: 'POST',
      body: JSON.stringify(opts),
    }),

  deleteNovel: (id: string, novelId: string) =>
    apiJson<{ deleted: boolean; id: string }>(
      `/api/campaigns/${id}/novels/${encodeURIComponent(novelId)}`,
      { method: 'DELETE' }
    ),

  listExistingInvestigators: (excludeCampaignId = '') =>
    apiJson<{ investigators: ExistingInvestigatorOption[] }>(
      `/api/investigators/existing${excludeCampaignId ? `?excludeCampaignId=${encodeURIComponent(excludeCampaignId)}` : ''}`
    ),

  linkExistingInvestigator: (campaignId: string, sourceCampaignId: string) =>
    apiJson<{ linked: boolean; fileName: string; playerEntry?: unknown }>(
      `/api/campaigns/${campaignId}/link-investigator`,
      {
        method: 'POST',
        body: JSON.stringify({ sourceCampaignId }),
      }
    ),

  importExcel: async (id: string, file: File) => {
    const fd = new FormData()
    fd.append('file', file)
    const res = await apiFetch(`/api/campaigns/${id}/import-excel`, {
      method: 'POST',
      body: fd,
    })
    if (!res.ok) throw new Error(await res.text())
    return res.json() as Promise<{ uploaded: boolean; fileName: string }>
  },

  downloadInvestigatorExcel: async (
    campaignId: string,
    fallbackFileName = 'investigator.xlsx'
  ): Promise<{ fileName: string; savedPath?: string }> => {
    const res = await apiFetch(`/api/campaigns/${campaignId}/investigator-excel`)
    if (!res.ok) {
      let detail = `HTTP ${res.status}`
      try {
        const j = (await res.json()) as { detail?: string }
        if (j.detail) detail = j.detail
      } catch {
        // ignore
      }
      throw new Error(detail)
    }

    const headerName = res.headers.get('x-download-filename')
    let fileName = fallbackFileName
    if (headerName) {
      try {
        fileName = decodeURIComponent(headerName)
      } catch {
        fileName = headerName
      }
    }
    if (!fileName.toLowerCase().endsWith('.xlsx')) {
      fileName = `${fileName}.xlsx`
    }

    const buf = await res.arrayBuffer()
    const bytes = new Uint8Array(buf)
    if (bytes.byteLength === 0) {
      throw new Error('下载到的 .xlsx 文件为空')
    }

    // Desktop Tauri shell: save directly to the user's Downloads folder and return exact path
    const tauriInvoke = (
      window as unknown as {
        __TAURI__?: {
          core?: { invoke?: (cmd: string, args?: Record<string, unknown>) => Promise<unknown> }
        }
      }
    ).__TAURI__?.core?.invoke
    if (tauriInvoke) {
      const savedPath = String(
        await tauriInvoke('save_file_to_downloads', {
          fileName,
          bytes: Array.from(bytes),
        })
      )
      return { fileName, savedPath }
    }

    // Web / Mobile browser fallback: trigger native Blob download
    const blob = new Blob([bytes], {
      type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    })
    const url = URL.createObjectURL(blob)
    try {
      const a = document.createElement('a')
      a.href = url
      a.download = fileName
      document.body.appendChild(a)
      a.click()
      document.body.removeChild(a)
    } finally {
      window.setTimeout(() => URL.revokeObjectURL(url), 5000)
    }
    return { fileName }
  },

  // --- Virtual Teammate APIs ---
  autoGenerateTeammate: (
    campaignId: string,
    opts?: { relationship?: TeammateRelationship; entryHook?: string }
  ) =>
    apiJson<{ teammate: VirtualTeammate; teammates: VirtualTeammate[] }>(
      `/api/campaigns/${campaignId}/teammates/auto-generate`,
      {
        method: 'POST',
        body: JSON.stringify({
          relationship: opts?.relationship ?? 'ally',
          entryHook: opts?.entryHook ?? '',
        }),
      }
    ),

  linkExistingTeammate: (
    campaignId: string,
    sourceCampaignId: string,
    opts?: { relationship?: TeammateRelationship; entryHook?: string }
  ) =>
    apiJson<{ teammate: VirtualTeammate; teammates: VirtualTeammate[] }>(
      `/api/campaigns/${campaignId}/teammates/link-existing`,
      {
        method: 'POST',
        body: JSON.stringify({
          sourceCampaignId,
          relationship: opts?.relationship ?? 'ally',
          entryHook: opts?.entryHook ?? '',
        }),
      }
    ),

  importExcelTeammate: async (
    campaignId: string,
    file: File,
    opts?: { relationship?: TeammateRelationship; entryHook?: string }
  ) => {
    const fd = new FormData()
    fd.append('file', file)
    if (opts?.relationship) fd.append('relationship', opts.relationship)
    if (opts?.entryHook) fd.append('entryHook', opts.entryHook)
    const res = await apiFetch(`/api/campaigns/${campaignId}/teammates/import-excel`, {
      method: 'POST',
      body: fd,
    })
    if (!res.ok) {
      let detail = `HTTP ${res.status}`
      try {
        const j = (await res.json()) as { detail?: string }
        if (j.detail) detail = j.detail
      } catch {
        // ignore
      }
      throw new Error(detail)
    }
    return (await res.json()) as { teammate: VirtualTeammate; teammates: VirtualTeammate[] }
  },

  updateTeammate: (
    campaignId: string,
    teammateId: string,
    patch: Partial<{
      name: string
      occupation: string
      age: number
      personality: string
      specialty: string
      background: string
      relationship: TeammateRelationship
      entryHook: string
      rulesetIdentity: Record<string, string>
      gear: string[]
      skills: Array<{ name: string; value: number }>
      notes: string
    }>
  ) =>
    apiJson<{ teammate: VirtualTeammate; teammates: VirtualTeammate[] }>(
      `/api/campaigns/${campaignId}/teammates/${teammateId}`,
      {
        method: 'PATCH',
        body: JSON.stringify(patch),
      }
    ),

  deleteTeammate: (campaignId: string, teammateId: string) =>
    apiJson<{ deleted: boolean; teammates: VirtualTeammate[] }>(
      `/api/campaigns/${campaignId}/teammates/${teammateId}`,
      { method: 'DELETE' }
    ),

  oocDiscussTeammates: (
    campaignId: string,
    payload: {
      message: string
      targetTeammateId?: string
      attachedHandoutIds?: string[]
    }
  ) =>
    apiJson<{
      userMessage: TeammateOocMessage
      replies: TeammateOocMessage[]
      messages: TeammateOocMessage[]
    }>(`/api/campaigns/${campaignId}/teammates/ooc/discuss`, {
      method: 'POST',
      body: JSON.stringify({
        message: payload.message,
        targetTeammateId: payload.targetTeammateId ?? 'all',
        attachedHandoutIds: payload.attachedHandoutIds ?? [],
      }),
    }),

  oocDirectiveTeammate: (
    campaignId: string,
    payload: {
      teammateId: string
      instruction: string
      immediate: boolean
      oocMessageId?: string
      attachedHandoutIds?: string[]
    }
  ) =>
    apiJson<{
      executed?: boolean
      queued?: boolean
      teammate?: VirtualTeammate
      teammates?: VirtualTeammate[]
      messages?: TeammateOocMessage[]
    }>(`/api/campaigns/${campaignId}/teammates/ooc/directive`, {
      method: 'POST',
      body: JSON.stringify({
        teammateId: payload.teammateId,
        instruction: payload.instruction,
        immediate: payload.immediate,
        oocMessageId: payload.oocMessageId ?? '',
        attachedHandoutIds: payload.attachedHandoutIds ?? [],
      }),
    }),

  askTeammateAdvice: (campaignId: string, teammateId: string, question = '') =>
    apiJson<{ entry: TeammateOocMessage; replies?: TeammateOocMessage[] }>(
      `/api/campaigns/${campaignId}/teammates/${teammateId}/ask`,
      {
        method: 'POST',
        body: JSON.stringify({ question }),
      }
    ),

  updateTeammateSettings: (
    campaignId: string,
    payload: { modelId?: string; modelTier?: 'flash_lite' | 'flash' | 'inherit' }
  ) =>
    apiJson<{
      meta: CampaignSummary
      teammateModelId: string
      teammateModelTier: 'flash_lite' | 'flash' | 'inherit'
    }>(
      `/api/campaigns/${campaignId}/teammates/settings`,
      {
        method: 'PATCH',
        body: JSON.stringify(payload),
      }
    ),

  // --- Tier-B E2EE Cloud Sync API ---
  getSyncStatus: () => apiJson<SyncStatusResponse>('/api/sync/status'),
  generateSyncKey: () => apiJson<{ syncKey: string }>('/api/sync/generate-key', { method: 'POST' }),
  updateSyncConfig: (cfg: {
    workerUrl?: string
    syncKey?: string
    enabled?: boolean
    autoSync?: boolean
    deviceName?: string
  }) =>
    apiJson<SyncStatusResponse>('/api/sync/config', {
      method: 'PUT',
      body: JSON.stringify(cfg),
    }),
  getSyncPairingCode: () =>
    apiJson<{ pairingCode: string; workerUrl: string }>('/api/sync/pairing-code'),
  importSyncPairing: (pairingCode: string, deviceName?: string) =>
    apiJson<{ ok: boolean; status: SyncStatusResponse }>('/api/sync/import-pairing', {
      method: 'POST',
      body: JSON.stringify({ pairingCode, deviceName }),
    }),
  testSyncConnection: () =>
    apiJson<{ ok: boolean; remoteCampaignCount: number }>('/api/sync/test', {
      method: 'POST',
    }),
  listCloudCampaigns: () => apiJson<{ campaigns: CloudCampaignInfo[] }>('/api/sync/campaigns'),
  checkCloudUpdates: () =>
    apiJson<{ ok?: boolean; updates: Record<string, SyncRemoteUpdate> }>('/api/sync/check', {
      method: 'POST',
    }),
  syncAllNow: () =>
    apiJson<{ ok: boolean; results: Record<string, unknown>; status: SyncStatusResponse }>(
      '/api/sync/now',
      { method: 'POST' }
    ),
  syncSingleCampaign: (id: string, forceBase = false) =>
    apiJson<{
      ok: boolean
      action?: string
      rev?: number
      mode?: string
      deltaBytes?: number
      summary?: string
      error?: string
      status: SyncStatusResponse
    }>(`/api/sync/campaigns/${id}${forceBase ? '?forceBase=true' : ''}`, {
      method: 'POST',
    }),
  resolveSyncConflict: (id: string, strategy: 'use_remote' | 'use_local' | 'fork_remote') =>
    apiJson<{ ok: boolean; strategy: string; forkedCampaignId?: string; status: SyncStatusResponse }>(
      `/api/sync/campaigns/${id}/conflict`,
      {
        method: 'POST',
        body: JSON.stringify({ strategy }),
      }
    ),
  listCampaignSnapshots: (id: string) =>
    apiJson<{ campaignId: string; historyRevs: number[]; head: { rev: number; baseRev: number } | null }>(
      `/api/sync/campaigns/${id}/snapshots`
    ),
  restoreCampaignSnapshot: (id: string, rev: number) =>
    apiJson<{ ok: boolean; restoredFromRev: number; rev: number; status: SyncStatusResponse }>(
      `/api/sync/campaigns/${id}/restore`,
      {
        method: 'POST',
        body: JSON.stringify({ rev }),
      }
    ),
  importLocalCampaign: (sourceDir: string) =>
    apiJson<{ ok: boolean; campaign: CampaignSummary }>('/api/sync/import-local', {
      method: 'POST',
      body: JSON.stringify({ sourceDir }),
    }),

  // --- Mobile Remote Relay API (PC Host <-> Cloudflare RelayHub) ---
  getRelayStatus: () => apiJson<RelayHostStatus>('/api/relay/status'),
  setRelayEnabled: (enabled: boolean) =>
    apiJson<RelayHostStatus>('/api/relay/config', {
      method: 'PUT',
      body: JSON.stringify({ enabled }),
    }),

  // --- Declarative Ruleset Pack API ---
  listRulesets: () => apiJson<{ rulesets: RulesetManifest[] }>('/api/rulesets'),
  getRuleset: (rulesetId: string) =>
    apiJson<{ ruleset: RulesetManifest }>(`/api/rulesets/${encodeURIComponent(rulesetId)}`),
  importRulesetZip: async (file: File) => {
    const fd = new FormData()
    fd.append('file', file)
    const res = await apiFetch('/api/rulesets/import', {
      method: 'POST',
      body: fd,
    })
    if (!res.ok) {
      let detail = `HTTP ${res.status}`
      try {
        const j = (await res.json()) as { detail?: string }
        if (j.detail) detail = j.detail
      } catch {
        // ignore
      }
      throw new Error(detail)
    }
    return (await res.json()) as {
      ok: boolean
      ruleset: RulesetManifest
      rulesets: RulesetManifest[]
    }
  },
  deleteRuleset: (rulesetId: string) =>
    apiJson<{ deleted: boolean; id: string; rulesets: RulesetManifest[] }>(
      `/api/rulesets/${encodeURIComponent(rulesetId)}`,
      { method: 'DELETE' }
    ),
  consentRulesetExternal: (rulesetId: string) =>
    apiJson<{
      ok: boolean
      rulesetId: string
      domains: string[]
      ruleset: RulesetManifest
      rulesets: RulesetManifest[]
    }>(`/api/rulesets/${encodeURIComponent(rulesetId)}/consent`, { method: 'POST' }),
  queryRulesetKb: (
    rulesetId: string,
    q = '',
    category = '',
    limit = 16,
    campaignId = ''
  ) => {
    const sp = new URLSearchParams()
    if (q) sp.set('q', q)
    if (category) sp.set('category', category)
    sp.set('limit', String(limit))
    if (campaignId) sp.set('campaignId', campaignId)
    return apiJson<{
      rulesetId: string
      query: string
      category: string
      items: RulesetKbItem[]
    }>(`/api/rulesets/${encodeURIComponent(rulesetId)}/kb?${sp.toString()}`)
  },
  listRulesetScenarios: (rulesetId: string) =>
    apiJson<{
      rulesetId: string
      scenarios: Array<{ fileName: string; title: string; sizeBytes: number; preview: string }>
    }>(`/api/rulesets/${encodeURIComponent(rulesetId)}/scenarios`),
  searchRulesetRemoteModules: (rulesetId: string, sourceId: string, q = '') => {
    const sp = new URLSearchParams()
    if (q) sp.set('q', q)
    const qs = sp.toString()
    return apiJson<{
      ok: boolean
      source: string
      items: Array<{
        id: string
        title: string
        summary: string
        era: string
        tags: string[]
        downloadUrl: string
        downloadMode: string
      }>
    }>(
      `/api/rulesets/${encodeURIComponent(rulesetId)}/remote-modules/${encodeURIComponent(sourceId)}${qs ? `?${qs}` : ''}`
    )
  },
  updateCampaignRulesetState: (
    campaignId: string,
    payload: {
      sectionId?: string
      sectionValue?: unknown
      identityPatch?: Record<string, string>
      castAbility?: { name: string; cost: number; useHpFallback?: boolean; sectionId?: string }
      lockSlotSwapSectionId?: string
    }
  ) =>
    apiJson<{ ok: boolean; investigator: InvestigatorSheet; note?: string }>(
      `/api/campaigns/${campaignId}/ruleset-state`,
      {
        method: 'PUT',
        body: JSON.stringify(payload),
      }
    ),

  connectCampaignWs: (
    campaignId: string,
    onEvent: (type: string, payload: Record<string, unknown>) => void
  ): CampaignWsHandle => {
    if (relayTransport.isRemoteMode()) {
      return relayTransport.subscribeCampaign(campaignId, onEvent)
    }
    const base = getApiBase()
    let wsUrl: string
    if (base) {
      wsUrl = `${base.replace(/^http/, 'ws')}/ws/${campaignId}`
    } else {
      const proto = window.location.protocol === 'https:' ? 'wss:' : 'ws:'
      wsUrl = `${proto}//${window.location.host}/ws/${campaignId}`
    }
    const ws = new WebSocket(wsUrl)
    ws.onmessage = (ev) => {
      try {
        const msg = JSON.parse(ev.data)
        onEvent(msg.type, msg.payload ?? {})
      } catch {
        // ignore malformed frames
      }
    }
    return ws
  },
}
