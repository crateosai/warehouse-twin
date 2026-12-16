/**
 * Reconstructing where one actor went, from the event log alone.
 *
 * This is pure runtime logic — no React, no three, no DOM — because it is data, not
 * drawing: the route is the polyline the generator baked into the motion events, and
 * reading it is the same kind of operation as folding them. Keeping it here means it can
 * be unit-tested and reused by an offline diagnostic, and the scene only has to render
 * what it returns.
 */

import type { Dataset, EventType, TwinEvent, Vec3 } from '../contracts/replay'

/**
 * Event types whose reducer repositions its actor. Mirrors `MOTION_EVENTS` in
 * generator/validate.py — the same idea of "this event moves somebody".
 */
const MOTION_EVENTS: ReadonlySet<EventType> = new Set<EventType>([
  'PICK_ASSIGN',
  'PICK_MOVE',
  'TOTE_TO_PACK',
  'PACK_START',
  'SORT_DIVERT',
  'LOAD_START',
  'LOAD_SCAN',
  'UNLOAD_START',
  'PUTAWAY_ASSIGN',
  'PUTAWAY_MOVE',
  'REPLEN_ASSIGN',
  'REPLEN_MOVE',
  'PALLETIZE',
  'TRUCK_ARRIVE_GATE',
  'TRUCK_DOCK',
  'TRUCK_DEPART',
])

/** A stop on the route: somewhere the actor actually did something. */
export interface RouteStop {
  ts: number
  pos: Vec3
  label: string
}

export interface RouteData {
  /** Every point of the actor's travel, in order. */
  points: Vec3[]
  /** Cumulative timestamps, one per point, for splitting travelled from remaining. */
  times: number[]
  stops: RouteStop[]
}

/**
 * Collect a single actor's whole route from the event log.
 *
 * A move's baked path is used when it has one; without it the move is a straight segment,
 * which is exactly how the runtime interpolates it.
 */
export function routeOf(dataset: Dataset, actorId: string, at?: number): RouteData {
  // Scope to the *task* the actor is on at this instant. A day's tasks all begin and end
  // at the same charge bay, so an unscoped route drew every trip as a spoke from one
  // point — a star centred on the bay, which says nothing about where the operator has
  // been. Scoping by wave was better but not enough: the wave schedule is lopsided, and
  // the last wave holds most of a late operator's day, so one wave was still most of the
  // star. A task is one tour, which is the thing a route is actually about.
  const task = currentTask(dataset, actorId, at)
  // A unit load's journey is not its own motion events. It is carried for most of it: a
  // case pallet is built across a dozen faces in several aisles while riding a pallet
  // jack, and the only leg it "owns" is the last one, to staging. Reading only its own
  // events drew a pallet's history as a single hop out of whichever aisle it happened to
  // finish in — which is exactly the wrong story, because the interesting thing about a
  // pallet is the spread of places its contents came from.
  //
  // So a freight route follows the *lineage*: any event naming this load, whoever was
  // carrying it at the time.
  const carried = dataset.events.some(
    (event) => event.refs.lpn === actorId && event.actorId !== actorId,
  )
  const owns = (event: TwinEvent) => {
    const mine = event.actorId === actorId || (carried && event.refs.lpn === actorId)
    if (!mine) return false
    // Events belonging to no task — parking, charging — are not work, and they were most
    // of what radiated.
    return task === undefined || taskKeyOf(event) === task
  }

  const points: Vec3[] = []
  const times: number[] = []
  const stops: RouteStop[] = []

  const pushPoint = (p: Vec3, ts: number) => {
    const last = points[points.length - 1]
    if (last && Math.abs(last[0] - p[0]) < 0.01 && Math.abs(last[2] - p[2]) < 0.01) return
    points.push(p)
    times.push(ts)
  }

  const posOf = (locId: string | undefined): Vec3 | undefined =>
    locId ? dataset.master.locations[locId]?.pos : undefined

  for (const event of dataset.events) {
    if (!owns(event)) continue

    if (MOTION_EVENTS.has(event.type) || (event.type === 'CONVEY' && event.refs.componentId)) {
      const path = event.payload?.path
      const duration = event.durMs ?? 0
      if (path && path.length > 1) {
        path.forEach((p, index) => {
          const at = event.ts + (duration * index) / (path.length - 1)
          pushPoint([p[0], p[1], p[2]], at)
        })
      } else {
        const from = posOf(event.fromLoc)
        const to = posOf(event.toLoc)
        if (from) pushPoint(from, event.ts)
        if (to) pushPoint(to, event.ts + duration)
      }
    }

    const stop = stopFor(event, posOf)
    if (stop) stops.push(stop)
  }

  return { points, times, stops }
}

/**
 * What piece of work an event belongs to.
 *
 * An order is the unit a tour is built around — one operator, one load, a run of faces —
 * so it identifies a tour better than the taskId, which is per line. A trailer's work is
 * its load.
 */
function taskKeyOf(event: TwinEvent): string | undefined {
  // Order first: a pick tour is one order across many faces, and its per-line taskIds
  // would fragment it. Then taskId — replenishment and putaway carry no order at all,
  // so they fell through to "no task", the scope collapsed to the whole day, and their
  // routes drew the charge-bay star this scoping exists to remove. Then the yard's own
  // units of work.
  return event.refs.orderId ?? event.refs.taskId ?? event.refs.loadId ?? event.refs.asnId
}

/**
 * The task this actor is on at `at`: the most recent one it was seen on, or its first if
 * `at` falls before it starts. Undefined when the actor has no tasks at all, in which
 * case the whole route is the right answer.
 */
function currentTask(dataset: Dataset, actorId: string, at?: number): string | undefined {
  let latest: string | undefined
  let earliest: string | undefined
  for (const event of dataset.events) {
    if (event.actorId !== actorId && event.refs.lpn !== actorId) continue
    const key = taskKeyOf(event)
    if (!key) continue
    if (earliest === undefined) earliest = key
    if (at === undefined || event.ts <= at) latest = key
    else break
  }
  // With no instant given, the first task is the representative one — the last task of a
  // day is often a single-line tail that says nothing about how the operator works.
  return at === undefined ? earliest : (latest ?? earliest)
}

function stopFor(
  event: TwinEvent,
  posOf: (locId: string | undefined) => Vec3 | undefined,
): RouteStop | undefined {
  const at = (locId: string | undefined, label: string): RouteStop | undefined => {
    const pos = posOf(locId)
    return pos ? { ts: event.ts, pos, label } : undefined
  }

  switch (event.type) {
    case 'PICK_CONFIRM':
      return at(
        event.fromLoc,
        `${event.payload?.qty ?? 0} × ${event.refs.sku ?? 'unit'} · ${event.payload?.pickType ?? 'EACH'}`,
      )
    case 'PUTAWAY_CONFIRM':
      return at(event.toLoc, `Put away ${event.payload?.qty ?? 0} × ${event.refs.sku ?? ''}`)
    case 'REPLEN_CONFIRM':
      return at(event.toLoc, `Replen ${event.payload?.qty ?? 0} × ${event.refs.sku ?? ''}`)
    default:
      return undefined
  }
}
