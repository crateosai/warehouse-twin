import { readFileSync } from 'node:fs'
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js'
import { expect, it } from 'vitest'
import { assembleActorModels, type ModelPart } from '../app/src/scene/models'

const triangles = (parts: ModelPart[]) => parts.reduce((sum, { geometry }) =>
  sum + (geometry.index?.count ?? geometry.getAttribute('position').count) / 3, 0)

it('uses the articulated library meshes in conventional and robot shifts', async () => {
  const models = new Map()
  for (const id of ['worker', 'order-picker', 'pallet', 'semi-truck', 'amr']) {
    const bytes = readFileSync(new URL('../app/public/models/' + id + '.glb', import.meta.url))
    const { scene } = await new GLTFLoader().parseAsync(Uint8Array.from(bytes).buffer, '')
    models.set(id, scene)
  }
  for (const robot of [false, true]) {
    const actors = assembleActorModels(models, robot)
    expect(triangles(Object.values(actors.worker).flat())).toBeGreaterThan(20000)
    expect(triangles(Object.values(actors.orderPicker).flat())).toBeGreaterThan(40000)
    expect(triangles(actors.pallet)).toBe(22 * 12)
    expect(Boolean(actors.amr)).toBe(robot)
  }
  models.delete('worker')
  expect(() => assembleActorModels(models, true)).toThrow('Missing actor model: worker')
})
