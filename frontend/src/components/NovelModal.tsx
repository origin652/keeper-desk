import { useCallback, useEffect, useState } from 'react'
import {
  BookOpen,
  Check,
  Copy,
  ExternalLink,
  Feather,
  Loader2,
  Plus,
  Trash2,
  X,
} from 'lucide-react'
import {
  api,
  type NovelGenerateOptions,
  type NovelProgress,
  type NovelRecord,
} from '../services/api'
import { MarkdownContent } from './MarkdownContent'

interface NovelModalProps {
  open: boolean
  campaignId: string
  campaignTitle: string
  generating: boolean
  progress: NovelProgress | null
  lastReadyNovelId: string | null
  onClose: () => void
  onStartGenerating: () => void
  onToast: (msg: string) => void
}

type PovMode = NovelGenerateOptions['povMode']
type LengthMode = NovelGenerateOptions['lengthMode']

const POV_CARDS: Array<{ value: PovMode; label: string; desc: string }> = [
  {
    value: 'investigator_first',
    label: '调查员第一人称',
    desc: '经典手记/回忆录质感，克制而沉郁的亲历视角',
  },
  {
    value: 'investigator_third',
    label: '第三人称限知',
    desc: '紧随调查员步步逼近，保留层层揭谜的悬疑张力',
  },
  {
    value: 'omniscient',
    label: '全知多视角群像',
    desc: '明线调查与核心人物幕后心境、暗线行动交叉剪辑',
  },
  {
    value: 'npc',
    label: '核心人物视角',
    desc: '任选一位本局核心角色，从 TA 的立场重看整场风波',
  },
  {
    value: 'custom',
    label: '自定义任意视角',
    desc: '自由指定书信档案体、旁观路人、报社特稿等写法',
  },
]

