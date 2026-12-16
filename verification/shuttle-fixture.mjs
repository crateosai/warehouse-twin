import { layoutContentHash } from '../app/src/contracts/validate-dataset.ts'
import { conveyorFixture } from './component-fixture.mjs'

export function shuttleFixture(facility, upstream) {
  const offset = upstream === 'conveyor' ? 24 : 0
  const storage = { id: 'SHUTTLE-STOCK', type: 'RACK_RESERVE', zone: 'STORAGE', pos: [10 + offset, 0.8, 12] }
  const pick = { id: 'SHUTTLE-PICK', type: 'PACK', zone: 'PACK', pos: [16 + offset, 0.8, 12] }
  const decant = { id: 'SHUTTLE-DECANT', type: 'RECEIVING', zone: 'RECEIVING', pos: [10 + offset, 0.8, 18] }
  const pallet = { id: 'SHUTTLE-PALLET', type: 'RECEIVING', zone: 'RECEIVING', pos: [12 + offset, 0, 18] }
  const shuttle = {
    id: 'shuttle-a', kind: 'shuttle-storage', storageLocation: storage.id, positionCount: 4,
    pickStations: [pick.id], decantStations: [{ location: decant.id, palletLocation: pallet.id }],
  }
  const { master, meta } = facility
  const sku = Object.keys(master.skus)[0]
  const standalone = upstream === 'conveyor' ? conveyorFixture(facility) : { facility, events: [] }
  const discharge = { id: 'BELT-OUT', type: 'PACK_BUILD', zone: 'PACK', pos: [pick.pos[0] + 6, pick.pos[1], pick.pos[2] + 4] }
  const components = (standalone.facility.meta.layout.components ?? []).map(component => component.id === 'outbound-belt'
    ? { ...component, fromLocation: pick.id, path: [pick.pos, [discharge.pos[0], pick.pos[1], pick.pos[2]], discharge.pos] } : component)
  const layout = { ...standalone.facility.meta.layout, components: [...components, shuttle] }
  const locations = { ...standalone.facility.master.locations, [storage.id]: storage, [pick.id]: pick, [decant.id]: decant, [pallet.id]: pallet,
    ...(upstream === 'conveyor' && { [discharge.id]: discharge }) }
  const at = meta.focusStart
  const component = { componentId: shuttle.id }
  const tote = 'shuttle-fixture-tote'
  const move = (id, ts, trip, from, to, pos) => ({
    id, ts: at + ts, type: 'ASRS_MOVE', system: 'WCS', actorId: tote, refs: component,
    fromLoc: from.id, toLoc: to.id, durMs: 4_000,
    payload: { trip, pos, path: [from.pos, to.pos], timeline: [0, 4_000] },
  })
  const events = [
    move('shuttle-retrieve', 1_000, 'retrieve', storage, pick, 0),
    { id: 'shuttle-carton', ts: at + 5_000, type: 'GTP_OPEN', system: 'WCS', actorId: 'shuttle-picker',
      refs: { ...component, lpn: 'shuttle-carton-01' }, toLoc: pick.id, payload: { pos: pick.pos } },
    move('shuttle-empty', 7_000, 'empty', pick, decant),
    { id: 'shuttle-decant', ts: at + 12_000, type: 'ASRS_DECANT', system: 'WCS', actorId: 'shuttle-decanter',
      refs: { ...component, sku, lpn: tote }, fromLoc: pallet.id, toLoc: storage.id, payload: { qty: 5, station: decant.id } },
    move('shuttle-store', 14_000, 'store', decant, storage, 1),
    ...standalone.events.map(event => event.type === 'CONVEY'
      ? { ...event, fromLoc: pick.id, actorId: 'shuttle-carton-01' } : event),
  ].sort((a, b) => a.ts - b.ts || a.id.localeCompare(b.id))
  const handling = events.filter(event => event.type === 'GTP_OPEN' || event.type === 'ASRS_DECANT').map(event => ({
    id: `handling-${event.id}`, type: event.type === 'GTP_OPEN' ? 'CARTON_OPEN' : 'DECANT', status: 'DONE',
    operatorId: event.actorId, fromLoc: event.fromLoc ?? event.toLoc, toLoc: event.toLoc, zone: locations[event.toLoc].zone,
    sku: event.refs.sku ?? '', qty: event.payload.qty ?? 0, eventIds: [event.id],
    assignedTs: event.ts - 1_000, startTs: event.ts - 1_000, endTs: event.ts, travelMs: 0, handleMs: 1_000,
  }))
  return {
    facility: {
      ...facility,
      meta: { ...meta, layout, layoutHash: layoutContentHash(layout), encoding: 'identity',
        counts: { ...meta.counts, locations: Object.keys(locations).length, events: events.length, handlingTasks: handling.length } },
      master: { ...master, locations, inventory: { ...master.inventory, [`${pallet.id}|${sku}`]: 20 },
        shuttleStorage: { [shuttle.id]: { totes: [{ id: tote, position: 0 }] } } },
    },
    events,
    handling,
  }
}
