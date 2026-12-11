import { useEffect, useRef, useState } from 'react'
import {
  CheckCircle2,
  Loader2,
  ExternalLink,
  Upload,
  RefreshCw,
  X,
  AlertTriangle,
  Play,
  Trash2,
  Clock,
  Activity,
} from 'lucide-react'
import type { PrequelDownloadPrompt, PrequelStatusSnapshot } from '../services/api'

interface PrequelLoaderProps {
  useRealEventSearch: boolean
  preference: string
  liveMode: boolean
  prequelStatus?: PrequelStatusSnapshot | null
  onDemoFinished: () => void
  onResumePrequel?: () => void
  onDiscardPrequel?: () => void
  resuming?: boolean
  discarding?: boolean
  downloadPrompt?: PrequelDownloadPrompt | null
  downloadError?: string
  downloadStatusText?: string
  onReopenDownload?: () => void
  onOpenExternalBrowser?: () => void
  onManualUpload?: (file: File) => void
  onRerollDownload?: () => void
  onCancelDownload?: () => void
}

const DEMO_STEPS = [
  '正在翻阅历史跑团记录，避开过往时空与冲突骨架…',
  '正在构思时代切面与严密异常法则底座…',
  '正在塑造核心人物档案与独立人格…',
  '正在整理无剧透开局简报与标准车卡表…',
]

function formatElapsed(seconds: number): string {
  const s = Math.max(0, Math.floor(seconds))
  const mm = String(Math.floor(s / 60)).padStart(2, '0')
  const ss = String(s % 60).padStart(2, '0')
  return `${mm}:${ss}`
}

