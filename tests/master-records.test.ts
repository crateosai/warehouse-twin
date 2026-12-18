import { mkdtemp, readFile, rm, truncate, writeFile } from 'node:fs/promises'
import { spawnSync } from 'node:child_process'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import cases from '../verification/fixtures/master-records/transport-cases.json'
import { unzipSync, zipSync } from 'fflate'
import { beforeAll, describe, expect, it } from 'vitest'
import type { MasterData } from '../app/src/contracts/replay'
import { validateDatasetContract } from '../app/src/contracts/validate-dataset'
import { readEvents, readFacility, type EpcisEventDocument, type FacilityDocument } from '../app/src/contracts/warehouse'
import { describeCsvFacility, importCsv } from '../app/src/datasource/csv'
import { archive, documents, fromInput, model } from '../app/src/library/bundles'
import { loadDataset } from '../app/src/runtime/load'
import { worldStateAt } from '../app/src/runtime/playhead'
import { defaults } from '../app/src/runtime/replay-variants'

// A synthetic facility carrying item, order and location attributes Twin does not read,
// lot and container detail behind the counts, an ASN, a truck schedule and an extra block.
const fixture = 'verification/fixtures/master-records/'
let input: Record<string, unknown>
let source: FacilityDocument
let csv: string

beforeAll(async () => {
  input = JSON.parse(await readFile(fixture + 'facility.json', 'utf8'))
  source = readFacility(structuredClone(input))
  csv = await readFile(fixture + 'events.csv', 'utf8')
})

async function bundle(master: MasterData = source.master, events = csv) {
  const facility = readFacility({ ...structuredClone(input), master })
  const document = await importCsv(events, facility)
  return { facility: describeCsvFacility(facility, document, 'f'.repeat(64)), events: document }
}

async function problemsWith(change: (master: MasterData) => void) {
  const master = structuredClone(source.master)
  change(master)
  const { facility, events } = await bundle(master)
  return validateDatasetContract({ meta: facility.meta, master: facility.master, events: readEvents(events, facility), handling: [] }).join('\n')
}

const attributes = (document: EpcisEventDocument) =>
  document.epcisBody.eventList.map(event => event['twin:record'].payload?.attributes)

