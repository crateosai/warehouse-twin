import { identifier, position, record, type ComponentModule, type WarehouseComponent } from './component.ts'
import type { MasterData, TwinEvent } from './replay.ts'
import { readShuttleTrip, shuttleTrips, slot, type ShuttleOpening } from './shuttle-state.ts'
import { readShuttleGeometry, type ShuttleGeometry } from './shuttle-geometry.ts'

export const SHUTTLE_STORAGE = 'shuttle-storage'

export interface ShuttleComponent extends WarehouseComponent {
  kind: typeof SHUTTLE_STORAGE
  geometry?: ShuttleGeometry
}

export function isShuttleComponent(component: WarehouseComponent): component is ShuttleComponent {
  return component.kind === SHUTTLE_STORAGE
}

type PortKind = 'storage' | 'pick' | 'decant'
const actorId = (value: unknown): value is string => identifier(value) && !(value in Object.prototype)

function addPort(ports: Map<string, PortKind>, locations: MasterData['locations'], id: unknown, kind: PortKind, name: string): void {
  if (!identifier(id) || !Object.prototype.hasOwnProperty.call(locations, id)) throw new Error(`${name}: unknown ${kind} location ${String(id)}`)
  if (ports.has(id)) throw new Error(`${name}: ${id} is already a port`)
  ports.set(id, kind)
}

export function shuttleOpeningProblem(master: MasterData, components: ReadonlyMap<string, WarehouseComponent>, events: readonly TwinEvent[]): string | undefined {
  if (master.shuttleStorage === undefined) return
  if (!record(master.shuttleStorage)) return 'master.shuttleStorage must map component IDs to opening totes'
  const owners = new Map<string, string>()
  for (const [id, opening] of Object.entries(master.shuttleStorage)) {
    if (components.get(id)?.kind !== SHUTTLE_STORAGE) return `master.shuttleStorage: unknown shuttle-storage component ${id}`
    if (!record(opening) || !Array.isArray(opening.totes)) return `shuttle ${id}: opening stock needs a totes array`
    for (const row of opening.totes) {
      if (!record(row) || !actorId(row.id) || !slot(row.position)) return `shuttle ${id}: each opening tote needs an unambiguous actor ID and a position`
      const owner = owners.get(row.id)
      if (owner !== undefined) return `shuttle ${id}: tote ${row.id} already belongs to ${owner}`
      if (Object.prototype.hasOwnProperty.call(master.resources ?? {}, row.id) ||
        Object.prototype.hasOwnProperty.call(master.trailers ?? {}, row.id)) return `shuttle ${id}: tote ${row.id} is also a resource or trailer`
      owners.set(row.id, id)
    }
  }
  const operators = new Set(Object.keys(master.resources ?? {}))
  const cartons = new Set<string>()
  const staffedStations = new Set(events.filter(event => event.type === 'ASRS_STAFF').map(event => event.toLoc))
  const stationStaff = new Map<string, { operator: string; bank?: string }>()
  const staffStation = new Map<string, string>()
  for (const event of events) {
    if (event.type !== 'ASRS_MOVE' && event.actorId && owners.has(event.actorId) && event.type !== 'GTP_OPEN' && event.type !== 'ASRS_DECANT') {
      return `event ${event.id}: ${event.type} cannot move shuttle tote ${event.actorId}`
    }
    if (event.type !== 'ASRS_MOVE' && event.type !== 'ASRS_DECANT' && event.type !== 'GTP_OPEN' &&
      event.refs.lpn && owners.has(event.refs.lpn)) return `event ${event.id}: ${event.type} cannot use shuttle tote ${event.refs.lpn} as its load`
    const { cartonId, parentLpn, robot, by, cartons: loads } = event.payload ?? {}
    for (const reference of [parentLpn, robot, by]) {
      if (identifier(reference) && owners.has(reference)) return `event ${event.id}: ${event.type} cannot use shuttle tote ${reference} as an actor`
    }
    if (identifier(cartonId)) cartons.add(cartonId)
    if (Array.isArray(loads)) {
      for (const load of loads) {
        const lpn = record(load) ? load.lpn : load
        if (identifier(lpn)) cartons.add(lpn)
      }
    }
    if (event.type === 'ASRS_STAFF') {
      const station = event.toLoc!
      const operator = event.actorId!
      const bank = event.refs.componentId
      if (event.payload?.present) {
        if (stationStaff.has(station) || staffStation.has(operator)) return `event ${event.id}: ${operator} and ${station} need a free assignment`
        stationStaff.set(station, { operator, bank })
        staffStation.set(operator, station)
      } else {
        const assignment = stationStaff.get(station)
        if (assignment?.operator !== operator || assignment.bank !== bank) return `event ${event.id}: ${operator} was not assigned to ${station}`
        stationStaff.delete(station)
        staffStation.delete(operator)
      }
    }
    let workStation: string | undefined
    if (event.type === 'GTP_OPEN') workStation = event.toLoc
    if (event.type === 'ASRS_DECANT') workStation = event.payload?.station as string | undefined
    if (event.type === 'PICK_CONFIRM' && event.payload?.inventoryFrom) workStation = event.fromLoc
    if (workStation && staffedStations.has(workStation)) {
      const assignment = stationStaff.get(workStation)
      if (!assignment || assignment.operator !== event.actorId || (event.refs.componentId && assignment.bank !== event.refs.componentId)) {
        return `event ${event.id}: ${event.actorId} must be assigned to ${workStation}`
      }
    }
    if (event.type !== 'GTP_OPEN' && event.type !== 'ASRS_DECANT' && event.type !== 'ASRS_STAFF') continue
    if (identifier(event.actorId)) operators.add(event.actorId)
    const carton = cartonId ?? event.refs.lpn
    if (event.type === 'GTP_OPEN' && identifier(carton)) cartons.add(carton)
  }
  for (const tote of owners.keys()) {
    if (operators.has(tote) || cartons.has(tote)) return `shuttle tote ${tote} is also an operator or carton`
  }
  for (const carton of cartons) {
    if (operators.has(carton)) return `shuttle carton ${carton} is also an operator`
  }
}

