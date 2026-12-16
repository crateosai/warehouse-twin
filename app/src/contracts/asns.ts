import type { MasterData } from './replay.ts'

type Fields = Record<string, unknown>
const record = (value: unknown): value is Fields => !!value && typeof value === 'object' && !Array.isArray(value)
const owns = (map: object | undefined, key: unknown) =>
  typeof key === 'string' && !!map && Object.prototype.hasOwnProperty.call(map, key)
const count = (value: unknown): value is number => typeof value === 'number' && Number.isSafeInteger(value) && value >= 0

/**
 * Advance ship notices are carried, not modeled: receipts still come from events. These checks
 * reject only records that contradict the rest of the facility, such as an ASN on an outbound
 * trailer or a line for an item the item master does not list. A trailer can carry several
 * notices, and a line can hold a partial pallet, so neither is checked.
 */
export function asnProblems(master: MasterData): string[] {
  const asns: unknown = master.asns
  if (asns === undefined) return []
  if (!record(asns)) return ['master.asns must map ASN IDs to records with lines']
  const problems: string[] = []
  for (const [id, asn] of Object.entries(asns)) {
    const label = `master.asns "${id}"`
    if (!record(asn)) {
      problems.push(`${label} must be an object with lines`)
      continue
    }
    if (asn.id !== undefined && asn.id !== id) problems.push(`${label}: id "${String(asn.id)}" does not match its key`)
    if (asn.trailerId !== undefined) {
      const trailer: unknown = owns(master.trailers, asn.trailerId) ? master.trailers[asn.trailerId as string] : undefined
      if (!record(trailer)) {
        problems.push(`${label}: unknown trailerId "${String(asn.trailerId)}"`)
      } else if (trailer.direction !== 'IN') {
        problems.push(`${label}: trailer ${String(asn.trailerId)} is not inbound (direction ${String(trailer.direction)})`)
      }
    }
    if (asn.doorId !== undefined && !owns(master.locations, asn.doorId)) {
      problems.push(`${label}: unknown doorId "${String(asn.doorId)}"`)
    } else if (typeof asn.doorId === 'string' && master.locations[asn.doorId]?.type !== 'DOCK_IN') {
      problems.push(`${label}: doorId "${asn.doorId}" must be an inbound dock (DOCK_IN)`)
    }
    if (asn.appointment !== undefined && !Number.isSafeInteger(asn.appointment)) {
      problems.push(`${label}: appointment must be epoch milliseconds`)
    }
    if (!Array.isArray(asn.lines)) {
      problems.push(`${label}: lines must be an array`)
      continue
    }
    asn.lines.forEach((line: unknown, index) => {
      const where = `${label} line ${index + 1}`
      if (!record(line)) {
        problems.push(`${where} must be an object with sku`)
        return
      }
      if (!owns(master.skus, line.sku)) problems.push(`${where}: unknown sku "${String(line.sku)}"`)
      for (const field of ['pallets', 'unitsPerPallet', 'qty'] as const) {
        if (line[field] !== undefined && !count(line[field])) problems.push(`${where}: ${field} must be a whole non-negative count`)
      }
      if (line.kind !== undefined && typeof line.kind !== 'string') problems.push(`${where}: kind must be text`)
    })
  }
  return problems
}
