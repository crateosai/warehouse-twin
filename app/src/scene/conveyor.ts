import * as THREE from 'three'
import type { BeltGeometry, WarehouseComponent } from '../contracts/component'
import type { Vec3 } from '../contracts/replay'
import type { Palette } from './palette'

type BeltPoint = [number, number, number]
interface RailOpening { x: number; z: number; width: number }

interface BeltBox {
  size: Vec3
  position: Vec3
  rotation: Vec3
  roughness: number
  token: 'sorter' | 'conveyor'
  name: string
}

function describeConveyor(
  { width, clearance, path: centerline }: BeltGeometry,
  emit: (box: BeltBox) => void,
  openings: readonly RailOpening[],
  edge: 'raised' | 'flush' = 'raised',
): void {
  const path: BeltPoint[] = centerline.map(([x, y, z]) => [x, z, y])
  const half = width / 2
  const RAIL = 0.06
  // Transfer decks accept loads from the side, including at right-angle junctions.
  const railTop = edge === 'flush' ? -0.01 : 0.1
  // Path points are [x, z, top height]: a run's axis is whichever of x and z changes along it.
  const alongX = (a: BeltPoint, b: BeltPoint) => Math.abs(b[0] - a[0]) >= Math.abs(b[1] - a[1])
  const runLength = (a: BeltPoint, b: BeltPoint) => Math.abs(b[0] - a[0]) + Math.abs(b[1] - a[1])
  // The point `d` along a run from `a` towards `b`, on the run's own slope.
  const toward = (a: BeltPoint, b: BeltPoint, d: number): BeltPoint => {
    const t = d / runLength(a, b)
    return [a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, a[2] + (b[2] - a[2]) * t]
  }
  // A box from one centreline point to another, `across` to one side of the line with its
  // top `top` above it. Built along the run's own axis and tilted once.
  const piece = (
    a: BeltPoint, b: BeltPoint, across: number, size: [number, number], top: number,
    token: 'sorter' | 'conveyor', name: string,
  ) => {
    const x = alongX(a, b)
    const [lo, hi] = (x ? a[0] <= b[0] : a[1] <= b[1]) ? [a, b] : [b, a]
    const flat = x ? hi[0] - lo[0] : hi[1] - lo[1]
    if (flat < 1e-6) return
    const rise = hi[2] - lo[2]
    const len = Math.hypot(flat, rise)
    const tilt = Math.atan2(rise, flat)
    emit({
      size: x ? [len, size[1], size[0]] : [size[0], size[1], len],
      rotation: x ? [0, 0, tilt] : [-tilt, 0, 0],
      position: [(lo[0] + hi[0]) / 2 + (x ? 0 : across), (lo[2] + hi[2]) / 2 + top - size[1] / 2,
        (lo[1] + hi[1]) / 2 + (x ? across : 0)],
      token, name, roughness: 0.55,
    })
  }
  // A run of belt: its bed, a rail along each edge except where a chute leaves that edge,
  // and legs to the floor wherever a truck could not pass under it anyway. A cut is a span
  // of distance along the run.
  const run = (a: BeltPoint, b: BeltPoint, w: number, cuts: { side: number; span: [number, number] }[] = []) => {
    const length = runLength(a, b)
    if (length < 1e-6) return
    piece(a, b, 0, [w, 0.12], 0, 'sorter', 'belt-bed')
    for (const side of [-1, 1]) {
      let from = 0
      const spans = cuts.filter((c) => c.side === side).map((c) => c.span).sort((p, q) => p[0] - q[0])
      for (const [c0, c1] of [...spans, [length, length]]) {
        const to = Math.min(c0, length)
        if (to > from) piece(toward(a, b, from), toward(a, b, to), side * (w / 2 + RAIL / 2), [RAIL, 0.16], railTop, 'conveyor', 'belt-rail')
        from = Math.max(from, c1)
      }
    }
    const x = alongX(a, b)
    const count = Math.max(1, Math.round(length / 2.4))
    for (let i = 0; i <= count; i++) {
      const [px, pz, top] = toward(a, b, (length * i) / count)
      if (top >= clearance) continue
      for (const side of [-1, 1]) {
        const h = top - 0.12
        if (h <= 0) continue
        const off = side * (w / 2 - 0.05)
        emit({ size: [0.06, h, 0.06], rotation: [0, 0, 0], position: [px + (x ? 0 : off), h / 2, pz + (x ? off : 0)],
          name: 'belt-leg', token: 'conveyor', roughness: 0.5 })
      }
    }
  }
  // Where a sort lane leaves a run along x, that edge's rail stops for the lane and its own
  // rails.
  const laneCuts = (a: BeltPoint, b: BeltPoint) => {
    if (!alongX(a, b)) return []
    return openings.flatMap((opening) => {
      const side = Math.abs(opening.z - (a[1] - half)) < 1e-3 ? -1 : Math.abs(opening.z - (a[1] + half)) < 1e-3 ? 1 : 0
      if (!side || opening.x < Math.min(a[0], b[0]) || opening.x > Math.max(a[0], b[0])) return []
      const at = Math.abs(opening.x - a[0])
      const reach = opening.width / 2 + RAIL
      return [{ side, span: [at - reach, at + reach] as [number, number] }]
    })
  }

  const turns = new Set<number>()
  for (let i = 1; i + 1 < path.length; i++) {
    if (alongX(path[i - 1], path[i]) !== alongX(path[i], path[i + 1])) turns.add(i)
  }
  // A turn's square is its own, so the runs either side of it stop at its edges, and a
  // level landing half a width long lies wholly inside it.
  for (let i = 0; i + 1 < path.length; i++) {
    const [t0, t1] = [turns.has(i) ? half : 0, turns.has(i + 1) ? half : 0]
    if (runLength(path[i], path[i + 1]) - t0 - t1 < 1e-6) continue
    const a = toward(path[i], path[i + 1], t0)
    const b = toward(path[i + 1], path[i], t1)
    run(a, b, width, laneCuts(a, b))
  }
  // Each turn: a flat square of belt, railed on the two sides it neither comes in by nor
  // goes out by.
  for (const i of turns) {
    const [cx, cz, top] = path[i]
    const [ix, iz] = [Math.sign(cx - path[i - 1][0]), Math.sign(cz - path[i - 1][1])]
    const [ox, oz] = [Math.sign(path[i + 1][0] - cx), Math.sign(path[i + 1][1] - cz)]
    const at = (u: number, v: number): BeltPoint => [cx + u, cz + v, top]
    const r = half + RAIL / 2
    piece(at(-ix * half, -iz * half), at(ix * half, iz * half), 0, [width, 0.12], 0, 'sorter', 'belt-bed')
    // Across the way in, from the outer corner to the rail of the run going out.
    piece(at(-ox * (half + RAIL), -oz * (half + RAIL)), at(ox * half, oz * half), (ix + iz) * r, [RAIL, 0.16], railTop, 'conveyor', 'belt-rail')
    // Behind the way out, from the rail of the run coming in to the outer corner.
    piece(at(-ix * half, -iz * half), at(ix * (half + RAIL), iz * (half + RAIL)), -(ox + oz) * r, [RAIL, 0.16], railTop, 'conveyor', 'belt-rail')
  }
  // The raised span stands on posts: one under each raised turn, and one under each other
  // raised point of the path that no post already stands near.
  const raised = path.map((p, i) => ({ p, turn: turns.has(i) })).filter(({ p }) => p[2] >= clearance)
  const posts: BeltPoint[] = []
  for (const { p } of [...raised.filter((r) => r.turn), ...raised.filter((r) => !r.turn)]) {
    if (posts.some((q) => runLength(p, q) < width + 0.2)) continue
    posts.push(p)
    const h = p[2] - 0.12
    if (h <= 0) continue
    emit({ size: [0.16, h, 0.16], rotation: [0, 0, 0], position: [p[0], h / 2, p[1]],
      name: 'belt-post', token: 'conveyor', roughness: 0.5 })
  }
}

