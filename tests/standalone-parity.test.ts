import { createHash } from 'node:crypto'
import { writeFileSync } from 'node:fs'
import { readFile } from 'node:fs/promises'
import { describe, expect, it } from 'vitest'
import baseline from '../verification/baselines/warehouse-seed-42.json'
import { loadDataset } from '../app/src/runtime/load'
import { worldStateAt } from '../app/src/runtime/playhead'
import { FileBundleSource } from './fixture'

describe('original warehouse replay', () => {
  it('matches the recorded pick, totals, and actor position in a headless run', async () => {
    const fixture = new URL('../generator/fixtures/seed-42/', import.meta.url)
    const hashes = await Promise.all(Object.keys(baseline.fixtureSha256).map(async name => {
      const bytes = await readFile(new URL(name, fixture))
      return [name, createHash('sha256').update(bytes).digest('hex')] as const
    }))
    const fixtureSha256 = Object.fromEntries(hashes)
    expect(fixtureSha256).toEqual(baseline.fixtureSha256)

    const dataset = await loadDataset(new FileBundleSource(), { checkConservation: true })
    const pick = dataset.events.find(event => event.id === baseline.samplePick.id)
    expect(pick).toBeDefined()
    if (!pick || !pick.fromLoc || !pick.actorId) throw new Error('Representative pick is missing')
    const samplePick = { id: pick.id, time: new Date(pick.ts).toISOString(), timeMs: pick.ts, location: pick.fromLoc, actor: pick.actorId }
    expect(samplePick).toEqual(baseline.samplePick)
    const input = { seed: dataset.meta.seed, layoutHash: dataset.meta.layoutHash, eventCount: dataset.events.length }
    expect(input).toEqual(baseline.dataset)

    const states = Object.fromEntries(Object.entries(baseline.states).map(([name, expected]) => {
      const state = worldStateAt(dataset, expected.timeMs)
      const actor = state.actors[samplePick.actor]
      return [name, {
        time: new Date(expected.timeMs).toISOString(),
        timeMs: expected.timeMs,
        totals: state.totals,
        pickCountAtSampleLocation: state.pickDensity[samplePick.location] ?? 0,
        sampleActorPosition: actor?.renderPos ?? actor?.pos ?? null,
      }]
    }))
    expect(states).toEqual(baseline.states)
    if (process.env.TWIN_OBSERVATIONS) {
      writeFileSync(process.env.TWIN_OBSERVATIONS, JSON.stringify({ dataset: input, fixtureSha256, samplePick, states }, null, 2) + '\n')
    }
  })
})
