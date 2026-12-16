import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { expect, it } from 'vitest'
import { AMR_NODES } from '../app/src/scene/models'

/**
 * The robot is built by `scripts/build-amr-model.py` and may be rebuilt
 * in a newer Blender. What has to survive a rebuild is checked here: the part names the scene
 * splits it by, the floor and the forward axis, the size, and the triangle budget. Bytes are
 * not compared, so a rebuild that changes nothing a viewer can see still passes.
 */

interface Node { name: string; mesh?: number; children?: number[]; translation?: number[]; rotation?: number[]; scale?: number[] }
interface Gltf {
  scenes: { nodes: number[] }[]
  nodes: Node[]
  meshes: { primitives: { attributes: Record<string, number>; indices?: number }[] }[]
  accessors: { count: number; min?: number[]; max?: number[] }[]
}

const glb = readFileSync(process.env.TWIN_AMR_MODEL ?? fileURLToPath(new URL('../app/public/models/amr.glb', import.meta.url)))
const gltf: Gltf = JSON.parse(glb.subarray(20, 20 + glb.readUInt32LE(12)).toString('utf8'))
const tops = gltf.scenes[0].nodes.map((index) => gltf.nodes[index])

type Box = { lo: number[]; hi: number[]; triangles: number }

function measure(node: Node, offset = [0, 0, 0], box: Box = { lo: [Infinity, Infinity, Infinity], hi: [-Infinity, -Infinity, -Infinity], triangles: 0 }): Box {
  // The exporter bakes every transform into the geometry; a rotation or scale here would make
  // the bounds below wrong, so it is a failure rather than something to compose.
  expect(node.rotation ?? [0, 0, 0, 1]).toEqual([0, 0, 0, 1])
  expect(node.scale ?? [1, 1, 1]).toEqual([1, 1, 1])
  const at = (node.translation ?? [0, 0, 0]).map((v, i) => v + offset[i])
  if (node.mesh !== undefined) {
    for (const primitive of gltf.meshes[node.mesh].primitives) {
      const position = gltf.accessors[primitive.attributes.POSITION]
      for (let i = 0; i < 3; i++) {
        box.lo[i] = Math.min(box.lo[i], position.min![i] + at[i])
        box.hi[i] = Math.max(box.hi[i], position.max![i] + at[i])
      }
      box.triangles += (primitive.indices === undefined ? position.count : gltf.accessors[primitive.indices].count) / 3
    }
  }
  for (const child of node.children ?? []) measure(gltf.nodes[child], at, box)
  return box
}

const part = (name: string) => measure(tops.find((node) => node.name === name)!)

it('has exactly the parts the scene splits a robot into', () => {
  expect(tops.map((node) => node.name).sort()).toEqual([...AMR_NODES].sort())
})

it('stands on the floor, faces +z, and fits the warehouse demo', () => {
  // It stands on its wheels; the drive body rides clear of the floor.
  expect(part('leftWheel').lo[1]).toBeCloseTo(0, 3)
  expect(part('rightWheel').lo[1]).toBeCloseTo(0, 3)
  const chassis = part('chassis')
  expect(chassis.lo[1]).toBeGreaterThan(0.02)
  // Keep the base and mast within the dimensions the demo was built around.
  expect(chassis.hi[0] - chassis.lo[0]).toBeGreaterThan(0.52)
  expect(chassis.hi[0] - chassis.lo[0]).toBeLessThan(0.54)
  expect(chassis.hi[2] - chassis.lo[2]).toBeGreaterThan(0.58)
  expect(chassis.hi[2] - chassis.lo[2]).toBeLessThan(0.62)
  expect(chassis.hi[1]).toBeGreaterThan(1.46)
  expect(chassis.hi[1]).toBeLessThan(1.5)
  // The mast is at the front, so the e-stop, the highest point, is forward of centre; the
  // tray rides behind it.
  const tray = part('tray')
  expect((tray.lo[2] + tray.hi[2]) / 2).toBeLessThan(-0.1)
  // The robot's left wheel is on its left: +x, the side `ROBOT_SLOTS` calls left.
  expect(part('leftWheel').lo[0]).toBeGreaterThan(0.2)
  expect(part('rightWheel').hi[0]).toBeLessThan(-0.2)
})

it('stays inside the triangle budget a fleet of a hundred can afford', () => {
  const total = tops.reduce((sum, node) => sum + measure(node).triangles, 0)
  expect(total).toBeLessThan(3000)
})

it('parses with the Three.js loader the viewer uses at startup', async () => {
  const { GLTFLoader } = await import('three/addons/loaders/GLTFLoader.js')
  const buffer = glb.buffer.slice(glb.byteOffset, glb.byteOffset + glb.byteLength)
  const parsed = await new GLTFLoader().parseAsync(buffer, '')
  expect(parsed.scene.children.map((child: { name: string }) => child.name).sort()).toEqual([...AMR_NODES].sort())
})