type TotePlace = { location: string; slot?: number }
type Movement = { to: TotePlace; at: number; eventId: string }

function transitionProblem(
  opening: ShuttleOpening, events: readonly TwinEvent[], storage: string, positionCount: number,
): string | undefined {
  const occupied = new Map<number, string>()
  const places = new Map<string, TotePlace>()
  for (const { id, position: index } of opening.totes) {
    if (index >= positionCount) return `opening tote ${id} is outside the configured storage positions`
    const conflicting = occupied.get(index)
    if (conflicting !== undefined) return `opening position ${index} is occupied by both ${conflicting} and ${id}`
    occupied.set(index, id)
    places.set(id, { location: storage, slot: index })
  }
  const moves = new Map<string, Movement>()
  function settle(time: number): string | undefined {
    for (const [tote, move] of moves) {
      if (move.at > time) continue
      if (move.to.slot !== undefined) {
        const existing = occupied.get(move.to.slot)
        if (existing !== undefined) return `event ${move.eventId}: position ${move.to.slot} still holds ${existing} when ${tote} arrives`
        occupied.set(move.to.slot, tote)
      }
      places.set(tote, move.to)
      moves.delete(tote)
    }
  }
  for (const event of events) {
    if (event.type !== 'ASRS_MOVE' && event.type !== 'ASRS_DECANT') continue
    const problem = settle(event.ts)
    if (problem) return problem
    const tote = event.type === 'ASRS_MOVE' ? event.actorId! : event.refs.lpn!
    if (moves.has(tote)) return `event ${event.id}: ${tote} is already moving`
    const place = places.get(tote)
    if (!place) return `event ${event.id}: ${tote} is absent from opening stock`
    if (event.type === 'ASRS_DECANT') {
      if (place.location !== event.payload?.station) return `event ${event.id}: ${tote} is not at the decant station`
      continue
    }
    const trip = readShuttleTrip(event)!
    if (place.location !== event.fromLoc || place.slot !== trip.fromPosition) {
      return `event ${event.id}: ${tote} does not occupy the reported origin`
    }
    if (place.slot !== undefined) occupied.delete(place.slot)
    moves.set(tote, { to: { location: event.toLoc!, slot: trip.toPosition }, at: trip.endsAt, eventId: event.id })
  }
  return settle(Infinity)
}

