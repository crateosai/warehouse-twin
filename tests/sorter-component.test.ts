import { readFile } from 'node:fs/promises'
import { join } from 'node:path'
import { beforeAll, describe, expect, it } from 'vitest'
import { layoutOf } from '../app/src/config/layout'
import { readEvents, readFacility } from '../app/src/contracts/warehouse'
import { loadDataset } from '../app/src/runtime/load'
import { Playhead, worldStateAt } from '../app/src/runtime/playhead'
import { routeOf } from '../app/src/runtime/route'
import { fixtureDocument } from '../verification/component-fixture.mjs'
import { sorterFixture } from '../verification/sorter-fixture.mjs'
import { DATASET_DIR } from './fixture'

let base: unknown
beforeAll(async () => {
  base = JSON.parse(await readFile(join(DATASET_DIR, 'facility.json'), 'utf8'))
})

async function load(upstream: 'pack' | 'conveyor', laneId = 'east') {
  const sample = sorterFixture(base, upstream)
  sample.events[1].refs.laneId = laneId
  const facility = readFacility(sample.facility)
  const document = fixtureDocument(facility, sample.events)
  return loadDataset({
    meta: async () => facility.meta,
    master: async () => facility.master,
    events: async () => readEvents(document, facility),
    handling: async () => [],
  })
}

describe('registered sorter extension', () => {
  it.each(['pack', 'conveyor'] as const)('diverts the same carton after a %s handoff', async upstream => {
    const dataset = await load(upstream)
    const layout = layoutOf(dataset)
    expect(layout.components).toBe(dataset.components)
    expect(layout.components?.get('outbound-sorter')?.belts).toHaveLength(2)
    expect(layout.components?.has('outbound-belt')).toBe(upstream === 'conveyor')

    const start = dataset.meta.focusStart
    const actor = 'verification-carton'
    expect(worldStateAt(dataset, start + 50_000).actors[actor].pos).toEqual([18, 0.9, 21])
    const expected = worldStateAt(dataset, start + 64_000)
    expect(expected.actors[actor].renderPos).toEqual([22, 0.9, 21])
    expect(routeOf(dataset, actor).points).toContainEqual([26, 0.9, 21])
    const playhead = new Playhead(dataset)
    const end = start + 68_000
    playhead.seek(end)
    expect(playhead.world.actors[actor].pos).toEqual([26, 0.9, 21])
    expect(playhead.seek(start + 64_000).actors[actor]).toEqual(expected.actors[actor])
  })

  it('rejects an unknown branch or a divert reported at the wrong downstream location', async () => {
    await expect(load('pack', 'missing')).rejects.toThrow('sorter outbound-sorter: unknown branch missing')
    await expect(load('conveyor', 'north')).rejects.toThrow('sorter outbound-sorter branch north expects handoff SORT-IN → SORT-NORTH')
  })
})