describe('master data, transactional data and inventory records', () => {
  it('imports the records example and keeps every attribute it does not read', async () => {
    const { facility, events } = await bundle()
    expect(validateDatasetContract({ meta: facility.meta, master: facility.master, events: readEvents(events, facility), handling: [] })).toEqual([])
    expect(facility.master).toEqual(input.master)
    expect((facility as unknown as { name: string }).name).toBe(input.name)
    expect(facility.master.skus.BLUE).toMatchObject({ ti: 8, hi: 5, packLevels: expect.arrayContaining([expect.objectContaining({ level: 'PALLET', qty: 240 })]) })
    expect(facility.master.orders['ORD-1'].lines[0]).toMatchObject({ lot: 'L2611-A' })
    expect(attributes(events)).toEqual([
      { lot: 'L2611-A', pick_list: 'PL-7' },
      { pick_list: 'PL-7' },
      { pick_list: 'PL-8', reason_code: 'SUBSTITUTE' },
      { pick_list: 'PL-8' },
    ])
    const dataset = await loadDataset({
      meta: async () => facility.meta, master: async () => facility.master,
      events: async () => readEvents(events, facility), handling: async () => [],
    }, { checkConservation: true })
    // Balances follow the counts. The lot rows behind B-07 are carried, not drawn down.
    expect(worldStateAt(dataset, dataset.meta.windowEnd).inventory['B-07|BLUE']).toBe(16)
    expect(dataset.master.inventoryDetail).toEqual(source.master.inventoryDetail)
  })

  it('reports inventory detail that does not add up to the opening count', async () => {
    expect(await problemsWith(master => { master.inventoryDetail![0].qty = 11 })).toBe(
      'Stock unconfirmed · Inventory detail differs from the opening count by 1 unit. ' +
        'Bin B-07 · SKU BLUE · opening 18 · detail 17 in 2 rows · site KESTREL. ' +
        'Check the detail rows against the opening balances in the source files.',
    )
    expect(await problemsWith(master => { master.inventoryDetail!.push({ location: 'B-08', sku: 'RED', qty: 4 }) }))
      .toMatch(/Inventory detail lists 4 units without an opening count\. Bin B-08 · SKU RED · opening unspecified/)
    expect(await problemsWith(master => { master.inventoryDetail!.push({ location: 'B-08', sku: 'RED', qty: 0 }) })).toBe('')
    const changed = structuredClone(input)
    ;(changed.master as MasterData).inventoryDetail![1].qty = 7
    const files = [new File([csv], 'events.csv'), new File([JSON.stringify(changed)], 'facility.json')]
    await expect(fromInput({ files: new Map(), csv: files[0], facility: files[1] })).rejects.toThrow(/Stock unconfirmed · Inventory detail differs/)
  })

  it.each([
    ['an unknown location', (m: MasterData) => { m.inventoryDetail![0].location = 'B-99' }, 'row 1: unknown location "B-99"'],
    ['an unknown SKU', (m: MasterData) => { m.inventoryDetail![2].sku = 'GREEN' }, 'row 3: unknown sku "GREEN"'],
    ['a fractional quantity', (m: MasterData) => { m.inventoryDetail![0].qty = 11.5 }, "row 1: qty must be a whole non-negative count in the item's lowest pickable unit"],
    ['a numeric lot', (m: MasterData) => { (m.inventoryDetail![0] as Record<string, unknown>).lot = 2611 }, 'row 1: lot must be text'],
    ['a map instead of rows', (m: MasterData) => { (m as Record<string, unknown>).inventoryDetail = { 'B-07|BLUE': [] } }, 'master.inventoryDetail must be an array'],
  ])('rejects inventory detail with %s', async (_, change, expected) => {
    expect(await problemsWith(change)).toContain(expected)
  })

  it.each([
    ['a line for an unknown SKU', (m: MasterData) => { m.asns!['ASN-1'].lines[1].sku = 'GREEN' }, 'master.asns "ASN-1" line 2: unknown sku "GREEN"'],
    ['an outbound trailer', (m: MasterData) => {
      m.trailers['TRL-OUT-1'] = { id: 'TRL-OUT-1', carrier: 'CAR-1', direction: 'OUT', appointment: 1793712600000 }
      m.asns!['ASN-1'].trailerId = 'TRL-OUT-1'
    }, 'master.asns "ASN-1": trailer TRL-OUT-1 is not inbound (direction OUT)'],
    ['an unknown trailer', (m: MasterData) => { m.asns!['ASN-1'].trailerId = 'TRL-IN-9' }, 'unknown trailerId "TRL-IN-9"'],
    ['an ID that differs from its key', (m: MasterData) => { m.asns!['ASN-1'].id = 'ASN-2' }, 'id "ASN-2" does not match its key'],
    ['a picking bin as a door', (m: MasterData) => { m.asns!['ASN-1'].doorId = 'B-07' }, 'must be an inbound dock'],
    ['a shipping door', (m: MasterData) => { m.locations['Dock A'].type = 'DOCK_OUT' }, 'must be an inbound dock'],
    ['an unknown door', (m: MasterData) => { m.asns!['ASN-1'].doorId = 'Dock Z' }, 'unknown doorId "Dock Z"'],
    ['a text appointment', (m: MasterData) => { (m.asns!['ASN-1'] as Record<string, unknown>).appointment = '2026-11-03T13:00:00Z' }, 'appointment must be epoch milliseconds'],
    ['a fractional pallet count', (m: MasterData) => { m.asns!['ASN-1'].lines[1].pallets = 0.5 }, 'line 2: pallets must be a whole non-negative count'],
    ['a numeric kind', (m: MasterData) => { m.asns!['ASN-1'].lines[0].kind = 1 as unknown as string }, 'line 1: kind must be text'],
    ['no lines', (m: MasterData) => { delete (m.asns!['ASN-1'] as Record<string, unknown>).lines }, 'lines must be an array'],
  ])('rejects an ASN with %s', async (_, change, expected) => {
    expect(await problemsWith(change)).toContain(expected)
  })

  it('does not turn quoted blank pick counts into known zero stock movement', async () => {
    const header = 'event_id,event_time,event_type,system,from_location,sku,quantity,duration_ms'
    const pick = 'blank-pick,2026-11-03T13:01:00Z,PICK_CONFIRM,WMS,B-07,BLUE'
    await expect(importCsv(`${header}\n${pick},"   ",\n`, source)).rejects.toThrow(
      'PICK_CONFIRM requires from_location, sku, and quantity',
    )
    const zero = await importCsv(`${header}\n${pick},0,"   "\n`, source)
    const [event] = readEvents(zero, source)
    expect(event.payload?.qty).toBe(0)
    expect(event.durMs).toBeUndefined()
  })

  it('accepts an ASN without a trailer yet and keeps extra line attributes', async () => {
    expect(await problemsWith(master => { delete master.asns!['ASN-1'].trailerId })).toBe('')
    expect(source.master.asns!['ASN-1'].lines[0]).toMatchObject({ lot: 'L2612-C', expiry: '2027-08-31' })
  })

  it('accepts a second ASN on the same trailer and a line with a partial pallet', async () => {
    expect(await problemsWith(master => {
      master.asns!['ASN-2'] = { id: 'ASN-2', trailerId: 'TRL-IN-1', lines: [{ sku: 'BLUE', pallets: 2, unitsPerPallet: 240, qty: 400 }] }
    })).toBe('')
  })

  it('rejects conflicting CSV quantity and SKU values before publishing a replay', async () => {
    const [header, first] = csv.trim().split('\n')
    const quote = (value: object) => `"${JSON.stringify(value).replaceAll('"', '""')}"`
    const withValues = (sku: string, qty: number) =>
      `${header},references,details\n${first},${quote({ sku })},${quote({ qty })}\n`

    const event = readEvents(await importCsv(withValues('BLUE', 2), source), source)[0]
    expect(event.refs.sku).toBe('BLUE')
    expect(event.payload?.qty).toBe(2)
    await expect(importCsv(withValues('RED', 2), source)).rejects.toThrow('sku disagrees with references.sku')
    await expect(importCsv(withValues('BLUE', 9), source)).rejects.toThrow('quantity disagrees with details.qty')
  })

  it('keeps extra CSV columns and refuses a pick with a unit of measure', async () => {
    const [header, ...rows] = csv.trim().split('\n')
    await expect(importCsv(`${header},uom\n${rows[0]},CS\n`, source)).rejects.toThrow(
      "CSV record 1 (K-1): PICK_CONFIRM quantity must be a whole count in the item's lowest pickable unit, without a unit of measure. " +
        "Convert case or pallet quantities with the item's pack quantities (unitsPerCase, casesPerPallet) before import and remove the uom value",
    )
    const details = (value: unknown) => `"${JSON.stringify(value).replaceAll('"', '""')}"`
    for (const column of ['UOM', 'UoM']) {
      await expect(importCsv(`${header},${column}\n${rows[0]},CS\n`, source)).rejects.toThrow('Convert case')
    }
    for (const value of [{ UOM: 'CS' }, { attributes: { uom: 'CS' } }]) {
      await expect(importCsv(`${header},details\n${rows[0]},${details(value)}\n`, source)).rejects.toThrow('Convert case')
    }
    const mixed = await bundle()
    const first = mixed.events.epcisBody.eventList[0]['twin:record']
    first.payload = { ...first.payload, attributes: { UOM: 'CS' } }
    expect(() => readEvents(mixed.events, mixed.facility)).toThrow(/pick requires/)
    const converted = await bundle(source.master, header + '\n' + rows[0].replace(',BLUE,2,', ',BLUE,12,') + '\n')
    const day = await loadDataset({
      meta: async () => converted.facility.meta, master: async () => converted.facility.master,
      events: async () => readEvents(converted.events, converted.facility), handling: async () => [],
    })
    expect(worldStateAt(day, day.meta.windowEnd).inventory['B-07|BLUE']).toBe(6)
    const agreeing = await importCsv(`${header},details\n${rows[0]},${details({ attributes: { lot: 'L2611-A', carton: 'C-1' } })}\n`, source)
    expect(attributes(agreeing)).toEqual([{ lot: 'L2611-A', carton: 'C-1', pick_list: 'PL-7' }])
    await expect(importCsv(`${header},details\n${rows[0]},${details({ attributes: { lot: 'L9' } })}\n`, source))
      .rejects.toThrow('column lot disagrees with details.attributes')
    const plain = await importCsv('event_id,event_time,event_type,system,from_location,sku,quantity\nK-1,2026-11-03T13:01:00Z,PICK_CONFIRM,WMS,B-07,BLUE,2\n', source)
    expect(attributes(plain)).toEqual([undefined])
    // On a row that is not a pick, uom is an ordinary extra column. The quantity is still units.
    const assigned = await importCsv('event_id,event_time,event_type,system,from_location,sku,quantity,uom\nA-1,2026-11-03T13:00:59Z,PICK_ASSIGN,WMS,B-07,BLUE,2,CS\n', source)
    expect(readEvents(assigned, source)[0].payload).toEqual({ qty: 2, attributes: { uom: 'CS' } })
  })
})

