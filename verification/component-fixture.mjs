import { layoutContentHash } from '../app/src/contracts/validate-dataset.ts'
import { writeEvents } from '../app/src/contracts/warehouse.ts'

export function conveyorFixture(facility) {
  const from = { id: 'BELT-IN', type: 'PACK_INDUCT', zone: 'PACK', pos: [8, 0.9, 16] }
  const to = { id: 'BELT-OUT', type: 'PACK_BUILD', zone: 'PACK', pos: [18, 0.9, 21] }
  const conveyor = {
    kind: 'conveyor', id: 'outbound-belt', fromLocation: from.id, toLocation: to.id,
    path: [from.pos, [18, 0.9, 16], to.pos], width: 0.8, clearance: 2.6,
  }
  const layout = {
    ...facility.meta.layout,
    components: [conveyor],
    models: [{ id: 'belt-scanner', model: 'scan-stand', position: [8, 0, 15.2], yawDegrees: 90 }],
  }
  const start = facility.meta.focusStart
  const refs = { componentId: conveyor.id }
  const status = (id, after, equipmentState, reason) => ({
    id, type: 'EQUIPMENT_STATE', ts: start + after, system: 'WCS', refs,
    payload: { equipmentState, ...(reason ? { reason } : {}) },
  })
  const events = [
    status('equipment-running', 1_000, 'running'),
    { id: 'equipment-handoff', type: 'CONVEY', ts: start + 30_000, durMs: 15_000, system: 'WCS',
      refs, actorId: 'verification-carton', fromLoc: from.id, toLoc: to.id, payload: { kind: 'CARTON' } },
    status('equipment-faulted', 240_000, 'faulted', 'Blocked photo eye'),
    status('equipment-restored', 540_000, 'running'),
  ]
  const locations = { ...facility.master.locations, [from.id]: from, [to.id]: to }
  return {
    facility: {
      ...facility,
      meta: {
        ...facility.meta, layout, layoutHash: layoutContentHash(layout), encoding: 'identity',
        counts: { ...facility.meta.counts, events: events.length, locations: Object.keys(locations).length, handlingTasks: 0 },
      },
      master: { ...facility.master, locations },
    },
    events,
  }
}

export function fixtureDocument(facility, events) {
  return writeEvents(events, facility, facility.meta.windowEnd, 'c'.repeat(64))
}
