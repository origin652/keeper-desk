import { useState } from 'react'
import { Sparkles, X } from 'lucide-react'

export const WELCOME_NOTICE_STORAGE_KEY = 'keeper-desk-welcome-notice-dismissed-v1'

export function shouldShowWelcomeNotice(): boolean {
  if (typeof window === 'undefined') return false
  try {
    return window.localStorage.getItem(WELCOME_NOTICE_STORAGE_KEY) !== '1'
  } catch {
    return false
  }
}

interface WelcomeNoticeModalProps {
  open: boolean
  onClose: () => void
}

export function WelcomeNoticeModal({ open, onClose }: WelcomeNoticeModalProps) {
  const [dontShowAgain, setDontShowAgain] = useState(false)

  if (!open) return null

  const handleDismiss = () => {
    if (dontShowAgain) {
      try {
        window.localStorage.setItem(WELCOME_NOTICE_STORAGE_KEY, '1')
      } catch {
        // ignore storage errors
      }
    }
    onClose()
  }

  return (
    <div className="modal-backdrop" onClick={handleDismiss}>
      <div
        className="modal-card animate-entry"
        style={{ maxWidth: 520 }}
        onClick={(e) => e.stopPropagation()}
        role="dialog"
        aria-modal="true"
        aria-label="使用须知与注意事项"
      >
        <div className="modal-header">
          <div>
            <div className="modal-kicker">WELCOME · 使用须知</div>
            <h2 className="modal-title" style={{ display: 'inline-flex', alignItems: 'center', gap: 7 }}>
              <Sparkles size={16} style={{ color: 'var(--accent)' }} />
              开团前注意事项
            </h2>
          </div>
          <button type="button" className="icon-btn" onClick={handleDismiss} title="关闭">
            <X size={16} />
          </button>
        </div>

        <div className="modal-body" style={{ gap: 12 }}>
          <div
            style={{
              padding: '11px 13px',
              borderRadius: 'var(--radius-sm)',
              background: 'color-mix(in srgb, var(--accent) 10%, var(--bg-canvas))',
              border: '1px solid color-mix(in srgb, var(--accent) 32%, var(--border-subtle))',
              fontSize: 13,
              lineHeight: 1.65,
              color: 'var(--text-primary)',
            }}
          >
            <strong>
              强烈推荐使用官方 ACP 或自定义 API 连接 Gemini 系列模型；其他模型经实测在多角色独立演进、长程上下文与守秘人叙事上的效果不佳。
            </strong>
          </div>

          <ul
            style={{
              margin: 0,
              paddingLeft: 18,
              display: 'flex',
              flexDirection: 'column',
              gap: 8,
              fontSize: 12.5,
              lineHeight: 1.65,
              color: 'var(--text-secondary)',
            }}
          >
            <li>
              <strong style={{ color: 'var(--text-primary)' }}>车卡与开演</strong>
              ：新团前传静默演化完成后会进入车卡引导，你可以自由车新卡或关联老存档角色卡，确认无误后再让 KP 正式开启第一幕。
            </li>
            <li>
              <strong style={{ color: 'var(--text-primary)' }}>场外沟通（OOC）</strong>
              ：需要暂停剧情、纠偏或补发资料时，用括号包裹整句话发送（例如{' '}
              <code>（kp先暂停一下，核对一下物品）</code>），系统会自动跳过在场 NPC 抢话。
            </li>
            <li>
              <strong style={{ color: 'var(--text-primary)' }}>多端续玩与隐私</strong>
              ：所有存档、角色卡与同步密钥仅存于你自己的设备或自托管云端；桌面端也可点击左下角「模型引擎 → 远端主机」直连 Linux 无头内核，与手机共享同一活跃会话。
            </li>
          </ul>

          <div
            style={{
              borderTop: '1px solid var(--border-subtle)',
              paddingTop: 12,
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'space-between',
              gap: 12,
              flexWrap: 'wrap',
            }}
          >
            <label
              className="sync-toggle-row"
              style={{ margin: 0, cursor: 'pointer', userSelect: 'none' }}
            >
              <input
                type="checkbox"
                checked={dontShowAgain}
                onChange={(e) => setDontShowAgain(e.target.checked)}
              />
              <span>不再显示此提示</span>
            </label>
            <button type="button" className="btn-primary btn-sm" onClick={handleDismiss}>
              我知道了
            </button>
          </div>
        </div>
      </div>
    </div>
  )
}
