/**
 * AMR flow: collaborative robots, and the people who load and unload them.
 *
 * A robot's own events move it and say what it is doing. An induct or a drop-off is the
 * station person's event and names the robot: an induct puts the shipping cartons on it, one
 * per order in its slot; a drop-off takes them off where the robot stands, and each then goes
 * onto its pallet by the outbound flow's `PALLETIZE`, as a packed carton does. Picks into a
 * robot stay `PICK_CONFIRM`s, owned by the outbound flow, which reads the robot from the
 * payload so the carton rides the robot rather than the person.
 */

import type { AmrState, EventType, FlowModule, ReducerSlice, RobotTop } from '../contracts/replay'
import { applyCommonMeta, applyMotion, ensureActor, mergeMeta } from './shared'

const EVENT_TYPES = ['AMR_MOVE', 'AMR_STATE', 'AMR_INDUCT', 'AMR_DROPOFF'] as const satisfies readonly EventType[]

const ACTIVITY: Partial<Record<AmrState, string>> = {
  serve: 'Being picked into',
  idle: 'Job done',
}

interface CartonOnRobot {
  lpn: string
  orderId?: string
  slot?: number
  service?: 'EXPRESS' | 'STANDARD' | 'ECONOMY'
}

const reduce: ReducerSlice = (draft, e, ctx) => {
  switch (e.type) {
    case 'AMR_MOVE': {
      const robot = applyMotion(draft, e, ctx)
      if (!robot) return
      robot.amrState = 'travel'
      robot.amrStateUntil = undefined
      // Whoever was picking into it is done with it.
      const picker = robot.meta?.picker ? draft.actors[String(robot.meta.picker)] : undefined
      if (picker && picker.meta?.robot === robot.id) mergeMeta(picker, { robot: '' })
      mergeMeta(robot, { activity: `To ${e.toLoc ?? ''}`.trim(), picker: '' })
      return
    }

    case 'AMR_STATE': {
      if (!e.actorId) return
      const robot = ensureActor(draft, e.actorId, 'AMR', e.fromLoc ? ctx.posOf(e.fromLoc) : [0, 0, 0])
      const state = e.payload?.amrState as AmrState | undefined
      if (!state) return
      robot.amrState = state
      robot.amrStateUntil = e.durMs ? e.ts + e.durMs : undefined
      if (state === 'idle') robot.carrying = false
      mergeMeta(robot, { activity: ACTIVITY[state] ?? state })
      const picker = typeof e.payload?.picker === 'string' ? e.payload.picker : undefined
      if (state === 'serve' && picker) {
        mergeMeta(robot, { picker })
        const person = draft.actors[picker]
        if (person) mergeMeta(person, { robot: robot.id })
      }
      return
    }

    case 'AMR_INDUCT':
    case 'AMR_DROPOFF': {
      const robotId = e.payload?.robot
      if (typeof robotId !== 'string') return
      const at = e.toLoc ?? e.fromLoc
      const robot = draft.actors[robotId] ?? ensureActor(draft, robotId, 'AMR', at ? ctx.posOf(at) : [0, 0, 0])
      const loading = e.type === 'AMR_INDUCT'
      robot.amrState = loading ? 'induct' : 'unload'
      robot.amrStateUntil = e.ts + (e.durMs ?? 0)
      const top = e.payload?.robotTop as RobotTop | undefined
      if (top) mergeMeta(robot, { robotTop: top })
      const cartons = (e.payload?.cartons ?? []) as CartonOnRobot[]
      // The robot's card: its mission from induct, the cartons aboard, the day's
      // missions and cartons delivered.
      const station = at?.replace(/-OP$/, '')
      if (loading) {
        mergeMeta(robot, {
          mission: e.refs.taskId,
          missionStart: e.ts,
          station,
          cartons: cartons.map((c) => ({ lpn: c.lpn, orderId: c.orderId, service: c.service })),
          missionLines: 0,
          missionUnits: 0,
        })
      } else {
        mergeMeta(robot, {
          missionsDone: Number(robot.meta?.missionsDone ?? 0) + 1,
          cartonsDelivered: Number(robot.meta?.cartonsDelivered ?? 0) + cartons.length,
          cartons: [],
          mission: '',
        })
      }
      if (loading) {
        robot.carrying = true
        for (const carton of cartons) {
          const unit = ensureActor(draft, carton.lpn, 'CARTON', robot.pos)
          unit.visible = true
          unit.carriedBy = robotId
          unit.carriedSlot = carton.slot ?? 0
          if (carton.service) unit.service = carton.service
          mergeMeta(unit, { orderId: carton.orderId, activity: `On ${robotId}` })
        }
      } else {
        // Off the robot, held beside it until its own move onto the belt.
        for (const carton of cartons) {
          const unit = draft.actors[carton.lpn]
          if (!unit) continue
          unit.carriedBy = undefined
          unit.carriedSlot = undefined
          unit.move = undefined
          unit.pos = [robot.pos[0], 0.6, robot.pos[2]]
          mergeMeta(unit, { activity: `Off ${robotId}` })
        }
      }
      mergeMeta(robot, { activity: loading ? 'Being loaded' : 'Being unloaded' })
      // The person stands beside the robot, at the induct's stand. Placed rather than moved:
      // an inductor already there when the work came has no walk to say where they are.
      if (e.actorId && at) {
        const person = ensureActor(draft, e.actorId, 'WORKER', ctx.posOf(at))
        person.visible = true
        applyCommonMeta(person, e, ctx)
        const count = loading ? 'cartonsOn' : 'cartonsOff'
        mergeMeta(person, {
          activity: loading ? `Loading ${robotId}` : `Unloading ${robotId}`,
          station,
          robot: robotId,
          handledUntil: e.ts + (e.durMs ?? 0),
          [count]: Number(person.meta?.[count] ?? 0) + cartons.length,
        })
      }
      return
    }
  }
}

export const amr: FlowModule = {
  id: 'amr',
  eventTypes: EVENT_TYPES,
  reduce,
}
