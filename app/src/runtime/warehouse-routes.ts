import type { Dataset, Vec3 } from '../contracts/replay'
import { layoutOf } from '../config/layout'

// Half-metre grid, with enough clearance for the modeled carts and workers.
export function warehouseRoutes(dataset: Dataset) {
  const layout = layoutOf(dataset)
  const [w, , d] = layout.size
  const bays = layout.bays ?? []
  const corners = new Set(layout.outline.map(([x, z]) => x + ',' + z))
  if (
    !bays.length ||
    layout.schematic ||
    corners.size !== 4 ||
    ![0, w].every((x) => [0, d].every((z) => corners.has(x + ',' + z))) ||
    layout.components?.size ||
    layout.models?.length ||
    layout.amrModule ||
    layout.pack ||
    layout.stage ||
    layout.receiving ||
    layout.yard
  )
    throw Error(
      'Motion needs a rectangular plan with mapped rack bays and clear aisles. Use the agent handoff for other layouts.',
    )
  const width = Math.floor(2 * w) + 1,
    depth = Math.floor(2 * d) + 1
  if (!Number.isSafeInteger(width * depth) || width * depth > 1000000 || w < 3 || d < 3)
    throw Error('Plan exceeds the local routing grid.')
  const floor = new Uint8Array(width * depth)
  for (let j = 2; j < depth - 2; j++) floor.fill(1, j * width + 2, (j + 1) * width - 2)
  for (const box of [...bays, ...(layout.fixtures ?? [])]) {
    const [x, , z] = box.position,
      [a, , b] = box.size
    const start = Math.max(0, Math.ceil(2 * x - a - 1.5)),
      end = Math.min(width, Math.floor(2 * x + a + 1.5) + 1)
    if (end <= start) continue
    for (
      let j = Math.max(0, Math.ceil(2 * z - b - 1.5));
      j <= Math.min(depth - 1, Math.floor(2 * z + b + 1.5));
      j++
    )
      floor.fill(0, j * width + start, j * width + end)
  }
  const point = (id: number): Vec3 => [(id % width) / 2, 0, Math.floor(id / width) / 2]
  const racks = new Map(bays.flatMap((b) => (b.locationIds ?? []).map((id) => [id, b] as const)))
  function face(id: string, robot: boolean) {
    const bay = racks.get(id)
    if (!bay) throw Error('Missing mapped rack for ' + id)
    const [x, , z] = bay.position,
      [a, , b] = bay.size
    const side = x < w / 2 ? 1 : -1
    const order = robot ? [-side, side] : [side, -side]
    for (const [u, v] of [
      ...order.map((sign) => [x + sign * (a / 2 + 1.25), z]),
      [x, z + b / 2 + 1.25],
      [x, z - b / 2 - 1.25],
    ]) {
      const i = Math.round(2 * u),
        j = Math.round(2 * v)
      if (i >= 0 && i < width && floor[j * width + i]) return j * width + i
    }
    throw Error('No clear pick face at ' + id)
  }
  const cache = new Map<string, Vec3[]>()
  function route(start: number, end: number) {
    const key = start + ':' + end
    const cached = cache.get(key)
    if (cached) return cached
    const prev = new Int32Array(floor.length).fill(-1)
    const q = new Int32Array(floor.length)
    q[0] = start
    prev[start] = start
    for (let i = 0, n = 1; i < n && prev[end] === -1; i++) {
      const id = q[i]
      for (const next of [id + width, id - width, id + 1, id - 1]) {
        if (!floor[next] || prev[next] !== -1) continue
        prev[next] = id
        q[n++] = next
      }
    }
    if (prev[end] === -1) throw Error('No clear aisle route between assigned bins.')
    const path = [point(end)]
    for (let id = end; id !== start; id = prev[id]) {
      const next = prev[id]
      if (next === start || id - next !== next - prev[next]) path.push(point(next))
    }
    path.reverse()
    if (cache.size < 1024) cache.set(key, path)

    return path
  }
  return { face, route }
}