function beltMaterial(palette: Palette, token: BeltBox['token'], roughness: number) {
  return new THREE.MeshStandardMaterial({ color: palette[token], roughness, metalness: 0.02 })
}

export function addConveyor(
  geometry: BeltGeometry, palette: Palette, add: (mesh: THREE.Mesh, token: keyof Palette) => void,
  openings: readonly RailOpening[] = [],
): void {
  describeConveyor(geometry, box => {
    const mesh = new THREE.Mesh(new THREE.BoxGeometry(...box.size), beltMaterial(palette, box.token, box.roughness))
    mesh.position.set(...box.position)
    mesh.rotation.set(...box.rotation)
    mesh.name = box.name
    add(mesh, box.token)
  }, openings)
}

const EQUIPMENT_TILE_METRES = 24

export function addEquipmentBatches(
  components: Iterable<WarehouseComponent>, palette: Palette, add: (mesh: THREE.Mesh, token: keyof Palette) => void,
  edge: 'raised' | 'flush' = 'raised',
): void {
  const groups = new Map<string, { token: BeltBox['token']; roughness: number; matrices: THREE.Matrix4[] }>()
  const transform = new THREE.Object3D()
  for (const component of components) {
    for (const belt of component.belts ?? []) {
      describeConveyor(belt, box => {
        const tile = [box.position[0], box.position[2]].map(value => Math.floor(value / EQUIPMENT_TILE_METRES)).join(',')
        const key = `${tile}:${box.token}:${box.roughness}`
        let group = groups.get(key)
        if (!group) {
          group = { token: box.token, roughness: box.roughness, matrices: [] }
          groups.set(key, group)
        }
        transform.position.set(...box.position)
        transform.rotation.set(...box.rotation)
        transform.scale.set(...box.size)
        transform.updateMatrix()
        group.matrices.push(transform.matrix.clone())
      }, [], edge)
    }
  }

  if (!groups.size) return
  const cube = new THREE.BoxGeometry(1, 1, 1)
  const materials = new Map<string, THREE.MeshStandardMaterial>()
  for (const [key, { token, roughness, matrices }] of groups) {
    const materialKey = `${token}:${roughness}`
    let shared = materials.get(materialKey)
    if (!shared) {
      shared = beltMaterial(palette, token, roughness)
      materials.set(materialKey, shared)
    }
    const mesh = new THREE.InstancedMesh(cube, shared, matrices.length)
    matrices.forEach((matrix, index) => mesh.setMatrixAt(index, matrix))
    mesh.computeBoundingBox()
    mesh.boundingSphere = mesh.boundingBox!.getBoundingSphere(new THREE.Sphere())
    mesh.name = `equipment-batch:${key}`
    add(mesh, token)
  }
}
