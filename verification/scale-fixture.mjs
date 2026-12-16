import { layoutContentHash } from '../app/src/contracts/validate-dataset.ts'

const GRID = 32
export const EQUIPMENT_COUNT = GRID * GRID
export const EVENT_COUNT = 200_000

export function scaleFixture(base) {
  const locations = {}
  const components = Array.from({ length: EQUIPMENT_COUNT }, (_, index) => {
    const id = `belt-${index}`
    const x = (index % GRID) * 3
    const z = Math.floor(index / GRID) * 3 + 1
    const from = { id: `${id}-in`, type: 'PACK_INDUCT', zone: 'PACK', pos: [x + 0.5, 0.9, z] }
    const to = { id: `${id}-out`, type: 'PACK_BUILD', zone: 'PACK', pos: [x + 2.5, 0.9, z] }
    locations[from.id] = from
    locations[to.id] = to
    return { kind: 'conveyor', id, fromLocation: from.id, toLocation: to.id, width: 0.8, clearance: 2.6, path: [from.pos, to.pos] }
  })
  const start = base.meta.windowStart
  const step = 180
  const windowEnd = start + EVENT_COUNT * step
  const layout = { mode: 'inferred', buildingSize: [96, 8, 96], components }
  const events = Array.from({ length: EVENT_COUNT }, (_, index) => {
    const component = components[index % EQUIPMENT_COUNT]
    const ts = start + index * step
    if (index % 20 === 0) {
      return { id: `event-${index}`, type: 'CONVEY', ts, system: 'WCS', durMs: 100,
        refs: { componentId: component.id }, actorId: `carton-${index % 192}`,
        fromLoc: component.fromLocation, toLoc: component.toLocation, payload: { kind: 'CARTON' } }
    }
    return { id: `event-${index}`, type: 'EQUIPMENT_STATE', ts, system: 'WCS',
      refs: { componentId: component.id }, payload: { equipmentState: index % 17 === 0 ? 'faulted' : 'running' } }
  })
  return {
    meta: { ...base.meta, windowEnd, focusStart: start, focusEnd: windowEnd, layout, layoutHash: layoutContentHash(layout),
      counts: { events: events.length, locations: Object.keys(locations).length, resources: 0, skus: 0, orders: 0, orderLines: 0, handlingTasks: 0 } },
    master: { facility: { ...base.master.facility, size: [96, 8, 96] }, locations, orders: {}, resources: {}, skus: {}, inventory: {}, loads: {}, trailers: {} },
    events,
    handling: [],
  }
}
