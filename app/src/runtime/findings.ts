import type { Dataset, Finding, FindingKind } from '../contracts/replay'

export type { Finding, FindingKind }

export type Concern = 'operations' | 'realism'

export const CONCERN_OF: Record<FindingKind, Concern> = {
  'face-congestion': 'operations',
  'pack-dwell': 'operations',
  'staging-dwell': 'operations',
  'aisle-imbalance': 'operations',
  'door-wait': 'operations',
  'labour-wait': 'operations',
  collision: 'realism',
  turning: 'realism',
  'idle-in-aisle': 'realism',
  'in-furniture': 'realism',
}

export function concernOf(finding: Finding): Concern {
  return CONCERN_OF[finding.kind] ?? 'realism'
}

const HOUR = 3_600_000

function policyMs(ds: Dataset, path: string[], fallbackMs: number): number {
  let node: unknown = (ds.meta.scenario as { policy?: unknown } | undefined)?.policy
  for (const key of path) {
    if (typeof node !== 'object' || node === null) return fallbackMs
    node = (node as Record<string, unknown>)[key]
  }
  if (typeof node !== 'number' || !Number.isFinite(node) || node <= 0) return fallbackMs
  return path[path.length - 1].endsWith('_minutes') ? node * 60_000 : node
}

function positionOf(ds: Dataset, locId: string | undefined): [number, number] {
  const loc = locId ? ds.master.locations[locId] : undefined
  return loc ? [loc.pos[0], loc.pos[2]] : [0, 0]
}

function zoneOf(ds: Dataset, locId: string | undefined): string {
  return (locId ? ds.master.locations[locId]?.zone : undefined) ?? '-'
}

function faceCongestion(ds: Dataset, skipped: string[]): Finding[] {
  let timed = false
  const byFace = new Map<string, { ms: number; first: number; last: number; ids: string[] }>()

  for (const e of ds.events) {
    if (e.type !== 'PICK_CONFIRM') continue
    const queued = e.payload?.queueMs
    if (!Number.isFinite(queued) || queued === undefined || queued < 0 || !e.fromLoc) continue
    timed = true
    if (!queued) continue
    const at = byFace.get(e.fromLoc) ?? { ms: 0, first: e.ts, last: e.ts, ids: [] }
    at.ms += queued
    at.first = Math.min(at.first, e.ts)
    at.last = Math.max(at.last, e.ts)
    if (at.ids.length < 12) at.ids.push(e.id)
    byFace.set(e.fromLoc, at)
  }

  if (!timed) skipped.push('Pick queues need queue times at pick locations.')
  return [...byFace.entries()]
    .filter(([, at]) => at.ms > 6 * 60_000)
    .map(([face, at]) => ({
      id: `congestion-${face}`,
      kind: 'face-congestion' as const,
      headline: `${face} — ${(at.ms / 60_000).toFixed(0)} min total pick queue time (>6 min)`,
      position: positionOf(ds, face),
      zone: zoneOf(ds, face),
      window: [at.first, at.last] as [number, number],
      cost: { metric: 'queueHours', value: at.ms / HOUR, unit: 'h' },
      evidence: at.ids,
    }))
}

interface Accumulator {
  place: string
  cost: number
  first: number
  last: number
  count: number
  evidence: string[]
  worst: number
}

function accumulate(map: Map<string, Accumulator>, place: string, ms: number, at: number, eventId: string): void {
  const entry = map.get(place) ?? {
    place,
    cost: 0,
    first: at,
    last: at,
    count: 0,
    evidence: [],
    worst: 0,
  }
  entry.cost += ms
  entry.count += 1
  entry.worst = Math.max(entry.worst, ms)
  entry.first = Math.min(entry.first, at - ms)
  entry.last = Math.max(entry.last, at)
  if (entry.evidence.length < 12) entry.evidence.push(eventId)
  map.set(place, entry)
}

