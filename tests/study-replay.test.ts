import { Raycaster, Vector3 } from 'three'
import { layoutOf } from '../app/src/config/layout'
import { buildBuilding } from '../app/src/scene/building'
import { TWIN_TOKENS, type Palette } from '../app/src/scene/palette'
import { displayPos } from '../app/src/runtime/reduce'
import type { LoadedDataset } from '../app/src/runtime/load'
import { readFile } from 'node:fs/promises'
import { join } from 'node:path'
import { expect, it } from 'vitest'
import type { TwinEvent } from '../app/src/contracts/replay'
import { readEvents, readFacility, writeEvents } from '../app/src/contracts/warehouse'
import { replayBundleFiles } from '../app/src/datasource/bundle-files'
import { loadDataset } from '../app/src/runtime/load'
import { dayMetrics } from '../app/src/runtime/metrics'
import { Playhead, worldStateAt } from '../app/src/runtime/playhead'

const studyRoot = process.env.TWIN_STUDY_REPLAY_ROOT
const seed = Number(process.env.TWIN_STUDY_SEED ?? '42')
const readStudyFacility = async (side: string) => JSON.parse(await readFile(join(studyRoot!, side, 'facility.json'), 'utf8'))

const buildings = ['replay-asrs', 'replay-cart', 'replay-robots']

it.skipIf(!studyRoot)('uses the same seeded order book in the shuttle, cart and robot layouts', async () => {
  const [shuttle, cart, robots] = await Promise.all(buildings.map(readStudyFacility))
  expect(shuttle.meta.seed).toBe(seed)
  expect(cart.meta.seed).toBe(seed)
  expect(robots.meta.seed).toBe(seed)
  expect(shuttle.meta.orderBook).toMatchObject({ trucks: 40, orders: 360 })
  expect(shuttle.meta.orderBook.lines).toBeGreaterThan(0)
  if (seed === 42) expect(shuttle.meta.orderBook).toMatchObject({ digest: '460410f41fb74bad', lines: 15_081 })
  expect(cart.meta.orderBook).toEqual(shuttle.meta.orderBook)
  expect(robots.meta.orderBook).toEqual(shuttle.meta.orderBook)
})

it.skipIf(!studyRoot)('schedules the same trucks for the same departures in all three layouts', async () => {
  const scheduled = await Promise.all(buildings.map(async name => {
    const dataset = await loadDataset(replayBundleFiles(file => readFile(join(studyRoot!, name, file))))
    const departures = dataset.events.filter(event => event.type === 'TRUCK_DEPART' && event.payload?.truckId)
    return Object.fromEntries(departures.map(event => [event.payload!.truckId, event.payload!.scheduledDepart]))
  }))
  expect(Object.keys(scheduled[0])).toHaveLength(40)
  expect(Object.values(scheduled[0]).every(time => typeof time === 'number')).toBe(true)
  expect(scheduled[1]).toEqual(scheduled[0])
  expect(scheduled[2]).toEqual(scheduled[0])
})

it.skipIf(!studyRoot)('rejects a wire event that puts the worker on their own cart', async () => {
  const facility = readFacility(await readStudyFacility('replay-cart'))
  const station = Object.keys(facility.master.locations)[0]
  const event: TwinEvent = { id: 'cart-identity', ts: facility.meta.windowStart, type: 'CART_SETUP', system: 'WMS',
    actorId: 'worker', toLoc: station, refs: { lpn: 'worker' } }
  const document = writeEvents([event], facility, facility.meta.windowEnd, 'a'.repeat(64))
  await expect(loadDataset({
    meta: async () => facility.meta, master: async () => facility.master,
    events: async () => readEvents(document, facility), handling: async () => [],
  })).rejects.toThrow('cart setup requires a carton distinct from its worker')
})

it.skipIf(!studyRoot)('renders an existing worker as a pick cart when they start a cart task', async () => {
  const facility = readFacility(await readStudyFacility('replay-cart'))
  const station = Object.values(facility.master.locations)[0]
  const time = facility.meta.windowStart + 1_000
  const walk: TwinEvent = { id: 'walking-worker', ts: time, type: 'PICK_MOVE', system: 'WMS',
    actorId: 'worker', fromLoc: station.id, toLoc: station.id, refs: {}, payload: { kind: 'WORKER', path: [station.pos, station.pos] } }
  const setup: TwinEvent = { id: 'cart-setup', ts: time + 1, type: 'CART_SETUP', system: 'WMS',
    actorId: 'worker', toLoc: station.id, refs: { lpn: 'carton' } }
  const document = writeEvents([walk, setup], facility, facility.meta.windowEnd, 'a'.repeat(64))
  const dataset = await loadDataset({
    meta: async () => facility.meta, master: async () => facility.master,
    events: async () => readEvents(document, facility), handling: async () => [],
  })
  const playhead = new Playhead(dataset)
  expect(playhead.seek(time).actors.worker.kind).toBe('WORKER')
  const working = playhead.seek(time + 1)
  expect(working.actors.worker.kind).toBe('PICK_CART')
  expect(working.actors.carton.carriedBy).toBe('worker')
})

