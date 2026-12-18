import { weakestProvenance } from '../contracts/provenance'
import type { Dataset, TwinEvent } from '../contracts/replay'
import { warehouseRoutes } from './warehouse-routes'
import { distance } from './motion'

export const modes = {
  recorded: 'Event replay',
  reconstructed: 'Estimated routes',
  synthetic: 'Simulation',
} as const
export function dataLabel(meta: Dataset['meta']) {
  if (meta.source?.adapter === 'twin-synthetic') return 'Generated picks'
  const values = Object.values(meta.grounding ?? {})
  if (meta.source?.kind === 'synthetic' || (values.length && values.every((v) => v === 'synthetic')))
    return 'Synthetic data'
  if (values.includes('synthetic')) return 'Mixed sources'
  return meta.source?.kind === 'imported' ? 'Imported data' : 'Source unspecified'
}

export { replayModeOf } from '../contracts/replay-mode'

export type Mode = keyof typeof modes
export interface Settings {
  workers: number
  robots: number
  picks: number
  interval: number
}
export const defaults: Settings = { workers: 1, robots: 1, picks: 12, interval: 45 }

export function variant(base: Dataset, mode: Exclude<Mode, 'recorded'>, settings: Settings) {
  const synthetic = mode === 'synthetic'
  const { workers } = settings
  const { picks, interval } = synthetic ? settings : defaults
  const robots = synthetic ? settings.robots : 0
  if (
    ![workers, robots, picks, interval].every(Number.isSafeInteger) ||
    workers < 1 ||
    workers > 8 ||
    robots < 0 ||
    robots > 8 ||
    picks < 1 ||
    picks > 1000 ||
    interval < 5 ||
    interval > 600
  )
    throw Error('Check worker, robot, pick and interval limits.')
  if (
    !synthetic &&
    (base.handling.length ||
      !base.events.length ||
      base.events.some((e) => e.type !== 'PICK_CONFIRM' || !e.fromLoc || e.actorId || e.payload?.robot))
  )
    throw Error('Route estimation requires a pick-only replay without recorded movements or operator assignments.')
  const { face, route } = warehouseRoutes(base)
  const { meta, master } = structuredClone({ meta: base.meta, master: base.master })
  const bins = Object.values(master.locations)
    .filter((loc) => ['EACH_PICK', 'CASE_PICK'].includes(loc.type))
    .map((loc) => loc.id)
    .sort()
  const start = meta.windowStart
  if (!bins.length) throw Error('No mapped pick bins.')
  const tasks: TwinEvent[] = synthetic
    ? Array.from({ length: picks }, (_, i) => ({
        id: 'generated-pick-' + i,
        type: 'PICK_CONFIRM',
        system: 'WMS',
        ts: start + (i + 1) * interval * 1000,
        fromLoc: bins[i % bins.length],
        refs: { sku: 'DEMO-UNIT' },
        payload: { qty: 1 },
      }))
    : base.events
  if (Math.max(workers, robots) > Math.min(tasks.length, new Set(tasks.map((t) => t.fromLoc)).size))
    throw Error('Each fleet needs at least one distinct pick stop per actor. Reduce the fleet or add stops.')
  if (synthetic) {
    // Generated demand replaces the day's orders, trailers and stock, so the records that
    // describe them would no longer match. Other master data is kept.
    delete master.inventoryDetail
    delete master.asns
    delete master.trucks
    master.orders = {}
    master.trailers = {}
    master.loads = {}
    master.inventory = {}
    master.skus = {
      'DEMO-UNIT': {
        id: 'DEMO-UNIT',
        pickUnit: 'EACH',
        name: 'Trial unit',
        dims: [0.2, 0.2, 0.2],
        weight: 1,
        velocity: 'A',
        unitsPerCase: 1,
        casesPerPallet: 1,
        stackHeight: 1,
      },
    }
    for (const task of tasks) {
      const key = task.fromLoc + '|DEMO-UNIT'
      master.inventory[key] = (master.inventory[key] ?? 0) + 1
    }
    meta.windowEnd = tasks[tasks.length - 1].ts + 3000
    meta.focusStart = start
    meta.focusEnd = meta.windowEnd
  }
  master.resources = {}
  const generated: TwinEvent[] = synthetic ? [...tasks] : []
  for (const robot of [false, true]) {
    const count = robot ? robots : workers
    for (let i = 0; i < count; i++) {
      const actorId = (robot ? 'Model-AMR-' : 'Model-picker-') + (i + 1)
      master.resources[actorId] = {
        id: actorId,
        role: robot ? 'ROBOT' : 'PICKER',
        equipment: robot ? 'AMR' : undefined,
        homeZone: master.locations[tasks[i].fromLoc!].zone,
      }
      let from = synthetic ? bins[(i + bins.length - 1) % bins.length] : tasks[i].fromLoc!
      let ready = start
      for (let n = i; n < tasks.length; n += count) {
        const stop = tasks[n].fromLoc!
        const path = route(face(from, robot), face(stop, robot))
        const metres = path.slice(1).reduce((sum, p, k) => sum + distance(path[k], p), 0)
        const durMs = Math.ceil((1000 * metres) / (robot ? 1.6 : 1.2))
        if (ready + durMs > tasks[n].ts)
          throw Error('Too little travel time to ' + stop + '. Increase the interval or assign more workers.')
        const id = 'motion-' + actorId + '-' + n
        generated.push({
          id,
          ts: ready,
          type: robot ? 'AMR_MOVE' : 'PICK_MOVE',
          actorId,
          system: robot ? 'FMS' : 'WMS',
          refs: {},
          fromLoc: from,
          toLoc: stop,
          durMs: Math.max(1, durMs),
          payload: { kind: robot ? 'AMR' : 'WORKER', path: path.length > 1 ? path : [path[0], path[0]] },
        })
        from = stop
        ready = tasks[n].ts
      }
    }
  }
  const assumption = synthetic
    ? 'Generated unit demand and independent robot visits'
    : 'Estimated routes without tracking data. Original picks'
  const label =
    modes[mode] +
    ' · ' +
    workers +
    ' picker' +
    (workers === 1 ? '' : 's') +
    (robots ? ' · ' + robots + ' AMR' + (robots === 1 ? '' : 's') : '')
  const description =
    assumption +
    '. Round-robin assignments, 1.2 m/s walking' +
    (robots ? ', 1.6 m/s robots' : '') +
    '. No traffic avoidance.'
  meta.encoding = 'identity'
  meta.source = {
    kind: synthetic || base.meta.source?.kind === 'synthetic' ? 'synthetic' : 'imported',
    datasetId: '',
    label,
    timezone: base.meta.source?.timezone,
    adapter: 'twin-' + mode,
  }
  const syntheticSource = base.meta.source?.kind === 'synthetic'
  const provenance = synthetic || syntheticSource || base.meta.grounding?.layout === 'synthetic' ? 'synthetic' : 'modeled'
  meta.grounding = {
    layout: base.meta.grounding?.layout ?? (syntheticSource ? 'synthetic' : 'modeled'),
    motion: provenance,
    resources: provenance,
    orders: synthetic || syntheticSource ? 'synthetic' : (base.meta.grounding?.orders ?? 'modeled'),
    inventory: synthetic || syntheticSource ? 'synthetic' : (base.meta.grounding?.inventory ?? 'modeled'),
    timestamps: synthetic || syntheticSource
      ? 'synthetic'
      : weakestProvenance('derived', base.meta.grounding?.timestamps ?? 'modeled'),
  }
  if (synthetic && meta.grounding.layout !== 'synthetic') meta.source.kind = 'imported'
  meta.presentation = {
    schemaVersion: '1.0.0',
    features: {
      waveLifecycle: { supported: false },
      focusWindow: { supported: false },
      operatorPresence: { basis: 'continuous' },
      physicalMotion: { supported: true, classification: modes[mode], reason: description },
      analysisOverlays: {
        density: { supported: true, classification: synthetic ? 'synthetic' : 'pick visits' },
        traffic: { supported: true, classification: modes[mode], reason: description },
        congestion: {
          supported: false,
          classification: 'unavailable',
          reason: 'These paths do not model queues.',
        },
      },
    },
    views: { count: 1, source: 'drawing' },
  }
  delete meta.quality
  const events = [...(synthetic ? [] : tasks), ...generated].sort((a, b) => a.ts - b.ts || (a.id < b.id ? -1 : 1))
  meta.counts = {
    ...meta.counts,
    events: events.length,
    orders: Object.keys(master.orders).length,
    orderLines: Object.values(master.orders).reduce((n, o) => n + o.lines.length, 0),
    handlingTasks: 0,
    locations: Object.keys(master.locations).length,
    skus: Object.keys(master.skus).length,
  }
  return { meta, master, events, handling: [], generated }
}
