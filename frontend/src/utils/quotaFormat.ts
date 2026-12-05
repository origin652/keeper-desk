import type { AcpQuotaBucket, AcpQuotaGroup, AcpQuotaResponse } from '../services/api'

export function selectQuotaGroup(
  quota: AcpQuotaResponse | null | undefined,
  currentModelId?: string
): AcpQuotaGroup | null {
  if (!quota || !quota.supported || !quota.groups?.length) return null
  if (quota.groups.length === 1) return quota.groups[0]
  const m = (currentModelId || '').toLowerCase()
  if (m) {
    const byModel = quota.groups.find((g) => {
      const hay = `${g.name} ${g.description}`.toLowerCase()
      if (m.includes('claude') && hay.includes('claude')) return true
      if (m.includes('gemini') && hay.includes('gemini')) return true
      if (m.includes('gpt') && hay.includes('gpt')) return true
      return false
    })
    if (byModel) return byModel
  }
  return quota.groups[0]
}

export function quotaTone(percent: number): 'ok' | 'warn' | 'crit' {
  if (percent <= 10) return 'crit'
  if (percent <= 25) return 'warn'
  return 'ok'
}

export function formatResetCountdown(resetIso?: string): string {
  if (!resetIso) return ''
  const ts = Date.parse(resetIso)
  if (Number.isNaN(ts)) return ''
  const diffMin = Math.max(0, Math.round((ts - Date.now()) / 60000))
  const dt = new Date(ts)
  const hh = String(dt.getHours()).padStart(2, '0')
  const mm = String(dt.getMinutes()).padStart(2, '0')
  if (diffMin <= 1) return `即将刷新 (${hh}:${mm})`
  const days = Math.floor(diffMin / (60 * 24))
  const hours = Math.floor((diffMin % (60 * 24)) / 60)
  const mins = diffMin % 60
  if (days > 0) {
    const mon = dt.getMonth() + 1
    const day = dt.getDate()
    return `${days}天${hours > 0 ? `${hours}小时` : ''}后刷新 (${mon}/${day} ${hh}:${mm})`
  }
  if (hours > 0) {
    return `${hours}小时${mins > 0 ? `${mins}分` : ''}后刷新 (${hh}:${mm})`
  }
  return `${mins}分钟后刷新 (${hh}:${mm})`
}

export function formatBucketTooltip(groupName: string, bucket: AcpQuotaBucket): string {
  const title =
    bucket.window === '5h'
      ? '5 小时额度'
      : bucket.window === 'weekly'
        ? '每周额度'
        : bucket.name || bucket.label
  const reset = formatResetCountdown(bucket.resetTime)
  return `${groupName} · ${title}剩余 ${bucket.remainingPercent}%${reset ? ` · ${reset}` : ''}`
}
