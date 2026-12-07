import { useEffect, useRef, useState } from 'react'
import {
  CheckCircle2,
  Circle,
  Loader2,
  ExternalLink,
  Upload,
  RefreshCw,
  X,
  AlertTriangle,
} from 'lucide-react'
import type { PrequelDownloadPrompt } from '../services/api'

interface PrequelLoaderProps {
  useRealEventSearch: boolean
  preference: string
  liveMode: boolean
  onDemoFinished: () => void
  downloadPrompt?: PrequelDownloadPrompt | null
  downloadError?: string
  onReopenDownload?: () => void
  onOpenExternalBrowser?: () => void
  onManualUpload?: (file: File) => void
  onRerollDownload?: () => void
  onCancelDownload?: () => void
}

const STEPS_WITH_WEB = [
  '核对历史档案 history.txt，避开过往时空与冲突结构…',
  '联网检索具体年代与地方真实切面，锚定时代细节与通讯条件…',
  '独立构思核心角色人格与利益执念，分配隔离视野子智能体…',
  '静默推演前传暗流与多方碰撞（无剧透加密归档）…',
  '整理无剧透开局简报与标准 CoC 7e 车卡表…',
]

const STEPS_LOCAL = [
  '核对历史档案 history.txt，避开过往时空与冲突结构…',
  '构思独特时代切面与严密异常法则底座…',
  '独立构思核心角色人格与利益执念，分配隔离视野子智能体…',
  '静默推演前传暗流与多方碰撞（无剧透加密归档）…',
  '整理无剧透开局简报与标准 CoC 7e 车卡表…',
]

export function PrequelLoader({
  useRealEventSearch,
  preference,
  liveMode,
  onDemoFinished,
  downloadPrompt,
  downloadError,
  onReopenDownload,
  onOpenExternalBrowser,
  onManualUpload,
  onRerollDownload,
  onCancelDownload,
}: PrequelLoaderProps) {
  const steps = useRealEventSearch ? STEPS_WITH_WEB : STEPS_LOCAL
  const [currentIdx, setCurrentIdx] = useState(0)
  const [progress, setProgress] = useState(12)
  const manualFileRef = useRef<HTMLInputElement>(null)

  useEffect(() => {
    if (downloadPrompt) return
    const stepIntervalMs = liveMode ? 6500 : 900
    const timers: number[] = []
    steps.forEach((_, idx) => {
      const t = window.setTimeout(() => {
        setCurrentIdx(idx)
        setProgress(Math.min(92, Math.round(((idx + 1) / steps.length) * 90)))
      }, idx * stepIntervalMs)
      timers.push(t)
    })

    if (!liveMode) {
      const finishTimer = window.setTimeout(() => {
        setProgress(100)
        window.setTimeout(onDemoFinished, 360)
      }, steps.length * stepIntervalMs + 320)
      timers.push(finishTimer)
    }

    return () => timers.forEach((t) => window.clearTimeout(t))
  }, [steps.length, liveMode, onDemoFinished, downloadPrompt])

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
              <span>正在监听下载完成事件，获取到文件后立即续接前传演化…</span>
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
        ) : (
          <>
            <div>
              <div className="modal-kicker">WORLD EVOLUTION · 前传静默演化中</div>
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
                  : '演化完成后 KP 将先发出无剧透背景简报并指导车卡'}
              </p>
            </div>

            <div className="prequel-progress-track">
              <div className="prequel-progress-fill" style={{ width: `${progress}%` }} />
            </div>

            <div className="prequel-steps">
              {steps.map((text, idx) => {
                const done = idx < currentIdx || progress === 100
                const active = idx === currentIdx && progress < 100
                return (
                  <div
                    key={text}
                    className={`prequel-step ${done ? 'done' : active ? 'active' : ''}`}
                  >
                    {done ? (
                      <CheckCircle2 size={15} />
                    ) : active ? (
                      <Loader2 size={15} className="spin" />
                    ) : (
                      <Circle size={15} />
                    )}
                    <span>{text}</span>
                  </div>
                )
              })}
            </div>
          </>
        )}
      </div>
    </div>
  )
}
