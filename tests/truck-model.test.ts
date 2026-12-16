import { readFileSync } from 'node:fs'
import { Box3, Vector3, Mesh, MeshStandardMaterial } from 'three'
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js'
import { expect, it } from 'vitest'
import { KINGPIN_FROM_REAR_M, RIG_LENGTH_M, STEER_FROM_KINGPIN_M } from '../app/src/scene/rig'

it('loads separate tractor and trailer parts aligned to the replay rig', async () => {
  const buffer = readFileSync(new URL('../app/public/models/semi-truck.glb', import.meta.url))
  const source = buffer.buffer.slice(buffer.byteOffset, buffer.byteOffset + buffer.byteLength) as ArrayBuffer
  const { scene } = await new GLTFLoader().parseAsync(source, '')
  expect(scene.children.map(part => part.name).sort()).toEqual(['Tractor', 'Trailer'])
  const tractor = new Box3().setFromObject(scene.getObjectByName('Tractor')!)
  const trailer = new Box3().setFromObject(scene.getObjectByName('Trailer')!)
  const axles: number[] = []
  const paints = new Set<MeshStandardMaterial>()
  scene.getObjectByName('Tractor')!.traverse(node => {
    if (node.name.startsWith('Axle')) axles.push(node.getWorldPosition(new Vector3()).z)
    if (node instanceof Mesh && node.material.name === 'Truck cab paint') paints.add(node.material)
  })
  axles.sort((a, b) => a - b)
  expect(axles).toHaveLength(3)
  const hinge = KINGPIN_FROM_REAR_M - RIG_LENGTH_M / 2
  expect((axles[0] + axles[1]) / 2).toBeCloseTo(hinge, 3)
  expect(axles[2]).toBeCloseTo(hinge + STEER_FROM_KINGPIN_M, 3)
  expect(paints.size).toBe(1)
  const { r, g, b } = [...paints][0].color
  expect(b).toBeGreaterThan(Math.max(r, g) * 2)
  expect(trailer.min.y).toBeCloseTo(0, 2)
  expect(tractor.min.y).toBeCloseTo(0, 2)
  expect(trailer.min.y).toBeCloseTo(0, 2)
  expect(tractor.max.z).toBeCloseTo(RIG_LENGTH_M / 2, 1)
  expect(Math.abs(trailer.min.z + RIG_LENGTH_M / 2)).toBeLessThan(0.1)
})
