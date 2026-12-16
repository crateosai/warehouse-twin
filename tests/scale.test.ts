import { readFile, writeFile } from 'node:fs/promises'
import { join } from 'node:path'
import { InstancedMesh } from 'three'
import { expect, it } from 'vitest'
import { layoutOf } from '../app/src/config/layout'
import { readFacility } from '../app/src/contracts/warehouse'
import { adaptiveSnapshotInterval, loadDataset } from '../app/src/runtime/load'
import { worldStateAt } from '../app/src/runtime/playhead'
import { buildBuilding } from '../app/src/scene/building'
import { equipmentOverview } from '../app/src/engine'
import { TWIN_TOKENS, type Palette } from '../app/src/scene/palette'
import { DATASET_DIR } from './fixture'
import { EQUIPMENT_COUNT, EVENT_COUNT, scaleFixture } from '../verification/scale-fixture.mjs'

it('batches a thousand equipment instances and bounds replay checkpoints', async () => {
  const facility = readFacility(JSON.parse(await readFile(join(DATASET_DIR, 'facility.json'), 'utf8')))
  const dataset = scaleFixture(facility)
  const start = performance.now()
  const loaded = await loadDataset({
    meta: async () => dataset.meta, master: async () => dataset.master,
    events: async () => dataset.events, handling: async () => dataset.handling,
  })
  const loadMs = performance.now() - start
  expect(loaded.events).toHaveLength(EVENT_COUNT)
  expect(loaded.components.size).toBe(EQUIPMENT_COUNT)
  expect(loaded.snapshots.length).toBeLessThanOrEqual(257)
  expect(adaptiveSnapshotInterval(dataset, 100_000)).toBeGreaterThan(adaptiveSnapshotInterval(dataset, EQUIPMENT_COUNT))

  const palette = Object.fromEntries(TWIN_TOKENS.map(token => [token, 0x8899aa])) as Palette
  const sceneStart = performance.now()
  const building = buildBuilding(layoutOf(loaded), palette)
  const sceneMs = performance.now() - sceneStart
  const batches = building.group.children.filter((node): node is InstancedMesh => node instanceof InstancedMesh)
  const instances = batches.reduce((count, mesh) => count + mesh.count, 0)
  expect(instances).toBe(EQUIPMENT_COUNT * 7)
  expect(batches.length).toBeLessThanOrEqual(64)
  expect(new Set(batches.map(mesh => mesh.geometry)).size).toBe(1)
  expect(batches.every(mesh => mesh.boundingSphere && mesh.boundingSphere.radius < 20)).toBe(true)
  building.dispose()

  const seeks: number[] = []
  for (let i = 1; i <= 20; i++) {
    const seekStart = performance.now()
    const state = worldStateAt(loaded, loaded.meta.windowStart + i * 1_700_000)
    seeks.push(performance.now() - seekStart)
    expect(state.equipmentStates.size).toBeGreaterThan(900)
    const overview = equipmentOverview(state.equipmentStates)
    expect(overview.total).toBe(state.equipmentStates.size)
    expect(overview.visible).toHaveLength(6)
    expect(overview.visible[0][1].state).toBe('faulted')
  }
  seeks.sort((a, b) => a - b)
  const report = JSON.stringify({ events: EVENT_COUNT, equipment: EQUIPMENT_COUNT, instances, drawBatches: batches.length,
    checkpoints: loaded.snapshots.length, loadMs: Math.round(loadMs), sceneMs: Math.round(sceneMs), seekP95Ms: Math.round(seeks[18]) }) + '\n'
  if (process.env.TWIN_SCALE_REPORT) await writeFile(process.env.TWIN_SCALE_REPORT, report)
  process.stdout.write(report)
}, 30_000)
