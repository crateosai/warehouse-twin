import { it, expect } from 'vitest'
import { osprey, model, prepare } from '../app/src/library/bundles'
import { defaults } from '../app/src/runtime/replay-variants'
import { loadDataset } from '../app/src/runtime/load'
import { worldStateAt } from '../app/src/runtime/playhead'
import { layoutOf } from '../app/src/config/layout'

it('preserves source pick identities, balances, timestamps and layout while reconstructing workers', async () => {
  const base = await osprey()
  const before = JSON.stringify(base.dataset)
  const replay = await model(base, 'reconstructed', defaults)
  const hiddenFields = { ...defaults, robots: 0, picks: 0, interval: 0 }
  expect((await model(base, 'reconstructed', hiddenFields)).dataset).toEqual(replay.dataset)
  const data = await loadDataset(replay.source, { checkConservation: true })
  expect(data.events.filter((e) => e.type === 'PICK_CONFIRM')).toEqual(base.dataset.events)
  const raw = async (files: typeof base.files) =>
    JSON.parse(await files['events.epcis.json'].text()).epcisBody.eventList
  expect((await raw(replay.files)).filter((e: { type: string }) => e.type === 'ObjectEvent')).toEqual(
    await raw(base.files),
  )
  expect(data.meta.layoutHash).toBe(base.dataset.meta.layoutHash)
  const end = worldStateAt(data, data.meta.windowEnd)
  expect(Object.values(end.inventory).reduce((a, b) => a + b, 0)).toBe(56)
  expect(Object.values(end.actors).map((a) => a.kind)).toEqual(['WORKER'])
  expect(JSON.stringify(base.dataset)).toBe(before)
  expect((await prepare(replay.files)).mode).toBe('reconstructed')
})
it('generates deterministic demand and worker and AMR movement away from racks', async () => {
  const base = await osprey()
  const run = await model(base, 'synthetic', defaults)
  expect((await model(base, 'synthetic', defaults)).dataset).toEqual(run.dataset)
  const data = await loadDataset(run.source, { checkConservation: true })
  expect(data.events.filter((e) => e.type === 'PICK_CONFIRM')).toHaveLength(12)
  expect(Object.keys(data.master.skus)).toEqual(['DEMO-UNIT'])
  const start = worldStateAt(data, data.meta.windowStart)
  const moving = worldStateAt(data, data.meta.windowStart + 2000)
  for (const id of ['Model-picker-1', 'Model-AMR-1']) {
    expect(moving.actors[id].renderPos).not.toEqual(start.actors[id].renderPos)
  }
  for (const event of data.events) {
    const path = event.payload?.path ?? []
    for (const [i, a] of path.slice(1).entries()) {
      const b = path[i]
      for (const rack of layoutOf(data).bays!) {
        const [x, , z] = rack.position,
          [w, , d] = rack.size
        expect(
          Math.max(a[0], b[0]) < x - w / 2 ||
            Math.min(a[0], b[0]) > x + w / 2 ||
            Math.max(a[2], b[2]) < z - d / 2 ||
            Math.min(a[2], b[2]) > z + d / 2,
        ).toBe(true)
      }
    }
  }
  expect((await prepare(run.files)).mode).toBe('synthetic')
})
it('refuses impossible timing and unsupported reconstructions', async () => {
  const base = await osprey()
  await expect(model(base, 'synthetic', { ...defaults, interval: 5 })).rejects.toThrow(/travel time/)
  const run = await model(base, 'synthetic', { ...defaults, workers: 2, robots: 2 })
  expect(Object.keys(run.dataset.master.resources)).toHaveLength(4)
  await expect(model(run, 'reconstructed', defaults)).rejects.toThrow(/pick-only/)
})

it('preserves the synthetic source declaration when estimating routes without field grounding', async () => {
  const base = await osprey()
  const input = {
    ...base,
    dataset: {
      ...base.dataset,
      meta: {
        ...base.dataset.meta,
        grounding: undefined,
        source: { ...base.dataset.meta.source!, kind: 'synthetic' as const },
      },
    },
  }
  expect(input.dataset.meta.source?.kind).toBe('synthetic')
  const run = await model(input, 'reconstructed', defaults)
  expect(run.dataset.meta.source?.kind).toBe('synthetic')
  expect((await prepare(run.files)).dataset.meta.source?.kind).toBe('synthetic')
})

it.each([
  ['observed', 'derived'],
  ['derived', 'derived'],
  ['modeled', 'modeled'],
  ['synthetic', 'synthetic'],
  [undefined, 'modeled'],
] as const)('keeps conservative grounding for imported timestamps %s', async (timestamps, expected) => {
  const { files } = await osprey()
  const facility = JSON.parse(await files['facility.json'].text())
  facility.meta.source.kind = 'imported'
  facility.meta.grounding = timestamps && {
    timestamps,
    motion: 'modeled',
    layout: 'observed',
    orders: 'observed',
    inventory: 'observed',
    resources: 'observed',
  }
  const input = await prepare({ ...files, 'facility.json': new Blob([JSON.stringify(facility)]) })
  const run = await model(input, 'reconstructed', defaults)
  const saved = await prepare(run.files)
  for (const replay of [run, saved]) {
    expect(replay.dataset.meta.grounding).toMatchObject({
      timestamps: expected,
      layout: timestamps ? 'observed' : 'modeled',
    })
    expect(replay.dataset.events.filter((e) => e.type === 'PICK_CONFIRM')).toEqual(input.dataset.events)
  }
})
