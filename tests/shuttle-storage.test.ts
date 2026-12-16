import { readFile } from 'node:fs/promises'
import { join } from 'node:path'
import { beforeAll, expect, it } from 'vitest'
import { readEvents, readFacility, readHandling } from '../app/src/contracts/warehouse'
import { layoutContentHash } from '../app/src/contracts/validate-dataset'
import { shuttlePositionAt } from '../app/src/contracts/shuttle-state'
import { loadDataset } from '../app/src/runtime/load'
import { Playhead, worldStateAt } from '../app/src/runtime/playhead'
import { fixtureDocument } from '../verification/component-fixture.mjs'
import { shuttleFixture } from '../verification/shuttle-fixture.mjs'
import { DATASET_DIR } from './fixture'

let base: unknown
beforeAll(async () => {
  base = JSON.parse(await readFile(join(DATASET_DIR, 'facility.json'), 'utf8'))
})

async function load(sample: ReturnType<typeof shuttleFixture>) {
  const facility = readFacility(sample.facility)
  const document = fixtureDocument(facility, sample.events)
  const { focusStart } = facility.meta
  return loadDataset({
    meta: async () => ({ ...facility.meta, windowStart: focusStart, windowEnd: focusStart + 600_000, focusEnd: focusStart + 600_000 }),
    master: async () => facility.master,
    events: async () => readEvents(document, facility),
    handling: async () => readHandling(sample.handling),
  }, { snapshotIntervalMs: 2_000, checkConservation: true })
}

it.each(['standalone', 'conveyor'])('replays the same tote cycle in a %s layout', async layout => {
  const dataset = await load(shuttleFixture(base, layout))
  const start = dataset.meta.focusStart
  const tote = 'shuttle-fixture-tote'
  const playhead = new Playhead(dataset)
  const expected = worldStateAt(dataset, start + 3_000)
  const opening = worldStateAt(dataset, start)
  expect(shuttlePositionAt(opening.shuttleStorage!.get('shuttle-a')!, tote, start)).toBe(0)
  expect(expected.actors[tote].renderPos).toEqual([layout === 'conveyor' ? 37 : 13, 0.8, 12])
  expect(playhead.seek(start + 5_000).actors['shuttle-carton-01'].kind).toBe('CARTON')
  const end = start + 18_000
  const world = playhead.seek(end)
  expect(shuttlePositionAt(world.shuttleStorage!.get('shuttle-a')!, tote, end)).toBe(1)
  expect(world.actors[tote].visible).toBe(false)
  const sku = Object.keys(dataset.master.skus)[0]
  expect(world.inventory[`SHUTTLE-PALLET|${sku}`]).toBe(15)
  expect(world.inventory[`SHUTTLE-STOCK|${sku}`]).toBe(5)
  expect(dataset.handling.map(task => task.type)).toEqual(['CARTON_OPEN', 'DECANT'])
  if (layout === 'conveyor') {
    const destination = dataset.master.locations['BELT-OUT'].pos
    expect(playhead.seek(start + 45_000).actors['shuttle-carton-01'].pos).toEqual(destination)
  }
  expect(playhead.seek(start + 3_000)).toEqual(expected)
  expect(shuttlePositionAt(playhead.seek(start).shuttleStorage!.get('shuttle-a')!, tote, start)).toBe(0)
})

it('rejects the wrong handoff at the input boundary', async () => {
  const sample = shuttleFixture(base, 'conveyor')
  sample.events.find(event => event.id === 'shuttle-retrieve')!.toLoc = 'BELT-OUT'
  await expect(load(sample)).rejects.toThrow('retrieve has an invalid handoff')
})

it('rejects a tote that lands in an occupied storage position', async () => {
  const sample = shuttleFixture(base, 'standalone')
  sample.facility.master.shuttleStorage['shuttle-a'].totes.push({ id: 'stationary-tote', position: 1 })
  await expect(load(sample)).rejects.toThrow('position 1 still holds stationary-tote')
})

it('rejects a trip that starts before its tote arrives', async () => {
  const sample = shuttleFixture(base, 'standalone')
  const trip = sample.events.find(event => event.id === 'shuttle-retrieve')!
  trip.durMs = 7_000
  trip.payload.timeline = [0, 7_000]
  await expect(load(sample)).rejects.toThrow('shuttle-fixture-tote is already moving')
})

it('settles an operator who works at both pick and decant at the new station', async () => {
  const sample = shuttleFixture(base, 'standalone')
  const decant = sample.events.find(event => event.id === 'shuttle-decant')!
  decant.actorId = 'shuttle-picker'
  const dataset = await load(sample)
  const worker = worldStateAt(dataset, decant.ts).actors['shuttle-picker']
  expect(worker.pos).toEqual(dataset.master.locations['SHUTTLE-DECANT'].pos)
  expect(worker.move).toBeUndefined()
})

