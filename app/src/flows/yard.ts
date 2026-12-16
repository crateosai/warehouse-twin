/**
 * Yard flow — trailer lifecycle from gate to door to departure.
 *
 * Owns door occupancy for both door groups. Whether a trailer is inbound or
 * outbound is a property of the trailer record, not of a separate flow.
 */

import type { EventType, FlowModule, ReducerSlice } from '../contracts/replay'
import { applyMotion, ensureActor, mergeMeta } from './shared'

const EVENT_TYPES = [
  'TRUCK_ARRIVE_GATE',
  'DOCK_ASSIGN',
  'TRUCK_DOCK',
  'TRUCK_DEPART',
] as const satisfies readonly EventType[]

const reduce: ReducerSlice = (draft, e, ctx) => {
  switch (e.type) {
    case 'TRUCK_ARRIVE_GATE': {
      const actorId = e.actorId ?? e.refs.trailerId
      if (!actorId) return
      const pos = e.toLoc ? ctx.posOf(e.toLoc) : e.fromLoc ? ctx.posOf(e.fromLoc) : [0, 0, 0]
      const truck = ensureActor(draft, actorId, 'TRUCK', pos as [number, number, number])
      truck.visible = true
      // Arriving is two manoeuvres like docking: forward to a set-up point on the road,
      // then reverse into the bay. The generator states which; assuming forwards drew the
      // rig backing in nose-first.
      truck.reversing = Boolean(e.payload?.reversing)
      const trailer = ctx.master.trailers[actorId]
      mergeMeta(truck, {
        trailerId: actorId,
        carrier: trailer?.carrier ?? e.payload?.carrier,
        direction: trailer?.direction,
        loadId: trailer?.loadId ?? e.refs.loadId,
        activity: 'At gate',
      })
      if (e.durMs) applyMotion(draft, e, ctx)
      return
    }

    case 'DOCK_ASSIGN': {
      const doorId = e.payload?.doorId ?? e.toLoc
      const trailerId = e.refs.trailerId ?? e.actorId
      if (doorId && trailerId) {
        draft.doorOccupied[doorId] = trailerId
        const truck = draft.actors[trailerId]
        if (truck) mergeMeta(truck, { doorId, activity: `Assigned ${doorId}` })
      }
      return
    }

    case 'TRUCK_DOCK': {
      const truck = applyMotion(draft, e, ctx)
      if (truck) {
        // The generator states the manoeuvre: driving to the set-up point is forwards,
        // backing onto the door is not.
        truck.reversing = Boolean(e.payload?.reversing)
        mergeMeta(truck, { activity: `Docked at ${e.payload?.doorId ?? e.toLoc ?? ''}`.trim() })
      }
      const doorId = e.payload?.doorId ?? e.toLoc
      const trailerId = e.refs.trailerId ?? e.actorId
      if (doorId && trailerId) draft.doorOccupied[doorId] = trailerId
      return
    }

    case 'TRUCK_DEPART': {
      const truck = applyMotion(draft, e, ctx)
      if (truck) {
        // Pulling off the door and driving out forwards — same facing as when it backed
        // in, so it drives away cab-first instead of spinning on the spot.
        truck.reversing = false
        mergeMeta(truck, { activity: 'Departing' })
        // The trailer leaves the site at the end of the *last* departure leg.
        // `visibleUntil` lets the scene keep drawing it while it drives to the gate and
        // drop it on arrival — hiding it early would make it vanish mid-yard.
        if (e.payload?.leaving) truck.visibleUntil = e.ts + (e.durMs ?? 0)
      }

      // Free the door on departure. Held by id so a re-dock cannot double-book it.
      const doorId = e.payload?.doorId ?? e.fromLoc
      const trailerId = e.refs.trailerId ?? e.actorId
      if (doorId && draft.doorOccupied[doorId] === trailerId) {
        draft.doorOccupied[doorId] = null
      }
      if (e.payload?.leaving) draft.totals.trucksDeparted += 1
      return
    }

    default:
      return
  }
}

export const yard: FlowModule = {
  id: 'yard',
  eventTypes: EVENT_TYPES,
  reduce,
}
