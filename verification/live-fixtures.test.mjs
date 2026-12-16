import { deepStrictEqual, strictEqual, throws } from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { test } from 'node:test'
import { readEvents, writeEvents } from '../app/src/contracts/warehouse.ts'
import { fixturePickFaces, mapWarehouseLedgerPick, syntheticPick } from './live-fixture.mjs'

const row = JSON.parse(await readFile(new URL('./fixtures/live-warehouse-ledger.json', import.meta.url), 'utf8'))
const facility = {
  site: row.distribution_center,
  meta: { windowStart: Date.parse('2026-06-15'), windowEnd: Date.parse('2026-06-16') },
  master: {
    inventory: { [`${row.bin_code}|${row.item_code}`]: 20 },
    locations: { [row.bin_code]: { type: 'EACH_PICK', zone: 'PICK' } },
    skus: { [row.item_code]: { pickUnit: 'EACH' } },
    orders: {},
  },
}
const normalize = (record) => {
  const document = writeEvents([], facility, facility.meta.windowEnd, 'a'.repeat(64))
  document.epcisBody.eventList.push(record)
  return readEvents(document, facility)[0]
}

test('independent ledger fixture normalizes to the same pick fields as the synthetic source', () => {
  const [face] = fixturePickFaces(facility, 1)
  const eventTime = Date.parse(row.confirmed_at)
  const ledger = mapWarehouseLedgerPick(facility, row)
  const synthetic = syntheticPick(facility, face, { runId: 'fixture', index: 1, eventTime, quantity: row.picked.count })
  const { id: ledgerId, ...ledgerPick } = normalize(ledger)
  const { id: syntheticId, ...syntheticPickFields } = normalize(synthetic)
  deepStrictEqual(ledgerPick, syntheticPickFields)
  strictEqual(ledgerId, 'ledger-PICK-000027')
  strictEqual(syntheticId, 'live-fixture-00000001')
  strictEqual(ledger.eventTimeZoneOffset, '-04:00')
  strictEqual(mapWarehouseLedgerPick(facility, row).eventID, ledger.eventID)
  strictEqual(syntheticPick(facility, face, { runId: 'fixture', index: 1, eventTime, quantity: row.picked.count }).eventID, synthetic.eventID)
})

test('ledger adapter rejects missing time zone, unknown site, and a mismatched packaging unit', () => {
  throws(() => mapWarehouseLedgerPick(facility, { ...row, confirmed_at: '2026-06-15T05:34:43' }), /zoned confirmation time/)
  throws(() => mapWarehouseLedgerPick(facility, { ...row, distribution_center: 'another-site' }), /matching site/)
  throws(() => mapWarehouseLedgerPick(facility, { ...row, picked: { count: 5, unit: 'CASE' } }), /packaging level/)
  throws(() => mapWarehouseLedgerPick(facility, { ...row, picked: { count: 0, unit: 'EACH' } }), /positive whole units/)
})
