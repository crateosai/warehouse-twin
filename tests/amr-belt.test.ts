import { describe, expect, it } from 'vitest'
import { Matrix4, Vector3, type BoxGeometry, type Mesh } from 'three'
import { layoutOf } from '../app/src/config/layout'
import { buildBuilding } from '../app/src/scene/building'
import { TWIN_TOKENS, type Palette } from '../app/src/scene/palette'
import type { Dataset } from '../app/src/contracts/replay'

// The robot study's front end as the generator lays it out: the belt along the
// stations, up an incline that levels off for its turn over the main aisle, west and down a
// decline that levels off after its turn, and along the sorter in the old pack bay past its
// lanes.
type Point = [number, number, number]
const PATH: Point[] = [
  [74, 30.4, 0.9], [99, 30.4, 0.9], [104.6, 30.4, 3], [105, 30.4, 3],
  [105, 25.75, 3], [104.6, 25.75, 3], [99.4, 25.75, 0.9], [72.1, 25.75, 0.9],
]
const lane = (x: number, kind: string) => ({
  x, kind, door: null, top: 25.35, end: 19.95, width: 0.6, drop: 0.15, stand: [x, 19.45],
  pallets: [[x - 1, 18.45], [x + 1, 18.45]], palletSize: [1.2, 1],
})
const LANES = [98.3, 94.1, 89.9, 85.7, 81.5, 77.3, 73.1].map((x, k) =>
  lane(x, k < 5 ? 'destination' : k === 5 ? 'overflow' : 'hospital'),
)

function belt() {
  const data = {
    meta: {
      source: { kind: 'imported' },
      layout: {
        mode: 'inferred', buildingSize: [180, 12, 110], outline: [[0, 0], [180, 0], [180, 110], [0, 110]],
        amrModule: {
          blocks: [8, 13], pickWalkways: [88.25], sections: [], openings: [], extent: [68.75, 107.75, 30, 80],
          frontEnd: { stations: [], queues: [], belt: { width: 0.8, clearance: 2.6, path: PATH }, lanes: LANES, apronCorridor: 41.5 },
        },
      },
    },
    master: { facility: { size: [180, 12, 110] }, locations: {}, inventory: {} },
  } as unknown as Dataset
  const palette = Object.fromEntries(TWIN_TOKENS.map((token) => [token, 0x8899aa])) as Palette
  const { group } = buildBuilding(layoutOf(data), palette)
  group.updateMatrixWorld(true)
  const named = (name: string) => group.children.filter((n) => n.name === name) as Mesh[]
  return { beds: named('belt-bed'), rails: named('belt-rail') }
}

// A world point [x, height, z] in a box's own frame, with the box's half extents.
function inBox(mesh: Mesh, [x, y, z]: Point) {
  const p = new Vector3(x, y, z).applyMatrix4(new Matrix4().copy(mesh.matrixWorld).invert())
  const { width, height, depth } = (mesh.geometry as BoxGeometry).parameters
  return { p, half: [width / 2, height / 2, depth / 2] }
}

// On a bed's top face: within its outline (a tilted piece's top face ends 2 cm off its
// centreline point) and at its height.
function onBed(bed: Mesh, point: Point) {
  const { p, half } = inBox(bed, point)
  return Math.abs(p.x) <= half[0] + 0.03 && Math.abs(p.z) <= half[2] + 0.03 && Math.abs(p.y - half[1]) <= 0.01
}

// Over a bed: well inside its edges and near its height, where a rail would stand in a carton's way.
function overBed(bed: Mesh, point: Point) {
  const { p, half } = inBox(bed, point)
  return Math.abs(p.x) < half[0] - 0.01 && Math.abs(p.z) < half[2] - 0.01 && Math.abs(p.y) < 0.3
}

const along = (a: Point, b: Point) => (a[0] !== b[0] ? 0 : 1)

describe('the robot module takeaway belt', () => {
  it('lays belt under every stretch of its path, the turns and the span over the main aisle included', () => {
    const { beds } = belt()
    const gaps: string[] = []
    const check = (x: number, z: number, h: number) => {
      if (!beds.some((bed) => onBed(bed, [x, h, z]))) gaps.push(`${x.toFixed(2)},${z.toFixed(2)} at ${h.toFixed(2)}`)
    }
    for (let i = 0; i + 1 < PATH.length; i++) {
      const [a, b] = [PATH[i], PATH[i + 1]]
      const length = Math.abs(b[0] - a[0]) + Math.abs(b[1] - a[1])
      for (let d = 0.05; d < length; d += 0.1) {
        const t = d / length
        const [x, z, h] = [a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, a[2] + (b[2] - a[2]) * t]
        for (const off of [-0.35, 0, 0.35]) check(x + (along(a, b) ? off : 0), z + (along(a, b) ? 0 : off), h)
      }
    }
    // Each turn's square, out to its outer corner.
    for (let i = 1; i + 1 < PATH.length; i++) {
      if (along(PATH[i - 1], PATH[i]) === along(PATH[i], PATH[i + 1])) continue
      const [x, z, h] = PATH[i]
      for (const [u, v] of [[-0.35, -0.35], [-0.35, 0.35], [0.35, -0.35], [0.35, 0.35]]) check(x + u, z + v, h)
    }
    expect(gaps).toEqual([])
  })

  it('rails its edges without a rail across the belt, and opens the rail where a lane leaves', () => {
    const { beds, rails } = belt()
    expect(rails.length).toBeGreaterThan(0)
    const crossings: string[] = []
    // Along each rail's centreline and both its faces: a rail across a lane's mouth stands only
    // a few centimetres into the lane.
    for (const rail of rails) {
      const { width, depth } = (rail.geometry as BoxGeometry).parameters
      const [length, thick] = [Math.max(width, depth), Math.min(width, depth)]
      for (let s = -length / 2; s <= length / 2; s += 0.05) {
        for (const f of [-thick / 2, 0, thick / 2]) {
          const p = new Vector3(width > depth ? s : f, 0, width > depth ? f : s).applyMatrix4(rail.matrixWorld)
          if (beds.some((bed) => overBed(bed, [p.x, p.y, p.z]))) crossings.push(`${p.x.toFixed(2)},${p.z.toFixed(2)}`)
        }
      }
    }
    expect(crossings).toEqual([])
  })
})
