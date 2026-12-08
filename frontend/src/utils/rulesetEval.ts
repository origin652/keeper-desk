import type { InvestigatorSheet, RulesetRollModifier } from '../types/trpg'

function getSkillVal(sheet: InvestigatorSheet, name: string): number {
  const sk = (sheet.skills ?? []).find((s) => s.name === name)
  return sk ? Number(sk.value ?? 0) : 0
}

/**
 * Safe lightweight frontend evaluator for declarative ruleset `when` expressions
 * (e.g. `identity.lineage == '秘术师'`, `skill['飞行'] > 0`, `identity.lineage in ['A','B']`).
 * Zero `eval()` / `Function()`.
 */
export function evalRulesetWhen(
  when: string | undefined,
  sheet: InvestigatorSheet | null | undefined
): boolean {
  const expr = (when ?? '').trim()
  if (!expr) return true
  if (!sheet) return false

  const ident = sheet.rulesetData?.identity ?? {}

  // Support `A or B` and `A and B` top-level splitting
  if (/\s+or\s+/.test(expr)) {
    return expr.split(/\s+or\s+/).some((part) => evalRulesetWhen(part, sheet))
  }
  if (/\s+and\s+/.test(expr)) {
    return expr.split(/\s+and\s+/).every((part) => evalRulesetWhen(part, sheet))
  }

  // `identity.xxx in ['a', 'b']`
  const inMatch = expr.match(/^identity\.([a-zA-Z0-9_]+)\s+in\s+\[(.+)\]$/)
  if (inMatch) {
    const cur = String(ident[inMatch[1]] ?? '').trim()
    const list = inMatch[2]
      .split(',')
      .map((s) => s.trim().replace(/^['"]|['"]$/g, ''))
      .filter(Boolean)
    return list.includes(cur)
  }

  // `identity.xxx == 'val'` or `!= 'val'`
  const idEq = expr.match(/^identity\.([a-zA-Z0-9_]+)\s*(==|!=)\s*['"](.*)['"]$/)
  if (idEq) {
    const cur = String(ident[idEq[1]] ?? '').trim()
    return idEq[2] === '==' ? cur === idEq[3] : cur !== idEq[3]
  }

  // `skill['名称'] > 0` / `>=` / `==` / `<` / `<=`
  const skCmp = expr.match(/^skill\[['"](.+)['"]\]\s*(>=|<=|>|<|==|!=)\s*(-?\d+)$/)
  if (skCmp) {
    const val = getSkillVal(sheet, skCmp[1])
    const rhs = Number(skCmp[3])
    switch (skCmp[2]) {
      case '>':
        return val > rhs
      case '>=':
        return val >= rhs
      case '<':
        return val < rhs
      case '<=':
        return val <= rhs
      case '==':
        return val === rhs
      case '!=':
        return val !== rhs
    }
  }

  return true
}

const CHARACTERISTIC_SKILL_NAMES = new Set([
  'str', 'con', 'siz', 'dex', 'app', 'int', 'pow', 'edu', 'luck', 'san',
  '力量', '体质', '体型', '敏捷', '外貌', '智力', '灵感', '意志', '教育', '幸运', '理智',
])

function normalizeSkillKey(name: string): string {
  return String(name ?? '')
    .trim()
    .replace(/检定$/u, '')
    .replace(/：/g, ':')
    .replace(/\s+/g, '')
    .toLowerCase()
}

function itemMatchesRolledSkill(
  obj: Record<string, unknown>,
  rolledSkillName: string,
  sheet: InvestigatorSheet,
  skillField = 'boundSkill'
): boolean {
  const normRolled = normalizeSkillKey(rolledSkillName)
  if (!normRolled || CHARACTERISTIC_SKILL_NAMES.has(normRolled)) return false

  const explicit = obj[skillField]
  if (typeof explicit === 'string' && explicit.trim()) {
    return normalizeSkillKey(explicit) === normRolled
  }
  if (Array.isArray(explicit) && explicit.length > 0) {
    return explicit.some((v) => typeof v === 'string' && normalizeSkillKey(v) === normRolled)
  }

  // Backward-compatible fallback for legacy sheets without an explicit boundSkill field:
  // only match if the rolled skill is a real sheet skill AND explicitly referenced in the item text.
  const isSheetSkill = (sheet.skills ?? []).some((s) => normalizeSkillKey(s.name) === normRolled)
  if (!isSheetSkill) return false

  const textBlob = normalizeSkillKey(
    `${String(obj.name ?? '')} ${String(obj.effect ?? '')} ${String(obj.summary ?? '')}`
  )
  return normRolled.length >= 2 && textBlob.includes(normRolled)
}

export function isRollModifierAvailable(
  mod: RulesetRollModifier,
  sheet: InvestigatorSheet | null | undefined,
  rolledSkillName?: string
): boolean {
  if (!sheet) return false
  if (mod.when && !evalRulesetWhen(mod.when, sheet)) return false
  if (mod.whenSectionHas) {
    const { sectionId, category, matchSkill, skillField } = mod.whenSectionHas
    const raw = sheet.rulesetData?.sections?.[sectionId]
    if (!Array.isArray(raw) || raw.length === 0) return false
    const matched = raw.some((item) => {
      if (!item || typeof item !== 'object') return false
      const obj = item as Record<string, unknown>
      if (category && !`${String(obj.category ?? '')} ${String(obj.typeLabel ?? '')}`.includes(category)) return false
      if (matchSkill) {
        if (!rolledSkillName) return false
        return itemMatchesRolledSkill(obj, rolledSkillName, sheet, skillField || 'boundSkill')
      }
      return true
    })
    if (!matched) return false
  }
  const cd = sheet.rulesetData?.cooldowns?.[mod.id]
  if (cd && cd.trim()) return false
  return true
}
