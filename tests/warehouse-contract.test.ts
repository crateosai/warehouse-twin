import { readFile } from 'node:fs/promises'
import { join } from 'node:path'
import { gunzipSync } from 'node:zlib'
import { beforeAll, describe, expect, it } from 'vitest'
import { readEvents, readFacility, readHandling, writeEvents, type EpcisEventDocument, type FacilityDocument } from '../app/src/contracts/warehouse'
import { describeCsvFacility, importCsv } from '../app/src/datasource/csv'
import { loadDataset } from '../app/src/runtime/load'
import { worldStateAt } from '../app/src/runtime/playhead'
import { DATASET_DIR, FileBundleSource } from './fixture'
import baseline from '../verification/baselines/warehouse-seed-42.json'

const sample = baseline.samplePick
const datasetId = 'a'.repeat(64)
let facility: FacilityDocument
let original: EpcisEventDocument

beforeAll(async () => {
  facility = readFacility(JSON.parse(await readFile(join(DATASET_DIR, 'facility.json'), 'utf8')))
  const all = JSON.parse(gunzipSync(await readFile(join(DATASET_DIR, 'events.epcis.json.gz'))).toString()) as EpcisEventDocument
  original = { ...all, epcisBody: { eventList: all.epcisBody.eventList.filter(event => event.eventID.endsWith(sample.id)) } }
  expect(original.epcisBody.eventList).toHaveLength(1)
})

