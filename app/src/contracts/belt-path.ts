import { identifier, positive, position, type BeltGeometry } from './component.ts'
import type { MasterData, TwinEvent, Vec3 } from './replay.ts'

const epsilon = 1e-6
const near = (a: Vec3, b: Vec3) => Math.hypot(a[0] - b[0], a[1] - b[1], a[2] - b[2]) <= 0.01

export function readBeltDimensions(name: string, value: Record<string, unknown>): Pick<BeltGeometry, 'width' | 'clearance'> {
  if (!positive(value.width) || !positive(value.clearance)) throw new Error(`${name}: provide a positive width and clearance`)
  return { width: value.width, clearance: value.clearance }
}

function validatePath(name: string, path: Vec3[], width: number): void {
  const turns = new Set<number>()
  let previousAxis: number | undefined
  for (let index = 1; index < path.length; index++) {
    const a = path[index - 1], b = path[index]
    const movesX = Math.abs(a[0] - b[0]) > epsilon
    const movesZ = Math.abs(a[2] - b[2]) > epsilon
    if (movesX === movesZ) throw new Error(`${name}: run ${index} must follow one horizontal axis`)
    const axis = movesX ? 0 : 2
    if (previousAxis !== undefined && axis !== previousAxis) turns.add(index - 1)
    if (previousAxis === axis && Math.sign(a[axis] - path[index - 2][axis]) !== Math.sign(b[axis] - a[axis])) {
      throw new Error(`${name}: run ${index} reverses direction`)
    }
    previousAxis = axis
  }

  for (let i = 1; i < path.length; i++) {
    const startTurn = turns.has(i - 1), endTurn = turns.has(i)
    if (!startTurn && !endTurn) continue
    const a = path[i - 1], b = path[i]
    const flat = Math.abs(a[0] - b[0]) + Math.abs(a[2] - b[2])
    const required = (Number(startTurn) + Number(endTurn)) * width / 2
    if (flat + epsilon < required || Math.abs(a[1] - b[1]) > epsilon) {
      throw new Error(`${name}: run ${i} needs a level landing wide enough for its turns`)
    }
  }
}

export class BeltPath {
  readonly geometry: BeltGeometry
  readonly from: string
  readonly to: string
  private readonly handoffs: readonly [Vec3, Vec3]

  constructor(name: string, from: unknown, to: unknown, path: unknown, dimensions: Pick<BeltGeometry, 'width' | 'clearance'>, locations: MasterData['locations']) {
    if (!identifier(from) || !Object.prototype.hasOwnProperty.call(locations, from)) throw new Error(`${name}: unknown fromLocation ${String(from)}`)
    if (!identifier(to) || !Object.prototype.hasOwnProperty.call(locations, to)) throw new Error(`${name}: unknown toLocation ${String(to)}`)
    if (from === to) throw new Error(`${name}: use distinct handoff locations`)
    if (!Array.isArray(path) || path.length < 2 || !path.every(point => position(point) && point[1] >= 0.12)) {
      throw new Error(`${name}: provide a finite path at or above 0.12 m`)
    }
    validatePath(name, path, dimensions.width)
    this.handoffs = [locations[from].pos, locations[to].pos]
    if (!near(path[0], this.handoffs[0])) throw new Error(`${name}: path endpoint must match handoff location ${from}`)
    if (!near(path[path.length - 1], this.handoffs[1])) throw new Error(`${name}: path endpoint must match handoff location ${to}`)
    this.geometry = { ...dimensions, path }
    this.from = from
    this.to = to
  }

  eventProblem(name: string, event: TwinEvent): string | undefined {
    if (event.fromLoc !== this.from || event.toLoc !== this.to) return `${name} expects handoff ${this.from} → ${this.to}`
    if (!identifier(event.actorId) || !['TOTE', 'CASE', 'CARTON', 'PALLET'].includes(event.payload?.kind ?? '')) {
      return `${name} needs a freight actor and kind`
    }
    const path = event.payload?.path
    if (path === undefined) return
    if (!Array.isArray(path) || path.length < 2 || !path.every(position)) return `${name} handoff path needs at least two finite positions`
    if (!near(path[0], this.handoffs[0]) || !near(path[path.length - 1], this.handoffs[1])) {
      return `${name} handoff path must start at ${this.from} and end at ${this.to}`
    }
  }

  withMotion(event: TwinEvent): TwinEvent {
    if (event.payload?.path !== undefined) return event
    return { ...event, payload: { ...event.payload, path: this.geometry.path } }
  }
}