export function NovelModal({
  open,
  campaignId,
  campaignTitle,
  generating,
  progress,
  lastReadyNovelId,
  onClose,
  onStartGenerating,
  onToast,
}: NovelModalProps) {
  const [loadingList, setLoadingList] = useState(false)
  const [novels, setNovels] = useState<NovelRecord[]>([])
  const [coreNpcs, setCoreNpcs] = useState<Array<{ id: string; name: string; role: string }>>([])
  const [view, setView] = useState<'create' | 'read'>('create')

  // Reader state
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [activeNovel, setActiveNovel] = useState<NovelRecord | null>(null)
  const [activeContent, setActiveContent] = useState<string>('')
  const [loadingContent, setLoadingContent] = useState(false)
  const [copied, setCopied] = useState(false)

  // Generator form state
  const [povMode, setPovMode] = useState<PovMode>('investigator_first')
  const [npcId, setNpcId] = useState('')
  const [customPov, setCustomPov] = useState('')
  const [lengthMode, setLengthMode] = useState<LengthMode>('short')
  const [includeTruth, setIncludeTruth] = useState(true)
  const [styleNote, setStyleNote] = useState('')
  const [submitting, setSubmitting] = useState(false)

  const openNovelForReading = useCallback(
    async (nid: string) => {
      setSelectedId(nid)
      setView('read')
      setLoadingContent(true)
      try {
        const res = await api.getNovel(campaignId, nid)
        setActiveNovel(res.novel)
        setActiveContent(res.content)
      } catch (err) {
        onToast(`读取小说失败：${String(err)}`)
      } finally {
        setLoadingContent(false)
      }
    },
    [campaignId, onToast]
  )

  const refreshList = useCallback(
    async (autoOpenId?: string | null) => {
      if (!campaignId) return
      setLoadingList(true)
      try {
        const res = await api.listNovels(campaignId)
        setNovels(res.novels ?? [])
        setCoreNpcs(res.coreNpcs ?? [])
        if (res.coreNpcs?.length && !npcId) {
          setNpcId(res.coreNpcs[0].id)
        }
        if (autoOpenId) {
          await openNovelForReading(autoOpenId)
        } else if (res.novels?.length && !generating && view === 'read' && !selectedId) {
          await openNovelForReading(res.novels[0].id)
        }
      } catch (err) {
        onToast(`获取小说列表失败：${String(err)}`)
      } finally {
        setLoadingList(false)
      }
    },
    [campaignId, generating, npcId, onToast, openNovelForReading, selectedId, view]
  )

  useEffect(() => {
    if (!open) return
    setLoadingList(true)
    void api
      .listNovels(campaignId)
      .then(async (res) => {
        setNovels(res.novels ?? [])
        setCoreNpcs(res.coreNpcs ?? [])
        if (res.coreNpcs?.length) {
          setNpcId((prev) => prev || res.coreNpcs[0].id)
        }
        if (res.generating) {
          setView('create')
        } else if (res.novels?.length) {
          await openNovelForReading(res.novels[0].id)
        } else {
          setView('create')
        }
      })
      .catch((err) => onToast(`加载结团小说失败：${String(err)}`))
      .finally(() => setLoadingList(false))
  }, [open, campaignId, onToast, openNovelForReading])

  useEffect(() => {
    if (open && lastReadyNovelId) {
      void refreshList(lastReadyNovelId)
    }
  }, [open, lastReadyNovelId, refreshList])

  if (!open) return null

  const canSubmit =
    !generating &&
    !submitting &&
    (povMode !== 'npc' || Boolean(npcId)) &&
    (povMode !== 'custom' || Boolean(customPov.trim()))

  const handleGenerate = async () => {
    if (!canSubmit) return
    setSubmitting(true)
    try {
      await api.generateNovel(campaignId, {
        povMode,
        npcId: povMode === 'npc' ? npcId : '',
        customPov: povMode === 'custom' ? customPov.trim() : '',
        lengthMode,
        includeTruth,
        styleNote: styleNote.trim(),
      })
      onStartGenerating()
    } catch (err) {
      onToast(`启动小说生成失败：${String(err)}`)
    } finally {
      setSubmitting(false)
    }
  }

  const handleCopy = async () => {
    if (!activeContent) return
    try {
      await navigator.clipboard.writeText(activeContent)
      setCopied(true)
      window.setTimeout(() => setCopied(false), 1800)
    } catch {
      onToast('复制失败，请手动选中复制或打开本地文件')
    }
  }

  const handleOpenLocal = async () => {
    if (!activeNovel) return
    try {
      await api.openBrightFile(campaignId, activeNovel.relativePath)
    } catch (err) {
      onToast(`打开本地文件失败：${String(err)}`)
    }
  }

  const handleDelete = async (nid: string) => {
    try {
      await api.deleteNovel(campaignId, nid)
      const next = novels.filter((n) => n.id !== nid)
      setNovels(next)
      if (selectedId === nid) {
        if (next.length > 0) {
          void openNovelForReading(next[0].id)
        } else {
          setSelectedId(null)
          setActiveNovel(null)
          setActiveContent('')
          setView('create')
        }
      }
      onToast('已删除该版结团小说')
    } catch (err) {
      onToast(`删除失败：${String(err)}`)
    }
  }

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal-card novel-modal animate-entry" onClick={(e) => e.stopPropagation()}>
        <div className="modal-head">
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <Feather size={16} style={{ color: 'var(--warn)' }} />
            <h2 style={{ margin: 0, fontSize: 15 }}>结团小说 · {campaignTitle}</h2>
          </div>
          <button className="icon-btn" onClick={onClose} title="关闭">
            <X size={16} />
          </button>
        </div>

        <div className="novel-modal-body">
          {/* Left edition shelf */}
          <aside className="novel-shelf">
            <button
              type="button"
              className={`novel-new-btn ${view === 'create' ? 'active' : ''}`}
              onClick={() => setView('create')}
            >
              <Plus size={14} />
              <span>{generating ? '查看生成进度' : '创作新视角版本'}</span>
            </button>

            <div className="novel-shelf-label">已生成版本（{novels.length}）</div>

            {loadingList && novels.length === 0 ? (
              <div className="novel-shelf-empty">正在读取书架…</div>
            ) : novels.length === 0 ? (
              <div className="novel-shelf-empty">
                尚未生成小说。可自选视角将本局跑团实录与幕后真相一键改编成文。
              </div>
            ) : (
              <div className="novel-shelf-list">
                {novels.map((n) => (
                  <div
                    key={n.id}
                    className={`novel-shelf-item ${view === 'read' && selectedId === n.id ? 'active' : ''}`}
                    onClick={() => void openNovelForReading(n.id)}
                  >
                    <div className="novel-shelf-title">{n.title}</div>
                    <div className="novel-shelf-meta">
                      <span>{n.povLabel}</span>
                    </div>
                    <div className="novel-shelf-foot tabular">
                      <span>
                        {n.wordCount.toLocaleString()} 字 ·{' '}
                        {n.lengthMode === 'chapters' ? `${n.chapterCount} 章` : '短篇'}
                      </span>
                      <button
                        type="button"
                        className="novel-del-btn"
                        title="删除此版本"
                        onClick={(e) => {
                          e.stopPropagation()
                          void handleDelete(n.id)
                        }}
                      >
                        <Trash2 size={12} />
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </aside>

          {/* Main pane: Generator OR Editorial Reader */}
          <section className="novel-main">
            {view === 'create' ? (
              <div className="novel-creator">
                {generating ? (
                  <div className="novel-progress-box">
                    <Loader2 size={24} className="spin" style={{ color: 'var(--warn)' }} />
                    <h3>正在执笔改编中…</h3>
                    <p>{progress?.message || '正在阅读本局跑团实录、真相档案与人物暗线…'}</p>
                    {progress && progress.totalChapters > 1 && (
                      <div className="novel-progress-bar">
                        <div
                          className="novel-progress-fill"
                          style={{
                            width: `${Math.min(
                              100,
                              Math.round((progress.currentChapter / progress.totalChapters) * 100)
                            )}%`,
                          }}
                        />
                      </div>
                    )}
                    <span className="novel-progress-hint">
                      使用独立一次性创作会话，你可以关闭此窗口，生成完毕会自动提示。
                    </span>
                  </div>
                ) : (
                  <>
                    <div className="novel-section">
                      <label className="novel-label">1. 选择叙事视角（可多次按不同视角生成）</label>
                      <div className="novel-pov-grid">
                        {POV_CARDS.map((card) => (
                          <button
                            key={card.value}
                            type="button"
                            className={`novel-pov-card ${povMode === card.value ? 'active' : ''}`}
                            onClick={() => setPovMode(card.value)}
                          >
                            <strong>{card.label}</strong>
                            <span>{card.desc}</span>
                          </button>
                        ))}
                      </div>

                      {povMode === 'npc' && (
                        <div className="novel-sub-field">
                          <label>选择核心人物</label>
                          {coreNpcs.length > 0 ? (
                            <select
                              value={npcId}
                              onChange={(e) => setNpcId(e.target.value)}
                              className="novel-select"
                            >
                              {coreNpcs.map((n) => (
                                <option key={n.id} value={n.id}>
                                  {n.name}（{n.role}）
                                </option>
                              ))}
                            </select>
                          ) : (
                            <span className="novel-hint">本局未登记独立核心 NPC，请选择其他视角。</span>
                          )}
                        </div>
                      )}

                      {povMode === 'custom' && (
                        <div className="novel-sub-field">
                          <label>自定义视角与叙事形式</label>
                          <input
                            type="text"
                            className="novel-input"
                            value={customPov}
                            onChange={(e) => setCustomPov(e.target.value)}
                            placeholder="例如：以事后整理的警署卷宗与私人书信交替呈现 / 旁观马车夫的回忆视角"
                          />
                        </div>
                      )}
                    </div>

                    <div className="novel-section">
                      <label className="novel-label">2. 篇幅结构</label>
                      <div className="novel-length-row">
                        <button
                          type="button"
                          className={`scope-option ${lengthMode === 'short' ? 'active' : ''}`}
                          onClick={() => setLengthMode('short')}
                        >
                          <strong>短篇凝练版</strong>
                          <span>约 4,000–6,500 字 · 一气呵成、速度更快</span>
                        </button>
                        <button
                          type="button"
                          className={`scope-option ${lengthMode === 'chapters' ? 'active' : ''}`}
                          onClick={() => setLengthMode('chapters')}
                        >
                          <strong>分章中篇版</strong>
                          <span>按本局分幕逐章精写（3–6 章）· 保留更多细节</span>
                        </button>
                      </div>
                    </div>

                    <div className="novel-section">
                      <label className="novel-checkbox">
                        <input
                          type="checkbox"
                          checked={includeTruth}
                          onChange={(e) => setIncludeTruth(e.target.checked)}
                        />
                        <div>
                          <strong>参考幕后真相档案与核心人物暗线记忆</strong>
                          <span>
                            勾选后，AI 会结合真实幕后脉络与各 NPC 内心独白自然埋设伏笔；取消则严格停留在调查员所见边界内留白。
                          </span>
                        </div>
                      </label>
                    </div>

                    <div className="novel-section">
                      <label className="novel-label">3. 可选文风 / 侧重补充</label>
                      <input
                        type="text"
                        className="novel-input"
                        value={styleNote}
                        onChange={(e) => setStyleNote(e.target.value)}
                        placeholder="留空则自动沿用本局时代语感（可填如：冷峻悬疑、重点刻画某段实验/对峙名场面）"
                      />
                    </div>

                    <div className="novel-creator-foot">
                      <button
                        type="button"
                        className="btn-primary novel-submit-btn"
                        disabled={!canSubmit}
                        onClick={() => void handleGenerate()}
                      >
                        <Feather size={14} />
                        <span>{submitting ? '正在启动…' : '一键生成结团小说'}</span>
                      </button>
                    </div>
                  </>
                )}
              </div>
            ) : (
              <div className="novel-reader-wrap">
                {activeNovel && (
                  <div className="novel-reader-bar">
                    <div className="novel-reader-info">
                      <BookOpen size={14} style={{ color: 'var(--warn)' }} />
                      <span>{activeNovel.povLabel}</span>
                      <span className="tabular">· {activeNovel.wordCount.toLocaleString()} 字</span>
                      <span>· {activeNovel.includeTruth ? '含幕后真相底色' : '纯调查员视角留白'}</span>
                    </div>
                    <div className="novel-reader-actions">
                      <button type="button" className="ghost-top-btn" onClick={() => void handleCopy()}>
                        {copied ? <Check size={13} /> : <Copy size={13} />}
                        <span>{copied ? '已复制' : '复制全文'}</span>
                      </button>
                      <button type="button" className="ghost-top-btn" onClick={() => void handleOpenLocal()}>
                        <ExternalLink size={13} />
                        <span>打开 .md</span>
                      </button>
                    </div>
                  </div>
                )}

                <div className="novel-reader-scroll">
                  {loadingContent ? (
                    <div className="novel-progress-box">
                      <Loader2 size={20} className="spin" />
                      <p>正在加载正文…</p>
                    </div>
                  ) : (
                    <article className="novel-prose">
                      <MarkdownContent content={activeContent} />
                    </article>
                  )}
                </div>
              </div>
            )}
          </section>
        </div>
      </div>
    </div>
  )
}