describe('warehouse data contracts', () => {
  it('preserves v1 equipment provenance on an ordinary pick', async () => {
    const [header, pick] = (await readFile('verification/fixtures/pick.csv', 'utf8')).trim().split('\n')
    const document = await importCsv(`${header},references\n${pick},"{""componentId"":""outbound-belt""}"\n`, facility)
    const dataset = await loadDataset({
      meta: async () => facility.meta, master: async () => facility.master,
      events: async () => readEvents(document, facility), handling: async () => [],
    })

    expect(dataset.events[0]).toMatchObject({ type: 'PICK_CONFIRM', refs: { componentId: 'outbound-belt' } })
    expect(worldStateAt(dataset, sample.timeMs).pickDensity[sample.location]).toBe(1)
  })

  it('reads a valid change to the standard EPCIS read point and replays the pick at that bin', async () => {
    const variant = structuredClone(original)
    const [event] = variant.epcisBody.eventList
    if (event.type !== 'ObjectEvent') throw new Error('Reference pick must be a standard EPCIS observation')
    const target = 'A11E01-L1'
    expect(facility.master.locations[target]).toBeDefined()
    event.readPoint.id = `urn:crateos:twin:location:${target}`
    const events = readEvents(variant, facility)
    expect(events[0]).toMatchObject({ id: sample.id, fromLoc: target })
    const master = facility.master
    expect(master.inventory[target + '|' + events[0].refs.sku]).toBeGreaterThanOrEqual(events[0].payload!.qty!)
    const dataset = await loadDataset({
      meta: async () => facility.meta,
      master: async () => master,
      events: async () => events,
      handling: async () => [],
    })
    const after = worldStateAt(dataset, sample.timeMs)
    expect(after.pickDensity[target]).toBe(1)
    expect(after.pickDensity[sample.location]).toBeUndefined()
  })

  it('identifies the offending event when the EPCIS pick references an unknown bin', () => {
    const variant = structuredClone(original)
    const [event] = variant.epcisBody.eventList
    if (event.type !== 'ObjectEvent') throw new Error('Reference pick must be a standard EPCIS observation')
    event.readPoint.id = 'urn:crateos:twin:location:UNKNOWN-BIN'
    expect(() => readEvents(variant, facility)).toThrow(`${sample.id}: unknown location UNKNOWN-BIN`)
  })

  it.each(['UNKNOWN-SKU', 'toString'])('rejects unknown catalog references in EPCIS and CSV (%s)', async (sku) => {
    const variant = structuredClone(original)
    const [event] = variant.epcisBody.eventList
    if (event.type !== 'ObjectEvent') throw new Error('Reference pick must be a standard EPCIS observation')
    event.quantityList[0].epcClass = `urn:crateos:twin:item:${sku}`
    expect(() => readEvents(variant, facility)).toThrow(`unknown sku "${sku}"`)
    const header = 'event_id,event_time,event_type,system,from_location,sku,quantity\n'
    const row = [sample.id, sample.time, 'PICK_CONFIRM', 'WMS', sample.location, sku, 1].join(',')
    await expect(importCsv(header + row, facility)).rejects.toThrow(`unknown sku "${sku}"`)
  })

  it('rejects an impossible calendar date before normalizing EPCIS and CSV timestamps', async () => {
    const variant = structuredClone(original)
    const [event] = variant.epcisBody.eventList
    const window = { ...facility, meta: {
      ...facility.meta,
      windowStart: Date.UTC(2028, 1, 28),
      windowEnd: Date.UTC(2028, 2, 2),
    } }
    const impossible = '2028-02-30T09:00:00Z'
    const leapDay = '2028-02-29T09:00:00Z'
    const header = 'event_id,event_time,event_type,system,from_location,sku,quantity\n'
    const sku = readEvents(original, facility)[0].refs.sku
    const csv = (date: string) => header + [sample.id, date, 'PICK_CONFIRM', 'WMS', sample.location, sku, 1].join(',')
    event.eventTime = impossible
    expect(() => readEvents(variant, window)).toThrow('valid calendar date')
    await expect(importCsv(csv(impossible), window)).rejects.toThrow('valid ISO timestamp')
    event.eventTime = leapDay
    expect(readEvents(variant, window)[0].ts).toBe(Date.UTC(2028, 1, 29, 9))
    expect((await importCsv(csv(leapDay), window)).epcisBody.eventList[0].eventTime)
      .toBe('2028-02-29T09:00:00.000Z')
  })

  it('rejects a CSV motion timeline without a path', async () => {
    const [event] = readEvents(original, facility)
    const header = 'event_id,event_time,event_type,system,from_location,sku,quantity,details\n'
    const row = [event.id, sample.time, event.type, event.system, event.fromLoc, event.refs.sku, 1, '"{""timeline"":[1]}"'].join(',')
    await expect(importCsv(header + row, facility)).rejects.toThrow('timeline needs a path')
  })

  it('rejects unsupported versions, duplicate observations, and invalid facility input', () => {
    expect(() => readEvents({ ...original, 'twin:warehouseVersion': '99.0.0' }, facility)).toThrow('Warehouse Twin 1.0.0')
    expect(() => readEvents({ ...original, epcisBody: { eventList: [...original.epcisBody.eventList, ...original.epcisBody.eventList] } }, facility)).toThrow(`Duplicate event ${sample.id}`)
    expect(() => readFacility({ ...facility, units: 'feet' })).toThrow('metre units')
    expect(() => readFacility({ ...facility, meta: { ...facility.meta, focusStart: undefined } })).toThrow('focus windows')
    expect(() => readFacility({ ...facility, master: { ...facility.master, orders: { invalid: {} } } })).toThrow('invalid order lines for invalid')
    expect(() => readHandling([{ id: 'TASK-1', eventIds: null }])).toThrow('Handling TASK-1')
  })

  it('rejects positive pick quantities encoded in the extension instead of an ObjectEvent', () => {
    const { id, ts, type, ...fields } = readEvents(original, facility)[0]
    const observation = original.epcisBody.eventList[0]
    const extension = { ...observation, type: 'twin:ReplayEvent', 'twin:record': { type, ...fields } }
    expect(() => readEvents({ ...original, epcisBody: { eventList: [extension] } }, facility)).toThrow('must use an EPCIS ObjectEvent')
    const zero = writeEvents([{ id, ts, type, ...fields, payload: { ...fields.payload, qty: 0 } }], facility, ts, datasetId)
    expect(readEvents(zero, facility)[0].payload?.qty).toBe(0)
  })

  it('scopes EPCIS event IDs to their source and retains local IDs after decoding', () => {
    const records = readEvents(original, facility)
    const first = writeEvents(records, facility, facility.meta.windowEnd, datasetId)
    const second = writeEvents(records, facility, facility.meta.windowEnd, 'b'.repeat(64))
    expect(writeEvents(records, facility.site, facility.meta.windowEnd, datasetId)).toEqual(first)
    expect(() => writeEvents(records, '', facility.meta.windowEnd, datasetId)).toThrow('Expected a warehouse site')
    expect(first.epcisBody.eventList[0].eventID).not.toBe(second.epcisBody.eventList[0].eventID)
    expect(readEvents(first, facility)).toEqual(readEvents(second, facility))
    const observation = original.epcisBody.eventList[0]
    const legacy = { ...original, epcisBody: { eventList: [{ ...observation, eventID: `urn:crateos:twin:event:${records[0].id}` }] } }
    expect(readEvents(legacy, facility)).toEqual(records)
  })

  it('round-trips mapped EPCIS identifiers without changing the local pick or its event ID', async () => {
    const records = readEvents(original, facility)
    const [pick] = records
    if (!pick.fromLoc || !pick.refs.sku) throw new Error('Reference pick must have a location and SKU')
    const readPoint = 'urn:epc:id:sgln:0614141.12345.400'
    const epcClass = 'https://example.org/catalog/sku-0193'
    const mapped = readFacility({ ...facility, epcisIdentifiers: { readPoints: { [pick.fromLoc]: readPoint }, epcClasses: { [pick.refs.sku]: epcClass } } })
    const csv = await readFile('verification/fixtures/pick.csv', 'utf8')
    const legacy = await importCsv(csv, facility)
    const document = await importCsv(csv, mapped)
    expect(document.epcisBody.eventList[0]).toMatchObject({
      eventID: legacy.epcisBody.eventList[0].eventID,
      readPoint: { id: readPoint }, quantityList: [{ epcClass, quantity: pick.payload?.qty }],
    })
    expect(readEvents(document, mapped)).toEqual(readEvents(legacy, facility))
    expect(readEvents(original, mapped)).toEqual(records)
    expect(() => readEvents(document, facility)).toThrow(`unmapped EPCIS location identifier ${readPoint}`)
    expect(() => readEvents(document, { ...mapped, epcisIdentifiers: { readPoints: mapped.epcisIdentifiers?.readPoints } })).toThrow(`unmapped EPCIS item identifier ${epcClass}`)
  })

  it.each([
    [{ readPoints: { UNKNOWN: 'urn:example:bin' } }, 'references unknown local ID UNKNOWN'],
    [{ readPoints: { [sample.location]: '/relative-url' } }, 'must use an absolute URI'],
    [{ readPoints: { [sample.location]: 'urn:crateos:twin:location:reserved' } }, 'outside the reserved Twin namespace'],
    [{ readPoints: { [sample.location]: 'urn:example:bin', 'A11E02-L0': 'urn:example:bin' } }, 'maps multiple local IDs'],
  ])('rejects an invalid EPCIS identifier mapping (%j)', (epcisIdentifiers, expected) => {
    expect(() => readFacility({ ...facility, epcisIdentifiers })).toThrow(expected)
  })

  it('rejects EPCIS fractions and measured quantities in a count-only pick', () => {
    const [observation] = original.epcisBody.eventList
    if (observation.type !== 'ObjectEvent') throw new Error('Reference pick must be a standard EPCIS observation')
    const withQuantity = (quantity: object) => ({ ...original, epcisBody: { eventList: [{
      ...observation, quantityList: [{ ...observation.quantityList[0], ...quantity }],
    }] } })
    expect(() => readEvents(withQuantity({ quantity: 1.5 }), facility)).toThrow('invalid pick observation')
    expect(() => readEvents(withQuantity({ uom: 'KGM' }), facility)).toThrow('invalid pick observation')
    expect(() => readEvents(withQuantity({ UOM: 'CS' }), facility)).toThrow('invalid pick observation')
    const [pick] = readEvents(original, facility)
    expect(() => writeEvents([{ ...pick, payload: { qty: 1.5 } }], facility, pick.ts, datasetId)).toThrow('whole items')
  })

  it('separates a CSV timestamp offset from the warehouse local offset', async () => {
    const event = readEvents(original, facility)[0]
    const header = 'event_id,event_time,event_type,system,from_location,sku,quantity,event_time_zone_offset\n'
    const row = [event.id, sample.time, event.type, event.system, event.fromLoc, event.refs.sku, event.payload?.qty, ''].join(',')
    const eastern = { ...facility, timeZone: 'America/New_York' }
    const imported = (await importCsv(header + row, eastern)).epcisBody.eventList[0]
    expect(imported.eventTime).toBe(sample.time)
    expect(imported.eventTimeZoneOffset).toBe('-04:00')
    await expect(importCsv(header + row + '+00:00', eastern)).rejects.toThrow('disagrees with the facility time zone')
    const unspecified = { ...facility, timeZone: undefined, meta: { ...facility.meta, seed: undefined, source: undefined } }
    await expect(importCsv(header + row, unspecified)).rejects.toThrow('provide facility timeZone or event_time_zone_offset')
    const offsetOnly = await importCsv(header + row + '+05:30', unspecified)
    expect(offsetOnly.epcisBody.eventList[0].eventTimeZoneOffset).toBe('+05:30')
    const reused = describeCsvFacility(unspecified, offsetOnly, 'offset-only')
    expect(reused.meta.source?.timezone).toBeUndefined()
    expect(await importCsv(header + row + '+05:30', reused)).toEqual(offsetOnly)
  })

  it('keeps the same EPCIS event ID in overlapping exports from one source', async () => {
    const [event] = readEvents(original, facility)
    const header = 'event_id,event_time,event_type,system,from_location,sku,quantity\n'
    const row = [event.id, sample.time, event.type, event.system, event.fromLoc, event.refs.sku, event.payload?.qty].join(',')
    const named = { ...facility, eventSource: 'https://example.com/wms' }
    const originalCsv = await importCsv(header + row, named)
    const expandedCsv = await importCsv(header + row + '\n' + row.replace(event.id, 'Z' + event.id), named)
    const otherSource = await importCsv(header + row, { ...named, eventSource: 'https://example.net/wms' })
    expect(expandedCsv.epcisBody.eventList[0].eventID).toBe(originalCsv.epcisBody.eventList[0].eventID)
    expect(otherSource.epcisBody.eventList[0].eventID).not.toBe(originalCsv.epcisBody.eventList[0].eventID)
  })

  it.each([-2, '2'] as const)('rejects invalid CSV details quantities (%s)', async (qty) => {
    const event = readEvents(original, facility)[0]
    const header = 'event_id,event_time,event_type,system,from_location,sku,details\n'
    const detail = `"${JSON.stringify({ qty }).replaceAll('"', '""')}"`
    const row = [event.id, sample.time, event.type, event.system, event.fromLoc, event.refs.sku, detail].join(',')
    await expect(importCsv(header + row, facility)).rejects.toThrow('quantity must be a finite non-negative number')
  })

  it('identifies an imported CSV separately from the run that supplied the facility', () => {
    const imported = readFacility(describeCsvFacility(facility, original, 'test-csv'))
    expect(imported.meta.source).toMatchObject({ kind: 'imported', label: 'CSV import', datasetId: 'test-csv' })
    expect(imported.meta.counts).toMatchObject({ events: 1, handlingTasks: 0 })
    expect(imported.meta.seed).toBeUndefined()
    expect(imported.meta.scenario).toBeUndefined()
    expect(imported.meta.layoutHash).toBe(facility.meta.layoutHash)
    expect(imported.meta.grounding?.layout).toBe('synthetic')
  })

  it('normalizes CSV and native EPCIS observations to the same event state', async () => {
    const pick = (await new FileBundleSource().events()).find(event => event.id === sample.id)
    if (!pick?.refs.sku || !pick.payload?.qty) throw new Error('Reference pick is incomplete')
    const quote = (value: unknown) => `"${JSON.stringify(value).replaceAll('"', '""')}"`
    const header = 'event_id,event_time,event_type,system,actor,from_location,sku,quantity,references,details\n'
    const row = [pick.id, sample.time, pick.type, pick.system, pick.actorId, pick.fromLoc, pick.refs.sku, pick.payload.qty, quote(pick.refs), quote(pick.payload)].join(',')
    const imported = readEvents(await importCsv(header + row + '\n', facility), facility)
    const native = readEvents(writeEvents([pick], facility, facility.meta.windowEnd, datasetId), facility)
    expect(JSON.parse(JSON.stringify(imported))).toEqual(JSON.parse(JSON.stringify(native)))
    await expect(importCsv(header + row.replace(sample.location, 'UNKNOWN-BIN'), facility)).rejects.toThrow('unknown location UNKNOWN-BIN')
  })
})
