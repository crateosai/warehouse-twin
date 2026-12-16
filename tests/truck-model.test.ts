import { readFileSync } from 'node:fs'
import { Box3 } from 'three'
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js'
import { expect, it } from 'vitest'
import { RIG_LENGTH_M } from '../app/src/scene/rig'

it('loads separate tractor and trailer parts aligned to the replay rig', async () => {
  const buffer = readFileSync(new URL('../app/public/models/semi-truck.glb', import.meta.url))
  const source = buffer.buffer.slice(buffer.byteOffset, buffer.byteOffset + buffer.byteLength) as ArrayBuffer
  const { scene } = await new GLTFLoader().parseAsync(source, '')
  expect(scene.children.map(part => part.name).sort()).toEqual(['Tractor', 'Trailer'])
  const tractor = new Box3().setFromObject(scene.getObjectByName('Tractor')!)
  const trailer = new Box3().setFromObject(scene.getObjectByName('Trailer')!)
  expect(tractor.min.y).toBeCloseTo(0, 2)
  expect(trailer.min.y).toBeCloseTo(0, 2)
  expect(tractor.max.z).toBeCloseTo(RIG_LENGTH_M / 2, 1)
  expect(Math.abs(trailer.min.z + RIG_LENGTH_M / 2)).toBeLessThan(0.1)
})
