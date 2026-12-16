import type { MasterData } from './replay.ts'

type Check = { expected: string; valid: (value: unknown) => boolean }
const text: Check = { expected: 'text', valid: value => typeof value === 'string' }
const id: Check = { expected: 'a nonempty ID', valid: value => typeof value === 'string' && value.length > 0 }
const nullableId: Check = { expected: 'text or null', valid: value => value === null || text.valid(value) }
const epochMs: Check = { expected: 'epoch milliseconds', valid: Number.isSafeInteger }
const ids: Check = { expected: 'an array of nonempty IDs', valid: value => Array.isArray(value) && value.every(id.valid) }
const records = {
  carriers: { id, name: text, code: text },
  trucks: {
    id, route: text, carrier: text, departs: epochMs, spotAt: epochMs, stagedBy: epochMs,
    orderIds: ids,
    trailerId: nullableId, loadId: nullableId,
  },
}

export function transportProblems(master: MasterData): string[] {
  const problems: string[] = []
  for (const name of ['carriers', 'trucks'] as const) {
    const entries = master[name]
    if (entries === undefined) continue
    if (!entries || typeof entries !== 'object' || Array.isArray(entries)) {
      problems.push(`master.${name} must be an object keyed by ID`)
      continue
    }
    for (const [key, row] of Object.entries(entries)) {
      const label = `master.${name} "${key}"`
      if (!row || typeof row !== 'object' || Array.isArray(row)) {
        problems.push(`${label} must be an object`)
        continue
      }
      for (const [field, { valid, expected }] of Object.entries(records[name])) {
        const value = (row as unknown as Record<string, unknown>)[field]
        if (value !== undefined && !valid(value)) {
          problems.push(`${label}: ${field} must be ${expected}`)
        }
      }
    }
  }
  return problems
}
