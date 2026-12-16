import { lastEventIndexAtOrBefore as last } from '../load'
import type { StudyModule } from './definition'

export interface Arrival {
  ts: number
  id: string
  load: string
}
export interface Station {
  id: string
  ports: StudyModule['ports']
  durationMs: number
  /** Minimum gap between admissions, including any return stroke. */
  gapMs?: number
  /** Stations with the same key must obtain the same exclusive resource. */
  resource?: string
}
export interface Transfer extends Arrival {
  arrived: number
  started: number
  input: string
  operation?: string
}
export interface Snapshot {
  completed: number
  waiting: number
  busy: number
  elapsed: number[]
  sinceStart: number
  active?: Transfer
}
export function schedule(stations: Station[], inputs: readonly Arrival[]) {
  if (!stations.length) throw Error('Empty route')
  const ids = new Set<string>()
  const lanes = stations.map((s, i) => {
    if (!s.id || ids.has(s.id)) throw Error('Duplicate or empty station')
    ids.add(s.id)
    if (!s.ports.input || !s.ports.output || (s.ports.input !== s.ports.output && !s.ports.operation?.trim()))
      throw Error('Missing conversion operation')
    if (i && stations[i - 1].ports.output !== s.ports.input) throw Error('Incompatible handoff')
    const gap = s.gapMs ?? s.durationMs
    if (![s.durationMs, gap].every((n) => Number.isFinite(n) && n > 0)) throw Error('Invalid station timing')
    return {
      station: s,
      gap,
      free: -Infinity,
      arrivals: [] as Arrival[],
      starts: [] as { ts: number }[],
      departures: [] as Transfer[],
    }
  })
  const seen = new Set<string>()
  for (const a of inputs) {
    if (!Number.isFinite(a.ts) || !a.id || seen.has(a.id) || a.load !== stations[0].ports.input)
      throw Error('Invalid arrival')
    seen.add(a.id)
    lanes[0].arrivals.push(a)
  }
  lanes[0].arrivals.sort((a, b) => a.ts - b.ts || (a.id < b.id ? -1 : 1))
  const available = new Map<string, number>()
  // Each FIFO head competes for admission. Equal times favor downstream work.
  for (;;) {
    let selected = -1
    let time = Infinity
    for (const [i, lane] of lanes.entries()) {
      const a = lane.arrivals[lane.starts.length]
      if (!a) continue
      const resource = lane.station.resource
      const ready = Math.max(lane.free, a.ts, resource ? (available.get(resource) ?? -Infinity) : -Infinity)
      if (ready <= time) {
        selected = i
        time = ready
      }
    }
    if (selected < 0) break
    const lane = lanes[selected]
    const a = lane.arrivals[lane.starts.length]
    const { ports, durationMs, resource } = lane.station
    const ts = time + durationMs
    if (!Number.isFinite(ts) || !Number.isFinite(time + lane.gap)) throw Error('Station time overflow')
    lane.free = time + lane.gap
    if (resource) available.set(resource, Math.max(ts, lane.free))
    lane.starts.push({ ts: time })
    const completed = {
      ts,
      id: a.id,
      load: ports.output,
      arrived: a.ts,
      started: time,
      input: a.load,
      operation: ports.operation,
    }
    lane.departures.push(completed)
    lanes[selected + 1]?.arrivals.push(completed)
  }
  return lanes.map(({ starts, arrivals, departures }) => ({
    departures,
    at(t: number): Snapshot {
      const started = last(starts, t) + 1
      const completed = last(departures, t) + 1
      const latest = starts[started - 1]
      return {
        completed,
        waiting: last(arrivals, t) + 1 - started,
        busy: started - completed,
        elapsed: starts.slice(completed, started).map((s) => (t - s.ts) / 1000),
        sinceStart: latest ? (t - latest.ts) / 1000 : Infinity,
        active: started > completed ? departures[completed] : undefined,
      }
    },
  }))
}
