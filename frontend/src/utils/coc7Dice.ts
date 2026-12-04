import type { CheckDifficulty, RollOutcome } from '../types/trpg'

export function getThreshold(skillValue: number, difficulty: CheckDifficulty): number {
  if (difficulty === 'extreme') return Math.floor(skillValue / 5)
  if (difficulty === 'hard') return Math.floor(skillValue / 2)
  return skillValue
}

export function difficultyLabel(d: CheckDifficulty): string {
  if (d === 'extreme') return '极难 (⅕)'
  if (d === 'hard') return '困难 (½)'
  return '常规'
}

export function outcomeLabel(o: RollOutcome): string {
  switch (o) {
    case 'critical':
      return '大成功'
    case 'extreme':
      return '极难成功'
    case 'hard':
      return '困难成功'
    case 'regular':
      return '常规成功'
    case 'fail':
      return '失败'
    case 'fumble':
      return '大失败'
  }
}

export function isSuccessOutcome(o: RollOutcome, required: CheckDifficulty): boolean {
  const rank: Record<RollOutcome, number> = {
    fumble: -1,
    fail: 0,
    regular: 1,
    hard: 2,
    extreme: 3,
    critical: 4,
  }
  const reqRank: Record<CheckDifficulty, number> = {
    regular: 1,
    hard: 2,
    extreme: 3,
  }
  return rank[o] >= reqRank[required]
}

export function evaluateCoC7Roll(
  rolled: number,
  skillValue: number,
  requiredDifficulty: CheckDifficulty
): RollOutcome {
  // Official CoC 7e standard: 01 = Critical; <50 skill -> 96-100 Fumble, >=50 -> 100 Fumble
  if (rolled === 1) return 'critical'
  if ((skillValue < 50 && rolled >= 96) || (skillValue >= 50 && rolled === 100)) {
    return 'fumble'
  }

  const extreme = Math.floor(skillValue / 5)
  const hard = Math.floor(skillValue / 2)

  let achieved: RollOutcome = 'fail'
  if (rolled <= extreme) achieved = 'extreme'
  else if (rolled <= hard) achieved = 'hard'
  else if (rolled <= skillValue) achieved = 'regular'

  if (!isSuccessOutcome(achieved, requiredDifficulty)) {
    return 'fail'
  }
  return achieved
}

export function rollD100(bonusPenalty = 0): {
  result: number
  units: number
  tensCandidates: number[]
  chosenTens: number
} {
  const units = Math.floor(Math.random() * 10)
  const extraCount = Math.abs(bonusPenalty)
  const tensCandidates: number[] = []
  for (let i = 0; i < 1 + extraCount; i++) {
    tensCandidates.push(Math.floor(Math.random() * 10) * 10)
  }

  const toVal = (t: number) => (t === 0 && units === 0 ? 100 : t + units)
  const values = tensCandidates.map(toVal)

  let chosenIdx = 0
  if (bonusPenalty > 0) {
    // Bonus die: pick lowest total
    chosenIdx = values.indexOf(Math.min(...values))
  } else if (bonusPenalty < 0) {
    // Penalty die: pick highest total
    chosenIdx = values.indexOf(Math.max(...values))
  }

  return {
    result: values[chosenIdx],
    units,
    tensCandidates,
    chosenTens: tensCandidates[chosenIdx],
  }
}

export interface RollCandidateDisplay {
  value: number
  chosen: boolean
}

export function getRollCandidates(
  rolled: number,
  tensCandidates?: number[]
): RollCandidateDisplay[] {
  if (!tensCandidates || tensCandidates.length <= 1) return []
  const units = rolled % 10
  const values = tensCandidates.map((t) => (t === 0 && units === 0 ? 100 : t + units))
  const chosenIdx = values.indexOf(rolled)
  return values.map((value, idx) => ({
    value,
    chosen: idx === (chosenIdx >= 0 ? chosenIdx : 0),
  }))
}

export function formatRollNum(n: number): string {
  return n === 100 ? '100' : String(n).padStart(2, '0')
}

export function calculateLuckNeeded(
  rolled: number,
  skillValue: number,
  requiredDifficulty: CheckDifficulty
): number | null {
  // Cannot spend luck on fumble (CoC 7e standard)
  if ((skillValue < 50 && rolled >= 96) || (skillValue >= 50 && rolled === 100)) {
    return null
  }
  const target = getThreshold(skillValue, requiredDifficulty)
  if (rolled <= target) return 0
  return rolled - target
}

export function rollFormula(expr: string): { total: number; rolls: number[] } {
  const clean = expr.trim().toLowerCase()
  if (/^\d+$/.test(clean)) {
    const n = parseInt(clean, 10)
    return { total: n, rolls: [n] }
  }
  const m = clean.match(/^(\d*)d(\d+)([+-]\d+)?$/)
  if (!m) return { total: 1, rolls: [1] }
  const count = m[1] ? parseInt(m[1], 10) : 1
  const sides = parseInt(m[2], 10)
  const mod = m[3] ? parseInt(m[3], 10) : 0
  const rolls: number[] = []
  let sum = 0
  for (let i = 0; i < count; i++) {
    const r = Math.floor(Math.random() * sides) + 1
    rolls.push(r)
    sum += r
  }
  return { total: Math.max(0, sum + mod), rolls }
}
