import { layoutContentHash } from '../app/src/contracts/validate-dataset.ts'
import { conveyorFixture } from './component-fixture.mjs'

export function sorterFixture(facility, upstream) {
  const configured = conveyorFixture(facility)
  const { meta, master } = configured.facility
  const from = { id: 'SORT-IN', type: 'PACK_INDUCT', zone: 'PACK', pos: [18, 0.9, 21] }
  const east = { id: 'SORT-EAST', type: 'PACK_BUILD', zone: 'PACK', pos: [26, 0.9, 21] }
  const north = { id: 'SORT-NORTH', type: 'PACK_BUILD', zone: 'PACK', pos: [18, 0.9, 28] }
  const sorter = {
    kind: 'sorter', id: 'outbound-sorter', fromLocation: from.id, width: 0.8, clearance: 2.6,
    branches: [{ id: 'east', toLocation: east.id, path: [from.pos, east.pos] },
      { id: 'north', toLocation: north.id, path: [from.pos, north.pos] }],
  }
  const handoff = configured.events.find(event => event.type === 'CONVEY')
  const start = meta.focusStart
  const events = [
    upstream === 'conveyor' ? { ...handoff, toLoc: from.id } : {
      id: 'pack-handoff', type: 'CARTONIZE', ts: start + 30_000, system: 'WMS',
      refs: { lpn: 'verification-carton' }, actorId: 'verification-carton', toLoc: from.id, payload: { kind: 'CARTON' },
    },
    {
      id: 'sorter-divert', type: 'SORT_DIVERT', ts: start + 60_000, durMs: 8_000, system: 'WCS',
      refs: { componentId: sorter.id, laneId: 'east' }, actorId: 'verification-carton',
      fromLoc: from.id, toLoc: east.id, payload: { kind: 'CARTON' },
    },
    { id: 'sorter-running', type: 'EQUIPMENT_STATE', ts: start + 90_000, system: 'WCS',
      refs: { componentId: sorter.id }, payload: { equipmentState: 'running' } },
  ]
  const components = upstream === 'conveyor'
    ? [{ ...meta.layout.components[0], toLocation: from.id }, sorter]
    : [sorter]
  const layout = { ...meta.layout, components }
  const locations = { ...master.locations, [from.id]: from, [east.id]: east, [north.id]: north }
  return {
    facility: {
      ...configured.facility,
      meta: {
        ...meta, layout, layoutHash: layoutContentHash(layout),
        counts: { ...meta.counts, events: events.length, locations: Object.keys(locations).length, handlingTasks: 0 },
      },
      master: { ...master, locations },
    },
    events,
  }
}