it('replays a station handoff and rewinds to the earlier operator', async () => {
  const sample = shuttleFixture(base, 'standalone')
  const open = sample.events.find(event => event.id === 'shuttle-carton')!
  const first = { ...open, id: 'staff-arrival', type: 'ASRS_STAFF', ts: open.ts - 1,
    refs: { componentId: 'shuttle-a' }, payload: { present: true } }
  const leave = { ...first, id: 'staff-departure', ts: open.ts + 1000, payload: { present: false } }
  const relief = { ...first, id: 'staff-relief', actorId: 'relief-worker', ts: leave.ts + 1 }
  sample.events = [...sample.events, first, leave, relief].sort((a, b) => a.ts - b.ts || a.id.localeCompare(b.id))
  const dataset = await load(sample)
  const playhead = new Playhead(dataset)
  const after = playhead.seek(relief.ts)
  expect(after.actors['shuttle-picker'].visible).toBe(false)
  expect(after.actors['relief-worker'].visible).toBe(true)
  expect(playhead.seek(first.ts).actors['shuttle-picker'].visible).toBe(true)
  sample.events = sample.events.filter(event => event !== leave)
  await expect(load(sample)).rejects.toThrow('need a free assignment')
  sample.events = sample.events.filter(event => event !== relief)
  open.actorId = 'unassigned-picker'
  await expect(load(sample)).rejects.toThrow('unassigned-picker must be assigned to SHUTTLE-PICK')
})

it('rejects overlapping station assignments for one worker across shuttle banks', async () => {
  const sample = shuttleFixture(base, 'standalone')
  const layout = sample.facility.meta.layout
  const bank = layout.components[0]
  const station = { ...sample.facility.master.locations['SHUTTLE-PICK'], id: 'SHUTTLE-PICK-2' }
  sample.facility.master.locations[station.id] = station
  layout.components.push({ ...bank, id: 'shuttle-b', pickStations: [station.id], decantStations: [] })
  sample.facility.meta.layoutHash = layoutContentHash(layout)
  sample.facility.master.shuttleStorage['shuttle-b'] = { totes: [] }
  const first = { id: 'first-bank', ts: sample.facility.meta.focusStart + 1, system: 'WCS',
    type: 'ASRS_STAFF', actorId: 'shuttle-picker', toLoc: 'SHUTTLE-PICK', refs: { componentId: 'shuttle-a' }, payload: { present: true } }
  sample.events = [first, { ...first, id: 'second-bank', ts: first.ts + 1, toLoc: station.id, refs: { componentId: 'shuttle-b' } }]
  sample.handling = []
  await expect(load(sample)).rejects.toThrow('shuttle-picker and SHUTTLE-PICK-2 need a free assignment')
})

it('rejects a carton ID that already identifies a tote or an operator', async () => {
  const sample = shuttleFixture(base, 'standalone')
  const open = sample.events.find(event => event.id === 'shuttle-carton')!
  open.refs.lpn = 'shuttle-fixture-tote'
  await expect(load(sample)).rejects.toThrow('shuttle tote shuttle-fixture-tote is also an operator or carton')
  open.refs.lpn = open.actorId
  await expect(load(sample)).rejects.toThrow('shuttle carton shuttle-picker is also an operator')
})

it('rejects decant with the same inventory endpoints or malformed handling duration', async () => {
  const sample = shuttleFixture(base, 'standalone')
  const definition = sample.facility.meta.layout.components.at(-1)!
  const decant = sample.events.find(event => event.id === 'shuttle-decant')!
  definition.decantStations[0].palletLocation = definition.storageLocation
  sample.facility.meta.layoutHash = layoutContentHash(sample.facility.meta.layout)
  await expect(load(sample)).rejects.toThrow('decant pallet location must differ from storage')
  definition.decantStations[0].palletLocation = decant.fromLoc
  sample.facility.meta.layoutHash = layoutContentHash(sample.facility.meta.layout)
  decant.payload.handleMs = '500'
  await expect(load(sample)).rejects.toThrow('decant handleMs must be whole nonnegative milliseconds')
})

it('requires an own opening-stock entry for every shuttle bank', async () => {
  const sample = shuttleFixture(base, 'standalone')
  sample.facility.meta.layout.components[0].id = 'constructor'
  sample.facility.meta.layoutHash = layoutContentHash(sample.facility.meta.layout)
  sample.facility.master.shuttleStorage = {}
  sample.events = []
  await expect(load(sample)).rejects.toThrow('shuttle constructor: opening tote stock is missing')
})

it('rejects a conveyor event that moves a tote owned by the shuttle bank', async () => {
  const sample = shuttleFixture(base, 'conveyor')
  const convey = sample.events.find(event => event.type === 'CONVEY')!
  convey.actorId = 'shuttle-fixture-tote'
  await expect(load(sample)).rejects.toThrow('CONVEY cannot move shuttle tote shuttle-fixture-tote')
})

it('rejects cartonization that would claim a shuttle-owned tote as a carton', async () => {
  const sample = shuttleFixture(base, 'conveyor')
  const open = sample.events.find(event => event.id === 'shuttle-carton')!
  sample.events.splice(sample.events.indexOf(open) + 1, 0, {
    id: 'shuttle-false-carton', type: 'CARTONIZE', system: 'WCS', ts: open.ts + 1,
    toLoc: open.toLoc, refs: { lpn: 'shuttle-fixture-tote' },
  })
  await expect(load(sample)).rejects.toThrow('CARTONIZE cannot use shuttle tote shuttle-fixture-tote as its load')
})
