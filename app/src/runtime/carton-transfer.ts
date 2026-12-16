import type { Dataset, TwinEvent, Vec3, WorldState } from '../contracts/replay'
import { clamp01, lerp } from './motion'

interface Handoff {
  start: number
  end: number
  operator: string
  carton: string
  station: Vec3
  belt: Vec3
}

// Index by second so seeking costs only the number of concurrent transfers.
export function indexHandoffs({ events, handling, master }: Dataset) {
  const buckets = new Map<number, Handoff[]>()
  const closing = new Map<string, TwinEvent>()
  const rides = new Map<string, TwinEvent>()
  for (const event of events) {
    if (event.type === 'CARTONIZE' && event.payload?.modeledHandoff === 'counter-to-belt')
      closing.set(event.id, event)
    if (event.type === 'CONVEY' && event.actorId) rides.set(`${event.actorId}:${event.ts}`, event)
  }
  if (!closing.size) return buckets
  for (const task of handling) {
    if (task.type !== 'CARTON_CLOSE' || !task.lpn) continue
    const close = closing.get(task.eventIds[0])
    const ride = rides.get(`${task.lpn}:${task.endTs}`)
    const belt = ride?.payload?.path?.[0]
    const station = master.locations[task.fromLoc]?.pos
    if (
      !station ||
      !belt ||
      !close ||
      !ride ||
      close.actorId !== task.operatorId ||
      close.refs.lpn !== task.lpn ||
      close.toLoc !== task.fromLoc ||
      ride.fromLoc !== task.fromLoc ||
      ride.ts !== task.endTs ||
      close.ts !== task.endTs ||
      task.startTs >= task.endTs
    )
      continue
    const handoff = {
      start: Math.max(task.startTs, task.endTs - 6000),
      end: task.endTs,
      operator: task.operatorId,
      carton: task.lpn,
      station,
      belt,
    }
    for (let second = Math.floor(handoff.start / 1000); second <= Math.floor(handoff.end / 1000); second++) {
      const group = buckets.get(second) ?? []
      group.push(handoff)
      buckets.set(second, group)
    }
  }
  return buckets
}

function phase(t: number, from: number, to: number) {
  const u = clamp01((t - from) / (to - from))
  return u * u * (3 - 2 * u)
}

export function poseHandoffs(world: WorldState, buckets: ReturnType<typeof indexHandoffs>) {
  for (const h of buckets.get(Math.floor(world.t / 1000)) ?? []) {
    if (world.t < h.start || world.t >= h.end) continue
    const worker = world.actors[h.operator],
      box = world.actors[h.carton]
    if (!worker?.visible || !box?.visible || box.kind !== 'CARTON') continue
    const t = (world.t - h.start) / (h.end - h.start)
    const [x, y, z] = box.pos
    const [bx, by, bz] = h.belt
    const [sx, sy, sz] = h.station
    const approach = phase(t, 0, 0.22),
      lift = phase(t, 0.24, 0.34),
      turn = phase(t, 0.34, 0.63)
    const carry = phase(t, 0.36, 0.7),
      lower = phase(t, 0.7, 0.79),
      back = phase(t, 0.8, 1)
    const yaw = (x < bx ? 1 : -1) * Math.PI * (turn + back)
    const reach = 0.54
    const wx = lerp(lerp(lerp(sx, x, approach), bx, carry), sx, back)
    const wz = lerp(lerp(lerp(sz, z - reach, approach), bz + reach, carry), sz, back)
    const walk =
      Math.abs(sx - x) * approach +
      Math.hypot(x - bx, z - bz - 2 * reach) * carry +
      Math.abs(sz - bz - reach) * back
    const raised = lift - lower
    worker.renderPos = [wx, sy, wz]
    worker.handoffPose = {
      yaw,
      reach: 0.94 * (phase(t, 0.15, 0.24) - phase(t, 0.79, 0.87)) + 0.36 * raised,
      stride: 0.28 * Math.sin((walk * 2 * Math.PI) / 1.35) * Math.sin(Math.PI * t),
    }
    if (t >= 0.24 && t < 0.79) {
      box.renderPos = [wx + Math.sin(yaw) * reach, lerp(y, by, lower) + 0.23 * raised, wz + Math.cos(yaw) * reach]
      box.handoffPose = { yaw, reach: 0, stride: 0 }
    } else if (t >= 0.79) box.renderPos = [...h.belt]
  }
  return world
}