function packDwell(ds: Dataset, skipped: string[]): Finding[] {
  const thresholdMs =
    policyMs(ds, ['times', 'build_timeout_ms'], 12 * 60_000) + policyMs(ds, ['times', 'wrap_ms'], 60_000)
  let matched = false
  const born = new Map<string, number>()
  const byStand = new Map<string, Accumulator>()

  for (const e of ds.events) {
    const carton = e.payload?.cartonId as string | undefined
    if (e.type === 'CARTONIZE' && carton) born.set(carton, e.ts)
  }
  for (const e of ds.events) {
    const consumed = e.payload?.consumed
    if (e.type !== 'PALLETIZE' || !Array.isArray(consumed)) continue

    let excess = 0
    for (const carton of consumed as string[]) {
      const at = born.get(carton)
      if (at === undefined || e.ts < at) continue
      matched = true
      excess = Math.max(excess, e.ts - at - thresholdMs)
    }
    if (excess > 0) accumulate(byStand, e.fromLoc ?? 'pack', excess, e.ts, e.id)
  }

  if (!matched) skipped.push('Pack dwell needs carton IDs matched to pallet builds.')
  return [...byStand.values()].map((entry) => ({
    id: `pack-dwell-${entry.place}`,
    kind: 'pack-dwell' as const,
    headline: `${entry.place} — ${entry.count} builds exceeded ${thresholdMs / 60000} min, worst by ${(entry.worst / 60_000).toFixed(0)} min`,
    position: positionOf(ds, entry.place),
    zone: zoneOf(ds, entry.place),
    window: [entry.first, entry.last] as [number, number],
    cost: { metric: 'buildExcessHours', value: entry.cost / HOUR, unit: 'h' },
    evidence: entry.evidence,
  }))
}

function stagingDwell(ds: Dataset, skipped: string[]): Finding[] {
  const thresholdMs = policyMs(ds, ['dispatch', 'max_stage_dwell_minutes'], 60 * 60_000)
  const staged = new Map<string, { ts: number; loc: string }>()
  let matched = false
  const byLane = new Map<string, Accumulator>()

  for (const e of ds.events) {
    if (e.type === 'PALLETIZE' && e.toLoc && e.refs.lpn) {
      staged.set(e.refs.lpn, { ts: e.ts, loc: e.toLoc })
    }
    if (e.type === 'LOAD_SCAN' && e.refs.lpn) {
      const put = staged.get(e.refs.lpn)
      if (!put) continue
      staged.delete(e.refs.lpn)
      matched = true
      if (e.ts - put.ts <= thresholdMs) continue
      accumulate(byLane, put.loc, e.ts - put.ts, e.ts, e.id)
    }
  }

  if (!matched) skipped.push('Staging time needs pallet and load scans with matching IDs.')
  return [...byLane.values()].map((entry) => ({
    id: `staging-dwell-${entry.place}`,
    kind: 'staging-dwell' as const,
    headline: `Lane ${entry.place} · summed pallet dwell ${(entry.cost / HOUR).toFixed(1)} h across ${entry.count} loads (>${thresholdMs / 60000} min)`,
    position: positionOf(ds, entry.place),
    zone: zoneOf(ds, entry.place),
    window: [entry.first, entry.last] as [number, number],
    cost: { metric: 'palletHours', value: entry.cost / HOUR, unit: 'h' },
    evidence: entry.evidence,
  }))
}

function aisleImbalance(ds: Dataset, skipped: string[]): Finding[] {
  const byAisle = new Map<number, { ids: string[]; visits: number; loc: string; first: number; last: number }>()

  for (const e of ds.events) {
    if (e.type !== 'PICK_CONFIRM' || !e.fromLoc) continue
    const aisle = ds.master.locations[e.fromLoc]?.aisle
    if (aisle == null) continue
    const at = byAisle.get(aisle) ?? { ids: [], visits: 0, loc: e.fromLoc, first: e.ts, last: e.ts }
    if (at.ids.length < 12) at.ids.push(e.id)
    at.visits += 1
    at.last = e.ts
    byAisle.set(aisle, at)
  }
  if (byAisle.size < 2) {
    skipped.push('Aisle comparison needs picks in at least two mapped aisles.')
    return []
  }

  const total = [...byAisle.values()].reduce((s, a) => s + a.visits, 0)
  const share = total / byAisle.size

  return [...byAisle.entries()]
    .filter(([, at]) => at.visits > share * 2)
    .map(([aisle, at]) => ({
      id: `imbalance-aisle-${aisle}`,
      kind: 'aisle-imbalance' as const,
      headline: `${at.visits} of ${total} mapped pick confirmations in aisle ${aisle} · ${(at.visits / share).toFixed(1)}× the active-aisle mean`,
      position: positionOf(ds, at.loc),
      zone: zoneOf(ds, at.loc),
      window: [ds.meta.windowStart, ds.meta.windowEnd] as [number, number],
      cost: { metric: 'pickConfirmations', value: at.visits, unit: 'confirmations' },
      evidence: at.ids,
    }))
}

