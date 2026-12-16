import type { TwinEvent } from './replay.ts'

export interface ShuttleOpening {
  totes: readonly { id: string; position: number }[]
}

export const shuttleTrips = {
  retrieve: ['storage', 'pick'],
  return: ['pick', 'storage'],
  supply: ['storage', 'decant'],
  store: ['decant', 'storage'],
  relocate: ['storage', 'storage'],
  transfer: ['pick', 'pick'],
  empty: ['pick', 'decant'],
} as const

export type ShuttleTripKind = keyof typeof shuttleTrips

export interface ShuttleTrip {
  kind: ShuttleTripKind
  fromPosition?: number
  toPosition?: number
  endsAt: number
}

export function readShuttleTrip(event: TwinEvent): ShuttleTrip | undefined {
  const kind = event.payload?.trip
  if (typeof kind !== 'string' || !Object.prototype.hasOwnProperty.call(shuttleTrips, kind)) return undefined
  const trip = kind as ShuttleTripKind
  const [from, to] = shuttleTrips[trip]
  const position = event.payload?.pos
  const destination = trip === 'relocate' ? event.payload?.to : position
  const duration = event.durMs
  if (duration === undefined || !Number.isSafeInteger(duration) || duration <= 0) return undefined
  if (from === 'storage' && !slot(position)) return undefined
  if (to === 'storage' && !slot(destination)) return undefined
  return {
    kind: trip,
    fromPosition: from === 'storage' ? position as number : undefined,
    toPosition: to === 'storage' ? destination as number : undefined,
    endsAt: event.ts + duration,
  }
}

export function slot(value: unknown): value is number {
  return typeof value === 'number' && Number.isSafeInteger(value) && value >= 0
}

export interface ShuttleState {
  readonly toteIndex: ReadonlyMap<string, number>
  positions: Float64Array
  incoming: Map<string, { position: number; at: number }>
}

export function openShuttle({ totes }: ShuttleOpening): ShuttleState {
  return {
    toteIndex: new Map(totes.map(({ id }, index) => [id, index])),
    positions: Float64Array.from(totes, tote => tote.position),
    incoming: new Map(),
  }
}

export function copyShuttle(state: ShuttleState): ShuttleState {
  return { ...state, positions: state.positions.slice(), incoming: new Map(state.incoming) }
}

export function startShuttleTrip(state: ShuttleState, tote: string, trip: ShuttleTrip, now: number): string[] {
  const landed: string[] = []
  for (const [id, arrival] of state.incoming) {
    if (arrival.at > now) continue
    state.positions[state.toteIndex.get(id)!] = arrival.position
    state.incoming.delete(id)
    landed.push(id)
  }
  state.positions[state.toteIndex.get(tote)!] = -1
  if (trip.toPosition !== undefined) state.incoming.set(tote, { position: trip.toPosition, at: trip.endsAt })
  return landed
}

export function shuttlePositionAt(state: ShuttleState, tote: string, time: number): number | undefined {
  const index = state.toteIndex.get(tote)
  if (index === undefined) return undefined
  const arrival = state.incoming.get(tote)
  if (arrival && arrival.at <= time) return arrival.position
  const position = state.positions[index]
  return position < 0 ? undefined : position
}
