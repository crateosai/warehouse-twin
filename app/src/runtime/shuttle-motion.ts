import type { TwinEvent } from '../contracts/replay'
import { record } from '../contracts/component'
import type { ShuttleGeometry } from '../contracts/shuttle-geometry'

interface Leg {
  start: number
  times: number[]
  points: number[]
}

function parseLeg(value: Record<string, unknown>, coordinates: unknown, event: TwinEvent): Leg | undefined {
  const { t } = value
  if (!Array.isArray(t) || !Array.isArray(coordinates) || t.length < 2 || t.length !== coordinates.length ||
    !t.every((time, index) => Number.isSafeInteger(time) && time >= (index ? t[index - 1] : 0)) ||
    !coordinates.every(point => typeof point === 'number' && Number.isFinite(point))) return undefined
  return { start: event.ts, times: t, points: coordinates }
}

export const shuttleMachineId = (aisle: number, level: number) => `shuttle:${aisle}:${level}`
export const liftMachineId = (aisle: number, kind: 'in' | 'out') => `lift:${aisle}:${kind}`

export function indexShuttleMotions(events: readonly TwinEvent[], bank: string, geometry: ShuttleGeometry) {
  const tracks = new Map<string, Leg[]>()
  function add(id: string, leg: Leg | undefined) {
    if (!leg) return
    const segments = tracks.get(id) ?? []
    segments.push(leg)
    tracks.set(id, segments)
  }
  for (const event of events) {
    if (event.type !== 'ASRS_MOVE' || event.refs.componentId !== bank) continue
    const { sh, lf } = event.payload ?? {}
    if (record(sh) && typeof sh.a === 'number' && typeof sh.l === 'number' &&
      Number.isSafeInteger(sh.a) && sh.a >= 0 && sh.a < geometry.aisleXs.length &&
      Number.isSafeInteger(sh.l) && sh.l >= 0 && sh.l < geometry.levels) {
      add(shuttleMachineId(sh.a, sh.l), parseLeg(sh, sh.z, event))
    }
    if (record(lf) && typeof lf.a === 'number' && Number.isSafeInteger(lf.a) && lf.a >= 0 &&
      lf.a < geometry.aisleXs.length && (lf.k === 'in' || lf.k === 'out')) {
      add(liftMachineId(lf.a, lf.k), parseLeg(lf, lf.y, event))
    }
  }
  for (const segments of tracks.values()) segments.sort((a, b) => a.start + a.times[0] - b.start - b.times[0])

  return (id: string, time: number): number | undefined => {
    const segments = tracks.get(id)
    if (!segments) return undefined
    let lo = 0
    let hi = segments.length
    while (lo < hi) {
      const mid = (lo + hi) >>> 1
      const leg = segments[mid]
      if (leg.start + leg.times[0] <= time) lo = mid + 1
      else hi = mid
    }
    const active = segments[lo - 1]
    if (!active) return undefined
    const elapsed = time - active.start
    for (let i = 1; i < active.times.length; i++) {
      if (elapsed >= active.times[i]) continue
      const fraction = (elapsed - active.times[i - 1]) / (active.times[i] - active.times[i - 1])
      return active.points[i - 1] + fraction * (active.points[i] - active.points[i - 1])
    }
  }
}