function doorWait(ds: Dataset, skipped: string[], thresholdMs = 60 * 60_000): Finding[] {
  const arrived = new Map<string, number>()
  let matched = false
  const byDoor = new Map<string, Accumulator>()

  for (const e of ds.events) {
    if (e.type === 'TRUCK_ARRIVE_GATE' && e.actorId) arrived.set(e.actorId, e.ts)
    if (e.type === 'TRUCK_DOCK' && e.actorId) {
      const at = arrived.get(e.actorId)
      if (at === undefined) continue
      arrived.delete(e.actorId)
      matched = true
      if (e.ts - at <= thresholdMs) continue
      accumulate(byDoor, e.toLoc ?? 'dock', e.ts - at, e.ts, e.id)
    }
  }

  if (!matched) skipped.push('Gate-to-dock time needs matching arrival and dock events.')
  return [...byDoor.values()].map((entry) => ({
    id: `door-wait-${entry.place}`,
    kind: 'door-wait' as const,
    headline: `Door ${entry.place} — ${entry.count} gate-to-dock intervals over 60 min, longest ${(entry.worst / 60_000).toFixed(0)} min`,
    position: positionOf(ds, entry.place),
    zone: zoneOf(ds, entry.place),
    window: [entry.first, entry.last] as [number, number],
    cost: { metric: 'trailerHours', value: entry.cost / HOUR, unit: 'h' },
    evidence: entry.evidence,
  }))
}

function labourWait(ds: Dataset, skipped: string[], thresholdMs = 20 * 60_000): Finding[] {
  const first = new Map<string, Dataset['handling'][number]>()
  for (const row of ds.handling ?? []) {
    if (row.type !== 'PICK') continue
    const key = `${row.operatorId}|${row.assignedTs}`
    const seen = first.get(key)
    if (!seen || row.startTs < seen.startTs) first.set(key, row)
  }

  if (!first.size) skipped.push('Assignment delay needs timed pick tasks.')
  const byZone = new Map<string, Accumulator>()
  const worstAt = new Map<string, string>()
  for (const row of first.values()) {
    const waited = row.startTs - row.assignedTs
    if (waited <= thresholdMs) continue
    const zone = zoneOf(ds, row.fromLoc)
    if (waited - thresholdMs > (byZone.get(zone)?.worst ?? 0)) worstAt.set(zone, row.fromLoc)
    accumulate(byZone, zone, waited - thresholdMs, row.startTs, row.eventIds[0] ?? row.id)
  }

  return [...byZone.values()]
    .filter((entry) => entry.cost >= HOUR)
    .map((entry) => ({
      id: `labour-wait-${entry.place}`,
      kind: 'labour-wait' as const,
      headline: `Zone ${entry.place} — ${entry.count} assignment groups started over ${thresholdMs / 60_000} min after assignment`,
      position: positionOf(ds, worstAt.get(entry.place)),
      zone: entry.place,
      window: [entry.first, entry.last] as [number, number],
      cost: { metric: 'waitHours', value: entry.cost / HOUR, unit: 'h' },
      evidence: entry.evidence,
    }))
}

// Only replay-derived checks may enter the operator review. Legacy bundle captions
// can contain unsupported cost estimates or geometry diagnostics.
export function reviewChecks(ds: Dataset, limit = 8) {
  const skipped: string[] = []
  const groups = [faceCongestion, packDwell, stagingDwell, aisleImbalance, doorWait, labourWait].map((check) =>
    check(ds, skipped).sort((a, b) => b.cost.value - a.cost.value),
  )
  const findings: Finding[] = []
  for (let i = 0; findings.length < limit && groups.some((group) => group.length > i); i++) {
    for (const group of groups) {
      if (group[i] && findings.length < limit) findings.push(group[i])
    }
  }
  return {
    findings,
    skipped,
    ran: groups.length - skipped.length,
    total: groups.reduce((sum, group) => sum + group.length, 0),
  }
}
