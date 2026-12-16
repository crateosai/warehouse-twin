import { expect, it } from 'vitest'
import { TwinEngine } from '../app/src/engine'
import { osprey } from '../app/src/library/bundles'

it('commits only the newest replay when an older source resolves last', async () => {
  const { source } = await osprey()
  const engine = new TwinEngine()
  const statuses: string[] = []
  engine.subscribe({ onStatus: status => statuses.push(status) })
  const oldMeta = Promise.withResolvers<Awaited<ReturnType<typeof source.meta>>>()
  const older = engine.load({ ...source, meta: () => oldMeta.promise })
  const newer = await engine.load(source)
  oldMeta.resolve(await source.meta())
  await older

  expect(engine.data).toBe(newer)
  expect(statuses).toEqual(['loading', 'loading', 'ready'])
})

it('keeps the active replay ready when an older source fails', async () => {
  const { source } = await osprey()
  const engine = new TwinEngine()
  const oldMeta = Promise.withResolvers<Awaited<ReturnType<typeof source.meta>>>()
  const older = engine.load({ ...source, meta: () => oldMeta.promise })
  const rejected = expect(older).rejects.toThrow('old source failed')
  const newer = await engine.load(source)
  oldMeta.reject(new Error('old source failed'))
  await rejected

  expect(engine.data).toBe(newer)
  expect(engine.ready).toBe(true)
})
