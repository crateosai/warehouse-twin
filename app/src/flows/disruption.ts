/**
 * Disruption flow — what went wrong, and when.
 *
 * A disruption has no actor and no motion: it is a window during which some part of the
 * building could not be used. It is a flow anyway, because the alternative is the app
 * being told about the scenario out of band, and then the replay and its own causes come
 * from two different places and can disagree.
 *
 * The reducer keeps the active set on `world.disruptions` so a view can band the timeline,
 * mark the place, and say plainly why the dock is backing up.
 *
 * NOT YET READ BY ANYTHING. This paragraph used to describe that view in the present
 * tense, and no such view exists: nothing in `ui/` or `scene/` touches `world.disruptions`,
 * and `activeAt` below has no caller. Three shipped scenarios are disruptions — a door out
 * at midday, a carrier ninety minutes late, two pickers off sick — and the replay shows a
 * building quietly having a worse day for no stated reason. Which is precisely the failure
 * mode the old paragraph named: a disruption the viewer cannot see is indistinguishable
 * from the simulation misbehaving.
 *
 * The read side is kept rather than deleted because the write side is correct and the gap
 * is a missing surface, not a wrong design. It is tracked as such in docs/decisions.md.
 */

import type { EventType, FlowModule, ReducerSlice } from '../contracts/replay'

const EVENT_TYPES = ['DISRUPTION'] as const satisfies readonly EventType[]

export interface ActiveDisruption {
  id: string
  kind: string
  target: string
  startMs: number
  endMs: number
  description: string
}

const reduce: ReducerSlice = (draft, e) => {
  if (e.type !== 'DISRUPTION') return

  const id = e.refs.taskId ?? `${e.payload?.kind}-${e.ts}`
  const startMs = (e.payload?.startMs as number) ?? e.ts
  const endMs = (e.payload?.endMs as number) ?? e.ts + (e.durMs ?? 0)

  // Recorded on the world rather than accumulated in a side channel, so a scrub backwards
  // clears it the same way every other piece of state does: the fold owns it.
  draft.disruptions ??= []
  if (!draft.disruptions.some((d) => d.id === id)) {
    draft.disruptions.push({
      id,
      kind: String(e.payload?.kind ?? 'unknown'),
      target: String(e.payload?.target ?? '*'),
      startMs,
      endMs,
      description: String(e.payload?.description ?? ''),
    })
  }
}

export const disruption: FlowModule = {
  id: 'disruption',
  eventTypes: EVENT_TYPES,
  reduce,
}

/** Those in force at an instant. The view asks per frame; the list is tiny. */
export function activeAt(all: ActiveDisruption[] | undefined, t: number): ActiveDisruption[] {
  if (!all?.length) return []
  return all.filter((d) => d.startMs <= t && t < d.endMs)
}
