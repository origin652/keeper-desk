import { useRef, useState } from 'react'
import {
  X,
  Upload,
  Lock,
  Trash2,
  ShieldCheck,
  ShieldAlert,
  BookOpen,
  Globe,
  GraduationCap,
  Layers,
  Loader2,
} from 'lucide-react'
import { api } from '../services/api'
import type { RulesetManifest } from '../types/trpg'

interface RulesetManagerModalProps {
  open: boolean
  rulesets: RulesetManifest[]
  onClose: () => void
  onRulesetsChanged: (next: RulesetManifest[]) => void
  onToast: (msg: string) => void
}

export function RulesetManagerModal({
  open,
  rulesets,
  onClose,
  onRulesetsChanged,
  onToast,
}: RulesetManagerModalProps) {
  const fileRef = useRef<HTMLInputElement>(null)
  const [busyId, setBusyId] = useState<string | null>(null)
  const [importing, setImporting] = useState(false)

  if (!open) return null

  const handleImport = async (file: File) => {
    setImporting(true)
    try {
      const res = await api.importRulesetZip(file)
      onRulesetsChanged(res.rulesets)
      onToast(`已成功导入规则包「${res.ruleset.name}」（v${res.ruleset.version}）`)
    } catch (err) {
      onToast(`导入规则包失败：${String(err)}`)
    } finally {
      setImporting(false)
    }
  }

  const handleConsent = async (rs: RulesetManifest) => {
    setBusyId(rs.id)
    try {
      const res = await api.consentRulesetExternal(rs.id)
      onRulesetsChanged(res.rulesets)
      onToast(`已授权「${rs.name}」访问其声明的外部百科/模组域名`)
    } catch (err) {
      onToast(`授权失败：${String(err)}`)
    } finally {
      setBusyId(null)
    }
  }

  const handleDelete = async (rs: RulesetManifest) => {
    if (rs.builtin || rs.locked) return
    if (!window.confirm(`确定卸载外部规则包「${rs.name}」？已使用该规则包创建的旧存档内置了规则快照，仍可正常继续运行。`)) {
      return
    }
    setBusyId(rs.id)
    try {
      const res = await api.deleteRuleset(rs.id)
      onRulesetsChanged(res.rulesets)
      onToast(`已卸载规则包「${rs.name}」`)
    } catch (err) {
      onToast(`卸载失败：${String(err)}`)
    } finally {
      setBusyId(null)
    }
  }

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal-card ruleset-modal" onClick={(e) => e.stopPropagation()}>
        <div className="modal-header">
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <Layers size={16} />
            <strong>规则包管理 · Ruleset Packs</strong>
          </div>
          <button className="icon-btn" onClick={onClose}>
            <X size={16} />
          </button>
        </div>

        <div className="modal-body ruleset-modal-body">
          <div className="ruleset-intro-banner">
            <div>
              <strong>纯声明式规则扩展架构（JSON + Markdown · 零可执行脚本）</strong>
              <p>
                内置 <code>CoC 7e</code> 为不可删除的主规则基座；可导入第三方或个人自制的 <code>.zip</code> 扩展规则包（支持自带知识库、时代背景、角色卡扩展区块、组件构筑器、自定义模组源与固定教学短团）。
              </p>
            </div>
            <button
              type="button"
              className="btn-primary ruleset-import-btn"
              disabled={importing}
              onClick={() => fileRef.current?.click()}
            >
              {importing ? <Loader2 size={14} className="spin" /> : <Upload size={14} />}
              <span>{importing ? '解析导入中…' : '导入 .zip 规则包'}</span>
            </button>
            <input
              ref={fileRef}
              type="file"
              accept=".zip"
              style={{ display: 'none' }}
              onChange={(e) => {
                const f = e.target.files?.[0]
                if (f) void handleImport(f)
                e.target.value = ''
              }}
            />
          </div>

          <div className="ruleset-list">
            {rulesets.map((rs) => {
              const extDomains = rs.externalDomains ?? []
              const needsConsent = extDomains.length > 0 && !rs.externalConsentGranted
              return (
                <div key={rs.id} className={`ruleset-card ${rs.builtin ? 'builtin' : ''}`}>
                  <div className="ruleset-card-head">
                    <div className="ruleset-card-title-row">
                      <strong>{rs.name}</strong>
                      <span className="ruleset-id-pill">
                        {rs.id} · v{rs.version}
                      </span>
                      {rs.builtin && (
                        <span className="ruleset-lock-pill" title="内置核心主规则，不可删除">
                          <Lock size={11} />
                          内置主规则
                        </span>
                      )}
                      {rs.tutorial?.enabled && (
                        <span className="ruleset-feat-pill">
                          <GraduationCap size={11} />
                          含引导短团
                        </span>
                      )}
                      {rs.hasKnowledgeBase && (
                        <span className="ruleset-feat-pill">
                          <BookOpen size={11} />
                          本地知识库
                        </span>
                      )}
                    </div>

                    {!rs.builtin && !rs.locked && (
                      <button
                        type="button"
                        className="icon-btn"
                        disabled={busyId === rs.id}
                        onClick={() => void handleDelete(rs)}
                        title="卸载此外部规则包"
                      >
                        <Trash2 size={14} />
                      </button>
                    )}
                  </div>

                  {rs.description && <p className="ruleset-card-desc">{rs.description}</p>}

                  <div className="ruleset-card-meta">
                    {rs.author && <span>作者：{rs.author}</span>}
                    {rs.worldgen?.eras && rs.worldgen.eras.length > 0 && (
                      <span>时代预设：{rs.worldgen.eras.length} 个</span>
                    )}
                    {rs.worldgen?.realEventMode === 'adapt_to_setting' && (
                      <span>支持现实奇闻自动转译</span>
                    )}
                    {rs.hasExcelMapping && <span>自定义 .xlsx 车卡映射</span>}
                    {(rs.bundledScenarioCount ?? 0) > 0 && (
                      <span>自带剧本：{rs.bundledScenarioCount} 份</span>
                    )}
                  </div>

                  {extDomains.length > 0 && (
                    <div className={`ruleset-domain-box ${needsConsent ? 'pending' : 'approved'}`}>
                      <div className="ruleset-domain-head">
                        {needsConsent ? (
                          <ShieldAlert size={14} />
                        ) : (
                          <ShieldCheck size={14} />
                        )}
                        <span>
                          {needsConsent
                            ? '此规则包声明访问以下外部百科/模组域名（授权后前传与 KP 方可检索）：'
                            : '已授权访问的外部域名：'}
                        </span>
                      </div>
                      <div className="ruleset-domain-chips">
                        {extDomains.map((d) => (
                          <span key={`${d.kind}-${d.domain}`} className="ruleset-domain-chip">
                            <Globe size={11} />
                            {d.name}（<code>{d.domain}</code>）
                          </span>
                        ))}
                      </div>
                      {needsConsent && (
                        <button
                          type="button"
                          className="btn-secondary ruleset-consent-btn"
                          disabled={busyId === rs.id}
                          onClick={() => void handleConsent(rs)}
                        >
                          同意并启用外部检索
                        </button>
                      )}
                    </div>
                  )}
                </div>
              )
            })}
          </div>
        </div>
      </div>
    </div>
  )
}
