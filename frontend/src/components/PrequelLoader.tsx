import { useEffect, useState } from 'react'
import { CheckCircle2, Circle, Loader2 } from 'lucide-react'

interface PrequelLoaderProps {
  useRealEventSearch: boolean
  preference: string
  liveMode: boolean
  onDemoFinished: () => void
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
}: PrequelLoaderProps) {
  const steps = useRealEventSearch ? STEPS_WITH_WEB : STEPS_LOCAL
  const [currentIdx, setCurrentIdx] = useState(0)
  const [progress, setProgress] = useState(12)

  useEffect(() => {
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
  }, [steps.length, liveMode, onDemoFinished])

  return (
    <div className="prequel-overlay animate-entry">
      <div className="prequel-card">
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
      </div>
    </div>
  )
}