describe('saved warehouse round trip', () => {
  it('keeps every attribute through import, export and scenarios', async () => {
    const { facility, events } = await bundle()
    const originals = documents(facility, events)
    const zip = new File([new Uint8Array(zipSync(Object.fromEntries(await Promise.all(
      Object.entries(originals).map(async ([name, blob]) => [name, new Uint8Array(await blob.arrayBuffer())] as const),
    ))))], 'records.zip')
    const replay = await fromInput({ files: new Map(), archive: zip })
    expect(replay.mode).toBe('recorded')
    expect(replay.dataset.master).toEqual(input.master)
    const exported = unzipSync(await archive(replay.files))
    expect(Object.keys(exported).sort()).toEqual(Object.keys(originals).sort())
    for (const [name, blob] of Object.entries(originals)) {
      expect(new TextDecoder().decode(exported[name]), name).toBe(await blob.text())
    }

    const routes = await model(replay, 'reconstructed', defaults)
    const routed = JSON.parse(await routes.files['facility.json'].text())
    expect(routed.name).toBe(input.name)
    expect({ ...routed.master, resources: {} }).toEqual({ ...(input.master as MasterData), resources: {} })
    const routedEvents = JSON.parse(await routes.files['events.epcis.json'].text()) as EpcisEventDocument
    expect(attributes(routedEvents).filter(Boolean)).toEqual(attributes(events))

    const simulation = await model(replay, 'synthetic', defaults)
    const simulated = simulation.dataset.master
    expect(simulated.asns).toBeUndefined()
    expect(simulated.inventoryDetail).toBeUndefined()
    expect(simulated.trucks).toBeUndefined()
    expect(simulated.locations['B-07']).toMatchObject({ pickZone: 'PZ-B', pickSequence: 30 })
    expect((simulated as unknown as Record<string, unknown>).customers).toEqual((input.master as Record<string, unknown>).customers)
  })
})

