import { useEffect, useRef, useState } from 'react'
import {
  X,
  Compass,
  Globe,
  Sparkles,
  BookOpen,
  Upload,
  CheckCircle2,
  Loader2,
  ScrollText,
  Search,
  ExternalLink,
  ShieldAlert,
  GraduationCap,
  Layers,
  Lock,
} from 'lucide-react'
import { api, type AcpAuthStatus, type CnmodsModuleItem } from '../services/api'
import type { RulesetManifest } from '../types/trpg'

export type CampaignScope = 'short' | 'standard' | 'long'
export type DifficultyMode = 'classic' | 'beginner'
export type ArchiveRegion = 'any' | 'random' | 'us' | 'eu' | 'cn'
export type ModuleOrigin =
  | 'original'
  | 'upload'
  | 'online_free'
  | 'cnmods'
  | 'ruleset_bundled'
  | 'ruleset_remote'
  | 'tutorial'
export type ModuleMode = 'faithful' | 'reskin' | 'evolve'

export interface NewCampaignOptions {
  preference: string
  useRealEventSearch: boolean
  useScifiSparks: boolean
  campaignScope: CampaignScope
  difficultyMode: DifficultyMode
  archiveRegion: ArchiveRegion
  kpDirective: string
  moduleOrigin: ModuleOrigin
  moduleMode: ModuleMode
  stagedModuleToken: string
  cnmodsKeyId: number | null
  kpModel: string
  kpThoughtLevel: string
  npcModelTier: string
  rulesetId: string
  rulesetEraId: string
  tutorialMode: boolean
  tutorialTrackId: string
  rulesetScenarioFile: string
  rulesetRemoteModuleUrl: string
  rulesetRemoteModuleTitle: string
  allowTeammates: boolean
}

interface NewCampaignModalProps {
  open: boolean
  acpStatus: AcpAuthStatus | null
  rulesets: RulesetManifest[]
  onOpenRulesetManager: () => void
  onConsentRuleset: (rulesetId: string) => Promise<void> | void
  onClose: () => void
  onStart: (options: NewCampaignOptions) => void
}

const DEFAULT_THOUGHT_OPTS = [
  { value: 'low', name: 'Low（轻量）' },
  { value: 'medium', name: 'Medium（均衡）' },
  { value: 'high', name: 'High（深入）' },
  { value: 'xhigh', name: 'Extra（极深）' },
]

const NPC_TIER_OPTS = [
  { value: 'inherit', name: '跟随 KP（同步 KP 模型与思考等级）' },
  { value: 'pro', name: 'Pro（复杂博弈角色）' },
  { value: 'flash', name: 'Flash（对话响应更快）' },
  { value: 'flash_lite', name: 'Flash Lite（极速轻量）' },
]

const SCOPE_OPTS: Array<{ value: CampaignScope; label: string; desc: string }> = [
  { value: 'short', label: '紧凑短团', desc: '~30-60 轮 · 2-3 NPC' },
  { value: 'standard', label: '标准中团', desc: '~80-150 轮 · 3-4 NPC' },
  { value: 'long', label: '长篇沙盒', desc: '200+ 轮 · 5-6 NPC' },
]

const DIFFICULTY_OPTS: Array<{ value: DifficultyMode; label: string; desc: string }> = [
  {
    value: 'classic',
    label: '经典冷峻',
    desc: '标准 CoC 7e 硬核规则与冷峻代价，适合熟悉跑团节奏的玩家',
  },
  {
    value: 'beginner',
    label: '新手友好',
    desc: '故事张力不减 · 防无预警秒杀 · 起步幸运≥55 且跨幕回补 · 风险征兆更清晰',
  },
]

const REGION_OPTS: Array<{ value: ArchiveRegion; label: string }> = [
  { value: 'any', label: '不限（自由）' },
  { value: 'random', label: '随机（美/欧/中）' },
  { value: 'us', label: '美国档案' },
  { value: 'eu', label: '欧洲档案' },
  { value: 'cn', label: '中国史料' },
]

const MODULE_MODE_OPTS: Array<{ value: ModuleMode; label: string; desc: string }> = [
  {
    value: 'faithful',
    label: '原汁原味',
    desc: '仅译成中文并转 CoC 7e 规则，不改设定与真相，原稿暗仓保真',
  },
  {
    value: 'reskin',
    label: '换貌微调',
    desc: '保留核心诡计骨架，换年代/地域/人名并严守文化肌理契合',
  },
  {
    value: 'evolve',
    label: '自由推演',
    desc: '以模组角色为种子跑多智能体前传演化，可改人名地名与点子',
  },
]

