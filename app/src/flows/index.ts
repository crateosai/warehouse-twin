/**
 * The flow registry.
 *
 * One array lists the active flows; the runtime iterates it. Adding a flow means
 * adding a module here and nothing else.
 */

import { EVENT_TYPES, type EventType, type FlowModule, type ReducerSlice } from '../contracts/replay'
import { amr } from './amr'
import { cart } from './cart'
import { disruption } from './disruption'
import { equipment } from './equipment'
import { inbound } from './inbound'
import { outbound } from './outbound'
import { replen } from './replen'
import { sorter } from './sorter'
import { shuttleStorage } from './shuttle-storage'
import { yard } from './yard'

export const FLOWS: readonly FlowModule[] = [outbound, yard, inbound, replen, equipment, disruption, amr, sorter, shuttleStorage, cart]

/**
 * Event type -> the one flow that owns it.
 *
 * Built once and checked: two flows claiming the same event, or an event no flow
 * claims, is a programming error we want to hear about at module load rather than
 * as a silently dropped event mid-replay.
 */
export function buildOwnership(flows: readonly FlowModule[]): Map<EventType, FlowModule> {
  const owners = new Map<EventType, FlowModule>()
  for (const flow of flows) {
    for (const type of flow.eventTypes) {
      const existing = owners.get(type)
      if (existing) {
        throw new Error(
          `Flow registry conflict: "${type}" is claimed by both "${existing.id}" and "${flow.id}".`,
        )
      }
      owners.set(type, flow)
    }
  }
  for (const type of EVENT_TYPES) {
    if (!owners.has(type)) throw new Error(`Flow registry is missing an owner for "${type}"`)
  }
  return owners
}

export const EVENT_OWNER: ReadonlyMap<EventType, FlowModule> = buildOwnership(FLOWS)

/** All event types the registry handles. Used by the loader to reject unknown types. */
export const HANDLED_EVENT_TYPES: ReadonlySet<EventType> = new Set(EVENT_OWNER.keys())

/** Slice lookup by event type, resolved once per fold rather than per event. */
export const SLICE_FOR_EVENT: ReadonlyMap<EventType, ReducerSlice> = new Map(
  [...EVENT_OWNER.entries()].map(([type, flow]) => [type, flow.reduce]),
)

export { amr, equipment, inbound, outbound, replen, yard }