export const shuttleStorage: ComponentModule = {
  kind: SHUTTLE_STORAGE,
  events: [
    { type: 'ASRS_MOVE', required: true }, { type: 'GTP_OPEN', required: true },
    { type: 'ASRS_DECANT', required: true }, { type: 'ASRS_STAFF', required: true },
  ],
  read(id, definition, locations): ShuttleComponent {
    const name = `shuttle ${id}`
    const { storageLocation, positionCount, pickStations, decantStations } = definition
    if (!slot(positionCount) || positionCount === 0) throw new Error(`${name}: positionCount must be a positive integer`)
    if (!Array.isArray(pickStations) || !Array.isArray(decantStations)) throw new Error(`${name}: needs pickStations and decantStations arrays`)
    const ports = new Map<string, PortKind>()
    const palletSources = new Map<string, string>()
    addPort(ports, locations, storageLocation, 'storage', name)
    for (const station of pickStations) addPort(ports, locations, station, 'pick', name)
    for (const station of decantStations) {
      if (!record(station) || !identifier(station.location) || !identifier(station.palletLocation) ||
        !Object.prototype.hasOwnProperty.call(locations, station.palletLocation)) throw new Error(`${name}: a decant station needs a named pallet location`)
      if (station.palletLocation === storageLocation) throw new Error(`${name}: decant pallet location must differ from storage`)
      addPort(ports, locations, station.location, 'decant', name)
      palletSources.set(station.location, station.palletLocation)
    }
    return {
      id,
      kind: SHUTTLE_STORAGE,
      geometry: readShuttleGeometry(id, definition.geometry, positionCount),
      eventProblem(event) {
        if (event.type === 'ASRS_STAFF') {
          const role = ports.get(event.toLoc ?? '')
          if ((role !== 'pick' && role !== 'decant') || !actorId(event.actorId) || typeof event.payload?.present !== 'boolean') {
            return `${name}: staffing needs an operator, a configured workstation, and a boolean presence`
          }
          return
        }
        if (event.type === 'GTP_OPEN') {
          if (ports.get(event.toLoc ?? '') !== 'pick') return `${name}: carton must open at a configured pick station`
          if (!actorId(event.actorId) || !actorId(event.payload?.cartonId ?? event.refs.lpn) || !position(event.payload?.pos)) {
            return `${name}: carton opening needs an operator, carton and position`
          }
          return
        }
        if (event.type === 'ASRS_DECANT') {
          const station = event.payload?.station
          const qty = event.payload?.qty
          if (!identifier(station) || !event.fromLoc || palletSources.get(station) !== event.fromLoc || event.toLoc !== storageLocation) {
            return `${name}: decant must connect the station's pallet location to storage`
          }
          if (!actorId(event.actorId) || !identifier(event.refs.sku) || !actorId(event.refs.lpn) || !slot(qty) || qty === 0) {
            return `${name}: decant needs an operator, SKU, tote and positive whole quantity`
          }
          const handleMs = event.payload?.handleMs
          if (handleMs !== undefined && !slot(handleMs)) return `${name}: decant handleMs must be whole nonnegative milliseconds`
          return
        }
        const trip = readShuttleTrip(event)
        if (!trip || !actorId(event.actorId)) return `${name}: invalid tote trip`
        const [from, to] = shuttleTrips[trip.kind]
        if (ports.get(event.fromLoc ?? '') !== from || ports.get(event.toLoc ?? '') !== to) return `${name}: ${trip.kind} has an invalid handoff`
        if ((trip.kind === 'transfer' && event.fromLoc === event.toLoc) ||
          (trip.kind === 'relocate' && trip.fromPosition === trip.toPosition)) return `${name}: ${trip.kind} needs distinct endpoints`
        if ((trip.fromPosition ?? 0) >= positionCount || (trip.toPosition ?? 0) >= positionCount) return `${name}: trip position is outside storage`
        const { path, timeline } = event.payload ?? {}
        if (!Array.isArray(path) || path.length < 2 || !path.every(position) || !Array.isArray(timeline)) return `${name}: trip needs a finite path and timeline`
      },
      bundleProblem(master, events) {
        if (!master.shuttleStorage || !Object.prototype.hasOwnProperty.call(master.shuttleStorage, id)) return `${name}: opening tote stock is missing`
        const opening = master.shuttleStorage[id]
        const problem = transitionProblem(opening, events, storageLocation as string, positionCount)
        return problem && `${name}: ${problem}`
      },
      withMotion: event => event,
    }
  },
}