export function PrequelLoader({
  preference,
  liveMode,
  prequelStatus,
  onDemoFinished,
  onResumePrequel,
  onDiscardPrequel,
  resuming = false,
  discarding = false,
  downloadPrompt,
  downloadError,
  downloadStatusText,
  onReopenDownload,
  onOpenExternalBrowser,
  onManualUpload,
  onRerollDownload,
  onCancelDownload,
}: PrequelLoaderProps) {
  const manualFileRef = useRef<HTMLInputElement>(null)
  const fallbackStartRef = useRef<number>(Date.now() / 1000)
  const [elapsedSec, setElapsedSec] = useState(0)
  const [demoIdx, setDemoIdx] = useState(0)

  const isPaused = liveMode && prequelStatus?.status === 'paused'
  const startedAtSec =
    liveMode && prequelStatus?.startedAt && prequelStatus.startedAt > 0
      ? prequelStatus.startedAt
      : fallbackStartRef.current

  useEffect(() => {
    if (downloadPrompt || isPaused) return
    const tick = () => {
      setElapsedSec(Math.max(0, Math.floor(Date.now() / 1000 - startedAtSec)))
    }
    tick()
    const id = window.setInterval(tick, 1000)
    return () => window.clearInterval(id)
  }, [startedAtSec, downloadPrompt, isPaused])

  // Offline demo mode fallback sequence (no fake % bar)
  useEffect(() => {
    if (liveMode || downloadPrompt) return
    const timers: number[] = []
    DEMO_STEPS.forEach((_, idx) => {
      timers.push(window.setTimeout(() => setDemoIdx(idx), idx * 750))
    })
    timers.push(window.setTimeout(onDemoFinished, DEMO_STEPS.length * 750 + 350))
    return () => timers.forEach((t) => window.clearTimeout(t))
  }, [liveMode, downloadPrompt, onDemoFinished])

  const liveSteps = liveMode
    ? prequelStatus?.recentSteps ?? []
    : DEMO_STEPS.slice(0, demoIdx + 1).map((text) => ({ time: '', text }))
  const currentAction = liveMode
    ? prequelStatus?.currentAction || '守秘人正在启动前传推演环境…'
    : DEMO_STEPS[Math.min(demoIdx, DEMO_STEPS.length - 1)]

  const npcCount = prequelStatus?.npcCount ?? 0
  const npcTurnCount = prequelStatus?.npcTurnCount ?? 0
  const hasMemo = Boolean(prequelStatus?.hasMemo)
  const hasTruth = Boolean(prequelStatus?.hasTruth)
  const hasAnySavedProgress = npcCount > 0 || npcTurnCount > 0 || hasMemo || hasTruth

  return (
    <div className="prequel-overlay animate-entry">
      <div className="prequel-card">
        {downloadPrompt ? (
          <div className="prequel-download-box">
            <div className="modal-kicker">CNMODS · 等待获取 CoC 模组文件</div>
            <h2
              style={{
                margin: '6px 0 4px',
                fontFamily: 'var(--font-serif)',
                fontSize: 19,
                fontWeight: 600,
              }}
            >
              《{downloadPrompt.title}》
              {downloadPrompt.article ? (
                <span style={{ fontSize: 13, fontWeight: 400, color: 'var(--text-muted)' }}>
                  {' '}
                  · {downloadPrompt.article}
                </span>
              ) : null}
            </h2>
            <p className="prequel-download-desc">
              该魔都模组托管于外部网盘，系统已自动弹出下载网页。请在弹窗内点击下载——
              <strong>监测到下载完成后将自动关闭弹窗、解压并解析文档</strong>
              （支持 ZIP / RAR / 7Z / PDF / DOCX / DOC / XLSX / PPTX / MD / TXT），无需手工操作。
            </p>

            <div className="prequel-download-status">
              <Loader2 size={14} className="spin" />
              <span>
                {downloadStatusText || '正在监听下载完成事件，获取到文件后立即续接前传演化…'}
              </span>
            </div>

            {downloadError && (
              <div className="prequel-download-error">
                <AlertTriangle size={14} style={{ flexShrink: 0, marginTop: 1 }} />
                <span>{downloadError}</span>
              </div>
            )}

            <input
              ref={manualFileRef}
              type="file"
              accept=".zip,.rar,.7z,.tar,.gz,.tgz,.pdf,.docx,.doc,.xlsx,.pptx,.md,.txt,.html,.htm,.rtf,.csv"
              style={{ display: 'none' }}
              onChange={(e) => {
                const f = e.target.files?.[0]
                if (f && onManualUpload) onManualUpload(f)
                if (manualFileRef.current) manualFileRef.current.value = ''
              }}
            />

            <div className="prequel-download-actions">
              <button type="button" className="btn-primary" onClick={onReopenDownload}>
                <ExternalLink size={14} />
                <span>重新打开下载窗</span>
              </button>
              {onOpenExternalBrowser && (
                <button type="button" className="btn-ghost" onClick={onOpenExternalBrowser}>
                  <ExternalLink size={14} />
                  <span>默认浏览器打开</span>
                </button>
              )}
              <button
                type="button"
                className="btn-ghost"
                onClick={() => manualFileRef.current?.click()}
              >
                <Upload size={14} />
                <span>手动选择已下载文件</span>
              </button>
              {downloadPrompt.allowReroll && (
                <button type="button" className="btn-ghost" onClick={onRerollDownload}>
                  <RefreshCw size={14} />
                  <span>换一篇重抽</span>
                </button>
              )}
              <button type="button" className="btn-ghost" onClick={onCancelDownload}>
                <X size={14} />
                <span>取消并删除</span>
              </button>
            </div>
          </div>
        ) : isPaused ? (
          <div className="prequel-paused-box">
            <div>
              <div className="modal-kicker" style={{ color: 'var(--danger)' }}>
                WORLD EVOLUTION · 演化已暂停
              </div>
              <h2
                style={{
                  margin: '6px 0 4px',
                  fontFamily: 'var(--font-serif)',
                  fontSize: 20,
                  fontWeight: 600,
                }}
              >
                前传演化中断，已保留当前进度
              </h2>
              <p style={{ margin: 0, fontSize: 12.5, color: 'var(--text-muted)' }}>
                你可以直接尝试从断点继续演化，或删除本局重新开启。
              </p>
            </div>

            <div className="prequel-download-error">
              <AlertTriangle size={15} style={{ flexShrink: 0, marginTop: 1 }} />
              <span>
                {prequelStatus?.error || '前传演化此前意外中断。'}
                {prequelStatus?.failedAt ? `（中断于 ${prequelStatus.failedAt}）` : ''}
              </span>
            </div>

            <div className="prequel-stats-row">
              {hasAnySavedProgress ? (
                <>
                  {npcCount > 0 && <span className="prequel-stat-pill">已塑造核心人物：{npcCount} 位</span>}
                  {npcTurnCount > 0 && (
                    <span className="prequel-stat-pill">已推演前传互动：{npcTurnCount} 轮</span>
                  )}
                  {hasMemo && hasTruth && (
                    <span className="prequel-stat-pill done">暗仓真相档案已落盘（续接将直接写简报）</span>
                  )}
                </>
              ) : (
                <span className="prequel-stat-pill">尚未落盘阶段性档案，点击继续将重新推演</span>
              )}
            </div>

            <div className="prequel-download-actions">
              {onResumePrequel && (
                <button
                  type="button"
                  className="btn-primary"
                  disabled={resuming || discarding}
                  onClick={onResumePrequel}
                >
                  {resuming ? <Loader2 size={14} className="spin" /> : <Play size={14} />}
                  <span>{hasAnySavedProgress ? '尝试继续演化' : '重新尝试演化'}</span>
                </button>
              )}
              {onDiscardPrequel && (
                <button
                  type="button"
                  className="btn-ghost"
                  disabled={resuming || discarding}
                  onClick={onDiscardPrequel}
                  style={{ color: 'var(--danger)' }}
                >
                  {discarding ? <Loader2 size={14} className="spin" /> : <Trash2 size={14} />}
                  <span>删除此团</span>
                </button>
              )}
            </div>
          </div>
        ) : (
          <>
            <div>
              <div className="prequel-header-meta">
                <span className="modal-kicker">WORLD EVOLUTION · 前传静默演化中</span>
                <span className="prequel-elapsed">
                  <Clock size={12} />
                  <span>已耗时 {formatElapsed(elapsedSec)}</span>
                </span>
              </div>
              <h2
                style={{
                  margin: '6px 0 4px',
                  fontFamily: 'var(--font-serif)',
                  fontSize: 20,
                  fontWeight: 600,
                }}
              >
                正在生成世界背景与前传脉络…
              </h2>
              <p style={{ margin: 0, fontSize: 12.5, color: 'var(--text-muted)' }}>
                {preference
                  ? `方向锚点：「${preference}」`
                  : '以下仅展示无剧透实时阶段，演化完成后 KP 将先发出开局简报并指导车卡'}
              </p>
            </div>

            <div className="prequel-live-now">
              <Loader2 size={16} className="spin" style={{ color: 'var(--accent)', flexShrink: 0 }} />
              <span>{currentAction}</span>
            </div>

            {hasAnySavedProgress && (
              <div className="prequel-stats-row">
                {npcCount > 0 && <span className="prequel-stat-pill">核心人物：{npcCount} 位</span>}
                {npcTurnCount > 0 && <span className="prequel-stat-pill">前传互动：{npcTurnCount} 轮</span>}
                {hasMemo && hasTruth && <span className="prequel-stat-pill done">暗仓档案已归档</span>}
              </div>
            )}

            {liveSteps.length > 0 && (
              <div className="prequel-live-log">
                <div className="prequel-live-log-title">
                  <Activity size={12} />
                  <span>实时无剧透工作轨迹</span>
                </div>
                <div className="prequel-steps">
                  {liveSteps.map((step, idx) => {
                    const isLatest = idx === liveSteps.length - 1
                    return (
                      <div
                        key={`${step.time}-${step.text}-${idx}`}
                        className={`prequel-step ${isLatest ? 'active' : 'done'}`}
                      >
                        {isLatest ? (
                          <Loader2 size={14} className="spin" style={{ flexShrink: 0 }} />
                        ) : (
                          <CheckCircle2 size={14} style={{ flexShrink: 0 }} />
                        )}
                        <span className="prequel-step-text">{step.text}</span>
                        {step.time && <span className="prequel-step-time">{step.time}</span>}
                      </div>
                    )
                  })}
                </div>
              </div>
            )}

            {liveMode && onDiscardPrequel && (
              <div className="prequel-footer-actions">
                <button
                  type="button"
                  className="btn-ghost btn-sm"
                  disabled={discarding}
                  onClick={onDiscardPrequel}
                >
                  {discarding ? <Loader2 size={13} className="spin" /> : <X size={13} />}
                  <span>取消并删除此团</span>
                </button>
              </div>
            )}
          </>
        )}
      </div>
    </div>
  )
}
