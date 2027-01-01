import { spawnSync } from 'node:child_process'
import { cpSync, existsSync, mkdtempSync, readFileSync, writeFileSync, rmSync } from 'node:fs'
import { join } from 'node:path'
import { tmpdir } from 'node:os'
import { expect, it } from 'vitest'
import { osprey, model } from '../app/src/library/bundles'
import { loadDataset, validateDataset } from '../app/src/runtime/load'
import { worldStateAt } from '../app/src/runtime/playhead'
import { dataLabel, defaults, modes } from '../app/src/runtime/replay-variants'
import { formatElapsed } from '../app/src/runtime/clock'
import { reviewChecks } from '../app/src/runtime/findings'
import { congestionByFace, trafficAt, trafficGrid } from '../app/src/runtime/overlays'
import type { Dataset, TwinEvent } from '../app/src/contracts/replay'

it('stops on the first shortfall without editing the event, even if later receipts cover it', async () => {
  const { dataset, source } = await osprey()
  const pick = structuredClone(dataset.events[0])
  pick.payload!.qty = 1000
  const receipt: TwinEvent = {
    id: 'receipt',
    type: 'RECEIPT_SCAN',
    ts: pick.ts + 1,
    system: 'WMS',
    toLoc: pick.fromLoc,
    refs: pick.refs,
    payload: { qty: 982 },
  }
  const events = [pick, receipt]
  const before = structuredClone(events)
  await expect(loadDataset({ ...source, events: async () => events })).rejects.toThrow(
    /Stock unconfirmed.*982 units.*B-07.*BLUE.*18.*1000.*OSPREY.*T-1.*13:01:00/,
  )
  expect(events).toEqual(before)
  receipt.ts = pick.ts - 1
  const valid = await loadDataset({ ...source, events: async () => [receipt, pick] })
  expect(worldStateAt(valid, pick.ts).inventory['B-07|BLUE']).toBe(0)
  expect(worldStateAt(valid, receipt.ts).inventory['B-07|BLUE']).toBe(1000)
  expect(worldStateAt(valid, receipt.ts - 1).inventory['B-07|BLUE']).toBe(18)
  expect(validateDataset({ ...dataset, events: [receipt, receipt, pick] }).join()).toMatch(/duplicate event id/)
  expect(validateDataset({ ...dataset, master: { ...dataset.master, inventory: {} } }).join()).toMatch(
    /Missing opening stock/,
  )
})

it.each(['REPLEN_CONFIRM', 'PUTAWAY_CONFIRM'] as const)(
  'rejects a one-sided %s that would mask a shortage',
  async (type) => {
    const { dataset } = await osprey()
    const pick = { ...dataset.events[0], payload: { qty: 58 } }
    const transfer = {
      ...pick,
      id: 'movement',
      ts: pick.ts - 1,
      type,
      fromLoc: undefined,
      toLoc: 'B-07',
      payload: { qty: 40 },
    }
    expect(validateDataset({ ...dataset, events: [transfer, pick] }).join()).toMatch(
      /Stock unconfirmed.*source and destination.*B-07.*BLUE.*40.*movement/,
    )
    expect(
      validateDataset({ ...dataset, events: [{ ...transfer, fromLoc: 'B-08', toLoc: undefined }, pick] }).join(),
    ).toMatch(/source and destination/)
    expect(validateDataset({ ...dataset, events: [{ ...transfer, fromLoc: 'B-08' }, pick] }).join()).toMatch(
      /Transfer exceeds available stock by 24/,
    )
  },
)

it('counts split picks once per quantity regardless of lead-in, operators or idle time', async () => {
  const { dataset, source } = await osprey()
  const pick = dataset.events[0]
  for (const lead of [1000, 60000]) {
    const data = await loadDataset({
      ...source,
      meta: async () => ({ ...dataset.meta, windowStart: pick.ts - lead }),
      events: async () => [
        { ...pick, actorId: 'A', payload: { qty: 1, part: true } },
        { ...pick, id: 'next', actorId: 'B', ts: pick.ts + 250, payload: { qty: 2 } },
      ],
    })
    for (const offset of [250, 60000]) {
      const state = worldStateAt(data, pick.ts + offset)
      expect(state.totals.unitsHandled).toBe(3)
      expect(state.totals.linesPicked).toBe(1)
      expect(state.inventory['B-07|BLUE']).toBe(15)
    }
  }
  expect(formatElapsed(1250)).toBe('1.25 s')
  expect(formatElapsed(60250)).toBe('00:01:00')
})

it('distinguishes synthetic file replay from estimated routes and generated picks', async () => {
  const base = await osprey()
  const route = await model(base, 'reconstructed', defaults)
  const simulation = await model(base, 'synthetic', defaults)
  expect([base, route, simulation].map((r) => [dataLabel(r.dataset.meta), modes[r.mode]])).toEqual([
    ['Synthetic data', 'Event replay'],
    ['Synthetic data', 'Estimated routes'],
    ['Generated picks', 'Simulation'],
  ])
})