it.skipIf(!studyRoot).each(buildings)('replays a generated study day through %s', async name => {
  const source = replayBundleFiles(file => readFile(join(studyRoot!, name, file)))
  const { meta: { orderBook } } = await readStudyFacility(name)
  const dataset = await loadDataset(source, { checkConservation: true })
  if (name === 'replay-asrs') checkTransfers(dataset)
  const opening = dataset.meta.windowStart
  const end = dataset.meta.windowEnd
  const shifts = dataset.events.filter(event => event.type === 'TRUCK_DEPART' && event.payload?.truckId)
  expect(shifts).toHaveLength(orderBook.trucks)
  expect(new Set(shifts.map(event => event.payload?.truckId)).size).toBe(orderBook.trucks)
  expect(shifts.every(event => event.payload?.complete)).toBe(true)
  expect(dataset.events.some(event => event.type === 'PICK_CONFIRM' && event.payload?.part)).toBe(true)
  const playhead = new Playhead(dataset)
  expect(playhead.seek(end).totals.linesPicked).toBe(orderBook.lines)
  expect(dayMetrics(dataset).totals.linesPicked).toBe(orderBook.lines)
  expect(playhead.seek(opening + 30 * 60_000)).toEqual(worldStateAt(dataset, opening + 30 * 60_000))
  expect(playhead.seek(end).totals.linesPicked).toBe(orderBook.lines)
})

function checkTransfers(ds: LoadedDataset) {
  const layout = layoutOf(ds)
  const palette = Object.fromEntries(TWIN_TOKENS.map((key) => [key, 0])) as Palette
  const scene = buildBuilding(layout, palette)
  scene.group.updateMatrixWorld()
  const beds = scene.group.children.filter((node) => node.name === 'belt-bed')
  const ray = new Raycaster(new Vector3(), new Vector3(0, -1, 0), 0, 0.08)
  const jobs = new Set([...ds.handoffs.values()].flat())
  const rides = ds.events.filter((e) => e.type === 'CONVEY')
  expect(jobs.size).toBeGreaterThan(0)
  expect(jobs.size).toBe(ds.handling.filter((t) => t.type === 'CARTON_CLOSE').length)
  const takeaways = new Map(rides.filter(e => e.fromLoc !== e.toLoc).map(e => [e.actorId, e]))
  expect(takeaways.size).toBe(jobs.size)
  for (const job of jobs) {
    const trip = takeaways.get(job.carton)
    expect(trip?.ts).toBe(job.end)
    expect(trip?.payload?.path?.[0]).toEqual(job.belt)
  }
  const segments = new Set<string>()
  function supported(a: number[], b: number[]) {
    const key = [...a, ...b].join(',')
    if (segments.has(key)) return
    segments.add(key)
    const from = new Vector3(...a),
      to = new Vector3(...b)
    const samples = Math.ceil(from.distanceTo(to) / 0.2)
    for (let i = 0; i < samples; i++) {
      ray.ray.origin.lerpVectors(from, to, (i + 0.5) / samples)
      const hit = ray.intersectObjects(beds, false)[0]
      expect(hit?.distance, 'Missing support at ' + ray.ray.origin.toArray()).toBeCloseTo(0.02, 2)
    }
  }
  try {
    for (const event of rides) {
      const path = event.payload!.path!
      expect(path.length).toBeGreaterThan(1)
      for (let i = 1; i < path.length; i++) supported(path[i - 1], path[i])
    }
    for (const lane of layout.outbound!.lanes) {
      const top = layout.outbound!.belt.path.at(-1)![2] + 0.02
      supported([lane.x, top, lane.top], [lane.x, top - lane.drop, lane.end])
    }
  } finally {
    scene.dispose()
  }
  const [job] = jobs
  const playhead = new Playhead(ds, job.start)
  const before = displayPos(playhead.world.actors[job.carton])
  const middle = (job.start + job.end) / 2
  const mid = playhead.seek(middle)
  const box = displayPos(mid.actors[job.carton])
  const worker = displayPos(mid.actors[job.operator])
  expect(box[1]).toBeGreaterThan(before[1])
  expect(Math.hypot(box[0] - worker[0], box[2] - worker[2])).toBeCloseTo(0.54)
  expect(mid.actors[job.operator].handoffPose?.reach).toBeGreaterThan(1)
  expect(displayPos(playhead.seek(job.end - 1).actors[job.carton])).toEqual(job.belt)
  expect(displayPos(playhead.seek(job.end).actors[job.carton])).toEqual(job.belt)
  expect(displayPos(playhead.seek(job.end + 500).actors[job.carton])).not.toEqual(job.belt)
  expect(displayPos(playhead.seek(middle).actors[job.carton])).toEqual(box)
  expect(displayPos(playhead.seek(job.start).actors[job.carton])).toEqual(before)
}