export function NewCampaignModal({
  open,
  acpStatus,
  rulesets,
  onOpenRulesetManager,
  onConsentRuleset,
  onClose,
  onStart,
}: NewCampaignModalProps) {
  const [selectedRulesetId, setSelectedRulesetId] = useState('coc7e')
  const [rulesetEraId, setRulesetEraId] = useState('')
  const [selectedTutorialTrackId, setSelectedTutorialTrackId] = useState('')
  const [bundledScenarios, setBundledScenarios] = useState<
    Array<{ fileName: string; title: string; sizeBytes: number; preview: string }>
  >([])
  const [selectedBundledFile, setSelectedBundledFile] = useState('')
  const [selectedRemoteSourceId, setSelectedRemoteSourceId] = useState('')
  const [remoteQuery, setRemoteQuery] = useState('')
  const [remoteItems, setRemoteItems] = useState<
    Array<{ id: string; title: string; summary: string; era: string; downloadUrl: string }>
  >([])
  const [remoteLoading, setRemoteLoading] = useState(false)
  const [selectedRemoteItem, setSelectedRemoteItem] = useState<{
    title: string
    downloadUrl: string
  } | null>(null)

  const [sourceTab, setSourceTab] = useState<'original' | 'module' | 'tutorial'>('original')
  const [moduleSource, setModuleSource] = useState<
    'cnmods' | 'online_free' | 'upload' | 'ruleset_bundled' | 'ruleset_remote'
  >('online_free')
  const [cnmodsAgreed, setCnmodsAgreed] = useState(false)
  const [cnmodsDisclaimerOpen, setCnmodsDisclaimerOpen] = useState(false)
  const [cnmodsPickMode, setCnmodsPickMode] = useState<'random' | 'search'>('random')
  const [cnmodsQuery, setCnmodsQuery] = useState('')
  const [cnmodsCommandOnly, setCnmodsCommandOnly] = useState(false)
  const [cnmodsResults, setCnmodsResults] = useState<CnmodsModuleItem[]>([])
  const [cnmodsTotal, setCnmodsTotal] = useState(0)
  const [cnmodsSearching, setCnmodsSearching] = useState(false)
  const [cnmodsSearched, setCnmodsSearched] = useState(false)
  const [cnmodsError, setCnmodsError] = useState('')
  const [selectedCnmods, setSelectedCnmods] = useState<CnmodsModuleItem | null>(null)
  const [moduleMode, setModuleMode] = useState<ModuleMode>('reskin')
  const [stagedModule, setStagedModule] = useState<{
    token: string
    fileName: string
    charCount: number
  } | null>(null)
  const [uploadingMod, setUploadingMod] = useState(false)
  const [uploadError, setUploadError] = useState('')
  const fileInputRef = useRef<HTMLInputElement>(null)

  const [preference, setPreference] = useState('')
  const [kpDirective, setKpDirective] = useState('')
  const [useRealEventSearch, setUseRealEventSearch] = useState(true)
  const [useScifiSparks, setUseScifiSparks] = useState(false)
  const [campaignScope, setCampaignScope] = useState<CampaignScope>('standard')
  const [difficultyMode, setDifficultyMode] = useState<DifficultyMode>('classic')
  const [archiveRegion, setArchiveRegion] = useState<ArchiveRegion>('any')
  const [kpModel, setKpModel] = useState('')
  const [kpThoughtLevel, setKpThoughtLevel] = useState('high')
  const [npcModelTier, setNpcModelTier] = useState('inherit')
  const [allowTeammates, setAllowTeammates] = useState(false)

  const modelOptions = acpStatus?.modelOptions ?? []
  const thoughtOptions =
    acpStatus?.thoughtOptions && acpStatus.thoughtOptions.length > 0
      ? acpStatus.thoughtOptions
      : DEFAULT_THOUGHT_OPTS

  const selectedRuleset =
    rulesets.find((r) => r.id === selectedRulesetId) ??
    rulesets[0] ?? {
      id: 'coc7e',
      name: '克苏鲁的呼唤 7e（标准主规则）',
      shortName: 'CoC 7e',
      version: '1.0.0',
      builtin: true,
      locked: true,
    }

  const inheritCore = selectedRuleset.moduleSources?.inheritCoreSources !== false
  const remoteSources = selectedRuleset.moduleSources?.remoteSources ?? []
  const eras = selectedRuleset.worldgen?.eras ?? []
  const realEventMode = selectedRuleset.worldgen?.realEventMode ?? 'direct'
  const tutorialCfg = selectedRuleset.tutorial
  const tutorialTracks = (() => {
    if (!tutorialCfg?.enabled) return []
    if (tutorialCfg.tracks && tutorialCfg.tracks.length > 0) return tutorialCfg.tracks
    return [
      {
        id: 'default',
        kind: 'main' as const,
        badge: '推荐首玩',
        title: tutorialCfg.title,
        summary: tutorialCfg.summary,
        estimatedMinutes: tutorialCfg.estimatedMinutes,
        era: tutorialCfg.era,
        location: tutorialCfg.location,
        chargenMode: 'guided' as const,
        checkpoints: tutorialCfg.checkpoints,
      },
    ]
  })()
  const activeTutorialTrack =
    tutorialTracks.find((t) => t.id === selectedTutorialTrackId) ?? tutorialTracks[0] ?? null
  const needsExtConsent =
    (selectedRuleset.externalDomains?.length ?? 0) > 0 && !selectedRuleset.externalConsentGranted

  useEffect(() => {
    if (!open) return
    const exists = rulesets.some((r) => r.id === selectedRulesetId)
    if (!exists && rulesets.length > 0) {
      setSelectedRulesetId(rulesets[0].id)
    }
  }, [open, rulesets, selectedRulesetId])

  useEffect(() => {
    if (!open) return
    setRulesetEraId('')
    setSelectedTutorialTrackId(tutorialTracks[0]?.id ?? '')
    setSelectedBundledFile('')
    setSelectedRemoteItem(null)
    setRemoteItems([])
    const defaultReal =
      selectedRuleset.worldgen?.defaultUseRealEventSearch ??
      (realEventMode === 'direct')
    setUseRealEventSearch(Boolean(defaultReal))
    if (sourceTab === 'tutorial' && !tutorialCfg?.enabled) {
      setSourceTab('original')
    }
    if (!inheritCore && (moduleSource === 'cnmods' || moduleSource === 'online_free')) {
      setModuleSource('upload')
    }
    void api
      .listRulesetScenarios(selectedRuleset.id)
      .then((res) => {
        const list = res.scenarios ?? []
        setBundledScenarios(list)
        if (list.length > 0) setSelectedBundledFile(list[0].fileName)
      })
      .catch(() => setBundledScenarios([]))
    if (remoteSources.length > 0) {
      setSelectedRemoteSourceId(remoteSources[0].id)
    } else {
      setSelectedRemoteSourceId('')
    }
  }, [open, selectedRuleset.id])

  useEffect(() => {
    if (open && acpStatus) {
      if (acpStatus.currentModel) setKpModel(acpStatus.currentModel)
      else if (modelOptions.length > 0 && !kpModel) setKpModel(modelOptions[0].value)
      if (acpStatus.currentThoughtLevel) setKpThoughtLevel(acpStatus.currentThoughtLevel)
    }
  }, [open, acpStatus, modelOptions, kpModel])

  if (!open) return null

  const isTutorial = sourceTab === 'tutorial' && Boolean(tutorialCfg?.enabled)
  const effectiveOrigin: ModuleOrigin = isTutorial
    ? 'tutorial'
    : sourceTab === 'original'
      ? 'original'
      : moduleSource
  const forceWorldAdaptCore =
    sourceTab === 'module' &&
    Boolean(selectedRuleset.moduleSources?.forceWorldAdaptCoreSources) &&
    (moduleSource === 'cnmods' || moduleSource === 'online_free')
  const effectiveModuleMode: ModuleMode = forceWorldAdaptCore ? 'reskin' : moduleMode
  const isFaithfulModule = sourceTab === 'module' && effectiveModuleMode === 'faithful'
  const canStart = isTutorial
    ? true
    : !uploadingMod &&
      (effectiveOrigin !== 'upload' || Boolean(stagedModule?.token)) &&
      (effectiveOrigin !== 'ruleset_bundled' || Boolean(selectedBundledFile)) &&
      (effectiveOrigin !== 'ruleset_remote' || Boolean(selectedRemoteItem?.downloadUrl)) &&
      (effectiveOrigin !== 'cnmods' ||
        (cnmodsAgreed && (cnmodsPickMode === 'random' || Boolean(selectedCnmods?.keyId))))

  const handleSelectCnmods = () => {
    if (!cnmodsAgreed) {
      setCnmodsDisclaimerOpen(true)
      return
    }
    setModuleSource('cnmods')
  }

  const handleSearchCnmods = async (overrideQuery?: string, overrideCommandOnly?: boolean) => {
    const q = (overrideQuery ?? cnmodsQuery).trim()
    const cmdOnly = overrideCommandOnly ?? cnmodsCommandOnly
    setCnmodsSearching(true)
    setCnmodsError('')
    try {
      const res = await api.searchCnmodsCoc({
        q,
        page: 1,
        pageSize: 12,
        commandOnly: cmdOnly,
      })
      setCnmodsResults(res.items ?? [])
      setCnmodsTotal(res.total ?? 0)
      setCnmodsSearched(true)
    } catch (err) {
      setCnmodsError(String(err instanceof Error ? err.message : err))
    } finally {
      setCnmodsSearching(false)
    }
  }

  const handleModuleFileChange = async (file: File | undefined) => {
    if (!file) return
    setUploadingMod(true)
    setUploadError('')
    try {
      const res = await api.extractModuleFile(file)
      setStagedModule({
        token: res.token,
        fileName: res.fileName,
        charCount: res.charCount,
      })
    } catch (err) {
      setStagedModule(null)
      setUploadError(String(err instanceof Error ? err.message : err))
    } finally {
      setUploadingMod(false)
      if (fileInputRef.current) fileInputRef.current.value = ''
    }
  }

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div
        className="modal-card modal-card-wide animate-entry"
        onClick={(e) => e.stopPropagation()}
        role="dialog"
        aria-modal="true"
      >
        <div className="modal-header">
          <div>
            <div className="modal-kicker">NEW CAMPAIGN · 开局创世</div>
            <h2 className="modal-title">
              新开一局 {selectedRuleset.shortName || selectedRuleset.name} 调查团
            </h2>
          </div>
          <button className="icon-btn" onClick={onClose}>
            <X size={16} />
          </button>
        </div>

        <div className="modal-body">
          {/* Ruleset selector bar (minimal when only built-in coc7e is installed) */}
          <div className="ruleset-selector-bar">
            <div className="ruleset-selector-left">
              <Layers size={14} className="muted-icon" />
              <span className="ruleset-selector-label">规则包：</span>
              {rulesets.length <= 1 ? (
                <span className="ruleset-current-badge">
                  <Lock size={11} />
                  {selectedRuleset.name}
                </span>
              ) : (
                <div className="ruleset-pill-row">
                  {rulesets.map((rs) => (
                    <button
                      key={rs.id}
                      type="button"
                      className={`region-chip ${selectedRuleset.id === rs.id ? 'active' : ''}`}
                      onClick={() => setSelectedRulesetId(rs.id)}
                    >
                      {rs.shortName || rs.name}
                    </button>
                  ))}
                </div>
              )}
            </div>
            <button
              type="button"
              className="ruleset-manage-link"
              onClick={onOpenRulesetManager}
            >
              管理 / 导入规则包
            </button>
          </div>

          {needsExtConsent && (
            <div className="ruleset-inline-consent">
              <ShieldAlert size={14} />
              <span>
                此规则包声明联网访问外部百科/模组域名（
                {(selectedRuleset.externalDomains ?? []).map((d) => d.domain).join('、')}
                ），授权后前传与 KP 才可实时考据：
              </span>
              <button
                type="button"
                className="btn-secondary btn-sm"
                onClick={() => void onConsentRuleset(selectedRuleset.id)}
              >
                同意授权
              </button>
            </div>
          )}

          {/* Mutually exclusive campaign source switcher */}
          <div className="field-group">
            <label className="field-label">开团模式</label>
            <div className="source-tab-row" role="tablist">
              <button
                type="button"
                role="tab"
                aria-selected={sourceTab === 'original'}
                className={`source-tab-btn ${sourceTab === 'original' ? 'active' : ''}`}
                onClick={() => setSourceTab('original')}
              >
                <Compass size={14} />
                <span>原创世界（默认）</span>
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={sourceTab === 'module'}
                className={`source-tab-btn ${sourceTab === 'module' ? 'active' : ''}`}
                onClick={() => setSourceTab('module')}
              >
                <BookOpen size={14} />
                <span>已有跑团模组开团</span>
              </button>
              {tutorialCfg?.enabled && (
                <button
                  type="button"
                  role="tab"
                  aria-selected={sourceTab === 'tutorial'}
                  className={`source-tab-btn tutorial-tab-btn ${sourceTab === 'tutorial' ? 'active' : ''}`}
                  onClick={() => setSourceTab('tutorial')}
                >
                  <GraduationCap size={14} />
                  <span>新手引导模式</span>
                </button>
              )}
            </div>
          </div>

          {isTutorial && activeTutorialTrack && (
            <div className="tutorial-preview-card">
              {tutorialTracks.length > 1 && (
                <div className="tutorial-track-grid" role="radiogroup" aria-label="选择教学路线">
                  {tutorialTracks.map((tr) => {
                    const active = tr.id === activeTutorialTrack.id
                    const isPreset = tr.chargenMode === 'preset'
                    return (
                      <button
                        key={tr.id}
                        type="button"
                        className={`tutorial-track-btn ${active ? 'active' : ''}`}
                        onClick={() => setSelectedTutorialTrackId(tr.id)}
                      >
                        <div className="tutorial-track-top">
                          <span className={`tutorial-track-badge ${tr.kind === 'addon' ? 'addon' : 'main'}`}>
                            {tr.badge || (tr.kind === 'addon' ? '专项演练' : '推荐首玩')}
                          </span>
                          {tr.estimatedMinutes && (
                            <span className="tutorial-track-min">约 {tr.estimatedMinutes} 分钟</span>
                          )}
                        </div>
                        <strong className="tutorial-track-title">{tr.title}</strong>
                        <span className="tutorial-track-meta">
                          {isPreset ? '预设角色 · 跳过车卡直进演练' : '手把手车卡 · 全流程入门'}
                        </span>
                      </button>
                    )
                  })}
                </div>
              )}
              <div className="tutorial-preview-head">
                <GraduationCap size={16} />
                <strong>{activeTutorialTrack.title}</strong>
                {activeTutorialTrack.estimatedMinutes && (
                  <span className="ruleset-id-pill">约 {activeTutorialTrack.estimatedMinutes} 分钟</span>
                )}
              </div>
              <p>{activeTutorialTrack.summary}</p>
              <div className="tutorial-lock-pills">
                <span>✓ 强制锁定新手友好模式</span>
                {activeTutorialTrack.chargenMode === 'preset' ? (
                  <span>✓ 预设教学角色已就绪，跳过重复车卡直接开演</span>
                ) : (
                  <span>✓ 禁止上传外部 Excel，AI 逐项解释属性手把手车卡</span>
                )}
                <span>✓ 每项规则仅在首次出现时精讲一次</span>
              </div>
              {activeTutorialTrack.checkpoints && activeTutorialTrack.checkpoints.length > 0 && (
                <ul className="tutorial-checkpoint-list">
                  {activeTutorialTrack.checkpoints.map((cp, idx) => (
                    <li key={idx}>{cp}</li>
                  ))}
                </ul>
              )}
            </div>
          )}

          {sourceTab === 'module' && (
            <div className="module-panel">
              <div className="field-group">
                <label className="field-label">模组获取方式</label>
                <div className="region-chip-row">
                  {inheritCore && (
                    <>
                      <button
                        type="button"
                        className={`region-chip ${moduleSource === 'cnmods' ? 'active' : ''}`}
                        onClick={handleSelectCnmods}
                      >
                        魔都 TRPG（CoC 中文模组库）
                      </button>
                      <button
                        type="button"
                        className={`region-chip ${moduleSource === 'online_free' ? 'active' : ''}`}
                        onClick={() => setModuleSource('online_free')}
                      >
                        海外免费 CoC 盲盒（670+ 篇）
                      </button>
                    </>
                  )}
                  {bundledScenarios.length > 0 && (
                    <button
                      type="button"
                      className={`region-chip ${moduleSource === 'ruleset_bundled' ? 'active' : ''}`}
                      onClick={() => setModuleSource('ruleset_bundled')}
                    >
                      规则包内置剧本（{bundledScenarios.length} 份）
                    </button>
                  )}
                  {remoteSources.length > 0 && (
                    <button
                      type="button"
                      className={`region-chip ${moduleSource === 'ruleset_remote' ? 'active' : ''}`}
                      onClick={() => setModuleSource('ruleset_remote')}
                    >
                      规则包自定义远端源
                    </button>
                  )}
                  <button
                    type="button"
                    className={`region-chip ${moduleSource === 'upload' ? 'active' : ''}`}
                    onClick={() => setModuleSource('upload')}
                  >
                    导入本地模组（压缩包 / 文档）
                  </button>
                </div>
              </div>

              {moduleSource === 'ruleset_bundled' && bundledScenarios.length > 0 && (
                <div className="field-group">
                  <label className="field-label">选择规则包内置剧本</label>
                  <select
                    className="field-input"
                    value={selectedBundledFile}
                    onChange={(e) => setSelectedBundledFile(e.target.value)}
                  >
                    {bundledScenarios.map((sc) => (
                      <option key={sc.fileName} value={sc.fileName}>
                        {sc.title}（{sc.fileName}）
                      </option>
                    ))}
                  </select>
                </div>
              )}

              {moduleSource === 'ruleset_remote' && remoteSources.length > 0 && (
                <div className="field-group">
                  <div className="cnmods-search-bar">
                    <select
                      className="field-input"
                      style={{ maxWidth: 160 }}
                      value={selectedRemoteSourceId}
                      onChange={(e) => setSelectedRemoteSourceId(e.target.value)}
                    >
                      {remoteSources.map((rs) => (
                        <option key={rs.id} value={rs.id}>
                          {rs.name}
                        </option>
                      ))}
                    </select>
                    <input
                      className="field-input"
                      placeholder="搜索规则包远端模组…"
                      value={remoteQuery}
                      onChange={(e) => setRemoteQuery(e.target.value)}
                    />
                    <button
                      type="button"
                      className="btn-ghost cnmods-search-btn"
                      disabled={remoteLoading || !selectedRemoteSourceId}
                      onClick={async () => {
                        setRemoteLoading(true)
                        try {
                          const res = await api.searchRulesetRemoteModules(
                            selectedRuleset.id,
                            selectedRemoteSourceId,
                            remoteQuery
                          )
                          setRemoteItems(res.items ?? [])
                        } finally {
                          setRemoteLoading(false)
                        }
                      }}
                    >
                      {remoteLoading ? <Loader2 size={13} className="spin" /> : <Search size={13} />}
                      检索
                    </button>
                  </div>
                  {remoteItems.length > 0 && (
                    <div className="cnmods-result-list" style={{ marginTop: 6 }}>
                      {remoteItems.map((it) => (
                        <button
                          key={it.id}
                          type="button"
                          className={`cnmods-result-item ${
                            selectedRemoteItem?.downloadUrl === it.downloadUrl ? 'active' : ''
                          }`}
                          onClick={() =>
                            setSelectedRemoteItem({ title: it.title, downloadUrl: it.downloadUrl })
                          }
                        >
                          <strong>{it.title}</strong>
                          {it.summary && <span>{it.summary}</span>}
                        </button>
                      ))}
                    </div>
                  )}
                </div>
              )}

              {moduleSource === 'cnmods' && (
                <div className="field-group cnmods-panel">
                  <div className="cnmods-mode-row">
                    <button
                      type="button"
                      className={`region-chip ${cnmodsPickMode === 'random' ? 'active' : ''}`}
                      onClick={() => setCnmodsPickMode('random')}
                    >
                      随机抽 CoC 盲盒
                    </button>
                    <button
                      type="button"
                      className={`region-chip ${cnmodsPickMode === 'search' ? 'active' : ''}`}
                      onClick={() => {
                        setCnmodsPickMode('search')
                        if (!cnmodsSearched && !cnmodsSearching) {
                          void handleSearchCnmods('', cnmodsCommandOnly)
                        }
                      }}
                    >
                      搜索指定 CoC 模组
                    </button>
                    <button
                      type="button"
                      className="cnmods-disclaimer-link"
                      onClick={() => setCnmodsDisclaimerOpen(true)}
                    >
                      <ShieldAlert size={11} />
                      免责声明
                    </button>
                    <span className="cnmods-hint-tag">仅限 CoC · 弹窗下载后自动关闭并解析</span>
                  </div>

                  {cnmodsPickMode === 'random' ? (
                    <div className="cnmods-random-note">
                      自动从魔都 TRPG（cnmods.net）仅 CoC 分类抽取未跑过的中文模组；若为坚果云直链将静默下载，若为蓝奏云等网盘将自动弹出下载窗口，点击下载完成后自动关闭弹窗并解析压缩包/文档继续开团。
                    </div>
                  ) : (
                    <div className="cnmods-search-wrap">
                      <div className="cnmods-search-bar">
                        <input
                          className="field-input"
                          placeholder="输入魔都 CoC 模组关键词（如：黑山羊、医院、列车，留空浏览最新）"
                          value={cnmodsQuery}
                          onChange={(e) => setCnmodsQuery(e.target.value)}
                          onKeyDown={(e) => {
                            if (e.key === 'Enter') {
                              e.preventDefault()
                              void handleSearchCnmods()
                            }
                          }}
                        />
                        <label className="cnmods-cmd-check">
                          <input
                            type="checkbox"
                            checked={cnmodsCommandOnly}
                            onChange={(e) => {
                              const next = e.target.checked
                              setCnmodsCommandOnly(next)
                              void handleSearchCnmods(cnmodsQuery, next)
                            }}
                          />
                          <span>推荐</span>
                        </label>
                        <button
                          type="button"
                          className="btn-ghost cnmods-search-btn"
                          disabled={cnmodsSearching}
                          onClick={() => void handleSearchCnmods()}
                        >
                          {cnmodsSearching ? (
                            <Loader2 size={13} className="spin" />
                          ) : (
                            <Search size={13} />
                          )}
                          <span>搜索</span>
                        </button>
                      </div>

                      {cnmodsError && <span className="module-upload-err">{cnmodsError}</span>}

                      {selectedCnmods && (
                        <div className="cnmods-selected-bar">
                          <CheckCircle2 size={14} style={{ color: 'var(--ok)', flexShrink: 0 }} />
                          <span>
                            已选中 CoC 模组：<strong>《{selectedCnmods.title}》</strong>
                            {selectedCnmods.article ? ` · ${selectedCnmods.article}` : ''}
                            {selectedCnmods.directDownloadable
                              ? '（直链自动下载）'
                              : '（开团时自动弹窗下载）'}
                          </span>
                        </div>
                      )}

                      <div className="cnmods-result-list">
                        {cnmodsSearching && cnmodsResults.length === 0 ? (
                          <div className="cnmods-empty">
                            <Loader2 size={14} className="spin" />
                            <span>正在查询魔都 TRPG CoC 模组库…</span>
                          </div>
                        ) : cnmodsResults.length === 0 && cnmodsSearched ? (
                          <div className="cnmods-empty">未找到匹配的 CoC 模组，请换个关键词试试</div>
                        ) : (
                          cnmodsResults.map((item) => {
                            const active = selectedCnmods?.keyId === item.keyId
                            return (
                              <button
                                key={item.keyId}
                                type="button"
                                className={`cnmods-result-item ${active ? 'active' : ''}`}
                                onClick={() => setSelectedCnmods(item)}
                              >
                                <div className="cnmods-item-top">
                                  <strong className="cnmods-item-title">{item.title}</strong>
                                  <span
                                    className={`cnmods-host-badge ${item.directDownloadable ? 'direct' : 'popup'}`}
                                  >
                                    {item.directDownloadable ? (
                                      '直链'
                                    ) : (
                                      <>
                                        <ExternalLink size={10} />
                                        弹窗下载
                                      </>
                                    )}
                                  </span>
                                </div>
                                <div className="cnmods-item-meta">
                                  {item.article && <span>作者：{item.article}</span>}
                                  {item.moduleVersion && <span>{item.moduleVersion}</span>}
                                  {item.moduleAge && <span>{item.moduleAge}</span>}
                                  {item.occurrencePlace && <span>{item.occurrencePlace}</span>}
                                </div>
                              </button>
                            )
                          })
                        )}
                      </div>
                      {cnmodsTotal > cnmodsResults.length && (
                        <span style={{ fontSize: 11, color: 'var(--text-muted)' }}>
                          共匹配 {cnmodsTotal} 篇 CoC 模组（当前显示前 {cnmodsResults.length} 篇，输入更精确关键词可缩小范围）
                        </span>
                      )}
                    </div>
                  )}
                </div>
              )}

              {moduleSource === 'upload' && (
                <div className="field-group">
                  <input
                    ref={fileInputRef}
                    type="file"
                    accept=".zip,.rar,.7z,.tar,.gz,.tgz,.pdf,.docx,.doc,.xlsx,.pptx,.md,.txt,.html,.htm,.rtf,.csv"
                    style={{ display: 'none' }}
                    onChange={(e) => void handleModuleFileChange(e.target.files?.[0])}
                  />
                  <button
                    type="button"
                    className="module-upload-drop"
                    disabled={uploadingMod}
                    onClick={() => fileInputRef.current?.click()}
                  >
                    {uploadingMod ? (
                      <>
                        <Loader2 size={15} className="spin" />
                        <span>正在解压/提取模组正文至暗仓（防剧透不回显内容）…</span>
                      </>
                    ) : stagedModule ? (
                      <>
                        <CheckCircle2 size={15} style={{ color: 'var(--ok)' }} />
                        <span>
                          已暂存：{stagedModule.fileName}（约{' '}
                          {stagedModule.charCount.toLocaleString()} 字）· 点击更换
                        </span>
                      </>
                    ) : (
                      <>
                        <Upload size={15} />
                        <span>
                          点击选择本地模组文件（支持 .zip / .rar / .7z / .pdf / .docx / .doc / .xlsx / .pptx / .md / .txt）
                        </span>
                      </>
                    )}
                  </button>
                  {uploadError && <span className="module-upload-err">{uploadError}</span>}
                </div>
              )}

              {forceWorldAdaptCore ? (
                <div className="field-group">
                  <label className="field-label">模组改编模式（规则包已锁定）</label>
                  <div
                    style={{
                      padding: '9px 12px',
                      borderRadius: 'var(--radius-sm)',
                      background: 'color-mix(in srgb, var(--accent) 8%, var(--bg-canvas))',
                      border: '1px solid color-mix(in srgb, var(--accent) 28%, var(--border-subtle))',
                      fontSize: 12,
                      lineHeight: 1.6,
                      color: 'var(--text-secondary)',
                    }}
                  >
                    <strong style={{ color: 'var(--text-primary)' }}>
                      强制世界观换貌（保真原模组诡计）
                    </strong>
                    ：保留原模组的核心谜题、线索链与人物张力，彻底剥离原地球/人类设定，强制重铸为「
                    {selectedRuleset.shortName || selectedRuleset.name}
                    」的世界观、种族、时代器物与规则数值。
                  </div>
                </div>
              ) : (
                <div className="field-group">
                  <label className="field-label">模组改编模式</label>
                  <div className="scope-grid" role="radiogroup" aria-label="模组改编模式">
                    {MODULE_MODE_OPTS.map((opt) => (
                      <button
                        key={opt.value}
                        type="button"
                        className={`scope-option ${moduleMode === opt.value ? 'active' : ''}`}
                        onClick={() => setModuleMode(opt.value)}
                      >
                        <strong>{opt.label}</strong>
                        <span>{opt.desc}</span>
                      </button>
                    ))}
                  </div>
                </div>
              )}
            </div>
          )}

          {!isTutorial && !isFaithfulModule && eras.length > 0 && (
            <div className="field-group">
              <label className="field-label">时代背景（{selectedRuleset.shortName || selectedRuleset.name}）</label>
              <div className="region-chip-row">
                <button
                  type="button"
                  className={`region-chip ${rulesetEraId === '' ? 'active' : ''}`}
                  onClick={() => setRulesetEraId('')}
                >
                  自由决定
                </button>
                {eras.map((era) => (
                  <button
                    key={era.id}
                    type="button"
                    className={`region-chip ${rulesetEraId === era.id ? 'active' : ''}`}
                    onClick={() => setRulesetEraId(era.id)}
                    title={era.summary}
                  >
                    {era.name}
                  </button>
                ))}
              </div>
              {rulesetEraId && (
                <span style={{ fontSize: 11.5, color: 'var(--text-muted)' }}>
                  {eras.find((e) => e.id === rulesetEraId)?.summary}
                </span>
              )}
            </div>
          )}

          {!isTutorial && (
            <>
              <div className="field-group">
                <label className="field-label">
                  {sourceTab === 'module'
                    ? '补充方向偏好（可选，留空由模组自然决定）'
                    : '题材 / 时代偏好（可选，留空完全自由构思）'}
                </label>
                <input
                  className="field-input"
                  placeholder={
                    sourceTab === 'module'
                      ? '可选填写你希望侧重的时代或氛围（原汁原味模式留空即可）'
                      : selectedRuleset.worldgen?.preferencePlaceholder ||
                        '留空完全自由构思，或写下你偏好的时代、地域或氛围'
                  }
                  value={preference}
                  onChange={(e) => setPreference(e.target.value)}
                />
              </div>

              <div className="field-group">
                <label className="field-label" style={{ display: 'inline-flex', alignItems: 'center', gap: 5 }}>
                  <ScrollText size={13} style={{ color: 'var(--warn)' }} />
                  全局 KP 指令（可选 · 贯穿整局与压缩记忆，开局后也可随时修改）
                </label>
                <textarea
                  className="field-input field-textarea"
                  rows={2}
                  maxLength={800}
                  placeholder="留空按默认规则带团；也可直接写下本局全程要求 KP 遵守的特别准则"
                  value={kpDirective}
                  onChange={(e) => setKpDirective(e.target.value)}
                />
              </div>

              <div className="field-group">
                <label className="field-label">
                  同行虚拟队友（多人团单人模式 · 仅开团时开启，车卡时按剧本规模推荐人数）
                </label>
                <div
                  className="scope-grid"
                  style={{ gridTemplateColumns: '1fr 1fr' }}
                  role="radiogroup"
                  aria-label="是否允许同行虚拟队友"
                >
                  {[
                    {
                      value: false,
                      label: '关闭（单人独行）',
                      desc: '经典单人调查员体验，零额外提示词与界面占位',
                    },
                    {
                      value: true,
                      label: '开启（允许车卡加队友）',
                      desc: '进车卡后按模组规模推荐 0～2 位，支持协商改卡、陌生人偶遇与 OOC 商量',
                    },
                  ].map((opt) => (
                    <button
                      key={String(opt.value)}
                      type="button"
                      className={`scope-option ${allowTeammates === opt.value ? 'active' : ''}`}
                      onClick={() => setAllowTeammates(opt.value)}
                    >
                      <strong>{opt.label}</strong>
                      <span>{opt.desc}</span>
                    </button>
                  ))}
                </div>
              </div>

              <div className="field-group">
                <label className="field-label">规则体验模式（开局后也可随时在顶栏切换）</label>
                <div
                  className="scope-grid"
                  style={{ gridTemplateColumns: '1fr 1fr' }}
                  role="radiogroup"
                  aria-label="规则体验模式"
                >
                  {DIFFICULTY_OPTS.map((opt) => (
                    <button
                      key={opt.value}
                      type="button"
                      className={`scope-option ${difficultyMode === opt.value ? 'active' : ''}`}
                      onClick={() => setDifficultyMode(opt.value)}
                    >
                      <strong>{opt.label}</strong>
                      <span>{opt.desc}</span>
                    </button>
                  ))}
                </div>
              </div>
            </>
          )}

          {!isTutorial && !isFaithfulModule && (
            <>
              <div className="field-group">
                <label className="field-label">预期体量（软控制舞台与核心角色规模）</label>
                <div className="scope-grid" role="radiogroup" aria-label="战役体量">
                  {SCOPE_OPTS.map((opt) => (
                    <button
                      key={opt.value}
                      type="button"
                      className={`scope-option ${campaignScope === opt.value ? 'active' : ''}`}
                      onClick={() => setCampaignScope(opt.value)}
                    >
                      <strong>{opt.label}</strong>
                      <span>{opt.desc}</span>
                    </button>
                  ))}
                </div>
              </div>

              {realEventMode !== 'disabled' && (
                <>
                  <div
                    className="toggle-row"
                    onClick={() => setUseRealEventSearch((v) => !v)}
                    role="switch"
                    aria-checked={useRealEventSearch}
                    tabIndex={0}
                  >
                    <div>
                      <strong style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
                        <Globe size={14} style={{ color: 'var(--accent)' }} />
                        {realEventMode === 'adapt_to_setting'
                          ? '联网搜现实切片并转译到本规则世界观'
                          : '联网补齐真实年代风物与生活细节'}
                      </strong>
                      <span>
                        {realEventMode === 'adapt_to_setting'
                          ? '使用联网搜索获取现实生活或历史灵感，并自动转译为本规则世界观（架空规则默认关闭）'
                          : '前传立意成形后，通过原生联网搜索补齐具体年代的城市风物、制度与交通细节'}
                      </span>
                    </div>
                    <div className={`switch-pill ${useRealEventSearch ? 'on' : ''}`} />
                  </div>

                  {useRealEventSearch && (
                    <div className="field-group">
                      <label className="field-label">联网搜索地域倾向</label>
                      <div className="region-chip-row">
                        {REGION_OPTS.map((opt) => (
                          <button
                            key={opt.value}
                            type="button"
                            className={`region-chip ${archiveRegion === opt.value ? 'active' : ''}`}
                            onClick={() => setArchiveRegion(opt.value)}
                          >
                            {opt.label}
                          </button>
                        ))}
                      </div>
                    </div>
                  )}
                </>
              )}

              <div
                className="toggle-row"
                onClick={() => setUseScifiSparks((v) => !v)}
                role="switch"
                aria-checked={useScifiSparks}
                tabIndex={0}
              >
                <div>
                  <strong style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
                    <Sparkles size={14} style={{ color: 'var(--accent)' }} />
                    开启奇思脑洞盲盒（每局限抽 1 次）
                  </strong>
                  <span>
                    前传从多源奇诡故事与异闻异常档案中按 50/50 均衡抽样，代码层预剥外壳后择优缝合进现实历史
                  </span>
                </div>
                <div className={`switch-pill ${useScifiSparks ? 'on' : ''}`} />
              </div>
            </>
          )}

          <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 8 }}>
            <div className="field-group">
              <label className="field-label">KP 模型</label>
              <select
                className="field-input"
                value={kpModel}
                onChange={(e) => setKpModel(e.target.value)}
              >
                {modelOptions.length > 0 ? (
                  modelOptions.map((m) => (
                    <option key={m.value} value={m.value}>
                      {m.name}
                    </option>
                  ))
                ) : (
                  <option value="">Antigravity 默认模型</option>
                )}
              </select>
            </div>

            <div className="field-group">
              <label className="field-label">KP 思考等级</label>
              <select
                className="field-input"
                value={kpThoughtLevel}
                onChange={(e) => setKpThoughtLevel(e.target.value)}
              >
                {thoughtOptions.map((t) => (
                  <option key={t.value} value={t.value}>
                    {t.name}
                  </option>
                ))}
              </select>
            </div>
          </div>

          <div className="field-group">
            <label className="field-label">核心角色（Subagent）模型档位</label>
            <select
              className="field-input"
              value={npcModelTier}
              onChange={(e) => setNpcModelTier(e.target.value)}
            >
              {NPC_TIER_OPTS.map((opt) => (
                <option key={opt.value} value={opt.value}>
                  {opt.name}
                </option>
              ))}
            </select>
            <span style={{ fontSize: 11, color: 'var(--text-muted)' }}>
              {campaignScope === 'long' && npcModelTier === 'inherit'
                ? '长篇沙盒含 5–6 名独立核心 NPC，如希望节省额度，可将 NPC 档位调为 Flash。'
                : '选「跟随 KP」时角色继承 KP 当前的精确模型与思考等级；也可按官方档位独立指定快慢。'}
            </span>
          </div>

          <div className="modal-actions-row">
            <button className="btn-ghost" onClick={onClose}>
              取消
            </button>
            <button
              className="btn-primary"
              disabled={!canStart}
              onClick={() => {
                if (effectiveOrigin === 'cnmods' && !cnmodsAgreed) {
                  setCnmodsDisclaimerOpen(true)
                  return
                }
                onStart({
                  preference: isTutorial ? '' : preference,
                  useRealEventSearch:
                    isTutorial || isFaithfulModule || realEventMode === 'disabled'
                      ? false
                      : useRealEventSearch,
                  useScifiSparks: isTutorial || isFaithfulModule ? false : useScifiSparks,
                  campaignScope: isTutorial ? 'short' : campaignScope,
                  difficultyMode: isTutorial ? 'beginner' : difficultyMode,
                  archiveRegion,
                  kpDirective: isTutorial ? '' : kpDirective.trim(),
                  moduleOrigin: effectiveOrigin,
                  moduleMode: effectiveModuleMode,
                  stagedModuleToken: effectiveOrigin === 'upload' ? stagedModule?.token || '' : '',
                  cnmodsKeyId:
                    effectiveOrigin === 'cnmods' && cnmodsPickMode === 'search'
                      ? selectedCnmods?.keyId ?? null
                      : null,
                  kpModel,
                  kpThoughtLevel,
                  npcModelTier,
                  rulesetId: selectedRuleset.id,
                  rulesetEraId: isTutorial || isFaithfulModule ? '' : rulesetEraId,
                  tutorialMode: isTutorial,
                  tutorialTrackId: isTutorial ? activeTutorialTrack?.id || '' : '',
                  rulesetScenarioFile:
                    effectiveOrigin === 'ruleset_bundled' ? selectedBundledFile : '',
                  rulesetRemoteModuleUrl:
                    effectiveOrigin === 'ruleset_remote'
                      ? selectedRemoteItem?.downloadUrl || ''
                      : '',
                  rulesetRemoteModuleTitle:
                    effectiveOrigin === 'ruleset_remote' ? selectedRemoteItem?.title || '' : '',
                  allowTeammates: isTutorial ? false : allowTeammates,
                })
              }}
            >
              {isTutorial ? <GraduationCap size={15} /> : <Compass size={15} />}
              {isTutorial
                ? '立即开始新手引导短团'
                : sourceTab === 'module'
                  ? forceWorldAdaptCore
                    ? '世界观重铸开团'
                    : effectiveModuleMode === 'faithful'
                      ? '载入原模组开团'
                      : effectiveModuleMode === 'reskin'
                        ? '换貌重构开团'
                        : '启动模组前传演化'
                  : '开始世界演化'}
            </button>
          </div>
        </div>
      </div>

      {cnmodsDisclaimerOpen && (
        <div
          className="modal-backdrop cnmods-disclaimer-backdrop"
          onClick={() => setCnmodsDisclaimerOpen(false)}
        >
          <div
            className="modal-card cnmods-disclaimer-card animate-entry"
            onClick={(e) => e.stopPropagation()}
            role="dialog"
            aria-modal="true"
            aria-labelledby="cnmods-disclaimer-title"
          >
            <div className="modal-header">
              <div>
                <div className="modal-kicker">THIRD-PARTY DISCLAIMER · 免责声明</div>
                <h2 id="cnmods-disclaimer-title" className="modal-title" style={{ display: 'inline-flex', alignItems: 'center', gap: 7 }}>
                  <ShieldAlert size={17} style={{ color: 'var(--warn)' }} />
                  使用魔都 TRPG 第三方模组免责声明
                </h2>
              </div>
              <button
                type="button"
                className="icon-btn"
                onClick={() => setCnmodsDisclaimerOpen(false)}
              >
                <X size={16} />
              </button>
            </div>

            <div className="modal-body">
              <div className="cnmods-disclaimer-body">
                <p>
                  在使用「魔都 TRPG（cnmods.net）」CoC 模组检索与本地导入功能前，请务必仔细阅读并同意以下条款：
                </p>
                <ol>
                  <li>
                    <strong>无官方关联：</strong>Keeper Desk 为独立开源本地跑团辅助工具，与「魔都 TRPG」网站及各外部网盘服务商无任何隶属、合作或官方授权关系，本软件不托管、不缓存也不再分发任何第三方模组文件。
                  </li>
                  <li>
                    <strong>版权归属与个人非商用：</strong>所有模组正文、设定与附带材料的著作权均归原作者及原发布平台所有。你通过本功能获取的模组<strong>仅限个人本地离线跑团娱乐与学习使用，严禁用于商业用途、二次打包、公开转载或侵权传播</strong>。
                  </li>
                  <li>
                    <strong>尊重作者改编授权：</strong>若原作者声明禁止改编、二创或二次分发，请自觉选择「原汁原味」仅作个人跑团或立即停止使用；所有 AI 改编/演化结果亦仅限本地个人游玩。
                  </li>
                  <li>
                    <strong>第三方链接与责任自负：</strong>外部网盘链接的有效性、下载安全及版权合规性由用户自行甄别并承担全部责任。如遇版权争议或加密受限资源，请主动放弃使用并删除本地文件。
                  </li>
                </ol>
              </div>

              <div className="modal-actions-row">
                <button
                  type="button"
                  className="btn-ghost"
                  onClick={() => {
                    setCnmodsDisclaimerOpen(false)
                    if (!cnmodsAgreed && moduleSource === 'cnmods') {
                      setModuleSource('online_free')
                    }
                  }}
                >
                  不同意 / 返回
                </button>
                <button
                  type="button"
                  className="btn-primary"
                  onClick={() => {
                    setCnmodsAgreed(true)
                    setCnmodsDisclaimerOpen(false)
                    setModuleSource('cnmods')
                  }}
                >
                  我已阅读并同意，继续使用
                </button>
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
