import { execFile } from 'node:child_process'
import { mkdtemp, readFile, rm, stat, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { promisify } from 'node:util'
import { describe, expect, it } from 'vitest'
import { layoutOf } from '../app/src/config/layout'
import { componentRegistry } from '../app/src/contracts/component-registry'
import { layoutContentHash } from '../app/src/contracts/validate-dataset'
import { readEvents, readFacility } from '../app/src/contracts/warehouse'
import { loadDataset } from '../app/src/runtime/load'
import { worldStateAt } from '../app/src/runtime/playhead'
import { buildBuilding } from '../app/src/scene/building'
import { TWIN_TOKENS, type Palette } from '../app/src/scene/palette'
import { conveyorFixture, fixtureDocument } from '../verification/component-fixture.mjs'
import { DATASET_DIR } from './fixture'

async function fixture(scenario = '') {
  const document = JSON.parse(await readFile(join(DATASET_DIR, scenario, 'facility.json'), 'utf8'))
  return conveyorFixture(document)
}

describe('composable conveyor', () => {
  it.each(['', 'amr'])('replays a configured handoff and equipment state in dataset %s', async (scenario) => {
    const supplied = await fixture(scenario)
    const facility = readFacility(supplied.facility)
    const events = readEvents(fixtureDocument(facility, supplied.events), facility)
    const loaded = await loadDataset({
      meta: async () => facility.meta, master: async () => facility.master,
      events: async () => events, handling: async () => [],
    })
    const layout = layoutOf(loaded)
    expect(Boolean(layout.amrModule)).toBe(scenario === 'amr')
    expect(layout.components?.get('outbound-belt')?.belts?.[0].path).toEqual([[8, 0.9, 16], [18, 0.9, 16], [18, 0.9, 21]])
    const palette = Object.fromEntries(TWIN_TOKENS.map(token => [token, 0x8899aa])) as Palette
    const building = buildBuilding(layout, palette)
    expect(building.group.children.some(mesh => mesh.name.startsWith('equipment-batch'))).toBe(true)
    building.dispose()

    const start = loaded.meta.focusStart
    const movement = worldStateAt(loaded, start + 35_000)
    expect(movement.actors['verification-carton'].renderPos).toEqual([13, 0.9, 16])
    expect(worldStateAt(loaded, start + 45_000).actors['verification-carton'].pos).toEqual([18, 0.9, 21])
    expect(worldStateAt(loaded, start + 300_000).equipmentStates.get('outbound-belt')).toEqual({ state: 'faulted', reason: 'Blocked photo eye' })
    expect(worldStateAt(loaded, start + 600_000).equipmentStates.get('outbound-belt')?.state).toBe('running')
    expect(worldStateAt(loaded, start).equipmentStates.size).toBe(0)
  })

  it('moves the downstream handoff and reports a broken connection by component and location', async () => {
    const { facility, events } = await fixture()
    const configuration = facility.meta.layout.components[0]
    configuration.toLocation = 'NEXT-STATION'
    configuration.path[2] = [18, 0.9, 23]
    const read = () => componentRegistry.read(facility.meta.layout.components, facility.master.locations)
    expect(read).toThrow('component outbound-belt: unknown toLocation NEXT-STATION')
    facility.master.locations[configuration.toLocation] = { id: configuration.toLocation, type: 'PACK_BUILD', zone: 'PACK', pos: [18, 0.9, 23] }
    facility.meta.layoutHash = layoutContentHash(facility.meta.layout)
    expect(read().get('outbound-belt')?.belts?.[0].path.at(-1)).toEqual([18, 0.9, 23])

    const source = {
      meta: async () => facility.meta, master: async () => facility.master,
      events: async () => readEvents(fixtureDocument(facility, events), facility), handling: async () => [],
    }
    await expect(loadDataset(source)).rejects.toThrow('conveyor outbound-belt expects handoff BELT-IN → NEXT-STATION')

    // Move the existing downstream location in the facility without changing the event log.
    configuration.toLocation = 'BELT-OUT'
    facility.master.locations['BELT-OUT'].pos = [18, 0.9, 23]
    facility.meta.layoutHash = layoutContentHash(facility.meta.layout)
    const relocated = await loadDataset(source)
    expect(worldStateAt(relocated, relocated.meta.focusStart + 45_000).actors['verification-carton'].pos).toEqual([18, 0.9, 23])
  })

  it('preserves measured interior points and rejects a path to the wrong handoff', async () => {
    const supplied = await fixture()
    const facility = readFacility(supplied.facility)
    const path = [[8, 0.9, 16], [16, 0.9, 17], [18, 0.9, 21]]
    const load = (positions: number[][]) => {
      const events = supplied.events.map(event => event.type === 'CONVEY'
        ? { ...event, payload: { ...event.payload, path: positions } }
        : event)
      return loadDataset({
        meta: async () => facility.meta, master: async () => facility.master,
        events: async () => readEvents(fixtureDocument(facility, events), facility), handling: async () => [],
      })
    }
    expect((await load(path)).events.find(event => event.type === 'CONVEY')?.payload?.path).toEqual(path)
    await expect(load([path[0], [400, 1, 400]])).rejects.toThrow('handoff path must start at BELT-IN and end at BELT-OUT')

    supplied.facility.meta.layout.components[0].path[2] = [18, 0.9, 21.009]
    supplied.facility.meta.layoutHash = layoutContentHash(supplied.facility.meta.layout)
    await expect(load([path[0], path[1], [18, 0.9, 21.018]])).rejects.toThrow('handoff path must start at BELT-IN and end at BELT-OUT')
  })

  it('rejects an unregistered Blender model through the CLI before writing a bundle', async () => {
    const { facility } = await fixture()
    facility.meta.layout.models[0].model = 'missing-model'
    facility.meta.layoutHash = layoutContentHash(facility.meta.layout)
    const scratch = await mkdtemp(join(tmpdir(), 'twin-unregistered-model-'))
    try {
      const input = join(scratch, 'facility.json')
      const output = join(scratch, 'bundle')
      await writeFile(input, JSON.stringify(facility))
      const run = promisify(execFile)
      await expect(run(process.execPath, ['scripts/import-csv.mjs', 'verification/fixtures/pick.csv', input, output]))
        .rejects.toThrow('model placement belt-scanner: unknown library model missing-model')
      await expect(stat(output)).rejects.toMatchObject({ code: 'ENOENT' })
    } finally {
      await rm(scratch, { recursive: true, force: true })
    }
  })
})