it.each(cases)('validates $block.$field = $value against the shared contract', async entry => {
  const problems = await problemsWith(master => {
    const records = master as unknown as Record<string, Record<string, Record<string, unknown>>>
    records[entry.block][entry.id][entry.field] = entry.value
  })
  if (entry.valid) expect(problems).toBe('')
  else expect(problems).toContain(entry.field)
})

it('reads the exported ZIP as a downstream consumer and rejects missing balances', async () => {
  const { facility, events } = await bundle()
  const dir = await mkdtemp(join(tmpdir(), 'stock-output-'))
  try {
    const path = join(dir, 'export.zip')
    await writeFile(path, await archive(documents(facility, events)))
    const read = (sku: string) => spawnSync(process.execPath, ['scripts/read-stock.mjs', path, 'B-07', sku], { encoding: 'utf8' })
    const result = read('BLUE')
    expect(result.status, result.stderr).toBe(0)
    expect(JSON.parse(result.stdout)).toMatchObject({
      version: '1.0.0', site: 'KESTREL', mode: 'recorded', sourceKind: 'imported',
      location: 'B-07', sku: 'BLUE', opening: 18, closing: 16, unit: 'lowest-pickable-unit',
      datasetId: 'f'.repeat(64), windowStart: facility.meta.windowStart, windowEnd: facility.meta.windowEnd,
    })
    const missing = read('RED')
    expect(missing.status).toBe(1)
    expect(missing.stdout).toBe('')
    expect(missing.stderr).toContain('Opening count unavailable')
  } finally {
    await rm(dir, { recursive: true })
  }
})

it('verifies a saved replay ZIP with the same checks as an extracted bundle', async () => {
  const { facility, events } = await bundle()
  const dir = await mkdtemp(join(tmpdir(), 'verify-bundle-'))
  try {
    const files = documents(facility, events)
    for (const [name, body] of Object.entries(files)) {
      await writeFile(join(dir, name), new Uint8Array(await body.arrayBuffer()))
    }
    const path = join(dir, 'export.zip')
    await writeFile(path, await archive(files))
    const verify = (input: string) => spawnSync(process.execPath, ['scripts/verify-replay-bundle.mjs', input], { encoding: 'utf8' })
    const directory = verify(dir)
    expect(directory.status, directory.stderr).toBe(0)
    expect(JSON.parse(directory.stdout)).toMatchObject({ site: 'KESTREL', events: 4 })
    const zipped = verify(path)
    expect(zipped.status, zipped.stderr).toBe(0)
    expect(JSON.parse(zipped.stdout)).toEqual(JSON.parse(directory.stdout))

    await writeFile(path, zipSync({ 'facility.json': new TextEncoder().encode(JSON.stringify(facility)) }))
    const incomplete = verify(path)
    expect(incomplete.status).toBe(1)
    expect(incomplete.stdout).toBe('')
    expect(incomplete.stderr).toContain('Missing events.epcis.json')
    await truncate(path, 256 * 1024 * 1024 + 1)
    const oversized = verify(path)
    expect(oversized.status).toBe(1)
    expect(oversized.stderr).toContain('Replay ZIP input exceeds 256 MiB')
  } finally {
    await rm(dir, { recursive: true })
  }
})
