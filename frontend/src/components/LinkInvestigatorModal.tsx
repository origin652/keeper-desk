import { useEffect, useRef, useState } from 'react'
import { FileSpreadsheet, Link2, Loader2, Upload, X } from 'lucide-react'
import { api, type ExistingInvestigatorOption } from '../services/api'

interface LinkInvestigatorModalProps {
  open: boolean
  campaignId: string
  campaignTitle: string
  campaignEra: string
  busy: boolean
  onClose: () => void
  onLinked: (sourceCampaignId: string, invName: string) => Promise<void>
  onUploadExcel: (file: File) => void
  onToast: (msg: string) => void
}

function statusBadgeLabel(status: string, shelved: boolean): { text: string; tone: string } {
  if (status === 'archived') return { text: '已结团老卡', tone: 'archived' }
  if (shelved) return { text: '已封存', tone: 'muted' }
  if (status === 'chargen') return { text: '车卡中', tone: 'muted' }
  return { text: '进行中', tone: 'active' }
}

export function LinkInvestigatorModal({
  open,
  campaignId,
  campaignTitle,
  campaignEra,
  busy,
  onClose,
  onLinked,
  onUploadExcel,
  onToast,
}: LinkInvestigatorModalProps) {
  const [loading, setLoading] = useState(false)
  const [items, setItems] = useState<ExistingInvestigatorOption[]>([])
  const [selectedId, setSelectedId] = useState<string>('')
  const [submitting, setSubmitting] = useState(false)
  const uploadRef = useRef<HTMLInputElement>(null)

  useEffect(() => {
    if (!open) return
    setLoading(true)
    void api
      .listExistingInvestigators(campaignId)
      .then((res) => {
        const list = res.investigators ?? []
        setItems(list)
        setSelectedId((prev) => (list.some((x) => x.campaignId === prev) ? prev : list[0]?.campaignId ?? ''))
      })
      .catch((err) => onToast(`读取已有车卡失败：${String(err)}`))
      .finally(() => setLoading(false))
  }, [open, campaignId, onToast])

  if (!open) return null

  const selected = items.find((x) => x.campaignId === selectedId) || null

  const handleConfirmLink = async () => {
    if (!selected || submitting || busy) return
    setSubmitting(true)
    try {
      await onLinked(selected.campaignId, selected.name)
      onClose()
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div
        className="modal-card modal-card-wide animate-entry"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="modal-header">
          <div>
            <div className="modal-kicker">关联已有调查员车卡 (.xlsx)</div>
            <h2 className="modal-title" style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
              <Link2 size={15} style={{ color: 'var(--accent)' }} />
              为《{campaignTitle}》选用已有车卡
            </h2>
          </div>
          <button className="icon-btn" onClick={onClose} title="关闭">
            <X size={16} />
          </button>
        </div>

        <div className="modal-body">
          <div className="link-inv-note">
            本局舞台：<strong>{campaignEra || '待定'}</strong>。关联后仅复制对应存档的{' '}
            <code>.xlsx</code> 到本局目录（绝不改动原存档），并交由守秘人先审阅年代、身份、装备与数值是否适合本局。
          </div>

          {loading ? (
            <div className="link-inv-empty">
              <Loader2 size={16} className="spin" />
              <span>正在检索本机已有调查员车卡…</span>
            </div>
          ) : items.length === 0 ? (
            <div className="link-inv-empty">
              <span>本机其他存档中暂未找到已成型的调查员 .xlsx 车卡。</span>
            </div>
          ) : (
            <div className="link-inv-list">
              {items.map((item) => {
                const badge = statusBadgeLabel(item.campaignStatus, item.shelved)
                const active = item.campaignId === selectedId
                return (
                  <button
                    key={item.campaignId}
                    type="button"
                    className={`link-inv-card ${active ? 'active' : ''}`}
                    onClick={() => setSelectedId(item.campaignId)}
                  >
                    <div className="link-inv-card-top">
                      <div className="link-inv-name-row">
                        <strong>{item.name}</strong>
                        {item.occupation && <span className="link-inv-occ">{item.occupation}</span>}
                        {item.age != null && <span className="link-inv-age">{item.age}岁</span>}
                      </div>
                      <span className={`link-inv-badge ${badge.tone}`}>{badge.text}</span>
                    </div>
                    <div className="link-inv-meta">
                      <span>来自《{item.campaignTitle}》</span>
                      {item.campaignEra && <span>· {item.campaignEra}</span>}
                    </div>
                    <div className="link-inv-stats tabular">
                      <span>
                        <FileSpreadsheet size={11} style={{ verticalAlign: '-1px', marginRight: 3 }} />
                        {item.excelFileName}
                      </span>
                      {item.hp != null && (
                        <span>
                          HP {item.hp}/{item.hpMax ?? item.hp}
                        </span>
                      )}
                      {item.san != null && <span>SAN {item.san}</span>}
                      <span>神话 {item.mythos}%</span>
                    </div>
                  </button>
                )
              })}
            </div>
          )}

          <input
            ref={uploadRef}
            type="file"
            accept=".xlsx"
            style={{ display: 'none' }}
            onChange={(e) => {
              const f = e.target.files?.[0]
              if (f) {
                onUploadExcel(f)
                onClose()
              }
              e.target.value = ''
            }}
          />

          <div className="modal-actions-row" style={{ justifyContent: 'space-between', marginTop: 4 }}>
            <button
              type="button"
              className="btn-secondary"
              disabled={submitting || busy}
              onClick={() => uploadRef.current?.click()}
            >
              <Upload size={13} />
              从电脑上传外部 .xlsx
            </button>
            <div style={{ display: 'flex', gap: 8 }}>
              <button type="button" className="btn-ghost" onClick={onClose}>
                取消
              </button>
              <button
                type="button"
                className="btn-primary"
                disabled={!selected || submitting || busy}
                onClick={() => void handleConfirmLink()}
              >
                {submitting ? '正在提交审阅…' : '关联并交由 KP 审阅'}
              </button>
            </div>
          </div>
        </div>
      </div>
    </div>
  )
}
