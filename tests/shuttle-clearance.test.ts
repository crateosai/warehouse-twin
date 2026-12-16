import * as THREE from 'three'
import { expect, it } from 'vitest'
import type { MasterData, Vec3, WorldState } from '../app/src/contracts/replay'
import type { ShuttleComponent } from '../app/src/contracts/shuttle-storage'
import { buildActors } from '../app/src/scene/actors'
import { addConveyor } from '../app/src/scene/conveyor'
import { TWIN_TOKENS, type Palette } from '../app/src/scene/palette'
import { buildShuttleScene } from '../app/src/scene/shuttle-storage'

const palette = Object.fromEntries(TWIN_TOKENS.map(token => [token, 0x8899aa])) as Palette
const models = {
  worker: { body: [], leftArm: [], rightArm: [], leftLeg: [], rightLeg: [] },
  orderPicker: { chassis: [], mast: [], forks: [], carriage: [], leftWheel: [], rightWheel: [],
    frontLeftRoller: [], frontRightRoller: [], rearLeftRoller: [], rearRightRoller: [] },
  pallet: [], tractor: [], trailer: [], fixtures: new Map(),
}
const track = { width: 0.5, path: [[0, 0.75, 0], [3, 0.75, 0], [3, 0.75, 2]] as Vec3[] }

it('keeps bank totes clear of transfer decks through turns and side entries', () => {
  const bank: ShuttleComponent = {
    id: 'bank', kind: 'shuttle-storage', eventProblem: () => undefined, withMotion: event => event,
    geometry: {
      structure: [0, 4, 4, 8], aisleXs: [2], levels: 2, positions: 8, depths: 1, depthDx: [0.8],
      levelY0: 0.6, levelPitch: 0.48, positionPitch: 0.5, tote: [0.6, 0.32, 0.4],
      lifts: [], bufferZ: 4, counters: [],
      tracks: [track, { width: 0.5, path: [[1, 0.75, 1], [1, 0.75, 0]] }],
    },
  }
  const scene = buildShuttleScene([bank], {} as MasterData, palette)!
  const actors = buildActors(palette, models, undefined, false, undefined, scene.toteModels)
  const decks = scene.group.children.filter(mesh => mesh.name.startsWith('equipment-batch:'))
  expect(decks.length).toBeGreaterThan(0)
  for (const mesh of decks) expect(new THREE.Box3().setFromObject(mesh).max.y).toBeLessThanOrEqual(0.750001)
  for (const [x, z, heading] of [[1, 0.2, Math.PI], [1, 0, Math.PI / 2], [3, 0, 0], [3, 1, 0]]) {
    const tote = { id: 'load', visible: true, kind: 'TOTE', pos: [x, 0.75, z], heading, meta: { componentId: bank.id } }
    actors.update({ t: 1, actors: { load: tote } } as unknown as WorldState, palette, null)
    const mesh = actors.pickTargets.find(target => target.count && actors.actorAt(target, 0) === 'load')!
    const matrix = new THREE.Matrix4()
    mesh.getMatrixAt(0, matrix)
    mesh.geometry.computeBoundingBox()
    const bounds = mesh.geometry.boundingBox!.clone().applyMatrix4(matrix)
    expect(bounds.min.y).toBeCloseTo(0.75)
    expect(bounds.max.x).toBeCloseTo(x + 0.3)
    expect(bounds.max.z).toBeCloseTo(z + 0.2)
    expect(bounds.max.y).toBeCloseTo(1.07)
  }
  actors.dispose()
  scene.dispose()
})

it('retains raised rails on standard conveyors', () => {
  const rails: THREE.Mesh[] = []
  addConveyor({ ...track, clearance: 2.6 }, palette, mesh => {
    if (mesh.name === 'belt-rail') rails.push(mesh)
  })
  expect(rails.length).toBeGreaterThan(0)
  for (const rail of rails) expect(new THREE.Box3().setFromObject(rail).max.y).toBeCloseTo(0.85)
})
