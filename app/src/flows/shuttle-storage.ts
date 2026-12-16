import type { FlowModule, ReduceContext, ReducerSlice, TwinEvent, Vec3, WorldState } from '../contracts/replay'
import { readShuttleTrip, startShuttleTrip } from '../contracts/shuttle-state'
import { applyCommonMeta, applyMotion, creditHandling, ensureActor, mergeMeta } from './shared'

function operatorAtStation(world: WorldState, event: TwinEvent, context: ReduceContext, station: string) {
  const at = context.posOf(station)
  const operator = ensureActor(world, event.actorId!, 'WORKER', at)
  operator.pos = [...at]
  operator.visible = true
  operator.visibleUntil = undefined
  operator.move = undefined
  operator.renderPos = undefined
  operator.carriedBy = undefined
  applyCommonMeta(operator, event, context)
  return operator
}

const reduce: ReducerSlice = (world, event, context) => {
  switch (event.type) {
    case 'ASRS_MOVE': {
      const trip = readShuttleTrip(event)!
      const id = event.actorId!
      const storage = world.shuttleStorage!.get(event.refs.componentId!)!
      for (const landed of startShuttleTrip(storage, id, trip, event.ts)) delete world.actors[landed]
      const tote = applyMotion(world, { ...event, payload: { ...event.payload, kind: 'TOTE' } }, context)!
      tote.visibleUntil = trip.toPosition === undefined ? undefined : trip.endsAt
      mergeMeta(tote, { trip: trip.kind, componentId: event.refs.componentId, activity: `Moving to ${event.toLoc}` })
      return
    }
    case 'GTP_OPEN': {
      const station = event.toLoc!
      const operator = operatorAtStation(world, event, context, station)
      const cartonId = (event.payload?.cartonId ?? event.refs.lpn)!
      const carton = ensureActor(world, cartonId, 'CARTON', event.payload?.pos as Vec3)
      carton.pos = [...event.payload!.pos as Vec3]
      carton.visible = true
      carton.move = undefined
      carton.renderPos = undefined
      carton.carriedBy = undefined
      carton.service = event.payload?.service
      mergeMeta(operator, { station, activity: `Opening ${cartonId}`, handledUntil: event.ts + (event.durMs ?? 0) })
      mergeMeta(carton, { station, orderId: event.refs.orderId, lpn: cartonId, activity: `Open at ${station}` })
      return
    }
    case 'ASRS_DECANT': {
      const qty = event.payload!.qty!
      const station = event.payload!.station as string
      creditHandling(world, context, { locId: station, units: qty, handleMs: event.payload?.handleMs })
      const operator = operatorAtStation(world, event, context, station)
      mergeMeta(operator, { station, activity: `Decanted ${qty} × ${event.refs.sku}`, handledUntil: event.ts })
      return
    }
    case 'ASRS_STAFF': {
      const station = event.toLoc!
      if (event.payload?.present === true) {
        const operator = operatorAtStation(world, event, context, station)
        mergeMeta(operator, { station })
        return
      }
      const operator = world.actors[event.actorId!]
      if (operator?.meta?.station === station && !operator.move) {
        operator.visible = false
        delete operator.meta.station
      }
      return
    }
  }
}

export const shuttleStorage: FlowModule = {
  id: 'shuttle-storage',
  eventTypes: ['ASRS_MOVE', 'GTP_OPEN', 'ASRS_DECANT', 'ASRS_STAFF'],
  reduce,
}
