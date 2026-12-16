import { completesPickLine, type Dataset } from '../contracts/replay'
import { lastEventIndexAtOrBefore } from './load'

export interface PackingPolicy {
  stations: number
  interval: number
}

export interface PackingJob {
  id: string
  firstPick: number
  ready: number
  serviceMs: number
}

export interface PackingInput {
  jobs: PackingJob[]
  stations: string[]
  end: number
  assumed: number
}

/** Whether the replay records a pack step. A day that closes cartons at the pick station records none. */
export function recordsPackStep(dataset: Dataset): boolean {
  return dataset.events.some((event) => event.type === 'PACK_START' || event.type === 'PACK_COMPLETE')
}

export function packingInput(dataset: Dataset): PackingInput {
  const picks = new Map<string, { firstPick: number; ready: number }>()
  const cartons = new Map<string, Set<string>>()
  const durations = new Map<string, number>()
  const stations = new Set<string>()
  for (const event of dataset.events) {
    const id = event.refs.orderId
    if (!id) continue
    if (completesPickLine(event)) {
      const prior = picks.get(id)
      picks.set(id, { firstPick: prior?.firstPick ?? event.ts, ready: event.ts })
    }
    if (event.type === 'CARTONIZE' && event.toLoc && dataset.master.locations[event.toLoc]) {
      stations.add(event.toLoc)
      const group = cartons.get(id) ?? new Set<string>()
      group.add(event.refs.lpn ?? event.id)
      cartons.set(id, group)
    }
    const duration = event.payload?.handleMs
    if (
      event.type === 'PACK_COMPLETE' &&
      event.refs.lpn &&
      duration &&
      duration > 0 &&
      Number.isFinite(duration)
    ) {
      durations.set(event.refs.lpn, duration)
    }
  }
  const jobs: PackingJob[] = []
  let assumed = 0
  for (const [id, group] of cartons) {
    const timing = picks.get(id)
    if (!timing) continue
    let serviceMs = 0
    for (const carton of group) {
      if (!durations.has(carton)) assumed++
      serviceMs += durations.get(carton) ?? 90_000
    }
    jobs.push({ id, ...timing, serviceMs })
  }
  jobs.sort((a, b) => a.ready - b.ready || a.id.localeCompare(b.id))
  return { jobs, stations: [...stations].sort(), end: dataset.meta.windowEnd, assumed }
}

function p90(values: number[]) {
  if (!values.length) return null
  values.sort((a, b) => a - b)
  return values[Math.ceil(values.length * 0.9) - 1] / 60_000
}

export function simulatePacking(input: PackingInput, policy: PackingPolicy) {
  if (
    !Number.isInteger(policy.stations) ||
    policy.stations < 1 ||
    policy.stations > input.stations.length ||
    !Number.isInteger(policy.interval) ||
    policy.interval < 0 ||
    policy.interval > 3600
  ) {
    throw new Error('Choose available stations and a release interval from 0 to 3600 seconds.')
  }
  const lanes = input.stations.slice(0, policy.stations).map((id) => ({
    id,
    free: -Infinity,
    tasks: [] as { ts: number; end: number; order: string }[],
  }))
  const cycles: number[] = []
  const waits: number[] = []
  const arrivals: { ts: number }[] = []
  const starts: { ts: number }[] = []
  const completions: { ts: number }[] = []
  let nextRelease = -Infinity
  for (const job of input.jobs) {
    const release = Math.max(job.ready, nextRelease)
    nextRelease = release + policy.interval * 1000
    const lane = lanes.reduce((best, candidate) => (candidate.free < best.free ? candidate : best))
    const start = Math.max(lane.free, release)
    lane.free = start + job.serviceMs
    lane.tasks.push({ ts: start, end: lane.free, order: job.id })
    arrivals.push({ ts: job.ready })
    starts.push({ ts: start })
    completions.push({ ts: lane.free })
    if (lane.free <= input.end) {
      cycles.push(lane.free - job.firstPick)
      waits.push(start - job.ready)
    }
  }
  completions.sort((a, b) => a.ts - b.ts)
  return {
    policy,
    completed: cycles.length,
    cycle: p90(cycles),
    wait: p90(waits),
    at(t: number) {
      return {
        waiting: lastEventIndexAtOrBefore(arrivals, t) - lastEventIndexAtOrBefore(starts, t),
        completed: lastEventIndexAtOrBefore(completions, t) + 1,
        stations: lanes.map((lane) => {
          const current = lane.tasks[lastEventIndexAtOrBefore(lane.tasks, t)]
          return { id: lane.id, order: current && current.end > t ? current.order : undefined }
        }),
      }
    },
  }
}

export type PackingRun = ReturnType<typeof simulatePacking>