it('shows traffic along routes that name no equipment and keeps powered travel apart when it is named', async () => {
  const sum = (field: Float32Array) => field.reduce((total, metres) => total + metres, 0)
  const metres = (ds: Dataset) => sum(trafficGrid(ds).metres)
  const base = await osprey()
  expect(metres(base.dataset)).toBe(0)

  // One picker: 8 m along the first aisle, 21.5 m to the next rack, 8 m along that one.
  const estimated = structuredClone((await model(base, 'reconstructed', defaults)).dataset)
  expect(metres(estimated)).toBeCloseTo(37.5, 3)
  const grid = trafficGrid(estimated)
  expect(sum(trafficAt(grid, estimated.meta.windowStart))).toBe(0)
  expect(sum(trafficAt(grid, estimated.meta.windowEnd))).toBeCloseTo(37.5, 3)
  expect(metres((await model(base, 'synthetic', defaults)).dataset)).toBeGreaterThan(37.5)

  const powered = estimated.events.find((event) => event.type === 'PICK_MOVE' && event.durMs! > 1)!
  powered.payload = { ...powered.payload, equipment: 'REACH_TRUCK' }
  expect(metres(estimated)).toBeCloseTo(8, 3)
})

it('reports 90/5/5 as concentration with zero wait and excludes unmapped and idle aisles', async () => {
  const sample = await osprey()
  const ds = structuredClone(sample.dataset)
  const bins = ['B-07', 'B-08', 'J-11', 'J-12']
  bins.forEach((id, i) => (ds.master.locations[id].aisle = i))
  ds.events = Array.from({ length: 100 }, (_, i) => ({
    ...ds.events[0],
    id: 'p' + i,
    fromLoc: bins[i < 90 ? 0 : i < 95 ? 1 : 2],
    payload: { qty: 1, queueMs: 0 },
  }))
  delete ds.master.locations[bins[3]].aisle
  ds.events.push({ ...ds.events[0], id: 'unmapped', fromLoc: bins[3] })
  ds.meta.findings = [
    {
      kind: 'aisle-imbalance',
      headline: 'costs 0.94 h',
      position: [0, 0],
      id: 'legacy',
      zone: 'storage',
      window: [0, 1],
      cost: { metric: 'excessVisits', value: 0.94, unit: 'h' },
      evidence: [],
    },
  ]
  const report = reviewChecks(ds)
  expect(report.ran).toBe(2)
  expect(report.findings).toHaveLength(1)
  const [a] = report.findings
  expect(a.headline).toMatch(/90 of 100.*2.7×/)
  expect(a.cost).toEqual({ metric: 'pickConfirmations', value: 90, unit: 'confirmations' })
  expect(a.evidence).toContain('p0')
  expect(a.window).toEqual([ds.meta.windowStart, ds.meta.windowEnd])
  expect(congestionByFace(ds)).toEqual({})
  expect(reviewChecks({ ...ds, events: [] }).skipped).toHaveLength(6)
})

it('rejects the same pick through the verifier and CSV importer before writing output', () => {
  const dir = mkdtempSync(join(tmpdir(), 'stock-trial-'))
  try {
    cpSync('app/src/examples/osprey', dir, { recursive: true })
    const path = join(dir, 'events.epcis.json')
    const doc = JSON.parse(readFileSync(path, 'utf8'))
    doc.epcisBody.eventList[0].quantityList[0].quantity = 1000
    writeFileSync(path, JSON.stringify(doc))
    const csv = join(dir, 'picks.csv')
    writeFileSync(
      csv,
      'event_id,event_time,event_type,system,from_location,sku,quantity\nT-1,2026-11-03T13:01:00Z,PICK_CONFIRM,WMS,B-07,BLUE,1000',
    )
    const output = join(dir, 'output')
    for (const args of [
      ['scripts/verify-replay-bundle.mjs', dir],
      ['scripts/import-csv.mjs', csv, join(dir, 'facility.json'), output],
    ]) {
      const result = spawnSync(process.execPath, args, { encoding: 'utf8' })
      expect(result.status).toBe(1)
      expect(result.stderr).toMatch(/Stock unconfirmed.*982 units.*B-07.*BLUE.*T-1/)
    }
    expect(existsSync(output)).toBe(false)
  } finally {
    rmSync(dir, { recursive: true })
  }
})

it('keeps explicit zero queue time even when an overlap model would infer a delay', async () => {
  const ds = structuredClone((await osprey()).dataset)
  ds.meta.presentation!.features.analysisOverlays!.congestion = {
    supported: true,
    classification: 'modeled-schematic',
  }
  const endTs = Math.ceil(ds.events[0].ts / 10000) * 10000
  const row = {
    type: 'PICK' as const,
    status: 'DONE' as const,
    sku: 'BLUE',
    toLoc: 'B-08',
    zone: 'Storage',
    fromLoc: 'B-07',
    handleMs: 10000,
    endTs,
    assignedTs: endTs - 10000,
    startTs: endTs - 10000,
    travelMs: 0,
    eventIds: [],
    qty: 1,
    id: 'one',
    operatorId: 'A',
  }
  ds.handling = [row, { ...row, id: 'two', operatorId: 'B' }]
  expect(congestionByFace(ds)).toEqual({ 'B-07': 10000 })
  const explicit = structuredClone(ds)
  explicit.events[0].payload = { qty: 2, queueMs: 0 }
  expect(congestionByFace(explicit)).toEqual({})
})
